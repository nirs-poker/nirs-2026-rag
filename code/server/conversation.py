"""Bounded dialogue context and persistent presentation preferences."""
import re
from pokerbench import PLAY, SHORT_PLAY

DEFAULT_STYLE = {'prefix': '', 'verbosity': 'normal', 'simple': False,
                 'repeat_word': '', 'repeat_every': 0, 'banned_words': (), 'preferences': ''}
WORD = r"[\w]+(?:-[\w]+)*"
WORD_PATTERN = re.compile(WORD)
OFF_TOPIC = re.compile(
    r'\b(?:погод[а-я]*|прогноз\s+погоды|шахмат[а-я]*|столиц[а-я]*|уравнени[а-я]*|логарифм[а-я]*|интеграл[а-я]*|'
    r'(?:реши(?:ть)?|вычисли(?:ть)?)\s+(?:мне\s+)?(?:[a-zа-я]\s*(?:[=+*/^]|[-−])|\d+\s*(?:[+*/^]|[-−])\s*\d+)|'
    r'(?:текст|строк[уаи]|строчк[уаи]|цитат[уа])\s+(?:из\s+)?(?:любой\s+)?(?:песн[а-я]*|трека)|'
    r'(?:напиши|сочини|переведи)\s+(?:мне\s+)?(?:стих[а-я]*|песню|код|программу|анекдот))\b', re.I,
)
PREFIX = re.compile(r'[\w ёЁ.,!?—-]{0,120}', re.UNICODE)
POKER_TERMS = {
    'холдем', 'техасский холдем', 'префлоп', 'флоп', 'терн', 'ривер', 'постфлоп', 'шоудаун',
    'блайнд', 'баттон', 'чек', 'колл', 'рейз', '3-бет', 'фолд', 'олл-ин', 'лимп',
    'сет', 'трипс', 'кикер', 'стрит', 'флеш', 'фул-хаус', 'каре', 'стрит-флеш', 'роял-флеш',
    'побочный банк', 'шансы банка', 'эффективный стек', 'чек-рейз', 'контбет', 'донкбет', 'гатшот', 'бэкдор',
}
POKER_TERM_ALIASES = {'холд': 'холдем', 'кол': 'колл'}
THEORY_QUESTION = re.compile(
    r'^(?:а\s+)?(?:на\s+(?:префлопе|флопе|т[её]рне|ривере)\s*[:,]?\s+)?'
    r'(?:что\s+(?:такое|значит|означает|старше|сильнее|происходит)\b|'
    r'в\s+ч[её]м\b|чем\b|кто\b|когда\b|сколько\b|зачем\b|почему\b|как\b|'
    r'как(?:ой|ая|ое|ие|их|им)\b|каков[аы]?\b|в\s+каком\b|'
    r'(?:(?:можешь|можно)\s+)?(?:объясни(?:ть)?|расскажи|рассказать|напомни(?:ть)?|'
    r'поясни(?:ть)?|приведи\s+пример)\b)', re.I,
)


def poker_definition_query(question):
    normalized = ' '.join(question.lower().replace('ё', 'е').split()).rstrip('?!.,')
    match = re.fullmatch(r'(?:что такое|что значит|что означает) (.+)|(.+?)(?: —)? это', normalized)
    if not match:
        return None
    term = match[1] or match[2]
    term = POKER_TERM_ALIASES.get(term, term)
    if term in POKER_TERMS:
        return f'что такое {term}?'


def is_theory_question(question):
    question = question.strip().rstrip('?!.,')
    return bool(poker_definition_query(question) or (
        THEORY_QUESTION.match(question) and not PLAY.search(question) and not SHORT_PLAY.fullmatch(question)
    ))


def is_style_word(value):
    return isinstance(value, str) and 1 <= len(value) <= 24 and bool(WORD_PATTERN.fullmatch(value))


