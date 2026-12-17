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
OPPONENT = re.compile(r"\b(?:соперник|оппонент|villain)\b\s*[:=—-]?\s*((?:[^!?;,\n]|(?<=\d),(?=\d))+)", re.I)
ACTION = re.compile(r"(?<![а-яa-z])(?:олл?[- ]?ин|ва[- ]?банк|all[-_ ]?in|пуш\w*|рейз\w*|повысил|raise|поставил\w*|ставит|ставк\w*|бет\w*|bet|чек\w*|check|колл?\b|(?:за)?колл?и[лв]\w*|уравнял\w*|call|fold|фолд\w*|сбросил\w*)(?:[_ ]+(?:до\s+)?(\d+(?:[.,]\d+)?))?", re.I)
LINE = re.compile(r"\b(?:линия|line)\s*[:=]\s*([a-z0-9._/-]+)", re.I)
RESET = re.compile(r"\b(?:новая раздача|другая раздача|следующая раздача)\b", re.I)
FOLLOWUP = re.compile(r"^(?:а\s+если|а\s+на|а\s+теперь|теперь|а\s+банк|а\s+соперник)\b", re.I)
PLAY = re.compile(r"\b(?:что\s+(?:мне\s+)?(?:делать|сыграть)|как\s+(?:мне\s+)?(?:играть|сыграть|поступить)|какой\s+(?:мой\s+)?ход|какое\s+мо[её]\s+действие|мо[её]\s+действие|стоит ли\s+(?:колл?|фолд|рейз|чек|став|уравн)\w*)", re.I)
SHORT_PLAY = re.compile(r"(?:(?:я на (?:малом|большом) блайнде\s*,\s*)?реши(?:\s+(?:раздачу|ситуацию|на столе))?|разбери(?:\s+(?:раздачу|ситуацию|стол))?|вот такая ситуация[, ]+что делать|мне ходить|мо[её] слово|мой ход|как лучше сыграть)", re.I)
RANKS = str.maketrans("АКДВТ", "AKQJT")
RANK_WORDS = dict(zip("туз король дама валет десятка девятка восьмёрка семёрка шестёрка пятёрка четвёрка тройка двойка".split(), "AKQJT98765432"))
RANK_WORDS.update({word.replace('ё', 'е'): rank for word, rank in RANK_WORDS.items()})
RANK = rf"(?:{'|'.join(RANK_WORDS)}|10|[AKQJT2-9АКДВТ])"
RUSSIAN_SUITS = {'пик': 's', 'пики': 's', 'червей': 'h', 'червы': 'h', 'черви': 'h',
                 'бубен': 'd', 'бубны': 'd', 'треф': 'c', 'трефы': 'c', 'крестей': 'c', 'крести': 'c'}
SUIT_ADJECTIVES = {'пиков': 's', 'червов': 'h', 'бубнов': 'd', 'трефов': 'c', 'крестов': 'c'}
SUIT_END = r"(?:ый|ая|ой|ое)"
NAMED_CARD = re.compile(
    rf"\b(?:(?P<adjective>{'|'.join(SUIT_ADJECTIVES)}){SUIT_END}\s+(?P<after>{RANK})\b"
    rf"|(?P<before>{RANK})\s+(?P<suit>{'|'.join(RUSSIAN_SUITS)})\b|(?P<symbol_rank>{RANK})\s*(?P<symbol>[♣♦♥♠]))", re.I)
