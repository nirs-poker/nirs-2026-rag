"""Resolve chat hand descriptions against the PokerBench training splits."""
import csv
import re
from dataclasses import asdict, dataclass, replace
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
PLAY = re.compile(r"\b(?:что\s+(?:мне\s+)?(?:делать|сыграть)|как\s+(?:мне\s+)?(?:лучше\s+)?(?:играть|сыграть|поступить)|какой\s+(?:мой\s+)?ход|какое\s+мо[её]\s+действие|мо[её]\s+действие|стоит ли\s+(?:колл?|фолд|рейз|чек|став|уравн)\w*)", re.I)
SHORT_PLAY = re.compile(r"(?:(?:я на (?:малом|большом) блайнде\s*,\s*)?реши(?:\s+(?:раздачу|ситуацию|на столе))?|разбери(?:\s+(?:раздачу|ситуацию|стол))?|вот такая ситуация[, ]+что делать|мне ходить|мо[её] слово|мой ход|как лучше сыграть)", re.I)
RANKS = str.maketrans("АКДВТ", "AKQJT")
RANK_WORDS = dict(zip("туз король дама валет десятка девятка восьмёрка семёрка шестёрка пятёрка четвёрка тройка двойка".split(), "AKQJT98765432"))
RANK_WORDS.update({word.replace('ё', 'е'): rank for word, rank in RANK_WORDS.items()})
RANK = rf"(?:{'|'.join(RANK_WORDS)}|10|[AKQJT2-9АКДВТ])"
RUSSIAN_SUITS = {'пик': 's', 'пики': 's', 'червей': 'h', 'червы': 'h', 'черви': 'h',
                 'бубен': 'd', 'бубны': 'd', 'треф': 'c', 'трефы': 'c', 'крестей': 'c', 'крести': 'c'}
PAIR_RANKS = dict(zip("тузов королей дам валетов десяток девяток восьмёрок семёрок шестёрок пятёрок четвёрок троек двоек".split(), "AKQJT98765432"))
PAIR_RANKS.update({word.replace('ё', 'е'): rank for word, rank in PAIR_RANKS.items()})
PAIR_RANKS.update(туза='A', короля='K', дамы='Q', валета='J', десятки='T')
SUIT_WORD = '|'.join(RUSSIAN_SUITS)
NAMED_PAIR = re.compile(
    rf"(?:{HERO.pattern}|^)\s*(?:пара|два|две)\s+(?P<rank>{'|'.join(PAIR_RANKS)})\b"
    rf"(?:[\s,:]+(?P<suit_a>{SUIT_WORD})\b[\s,/-]*(?:и\s+)?(?P<suit_b>{SUIT_WORD})\b)?", re.I)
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
RESULTING_BANK = re.compile(r"\b(?:поэтому|так что|получается)\s+(\d+(?:[.,]\d+)?)\s*(?:бб|bb)[.!?]?$", re.I)
BANK_AFTER_ACTION = "Укажите текущий банк после действия соперника и перед вашим ходом."
OPPONENT_NAME = r"(?:соперник|оппонент|другой игрок|второй игрок|он)"
OPPONENT_WAITING = re.compile(
    rf"\b(?:{OPPONENT_NAME}\s+[^.!?,;]{{0,42}}?\b(?:не\s+(?:сходил\w*|ходил\w*|сделал\w*|делал\w*|действовал\w*|открыл\w*|успел\w*|ставил\w*)|без\s+действий)"
    rf"|до\s+(?:{OPPONENT_NAME}|соперника|оппонента|него|не[её])\s+(?:ход\s+)?(?:ещ[её]\s+)?не\s+дош(?:[её]л|л[аои]))\b", re.I)
FIRST_TO_OPEN = re.compile(
    r"\b(?:никто\s*[^.!?,;]{0,28}?\bне\s+(?:ходил\w*|действовал\w*|вош[её]л\w*)"
    r"|(?:все\s+(?:игроки\s+)?передо\s+мной|все\s+(?:игроки\s+)?до\s+меня|до\s+меня\s+все)\s+(?:сбросили\w*|скинули\w*|сфолдили\w*|пас\w*)"
    r"|(?:я\s+)?(?:хожу|действую|начинаю|играю|буду ходить)\s+(?:самым\s+)?перв\w*"
    r"|(?:я\s+)?(?:первым|первая)\s+(?:хожу|действую|начинаю|открываю|буду ходить)"
    r"|(?:я\s+)?открываю\s+(?:торги|торговлю)|первое\s+слово\s+(?:мо[её]|за мной)|до меня\s+(?:только|лишь)\s+блайнд\w*)\b", re.I)
