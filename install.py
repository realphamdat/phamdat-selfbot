import json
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

TERMUX_CORE_PACKAGES = (
    'python', 'python-pip', 'git', 'cloudflared', 'build-essential', 'binutils',
    'libcurl', 'libffi', 'openssl', 'libandroid-support',
    'python-numpy', 'python-pillow', 'python-brotli', 'python-lxml', 'python-psutil',
)
TERMUX_OPTIONAL_PACKAGES = ('python-onnxruntime', 'python-torch', 'python-torchvision')

APT_PACKAGES = (
    'ca-certificates', 'git', 'python3', 'python3-pip', 'python3-dev', 'build-essential',
    'fonts-liberation', 'libfontconfig1', 'libgl1', 'libgomp1', 'libcairo2', 'libdbus-1-3',
    'libdrm2', 'libgbm1', 'libnspr4', 'libnss3', 'libpango-1.0-0', 'libx11-6', 'libxcb1',
    'libxcomposite1', 'libxdamage1', 'libxext6', 'libxfixes3', 'libxkbcommon0', 'libxrandr2',
    ('libasound2t64', 'libasound2'),
    ('libatk-bridge2.0-0t64', 'libatk-bridge2.0-0'),
    ('libatk1.0-0t64', 'libatk1.0-0'),
    ('libatspi2.0-0t64', 'libatspi2.0-0'),
    ('libcups2t64', 'libcups2'),
    ('libglib2.0-0t64', 'libglib2.0-0'),
)
DNF_CORE_PACKAGES = ('ca-certificates', 'git', 'python3-pip', 'python3-devel', 'gcc', 'gcc-c++')
DNF_RUNTIME_PACKAGES = (
    'mesa-libGL', 'libgomp', 'fontconfig', 'liberation-fonts', 'nss', 'nspr',
    'atk', 'at-spi2-atk', 'cups-libs', 'libdrm', 'dbus-libs', 'mesa-libgbm',
    'pango', 'cairo', 'libX11', 'libxcb', 'libXcomposite', 'libXdamage',
    'libXext', 'libXfixes', 'libxkbcommon', 'libXrandr', 'alsa-lib',
)
APK_PACKAGES = (
    'git', 'py3-pip', 'python3-dev', 'build-base', 'libffi-dev', 'openssl-dev', 'curl-dev',
    'ca-certificates', 'chromium', 'nss', 'freetype', 'harfbuzz', 'ttf-freefont',
    'libstdc++', 'glib', 'libgomp', 'mesa-gl',
)
PACMAN_PACKAGES = ('git', 'python-pip', 'base-devel', 'chromium', 'nss', 'libxss', 'alsa-lib', 'mesa')


def _is_termux():
    return sys.platform == 'android' or 'TERMUX_VERSION' in os.environ or 'com.termux' in os.environ.get('PREFIX', '')


def _run(*command, environment=None):
    merged_environment = {**os.environ, **environment} if environment else None
    return subprocess.run(command, env=merged_environment, check=False).returncode == 0


def _run_privileged(*command, environment=None):
    if hasattr(os, 'geteuid') and os.geteuid() != 0:
        if not shutil.which('sudo'):
            return False
        return _run('sudo', *command, environment=environment)
    return _run(*command, environment=environment)


def _resolve_apt_packages():
    names = [item for entry in APT_PACKAGES for item in (entry if isinstance(entry, tuple) else (entry,))]
    output = subprocess.run(('apt-cache', 'policy', *names), capture_output=True, text=True, check=False).stdout
    available = set()
    current = None
    for line in output.splitlines():
        if line and not line[0].isspace() and line.endswith(':'):
            current = line[:-1]
        elif current and 'Candidate:' in line and '(none)' not in line:
            available.add(current)

    selected = []
    for entry in APT_PACKAGES:
        if isinstance(entry, tuple):
            chosen = next((candidate for candidate in entry if candidate in available), None if available else entry[0])
            if chosen:
                selected.append(chosen)
        elif entry in available or not available:
            selected.append(entry)
    return selected


def prepare_system():
    if _is_termux():
        if not shutil.which('pkg'):
            return
        logger.info('Installing Termux packages')
        termux_environment = {'DEBIAN_FRONTEND': 'noninteractive'}
        _run('pkg', 'update', '-y', environment=termux_environment)
        _run('pkg', 'install', '-y', *TERMUX_CORE_PACKAGES, environment=termux_environment)
        for package in TERMUX_OPTIONAL_PACKAGES:
            if not _run('pkg', 'install', '-y', package, environment=termux_environment):
                logger.warning(f'Optional Termux package skipped: {package}')
        if not shutil.which('chromium') and not shutil.which('chromium-browser'):
            _run('pkg', 'install', '-y', 'x11-repo', environment=termux_environment)
            _run('pkg', 'update', '-y', environment=termux_environment)
            _run('pkg', 'install', '-y', 'chromium', environment=termux_environment)
        return

    if not sys.platform.startswith('linux'):
        return

    if shutil.which('apt-get'):
        logger.info('Installing Debian/Ubuntu system packages')
        apt_environment = {'DEBIAN_FRONTEND': 'noninteractive'}
        if not _run_privileged('apt-get', 'update', '-y', environment=apt_environment):
            logger.warning('Skipping system packages (root or sudo required)')
            return
        _run_privileged('apt-get', 'install', '-y', '--no-install-recommends', *_resolve_apt_packages(), environment=apt_environment)
    elif shutil.which('dnf') or shutil.which('yum'):
        manager = 'dnf' if shutil.which('dnf') else 'yum'
        logger.info('Installing Fedora/RHEL system packages')
        if not _run_privileged(manager, 'install', '-y', *DNF_CORE_PACKAGES):
            logger.warning('Skipping system packages (root or sudo required)')
            return
        _run_privileged(manager, 'install', '-y', *DNF_RUNTIME_PACKAGES)
    elif shutil.which('apk'):
        logger.info('Installing Alpine system packages')
        if not _run_privileged('apk', 'add', '--no-cache', *APK_PACKAGES):
            logger.warning('Skipping system packages (root or sudo required)')
    elif shutil.which('pacman'):
        logger.info('Installing Arch Linux system packages')
        if not _run_privileged('pacman', '-Sy', '--needed', '--noconfirm', *PACMAN_PACKAGES):
            logger.warning('Skipping system packages (root or sudo required)')


