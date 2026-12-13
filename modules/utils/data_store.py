from copy import deepcopy
import json
import os
import tempfile


def read_text(path, default=''):
    try:
        with open(path, encoding='utf-8') as handle:
            return handle.read()
    except FileNotFoundError:
        return default


def write_text(path, content):
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write(content)


def read_lines(path):
    result = []
    for line in read_text(path, '').splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith('#'):
            result.append(stripped)
    return result


def read_json(path, default=None):
    try:
        with open(path, encoding='utf-8') as handle:
            return json.load(handle)
    except FileNotFoundError:
        return default


def write_json(path, data):
    folder = os.path.dirname(path) or '.'
    os.makedirs(folder, exist_ok=True)
    descriptor, temp_path = tempfile.mkstemp(prefix='.tmp-', suffix='.json', dir=folder, text=True)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
            json.dump(data, handle, indent=4, ensure_ascii=False)
            handle.write('\n')
        os.replace(temp_path, path)
    except Exception:
        try:
            os.remove(temp_path)
        except OSError:
            pass
        raise


def validate_json_text(content):
    return json.loads(content)


def deep_merge(defaults, user_config):
    base = deepcopy(defaults or {})
    if not isinstance(user_config, dict):
        return base
    for key, value in user_config.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            base[key] = deep_merge(base[key], value)
        else:
            base[key] = deepcopy(value)
    return base
