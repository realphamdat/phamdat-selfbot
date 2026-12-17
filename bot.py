import threading
import time

from modules.bots.karuta import runtime as karuta
from modules.bots.owo import runtime as owo
from modules.bots.pokemeow import runtime as pokemeow
from modules.extensions.chat import runtime as chat
from modules.extensions.quest import runtime as quest
from modules.extensions.topgg import runtime as topgg_extension
from modules.utils import topgg
from modules.utils.logger import get_logger

logger = get_logger('bot')

BOTS = {'owo': owo, 'pokemeow': pokemeow, 'karuta': karuta}
EXTENSIONS = {'chat': chat, 'quest': quest, 'topgg': topgg_extension}

_running = False
_lock = threading.Lock()
_reload_lock = threading.Lock()


class BotManager:
    def __init__(self):
        self._start_time = None

    def boot(self):
        for bot in BOTS.values():
            bot.boot()

    @staticmethod
    def reload():
        with _reload_lock:
            for bot in BOTS.values():
                if hasattr(bot, 'reload'):
                    bot.reload()

    def start(self):
        global _running
        with _lock:
            if _running:
                return
            BotManager.reload()
            topgg.clear_stop()
            for bot in BOTS.values():
                bot.start_macro()
            for extension in EXTENSIONS.values():
                extension.start()
            _running = True
            self._start_time = time.time()
        logger.info('Macro started')

    def stop(self):
        global _running
        with _lock:
            if not _running:
                return
            for bot in BOTS.values():
                bot.stop_macro()
            for extension in EXTENSIONS.values():
                extension.stop()
            topgg.stop()
            _running = False
            self._start_time = None
        logger.info('Macro stopped')

    def shutdown(self):
        for bot in BOTS.values():
            bot.shutdown()
        for extension in EXTENSIONS.values():
            extension.stop()
        topgg.stop()

    def is_running(self):
        return _running

    def start_time(self):
        return self._start_time

    def status(self):
        return {name: bot.status() for name, bot in BOTS.items() if hasattr(bot, 'status')}

    def solve_captcha(self, captcha, answer=None):
        bot = BOTS.get(captcha.get('bot'))
        if bot and hasattr(bot, 'solve_captcha'):
            return bot.solve_captcha(captcha, answer)
        return None

    def delete_captcha(self, captcha):
        bot = BOTS.get(captcha.get('bot'))
        if bot and hasattr(bot, 'delete_captcha'):
            return bot.delete_captcha(captcha)
        return None
