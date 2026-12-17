"""MySQL connection/transactions, explicit resumable migrations, bounded history."""
import base64
import hashlib
import json
import os
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from dataclasses import asdict

from pokerbench import recover_hand, starts_hand


class ApiError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message
        super().__init__(message)


def identifier(value):
    try:
        return str(uuid.UUID(value))
    except (ValueError, TypeError, AttributeError) as error:
        raise ApiError(400, 'Некорректный идентификатор.') from error


def text(value, maximum, minimum=1):
    if not isinstance(value, str) or not minimum <= len(value.strip()) <= maximum:
        raise ApiError(400, f'Введите текст длиной от {minimum} до {maximum} символов.')
    return value.strip()


def decode_json(value):
    return json.loads(value) if isinstance(value, (str, bytes)) else value


def cursor_encode(value):
    return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip('=')


def cursor_decode(value):
    try:
        if not isinstance(value, str) or len(value) > 256:
            raise ValueError
        return json.loads(base64.urlsafe_b64decode(value + '=' * (-len(value) % 4)))
    except (ValueError, TypeError, UnicodeError) as error:
        raise ApiError(400, 'Некорректный курсор.') from error


class Database:
    def __init__(self, **config):
        self.config = config

    @classmethod
    def from_env(cls):
        return cls(host=os.getenv('DB_HOST', 'localhost'), port=int(os.getenv('DB_PORT', '3306')),
                   user=os.getenv('DB_USER', ''), password=os.getenv('DB_PASSWORD', ''),
                   database=os.getenv('DB_NAME', ''), ssl_ca=os.getenv('DB_SSL_CA') or None)

    @contextmanager
    def transaction(self):
        if not self.config.get('user') or not self.config.get('database'):
            raise ApiError(503, 'MySQL не настроен. Обратитесь к администратору.')
        import pymysql
        config = {k: v for k, v in self.config.items() if v is not None}
        try:
            connection = pymysql.connect(**config, charset='utf8mb4', autocommit=False,
                                         cursorclass=pymysql.cursors.DictCursor,
                                         connect_timeout=5, read_timeout=15, write_timeout=15,
                                         init_command="SET time_zone='+00:00'")
        except pymysql.MySQLError as error:
            raise ApiError(503, 'База данных недоступна.') from error
        try:
            with connection.cursor() as cur:
                yield cur
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def migrate(self):
        with self.transaction() as cur:
            cur.execute("SELECT GET_LOCK('poker_schema_migration',30) AS acquired")
            if cur.fetchone()['acquired'] != 1:
                raise RuntimeError('Не удалось получить блокировку миграции')
            try:
                cur.execute('CREATE TABLE IF NOT EXISTS schema_migrations (version VARCHAR(100) PRIMARY KEY, checksum CHAR(64) NOT NULL, applied_at DATETIME(6) DEFAULT CURRENT_TIMESTAMP(6)) ENGINE=InnoDB')
                for path in sorted(Path(__file__).with_name('migrations').glob('*.sql')):
                    sql = path.read_text(encoding='utf-8')
                    checksum = hashlib.sha256(sql.encode()).hexdigest()
                    cur.execute('SELECT checksum FROM schema_migrations WHERE version=%s', (path.name,))
                    existing = cur.fetchone()
                    if existing:
                        if existing['checksum'] != checksum:
                            raise RuntimeError('Изменена уже применённая миграция: ' + path.name)
                        continue
                    for statement in sql.split(';'):
                        if statement.strip():
                            cur.execute(statement)
                    cur.execute('INSERT INTO schema_migrations(version,checksum) VALUES(%s,%s)', (path.name, checksum))
            finally:
                cur.execute("SELECT RELEASE_LOCK('poker_schema_migration')")


