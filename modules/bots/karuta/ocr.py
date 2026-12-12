import difflib
import gc
import io
import os
import re
import threading
import unicodedata
import warnings

import numpy as np
from PIL import Image, ImageDraw, ImageOps

from modules.utils import http
from modules.utils.logger import get_logger

logger = get_logger('karuta.ocr')

DETECTION_MODEL = 'PP-OCRv6_medium_det'
RECOGNITION_MODEL = 'PP-OCRv6_medium_rec'

NAME_TOP = 0.12
NAME_BOTTOM = 0.26
SERIES_TOP = 0.72
SERIES_BOTTOM = 0.89
SERIES_CROP_MARGIN = 0.10
PRINT_TOP = 0.87
PRINT_BOTTOM = 0.94
TEXT_FIELDS = ('name', 'series', 'print')
MIN_CONFIDENCE_BY_FIELD = {'name': 0.18, 'series': 0.18, 'print': 0.12}

_HASH_DIGITS = str.maketrans({
    'O': '0', 'o': '0', 'I': '1', 'l': '1', '|': '1',
    'S': '5', 's': '5', 'B': '8', 'Z': '2', 'z': '2',
})
_PLAIN_DIGITS = str.maketrans({'O': '0', 'o': '0', 'I': '1', 'l': '1', '|': '1'})

_reader = None
_ready = False
_lock = threading.Lock()


def is_ready():
    return _ready


def _warmup(reader):
    sample = Image.new('RGB', (480, 120), (30, 25, 22))
    draw = ImageDraw.Draw(sample)
    draw.text((24, 24), 'Character Name', fill=(235, 230, 220))
    draw.text((24, 68), 'Anime Series #1234', fill=(235, 230, 220))
    list(reader.predict(input=[np.asarray(sample)]))


def _get_reader():
    with _lock:
        return _load_reader()


def _load_reader():
    global _reader, _ready
    if _reader is not None:
        return _reader

    os.environ.setdefault('PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK', 'True')
    os.environ.setdefault('GLOG_minloglevel', '2')
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        import paddle
        import paddleocr

        use_gpu = False
        if paddle.device.is_compiled_with_cuda():
            try:
                use_gpu = paddle.device.cuda.device_count() > 0
            except Exception as error:
                logger.warning(f'CUDA device check failed, using CPU: {error}')
        options = {'device': 'gpu:0'} if use_gpu else {'device': 'cpu', 'enable_mkldnn': True, 'cpu_threads': os.cpu_count() or 4}
        reader = paddleocr.PaddleOCR(
            text_detection_model_name=DETECTION_MODEL,
            text_recognition_model_name=RECOGNITION_MODEL,
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
            **options,
        )
        _warmup(reader)
    _reader = reader
    _ready = True
    logger.debug(f"Loaded and warmed up PaddleOCR ({'GPU' if use_gpu else 'CPU'})")
    return _reader


def preload_reader():
    try:
        _get_reader()
    except Exception as error:
        logger.warning(f'Failed to preload PaddleOCR: {error}')


def release_reader():
    global _reader, _ready
    with _lock:
        _ready = False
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
        ys = [point[1] for point in polygon]
        spans.append((min(point[0] for point in polygon), (min(ys) + max(ys)) / 2.0, max(1.0, max(ys) - min(ys)), stripped))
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
        _preprocess_box(card_image.crop((0, int(height * NAME_TOP), width, int(height * NAME_BOTTOM)))),
        _preprocess_box(
            card_image.crop((0, int(height * SERIES_TOP), width, int(height * SERIES_BOTTOM))),
            SERIES_CROP_MARGIN,
            SERIES_CROP_MARGIN,
        ),
        _preprocess_box(card_image.crop((0, int(height * PRINT_TOP), width, int(height * PRINT_BOTTOM))), 0.25, 0.05),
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


def evaluate_static(card, rules, filter_config):
    rule_tier = match_card_rule(card, rules)
    if rule_tier is not None:
        return rule_tier
    max_print = int((filter_config or {}).get('print', 0) or 0)
    if max_print > 0 and int(card.get('print', 999999)) <= max_print:
        return 2
    return None


def select_cards(cards, rules, filter_config):
    config = filter_config or {}
    max_print = int(config.get('print', 0) or 0)
    min_wishlist = int(config.get('wishlist', 0) or 0)

    ranked = []
    for card in cards:
        print_number = int(card.get('print', 999999))
        wishes = card.get('wishes')
        rule_tier = match_card_rule(card, rules)

        if rule_tier == 0:
            tier = 0
            reason = 'card'
        elif rule_tier == 1:
            tier = 1
            reason = 'series'
        elif max_print > 0 and print_number <= max_print:
            tier = 2
            reason = 'print'
        elif min_wishlist > 0 and wishes is not None and int(wishes) >= min_wishlist:
            tier = 3
            reason = 'wishlist'
        else:
            continue

        card_copy = dict(card)
        card_copy['reason'] = reason
        primary = print_number if tier < 3 else -int(wishes)
        secondary = -(int(wishes) if wishes is not None else 0) if tier < 3 else print_number
        ranked.append((tier, primary, secondary, card['index'], card_copy))

    ranked.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
    return [item[4] for item in ranked]