def clone_repository():
    if os.path.isfile('main.py') and os.path.isfile('requirements.txt'):
        return False
    if os.path.isfile(os.path.join(FOLDER, 'main.py')) and os.path.isfile(os.path.join(FOLDER, 'requirements.txt')):
        os.chdir(FOLDER)
        return True

    logger.info('Downloading repository')
    if shutil.which('git') and _run('git', 'clone', REPOSITORY_URL, FOLDER):
        os.chdir(FOLDER)
        return True

    with tempfile.TemporaryDirectory() as folder:
        archive_path = os.path.join(folder, 'repository.zip')
        request = urllib.request.Request(ARCHIVE_URL, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(request, timeout=180) as response, open(archive_path, 'wb') as handle:
            shutil.copyfileobj(response, handle, length=65536)
        with zipfile.ZipFile(archive_path) as archive:
            base = os.path.abspath(folder)
            for info in archive.infolist():
                target = os.path.abspath(os.path.join(base, info.filename))
                if os.path.commonpath([base, target]) == base:
                    archive.extract(info, base)
        shutil.move(os.path.join(folder, 'phamdat-selfbot-main'), FOLDER)
    os.chdir(FOLDER)
    return True


def _python_info(python_executable):
    probe = (
        'import importlib.metadata, json, os, sys, sysconfig;'
        'names = {distribution.metadata["Name"].lower() for distribution in importlib.metadata.distributions() if distribution.metadata.get("Name")};'
        'managed = sys.prefix == sys.base_prefix and os.path.isfile(os.path.join(sysconfig.get_path("stdlib"), "EXTERNALLY-MANAGED"));'
        'print(json.dumps({"version": list(sys.version_info[:2]), "managed": managed, "installed": sorted(names)}))'
    )
    result = subprocess.run((python_executable, '-c', probe), capture_output=True, text=True, check=True)
    return json.loads(result.stdout)


def install_packages():
    termux = _is_termux()
    python_executable = (shutil.which('python') or sys.executable) if termux else sys.executable
    if not _run(python_executable, '-m', 'pip', '--version'):
        _run(python_executable, '-m', 'ensurepip', '--upgrade')

    info = _python_info(python_executable)
    installed = set(info['installed'])
    python_version = tuple(info['version'])
    pip = [python_executable, '-m', 'pip', 'install']
    if info['managed']:
        pip.append('--break-system-packages')

    with open('requirements.txt', encoding='utf-8') as handle:
        requirements = [line.strip() for line in handle if line.strip() and not line.lstrip().startswith('#')]

    heavy = {package for group in HEAVY_GROUPS for package in group}
    core = [
        package for package in requirements
        if package not in heavy and not (termux and package.lower() in installed)
    ]

    logger.info('Installing core Python packages')
    if core and not _run(*pip, *core):
        sys.exit('Core Python packages failed to install')

    if termux:
        logger.info('PaddleOCR is unsupported on Termux; use filter.bot: true for Karuta')
    elif sys.platform.startswith('linux') and not shutil.which('nvidia-smi') and not {'torch', 'torchvision'}.issubset(installed):
        logger.info('Installing CPU PyTorch wheels')
        if _run(*pip, 'torch', 'torchvision', '--index-url', PYTORCH_CPU_INDEX_URL):
            installed.update(('torch', 'torchvision'))

    for group in HEAVY_GROUPS:
        is_paddle = group[0].startswith('paddlepaddle')
        if is_paddle and (termux or python_version >= (3, 14)):
            if not termux and python_version >= (3, 14):
                logger.info('PaddleOCR does not support Python 3.14 yet; use filter.bot: true for Karuta')
            continue
        if all(package.split('==')[0].lower() in installed for package in group):
            continue
        if not _run(*pip, *group):
            names = ', '.join(group)
            logger.warning(f'Skipped optional packages: {names}')


if __name__ == '__main__':
    try:
        prepare_system()
        entered_folder = clone_repository()
        install_packages()
        command = f'cd {FOLDER} && python main.py' if entered_folder else 'python main.py'
        logger.info(f'Installation complete, run: {command}')
    except KeyboardInterrupt:
        logger.info('Installation cancelled')
