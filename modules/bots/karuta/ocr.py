import difflib
import gc
import io
import os
import platform
import re
import threading
import unicodedata
import warnings

import numpy as np
from PIL import Image, ImageDraw

from modules.utils import http
from modules.utils.logger import get_logger

logger = get_logger('karuta.ocr')

DETECTION_MODEL = 'PP-OCRv6_medium_det'
RECOGNITION_MODEL = 'PP-OCRv6_medium_rec'

NAME_TOP = 0.12
NAME_BOTTOM = 0.26
SERIES_TOP = 0.72
SERIES_BOTTOM = 0.89
PRINT_TOP = 0.87
PRINT_BOTTOM = 0.94
MIN_CONFIDENCE_BY_FIELD = {'name': 0.18, 'series': 0.18, 'print': 0.12}
PRINT_TIER_RANKS = {'single': 1, 'low': 2, 'mid': 3}

_HASH_DIGITS = str.maketrans({
    'O': '0', 'o': '0', 'I': '1', 'l': '1', '|': '1',
    'S': '5', 's': '5', 'B': '8', 'Z': '2', 'z': '2',
})
_PLAIN_DIGITS = str.maketrans({'O': '0', 'o': '0', 'I': '1', 'l': '1', '|': '1'})

_reader = None
_ready = False
_failed = False
_lock = threading.Lock()


def is_ready():
    return _ready


def is_failed():
    return _failed


def _warmup(reader):
    sample = Image.new('RGB', (480, 120), (30, 25, 22))
    draw = ImageDraw.Draw(sample)
    draw.text((24, 24), 'Character Name', fill=(235, 230, 220))
    draw.text((24, 68), 'Anime Series #1234', fill=(235, 230, 220))
    list(reader.predict(input=[np.asarray(sample)]))


def _get_reader():
    with _lock:
        return _load_reader()


def _build_reader(device, use_mkldnn=True):
    import paddleocr

    options = {
        'text_detection_model_name': DETECTION_MODEL,
        'text_recognition_model_name': RECOGNITION_MODEL,
        'use_doc_orientation_classify': False,
        'use_doc_unwarping': False,
        'use_textline_orientation': False,
        'device': device,
    }
    if device == 'cpu':
        options['cpu_threads'] = min(4, os.cpu_count() or 4)
        if use_mkldnn and platform.machine().lower() in ('x86_64', 'amd64'):
            options['enable_mkldnn'] = True
    reader = paddleocr.PaddleOCR(**options)
    _warmup(reader)
    return reader


def _load_cpu_reader():
    is_x86 = platform.machine().lower() in ('x86_64', 'amd64')
    try:
        return _build_reader('cpu', use_mkldnn=is_x86)
    except Exception as error:
        if not is_x86:
            raise
        logger.warning(f'CPU MKLDNN OCR init failed ({error}), retrying without MKLDNN')
        return _build_reader('cpu', use_mkldnn=False)


def _load_reader():
    global _reader, _ready, _failed
    if _reader is not None:
        return _reader

    threads = str(min(4, os.cpu_count() or 4))
    os.environ.setdefault('OMP_NUM_THREADS', threads)
    os.environ.setdefault('MKL_NUM_THREADS', threads)
    os.environ.setdefault('PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK', 'True')
    os.environ.setdefault('GLOG_minloglevel', '2')
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        import paddle

        use_gpu = bool(paddle.device.is_compiled_with_cuda() and paddle.device.cuda.device_count() > 0)
        if use_gpu:
            try:
                reader = _build_reader('gpu:0')
                label = 'GPU'
            except Exception as error:
                logger.warning(f'GPU OCR init failed ({error}), falling back to CPU')
                reader = _load_cpu_reader()
                label = 'CPU'
        else:
            reader = _load_cpu_reader()
            label = 'CPU'

    _reader = reader
    _ready = True
    _failed = False
    logger.debug(f'Loaded and warmed up PaddleOCR ({label})')
    return _reader


def preload_reader():
    global _failed
    if _ready or _failed:
        return
    try:
        _get_reader()
    except Exception as error:
        _failed = True
        logger.warning(f'PaddleOCR unavailable ({error}), local card grabbing disabled')


def release_reader():
    global _reader, _ready, _failed
    with _lock:
        _ready = False
        _failed = False
        reader, _reader = _reader, None
        if reader is not None:
            reader.close()
    if reader is None:
        return
    gc.collect()
    logger.debug('Released PaddleOCR')


def normalize_text(text):
    normalized = unicodedata.normalize('NFKD', (text or '').casefold())
    characters = ''.join(
        character if character.isalnum() else ' '
        for character in normalized
        if not unicodedata.combining(character)
    )
    return ' '.join(characters.split())


def clean_name(raw):
    return ' '.join(unicodedata.normalize('NFC', raw or '').split())


def clean_print(raw):
    text = (raw or '').strip()
    hashed = re.search(r'#\s*([0-9OolISsBZz|]+)', text)
    if hashed:
        digits = re.search(r'\d+', hashed.group(1).translate(_HASH_DIGITS))
        if digits:
            return int(digits.group(0))
    for token in re.split(r'[\s·•.\-◈/|:]+', text):
        cleaned = re.sub(r'^[^0-9OolI|]+|[^0-9OolI|]+$', '', token)
        translated = cleaned.translate(_PLAIN_DIGITS)
        if re.search(r'\d', cleaned) and translated.isdigit():
            return int(translated)
    return 999999


