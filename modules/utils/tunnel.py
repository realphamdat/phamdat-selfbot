import importlib
import os
import shutil
import sys
import tempfile
import threading
import types

from modules.utils import http
from modules.utils.logger import get_logger

logger = get_logger('tunnel')

_stop = threading.Event()


def _drain(stream):
    if stream is None:
        return
    try:
        for _ in stream:
            pass
    except Exception:
        pass


def _terminate_process(runner_module, port, process):
    try:
        if int(port) in runner_module.try_cloudflare.running:
            runner_module.try_cloudflare.terminate(port)
        elif process is not None and process.poll() is None:
            process.terminate()
    except Exception:
        pass
    if process is not None:
        try:
            process.wait(timeout=3)
        except Exception:
            pass


def prepare_binary():
    from pycloudflared import util

    runner_module = importlib.import_module('pycloudflared.try_cloudflare')
    system_binary = shutil.which('cloudflared')
    if system_binary:
        runner_module.get_info = lambda: types.SimpleNamespace(executable=system_binary)
        return system_binary
    if (
        hasattr(sys, 'getandroidapilevel')
        or sys.platform == 'android'
        or 'TERMUX_VERSION' in os.environ
        or 'com.termux' in os.environ.get('PREFIX', '')
    ):
        raise RuntimeError('install Termux cloudflared: pkg install cloudflared')

    linux = util.download_url['linux']
    linux.setdefault('aarch64', linux['arm64'])
    for machine in ('armv7l', 'armv8l'):
        linux.setdefault(machine, linux['arm'])

    info = util.get_info()
    if os.path.isfile(info.executable):
        if os.name != 'nt' and not os.access(info.executable, os.X_OK):
            os.chmod(info.executable, 0o755)
        return info.executable

    logger.info('Downloading cloudflared')
    if info.system == 'darwin':
        temp_dir = tempfile.mkdtemp(prefix='cloudflared_')
        try:
            archive_path = os.path.join(temp_dir, 'cloudflared.tgz')
            http.download_file(info.url, archive_path, timeout=300)
            shutil.unpack_archive(archive_path, temp_dir)
            extracted = os.path.join(temp_dir, 'cloudflared')
            os.chmod(extracted, 0o755)
            os.replace(extracted, info.executable)
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)
    else:
        http.download_file(info.url, info.executable, timeout=300)
        if os.name != 'nt':
            os.chmod(info.executable, 0o755)
    return info.executable


def _run(port):
    try:
        from pycloudflared import try_cloudflare

        runner_module = importlib.import_module('pycloudflared.try_cloudflare')
        prepare_binary()
        if _stop.is_set():
            return
        urls = try_cloudflare(port, verbose=False)
    except Exception as error:
        logger.warning(f'Unavailable ({error})')
        return

    threading.Thread(target=_drain, args=(urls.process.stderr,), name='cloudflared_stderr', daemon=True).start()
    if _stop.is_set():
        _terminate_process(runner_module, port, urls.process)
        return
    logger.info(f'Listening on {urls.tunnel}')


def start(port):
    _stop.clear()
    threading.Thread(target=_run, args=(port,), name='cloudflared_tunnel', daemon=True).start()


def stop(port):
    _stop.set()
    if 'pycloudflared.try_cloudflare' not in sys.modules:
        return
    runner_module = sys.modules['pycloudflared.try_cloudflare']
    entry = runner_module.try_cloudflare.running.get(int(port))
    _terminate_process(runner_module, port, entry.process if entry else None)
