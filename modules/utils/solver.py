import asyncio
import importlib

import aiohttp

from modules.utils.data_store import read_json
from modules.utils.logger import get_logger

logger = get_logger('solver')

_providers = {}
_unknown_providers = set()
_dead_keys = set()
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


def has_keys():
    return any(
        (provider, key) not in _dead_keys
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
                if (provider, api_key) in _dead_keys:
                    continue

                logger.debug(f'Requesting {provider} token (key #{index}/{len(keys)})')
                try:
                    token = await handler(session, api_key, page_url, sitekey)
                    if token:
                        return provider, str(token)
                except SolverError as error:
                    if error.fatal:
                        _dead_keys.add((provider, api_key))
                        logger.warning(f'{provider} key #{index} disabled: {error}')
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
        _dead_keys.clear()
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
            logger.warning(f'Unsupported solver provider: {provider}')
        return None
