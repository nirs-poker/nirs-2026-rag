"""Shared authenticated HTTP application for local HTTP and Passenger."""
import os
import re
from urllib.parse import parse_qs
from auth import Auth, public_user
from conversation import conversation_options
from rag import ModelError
from storage import ApiError, Store
from table_input import TABLE_CLARIFICATION


class Service:
    def __init__(self, db, rag):
        self.db, self.rag = db, rag
        self.auth, self.store = Auth(db), Store(db)

    def dispatch(self, environ, payload=None):
        method, path = environ['REQUEST_METHOD'], environ.get('PATH_INFO', '/')
        mutation = method not in ('GET', 'HEAD')
        if mutation:
            origin = environ.get('HTTP_ORIGIN')
            allowed = os.getenv('APP_ORIGINS', 'https://nirs.ukidoshi.store').split(',')
            if origin and origin not in [value.strip() for value in allowed]:
                raise ApiError(403, 'Недопустимый источник запроса.')
            if not isinstance(payload, dict):
                raise ApiError(400, 'Ожидается JSON-объект.')
        if method == 'POST' and path in ('/api/auth/register', '/api/auth/login'):
            result, header = self.auth.start(payload, path.endswith('register'), environ.get('REMOTE_ADDR', ''))
            return 201 if path.endswith('register') else 200, result, [header]
        if path == '/api/ready' and method == 'GET':
            with self.db.transaction() as cur:
                cur.execute('SELECT version FROM schema_migrations ORDER BY version LIMIT 1')
                if not cur.fetchone():
                    raise ApiError(503, 'Миграции не применены.')
            return 200, {'status': 'ok'}, []
        user = self.auth.require(environ, mutation)
        if path == '/api/me':
            if method == 'GET':
                return 200, {'user': public_user(user), 'csrfToken': user['csrf_token']}, []
            if method == 'PATCH' and type(payload.get('highlightTerms')) is bool:
                with self.db.transaction() as cur:
                    cur.execute('UPDATE users SET highlight_terms=%s WHERE id=%s', (payload['highlightTerms'], user['id']))
                user['highlight_terms'] = payload['highlightTerms']
                return 200, {'user': public_user(user)}, []
        if path == '/api/auth/logout' and method == 'POST':
            result, header = self.auth.logout(environ)
            return 200, result, [header]
        query = parse_qs(environ.get('QUERY_STRING', ''), max_num_fields=10)
        before = query.get('before', [None])[0]
        try:
            limit = int(query.get('limit', ['30' if path == '/api/chats' else '50'])[0])
        except ValueError as error:
            raise ApiError(400, 'Некорректный размер страницы.') from error
        if path == '/api/chats':
            if method == 'GET':
                return 200, self.store.list_chats(user['id'], before, limit), []
            if method == 'POST':
                return 201, self.store.create_chat(user['id'], payload.get('id'), payload.get('title', 'Новый чат')), []
        match = re.fullmatch(r'/api/chats/([^/]+)(/messages)?', path)
        if match:
            chat_id, messages = match.groups()
            if method == 'GET':
                return 200, self.store.get_chat(user['id'], chat_id, before, limit), []
            if not messages and method == 'PATCH':
                if set(payload) - {'title', 'style'} or not payload:
                    raise ApiError(400, 'Некорректные поля чата.')
                return 200, self.store.change_chat(user['id'], chat_id, payload.get('title'), payload.get('style')), []
            if not messages and method == 'DELETE':
                return 200, self.store.change_chat(user['id'], chat_id, delete=True), []
            if messages and method == 'POST':
                turn = self.store.begin_turn(user['id'], chat_id, payload.get('request_id'), payload.get('text'),
                                             table=payload.get('table'), selected_hand=payload.get('hand_id'))
                if 'cached' in turn:
                    return 200, turn['cached'], []
                question = turn['question']
                from_table_only = turn['hand_id'] is not None and question.startswith((TABLE_CLARIFICATION, 'Новая раздача. ' + TABLE_CLARIFICATION))
                attached = {'raw_question': payload['text']} if turn['hand_id'] is not None else {}
                try:
                    result = self.rag.ask(question.strip(), history=[] if from_table_only else turn['history'],
                                          style=turn['style'], hand_state={} if from_table_only else turn['hand_state'],
                                          **attached)
                except Exception:
                    self.store.finish_turn(user['id'], chat_id, turn)
                    raise
                return 200, self.store.finish_turn(user['id'], chat_id, turn, result), []
        if path in ('/ask', '/api/ask') and method == 'POST':
            # Compatibility API remains authenticated, but does not create chat records.
            from storage import text
            question = text(payload.get('question'), 1500)
            return 200, self.rag.ask(question, **conversation_options(payload)), []
        raise ApiError(404, 'Маршрут не найден.')

    def handle(self, environ, payload=None):
        try:
            return self.dispatch(environ, payload)
        except ApiError as error:
            return error.status, {'status': 'error', 'error': error.message}, []
        except ValueError:
            return 400, {'status': 'error', 'error': 'Некорректные данные запроса.'}, []
        except ModelError as error:
            return 502, {'status': 'error', 'error': str(error)}, []
        except Exception:
            # SQL, connection strings and secrets must not reach clients.
            return 503, {'status': 'error', 'error': 'Сервис временно недоступен. Повторите запрос.'}, []
