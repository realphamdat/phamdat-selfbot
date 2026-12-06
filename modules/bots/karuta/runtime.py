import asyncio
import threading

from modules.utils import cache
from modules.utils.data_store import deep_merge, read_json, read_lines
from modules.utils.logger import get_logger
from modules.bots.karuta.client import KarutaClient
from modules.bots.karuta.coordinator import Coordinator
from modules.bots.karuta.default import KARUTA_DEFAULT_CONFIG

logger = get_logger('karuta')

loop = None
thread = None
clients = []
coordinator = None
_loaded_state = None


def _load_config_and_tokens():
    raw_config = read_json('data/bots/karuta.json', {}) or {}
    config = deep_merge(KARUTA_DEFAULT_CONFIG, raw_config if isinstance(raw_config, dict) else {})
    tokens = [token for token in read_lines('data/bots/karuta/token.txt') if token and token != 'token']
    return config, tokens


def _load_full_state():
    config, tokens = _load_config_and_tokens()
    characters = read_lines('data/bots/karuta/character.txt')
    series = read_lines('data/bots/karuta/series.txt')
    return config, tokens, characters, series


def status():
    _, tokens = _load_config_and_tokens()
    return {
        'running': any(client.macro_enabled for client in clients),
        'accounts': len(clients),
        'configured': len(tokens),
        'captchas': cache.count('karuta'),
    }


def boot():
    global loop, thread
    if loop:
        return

    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=run_loop, name='karuta_runtime', daemon=True)
    thread.start()
    asyncio.run_coroutine_threadsafe(start_accounts(), loop)


def run_loop():
    asyncio.set_event_loop(loop)
    loop.run_forever()


async def start_accounts():
    global coordinator, _loaded_state
    config, tokens, characters, series = _load_full_state()
    _loaded_state = (config, tokens, characters, series)
    coordinator = Coordinator(clients, config)

    if not tokens:
        logger.debug('No accounts configured')
        return

    total = len(tokens)
    logger.info(f'Connecting {total} account(s)')
    for index, token_text in enumerate(tokens, 1):
        client = KarutaClient(token=token_text, config=config, coordinator=coordinator)
        clients.append(client)
        asyncio.create_task(run_client(client, token_text, index), name=f'karuta_account_{index}')


async def run_client(client, token_text, index=1):
    try:
        await client.start(token_text)
    except asyncio.CancelledError:
        pass
    except Exception as exc:
        logger.error(f'Account #{index} client error: {exc}')
    finally:
        if not client.is_closed():
            try:
                await client.close()
            except Exception:
                logger.exception('Failed to close client')
        if client.user is None and client in clients:
            clients.remove(client)
            logger.error(f'Account #{index} failed to log in, removed')


def start_macro():
    if not loop or not loop.is_running():
        return False
    if coordinator:
        config, _ = _load_config_and_tokens()
        coordinator.reload_filters(config)
    for client in clients:
        client.macro_enabled = True
    if clients:
        logger.debug(f'Macro enabled ({len(clients)} account(s))')
    return True


def stop_macro():
    for client in clients:
        client.macro_enabled = False
    if clients:
        logger.debug('Macro paused')


def shutdown():
    global loop, thread, coordinator, _loaded_state
    if not loop:
        return

    for client in clients:
        client.macro_enabled = False

    if loop.is_running():
        future = asyncio.run_coroutine_threadsafe(stop_accounts(), loop)
        try:
            future.result(timeout=20)
        except Exception:
            logger.exception('Shutdown failed')
        loop.call_soon_threadsafe(loop.stop)

    if thread and thread.is_alive():
        thread.join(timeout=10)

    clients.clear()
    coordinator = None
    loop = None
    thread = None
    _loaded_state = None


async def stop_accounts():
    if coordinator:
        coordinator.stop()
    await asyncio.gather(*(client.stop_runtime() for client in clients), return_exceptions=True)


def reload():
    if not loop or not loop.is_running():
        return

    future = asyncio.run_coroutine_threadsafe(reload_accounts(), loop)
    try:
        future.result(timeout=60)
    except Exception:
        logger.exception('Reload failed')


async def reload_accounts():
    global _loaded_state
    config, tokens, characters, series = _load_full_state()
    if (
        _loaded_state is not None
        and _loaded_state[0] == config
        and _loaded_state[1] == tokens
        and len(clients) == len(tokens)
        and all(not client.is_closed() for client in clients)
    ):
        if coordinator:
            coordinator.reload_filters(config)
        _loaded_state = (config, tokens, characters, series)
        return

    await stop_accounts()
    clients.clear()
    await start_accounts()
