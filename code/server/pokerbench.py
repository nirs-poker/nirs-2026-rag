"""Resolve chat hand descriptions against the PokerBench training splits."""
import csv
import re
from dataclasses import asdict, dataclass
from functools import lru_cache
from itertools import permutations
from pathlib import Path

DATA = Path(__file__).resolve().parents[2] / "data" / "pokerbench"
STREETS = ("preflop", "flop", "turn", "river")
BOARD_SIZE = dict(zip(STREETS, (0, 3, 4, 5)))
STREET = re.compile(r"\b(?:префлоп\w*|флоп\w*|т[её]рн\w*|ривер\w*|preflop|flop|turn|river)\b", re.I)
CARD = re.compile(r"(10|[2-9TJQKA])([cdhs♣♦♥♠])", re.I)
CARD_GROUP = re.compile(r"(?<!\w)(?:(?:10|[2-9TJQKA])[cdhs♣♦♥♠](?:[ ,/]+(?=(?:10|[2-9TJQKA])[cdhs♣♦♥♠]))?)+(?!\w)", re.I)
HERO = re.compile(r"\b(?:у меня|мои карты|рука|держу|hero|на руках)\b\s*[:=]?\s*", re.I)
BOARD = re.compile(r"\b(?:доска|борд|на флопе|на т[её]рне|на ривере|флоп|т[её]рн|ривер|board)\b\s*[:=—-]?\s*", re.I)
POT = re.compile(r"\b(?:банк\w*|pot)\s*[:=—-]?\s*(\d+(?:[.,]\d+)?)", re.I)
OPPONENT = re.compile(r"\b(?:соперник\w*|оппонент\w*|villain)\s*[:=—-]?\s*(?:сделал\s+)?([^!?;\n]+)", re.I)
ACTION = re.compile(r"(?:олл[- ]?ин|ва[- ]?банк|all[-_ ]?in|пуш|рейз\w*|повысил|raise|поставил|ставит|ставк\w*|бет\w*|bet|чек\w*|check|колл\w*|уравнял|call)(?:[_ ]+(?:до\s+)?(\d+(?:[.,]\d+)?))?", re.I)
LINE = re.compile(r"\b(?:линия|line)\s*[:=]\s*([a-z0-9._/-]+)", re.I)
RESET = re.compile(r"\b(?:новая раздача|другая раздача|следующая раздача)\b", re.I)
FOLLOWUP = re.compile(r"^(?:а\s+если|а\s+на|а\s+теперь|теперь|а\s+банк|а\s+соперник)\b", re.I)
PLAY = re.compile(r"\b(?:что\s+(?:делать|сыграть)|как\s+(?:играть|сыграть|поступить)|какой\s+ход|стоит ли\s+(?:колл|фолд|рейз|чек|став|уравн)\w*)", re.I)
OTHER_GAME = re.compile(r"\b(?:омах\w*|omaha|разз\w*|razz|стад\w*|stud|лимитный холдем)\b", re.I)
SUITS = str.maketrans("♣♦♥♠", "cdhs")


def cards(text):
    return tuple(rank.upper().replace("10", "T") + suit.lower().translate(SUITS)
                 for rank, suit in CARD.findall(text))


def number(value):
    return float(value.replace(",", "."))


def action(text, preflop=False):
    if preflop and re.fullmatch(r"\d+(?:\.\d+)?bb", text, re.I):
        return "raise", number(text[:-2])
    match = ACTION.search(text)
    if not match:
        return None
    word = match[0].lower()
    for kind, prefix in (("allin", ("олл", "ва", "all", "пуш")),
                         ("raise", ("рейз", "повыс", "raise")),
                         ("bet", ("постав", "став", "бет", "bet")),
                         ("check", ("чек", "check"))):
        if word.startswith(prefix):
            break
    else:
        kind = "call"
    return kind, number(match[1]) if match[1] else None


@dataclass(frozen=True)
class Hand:
    holding: tuple = ()
    board: tuple = ()
    street: str = ""
    pot: float | None = None
    move: tuple | None = None
    position: str = ""
    line: str = ""
    unsupported: bool = False