def validate_style(value):
    if not isinstance(value, dict) or set(value) - DEFAULT_STYLE.keys():
        raise ValueError('Некорректные настройки стиля.')
    style = {**DEFAULT_STYLE, **value}
    if not isinstance(style['preferences'], str) or len(style['preferences']) > 2000:
        raise ValueError('Некорректные предпочтения чата.')
    banned = style['banned_words']
    repeat_word, repeat_every = style['repeat_word'], style['repeat_every']
    if (not isinstance(banned, (tuple, list)) or len(banned) > 12
            or any(not is_style_word(word) for word in banned)
            or not isinstance(repeat_word, str) or type(repeat_every) is not int
            or (not repeat_word and repeat_every != 0)
            or (repeat_word and (not is_style_word(repeat_word) or not 1 <= repeat_every <= 20))):
        raise ValueError('Некорректные настройки слов.')
    style['banned_words'] = tuple(dict.fromkeys(word.casefold() for word in banned))
    if (not isinstance(style['prefix'], str) or not PREFIX.fullmatch(style['prefix'])
            or style['verbosity'] not in ('normal', 'brief', 'detailed')
            or type(style['simple']) is not bool):
        raise ValueError('Некорректные настройки стиля.')
    return style


def conversation_options(payload):
    options = {}
    if 'history' in payload:
        history = payload['history']
        if not isinstance(history, list) or len(history) > 12:
            raise ValueError('История должна содержать не больше 12 сообщений.')
        total = 0
        for message in history:
            if (not isinstance(message, dict) or set(message) != {'role', 'content'}
                    or message['role'] not in ('user', 'assistant')
                    or not isinstance(message['content'], str)
                    or not message['content'].strip()
                    or not 1 <= len(message['content']) <= 1500):
                raise ValueError('Некорректное сообщение истории.')
            total += len(message['content'])
        if total > 8000:
            raise ValueError('История длиннее 8000 символов.')
        options['history'] = history
    if 'style' in payload:
        options['style'] = validate_style(payload['style'])
    return options


def style_request(question, style):
    """Allow presentation controls that cannot add unrelated content."""
    text = question.strip().rstrip('.!').strip().lower().replace('ё', 'е')
    if text in ('сбрось стиль', 'сбрось настройки стиля'):
        return dict(DEFAULT_STYLE)
    if text in ('пиши кратко', 'пиши короче', 'отвечай кратко', 'отвечай короче'):
        return {**DEFAULT_STYLE, 'verbosity': 'brief', 'simple': style['simple']}
    if text in ('пиши подробно', 'пиши подробнее', 'отвечай подробно', 'отвечай подробнее'):
        return {**DEFAULT_STYLE, 'verbosity': 'detailed', 'simple': style['simple']}
    if text in ('объясняй проще', 'объясняй простыми словами', 'пиши простыми словами'):
        return {**DEFAULT_STYLE, 'verbosity': style['verbosity'], 'simple': True}
    return None


def resolve_followup(question, history):
    if not re.search(r"\b(?:он|она|оно|они|его|ее|их)\b", question, re.I):
        return question
    for message in reversed(history):
        if message['role'] != 'user':
            continue
        topic = re.fullmatch(r"(?:что такое|что значит|что означает)\s+([^?!.,]+)[?!.]*", message['content'].strip(), re.I)
        if topic:
            return re.sub(r"\b(?:он|она|оно|они)\b", lambda _: topic[1], question, flags=re.I)
    return question


def contextual_query(question, history):
    question = resolve_followup(question, history)
    # Preserve independent questions; use prior user topics only for follow-ups.
    if not re.match(r'^(?:а\b|и\b|почему\b|зачем\b|чем (?:он|она|оно|они)\b|что это\b|(?:объясни|расскажи) подробнее\b|приведи пример\b)', question, re.I):
        return question
    topics = [m['content'] for m in history if m['role'] == 'user'
              and style_request(m['content'], DEFAULT_STYLE) is None
              and not OFF_TOPIC.search(m['content'])]
    return '\n'.join([*topics[-3:], question])


def missing_game_evidence(question, documents):
    variants = (r"\b(?:омах[а-я]*|omaha)\b", r"\b(?:разз[а-я]*|razz)\b", r"\b(?:стад[а-я]*|stud)\b")
    evidence = ' '.join(doc['title'] + ' ' + doc['text'] for doc in documents)
    return any(re.search(pattern, question, re.I) and not re.search(pattern, evidence, re.I)
               for pattern in variants)
