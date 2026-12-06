import asyncio
import io
import re
import threading

import aiohttp
import numpy as np
from PIL import Image

NAME_TOP = 0.12
NAME_BOTTOM = 0.26
SERIES_TOP = 0.76
SERIES_BOTTOM = 0.89
PRINT_TOP = 0.87
PRINT_BOTTOM = 0.94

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


def _fix_mid_word_caps(name):
    return re.sub(r'(?<=[A-Z])([A-Z])(?=[a-z])', lambda match: match.group(1).lower(), name)


def clean_name(raw):
    name = re.sub(r'[^\x20-\x7E]', ' ', raw or '')
    name = re.sub(r'^[^A-Za-z0-9]+', '', name)
    name = re.sub(r'[^A-Za-z0-9!?:.]+$', '', name)
    name = re.sub(r'\s+', ' ', name).strip()
    name = _fix_mid_word_caps(name)
    name = re.sub(r'^[A-Z]{2,}(?=[a-z])', '', name)
    if name and name[0].islower():
        name = name[0].upper() + name[1:]
    name = re.sub(r'(?<= )!(?= )', 'I', name)
    name = re.sub(r'([a-z])([A-Z])', r'\1 \2', name)
    name = re.sub(r'([A-Z])([A-Z][a-z])', r'\1 \2', name)
    name = re.sub(r'([A-Za-z])(\d)', r'\1 \2', name)
    return name.strip()


def clean_print(raw):
    fixed = (raw or '').strip().translate(str.maketrans({'O': '0', 'o': '0', 'I': '1', 'l': '1', '|': '1'}))
    pair = re.search(r'#?\s*(\d+)\s*[^\d\s]+\s*\d+', fixed)
    if pair:
        return int(pair.group(1))
    single = re.search(r'#?\s*(\d+)', fixed)
    if single:
        return int(single.group(1))
    return 999999


def _preprocess_box(image, left_fraction=0.18, right_fraction=0.18):
    width, height = image.size
    left = int(width * left_fraction)
    right = max(left + 1, width - int(width * right_fraction))
    cropped = image.crop((left, 0, right, height))
    return cropped.resize((cropped.width * 3, cropped.height * 3), Image.Resampling.LANCZOS)


def infer_card_count(width, height, hint=0):
    if hint and hint > 0:
        return hint
    if height <= 0:
        return 3
    guessed = round(width / (height * 0.67))
    return max(1, min(10, guessed))


def parse_drop_bytes(data, card_count=0):
    image = Image.open(io.BytesIO(data)).convert('RGB')
    width, height = image.size
    count = infer_card_count(width, height, card_count)
    card_width = max(1, width // count)

    reader = _get_reader()
    cards = []

    for index in range(count):
        left_x = index * card_width
        right_x = width if index == count - 1 else (index + 1) * card_width
        card_image = image.crop((left_x, 0, right_x, height))
        slice_width = card_image.width

        name_crop = _preprocess_box(card_image.crop((0, int(height * NAME_TOP), slice_width, int(height * NAME_BOTTOM))))
        series_crop = _preprocess_box(card_image.crop((0, int(height * SERIES_TOP), slice_width, int(height * SERIES_BOTTOM))))
        print_crop = _preprocess_box(card_image.crop((0, int(height * PRINT_TOP), slice_width, int(height * PRINT_BOTTOM))), 0.25, 0.05)

        with _lock:
            raw_name = ' '.join(reader.readtext(np.asarray(name_crop), detail=0, paragraph=True)).strip()
            raw_series = ' '.join(reader.readtext(np.asarray(series_crop), detail=0, paragraph=True)).strip()
            raw_print = ' '.join(reader.readtext(np.asarray(print_crop), detail=0, paragraph=True)).strip()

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
    padded = f' {card_normalized} '
    for target in targets:
        if not target:
            continue
        if f' {target} ' in padded:
            return True
        if allow_reversed_pair:
            words = target.split()
            if len(words) == 2 and f' {words[1]} {words[0]} ' in padded:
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