def parse(text):
    groups = list(CARD_GROUP.finditer(text))
    holding, board = (), ()
    for group in groups:
        value = cards(group[0])
        prefix = text[:group.start()]
        if any(m.end() == len(prefix) for m in BOARD.finditer(prefix)) or len(value) >= 3:
            board += value
        elif any(m.end() == len(prefix) for m in HERO.finditer(prefix)) or not holding:
            holding = value
    mentions = STREET.findall(text)
    street = ""
    if mentions:
        word = mentions[-1].lower().replace("ё", "е")
        street = next(s for s, roots in zip(STREETS, (("префлоп", "preflop"), ("флоп", "flop"),
                                                     ("терн", "turn"), ("ривер", "river")))
                      if word.startswith(roots))
    elif 3 <= len(board) <= 5:
        street = STREETS[len(board) - 2]
    pot, opponent, line = POT.search(text), OPPONENT.search(text), LINE.search(text)
    pos = re.search(r"\b(?:я|герой|позиция|hero)\s*(?:на\s+)?[:=]?\s*(UTG|HJ|CO|BTN|SB|BB|IP|OOP)\b", text, re.I)
    move = action(opponent[1]) if opponent else None
    if line and move is None:
        move = action(line[1].rstrip(".").split("/")[-1], street == "preflop")
    return Hand(holding, board, street, number(pot[1]) if pot else None, move,
                pos[1].upper() if pos else "", line[1].rstrip(".") if line else "", bool(OTHER_GAME.search(text)))


def merge(previous, current):
    if (current.holding and previous.holding and set(current.holding) != set(previous.holding)
            or current.street and previous.street
            and STREETS.index(current.street) < STREETS.index(previous.street)
            or len(current.board) >= 3 and previous.board
            and current.board[:3] != previous.board[:3]):
        return current
    changed = bool(current.street and current.street != previous.street or current.board and current.board != previous.board)
    board = current.board or previous.board
    if len(current.board) == 1 and changed and len(previous.board) + 1 == BOARD_SIZE.get(current.street):
        board = previous.board + current.board
    return Hand(current.holding or previous.holding, board, current.street or previous.street,
                current.pot if changed or current.pot is not None else previous.pot,
                current.move if changed or current.move else previous.move,
                current.position or previous.position,
                current.line if changed or current.move or current.line else previous.line,
                previous.unsupported or current.unsupported)


def load_hand(state):
    if not state:
        return Hand()
    return Hand(**{**state, "holding": tuple(state["holding"]), "board": tuple(state["board"]),
                   "move": tuple(state["move"]) if state["move"] else None})


def starts_hand(text):
    return bool(RESET.search(text) or parse(text).holding and not FOLLOWUP.search(text))


def recover_hand(history):
    hand = Hand()
    for message in history:
        if message["role"] == "user":
            hand = situation(message["content"], (), hand) or hand
    return hand


def situation(question, history, prior=None):
    current = parse(question)
    prior = recover_hand(history) if prior is None else prior
    if RESET.search(question):
        return current
    has_fields = bool(current.holding or current.board or current.pot is not None or current.move or current.line or current.position)
    if not (current.holding and HERO.search(question)
            or PLAY.search(question) and (has_fields or prior.holding)
            or current.pot is not None and current.move
            or prior.holding and (has_fields or FOLLOWUP.search(question) and current.street)):
        return None
    if current.holding and not FOLLOWUP.search(question):
        return current
    return merge(prior, current)


def signature(holding, board):
    # Suits can be renamed globally, but flush and draw relationships must agree.
    return min((tuple(sorted(card[0] + mapping[card[1]] for card in holding)),
                tuple(sorted(card[0] + mapping[card[1]] for card in board[:3])),
                tuple(card[0] + mapping[card[1]] for card in board[3:]))
               for suit_order in permutations("cdhs")
               for mapping in (dict(zip("cdhs", suit_order)),))