class Store:
    def __init__(self, db):
        self.db = db

    @staticmethod
    def owned(cur, user, public_id, lock=False):
        public_id = identifier(public_id)
        cur.execute('SELECT * FROM chats WHERE public_id=%s AND user_id=%s' + (' FOR UPDATE' if lock else ''), (public_id, user))
        row = cur.fetchone()
        if not row:
            raise ApiError(404, 'Чат не найден.')
        return row

    @staticmethod
    def chat(row):
        return {'id': row['public_id'], 'title': row['title'], 'style': decode_json(row['style']),
                'updatedAt': row['updated_at'].isoformat(), 'draft': '', 'messages': [],
                'hands': [], 'selectedHandId': None}

    @staticmethod
    def message(row):
        return {'id': row['client_id'], 'role': row['role'], 'text': row['text'],
                'status': row['status'], 'sources': decode_json(row['sources'])}

    def list_chats(self, user, before=None, limit=30):
        limit = min(50, max(1, limit))
        args = [user]
        where = ''
        if before:
            try:
                stamp, row_id = cursor_decode(before)
                stamp = datetime.fromisoformat(stamp)
                row_id = int(row_id)
            except (ValueError, TypeError) as error:
                raise ApiError(400, 'Некорректный курсор.') from error
            where = ' AND (updated_at < %s OR (updated_at=%s AND id<%s))'
            args += [stamp, stamp, row_id]
        with self.db.transaction() as cur:
            cur.execute('SELECT id,public_id,title,style,updated_at FROM chats WHERE user_id=%s' + where + ' ORDER BY updated_at DESC,id DESC LIMIT %s', (*args, limit + 1))
            rows = cur.fetchall()
        page = rows[:limit]
        return {'items': [self.chat(row) for row in page],
                'nextCursor': cursor_encode([page[-1]['updated_at'].isoformat(), page[-1]['id']]) if len(rows) > limit else None}

    def create_chat(self, user, public_id, title='Новый чат'):
        public_id, title = identifier(public_id), text(title, 120)
        with self.db.transaction() as cur:
            cur.execute('INSERT INTO chats(public_id,user_id,title,style) VALUES(%s,%s,%s,%s) ON DUPLICATE KEY UPDATE id=id',
                        (public_id, user, title, '{}'))
            cur.execute('SELECT * FROM chats WHERE public_id=%s', (public_id,))
            row = cur.fetchone()
            if row['user_id'] != user:
                raise ApiError(409, 'Идентификатор чата уже занят.')
            return self.chat(row)

    def get_chat(self, user, public_id, before=None, limit=50):
        limit = min(50, max(1, limit))
        with self.db.transaction() as cur:
            chat = self.owned(cur, user, public_id)
            args = [chat['id']]
            where = ''
            if before:
                try:
                    row_id = int(cursor_decode(before))
                except (ValueError, TypeError) as error:
                    raise ApiError(400, 'Некорректный курсор.') from error
                where = ' AND id<%s'
                args.append(row_id)
            cur.execute('SELECT id,client_id,role,text,status,sources FROM messages FORCE INDEX (ix_messages_chat_id) WHERE chat_id=%s' + where + ' ORDER BY id DESC LIMIT %s', (*args, limit + 1))
            rows = cur.fetchall()
        page = rows[:limit]
        result = self.chat(chat)
        result['messages'] = [self.message(row) for row in reversed(page)]
        result['messagesCursor'] = cursor_encode(page[-1]['id']) if len(rows) > limit else None
        return result

    def change_chat(self, user, public_id, title=None, style=None, delete=False):
        with self.db.transaction() as cur:
            chat = self.owned(cur, user, public_id, True)
            if delete:
                cur.execute('DELETE FROM chats WHERE id=%s', (chat['id'],))
                return {}
            if title is not None:
                cur.execute('UPDATE chats SET title=%s,updated_at=UTC_TIMESTAMP(6) WHERE id=%s', (text(title, 120), chat['id']))
            if style is not None:
                from conversation import validate_style
                cur.execute('UPDATE chats SET style=%s WHERE id=%s', (json.dumps(validate_style(style)), chat['id']))
            return self.chat(self.owned(cur, user, public_id))

    @staticmethod
    def load_hand_state(cur, chat_id, before):
        cur.execute('SELECT state FROM chat_hand_states WHERE chat_id=%s', (chat_id,))
        row = cur.fetchone()
        if row:
            return decode_json(row['state'])
        # Older chats may have a hand before the bounded model history.
        messages = []
        while True:
            cur.execute("SELECT id,text FROM messages FORCE INDEX (ix_messages_chat_id)"
                        " WHERE chat_id=%s AND id<%s AND role='user' AND status='done'"
                        " ORDER BY id DESC LIMIT 100", (chat_id, before))
            rows = cur.fetchall()
            for item in rows:
                messages.append({'role': 'user', 'content': item['text']})
                if starts_hand(item['text']):
                    return asdict(recover_hand(reversed(messages)))
            if len(rows) < 100:
                return asdict(recover_hand(reversed(messages)))
            before = rows[-1]['id']

    def begin_turn(self, user, public_id, request_id, question):
        request_id, question = identifier(request_id), text(question, 1500)
        with self.db.transaction() as cur:
            chat = self.owned(cur, user, public_id, True)
            cur.execute('SELECT * FROM messages FORCE INDEX (ix_messages_chat_id) WHERE chat_id=%s AND client_id=%s', (chat['id'], request_id))
            message = cur.fetchone()
            if message and (message['role'] != 'user' or message['text'] != question):
                raise ApiError(409, 'request_id уже использован для другого сообщения.')
            if message and message['status'] == 'done':
                cur.execute('SELECT * FROM messages WHERE reply_to=%s', (message['id'],))
                reply = cur.fetchone()
                return {'cached': {'message': self.message(reply), 'userMessage': self.message(message), 'chat': self.chat(chat)}}
            if chat['pending_token'] and chat['pending_since']:
                cur.execute('SELECT TIMESTAMPDIFF(SECOND,%s,UTC_TIMESTAMP()) AS age', (chat['pending_since'],))
                if cur.fetchone()['age'] < 300:
                    raise ApiError(409, 'Предыдущий ответ ещё готовится. Повторите позже.')
                cur.execute("UPDATE messages SET status='error' WHERE id=%s AND status='pending'", (chat['pending_message'],))
            if not message:
                cur.execute("INSERT INTO messages(chat_id,client_id,role,text,status,sources) VALUES(%s,%s,'user',%s,'pending','[]')", (chat['id'], request_id, question))
                message_id = cur.lastrowid
            else:
                message_id = message['id']
                cur.execute("UPDATE messages SET status='pending' WHERE id=%s", (message_id,))
            lease = str(uuid.uuid4())
            cur.execute('UPDATE chats SET pending_token=%s,pending_message=%s,pending_since=UTC_TIMESTAMP(6),updated_at=UTC_TIMESTAMP(6) WHERE id=%s', (lease, message_id, chat['id']))
            if chat['title'] == 'Новый чат':
                cur.execute('UPDATE chats SET title=%s WHERE id=%s', (question[:120], chat['id']))
            cur.execute("SELECT role,text,status FROM messages FORCE INDEX (ix_messages_chat_id) WHERE chat_id=%s AND id<%s ORDER BY id DESC LIMIT 12", (chat['id'], message_id))
            history = [{'role': 'assistant' if row['role'] == 'bot' else 'user', 'content': row['text'][:1500]} for row in reversed(cur.fetchall()) if row['role'] == 'bot' or row['status'] == 'done']
            while sum(len(row['content']) for row in history) > 8000:
                history.pop(0)
            return {'lease': lease, 'message_id': message_id, 'history': history, 'style': decode_json(chat['style']),
                    'hand_state': self.load_hand_state(cur, chat['id'], message_id)}

    def finish_turn(self, user, public_id, turn, result=None):
        with self.db.transaction() as cur:
            chat = self.owned(cur, user, public_id, True)
            if chat['pending_token'] != turn['lease']:
                raise ApiError(409, 'Запрос устарел. Обновите переписку.')
            cur.execute('UPDATE chats SET pending_token=NULL,pending_message=NULL,pending_since=NULL,updated_at=UTC_TIMESTAMP(6) WHERE id=%s', (chat['id'],))
            if result is None:
                cur.execute("UPDATE messages SET status='error' WHERE id=%s", (turn['message_id'],))
                return None
            reply_id = str(uuid.uuid4())
            cur.execute('INSERT INTO messages(chat_id,client_id,reply_to,role,text,status,sources) VALUES(%s,%s,%s,\'bot\',%s,%s,%s)',
                        (chat['id'], reply_id, turn['message_id'], result['answer'], result['status'], json.dumps(result['sources'], ensure_ascii=False)))
            if 'style' in result:
                cur.execute('UPDATE chats SET style=%s WHERE id=%s', (json.dumps(result['style']), chat['id']))
            hand_state = json.dumps(result.get('hand_state', turn['hand_state']))
            cur.execute('INSERT INTO chat_hand_states(chat_id,state) VALUES(%s,%s)'
                        ' ON DUPLICATE KEY UPDATE state=%s', (chat['id'], hand_state, hand_state))
            cur.execute("UPDATE messages SET status='done' WHERE id=%s", (turn['message_id'],))
            cur.execute('SELECT * FROM messages WHERE id=%s', (turn['message_id'],))
            question = self.message(cur.fetchone())
            return {'userMessage': question, 'message': {'id': reply_id, 'role': 'bot', 'text': result['answer'], 'sources': result['sources'], 'status': result['status']}, 'chat': self.chat(self.owned(cur, user, public_id))}
