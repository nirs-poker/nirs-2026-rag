"""Reproducible query-plan probe, only in an explicitly isolated *_test database."""
import json
import os
import sys
import uuid
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from storage import Database


def main():
    name = os.environ.get('TEST_DB_NAME', '')
    if not name.endswith('_test'):
        raise SystemExit('TEST_DB_NAME must end in _test')
    db = Database.from_env()
    db.config['database'] = name
    db.migrate()
    user_ids = []
    try:
        with db.transaction() as cur:
            for i in range(10):
                cur.execute('INSERT INTO users(name,email,password_hash) VALUES(%s,%s,%s)', ('index-probe', str(uuid.uuid4()) + '@index.test', 'not-a-login'))
                user_ids.append(cur.lastrowid)
            rows = [(str(uuid.uuid4()), user, 'Проверка', '{}') for user in user_ids for _ in range(1000)]
            cur.executemany('INSERT INTO chats(public_id,user_id,title,style) VALUES(%s,%s,%s,%s)', rows)
            cur.execute('SELECT id,updated_at FROM chats WHERE user_id=%s ORDER BY updated_at DESC,id DESC LIMIT 1', (user_ids[0],))
            chat = cur.fetchone()
            for _ in range(100):
                cur.executemany("INSERT INTO messages(chat_id,client_id,role,text,status,sources) VALUES(%s,%s,'user',%s,'done','[]')", [(chat['id'], str(uuid.uuid4()), 'Контрольный текст сообщения') for _ in range(1000)])
            cur.execute('SELECT MAX(id) AS last_id FROM messages FORCE INDEX (ix_messages_chat_id) WHERE chat_id=%s', (chat['id'],))
            message_before = cur.fetchone()['last_id'] - 50000
            cur.execute('SELECT id,updated_at FROM chats WHERE user_id=%s ORDER BY updated_at DESC,id DESC LIMIT 500,1', (user_ids[0],))
            before = cur.fetchone()
        report = {'fixture': {'users': 10, 'chats': 10000, 'messages': 100000}, 'queries': {}}
        with db.transaction() as cur:
            cur.execute('ANALYZE TABLE chats,messages')
            cur.fetchall()
            queries = {
                'chats_first': ('SELECT id,public_id,title,style,updated_at FROM chats WHERE user_id=%s ORDER BY updated_at DESC,id DESC LIMIT 31', (user_ids[0],), 'ix_chats_owner_updated'),
                'chats_cursor': ('SELECT id,public_id,title,style,updated_at FROM chats WHERE user_id=%s AND (updated_at<%s OR (updated_at=%s AND id<%s)) ORDER BY updated_at DESC,id DESC LIMIT 31', (user_ids[0], before['updated_at'], before['updated_at'], before['id']), 'ix_chats_owner_updated'),
                'messages_first': ('SELECT id,client_id,role,text,status,sources FROM messages FORCE INDEX (ix_messages_chat_id) WHERE chat_id=%s ORDER BY id DESC LIMIT 51', (chat['id'],), 'ix_messages_chat_id'),
                'messages_cursor': ('SELECT id,client_id,role,text,status,sources FROM messages FORCE INDEX (ix_messages_chat_id) WHERE chat_id=%s AND id<%s ORDER BY id DESC LIMIT 51', (chat['id'], message_before), 'ix_messages_chat_id'),
            }
            for label, (sql, args, index) in queries.items():
                cur.execute('EXPLAIN ' + sql, args)
                explain = cur.fetchone()
                if explain['key'] != index or 'filesort' in (explain['Extra'] or '').lower() or explain['type'] == 'ALL':
                    raise RuntimeError(f'Unexpected plan for {label}: {explain}')
                cur.execute('EXPLAIN ANALYZE ' + sql, args)
                plan = next(iter(cur.fetchone().values()))
                report['queries'][label] = {'key': explain['key'], 'type': explain['type'], 'extra': explain['Extra'], 'analyze': plan}
        print(json.dumps(report, ensure_ascii=False, indent=2))
    finally:
        with db.transaction() as cur:
            for user in user_ids:
                cur.execute('DELETE FROM users WHERE id=%s', (user,))


if __name__ == '__main__': main()