@lru_cache(maxsize=128)
def lookup(hand, root=DATA):
    preflop = hand.street == "preflop"
    split = "preflop" if preflop else "postflop"
    files = sorted((root / split).glob("*_train_*.csv"))
    if not files:
        return None, False
    target = signature(hand.holding, hand.board)
    ranks = sorted(card[0] for card in hand.holding)
    holding_field, line_field, pos_field = (("hero_holding", "prev_line", "hero_pos") if preflop
                                           else ("holding", "postflop_action", "hero_position"))
    best, matches = None, {}
    for path in files:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                if not preflop and row["evaluation_at"].lower() != hand.street:
                    continue
                raw = row[holding_field]
                if sorted(raw[::2]) != ranks:
                    continue
                if hand.position and row[pos_field] != hand.position:
                    continue
                pot = number(row["pot_size"])
                pot_delta = abs(pot - hand.pot)
                if pot_delta > max(2, hand.pot * .25):
                    continue
                line = row[line_field]
                move = action(line.split("/")[-1], preflop)
                if not move or move[0] != hand.move[0]:
                    continue
                delta = 0
                if hand.move[1] is not None:
                    if move[1] is None:
                        continue
                    delta = abs(move[1] - hand.move[1])
                    if delta > max(1, hand.move[1] * .25):
                        continue
                board = () if preflop else cards("".join(row[f"board_{street}"] for street in STREETS[1:STREETS.index(hand.street)+1]))
                if signature(cards(raw), board) != target:
                    continue
                full_line = line if preflop else row["preflop_action"] + "/" + line
                same_line = bool(hand.line and hand.line.lower() == (line if preflop else full_line).lower())
                exact = (same_line and hand.position == row[pos_field] and pot_delta == delta == 0
                         and set(hand.holding) == set(cards(raw))
                         and set(hand.board[:3]) == set(board[:3]) and hand.board[3:] == board[3:])
                score = (not exact, bool(hand.line) and not same_line, round(pot_delta + delta, 6))
                if best is None or score < best:
                    best, matches = score, {}
                if score == best:
                    decision = row["correct_decision"]
                    matches.setdefault(decision.lower(), (path.name, row[""], raw, board, pot, row[pos_field], full_line, decision, exact))
    return list(matches.values()), True


def analyse(question, history, prior=None):
    hand = situation(question, history, prior)
    if hand is None:
        return None

    def reply(text, source=None, save_hand=True):
        result = {"status": "ok" if source else "no_sources", "answer": text,
                  "sources": [source] if source else [], "retrieved": []}
        if save_hand:
            result["hand_state"] = asdict(hand)
        return result

    if RESET.search(question) and hand == Hand():
        return {"status": "style_updated", "answer": "Начата новая раздача. Укажите карты и ситуацию за столом.",
                "sources": [], "retrieved": [], "hand_state": asdict(hand)}

    if hand.unsupported:
        return reply("Эта база разбора предназначена для безлимитного техасского холдема.")
    if len(set(hand.holding + hand.board)) != len(hand.holding + hand.board):
        return reply("Одна из карт указана дважды. Уточните карты руки и доски.", save_hand=False)
    missing = []
    if len(hand.holding) != 2:
        missing.append("две карманные карты, например Ah Qd")
    if not hand.street:
        missing.append("улицу")
    elif len(hand.board) != BOARD_SIZE[hand.street]:
        missing.append(f"полную доску для этой улицы ({BOARD_SIZE[hand.street]} общих карт)")
    if hand.pot is None or hand.pot <= 0:
        missing.append("текущий банк в ББ")
    if not hand.move or hand.move[0] in ("bet", "raise") and hand.move[1] is None:
        missing.append("последнее действие соперника и размер ставки или рейза в ББ")
    if missing:
        return reply("Чтобы найти решение в PokerBench, уточните " + ", ".join(missing) + ".")
    matches, available = lookup(hand)
    if not available:
        return reply("На сервере отсутствует обучающая выборка PokerBench для этой улицы.")
    if not matches:
        return reply("В обучающей выборке PokerBench нет близкой ситуации с такими картами, доской, банком и действием. Если известны позиция и линия действий, укажите их для проверки.")
    if len(matches) > 1:
        return reply("Ближайшие ситуации PokerBench дают разные действия. Уточните свою позицию и полную линию действий.")
    filename, row, holding, board, pot, pos, line, decision, exact = matches[0]
    state = f"Карты {' '.join(cards(holding))}, доска {' '.join(board) or 'пустая'}, банк {pot:g} ББ, позиция {pos}. Линия {line}."
    label = "Совпадение по полям PokerBench" if exact else "Ближайшая сопоставимая ситуация PokerBench"
    names = {"check": "чек", "call": "колл", "fold": "фолд", "allin": "олл-ин",
             "all-in": "олл-ин", "bet": "ставка", "raise": "рейз"}
    verb, _, size = decision.lower().partition(" ")
    display = names.get(verb, decision)
    if verb in ("bet", "raise") and size:
        display += (" до " if verb == "raise" else " ") + size + " ББ"
    elif verb.endswith("bb"):
        display = f"рейз до {verb[:-2]} ББ"
    answer = f"{label} предлагает {display}. {state}"
    if not exact:
        answer += " Это пример решения из похожей строки базы. Для проверки точного совпадения нужны позиция и полная линия действий."
    return reply(answer, {"id": f"PB-{hand.street}-{row}", "title": f"PokerBench · {filename} · строка {row}", "text": state + f" Решение {decision}."})