BEFORE_MOVE = re.compile(r"\b(?:до\s+(?:рейза|ставки|олл[- ]?ина|действия соперника)|от\s+малого\s+и\s+большого|только\s+блайнд\w*)\b", re.I)
SEAT_ALIASES = {
    'UTG': r'утг|under\s+the\s+gun',
    'HJ': r'хай[-\s]?джек[ае]?|hijack',
    'CO': r'кат[-\s]?офф?[ае]?|cut[-\s]?off',
    'BTN': r'батт?он[ае]?|дилер[ае]?|кнопк[аеиу]|button',
    'BB': r'бб|больш(?:ой|ом|ого)\s+блайнд[ае]?|big\s+blind',
    'SB': r'мб|мал(?:ый|ом|ого)\s+блайнд[ае]?|small\s+blind',
    'IP': r'в\s+позиции|in\s+position',
    'OOP': r'(?:без|вне)\s+позиции|out\s+of\s+position',
}
SEATS = '|'.join((*SEAT_ALIASES, *SEAT_ALIASES.values()))
SEAT_LOCATION = rf"\s*[:=—–-]?\s*(?:(?:на|с|из)\s+)?({SEATS})\b"
HERO_SEAT = re.compile(rf"\b(?:я|герой|играю|моя позиция|мо[её] место|позиция|hero){SEAT_LOCATION}", re.I)
VILLAIN_SEAT = re.compile(rf"\b(?:позиция соперника|место второго игрока|соперник|оппонент|второй игрок|он){SEAT_LOCATION}", re.I)
SEAT_PAIR = re.compile(rf"\b({SEATS})\s+(?:против|vs\.?)\s+({SEATS})\b", re.I)
ANTE = re.compile(r"\bанте\s*[:=—-]?\s*(\d+(?:[.,]\d+)?)", re.I)
EXPLICIT_ACTION = re.compile(
    rf"\b(?:я\s+(?:заколл?ил|заколл?ировал|сделал\s+(?:рейз|колл?)|зарейзил|поставил|чекнул)"
    rf"|(?:кто-то|игрок|другие|{SEATS})\s+(?:уже\s+)?(?:вош[её]л\w*|поставил\w*|сделал\w*\s+(?:рейз|колл?)|заколл?ил\w*|рейз\w*|колл?)"
    r"|был(?:а|о|и)?\s+(?:рейз\w*|ставк\w*|лимп\w*|колл?|бет\w*))\b", re.I)
POSTFLOP_ORDER = ("SB", "BB", "UTG", "HJ", "CO", "BTN")
OTHER_GAME = re.compile(r"\b(?:омах\w*|omaha|разз\w*|razz|стад\w*|stud|лимитный холдем)\b", re.I)
SUITS = str.maketrans("♣♦♥♠", "cdhs")


def cards(text):
    return tuple(rank.upper().replace("10", "T") + suit.lower().translate(SUITS)
                 for rank, suit in CARD.findall(text))


def number(value):
    return float(value.replace(",", "."))


def normalized_seat(value):
    return next((seat for seat, pattern in SEAT_ALIASES.items() if re.fullmatch(pattern, value, re.I)), value.upper())


def postflop_position(hero, opponent):
    if hero in POSTFLOP_ORDER and opponent in POSTFLOP_ORDER and hero != opponent:
        return 'IP' if POSTFLOP_ORDER.index(hero) > POSTFLOP_ORDER.index(opponent) else 'OOP'
    return {'IP': 'OOP', 'OOP': 'IP'}.get(opponent, '')


def rank_code(rank):
    return RANK_WORDS.get(rank.lower(), rank.upper().translate(RANKS).replace('10', 'T'))


