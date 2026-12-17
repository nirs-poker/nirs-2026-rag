"""Opt-in integration tests. Only TEST_DB_NAME ending in _test may be modified."""
import hashlib
import json
import os
import sys
import unittest
import uuid
from pathlib import Path
from unittest.mock import Mock, patch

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
            self.assertEqual(cur.fetchone()['n'], 3)

    def test_table_uses_the_text_answer_and_saves_one_hand(self):
        from rag import RAG
        from retrieval import BM25

        self.service.rag = RAG(BM25([]), Mock())
        manual_chat, table_chat = self.chat(), self.chat()
        manual_path = f'/api/chats/{manual_chat}/messages'
        table_path = f'/api/chats/{table_chat}/messages'
        manual = self.request('POST', manual_path, {
            'request_id': str(uuid.uuid4()),
            'text': 'У меня Ah Kd, на ривере доска Jc Jh 4s 4d As, я IP, банк 21 ББ. Соперник чек. Что делать?',
        })
        self.assertEqual(manual[0], 200, manual[1])
        table = {'id': str(uuid.uuid4()), 'state': {
            'cards': ['Ah', 'Kd', 'Jc', 'Jh', '4s', '4d', 'As'], 'street': 'river',
            'heroPosition': 'HJ', 'opponentPosition': 'BB', 'potBb': 21, 'bigBlind': 2,
            'bigBlindUnit': 'initial_bb', 'anteBb': 0, 'heroStackBb': 100, 'opponentStackBb': 80,
        }}
        payload = {'request_id': str(uuid.uuid4()), 'text': 'Соперник чек. Что делать?', 'table': table}
        invalid_table = {**table, 'state': {**table['state'], 'bigBlind': 0.5}}
        self.assertEqual(self.request('POST', table_path, {**payload, 'table': invalid_table})[0], 400)
        from_table = self.request('POST', table_path, payload)
        self.assertEqual(from_table[0], 200, from_table[1])
        self.assertEqual(from_table[1]['message']['text'], manual[1]['message']['text'])
        self.assertEqual(from_table[1]['message']['sources'], manual[1]['message']['sources'])
        self.assertEqual([source['id'] for source in from_table[1]['message']['sources']], ['PB-river-0'])
        self.assertEqual(from_table[1]['chat']['title'], 'Ривер HJ против BB')
        self.assertEqual(from_table[1]['hand']['id'], table['id'])
        self.assertIn('большой блайнд 2 начальных ББ', from_table[1]['userMessage']['text'])
        step = self.request('GET', f'/api/chats/{table_chat}')[1]['hands'][0]['steps'][0]
        self.assertEqual((step['bigBlindInInitialBb'], step['hero'], step['opponent'], step['pot']),
                         (2, '100 нач. ББ', '80 нач. ББ', 21))
        retry = {'request_id': payload['request_id'], 'text': from_table[1]['userMessage']['text']}
        self.assertEqual(self.request('POST', table_path, retry)[1], from_table[1])

        table['state']['potBb'] = 22
        continued = self.request('POST', table_path, {
            'request_id': str(uuid.uuid4()), 'text': 'А если банк 22 ББ?',
            'table': {**table, 'includeContext': False},
        })
        self.assertEqual(continued[0], 200, continued[1])
        self.assertEqual(continued[1]['userMessage']['text'], 'А если банк 22 ББ?')

        with self.db.transaction() as cur:
            cur.execute('SELECT h.id,h.state FROM hands h JOIN chats c ON c.id=h.chat_id WHERE c.public_id=%s', (table_chat,))
            hands = cur.fetchall()
            self.assertEqual(len(hands), 1)
            state = json.loads(hands[0]['state'])
            self.assertEqual(state.pop('analysis')['pot'], 22)
            self.assertEqual(state, table['state'])
            cur.execute('SELECT m.hand_id FROM messages m JOIN chats c ON c.id=m.chat_id WHERE c.public_id=%s', (table_chat,))
            self.assertEqual([row['hand_id'] for row in cur.fetchall()], [hands[0]['id']] * 4)
            cur.execute('SELECT m.hand_id FROM messages m JOIN chats c ON c.id=m.chat_id WHERE c.public_id=%s', (manual_chat,))
            ids = [row['hand_id'] for row in cur.fetchall()]
            self.assertIsNotNone(ids[0])
            self.assertEqual(ids, [ids[0], ids[0]])

    def test_saved_table_reopens_and_keeps_followups_in_its_thread(self):
        from rag import RAG
        from retrieval import BM25

        self.service.rag = RAG(BM25([]), Mock())
        chat_path = '/api/chats/' + self.chat()
        hand_id = str(uuid.uuid4())
        table = {'id': hand_id, 'state': {
            'cards': ['As', 'Ah', None, None, None, None, None], 'street': 'preflop',
            'heroPosition': 'BTN', 'opponentPosition': 'UTG', 'potBb': 0, 'bigBlind': 10,
            'anteBb': 0, 'heroStackBb': 50, 'opponentStackBb': 50,
        }}

        def send(question, **extra):
            status, body, _ = self.request('POST', chat_path + '/messages', {
                'request_id': str(uuid.uuid4()), 'text': question, **extra})
            self.assertEqual(status, 200, body)
            return body

        first = send('Привет, у меня два короля, соперник олл-ин. Что делать?', table=table)
        self.assertEqual(first['chat']['title'], 'Префлоп BTN против UTG')
        self.assertNotIn('короля', first['userMessage']['text'])
        self.assertIn('сбросили ли все до вашего хода на баттоне', first['message']['text'])
        loaded = self.request('GET', chat_path)[1]
        self.assertEqual(loaded['selectedHandId'], hand_id)
        self.assertEqual(loaded['messages'], [])
        self.assertEqual(loaded['hands'][0]['cards'], ['As', 'Ah'])
        self.assertEqual(loaded['hands'][0]['messages'], [first['userMessage'], first['message']])

        followup = send('Банк 3 ББ. Соперник колл.', hand_id=hand_id)
        self.assertEqual(followup['hand']['id'], hand_id)
        self.assertNotIn('уточните текущий банк', followup['message']['text'])
        self.assertNotIn('уточните последнее действие', followup['message']['text'])
        self.assertNotIn('сбросили ли все', followup['message']['text'])
        wrong_chat = f'/api/chats/{self.chat()}/messages'
        self.assertEqual(self.request('POST', wrong_chat, {
            'request_id': str(uuid.uuid4()), 'text': 'чек', 'hand_id': hand_id})[0], 404)

        self.service.rag = self.rag
        general = send('Что такое банк в покере?')
        self.assertEqual(self.rag.ask.call_args.kwargs['history'], [])
        loaded = self.request('GET', chat_path)[1]
        self.assertEqual(len(loaded['hands']), 1)
        self.assertEqual(len(loaded['hands'][0]['messages']), 4)
        self.assertEqual(loaded['messages'][0]['afterHandId'], hand_id)
        self.assertEqual(loaded['messages'][0]['id'], general['userMessage']['id'])

    def test_long_theory_question_preserves_original_text_and_selected_table(self):
        from rag import LLM, RAG
        from retrieval import BM25, load_chat_corpus

        model = LLM('https://example.invalid/v1', 'test-model', 'test-key')
        self.service.rag = RAG(BM25(load_chat_corpus()), model)
        path = f'/api/chats/{self.chat()}/messages'
        table = {'id': str(uuid.uuid4()), 'state': {
            'cards': ['As', 'Ah', None, None, None, None, None], 'street': 'preflop',
            'heroPosition': 'BTN', 'opponentPosition': 'BB', 'potBb': 1.5, 'bigBlind': 1,
            'anteBb': None, 'heroStackBb': 70, 'opponentStackBb': 25,
        }}

        def send(question, **extra):
            status, body, _ = self.request('POST', path, {
                'request_id': str(uuid.uuid4()), 'text': question, **extra,
            })
            self.assertEqual(status, 200, body)
            return body

        opening = send('Что делать?', table=table)
        self.assertIn('сбросили ли все', opening['message']['text'])
        last_hand = send('колл', hand_id=table['id'])['hand']
        self.assertEqual(last_hand['steps'][0]['opponentAction'], 'Колл')
        question = 'Чем тёрн отличается от ривера и кто первым ходит на этих улицах?'
        plan = {'poker': 'Кто ходит первым на тёрне и ривере?', 'general': ''}
        reply = {'supported': True, 'answer': 'Тёрн — четвёртая общая карта, ривер — пятая.', 'sources': ['D27']}
        with patch.object(LLM, 'complete', side_effect=[plan, reply] * 3) as complete:
            general = send(question)
            selected = send(question, hand_id=table['id'])
            with_snapshot = send(question, table={**table, 'includeContext': False})
        for result in (general, selected, with_snapshot):
            self.assertEqual(result['userMessage']['text'], question)
            self.assertEqual(result['message']['text'], reply['answer'])
            self.assertEqual([source['id'] for source in result['message']['sources']], ['D27'])
        self.assertNotIn('hand', general)
        self.assertEqual(selected['hand'], last_hand)
        self.assertEqual(with_snapshot['hand'], last_hand)
        for call in complete.call_args_list[::2]:
            payload = json.loads(call.args[0][-1]['content'])
            self.assertIsNone(payload['active_hand'])
            self.assertEqual(payload['question'], question)
        for call in complete.call_args_list[1::2]:
            payload = json.loads(call.args[0][-1]['content'])
            self.assertEqual(payload['question'], 'ч' + question[1:])

    def test_conflicting_description_uses_table_and_asks_for_missing_action(self):
        from rag import RAG
        from retrieval import BM25

        self.service.rag = RAG(BM25([]), Mock())
        path = f'/api/chats/{self.chat()}/messages'
        table = {'id': str(uuid.uuid4()), 'state': {
            'cards': ['Ah', 'Kd', 'Jc', 'Jh', '4s', '4d', 'As'], 'street': 'river',
            'heroPosition': 'HJ', 'opponentPosition': 'BB', 'potBb': 21, 'bigBlind': 20,
            'anteBb': 0, 'heroStackBb': 100, 'opponentStackBb': 100,
        }, 'includeContext': False}

        def send(question, snapshot=None):
            payload = {'request_id': str(uuid.uuid4()), 'text': question, 'table': snapshot}
            status, body, _ = self.request('POST', path, payload)
            self.assertEqual(status, 200, body)
            return body

        send('У меня 2c 3c на ривере, доска Jc Jh 4s 4d As, я OOP, банк 9 ББ, соперник рейз до 5 ББ. Что делать?')
        conflict = send('Я на BTN, банк 90 ББ. Соперник рейз до 50 ББ. Что делать?', table)
        self.assertIn('я IP', conflict['userMessage']['text'])
        self.assertIn('банк 21 ББ', conflict['userMessage']['text'])
        self.assertNotIn('BTN', conflict['userMessage']['text'])
        self.assertNotIn('рейз', conflict['userMessage']['text'])
        self.assertIn('уточните последнее действие соперника', conflict['message']['text'])
        self.assertEqual(conflict['message']['sources'], [])
        clarified = send('чек', table)
        self.assertEqual([source['id'] for source in clarified['message']['sources']], ['PB-river-0'])

    def test_hand_state_survives_history_window_and_resets_per_chat(self):
        from rag import RAG
        from retrieval import BM25

        self.service.rag = RAG(BM25([]), Mock())
        chat = self.chat()
        other = self.chat()

        def ask(chat_id, question, hand=None):
            status, body, _ = self.request('POST', f'/api/chats/{chat_id}/messages',
                                           {'text': question, 'request_id': str(uuid.uuid4()), 'hand_id': hand})
            self.assertEqual(status, 200, body)
            return body['message']

        setup = 'У меня Ah Kd, на ривере доска Jc Jh 4s 4d As, банк 21 ББ, я IP, соперник чек. Что делать?'
        self.assertEqual(ask(chat, setup)['sources'][0]['id'], 'PB-river-0')
        hand = self.request('GET', f'/api/chats/{chat}')[1]['hands'][0]['id']
        for _ in range(13):
            ask(chat, 'Какая завтра погода?', hand)
        followup = ask(chat, 'А если банк 22 ББ?', hand)
        self.assertEqual(followup['sources'][0]['id'], 'PB-river-0')
        self.assertEqual(ask(other, 'А если банк 22 ББ?')['sources'], [])
        self.assertIn('новая раздача', ask(chat, 'Новая раздача')['text'].lower())
        self.assertEqual(ask(chat, 'А если банк 22 ББ?')['sources'], [])

    def test_text_situation_creates_table_and_asks_for_bank_after_raise(self):
        from rag import RAG
        from retrieval import BM25

        self.service.rag = RAG(BM25([]), Mock())
        chat_path = '/api/chats/' + self.chat()

        def send(question, hand=None):
            status, body, _ = self.request('POST', chat_path + '/messages', {
                'request_id': str(uuid.uuid4()), 'text': question, 'hand_id': hand})
            self.assertEqual(status, 200, body)
            return body

        self.assertNotIn('hand', send('Реши уравнение x + 2 = 4'))
        opening = send('У меня АК одномастные, я на BB соперник на SB общий банк 3 ББ от малого и большого баланда, '
                       'у меня 30ББ у соперника 60ББ, соперник сделал рейз 20 ББ, моё действие')
        hand = opening['hand']
        self.assertEqual((hand['holdingClass'], hand['cards'], hand['street']), ('AKs', [None, None], 'preflop'))
        self.assertEqual((hand['heroPosition'], hand['opponentPosition']), ('BB', 'SB'))
        self.assertEqual(hand['steps'][0]['opponentAction'], 'Рейз 20 ББ')
        self.assertIn('банк в ББ после действия соперника', opening['message']['text'])
        self.assertIn('после действия соперника', send('Реши', hand['id'])['message']['text'])
        invalid = send('3', hand['id'])
        self.assertIn('Банк 3 ББ меньше указанной ставки 20 ББ.', invalid['message']['text'])
        self.assertEqual(invalid['hand']['holdingClass'], 'AKs')
        continued = send('22', hand['id'])
        self.assertEqual(continued['hand']['steps'][0]['pot'], 22)
        self.assertEqual(continued['hand']['holdingClass'], 'AKs')
        self.assertTrue(continued['message']['sources'])
        refusal = send('Реши уравнение x + 2 = 4', hand['id'])
        self.assertEqual(refusal['message']['text'], 'Я отвечаю на вопросы по техасскому холдему.')
        loaded = self.request('GET', chat_path)[1]
        self.assertEqual(loaded['selectedHandId'], hand['id'])
        self.assertEqual(len(loaded['hands'][0]['messages']), 10)

    def test_button_against_big_blind_requires_earlier_actions(self):
        from rag import RAG
        from retrieval import BM25

        self.service.rag = RAG(BM25([]), Mock())
        chat_path = '/api/chats/' + self.chat()
        table = {'id': str(uuid.uuid4()), 'state': {
            'cards': ['As', 'Ah', None, None, None, None, None], 'street': 'preflop',
            'heroPosition': 'BTN', 'opponentPosition': 'BB', 'potBb': None, 'bigBlind': None,
            'bigBlindUnit': 'initial_bb', 'anteBb': None, 'heroStackBb': 70, 'opponentStackBb': 25,
        }}
        status, first, _ = self.request('POST', chat_path + '/messages', {
            'request_id': str(uuid.uuid4()), 'text': 'реши', 'table': table})
        self.assertEqual(status, 200, first)
        self.assertFalse(first['message']['sources'])
        self.assertIn('сбросили ли все', first['message']['text'])
        self.assertIsNone(first['hand']['steps'][0]['pot'])
        status, confirmed, _ = self.request('POST', chat_path + '/messages', {
            'request_id': str(uuid.uuid4()), 'text': 'все до меня скинули', 'hand_id': table['id']})
        self.assertEqual(status, 200, confirmed)
        self.assertTrue(confirmed['message']['sources'])
        self.assertIn('Карты As Ah', confirmed['message']['text'])
        loaded = self.request('GET', chat_path)[1]['hands'][0]
        self.assertEqual((loaded['heroPosition'], loaded['opponentPosition']), ('BTN', 'BB'))
        self.assertEqual((loaded['steps'][0]['pot'], loaded['steps'][0]['opponentAction']), (1.5, 'Ещё не ходил'))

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
