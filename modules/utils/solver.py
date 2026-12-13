import asyncio
import importlib
import time

import aiohttp

from modules.utils.data_store import read_json
from modules.utils.logger import format_duration, get_logger

logger = get_logger('solver')

KEY_COOLDOWNS = (300, 900, 1800)

_providers = {}
_unknown_providers = set()
_key_state = {}
_last_config = None


class SolverError(Exception):
    def __init__(self, message, fatal=False):
        super().__init__(message)
        self.fatal = fatal


async def read_response(response):
    try:
        data = await response.json(content_type=None)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def is_auto_open():
    config = (read_json('data/settings.json', {}) or {}).get('captcha_solver')
    return bool(config.get('auto_open')) if isinstance(config, dict) else False


def _is_key_ready(provider, api_key):
    state = _key_state.get((provider, api_key))
    return state is None or time.monotonic() >= state[1]


def has_keys():
    return any(
        _is_key_ready(provider, key)
        for provider, keys in _load_entries()
        for key in keys
    )


async def solve_hcaptcha(page_url, sitekey):
    entries = _load_entries()
    if not entries:
        return None, None

    timeout = aiohttp.ClientTimeout(total=35, connect=10)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        for provider, keys in entries:
            module = _load_provider(provider)
            handler = getattr(module, 'solve_hcaptcha', None)
            if not handler:
                continue

            for index, api_key in enumerate(keys, 1):
                if not _is_key_ready(provider, api_key):
                    continue

                logger.debug(f'Requesting {provider} token (key #{index}/{len(keys)})')
                try:
                    token = await handler(session, api_key, page_url, sitekey)
                    if token:
                        _key_state.pop((provider, api_key), None)
                        return provider, str(token)
                except SolverError as error:
                    if error.fatal:
                        strikes = _key_state.get((provider, api_key), (0, 0.0))[0] + 1
                        cooldown = KEY_COOLDOWNS[min(strikes - 1, len(KEY_COOLDOWNS) - 1)]
                        _key_state[(provider, api_key)] = (strikes, time.monotonic() + cooldown)
                        logger.warning(f'{provider} key #{index} paused for {format_duration(cooldown)}: {error}')
                    else:
                        logger.warning(f'{provider} key #{index} failed: {error}')
                except (aiohttp.ClientError, asyncio.TimeoutError) as error:
                    logger.warning(f'{provider} key #{index} network error: {error}')

    return None, None


def _load_entries():
    global _last_config
    config = (read_json('data/settings.json', {}) or {}).get('captcha_solver')
    if not isinstance(config, dict):
        return []

    if config != _last_config:
        _last_config = config
        _key_state.clear()
        _unknown_providers.clear()

    entries = []
    for name, raw_keys in config.items():
        provider = str(name).strip().lower()
        if not provider.isidentifier() or not isinstance(raw_keys, list):
            continue
        keys = list(dict.fromkeys(key.strip() for key in raw_keys if isinstance(key, str) and key.strip()))
        if keys and _load_provider(provider):
            entries.append((provider, keys))
    return entries


def _load_provider(provider):
    if provider in _providers:
        return _providers[provider]
    try:
        module = importlib.import_module(f'modules.solvers.{provider}')
        _providers[provider] = module
        return module
    except ModuleNotFoundError:
        if provider not in _unknown_providers:
            _unknown_providers.add(provider)
            logger.warning(f'Unsupported provider: {provider}')
        return None
