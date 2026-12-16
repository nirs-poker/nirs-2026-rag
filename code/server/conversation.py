"""Bounded dialogue context and persistent presentation preferences."""
import re

DEFAULT_STYLE = {'prefix': '', 'verbosity': 'normal', 'simple': False,
                 'repeat_word': '', 'repeat_every': 0, 'banned_words': (), 'preferences': ''}
WORD = r"[\w]+(?:-[\w]+)*"
WORD_PATTERN = re.compile(WORD)
WORD_VALUE = r'(?:["«](' + WORD + r')["»]|(' + WORD + r'))'
ORDINAL = {"каждого": 1, "первого": 1, "второго": 2, "третьего": 3,
           "четвёртого": 4, "четвертого": 4, "пятого": 5, "шестого": 6,
           "седьмого": 7, "восьмого": 8, "девятого": 9, "десятого": 10}
REPEAT_COMMAND = re.compile(
    r'(?:после\s+)(?:каждого\s+)?(?:(\d{1,2})(?:\s*[-–]?го)?\s+|'
    r'(' + '|'.join(ORDINAL) + r')\s+)?слова\s+(?:добавляй|вставляй|пиши)\s+(?:слово\s+)?'
    + WORD_VALUE, re.I,
)
BAN_COMMAND = re.compile(
    r'(?:(?:больше\s+)?не\s+(?:употребляй|используй|пиши)|запрети)\s+(?:слово\s+)?'
    + WORD_VALUE, re.I,
)
OFF_TOPIC = re.compile(
    r'\b(?:погод[а-я]*|прогноз\s+погоды|шахмат[а-я]*|столиц[а-я]*|'
    r'(?:текст|строк[уаи]|строчк[уаи]|цитат[уа])\s+(?:из\s+)?(?:любой\s+)?(?:песн[а-я]*|трека)|'
    r'(?:напиши|сочини|переведи)\s+(?:мне\s+)?(?:стих[а-я]*|песню|код|программу|анекдот))\b', re.I,
)
PREFIX = re.compile(r'[\w ёЁ.,!?—-]{0,120}', re.UNICODE)
PREFIX_COMMAND = re.compile(
    r'(?:в начале (?:каждого )?ответа пиши|перед каждым (?:своим )?(?:сообщением|ответом) (?:пиши|добавляй)'
    r'|начинай каждый ответ со слова|добавляй в начало каждого ответа)\s+'
    r'(?:(?:слово|префикс|строку)\s+)?(?:"([^"]+)"|«([^»]+)»|([\w-]+))', re.I,
)
COMBINED_QUESTION = re.compile(
    r'(?:\s*[,.:;!?—–]\s*|\s+)(?:(?:и|а|теперь|например)\b[\s,:]+)*'
    r'((?:что|как|зачем|почему|кто|сколько|где|когда|чем|како[йею]|'
    r'какие|какая|расскажи|объясни|назови|приведи|напиши|спой|переведи|сочини)\b.+)', re.I | re.S,
)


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
    """Recognise a complete, allowlisted preference."""
    text = question.strip().rstrip('.!').strip()
    lowered = text.lower().replace('ё', 'е')
    updated = dict(style)
    if lowered in ('сбрось стиль', 'сбрось настройки стиля', 'убери префикс', 'не пиши мяу', 'больше не пиши мяу'):
        if lowered.startswith('сбрось'):
            return dict(DEFAULT_STYLE)
        updated['prefix'] = ''
    elif lowered in ('пиши кратко', 'пиши короче', 'отвечай кратко', 'отвечай короче'):
        updated['verbosity'] = 'brief'
    elif lowered in ('пиши подробно', 'пиши подробнее', 'отвечай подробно', 'отвечай подробнее'):
        updated['verbosity'] = 'detailed'
    elif lowered in ('объясняй проще', 'объясняй простыми словами', 'пиши простыми словами'):
        updated['simple'] = True
    elif lowered in ('убери вставку', 'перестань вставлять слово'):
        updated.update(repeat_word='', repeat_every=0)
    elif lowered in ('сбрось запрет слов', 'разреши все слова'):
        updated['banned_words'] = ()
    elif match := REPEAT_COMMAND.fullmatch(text):
        count, ordinal, quoted, bare = match.groups()
        word = quoted or bare
        every = int(count) if count else ORDINAL.get((ordinal or '').lower(), 1)
        if not is_style_word(word) or not 1 <= every <= 20:
            return None
        updated.update(repeat_word=word, repeat_every=every)
    elif match := BAN_COMMAND.fullmatch(text):
        word = (match[1] or match[2]).casefold()
        banned = tuple(dict.fromkeys((*updated['banned_words'], word)))
        if not is_style_word(word) or len(banned) > 12:
            return None
        updated['banned_words'] = banned
    else:
        match = PREFIX_COMMAND.fullmatch(text)
        if not match:
            return None
        prefix = next(value for value in match.groups() if value is not None).strip()
        if not prefix or not PREFIX.fullmatch(prefix):
            return None
        updated['prefix'] = prefix
    return updated


def split_style_request(question, style):
    """Separate an opening prefix command from a following question."""
    text = question.strip()
    updated = style_request(text, style)
    if updated is not None:
        return updated, ''
    for pattern in (PREFIX_COMMAND, REPEAT_COMMAND, BAN_COMMAND):
        command = pattern.match(text)
        if command:
            tail = COMBINED_QUESTION.fullmatch(text[command.end():])
            if tail:
                updated = style_request(command[0], style)
                if updated is not None:
                    return updated, tail[1].strip()
    return None, question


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
    topics = [topic for m in history if m['role'] == 'user'
              and (topic := split_style_request(m['content'], DEFAULT_STYLE)[1])]
    return '\n'.join([*topics[-3:], question])


def decorate(answer, style):
    banned = set(style['banned_words'])
    if banned:
        def omit(match):
            return '' if match[0].casefold() in banned else match[0]
        answer = WORD_PATTERN.sub(omit, answer)
        answer = re.sub(r'[ \t]+([.,!?;:])', r'\1', re.sub(r'[ \t]{2,}', ' ', answer)).strip()
    if not WORD_PATTERN.search(answer):
        answer = next(text for text in ('Пропуск', 'Пауза', 'Ограничение', '—')
                      if text.casefold() not in banned)
    every, word = style['repeat_every'], style['repeat_word']
    if every and word.casefold() not in banned:
        words = iter(range(1, len(WORD_PATTERN.findall(answer)) + 1))
        answer = WORD_PATTERN.sub(lambda match: match[0] + (' ' + word if next(words) % every == 0 else ''), answer)
    prefix = WORD_PATTERN.sub(omit, style['prefix']).strip() if banned else style['prefix']
    return f'{prefix} {answer}' if prefix else answer


def missing_game_evidence(question, documents):
    variants = (r"\b(?:омах[а-я]*|omaha)\b", r"\b(?:разз[а-я]*|razz)\b", r"\b(?:стад[а-я]*|stud)\b")
    evidence = ' '.join(doc['title'] + ' ' + doc['text'] for doc in documents)
    return any(re.search(pattern, question, re.I) and not re.search(pattern, evidence, re.I)
               for pattern in variants)
