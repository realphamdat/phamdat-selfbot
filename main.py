import os
import signal

from app import run_server, set_bot_manager, socketio
from bot import BotManager
from modules.utils import identity
from modules.utils.data_store import read_json
from modules.utils.logger import get_logger, get_websocket_handler, setup_logging
from modules.utils.websocket import set_socketio


def _resolve_port():
    for key in ('PORT', 'SERVER_PORT'):
        raw = os.environ.get(key)
        if raw and raw.isdigit() and 1 <= int(raw) <= 65535:
            return int(raw)
    return 2010


def _handle_sigterm(*_):
    raise KeyboardInterrupt


def main():
    setup_logging()
    logger = get_logger('main')
    logger.info('Starting')

    if hasattr(signal, 'SIGTERM'):
        signal.signal(signal.SIGTERM, _handle_sigterm)

    set_socketio(socketio)
    get_websocket_handler().set_socketio(socketio)

    identity.patch_discord_library(identity.load(identity.default_source()))

    bot_manager = BotManager()
    set_bot_manager(bot_manager)

    try:
        bot_manager.boot()
        if (read_json('data/settings.json', {}) or {}).get('auto_start'):
            bot_manager.start()
        run_server(host='0.0.0.0', port=_resolve_port())
    except KeyboardInterrupt:
        logger.info('Shutting down')
    except Exception:
        logger.exception('Server error')
    finally:
        bot_manager.shutdown()


if __name__ == '__main__':
    main()