HOLDING_PAIR = rf"({RANK})(?:\s*[-–,/]\s*|\s+и\s+|\s*)({RANK})(?:([so])\b|\s*[,–-]?\s*(одномаст\w*|разномаст\w*)\b|\b(?!\s*(?:бб|bb)\b))"
HOLDING_CLASS = re.compile(rf"{HERO.pattern}{HOLDING_PAIR}", re.I)
BARE_HOLDING = re.compile(HOLDING_PAIR, re.I)
CARD_CONJUNCTION = re.compile(r"(?<=[0-9TJQKA][cdhs])\s+и\s+(?=(?:10|[2-9TJQKA])[cdhs](?!\w))", re.I)
BARE_BANK = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:бб|bb)?[.!?]?", re.I)
BANK_AFTER_ACTION = "Укажите текущий банк после действия соперника и перед вашим ходом."
OPPONENT_NAME = r"(?:соперник|оппонент|другой игрок|второй игрок|он)"
NO_ACTION = re.compile(
    rf"\b(?:{OPPONENT_NAME}\s+[^.!?,;]{{0,42}}?\b(?:не\s+(?:сходил\w*|ходил\w*|сделал\w*|делал\w*|действовал\w*|открыл\w*|успел\w*|ставил\w*)|без\s+действий)"
    r"|никто\s*[^.!?,;]{0,30}?\bне\s+(?:ходил\w*|действовал\w*|ставил\w*)"
    r"|(?:я\s+)?(?:хожу|действую|начинаю|играю|буду ходить)\s+(?:самым\s+)?перв\w*"
    r"|(?:я\s+)?(?:первым|первая)\s+(?:хожу|действую|начинаю|открываю|буду ходить)"
    r"|(?:я\s+)?открываю\s+(?:торги|торговлю)|первое\s+слово\s+(?:мо[её]|за мной)|до меня\s+(?:только|лишь)\s+блайнд\w*)\b", re.I)
BEFORE_MOVE = re.compile(r"\b(?:до\s+(?:рейза|ставки|олл[- ]?ина|действия соперника)|от\s+малого\s+и\s+большого|только\s+блайнд\w*)\b", re.I)
SEATS = "UTG|HJ|CO|BTN|SB|BB"
HERO_SEAT = re.compile(rf"\b(?:я|герой|моя позиция|мо[её] место|позиция|hero)\s*(?:на\s+)?[:=]?\s*({SEATS}|IP|OOP)\b", re.I)
VILLAIN_SEAT = re.compile(rf"\b(?:позиция соперника|место второго игрока|соперник|оппонент|второй игрок)\s*(?:на\s+)?[:=]?\s*({SEATS})\b", re.I)
POSTFLOP_ORDER = ("SB", "BB", "UTG", "HJ", "CO", "BTN")
OTHER_GAME = re.compile(r"\b(?:омах\w*|omaha|разз\w*|razz|стад\w*|stud|лимитный холдем)\b", re.I)
SUITS = str.maketrans("♣♦♥♠", "cdhs")


def cards(text):
    return tuple(rank.upper().replace("10", "T") + suit.lower().translate(SUITS)
                 for rank, suit in CARD.findall(text))


def number(value):
    return float(value.replace(",", "."))


def rank_code(rank):
    return RANK_WORDS.get(rank.lower(), rank.upper().translate(RANKS).replace('10', 'T'))


def normalize_named_cards(text):
    def card(match):
        if match['adjective']:
            return rank_code(match['after']) + SUIT_ADJECTIVES[match['adjective'].lower()]
        if match['suit']:
            return rank_code(match['before']) + RUSSIAN_SUITS[match['suit'].lower()]
        return rank_code(match['symbol_rank']) + match['symbol'].translate(SUITS)

    return CARD_CONJUNCTION.sub(' ', NAMED_CARD.sub(card, text))