def _read_lines(result, min_confidence):
    spans = []
    polygons = result['rec_polys']
    texts = result['rec_texts']
    scores = result['rec_scores']
    if not len(polygons) == len(texts) == len(scores):
        raise RuntimeError('PaddleOCR returned mismatched text, score, and box results')
    for polygon, text, confidence in zip(polygons, texts, scores):
        stripped = text.strip()
        if not stripped or float(confidence) < min_confidence:
            continue
        y_coordinates = [point[1] for point in polygon]
        spans.append((min(point[0] for point in polygon), (min(y_coordinates) + max(y_coordinates)) / 2.0, max(1.0, max(y_coordinates) - min(y_coordinates)), stripped))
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


def _card_crops(card_image, height):
    width = card_image.width
    return (
        card_image.crop((0, int(height * NAME_TOP), width, int(height * NAME_BOTTOM))),
        card_image.crop((0, int(height * SERIES_TOP), width, int(height * SERIES_BOTTOM))),
        card_image.crop((0, int(height * PRINT_TOP), width, int(height * PRINT_BOTTOM))),
    )


def parse_drop_bytes(data, card_count=0):
    with Image.open(io.BytesIO(data)) as source_image:
        image = source_image.convert('RGB')
    width, height = image.size
    count = infer_card_count(width, height, card_count)

    crops = []
    for index in range(count):
        card_image = image.crop((round(index * width / count), 0, round((index + 1) * width / count), height))
        crops.extend(np.asarray(crop) for crop in _card_crops(card_image, height))

    with _lock:
        results = list(_load_reader().predict(input=crops))
    if len(results) != len(crops):
        raise RuntimeError(f'PaddleOCR returned {len(results)} results for {len(crops)} crops')

    cards = []
    for index in range(count):
        offset = index * 3
        cards.append({
            'index': index,
            'name': clean_name(_read_lines(results[offset], MIN_CONFIDENCE_BY_FIELD['name'])) or f'Card {index + 1}',
            'series': clean_name(_read_lines(results[offset + 1], MIN_CONFIDENCE_BY_FIELD['series'])),
            'print': clean_print(_read_lines(results[offset + 2], MIN_CONFIDENCE_BY_FIELD['print'])),
            'wishes': None,
        })
    return cards


async def fetch_drop_bytes(url):
    return await http.fetch_bytes(url, timeout=15, attempts=http.DEFAULT_ATTEMPTS)


def parse_card_rules(lines):
    rules = []
    seen = set()
    for line in lines or ():
        if '|' in line:
            left, right = line.split('|', 1)
            character = normalize_text(left) or None
            series = normalize_text(right) or None
        else:
            character = None
            series = normalize_text(line) or None
        rule = (character, series)
        if (character or series) and rule not in seen:
            seen.add(rule)
            rules.append(rule)
    return rules


def _matches_target(card_normalized, target, allow_reversed_pair=False):
    if not card_normalized or not target:
        return False

    card_words = card_normalized.split()
    canonical_card = ' '.join(card_words)
    padded = f' {canonical_card} '
    compact_card = ''.join(card_words)

    target_words = target.split()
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
        return False

    window_size = len(target_words)
    for length in (window_size, window_size + 1):
        if length <= 0 or length > len(card_words):
            continue
        for start in range(len(card_words) - length + 1):
            phrase = ' '.join(card_words[start:start + length])
            if any(difflib.SequenceMatcher(None, phrase, variant).ratio() >= 0.86 for variant in variants):
                return True
    return False


def match_card_rule(card, rules):
    if not rules:
        return None
    card_name = normalize_text(card.get('name', ''))
    card_series = normalize_text(card.get('series', ''))

    for character, series in rules:
        if character is None:
            continue
        if _matches_target(card_name, character, allow_reversed_pair=True):
            if series is None or _matches_target(card_series, series):
                return 0

    for character, series in rules:
        if character is not None or series is None:
            continue
        if _matches_target(card_series, series):
            return 1

    return None


def select_cards(cards, rules, filter_config):
    config = filter_config or {}
    use_bot = bool(config.get('bot', False))
    min_wishlist = int(config.get('wishlist', 0) or 0)
    max_print = 0 if use_bot else int(config.get('print', 0) or 0)
    use_rare_print = use_bot and bool(config.get('rare_print', True))

    ranked = []
    for card in cards:
        raw_print = card.get('print')
        print_number = int(raw_print) if raw_print is not None else 999999
        print_tier = card.get('print_tier')
        tier_rank = PRINT_TIER_RANKS.get(print_tier, 9)
        wishes = card.get('wishes')
        wish_count = int(wishes) if wishes is not None else -1
        rule_tier = match_card_rule(card, rules)

        if rule_tier == 0:
            tier = 0
            reason = 'card'
            sort_key = (-wish_count, tier_rank, print_number)
        elif rule_tier == 1:
            tier = 1
            reason = 'series'
            sort_key = (-wish_count, tier_rank, print_number)
        elif min_wishlist > 0 and wish_count >= min_wishlist:
            tier = 2
            reason = 'wishlist'
            sort_key = (-wish_count, tier_rank, print_number)
        elif use_rare_print and print_tier in PRINT_TIER_RANKS:
            tier = 3
            reason = f'{print_tier}-print'
            sort_key = (tier_rank, print_number, -wish_count)
        elif max_print > 0 and print_number <= max_print:
            tier = 3
            reason = 'print'
            sort_key = (print_number, -wish_count, tier_rank)
        else:
            continue

        card_copy = dict(card)
        card_copy['reason'] = reason
        ranked.append((tier, sort_key, card['index'], card_copy))

    ranked.sort(key=lambda item: (item[0], item[1], item[2]))
    return [item[3] for item in ranked]
