import re

from modules.bots.karuta import ocr

CARD_COMPANION_ID = 1380936713639166082
KARIBBIT_ID = 1274445226064220273
QUEENS_RIGHT_LEG_ID = 1006025546045591632

DISCORD_EMOJI_PATTERN = re.compile(r'<a?:([a-zA-Z0-9_]+):\d+>')
COLON_EMOJI_PATTERN = re.compile(
    r':(k_[a-zA-Z0-9_]+|no_(?:[1-9]|10)|(?:single|low|mid)_print|[a-zA-Z0-9_]*flower|(?:[1-9]|10)(?:normal|glow|star)):'
)
CARD_COMPANION_LINE = re.compile(
    r'^(.*?)(?:<a?:no_([1-9]|10):\d+>|:no_([1-9]|10):)\s*`?[♡♥❤]\ufe0f?`?\s*`?([\d,]+)`?\s*·\s*(.+)$'
)
KARIBBIT_LINE = re.compile(
    r'^(.*?)(?:<a?:k_([1-9]|10):\d+>|:k_([1-9]|10):)\s*`?[♡♥❤]\ufe0f?`?\s*`?([\d,]+)`?\s*·\s*(.+)$'
)
QUEENS_RIGHT_LEG_LINE = re.compile(
    r'^(?:<a?:([1-9]|10)[a-zA-Z0-9_]*:\d+>|:([1-9]|10)[a-zA-Z0-9_]*:)\s*`?[♡♥❤]\ufe0f?\s*([\d,]+)\s*`?\s*(.+)$'
)
PRINT_NUMBER_SEGMENT = re.compile(r'^#\s*(\d+)$')
EDITION_SEGMENT = re.compile(r'^(?:◈|ed(?:ition)?\s*)\s*\d+$', re.IGNORECASE)
CARD_CODE_SEGMENT = re.compile(r'^`[a-z0-9]{5,8}`$')


def _extract_emoji_names(text):
    names = [match.lower() for match in DISCORD_EMOJI_PATTERN.findall(text)]
    names.extend(match.lower() for match in COLON_EMOJI_PATTERN.findall(text))
    return names


def _tier_from_print_number(print_number):
    if 1 <= print_number <= 9:
        return 'single'
    if 10 <= print_number <= 99:
        return 'low'
    if 100 <= print_number <= 999:
        return 'mid'
    return None


def _clean_field(raw):
    cleaned = DISCORD_EMOJI_PATTERN.sub('', raw or '')
    cleaned = COLON_EMOJI_PATTERN.sub('', cleaned)
    cleaned = cleaned.replace('**', '').replace('__', '').replace('`', '')
    return ocr.clean_name(cleaned)


def _split_clean_segments(tail):
    segments = []
    exact_print = None
    for raw_segment in re.split(r'\s*·\s*', tail):
        stripped = raw_segment.strip()
        if not stripped or CARD_CODE_SEGMENT.fullmatch(stripped):
            continue
        plain = DISCORD_EMOJI_PATTERN.sub('', stripped)
        plain = COLON_EMOJI_PATTERN.sub('', plain).strip().strip('`*_ ')
        if not plain or EDITION_SEGMENT.fullmatch(plain):
            continue
        print_match = PRINT_NUMBER_SEGMENT.fullmatch(plain)
        if print_match:
            exact_print = int(print_match.group(1))
            continue
        cleaned = _clean_field(stripped)
        if cleaned:
            segments.append(cleaned)
    return segments, exact_print


def parse_card_companion(text):
    cards_by_index = {}
    for raw_line in (text or '').splitlines():
        line = raw_line.strip()
        if not line or line.startswith('-#'):
            continue
        match = CARD_COMPANION_LINE.match(line)
        if not match:
            continue

        prefix = match.group(1)
        slot_index = int(match.group(2) or match.group(3)) - 1
        wishes = int(match.group(4).replace(',', ''))
        tail = match.group(5).strip()

        print_tier = None
        for emoji_name in _extract_emoji_names(f'{prefix} {tail}'):
            if emoji_name == 'single_print':
                print_tier = 'single'
                break
            if emoji_name == 'low_print':
                print_tier = 'low'
                break
            if emoji_name == 'mid_print':
                print_tier = 'mid'
                break

        segments, exact_print = _split_clean_segments(tail)
        if not segments:
            continue
        if print_tier is None and exact_print is not None:
            print_tier = _tier_from_print_number(exact_print)

        cards_by_index[slot_index] = {
            'index': slot_index,
            'name': segments[0],
            'series': ' · '.join(segments[1:]) if len(segments) > 1 else '',
            'print': exact_print,
            'print_tier': print_tier,
            'wishes': wishes,
        }
    return [cards_by_index[index] for index in sorted(cards_by_index)]


