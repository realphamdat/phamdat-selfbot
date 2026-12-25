import asyncio
import threading

import discord

from modules.bots.karuta import ocr
from modules.bots.karuta.client import KarutaClient
from modules.bots.karuta.coordinator import Coordinator
from modules.bots.karuta.default import KARUTA_DEFAULT_CONFIG
from modules.utils import cache, identity
from modules.utils.data_store import deep_merge, read_json, read_lines
from modules.utils.logger import get_logger

logger = get_logger('karuta')

loop = None
thread = None
clients = []
coordinator = None
_loaded_state = None


def _uses_ocr(config):
    return bool(config.get('grab') and not (config.get('filter') or {}).get('bot', False))


def _load_config_and_tokens():
    raw_config = read_json('data/bots/karuta.json', {}) or {}
    config = deep_merge(KARUTA_DEFAULT_CONFIG, raw_config if isinstance(raw_config, dict) else {})
    tokens = []
    seen = set()
    for line in read_lines('data/bots/karuta/tokens.txt'):
        token, source, payload = identity.parse_token_entry(line)
        if not token or token in seen:
            continue
        seen.add(token)
        tokens.append((token, source, payload))
    return config, tokens


def _load_full_state():
    config, tokens = _load_config_and_tokens()
    cards = read_lines('data/bots/karuta/cards.txt')
    return config, tokens, cards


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
    asyncio.run_coroutine_threadsafe(start_accounts(), loop).result(timeout=15)


def run_loop():
    asyncio.set_event_loop(loop)
    loop.run_forever()


async def start_accounts():
    global coordinator, _loaded_state
    config, tokens, cards = _load_full_state()
    _loaded_state = (config, tokens, cards)
    coordinator = Coordinator(clients, config)

    if not tokens:
        ocr.release_reader()
        logger.debug('No accounts configured')
        return

    if _uses_ocr(config):
        if not ocr.is_ready() and not ocr.is_failed():
            threading.Thread(target=ocr.preload_reader, name='karuta_ocr_preload', daemon=True).start()
    else:
        ocr.release_reader()

    total = len(tokens)
    logger.info(f'Connecting {total} account(s)')
    for index, (token_text, source, payload) in enumerate(tokens, 1):
        client = KarutaClient(
            token=token_text,
            config=config,
            coordinator=coordinator,
            client_source=source,
            client_identity_payload=payload,
        )
        clients.append(client)
        asyncio.create_task(run_client(client, token_text, index), name=f'karuta_account_{index}')


async def run_client(client, token_text, index=1):
    try:
        await client.start(token_text)
    except asyncio.CancelledError:
        pass
    except discord.LoginFailure:
        logger.error(f'Account #{index} login failed: invalid token')
    except discord.ConnectionClosed as error:
        if error.code == 4004:
            logger.error(f'Account #{index} gateway authentication failed (4004)')
        else:
            logger.error(f'Account #{index} gateway closed ({error.code}): {error.reason}')
    except Exception as error:
        logger.error(f'Account #{index} client error: {error}')
    finally:
        if not client.is_closed():
            try:
                await client.close()
            except Exception:
                logger.exception(f'Account #{index} failed to close client')
        if client.user is None and client in clients:
            clients.remove(client)


def start_macro():
    if not loop or not loop.is_running():
        return False
    config, _ = _load_config_and_tokens()
    if coordinator:
        coordinator.reload_filters(config)
    if not _uses_ocr(config):
        ocr.release_reader()
    elif clients and not ocr.is_ready() and not ocr.is_failed():
        threading.Thread(target=ocr.preload_reader, name='karuta_ocr_preload', daemon=True).start()
    for client in clients:
        client.reminders_synced = False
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

    ocr.release_reader()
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
    config, tokens, cards = _load_full_state()
    if (
        _loaded_state is not None
        and _loaded_state[1] == tokens
        and len(clients) == len(tokens)
        and all(not client.is_closed() for client in clients)
    ):
        if _loaded_state[0] == config and _loaded_state[2] == cards:
            return
        if coordinator:
            coordinator.reload_filters(config)
        if not _uses_ocr(config):
            ocr.release_reader()
        elif clients and not ocr.is_ready() and not ocr.is_failed():
            threading.Thread(target=ocr.preload_reader, name='karuta_ocr_preload', daemon=True).start()
        _loaded_state = (config, tokens, cards)
        logger.debug('Reloaded config and card list')
        return

    await stop_accounts()
    clients.clear()
    await start_accounts()
