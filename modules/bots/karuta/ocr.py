import asyncio
import difflib
import io
import re
import threading

import aiohttp
import numpy as np
from PIL import Image, ImageOps

NAME_TOP = 0.12
NAME_BOTTOM = 0.26
SERIES_TOP = 0.76
SERIES_BOTTOM = 0.89
PRINT_TOP = 0.87
PRINT_BOTTOM = 0.94

_HASH_DIGITS = str.maketrans({
    'O': '0', 'o': '0', 'I': '1', 'l': '1', '|': '1',
    'S': '5', 's': '5', 'B': '8', 'Z': '2', 'z': '2',
})
_PLAIN_DIGITS = str.maketrans({'O': '0', 'o': '0', 'I': '1', 'l': '1', '|': '1'})
_ALPHA_HOMOGLYPHS = str.maketrans({'0': 'o', '1': 'i'})

_reader = None
_lock = threading.Lock()


def _get_reader():
    global _reader
    with _lock:
        if _reader is None:
            import easyocr
            _reader = easyocr.Reader(['en'], gpu=False, verbose=False)
        return _reader


def normalize_text(text):
    return ' '.join(re.findall(r'[a-z0-9]+', (text or '').lower()))


def _canonical_words(normalized):
    words = []
    for token in normalized.split():
        if not token.isdigit() and any(char.isalpha() for char in token):
            token = token.translate(_ALPHA_HOMOGLYPHS)
        words.append(token)
    return words


def _fix_mid_word_caps(name):
    return re.sub(r'(?<=[A-Z])([A-Z])(?=[a-z])', lambda match: match.group(1).lower(), name)


def clean_name(raw):
    name = re.sub(r'[^\x20-\x7E]', ' ', raw or '')
    name = re.sub(r'^[^A-Za-z0-9]+', '', name)
    name = re.sub(r'[^A-Za-z0-9!?:.)\]]+$', '', name)
    name = re.sub(r'\s+', ' ', name).strip()
    name = re.sub(r'^[A-Z]{2,}(?=[A-Z][a-z]{2,})', '', name)
    name = _fix_mid_word_caps(name)
    if name and name[0].islower():
        name = name[0].upper() + name[1:]
    name = re.sub(r'(?<= )!(?= )', 'I', name)
    name = re.sub(r'([a-z])([A-Z])', r'\1 \2', name)
    name = re.sub(r'([A-Za-z])(\d)', r'\1 \2', name)
    return name.strip()


def clean_print(raw):
    text = (raw or '').strip()
    if not text:
        return 999999
    hashed = re.search(r'#\s*([0-9OolISsBZz|]+)', text)
    if hashed:
        digits = re.search(r'\d+', hashed.group(1).translate(_HASH_DIGITS))
        if digits:
            return int(digits.group(0))
    for token in re.split(r'[\s·•.\-◈/|:]+', text):
        cleaned = re.sub(r'^[^0-9OolI|]+|[^0-9OolI|]+$', '', token)
        translated = cleaned.translate(_PLAIN_DIGITS)
        if translated.isdigit():
            return int(translated)
    fallback = re.search(r'\d+', text.translate(_PLAIN_DIGITS))
    return int(fallback.group(0)) if fallback else 999999


def _preprocess_box(image, left_fraction=0.18, right_fraction=0.18):
    width, height = image.size
    left = int(width * left_fraction)
    right = max(left + 1, width - int(width * right_fraction))
    cropped = image.crop((left, 0, right, height))
    resized = cropped.resize((cropped.width * 3, cropped.height * 3), Image.Resampling.LANCZOS)
    array = np.asarray(resized)
    edges = np.concatenate((array[0, :], array[-1, :], array[:, 0], array[:, -1]), axis=0)
    border_color = tuple(int(channel) for channel in np.median(edges, axis=0))
    return ImageOps.expand(resized, border=12, fill=border_color)


def _read_text(reader, crop, min_confidence=0.18):
    detections = reader.readtext(np.asarray(crop), detail=1)
    spans = []
    for box, text, confidence in detections:
        stripped = (text or '').strip()
        if not stripped or float(confidence) < min_confidence:
            continue
        xs = [point[0] for point in box]
        ys = [point[1] for point in box]
        spans.append((min(xs), (min(ys) + max(ys)) / 2.0, max(1.0, max(ys) - min(ys)), stripped))
    if not spans:
        return ''
    spans.sort(key=lambda item: item[1])
    lines = []
    for min_x, center_y, span_height, stripped in spans:
        if lines and abs(center_y - lines[-1][0]) <= max(12.0, min(span_height, lines[-1][1]) * 0.55):
            lines[-1][2].append((min_x, stripped))
        else:
            lines.append([center_y, span_height, [(min_x, stripped)]])
    return ' '.join(text for _, _, items in lines for _, text in sorted(items, key=lambda pair: pair[0])).strip()