def parse_karibbit(text):
    cards_by_index = {}
    for raw_line in (text or '').splitlines():
        line = raw_line.strip()
        if not line or line.startswith('-#'):
            continue
        match = KARIBBIT_LINE.match(line)
        if not match:
            continue

        prefix = match.group(1)
        slot_index = int(match.group(2) or match.group(3)) - 1
        wishes = int(match.group(4).replace(',', ''))
        tail = match.group(5).strip()

        print_tier = None
        for emoji_name in _extract_emoji_names(f'{prefix} {tail}'):
            if emoji_name in ('k_sp', 'single_print'):
                print_tier = 'single'
                break
            if emoji_name in ('k_lp', 'low_print'):
                print_tier = 'low'
                break
            if emoji_name in ('k_mp', 'mid_print'):
                print_tier = 'mid'
                break

        segments, exact_print = _split_clean_segments(tail)
        if not segments:
            continue
        if print_tier is None and exact_print is not None:
            print_tier = _tier_from_print_number(exact_print)

        cards_by_index[slot_index] = {
            'index': slot_index,
            'name': segments[0],
            'series': ' · '.join(segments[1:]) if len(segments) > 1 else '',
            'print': exact_print,
            'print_tier': print_tier,
            'wishes': wishes,
        }
    return [cards_by_index[index] for index in sorted(cards_by_index)]


def parse_queens_right_leg(text):
    cards_by_index = {}
    for raw_line in (text or '').splitlines():
        line = raw_line.strip()
        if not line or line.startswith('-#'):
            continue
        match = QUEENS_RIGHT_LEG_LINE.match(line)
        if not match:
            continue

        slot_index = int(match.group(1) or match.group(2)) - 1
        wishes = int(match.group(3).replace(',', ''))
        rest = match.group(4).strip()

        parts = re.split(r'\s*·\s*(?=\*\*)', rest, maxsplit=1)
        if len(parts) == 2:
            raw_series, right = parts
        elif '·' in rest:
            raw_series, right = rest.rsplit('·', 1)
        else:
            raw_series, right = '', rest

        right = right.strip()
        bold_match = re.match(r'^\*\*(.+?)\*\*(?=\s*(?:\[|\(|<|$))(.*)$', right)
        if bold_match:
            name = _clean_field(bold_match.group(1))
            suffix = bold_match.group(2)
        else:
            bracket_split = re.split(r'\s*(?=\[|\(\d{1,3}%\))', right, maxsplit=1)
            name = _clean_field(bracket_split[0])
            suffix = bracket_split[1] if len(bracket_split) > 1 else ''

        if not name:
            continue

        clean_suffix = suffix.replace('*', '').replace('_', '').lower()
        if 'single-print' in clean_suffix or 'single print' in clean_suffix:
            print_tier = 'single'
        elif 'low-print' in clean_suffix or 'low print' in clean_suffix:
            print_tier = 'low'
        elif 'mid-print' in clean_suffix or 'mid print' in clean_suffix:
            print_tier = 'mid'
        else:
            print_tier = None

        cards_by_index[slot_index] = {
            'index': slot_index,
            'name': name,
            'series': _clean_field(raw_series),
            'print': None,
            'print_tier': print_tier,
            'wishes': wishes,
        }
    return [cards_by_index[index] for index in sorted(cards_by_index)]


BOT_PARSERS = {
    CARD_COMPANION_ID: (0, parse_card_companion),
    KARIBBIT_ID: (1, parse_karibbit),
    QUEENS_RIGHT_LEG_ID: (2, parse_queens_right_leg),
}


def parse_analysis(text, author_id=None):
    if author_id in BOT_PARSERS:
        rank, parser = BOT_PARSERS[author_id]
        return rank, parser(text)
    for rank, parser in BOT_PARSERS.values():
        cards = parser(text)
        if cards:
            return rank, cards
    return None, []


def merge_cards(bucket, bot_rank, cards):
    for card in cards:
        index = card['index']
        existing = bucket.get(index)
        if existing is None:
            merged = dict(card)
            merged['bot_rank'] = bot_rank
            bucket[index] = merged
            continue

        if bot_rank <= existing['bot_rank']:
            if card.get('name'):
                existing['name'] = card['name']
            if card.get('series'):
                existing['series'] = card['series']
            existing['bot_rank'] = bot_rank
        elif not existing.get('series') and card.get('series'):
            existing['series'] = card['series']

        if card.get('wishes') is not None:
            current_wishes = existing.get('wishes')
            existing['wishes'] = max(current_wishes, card['wishes']) if current_wishes is not None else card['wishes']

        if card.get('print') is not None:
            current_print = existing.get('print')
            existing['print'] = min(current_print, card['print']) if current_print is not None else card['print']

        new_tier = card.get('print_tier')
        if new_tier in ocr.PRINT_TIER_RANKS:
            old_tier = existing.get('print_tier')
            if old_tier not in ocr.PRINT_TIER_RANKS or ocr.PRINT_TIER_RANKS[new_tier] < ocr.PRINT_TIER_RANKS[old_tier]:
                existing['print_tier'] = new_tier
