"""Translate a saved table snapshot into the same text accepted by hand analysis."""
import math
import re
from decimal import Decimal

from conversation import is_theory_question
from pokerbench import (BOARD_SIZE, HERO_SEAT, POSTFLOP_ORDER, SEAT_PAIR, VILLAIN_SEAT,
                        matches_holding, normalized_seat, parse, postflop_position)
from storage import ApiError, identifier, text


STREET_NAMES = {"preflop": "префлопе", "flop": "флопе", "turn": "тёрне", "river": "ривере"}
STREET_TITLES = {"preflop": "Префлоп", "flop": "Флоп", "turn": "Тёрн", "river": "Ривер"}
TABLE_CLARIFICATION = "По данным стола: "
SHORT_MOVE = re.compile(
    r"(?:чек|колл?|бет|ставка|рейз|олл?[- ]?ин)(?:\s+(?:до\s+)?\d+(?:[.,]\d+)?\s*(?:бб|bb)?)?[.!]?",
    re.I,
)
STACK_MENTIONS = (
    ("heroStackBb", r"мой стек|у меня стек"),
    ("opponentStackBb", r"стек соперника|стек оппонента"),
    ("bigBlind", r"большой блайнд"),
    ("anteBb", r"анте"),
)
AMOUNTS = (
    ("potBb", "банк", " ББ"),
    ("heroStackBb", "мой стек", " ББ"),
    ("opponentStackBb", "стек второго игрока", " ББ"),
    ("bigBlind", "большой блайнд", ""),
    ("anteBb", "анте", " ББ"),
)
STATE_FIELDS = {"cards", "street", "heroPosition", "opponentPosition"} | {key for key, _, _ in AMOUNTS}
OPTIONAL_STATE_FIELDS = {"bigBlindUnit", "cardRanks"}
INITIAL_BB_FIELDS = {"bigBlind", "heroStackBb", "opponentStackBb"}


def table_position(street, hero, opponent):
    if street == "preflop":
        return hero
    return postflop_position(hero, opponent)


def conflicts_with_table(question, stated, state):
    cards, street = state["cards"], state["street"]
    hero, opponent = state["heroPosition"], state["opponentPosition"]
    position = table_position(street, hero, opponent)
    if stated.street and stated.street != street:
        return True
    if stated.pot_before_move and state["potBb"]:
        return True
    if stated.pot is not None and state["potBb"] and stated.pot != state["potBb"]:
        return True
    for key, names in STACK_MENTIONS:
        if state[key] is not None and any(
            float(value.replace(",", ".")) != state[key] for value in re.findall(
                rf"\b(?:{names})\s*[:=—-]?\s*(\d+(?:[.,]\d+)?)", question, re.I
            )
        ):
            return True
    seats = [stated.position, *HERO_SEAT.findall(question)]
    opponents = VILLAIN_SEAT.findall(question)
    for mentioned_hero, mentioned_opponent in SEAT_PAIR.findall(question):
        seats.append(mentioned_hero)
        opponents.append(mentioned_opponent)
    for seat in filter(None, map(normalized_seat, seats)):
        expected = position if seat in ("IP", "OOP") else hero
        if expected and seat != expected:
            return True
    for seat in map(normalized_seat, opponents):
        expected = postflop_position(opponent, hero) if seat in ('IP', 'OOP') and street != 'preflop' else opponent
        if expected and seat != expected:
            return True

    hand = set(filter(None, cards[:2]))
    if hand and stated.holding and len(hand | set(stated.holding)) > 2:
        return True
    if stated.holding_class:
        if any(card[0] not in stated.holding_class[:2] for card in hand):
            return True
        if len(hand) == 2 and not matches_holding(tuple(hand), stated.holding_class):
            return True
    if len(stated.board) == 1 and stated.street in ("turn", "river"):
        table_card = cards[1 + BOARD_SIZE[street]]
        return bool(table_card and table_card != stated.board[0])
    flop = set(filter(None, cards[2:5]))
    if flop and len(flop | set(stated.board[:3])) > 3:
        return True
    return any(known and known != mentioned for known, mentioned in zip(cards[5:], stated.board[3:]))


