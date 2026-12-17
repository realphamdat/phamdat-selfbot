from app import run_server, set_bot_manager, socketio
from bot import BotManager
from modules.utils.logger import get_logger, get_websocket_handler, setup_logging
from modules.utils.websocket import set_socketio


def main():
    setup_logging()
    logger = get_logger('main')
    logger.info('Starting')

    set_socketio(socketio)
    get_websocket_handler().set_socketio(socketio)

    bot_manager = BotManager()
    bot_manager.boot()
    set_bot_manager(bot_manager)

    try:
        run_server(host='0.0.0.0', port=2010)
    except KeyboardInterrupt:
        logger.info('Shutting down')
    except Exception:
        logger.exception('Server error')
    finally:
        bot_manager.shutdown()


if __name__ == '__main__':
    main()