def infer_card_count(width, height, hint=0):
    if hint and hint > 0:
        return hint
    if height <= 0:
        return 3
    guessed = round(width / (height * 0.665))
    return max(1, min(10, guessed))


def parse_drop_bytes(data, card_count=0):
    image = Image.open(io.BytesIO(data)).convert('RGB')
    width, height = image.size
    count = infer_card_count(width, height, card_count)

    reader = _get_reader()
    cards = []

    for index in range(count):
        left_x = round(index * width / count)
        right_x = round((index + 1) * width / count)
        card_image = image.crop((left_x, 0, right_x, height))
        slice_width = card_image.width

        name_crop = _preprocess_box(card_image.crop((0, int(height * NAME_TOP), slice_width, int(height * NAME_BOTTOM))))
        series_crop = _preprocess_box(card_image.crop((0, int(height * SERIES_TOP), slice_width, int(height * SERIES_BOTTOM))))
        print_crop = _preprocess_box(card_image.crop((0, int(height * PRINT_TOP), slice_width, int(height * PRINT_BOTTOM))), 0.25, 0.05)

        with _lock:
            raw_name = _read_text(reader, name_crop)
            raw_series = _read_text(reader, series_crop)
            raw_print = _read_text(reader, print_crop, min_confidence=0.12)

        name = clean_name(raw_name) or f'Card {index + 1}'
        series = clean_name(raw_series)
        print_number = clean_print(raw_print)

        cards.append({
            'index': index,
            'name': name,
            'series': series,
            'print': print_number,
        })

    return cards


async def fetch_and_parse(url, card_count=0):
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
        async with session.get(url) as response:
            if response.status != 200:
                return []
            data = await response.read()
    return await asyncio.to_thread(parse_drop_bytes, data, card_count)


def _matches_any(card_normalized, targets, allow_reversed_pair=False):
    if not card_normalized or not targets:
        return False
    card_words = _canonical_words(card_normalized)
    canonical_card = ' '.join(card_words)
    padded = f' {canonical_card} '
    compact_card = ''.join(card_words)

    for target in targets:
        if not target:
            continue
        target_words = _canonical_words(target)
        canonical_target = ' '.join(target_words)
        if f' {canonical_target} ' in padded:
            return True

        variants = [canonical_target]
        if allow_reversed_pair and len(target_words) == 2:
            reversed_target = f'{target_words[1]} {target_words[0]}'
            if f' {reversed_target} ' in padded:
                return True
            variants.append(reversed_target)

        compact_target = ''.join(target_words)
        if len(compact_target) >= 6:
            if compact_target in compact_card:
                return True
            if allow_reversed_pair and len(target_words) == 2 and f'{target_words[1]}{target_words[0]}' in compact_card:
                return True

        if len(canonical_target) < 6:
            continue

        window_size = len(target_words)
        for length in (window_size, window_size + 1):
            if length <= 0 or length > len(card_words):
                continue
            for start in range(len(card_words) - length + 1):
                phrase = ' '.join(card_words[start:start + length])
                if any(difflib.SequenceMatcher(None, phrase, variant).ratio() >= 0.86 for variant in variants):
                    return True
    return False


def select_cards(cards, filter_config, characters, series_list):
    max_print = int(filter_config.get('print', 0) or 0)
    use_character = bool(filter_config.get('character'))
    use_series = bool(filter_config.get('series'))

    normalized_characters = [normalize_text(entry) for entry in (characters or ()) if normalize_text(entry)]
    normalized_series = [normalize_text(entry) for entry in (series_list or ()) if normalize_text(entry)]

    ranked = []
    for card in cards:
        card_normalized = normalize_text(card.get('name', ''))
        series_normalized = normalize_text(card.get('series', ''))
        print_number = int(card.get('print', 999999))

        if use_character and _matches_any(card_normalized, normalized_characters, allow_reversed_pair=True):
            tier = 0
        elif use_series and _matches_any(series_normalized, normalized_series):
            tier = 1
        elif max_print > 0 and print_number <= max_print:
            tier = 2
        else:
            continue

        ranked.append((tier, print_number, card['index'], card))

    ranked.sort(key=lambda item: (item[0], item[1], item[2]))
    return [item[3] for item in ranked]