def describe_table(state, include_board=True):
    cards, street = state["cards"], state["street"]
    hero, opponent = state["heroPosition"], state["opponentPosition"]
    parts = [f"На {STREET_NAMES[street]}"]
    hand = " ".join(filter(None, cards[:2]))
    if "cardRanks" in state and not all(cards[:2]):
        ranks = [card[0] if card else rank for card, rank in zip(cards[:2], state["cardRanks"])]
        if all(ranks):
            hand = "".join(ranks)
    if hand:
        parts.append(f"у меня {hand}")
    if include_board and (board := " ".join(filter(None, cards[2:]))):
        parts.append("доска " + board)
    if position := table_position(street, hero, opponent):
        parts.append(f"я {position}")
    if hero:
        parts.append(f"моё место {hero}")
    if opponent:
        parts.append(f"место второго игрока {opponent}")
    for key, label, units in AMOUNTS:
        if state[key] is not None:
            if key in INITIAL_BB_FIELDS and state.get("bigBlindUnit") == "initial_bb":
                units = " начальных ББ"
            parts.append(f"{label} {Decimal(str(state[key])):f}{units}")
    return ", ".join(parts) + "."


def opponent_question(question):
    return "Соперник " + question if SHORT_MOVE.fullmatch(question) else question


def text_table_state(hand):
    cards = list(hand.holding) + [None] * (2 - len(hand.holding))
    board = list(hand.board[:5]) + [None] * (5 - len(hand.board))
    return {"fromText": True, "cards": cards + board, "street": hand.street,
            "holdingClass": hand.holding_class, "heroPosition": hand.hero_seat or hand.position,
            "opponentPosition": hand.opponent_seat, "potBb": hand.pot, "bigBlind": None, "anteBb": None,
            "heroStackBb": hand.hero_stack, "opponentStackBb": hand.opponent_stack, "lastMove": hand.move}


def table_question(question, table):
    if not isinstance(table, dict) or set(table) - {"id", "state", "includeContext"}:
        raise ApiError(400, "Некорректные данные стола.")
    table_id = identifier(table.get("id"))
    state = table.get("state")
    include_context = table.get("includeContext", True)
    if (not isinstance(state, dict) or set(state) - OPTIONAL_STATE_FIELDS != STATE_FIELDS
            or state.get("bigBlindUnit", "initial_bb") != "initial_bb" or type(include_context) is not bool):
        raise ApiError(400, "Некорректные данные стола.")

    cards = state["cards"]
    if not isinstance(cards, list) or len(cards) != 7 or any(
        card is not None and (not isinstance(card, str) or not re.fullmatch(r"[AKQJT2-9][shdc]", card))
        for card in cards
    ):
        raise ApiError(400, "Некорректные карты на столе.")
    selected = [card for card in cards if card is not None]
    if len(set(selected)) != len(selected):
        raise ApiError(400, "На столе повторяется одна и та же карта.")
    ranks = state.get("cardRanks", [None] * 7)
    if not isinstance(ranks, list) or len(ranks) != 7 or any(
        rank is not None and (card is not None or not isinstance(rank, str) or not re.fullmatch(r"[AKQJT2-9]", rank))
        for card, rank in zip(cards, ranks)
    ):
        raise ApiError(400, "Некорректные номиналы карт на столе.")

    street = state["street"]
    if not isinstance(street, str) or street not in STREET_NAMES:
        raise ApiError(400, "Общие карты не соответствуют улице.")
    end = 2 + BOARD_SIZE[street]
    if any(cards[end:]) or any(ranks[end:]):
        raise ApiError(400, "Общие карты не соответствуют улице.")
    hero, opponent = state["heroPosition"], state["opponentPosition"]
    if hero not in (*POSTFLOP_ORDER, "") or opponent not in (*POSTFLOP_ORDER, "") or hero and hero == opponent:
        raise ApiError(400, "Некорректные позиции игроков.")

    for key, _, _ in AMOUNTS:
        amount = state[key]
        if amount is None:
            continue
        if type(amount) not in (int, float) or (isinstance(amount, float) and not math.isfinite(amount)) or amount < 0:
            raise ApiError(400, "Некорректные числовые параметры стола.")
    if state.get("bigBlindUnit") == "initial_bb" and state["bigBlind"] is not None and state["bigBlind"] < 1:
        raise ApiError(400, "Укажите текущий большой блайнд от 1 начального ББ.")

    question = text(question, 1500)
    if is_theory_question(question):
        return question, {"id": table_id, "state": state}
    question = opponent_question(question)
    stated = parse(question)
    conflict = conflicts_with_table(question, stated, state)
    if include_context or conflict:
        board = tuple(filter(None, cards[2:]))
        same_board = set(board[:3]) == set(stated.board[:3]) and board[3:] == stated.board[3:]
        description = describe_table(state, conflict or not same_board)
        question = (TABLE_CLARIFICATION + description + "\nЧто делать?"
                    if conflict else description + "\n" + question)

    return question, {"id": table_id, "state": state}
