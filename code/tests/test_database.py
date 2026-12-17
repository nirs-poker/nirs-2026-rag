"""Opt-in integration tests. Only TEST_DB_NAME ending in _test may be modified."""
import hashlib
import os
import sys
import unittest
import uuid
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from storage import Database, Store, ApiError
from service import Service
from rag import ModelError


@unittest.skipUnless(os.getenv('TEST_DB_NAME'), 'Set TEST_DB_NAME to an isolated MySQL database ending in _test')
class DatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        name = os.environ['TEST_DB_NAME']
        if not name.endswith('_test'):
            raise RuntimeError('Refusing to modify a non-test database')
        cls.db = Database.from_env()
        cls.db.config['database'] = name
        cls.db.migrate()
        cls.db.migrate()

    def setUp(self):
        self.rag = Mock()
        self.rag.ask.return_value = {'answer': 'Ответ по документу', 'status': 'ok', 'sources': [{'fragment_id': 'D01'}]}
        self.service = Service(self.db, self.rag)
        self.email = str(uuid.uuid4()) + '@example.test'
        self.password = 'test-password-123'
        self.user, self.cookie, self.csrf = self.register(self.email)

    def tearDown(self):
        with self.db.transaction() as cur:
            cur.execute("DELETE FROM users WHERE email LIKE %s", ('%@example.test',))
            cur.execute('DELETE FROM auth_attempts')

    def request(self, method, path, body=None, cookie=None, csrf=None, query='', origin=None):
        env = {'REQUEST_METHOD': method, 'PATH_INFO': path, 'QUERY_STRING': query,
               'HTTP_COOKIE': cookie if cookie is not None else getattr(self, 'cookie', ''),
               'HTTP_X_CSRF_TOKEN': csrf if csrf is not None else getattr(self, 'csrf', ''),
               'REMOTE_ADDR': '127.0.0.1'}
        if origin: env['HTTP_ORIGIN'] = origin
        return self.service.handle(env, body if body is not None else {})

    def register(self, email):
        status, result, headers = self.request('POST', '/api/auth/register', {
            'name': 'Тест', 'email': email, 'password': self.password,
            'confirmation': self.password, 'consent': True})
        self.assertEqual(status, 201, result)
        cookie = dict(headers)['Set-Cookie']
        self.assertIn('HttpOnly', cookie)
        self.assertIn('SameSite=Lax', cookie)
        return result['user'], cookie.split(';')[0], result['csrfToken']

    def chat(self):
        public_id = str(uuid.uuid4())
        status, body, _ = self.request('POST', '/api/chats', {'id': public_id})
        self.assertEqual(status, 201, body)
        return public_id

    def test_auth_csrf_logout_expiry(self):
        self.assertEqual(self.request('GET', '/api/me', cookie='')[0], 401)
        self.assertEqual(self.request('POST', '/api/chats', {'id': str(uuid.uuid4())}, csrf='bad')[0], 403)
        self.assertEqual(self.request('POST', '/api/chats', {}, origin='https://evil.test')[0], 403)
        with self.db.transaction() as cur:
            cur.execute('SELECT password_hash FROM users WHERE id=%s', (self.user['id'],))
            self.assertNotIn(self.password, cur.fetchone()['password_hash'])
        status, _, _ = self.request('POST', '/api/auth/login', {'email': self.email.upper(), 'password': self.password})
        self.assertEqual(status, 200)
        self.assertEqual(self.request('POST', '/api/auth/login', {'email': self.email, 'password': 'wrong'})[0], 401)
        self.assertEqual(self.request('POST', '/api/auth/logout')[0], 200)
        self.assertEqual(self.request('GET', '/api/me')[0], 401)
        status, _, headers = self.request('POST', '/api/auth/login', {'email': self.email, 'password': self.password})
        self.assertEqual(status, 200)
        expired_cookie = dict(headers)['Set-Cookie'].split(';')[0]
        with self.db.transaction() as cur:
            cur.execute('UPDATE sessions SET expires_at=UTC_TIMESTAMP()-INTERVAL 1 SECOND WHERE user_id=%s', (self.user['id'],))
        self.assertEqual(self.request('GET', '/api/me', cookie=expired_cookie)[0], 401)

    def test_migration_checksum(self):
        with self.db.transaction() as cur:
            cur.execute('SELECT version,checksum FROM schema_migrations LIMIT 1')
            original = cur.fetchone()
            cur.execute('UPDATE schema_migrations SET checksum=%s WHERE version=%s', ('0' * 64, original['version']))
        try:
            with self.assertRaises(RuntimeError): self.db.migrate()
        finally:
            with self.db.transaction() as cur:
                cur.execute('UPDATE schema_migrations SET checksum=%s WHERE version=%s', (original['checksum'], original['version']))

    def test_owner_isolation_crud(self):
        chat = self.chat()
        _, other_cookie, other_csrf = self.register(str(uuid.uuid4()) + '@example.test')
        for method, suffix, body in [('GET', '', {}), ('PATCH', '', {'title': 'x'}), ('DELETE', '', {}), ('POST', '/messages', {'text': 'q', 'request_id': str(uuid.uuid4())})]:
            self.assertEqual(self.request(method, '/api/chats/' + chat + suffix, body, other_cookie, other_csrf)[0], 404)
        self.rag.ask.assert_not_called()
        self.assertEqual(self.request('PATCH', '/api/chats/' + chat, {'title': 'Переименован'})[0], 200)
        self.assertEqual(self.request('GET', '/api/chats/' + chat)[1]['title'], 'Переименован')
        self.assertEqual(self.request('DELETE', '/api/chats/' + chat)[0], 200)
        self.assertEqual(self.request('GET', '/api/chats/' + chat)[0], 404)

    def test_turn_persistence_idempotency_history_and_retry(self):
        chat = self.chat()
        path = '/api/chats/' + chat + '/messages'
        payload = {'text': 'Что такое кикер?', 'request_id': str(uuid.uuid4())}
        first = self.request('POST', path, payload)
        self.assertEqual(first[0], 200, first[1])
        self.assertEqual(first[1]['message']['sources'], [{'fragment_id': 'D01'}])
        self.assertEqual(self.request('POST', path, payload)[1], first[1])
        self.assertEqual(self.rag.ask.call_count, 1)
        self.assertEqual(self.request('POST', path, {**payload, 'text': 'Другой вопрос'})[0], 409)
        # New service/connection sees persistent messages and supplies server-side context.
        self.service = Service(self.db, self.rag)
        self.assertEqual(len(self.request('GET', '/api/chats/' + chat)[1]['messages']), 2)
        second = {'text': 'А колл?', 'request_id': str(uuid.uuid4())}
        self.rag.ask.side_effect = ModelError('Модель недоступна')
        self.assertEqual(self.request('POST', path, second)[0], 502)
        self.assertEqual(self.request('GET', '/api/chats/' + chat)[1]['messages'][-1]['status'], 'error')
        self.rag.ask.side_effect = None
        self.assertEqual(self.request('POST', path, second)[0], 200)
        self.assertEqual(len(self.request('GET', '/api/chats/' + chat)[1]['messages']), 4)
        self.assertEqual(self.rag.ask.call_args.kwargs['history'][0]['content'], payload['text'])

    def test_lease_concurrency_and_recovery(self):
        store = Store(self.db)
        chat = self.chat()
        request_id = str(uuid.uuid4())
        turn = store.begin_turn(int(self.user['id']), chat, request_id, 'q')
        with self.assertRaises(ApiError) as error:
            store.begin_turn(int(self.user['id']), chat, request_id, 'q')
        self.assertEqual(error.exception.status, 409)
        with self.db.transaction() as cur:
            cur.execute('UPDATE chats SET pending_since=UTC_TIMESTAMP()-INTERVAL 6 MINUTE WHERE public_id=%s', (chat,))
        new = store.begin_turn(int(self.user['id']), chat, request_id, 'q')
        with self.assertRaises(ApiError): store.finish_turn(int(self.user['id']), chat, turn, self.rag.ask.return_value)
        store.finish_turn(int(self.user['id']), chat, new, self.rag.ask.return_value)
        self.assertEqual(len(store.get_chat(int(self.user['id']), chat)['messages']), 2)

    def test_pagination_migrations_and_cleanup_cascade(self):
        for _ in range(5): self.chat()
        seen, cursor = [], ''
        for _ in range(3):
            result = self.request('GET', '/api/chats', query='limit=2' + ('&before=' + cursor if cursor else ''))[1]
            seen.extend(item['id'] for item in result['items'])
            cursor = result['nextCursor']
        self.assertEqual(len(seen), 5)
        self.assertEqual(len(set(seen)), 5)
        chat = seen[0]
        for _ in range(3):
            self.request('POST', '/api/chats/' + chat + '/messages', {'text': 'q', 'request_id': str(uuid.uuid4())})
        page = self.request('GET', '/api/chats/' + chat, query='limit=2')[1]
        older = self.request('GET', '/api/chats/' + chat, query='limit=2&before=' + page['messagesCursor'])[1]
        self.assertFalse(set(m['id'] for m in page['messages']) & set(m['id'] for m in older['messages']))
        self.assertEqual(self.request('GET', '/api/chats', query='before=garbage')[0], 400)
        self.request('DELETE', '/api/chats/' + chat)
        with self.db.transaction() as cur:
            cur.execute('SELECT COUNT(*) AS n FROM messages')
            self.assertEqual(cur.fetchone()['n'], 0)
            cur.execute('SELECT COUNT(*) AS n FROM schema_migrations')
            self.assertEqual(cur.fetchone()['n'], 2)

    def test_hand_state_survives_history_window_and_resets_per_chat(self):
        from rag import RAG
        from retrieval import BM25

        self.service.rag = RAG(BM25([]), Mock())
        chat = self.chat()
        other = self.chat()

        def ask(chat_id, question):
            status, body, _ = self.request('POST', f'/api/chats/{chat_id}/messages',
                                           {'text': question, 'request_id': str(uuid.uuid4())})
            self.assertEqual(status, 200, body)
            return body['message']

        setup = 'У меня Ah Kd, на ривере доска Jc Jh 4s 4d As, банк 21 ББ, я IP, соперник чек. Что делать?'
        self.assertEqual(ask(chat, setup)['sources'][0]['id'], 'PB-river-0')
        for _ in range(13):
            ask(chat, 'Какая завтра погода?')
        followup = ask(chat, 'А если банк 22 ББ?')
        self.assertEqual(followup['sources'][0]['id'], 'PB-river-0')
        self.assertEqual(ask(other, 'А если банк 22 ББ?')['sources'], [])
        self.assertIn('новая раздача', ask(chat, 'Новая раздача')['text'].lower())
        self.assertEqual(ask(chat, 'А если банк 22 ББ?')['sources'], [])

    def test_existing_chat_recovers_a_hand_older_than_recent_messages(self):
        from storage import Store

        chat = self.chat()
        user = int(self.user['id'])
        store = Store(self.db)
        setup = 'У меня Ah Kd, на ривере Jc Jh 4s 4d As, банк 21 ББ, я IP, соперник чек.'
        def save(question):
            turn = store.begin_turn(user, chat, str(uuid.uuid4()), question)
            store.finish_turn(user, chat, turn, self.rag.ask.return_value)

        save(setup)
        for _ in range(13):
            save('Что такое флеш?')
        with self.db.transaction() as cur:
            cur.execute('DELETE s FROM chat_hand_states s JOIN chats c ON c.id=s.chat_id WHERE c.public_id=%s', (chat,))
        turn = store.begin_turn(user, chat, str(uuid.uuid4()), 'А если банк 22 ББ?')
        self.assertEqual(tuple(turn['hand_state']['holding']), ('Ah', 'Kd'))
        self.assertEqual(turn['hand_state']['pot'], 21)
        self.assertFalse(any(row['content'] == setup for row in turn['history']))

    def test_login_throttle(self):
        for _ in range(10):
            self.assertEqual(self.request('POST', '/api/auth/login', {'email': self.email, 'password': 'bad'})[0], 401)
        self.assertEqual(self.request('POST', '/api/auth/login', {'email': self.email, 'password': 'bad'})[0], 429)


if __name__ == '__main__': unittest.main()
