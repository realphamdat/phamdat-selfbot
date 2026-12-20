import os
import shutil
import sys
import threading
import types

from modules.utils import http
from modules.utils.logger import get_logger

logger = get_logger('tunnel')

_stop = threading.Event()


def is_termux():
    return sys.platform == 'android' or 'TERMUX_VERSION' in os.environ or 'com.termux' in os.environ.get('PREFIX', '')


def prepare_binary():
    from pycloudflared import util

    runner = sys.modules['pycloudflared.try_cloudflare']
    system_binary = shutil.which('cloudflared')
    if system_binary:
        runner.get_info = lambda: types.SimpleNamespace(executable=system_binary)
        return
    if is_termux():
        raise RuntimeError('run: pkg install cloudflared')

    linux = util.download_url['linux']
    linux.setdefault('aarch64', linux['arm64'])
    for machine in ('armv7l', 'armv8l'):
        linux.setdefault(machine, linux['arm'])

    info = util.get_info()
    if info.system == 'darwin':
        return
    if not os.path.isfile(info.executable):
        logger.info('Downloading cloudflared')
        http.download_file(info.url, info.executable)
    if os.name != 'nt':
        os.chmod(info.executable, 0o755)


def _run(port):
    try:
        from pycloudflared import try_cloudflare
        prepare_binary()
        if _stop.is_set():
            return
        urls = try_cloudflare(port, verbose=False)
    except Exception as error:
        logger.warning(f'Unavailable ({error})')
        return

    threading.Thread(target=urls.process.stderr.read, name='cloudflared_stderr', daemon=True).start()
    if _stop.is_set():
        stop(port)
        return
    logger.info(f'Listening on {urls.tunnel}')


def start(port):
    _stop.clear()
    threading.Thread(target=_run, args=(port,), name='cloudflared_tunnel', daemon=True).start()


def stop(port):
    _stop.set()
    if 'pycloudflared.try_cloudflare' not in sys.modules:
        return
    from pycloudflared import try_cloudflare

    if int(port) in try_cloudflare.running:
        try_cloudflare.terminate(port)
