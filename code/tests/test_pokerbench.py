import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))

from pokerbench import analyse, situation, parse, lookup
from rag import LLM, RAG


RIVER = "У меня Ah Kd, на ривере доска Jc Jh 4s 4d As, банк 21 ББ, я IP, соперник чек. Что делать?"


class PokerBenchTests(unittest.TestCase):
    def test_real_postflop_decision_without_llm(self):
        index, model = Mock(), Mock()
        result = RAG(index, model).ask(RIVER)
        self.assertEqual(result["status"], "ok")
        self.assertIn("чек", result["answer"])
        self.assertIn("PB-river-0", [source["id"] for source in result["sources"]])
        index.search.assert_not_called()
        model.answer.assert_not_called()

    def test_real_preflop_decision_with_reference_line(self):
        question = ("У меня Ah Kc на префлопе, я HJ, банк 115,5 ББ, соперник олл-ин. "
                    "Линия: HJ/2.0bb/CO/6.5bb/BTN/call/BB/allin. Что делать?")
        result = analyse(question, [])
        self.assertEqual(result["status"], "ok")
        self.assertIn("Совпадение по полям", result["answer"])
        self.assertIn("фолд", result["answer"])

    def test_followup_preserves_hand_and_ignores_assistant_claims(self):
        history = [{"role": "user", "content": RIVER},
                   {"role": "assistant", "content": "У меня 2c 3c, банк 200."}]
        hand = situation("А если банк 22,5 ББ?", history)
        self.assertEqual((hand.holding, hand.pot, hand.move), (("Ah", "Kd"), 22.5, ("check", None)))

    def test_next_street_requires_new_action_and_pot(self):
        history = [{"role": "user", "content":
                    "У меня Ah Kd на флопе Jc Jh 4s, банк 21 ББ, соперник чек. Что делать?"}]
        hand = situation("А на тёрне 4d?", history)
        self.assertEqual(hand.board, ("Jc", "Jh", "4s", "4d"))
        self.assertIsNone(hand.pot)
        self.assertIsNone(hand.move)
        self.assertEqual(analyse("А на тёрне 4d?", history)["status"], "no_sources")

    def test_invalid_or_incomplete_situation_never_calls_lookup(self):
        with patch("pokerbench.lookup") as find:
            self.assertIn("дважды", analyse(RIVER.replace("Jc", "Ah"), [])["answer"])
            self.assertIn("доску", analyse("У меня Ah Kd на ривере. Что делать?", [])["answer"])
            self.assertIsNone(analyse("Что такое кикер?", []))
            find.assert_not_called()

    def test_decimal_bet_and_new_hand_context(self):
        hand = parse("Соперник поставил 4.5 ББ")
        self.assertEqual(hand.move, ("bet", 4.5))
        history = [{"role": "user", "content": RIVER}]
        fresh = situation("Новая раздача, у меня Ah Kd. Что делать?", history)
        self.assertFalse(fresh.board)
        self.assertIsNone(fresh.pot)

    def test_russian_ranks_and_suits_are_read_without_inventing_cards(self):
        for wording, expected in (('туз 10', 'AT?'), ('У меня туз 10 одномастные', 'ATs'),
                                  ('У меня туз и десятка разномастные', 'ATo'), ('У меня АК', 'AK?'),
                                  ('У меня AQ', 'AQ?')):
            with self.subTest(wording=wording):
                parsed = parse(wording)
                self.assertEqual(parsed.holding_class, expected)
                self.assertFalse(parsed.holding)
        self.assertFalse(parse('У меня 22 ББ').holding_class)
        parsed = parse('У меня пиковый туз и десятка червей, на флопе дама треф, восьмёрка бубен и двойка пик')
        self.assertEqual(parsed.holding, ('As', 'Th'))
        self.assertEqual(parsed.board, ('Qc', '8d', '2s'))

    def test_number_for_bank_does_not_pass_the_hand_to_the_model(self):
        setup = 'У меня AKs на префлопе, я BB, соперник SB. Банк 3 ББ от малого и большого блайнда. Соперник сделал рейз 20 ББ.'
        first = analyse(setup, [])
        history = [{'role': 'assistant', 'content': first['answer']}]
        rag = RAG(Mock(), LLM('http://localhost', 'test', 'mock-only'))
        with patch.object(LLM, 'plan_turn') as planner, patch.object(LLM, 'answer') as model:
            invalid = rag.ask('3', history=history, hand_state=first['hand_state'], raw_question='3')
            self.assertIn('банк 3 бб меньше', invalid['answer'].lower())
            self.assertEqual(invalid['hand_state']['holding_class'], 'AKs')
            self.assertEqual(invalid['sources'], [])
            history.append({'role': 'assistant', 'content': invalid['answer']})
            accepted = rag.ask('22', history=history, hand_state=invalid['hand_state'], raw_question='22')
            self.assertEqual((accepted['hand_state']['pot'], accepted['hand_state']['holding_class']), (22, 'AKs'))
            self.assertTrue(accepted['sources'])
            self.assertNotIn('AQ', accepted['answer'])
            planner.assert_not_called()
            model.assert_not_called()

    def test_first_action_uses_opening_rows_and_distinguishes_turn_from_no_action(self):
        prefix = 'У меня AKs на префлопе, я SB, соперник BB, банк 1.5 ББ. '
        for wording in ('Соперник пока ничего не делал', 'Я первым начинаю', 'Никто до меня не ставил'):
            with self.subTest(wording=wording):
                output = analyse(prefix + wording, [])
                self.assertEqual(output['hand_state']['move'], ('first', None))
                self.assertIn('Линия до первого хода', output['answer'])
        pending = analyse(prefix + 'Моё слово.', [])
        self.assertIsNone(pending['hand_state']['move'])
        self.assertIn('уточните последнее действие', pending['answer'])
        ambiguous = analyse(prefix + 'Хожу первым, но соперник сделал рейз 2 ББ.', [])
        self.assertIn('Уточните порядок действий', ambiguous['answer'])

    def test_semantic_first_action_uses_only_the_poker_part(self):
        state = analyse('У меня AKs на префлопе, я SB, соперник BB, банк 1.5 ББ.', [])['hand_state']
        model = LLM('http://localhost', 'test', 'mock-only')
        rag = RAG(Mock(), model)
        wording = 'До моего решения оппонент никак не обозначился'
        with patch.object(LLM, 'complete', return_value={'poker': wording, 'general': '', 'first_action': wording}):
            result = rag.ask(wording, history=[], hand_state=state, raw_question=wording)
            self.assertEqual(result['hand_state']['move'], ('first', None))
        mixed = wording + ', а ещё код к этому напиши'
        with patch.object(LLM, 'complete', return_value={'poker': wording, 'general': 'код к этому напиши', 'first_action': wording}):
            self.assertIn('Я отвечаю на вопросы по техасскому холдему', rag.ask(mixed, history=[], hand_state=state, raw_question=mixed)['answer'])

    def test_selected_table_with_missing_action_does_not_depend_on_theory_filter(self):
        user = 'Вот такая ситуация на столе, соперник на BB я на SB, мое слово что делать'
        question = 'На префлопе, у меня As Ah, я SB, место второго игрока BB, банк 3 ББ.\n' + user
        rag = RAG(Mock(), LLM('http://localhost', 'test', 'mock-only'))
        with patch.object(LLM, 'plan_turn', return_value='') as filtering:
            answer = rag.ask(question, history=[], hand_state={}, raw_question=user)
            filtering.assert_not_called()
        self.assertIn('уточните последнее действие соперника', answer['answer'])
