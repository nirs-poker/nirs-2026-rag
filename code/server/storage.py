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


def short_title(value):
    words = ' '.join(value.split()[:4])[:120]
    return words.rstrip(' ,.;:!?–—-') or 'Новый чат'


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
        return {'id': row['public_id'], 'title': short_title(row['title']), 'style': decode_json(row['style']),
                'updatedAt': row['updated_at'].isoformat(), 'draft': '', 'messages': [],
                'hands': [], 'selectedHandId': None}

    @staticmethod
    def hand(public_id, state):
        initial_bb = state.get('bigBlindUnit') == 'initial_bb'

        def stack(value):
            if value is None:
                return ''
            units = 'нач. ББ' if initial_bb else 'ББ'
            return f'{value:g} {units}'

        analysis = state.get('analysis') or {}
        pot = state['potBb'] if state['potBb'] is not None else analysis.get('pot')
        move = state.get('lastMove') or analysis.get('move')
        if analysis.get('inferred_first'):
            move = None
            if analysis.get('inferred_opening_pot'):
                pot = None
        step = {'label': '', 'board': state['cards'][2:], 'pot': pot,
                'hero': stack(state['heroStackBb']), 'opponent': stack(state['opponentStackBb'])}
        if initial_bb and state['bigBlind'] is not None:
            step['bigBlindInInitialBb'] = state['bigBlind']
        if move:
            kind, amount = move
            names = {'first': 'Ещё не ходил', 'raise': 'Рейз', 'bet': 'Ставка', 'call': 'Колл',
                     'check': 'Чек', 'allin': 'Олл-ин', 'fold': 'Фолд'}
            if kind in names:
                step['opponentAction'] = names[kind] + (f' {amount:g} ББ' if amount is not None else '')
        elif analysis.get('opponent_waiting'):
            step['opponentAction'] = 'Ещё не ходил'
        return {'id': public_id, 'cards': state['cards'][:2], 'street': state['street'],
                **({'cardRanks': state['cardRanks']} if 'cardRanks' in state else {}),
                'holdingClass': state.get('holdingClass') or None,
                'heroPosition': state['heroPosition'], 'opponentPosition': state['opponentPosition'],
                'steps': [step],
                'stepIndex': 0, 'open': True, 'messages': []}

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
        public_id, title = identifier(public_id), short_title(text(title, 120))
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
                where = ' AND m.id<%s'
                args.append(row_id)
            cur.execute('SELECT m.id,m.client_id,m.role,m.text,m.status,m.sources,h.public_id AS hand,h.state'
                        ' FROM messages m FORCE INDEX (ix_messages_chat_id) LEFT JOIN hands h ON h.id=m.hand_id'
                        ' WHERE m.chat_id=%s' + where + ' ORDER BY m.id DESC LIMIT %s', (*args, limit + 1))
            rows = cur.fetchall()
        page = rows[:limit]
        result = self.chat(chat)
        hands = {}
        last_hand = None
        for row in reversed(page):
            message = self.message(row)
            if hand_id := row['hand']:
                if hand_id not in hands:
                    hands[hand_id] = self.hand(hand_id, decode_json(row['state']))
                hands[hand_id]['messages'].append(message)
                last_hand = hand_id
            else:
                if hands:
                    message['afterHandId'] = next(reversed(hands))
                result['messages'].append(message)
        result['hands'] = list(hands.values())
        result['selectedHandId'] = last_hand
        result['messagesCursor'] = cursor_encode(page[-1]['id']) if len(rows) > limit else None
        return result

    def change_chat(self, user, public_id, title=None, style=None, delete=False):
        with self.db.transaction() as cur:
            chat = self.owned(cur, user, public_id, True)
            if delete:
                cur.execute('DELETE FROM chats WHERE id=%s', (chat['id'],))
                return {}
            if title is not None:
                cur.execute('UPDATE chats SET title=%s,updated_at=UTC_TIMESTAMP(6) WHERE id=%s', (short_title(text(title, 120)), chat['id']))
            if style is not None:
                from conversation import validate_style
                cur.execute('UPDATE chats SET style=%s WHERE id=%s', (json.dumps(validate_style(style)), chat['id']))
            return self.chat(self.owned(cur, user, public_id))

    @staticmethod
    def load_hand_state(cur, chat_id, before, hand_id=None):
        if hand_id is None:
            cur.execute('SELECT state FROM chat_hand_states WHERE chat_id=%s', (chat_id,))
            row = cur.fetchone()
            if row:
                return decode_json(row['state'])
        # A saved situation may start before the bounded model history.
        messages = []
        while True:
            cur.execute("SELECT id,text FROM messages WHERE chat_id=%s AND hand_id <=> %s"
                        " AND id<%s AND role='user' AND status='done'"
                        " ORDER BY id DESC LIMIT 100", (chat_id, hand_id, before))
            rows = cur.fetchall()
            for item in rows:
                messages.append({'role': 'user', 'content': item['text']})
                if starts_hand(item['text']):
                    return asdict(recover_hand(reversed(messages)))
            if len(rows) < 100:
                return asdict(recover_hand(reversed(messages)))
            before = rows[-1]['id']

    def begin_turn(self, user, public_id, request_id, question, table=None, selected_hand=None):
        from conversation import is_theory_question
        from table_input import STREET_TITLES, describe_table, opponent_question, table_question
        from pokerbench import parse

        request_id, question = identifier(request_id), text(question, 1500)
        if table is not None and selected_hand is not None:
            raise ApiError(400, 'Укажите стол или сохранённую раздачу.')
        with self.db.transaction() as cur:
            chat = self.owned(cur, user, public_id, True)
            cur.execute('SELECT * FROM messages FORCE INDEX (ix_messages_chat_id) WHERE chat_id=%s AND client_id=%s', (chat['id'], request_id))
            message = cur.fetchone()
            hand = None
            if table is not None:
                question, table = table_question(question, table)
                selected_hand = table['id']
            if selected_hand is not None:
                cur.execute('SELECT id,public_id,state FROM hands WHERE chat_id=%s AND public_id=%s',
                            (chat['id'], identifier(selected_hand)))
                hand = cur.fetchone()
                if not hand and table is None:
                    raise ApiError(404, 'Раздача не найдена.')
                if table is None and (not message or message['text'] != question):
                    saved = decode_json(hand['state'])
                    if saved.get('fromText'):
                        question = opponent_question(question)
                    else:
                        question, _ = table_question(question, {'id': hand['public_id'],
                            'state': {key: value for key, value in saved.items() if key != 'analysis'}, 'includeContext': False})
            elif message and message['hand_id'] is not None:
                cur.execute('SELECT id,public_id,state FROM hands WHERE chat_id=%s AND id=%s', (chat['id'], message['hand_id']))
                hand = cur.fetchone()
            hand_id = hand['id'] if hand else None
            if message and (message['role'] != 'user' or message['text'] != question or message['hand_id'] != hand_id):
                raise ApiError(409, 'request_id уже использован для другого сообщения.')
            if message and message['status'] == 'done':
                cur.execute('SELECT * FROM messages WHERE reply_to=%s', (message['id'],))
                reply = cur.fetchone()
                return {'cached': self.turn_response(chat, message, reply, hand)}
            if chat['pending_token'] and chat['pending_since']:
                cur.execute('SELECT TIMESTAMPDIFF(SECOND,%s,UTC_TIMESTAMP()) AS age', (chat['pending_since'],))
                if cur.fetchone()['age'] < 300:
                    raise ApiError(409, 'Предыдущий ответ ещё готовится. Повторите позже.')
                cur.execute("UPDATE messages SET status='error' WHERE id=%s AND status='pending'", (chat['pending_message'],))
            if not message:
                if table is not None and (hand is None or not is_theory_question(question)):
                    state = json.dumps(table['state'], ensure_ascii=False)
                    cur.execute('INSERT INTO hands(chat_id,public_id,state) VALUES(%s,%s,%s)'
                                ' ON DUPLICATE KEY UPDATE state=%s', (chat['id'], table['id'], state, state))
                    cur.execute('SELECT id,public_id,state FROM hands WHERE chat_id=%s AND public_id=%s', (chat['id'], table['id']))
                    hand = cur.fetchone()
                    hand_id = hand['id']
                cur.execute("INSERT INTO messages(chat_id,hand_id,client_id,role,text,status,sources)"
                            " VALUES(%s,%s,%s,'user',%s,'pending','[]')", (chat['id'], hand_id, request_id, question))
                message_id = cur.lastrowid
            else:
                message_id = message['id']
                cur.execute("UPDATE messages SET status='pending' WHERE id=%s", (message_id,))
            lease = str(uuid.uuid4())
            cur.execute('UPDATE chats SET pending_token=%s,pending_message=%s,pending_since=UTC_TIMESTAMP(6),updated_at=UTC_TIMESTAMP(6) WHERE id=%s', (lease, message_id, chat['id']))
            snapshot = decode_json(hand['state']) if hand else None
            if chat['title'] == 'Новый чат':
                title = question
                if snapshot:
                    street = STREET_TITLES[snapshot['street']]
                    hero, opponent = snapshot['heroPosition'], snapshot['opponentPosition']
                    title = f'{street} {hero} против {opponent}' if hero and opponent else f'Разбор раздачи · {street}'
                cur.execute('UPDATE chats SET title=%s WHERE id=%s', (short_title(title), chat['id']))
            cur.execute('SELECT role,text,status FROM messages WHERE chat_id=%s AND hand_id <=> %s'
                        ' AND id<%s ORDER BY id DESC LIMIT 12', (chat['id'], hand_id, message_id))
            history = [{'role': 'assistant' if row['role'] == 'bot' else 'user', 'content': row['text'][:1500]} for row in reversed(cur.fetchall()) if row['role'] == 'bot' or row['status'] == 'done']
            while sum(len(row['content']) for row in history) > 8000:
                history.pop(0)
            hand_state = snapshot.get('analysis') if snapshot else None
            if hand_state is None:
                hand_state = self.load_hand_state(cur, chat['id'], message_id, hand_id)
            if snapshot and not hand_state['street'] and not snapshot.get('fromText'):
                hand_state = asdict(parse(describe_table(snapshot)))
            return {'lease': lease, 'message_id': message_id, 'hand_id': hand_id, 'hand': hand,
                    'question': question, 'history': history, 'style': decode_json(chat['style']),
                    'hand_state': hand_state}

    def turn_response(self, chat, user_message, reply, hand):
        response = {'userMessage': self.message(user_message), 'message': self.message(reply), 'chat': self.chat(chat)}
        if hand:
            response['hand'] = self.hand(hand['public_id'], decode_json(hand['state']))
        return response

    def finish_turn(self, user, public_id, turn, result=None):
        from pokerbench import describes_table, load_hand, parse
        from table_input import text_table_state

        with self.db.transaction() as cur:
            chat = self.owned(cur, user, public_id, True)
            if chat['pending_token'] != turn['lease']:
                raise ApiError(409, 'Запрос устарел. Обновите переписку.')
            cur.execute('UPDATE chats SET pending_token=NULL,pending_message=NULL,pending_since=NULL,updated_at=UTC_TIMESTAMP(6) WHERE id=%s', (chat['id'],))
            if result is None:
                cur.execute("UPDATE messages SET status='error' WHERE id=%s", (turn['message_id'],))
                return None
            hand = turn['hand']
            hand_id = turn['hand_id']
            analysis = result.get('hand_state')
            if analysis is not None:
                parsed = load_hand(analysis)
                snapshot = decode_json(hand['state']) if hand else None
                if hand is None and not parsed.unsupported:
                    current = parse(turn['question'])
                    if describes_table(turn['question'], current):
                        snapshot = text_table_state(parsed)
                        snapshot['analysis'] = analysis
                        hand_public_id = str(uuid.uuid4())
                        state = json.dumps(snapshot, ensure_ascii=False)
                        cur.execute('INSERT INTO hands(chat_id,public_id,state) VALUES(%s,%s,%s)',
                                    (chat['id'], hand_public_id, state))
                        hand_id = cur.lastrowid
                        hand = {'id': hand_id, 'public_id': hand_public_id, 'state': state}
                        cur.execute('UPDATE messages SET hand_id=%s WHERE id=%s', (hand_id, turn['message_id']))
                elif hand and not parsed.unsupported and (parsed.holding or parsed.holding_class or parsed.street):
                    if snapshot.get('fromText'):
                        snapshot = text_table_state(parsed)
                    snapshot['analysis'] = analysis
                    state = json.dumps(snapshot, ensure_ascii=False)
                    cur.execute('UPDATE hands SET state=%s WHERE id=%s', (state, hand_id))
                    hand = {**hand, 'state': state}
            reply_id = str(uuid.uuid4())
            cur.execute("INSERT INTO messages(chat_id,hand_id,client_id,reply_to,role,text,status,sources)"
                        " VALUES(%s,%s,%s,%s,'bot',%s,%s,%s)",
                        (chat['id'], hand_id, reply_id, turn['message_id'], result['answer'],
                         result['status'], json.dumps(result['sources'], ensure_ascii=False)))
            if 'style' in result:
                cur.execute('UPDATE chats SET style=%s WHERE id=%s', (json.dumps(result['style']), chat['id']))
            if hand_id is None:
                hand_state = json.dumps(result.get('hand_state', turn['hand_state']))
                cur.execute('INSERT INTO chat_hand_states(chat_id,state) VALUES(%s,%s)'
                            ' ON DUPLICATE KEY UPDATE state=%s', (chat['id'], hand_state, hand_state))
            cur.execute("UPDATE messages SET status='done' WHERE id=%s", (turn['message_id'],))
            cur.execute('SELECT * FROM messages WHERE id=%s', (turn['message_id'],))
            question = cur.fetchone()
            reply = {'client_id': reply_id, 'role': 'bot', 'text': result['answer'],
                     'sources': result['sources'], 'status': result['status']}
            return self.turn_response(self.owned(cur, user, public_id), question, reply, hand)
