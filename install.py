import importlib.metadata
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] [%(name)s] %(message)s', datefmt='%H:%M:%S')
logger = logging.getLogger('install')

REPOSITORY_URL = 'https://github.com/realphamdat/phamdat-selfbot.git'
ARCHIVE_URL = 'https://github.com/realphamdat/phamdat-selfbot/archive/refs/heads/main.zip'
FOLDER = 'phamdat-selfbot'
PYTORCH_CPU_INDEX_URL = 'https://download.pytorch.org/whl/cpu'
HEAVY_GROUPS = (('onnxruntime',), ('torch', 'torchvision'), ('paddlepaddle==3.2.2', 'paddleocr'), ('DrissionPage',))
TERMUX_PACKAGES = ('git', 'cloudflared', 'clang', 'make', 'pkg-config', 'libcurl', 'libffi', 'openssl', 'libjpeg-turbo', 'zlib', 'python-numpy', 'python-pillow')
TERMUX_OPTIONAL_PACKAGES = ('python-onnxruntime', 'python-torch', 'python-torchvision')
MODELS = (
    ('onnxruntime', 'assets/models/owo_captcha.onnx', 'https://github.com/realphamdat/phamdat-selfbot/releases/download/assets/owo_captcha.onnx'),
    ('torch', 'assets/models/pokemeow_captcha.pt', 'https://github.com/realphamdat/phamdat-selfbot/releases/download/assets/pokemeow_captcha.pt'),
)

termux = sys.platform == 'android' or 'TERMUX_VERSION' in os.environ


def run(*command):
    return subprocess.run(command, check=False).returncode == 0


def installed(name):
    try:
        importlib.metadata.distribution(name.split('==')[0])
        return True
    except importlib.metadata.PackageNotFoundError:
        return False


def prepare_termux():
    logger.info('Installing Termux packages')
    run('pkg', 'update', '-y')
    run('pkg', 'install', '-y', *TERMUX_PACKAGES)
    if not shutil.which('chromium'):
        run('pkg', 'install', '-y', 'x11-repo', 'tur-repo')
        run('pkg', 'install', '-y', 'chromium')
    for package in TERMUX_OPTIONAL_PACKAGES:
        run('pkg', 'install', '-y', package)


def clone_repository():
    if os.path.isfile('main.py') and os.path.isfile('requirements.txt'):
        return
    if os.path.isfile(os.path.join(FOLDER, 'main.py')):
        os.chdir(FOLDER)
        return

    logger.info('Downloading repository')
    if shutil.which('git') and run('git', 'clone', REPOSITORY_URL, FOLDER):
        os.chdir(FOLDER)
        return

    with tempfile.TemporaryDirectory() as folder:
        archive = os.path.join(folder, 'repository.zip')
        urllib.request.urlretrieve(ARCHIVE_URL, archive)
        with zipfile.ZipFile(archive) as handle:
            handle.extractall(folder)
        shutil.move(os.path.join(folder, 'phamdat-selfbot-main'), FOLDER)
    os.chdir(FOLDER)


def install_packages():
    with open('requirements.txt', encoding='utf-8') as handle:
        requirements = [line.strip() for line in handle if line.strip()]
    heavy = {package for group in HEAVY_GROUPS for package in group}
    pip = (sys.executable, '-m', 'pip', 'install')

    logger.info('Installing core packages')
    if not run(*pip, *(package for package in requirements if package not in heavy)):
        sys.exit('Core packages failed to install')

    if termux:
        logger.info('PaddleOCR is not supported on Termux, use filter.bot: true for Karuta')
    elif sys.platform.startswith('linux') and not shutil.which('nvidia-smi'):
        run(*pip, 'torch', 'torchvision', '--index-url', PYTORCH_CPU_INDEX_URL)

    for group in HEAVY_GROUPS:
        if termux and group[0] == 'paddlepaddle==3.2.2':
            continue
        if not all(installed(package) for package in group) and not run(*pip, *group):
            names = ', '.join(group)
            logger.warning(f'Skipped {names}')


def download_assets():
    sys.path.insert(0, os.getcwd())
    from modules.utils import http, topgg, tunnel

    for package, path, url in MODELS:
        if installed(package) and not os.path.isfile(path):
            logger.info(f'Downloading {path}')
            http.download_file(url, path)
    if termux:
        return
    if installed('DrissionPage') and topgg.find_browser() is None:
        topgg.install_browser()
    if installed('pycloudflared'):
        tunnel.prepare_binary()


if __name__ == '__main__':
    if termux:
        prepare_termux()
    clone_repository()
    install_packages()
    download_assets()
    logger.info('Done, run: python main.py')
