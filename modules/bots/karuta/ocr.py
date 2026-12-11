import difflib
import gc
import io
import re
import threading

import numpy as np
from PIL import Image, ImageDraw, ImageOps

from modules.utils import http
from modules.utils.logger import get_logger

logger = get_logger('karuta.ocr')

NAME_TOP = 0.12
NAME_BOTTOM = 0.26
SERIES_TOP = 0.72
SERIES_BOTTOM = 0.89
SERIES_CROP_MARGIN = 0.03
PRINT_TOP = 0.87
PRINT_BOTTOM = 0.94
TEXT_FIELDS = ('name', 'series', 'print')
MIN_CONFIDENCE_BY_FIELD = {'name': 0.18, 'series': 0.18, 'print': 0.12}

_HASH_DIGITS = str.maketrans({
    'O': '0', 'o': '0', 'I': '1', 'l': '1', '|': '1',
    'S': '5', 's': '5', 'B': '8', 'Z': '2', 'z': '2',
})
_PLAIN_DIGITS = str.maketrans({'O': '0', 'o': '0', 'I': '1', 'l': '1', '|': '1'})
_ALPHA_HOMOGLYPHS = str.maketrans({'0': 'o', '1': 'i', 'v': 'u'})

_reader = None
_ready = False
_lock = threading.RLock()


def is_ready():
    return _ready


def _warmup(reader):
    sample = Image.new('RGB', (480, 120), (30, 25, 22))
    draw = ImageDraw.Draw(sample)
    draw.text((24, 24), 'Character Name', fill=(235, 230, 220))
    draw.text((24, 68), 'Anime Series #1234', fill=(235, 230, 220))
    _predict(reader, [sample])


def _get_reader():
    global _reader, _ready
    with _lock:
        if _reader is None:
            import paddleocr

            reader = paddleocr.PaddleOCR(
                lang='en',
                use_doc_orientation_classify=False,
                use_doc_unwarping=False,
                use_textline_orientation=False,
            )
            _warmup(reader)
            _reader = reader
            _ready = True
            logger.debug('Loaded and warmed up PaddleOCR reader')
        return _reader


def preload_reader():
    try:
        _get_reader()
    except Exception as error:
        logger.warning(f'Failed to preload PaddleOCR reader: {error}')


def release_reader():
    global _reader, _ready
    with _lock:
        _ready = False
        reader = _reader
        _reader = None
        if reader is None:
            return
        reader.close()
        gc.collect()
    logger.debug('Released PaddleOCR reader')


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


def _predict(reader, crops):
    with _lock:
        predictions = reader.predict(input=[np.asarray(crop) for crop in crops])
    if len(predictions) != len(crops):
        raise RuntimeError(f'PaddleOCR returned {len(predictions)} results for {len(crops)} crops')
    return predictions


def _read_prediction(result, min_confidence):
    result_data = result.json
    if not isinstance(result_data, dict):
        raise TypeError('PaddleOCR returned an invalid result')
    result_data = result_data.get('res', result_data)
    texts = result_data.get('rec_texts')
    scores = result_data.get('rec_scores')
    polygons = result_data.get('rec_polys', result_data.get('dt_polys'))
    if texts is None or scores is None or polygons is None:
        raise KeyError('PaddleOCR result is missing text, score, or box data')
    if not len(texts) == len(scores) == len(polygons):
        raise RuntimeError('PaddleOCR returned mismatched text, score, and box results')
    spans = []
    for polygon, text, confidence in zip(polygons, texts, scores):
        stripped = (text or '').strip()
        if not stripped or float(confidence) < min_confidence:
            continue
        xs = [point[0] for point in polygon]
        ys = [point[1] for point in polygon]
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


def _read_texts(reader, crops, minimum_confidences):
    if len(crops) != len(minimum_confidences):
        raise ValueError('Each OCR crop must have one confidence threshold')
    return [
        _read_prediction(prediction, minimum_confidence)
        for prediction, minimum_confidence in zip(_predict(reader, crops), minimum_confidences)
    ]


def infer_card_count(width, height, hint=0):
    if hint and hint > 0:
        return hint
    if height <= 0:
        return 3
    guessed = round(width / (height * 0.665))
    return max(1, min(10, guessed))


def _prepare_drop_crops(image, count):
    width, height = image.size
    regions = []
    for index in range(count):
        left_x = round(index * width / count)
        right_x = round((index + 1) * width / count)
        card_image = image.crop((left_x, 0, right_x, height))
        slice_width = card_image.width
        regions.append({
            'name': _preprocess_box(
                card_image.crop((0, int(height * NAME_TOP), slice_width, int(height * NAME_BOTTOM))),
            ),
            'series': _preprocess_box(
                card_image.crop((0, int(height * SERIES_TOP), slice_width, int(height * SERIES_BOTTOM))),
                left_fraction=SERIES_CROP_MARGIN,
                right_fraction=SERIES_CROP_MARGIN,
            ),
            'print': _preprocess_box(
                card_image.crop((0, int(height * PRINT_TOP), slice_width, int(height * PRINT_BOTTOM))),
                left_fraction=0.25,
                right_fraction=0.05,
            ),
        })
    return regions


def parse_drop_bytes(data, card_count=0):
    with Image.open(io.BytesIO(data)) as source_image:
        image = source_image.convert('RGB')
    width, height = image.size
    count = infer_card_count(width, height, card_count)
    regions = _prepare_drop_crops(image, count)
    crops = [region[field] for region in regions for field in TEXT_FIELDS]
    minimum_confidences = [MIN_CONFIDENCE_BY_FIELD[field] for _ in regions for field in TEXT_FIELDS]
    with _lock:
        raw_texts = _read_texts(_get_reader(), crops, minimum_confidences)

    cards = []
    for index in range(count):
        field_start = index * len(TEXT_FIELDS)
        cards.append({
            'index': index,
            'name': clean_name(raw_texts[field_start]) or f'Card {index + 1}',
            'series': clean_name(raw_texts[field_start + 1]),
            'print': clean_print(raw_texts[field_start + 2]),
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

    card_words = _canonical_words(card_normalized)
    canonical_card = ' '.join(card_words)
    padded = f' {canonical_card} '
    compact_card = ''.join(card_words)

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
