import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))

from pokerbench import analyse, situation, parse, lookup
from rag import RAG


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