def normalize_named_cards(text):
    def pair(match):
        if not match['suit_b']:
            return match[0]
        rank = PAIR_RANKS[match['rank'].lower()]
        subject = HERO.match(match[0])
        prefix = subject[0] if subject else ''
        return prefix + ' '.join(rank + RUSSIAN_SUITS[match[part].lower()] for part in ('suit_a', 'suit_b'))

    def card(match):
        if match['adjective']:
            return rank_code(match['after']) + SUIT_ADJECTIVES[match['adjective'].lower()]
        if match['suit']:
            return rank_code(match['before']) + RUSSIAN_SUITS[match['suit'].lower()]
        return rank_code(match['symbol_rank']) + match['symbol'].translate(SUITS)

    return CARD_CONJUNCTION.sub(' ', NAMED_CARD.sub(card, NAMED_PAIR.sub(pair, text)))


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
    blocks_opening_inference: bool = False
    inferred_first: bool = False
    inferred_opening_pot: bool = False
    opponent_waiting: bool = False
    unknown_action: bool = False


def named_holding(text):
    if pair := NAMED_PAIR.search(text):
        return PAIR_RANKS[pair['rank'].lower()] * 2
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
    pair = SEAT_PAIR.search(text)
    hero_mentions = [normalized_seat(value) for value in HERO_SEAT.findall(text)]
    opponent_mentions = [normalized_seat(value) for value in VILLAIN_SEAT.findall(text)]
    if pair:
        hero_mentions.append(normalized_seat(pair[1]))
        opponent_mentions.append(normalized_seat(pair[2]))
    hero = next((value for value in hero_mentions if value in POSTFLOP_ORDER), '')
    relative = next((value for value in hero_mentions if value in ('IP', 'OOP')), '')
    opponent_seat = next((value for value in opponent_mentions if value in POSTFLOP_ORDER), '')
    if not opponent_seat and opponent_mentions:
        opponent_seat = opponent_mentions[0]
    position = hero or relative
    clauses = [match[1] for match in OPPONENT.finditer(text)]
    moves = [found for clause in clauses if not OPPONENT_WAITING.search('соперник ' + clause)
             and (found := action(clause))]
    move = moves[-1] if moves else None
    if line and move is None:
        move = action(line[1].rstrip(".").split("/")[-1], street == "preflop")
    kind = "" if holding else named_holding(text)
    first = bool(FIRST_TO_OPEN.search(text))
    opponent_waiting = bool(OPPONENT_WAITING.search(text))
    if not street and not board and (holding or kind) and hero and (opponent_seat or move or first):
        street = "preflop"
    past_action = bool(EXPLICIT_ACTION.search(text))
    if first or opponent_waiting and street in ('flop', 'turn', 'river'):
        move = ('conflict' if move or past_action else 'first', None)
    if street and street != 'preflop':
        position = relative or postflop_position(hero, opponent_seat) or hero
    pot_before_move = bool(pot and move and move[0] in ("bet", "raise", "allin") and BEFORE_MOVE.search(text))
    hero_stack = re.search(r"\b(?:мой стек|у меня(?: стек)?)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\s*(?:бб|bb)\b", text, re.I)
    opponent_stack = re.search(r"\b(?:стек соперника|стек второго игрока|у соперника(?: стек)?)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\s*(?:бб|bb)\b", text, re.I)
    return Hand(holding, board, street, number(pot[1]) if pot and not pot_before_move else None, move,
                position, line[1].rstrip(".") if line else "", bool(OTHER_GAME.search(text)),
                kind, hero, opponent_seat, number(hero_stack[1]) if hero_stack else None,
                number(opponent_stack[1]) if opponent_stack else None, pot_before_move,
                past_action or any(number(value) > 0 for value in ANTE.findall(text)),
                opponent_waiting=opponent_waiting and move is None,
                unknown_action=past_action and move is None)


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
    street = current.street or previous.street
    hero_seat = current.hero_seat or previous.hero_seat
    opponent_seat = current.opponent_seat or previous.opponent_seat
    position = current.position or previous.position
    if street and street != 'preflop' and current.position not in ('IP', 'OOP'):
        position = postflop_position(hero_seat, opponent_seat) or position
    blocks_opening = previous.blocks_opening_inference or current.blocks_opening_inference
    changed_opening = changed or current.blocks_opening_inference or current.line or current.move not in (None, ('first', None))
    inherit_move = not (changed or current.move or current.unknown_action)
    move = previous.move if inherit_move else current.move
    if street in ('flop', 'turn', 'river') and current.opponent_waiting and not current.unknown_action:
        move = ('first', None)
    opening_action_changed = previous.move == ('first', None) and move != previous.move
    inherit_pot = not (changed or current.pot is not None or current.pot_before_move or opening_action_changed
                       or previous.inferred_opening_pot and changed_opening)
    return Hand(holding, board, street,
                previous.pot if inherit_pot else current.pot,
                move,
                position,
                current.line if changed or current.move or current.line else previous.line,
                previous.unsupported or current.unsupported,
                "" if holding else current.holding_class or previous.holding_class,
                hero_seat, opponent_seat,
                current.hero_stack if current.hero_stack is not None else previous.hero_stack,
                current.opponent_stack if current.opponent_stack is not None else previous.opponent_stack,
                current.pot_before_move or (previous.pot_before_move and not changed and current.pot is None),
                blocks_opening, inferred_opening_pot=inherit_pot and previous.inferred_opening_pot,
                opponent_waiting=move is None and (current.opponent_waiting or not changed and previous.opponent_waiting),
                unknown_action=move is None and (current.unknown_action or not changed and previous.unknown_action))