def action(text, preflop=False):
    if preflop and re.fullmatch(r"\d+(?:\.\d+)?bb", text, re.I):
        return "raise", number(text[:-2])
    match = ACTION.search(text)
    if not match:
        return None
    word = match[0].lower()
    for kind, prefix in (("allin", ("ол", "ва", "all", "пуш")),
                         ("raise", ("рейз", "повыс", "raise")),
                         ("bet", ("постав", "став", "бет", "bet")),
                         ("fold", ("фолд", "fold", "сброс")),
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
    holding_class: str = ""
    hero_seat: str = ""
    opponent_seat: str = ""
    hero_stack: float | None = None
    opponent_stack: float | None = None
    pot_before_move: bool = False


def named_holding(text):
    match = HOLDING_CLASS.search(text)
    if not match:
        match = BARE_HOLDING.fullmatch(text.strip().rstrip('?!.,'))
    if not match:
        return ""
    ranks = rank_code(match[1]) + rank_code(match[2])
    if not HERO.search(text) and ranks.isdigit() and not (match[3] or match[4]):
        return ""
    suited = (match[3] or match[4] or "").lower()
    suffix = "s" if suited == "s" or suited.startswith("одномаст") else "o"
    if ranks[0] == ranks[1]:
        return ranks
    return ranks + suffix if suited else ranks + "?"


def matches_holding(holding, kind):
    if len(holding) != 2 or sorted(card[0] for card in holding) != sorted(kind[:2]):
        return False
    return kind[-1] not in "so" or (holding[0][1] == holding[1][1]) == (kind[-1] == "s")


def parse(text):
    text = normalize_named_cards(text)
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
    pot, line = POT.search(text), LINE.search(text)
    pos = HERO_SEAT.search(text)
    position = pos[1].upper() if pos else ""
    hero = position if position in POSTFLOP_ORDER else ""
    villain = VILLAIN_SEAT.search(text)
    opponent_seat = villain[1].upper() if villain else ""
    clauses = [match[1] for match in OPPONENT.finditer(text)]
    moves = [found for clause in clauses if not NO_ACTION.search('соперник ' + clause)
             and (found := action(clause))]
    move = moves[-1] if moves else None
    if line and move is None:
        move = action(line[1].rstrip(".").split("/")[-1], street == "preflop")
    if NO_ACTION.search(text):
        move = ("conflict" if move else "first", None)
    kind = "" if holding else named_holding(text)
    if not street and not board and (holding or kind) and hero and (opponent_seat or move):
        street = "preflop"
    if street and street != "preflop" and hero and opponent_seat:
        position = "IP" if POSTFLOP_ORDER.index(hero) > POSTFLOP_ORDER.index(opponent_seat) else "OOP"
    pot_before_move = bool(pot and move and move[0] in ("bet", "raise", "allin") and BEFORE_MOVE.search(text))
    hero_stack = re.search(r"\b(?:мой стек|у меня(?: стек)?)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\s*(?:бб|bb)\b", text, re.I)
    opponent_stack = re.search(r"\b(?:стек соперника|стек второго игрока|у соперника(?: стек)?)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\s*(?:бб|bb)\b", text, re.I)
    return Hand(holding, board, street, number(pot[1]) if pot and not pot_before_move else None, move,
                position, line[1].rstrip(".") if line else "", bool(OTHER_GAME.search(text)),
                kind, hero, opponent_seat, number(hero_stack[1]) if hero_stack else None,
                number(opponent_stack[1]) if opponent_stack else None, pot_before_move)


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
    holding = current.holding or previous.holding
    if current.holding_class and holding and not matches_holding(holding, current.holding_class):
        holding = ()
    return Hand(holding, board, current.street or previous.street,
                current.pot if changed or current.pot is not None or current.pot_before_move else previous.pot,
                current.move if changed or current.move else previous.move,
                current.position or previous.position,
                current.line if changed or current.move or current.line else previous.line,
                previous.unsupported or current.unsupported,
                "" if holding else current.holding_class or previous.holding_class,
                current.hero_seat or previous.hero_seat, current.opponent_seat or previous.opponent_seat,
                current.hero_stack if current.hero_stack is not None else previous.hero_stack,
                current.opponent_stack if current.opponent_stack is not None else previous.opponent_stack,
                current.pot_before_move or (previous.pot_before_move and not changed and current.pot is None))


def load_hand(state):
    if not state:
        return Hand()
    return Hand(**{**state, "holding": tuple(state["holding"]), "board": tuple(state["board"]),
                   "move": tuple(state["move"]) if state["move"] else None})


def starts_hand(text):
    return bool(RESET.search(text) or new_description(text, parse(text)))


def new_description(question, hand):
    return bool((hand.holding or hand.holding_class) and HERO.search(question)
                and (hand.street or hand.position or hand.move or hand.pot is not None or PLAY.search(question))
                and not FOLLOWUP.search(question))


def describes_table(question, hand):
    return bool((hand.holding or hand.holding_class) and (HERO.search(question) or named_holding(question))
                or hand.board and hand.street
                or hand.street and hand.position and (hand.move or PLAY.search(question)))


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
    has_fields = bool(current.holding or current.holding_class or current.board or current.pot is not None or current.move or current.line or current.position)
    has_holding = prior.holding or prior.holding_class
    wants_move = PLAY.search(question) or SHORT_PLAY.fullmatch(question.strip().rstrip('?!.,'))
    if not (describes_table(question, current)
            or wants_move and (has_fields or has_holding or prior.street)
            or current.pot is not None and current.move
            or (has_holding or prior.street) and (has_fields or FOLLOWUP.search(question) and current.street)):
        return None
    if new_description(question, current) and not (prior.holding_class and current.holding
                                                   and matches_holding(current.holding, prior.holding_class)):
        return current
    return merge(prior, current)


def bank_clarification(question, history):
    amount = BARE_BANK.fullmatch(question.strip())
    if not amount:
        return None
    last_reply = next((message['content'] for message in reversed(history) if message['role'] == 'assistant'), '')
    if (re.fullmatch(r"Чтобы найти решение в PokerBench, уточните текущий банк в ББ(?: после действия соперника)?\.", last_reply)
            or last_reply.endswith(BANK_AFTER_ACTION)):
        return f"Банк {amount[1]} ББ"
    return ""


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
    target = signature(hand.holding, hand.board) if hand.holding else None
    ranks = sorted(card[0] for card in hand.holding) if hand.holding else sorted(hand.holding_class[:2])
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
                if hand.holding_class and not matches_holding(cards(raw), hand.holding_class):
                    continue
                if hand.position and row[pos_field] != hand.position:
                    continue
                pot = number(row["pot_size"])
                pot_delta = abs(pot - hand.pot)
                if pot_delta > max(2, hand.pot * .25):
                    continue
                line = row[line_field]
                last = line.split("/")[-1]
                if (preflop and not line) or (not preflop and (not line or not re.match(r"(?:IP|OOP)_", last))):
                    move = ("first", None)
                else:
                    move = action(last, preflop)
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
                if target is not None and signature(cards(raw), board) != target:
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
    if hand.move and hand.move[0] == "conflict":
        return reply("Уточните порядок действий: вы ходите первым или соперник уже сделал ход?")
    if hand.pot is not None and hand.move and hand.move[0] in ('bet', 'raise') and hand.move[1] is not None and hand.pot < hand.move[1]:
        return reply(f"Банк {hand.pot:g} ББ меньше указанной ставки {hand.move[1]:g} ББ. {BANK_AFTER_ACTION}")
    if len(set(hand.holding + hand.board)) != len(hand.holding + hand.board):
        return reply("Одна из карт указана дважды. Уточните карты руки и доски.", save_hand=False)
    missing = []
    if hand.holding_class and (hand.street not in ("", "preflop") or hand.holding_class.endswith("?")):
        missing.append("масти карманных карт" if hand.street != "preflop" else "одномастная ли у вас рука")
    elif not hand.holding_class and len(hand.holding) != 2:
        missing.append("две карманные карты, например Ah Qd")
    if not hand.street:
        missing.append("улицу")
    elif len(hand.board) != BOARD_SIZE[hand.street]:
        missing.append(f"полную доску для этой улицы ({BOARD_SIZE[hand.street]} общих карт)")
    if hand.pot is None or hand.pot <= 0:
        missing.append("текущий банк в ББ после действия соперника" if hand.pot_before_move else "текущий банк в ББ")
    if not hand.move or hand.move[0] in ("bet", "raise") and hand.move[1] is None:
        missing.append("последнее действие соперника и размер ставки или рейза в ББ" +
                       (" либо укажите, что вы ходите первым" if not hand.move else ""))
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
    reference_holding = hand.holding_class or ' '.join(cards(holding))
    state = f"Карты {reference_holding}, доска {' '.join(board) or 'пустая'}, банк {pot:g} ББ, позиция {pos}. Линия {line or 'до первого хода'}."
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
