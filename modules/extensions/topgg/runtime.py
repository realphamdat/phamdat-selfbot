import threading

from modules.extensions.topgg import main
from modules.utils.logger import get_logger

get_logger(main.logger.name)

_thread = None
_stop = None


def start():
    global _thread, _stop
    if _thread and _thread.is_alive():
        return
    _stop = threading.Event()
    _thread = threading.Thread(target=main.main, args=(_stop,), name='topgg_runtime', daemon=True)
    _thread.start()


def stop():
    if _stop:
        _stop.set()
    if _thread and _thread.is_alive():
        _thread.join(timeout=15)
