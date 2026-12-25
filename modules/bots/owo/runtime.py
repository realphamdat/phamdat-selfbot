import asyncio
import threading

import discord

from modules.bots.owo.captcha import Captcha
from modules.bots.owo.client import OWOClient
from modules.bots.owo.default import OWO_DEFAULT_CONFIG
from modules.bots.owo.interaction import Interaction
from modules.utils import cache
from modules.utils.data_store import deep_merge, read_json
from modules.utils.logger import get_logger

logger = get_logger('owo')

loop = None
thread = None
clients = []
clients_by_user = {}
interaction = None
_loaded_raw = None


def _raw_accounts():
    raw = read_json('data/bots/owo.json', {}) or {}
    return {
        token: config
        for token, config in raw.items()
        if token and token != 'token' and isinstance(config, dict)
    }


def status():
    accounts = _raw_accounts()
    return {
        'running': any(client.macro_enabled for client in clients),
        'accounts': len(clients),
        'configured': len(accounts),
        'captchas': cache.count('owo'),
    }


def boot():
    global loop, thread, interaction
    if loop:
        return

    interaction = Interaction(clients)
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=run_loop, name='owo_runtime', daemon=True)
    thread.start()
    asyncio.run_coroutine_threadsafe(start_accounts(), loop).result(timeout=15)


def run_loop():
    asyncio.set_event_loop(loop)
    loop.run_forever()


async def start_accounts():
    global _loaded_raw
    raw = _raw_accounts()
    _loaded_raw = raw
    accounts = {token: deep_merge(OWO_DEFAULT_CONFIG, config) for token, config in raw.items()}
    if not accounts:
        logger.debug('No accounts configured')
        return

    if any(account.get('solve_image_captcha') for account in accounts.values()):
        threading.Thread(target=Captcha.preload, name='owo_captcha_preload', daemon=True).start()

    total = len(accounts)
    logger.info(f'Connecting {total} account(s)')
    for index, (token_text, config) in enumerate(accounts.items(), 1):
        client = OWOClient(token=token_text, config=config, clients=clients, interaction=interaction)
        clients.append(client)
        asyncio.create_task(run_client(client, token_text, index), name=f'owo_account_{index}')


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
    for client in clients:
        client.macro_enabled = True
    if clients:
        logger.debug(f'Macro enabled ({len(clients)} account(s))')
    return True


def stop_macro():
    for client in clients:
        client.macro_enabled = False
        client.reset_quest_state()
        client.quest_fetched = False
    if clients:
        logger.debug('Macro paused')


def shutdown():
    global loop, thread, interaction, _loaded_raw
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
    clients_by_user.clear()
    interaction = None
    loop = None
    thread = None
    _loaded_raw = None


async def stop_accounts():
    await asyncio.gather(*(client.stop_runtime() for client in clients), return_exceptions=True)
    if interaction:
        interaction.stop()


def solve_captcha(captcha, answer=None):
    if not loop or not loop.is_running():
        return None
    client = find_client(captcha)
    if not client:
        return None
    return asyncio.run_coroutine_threadsafe(Captcha.handle_web_solve(client, captcha, answer), loop)


def delete_captcha(captcha):
    if not loop or not loop.is_running():
        return None
    client = find_client(captcha)
    if not client:
        return None
    return asyncio.run_coroutine_threadsafe(Captcha.handle_web_delete(client), loop)


def find_client(captcha):
    user_id = str(captcha.get('user_id', ''))
    if user_id in clients_by_user:
        return clients_by_user[user_id]

    for client in clients:
        user = getattr(client, 'user', None)
        if user and str(user.id) == user_id:
            clients_by_user[user_id] = client
            return client


def reload():
    if not loop or not loop.is_running():
        return

    future = asyncio.run_coroutine_threadsafe(reload_accounts(), loop)
    try:
        future.result(timeout=60)
    except Exception:
        logger.exception('Reload failed')


async def reload_accounts():
    raw = _raw_accounts()
    if raw == _loaded_raw and len(clients) == len(raw) and all(not client.is_closed() for client in clients):
        return

    await asyncio.gather(*(client.stop_runtime() for client in clients), return_exceptions=True)

    clients.clear()
    clients_by_user.clear()
    if interaction:
        interaction.reset()

    await start_accounts()