def opening_defaults(hand):
    if (hand.street != 'preflop' or hand.position not in ('UTG', 'HJ', 'CO', 'BTN', 'SB')
            or hand.move != ('first', None) or hand.pot is not None
            or hand.line or hand.blocks_opening_inference or hand.pot_before_move or hand.unsupported):
        return hand
    return replace(hand, pot=1.5, inferred_opening_pot=True)


def load_hand(state):
    if not state:
        return Hand()
    hand = Hand(**{**state, "holding": tuple(state["holding"]), "board": tuple(state["board"]),
                   "move": tuple(state["move"]) if state["move"] else None})
    if hand.inferred_first:
        return replace(hand, move=None, pot=None if hand.inferred_opening_pot else hand.pot,
                       inferred_first=False, inferred_opening_pot=False)
    return hand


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
        return opening_defaults(current)
    has_fields = bool(current.holding or current.holding_class or current.board or current.pot is not None
                      or current.move or current.line or current.position or current.opponent_seat
                      or current.blocks_opening_inference or current.opponent_waiting)
    has_holding = prior.holding or prior.holding_class
    wants_move = PLAY.search(question) or SHORT_PLAY.fullmatch(question.strip().rstrip('?!.,'))
    if not (describes_table(question, current)
            or wants_move and (has_fields or has_holding or prior.street)
            or current.pot is not None and current.move
            or (has_holding or prior.street) and (has_fields or FOLLOWUP.search(question) and current.street)):
        return None
    if new_description(question, current) and not (prior.holding_class and current.holding
                                                   and matches_holding(current.holding, prior.holding_class)):
        return opening_defaults(current)
    return opening_defaults(merge(prior, current))


def bank_clarification(question, history):
    question = question.strip()
    bare = BARE_BANK.fullmatch(question)
    amount = bare or RESULTING_BANK.search(question)
    if not amount:
        return None
    last_reply = next((message['content'] for message in reversed(history) if message['role'] == 'assistant'), '')
    if (re.fullmatch(r"Чтобы найти решение в PokerBench, уточните текущий банк в ББ(?: после действия соперника)?\.", last_reply)
            or last_reply.endswith(BANK_AFTER_ACTION)):
        return f"Банк {amount[1]} ББ" if bare else f"{question}. Банк {amount[1]} ББ"
    return "" if bare else None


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

    def reply(text, sources=(), save_hand=True):
        result = {"status": "ok" if sources else "no_sources", "answer": text,
                  "sources": list(sources), "retrieved": []}
        if save_hand:
            result["hand_state"] = asdict(hand)
        return result

    if RESET.search(question) and hand == Hand():
        return {"status": "style_updated", "answer": "Начата новая раздача. Укажите карты и ситуацию за столом.",
                "sources": [], "retrieved": [], "hand_state": asdict(hand)}

    if hand.unsupported:
        return reply("Эта база разбора предназначена для безлимитного техасского холдема.")
    if hand.opponent_seat and hand.opponent_seat == (hand.hero_seat or hand.position):
        return reply("У вас и у соперника указана одна позиция. Уточните, где сидит каждый игрок.", save_hand=False)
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
    if hand.street == 'preflop' and hand.position not in POSTFLOP_ORDER:
        missing.append("вашу позицию на префлопе (UTG, HJ, CO, BTN, SB или BB)")
    if hand.pot is None or hand.pot <= 0:
        missing.append("текущий банк в ББ после действия соперника" if hand.pot_before_move else "текущий банк в ББ")
    if not hand.move and hand.unknown_action:
        missing.append("последнее действие перед вашим ходом и кто его сделал")
    elif not hand.move and hand.street == 'preflop' and hand.position == 'BTN':
        missing.append("сбросили ли все до вашего хода на баттоне или кто-то уже вошёл в банк")
    elif not hand.move or hand.move[0] in ("bet", "raise") and hand.move[1] is None:
        missing.append("последнее действие соперника и размер ставки или рейза в ББ" +
                       (" либо укажите, что вы ходите первым" if not hand.move else ""))
    if missing:
        return reply("Чтобы найти решение в PokerBench, уточните " + ", ".join(missing) + ".")
    matches, available = lookup(hand)
    if not available:
        return reply("На сервере отсутствует обучающая выборка PokerBench для этой улицы.")
    if not matches:
        return reply("В обучающей выборке PokerBench нет близкой ситуации с такими картами, доской, банком и действием. Если известны позиция и линия действий, укажите их для проверки.")
    user_holding = hand.holding_class or ' '.join(hand.holding)
    position = f"позиция {hand.position}" if hand.position else "позиция не указана"
    state = f"Карты {user_holding}, доска {' '.join(hand.board) or 'пустая'}, банк {hand.pot:g} ББ, {position}."
    if user_line := hand.line or ('до первого хода' if hand.move[0] == 'first' else ''):
        state += f" Линия {user_line}."

    sources = []
    for filename, row, holding, board, pot, pos, line, decision, _ in matches:
        reference = (f"Карты в строке {' '.join(cards(holding))}, доска {' '.join(board) or 'пустая'}, "
                     f"банк {pot:g} ББ, позиция {pos}. Линия {line or 'до первого хода'}. Решение {decision}.")
        sources.append({"id": f"PB-{hand.street}-{row}", "title": f"PokerBench · {filename} · строка {row}", "text": reference})

    decisions = [action(match[-2], preflop=True) for match in matches]
    names = {"check": "чек", "call": "колл", "fold": "фолд", "allin": "олл-ин", "bet": "ставка", "raise": "рейз"}
    kinds = {decision[0] for decision in decisions if decision}
    if len(matches) > 1 and len(kinds) == 1 and kinds <= {'bet', 'raise'} and all(d and d[1] is not None for d in decisions):
        kind = next(iter(kinds))
        sizes = ', '.join(f'{size:g}' for size in sorted({decision[1] for decision in decisions}))
        return reply(f"Ближайшие строки PokerBench согласны по действию: {names[kind]}. "
                     f"Размеры в выборке: {sizes} ББ. {state}", sources)
    if len(matches) > 1:
        if not hand.position:
            return reply("Ближайшие ситуации PokerBench дают разные действия. Уточните свою позицию.")
        if not hand.line and hand.move[0] != 'first':
            return reply("Ближайшие ситуации PokerBench дают разные действия. Что происходило до последнего хода соперника?")
        return reply("Ближайшие ситуации PokerBench дают разные действия при указанных условиях. Однозначного решения в выборке нет.")

    label = "Совпадение по полям PokerBench" if matches[0][-1] else "Ближайшая сопоставимая ситуация PokerBench"
    display = matches[0][-2]
    if decisions[0]:
        kind, size = decisions[0]
        display = names[kind]
        if size is not None and kind in ('bet', 'raise'):
            display += (' до ' if kind == 'raise' else ' ') + f'{size:g} ББ'
    return reply(f"{label} предлагает {display}. {state}", sources)
