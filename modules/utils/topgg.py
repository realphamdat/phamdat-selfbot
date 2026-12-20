import json
import os
import platform
import re
import shutil
import stat
import sys
import tempfile
import threading
import urllib.request
import zipfile
from urllib.parse import urlparse

from curl_cffi import requests as curl

from modules.utils import http
from modules.utils.logger import format_duration, get_logger

logger = get_logger('topgg')

DEFAULT_COOLDOWN = 12 * 3600
COOLDOWN_BUFFER = 5
CHROME_MANIFEST_URL = 'https://googlechromelabs.github.io/chrome-for-testing/last-known-good-versions-with-downloads.json'

_lock = threading.Lock()
_stop = threading.Event()
_unavailable_warned = False
_browser_failed = False

COOLDOWN_SCRIPT = '''
const now = Date.now();
for (const element of document.querySelectorAll('section, div, h2, p')) {
    const key = Object.keys(element).find(name => name.startsWith('__reactFiber$'));
    if (!key) continue;
    for (let fiber = element[key], depth = 0; fiber && depth < 12; depth++, fiber = fiber.return) {
        const state = fiber.memoizedProps && fiber.memoizedProps.state;
        if (state && state.type === 'cooldown' && typeof state.value === 'number' && state.value > now) {
            return Math.ceil((state.value - now) / 1000);
        }
        for (let hook = fiber.memoizedState; hook; hook = hook.next) {
            const current = hook.memoizedState && hook.memoizedState.current;
            const voteStatus = current && current.state && current.state.data
                && current.state.data.entity && current.state.data.entity.voteStatus;
            if (voteStatus && voteStatus.timeUntilNextVote) {
                const target = new Date(voteStatus.timeUntilNextVote).getTime();
                if (target > now) return Math.ceil((target - now) / 1000);
            }
        }
    }
}
return 0;
'''

BROWSERS = [
    ('chrome-win64', 'chrome.exe'),
    ('chrome-win32', 'chrome.exe'),
    ('chrome-linux64', 'chrome'),
    ('chrome-linux-arm64', 'chrome'),
    ('chrome-linux', 'chrome'),
    ('chrome-mac-arm64', 'Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'),
    ('chrome-mac-x64', 'Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'),
    ('chrome', 'chrome.exe'),
    ('chrome', 'chrome'),
    ('chrome', 'Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'),
]

SYSTEM_BROWSERS = ('google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser')


def stop():
    _stop.set()


def clear_stop():
    global _unavailable_warned, _browser_failed
    _unavailable_warned = False
    _browser_failed = False
    _stop.clear()


def _warn_unavailable(message):
    global _unavailable_warned
    if not _unavailable_warned:
        _unavailable_warned = True
        logger.warning(message)


def _chrome_platform():
    machine = platform.machine().lower()
    if sys.platform.startswith('win'):
        return 'win64' if '64' in machine else 'win32'
    if sys.platform == 'darwin':
        return 'mac-arm64' if machine in ('arm64', 'aarch64') else 'mac-x64'
    return 'linux-arm64' if machine in ('arm64', 'aarch64') else 'linux64'


def _ensure_executable(folder, binary_path):
    if os.name == 'nt':
        return
    targets = [
        binary_path,
        os.path.join(folder, 'chrome_crashpad_handler'),
        os.path.join(folder, 'chrome-sandbox'),
    ]
    for item in targets:
        if os.path.isfile(item) and not os.access(item, os.X_OK):
            try:
                os.chmod(item, 0o755)
            except OSError:
                pass


def _extract_zip(archive_path, destination):
    base = os.path.abspath(destination)
    with zipfile.ZipFile(archive_path) as archive:
        for info in archive.infolist():
            target = os.path.abspath(os.path.join(base, info.filename))
            if os.path.commonpath([base, target]) != base:
                continue
            mode = info.external_attr >> 16
            if os.name != 'nt' and stat.S_ISLNK(mode):
                link_target = archive.read(info).decode('utf-8')
                os.makedirs(os.path.dirname(target), exist_ok=True)
                if os.path.lexists(target):
                    os.remove(target)
                os.symlink(link_target, target)
                continue
            archive.extract(info, base)
            if os.name != 'nt' and mode and os.path.isfile(target):
                os.chmod(target, mode & 0o777)


def _system_browser_paths():
    if os.name == 'nt':
        roots = (
            os.environ.get('PROGRAMFILES'),
            os.environ.get('PROGRAMFILES(X86)'),
            os.environ.get('LOCALAPPDATA'),
        )
        return [
            os.path.join(root, 'Google', 'Chrome', 'Application', 'chrome.exe')
            for root in roots
            if root
        ]
    if sys.platform == 'darwin':
        return [
            '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
            '/Applications/Chromium.app/Contents/MacOS/Chromium',
        ]
    return []


def find_browser():
    roots = (os.getcwd(), os.path.dirname(os.path.abspath(sys.argv[0])))
    for root in dict.fromkeys(roots):
        for folder, binary in BROWSERS:
            folder_path = os.path.join(root, folder)
            path = os.path.join(folder_path, binary)
            if os.path.isfile(path):
                _ensure_executable(folder_path, path)
                return path

    for name in SYSTEM_BROWSERS:
        found = shutil.which(name)
        if found:
            return found

    for path in _system_browser_paths():
        if os.path.isfile(path):
            return path
    return None


def _is_termux():
    return (
        hasattr(sys, 'getandroidapilevel')
        or sys.platform == 'android'
        or 'TERMUX_VERSION' in os.environ
        or 'com.termux' in os.environ.get('PREFIX', '')
    )


def install_browser():
    global _browser_failed
    if _browser_failed:
        return None
    if _is_termux():
        _browser_failed = True
        _warn_unavailable('Vote unavailable (install Termux Chromium: pkg install x11-repo && pkg install chromium)')
        return None

    target_platform = _chrome_platform()
    temp_dir = tempfile.mkdtemp(prefix='topgg_install_')
    try:
        request = urllib.request.Request(CHROME_MANIFEST_URL, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(request, timeout=30) as response:
            manifest = json.loads(response.read().decode('utf-8'))
        downloads = manifest['channels']['Stable']['downloads']['chrome']
        entry = next((item for item in downloads if item['platform'] == target_platform), None)
        if entry is None:
            _browser_failed = True
            _warn_unavailable(f'Vote unavailable (no Chrome build for {target_platform})')
            return None

        logger.info(f'Downloading Chrome for Testing ({target_platform})')
        archive_path = os.path.join(temp_dir, 'chrome.zip')
        http.download_file(entry['url'], archive_path, timeout=600)
        _extract_zip(archive_path, os.getcwd())
        path = find_browser()
        if path:
            logger.info(f'Installed Chrome for Testing ({target_platform})')
            return path
        _browser_failed = True
        _warn_unavailable('Vote unavailable (Chrome binary missing after extraction)')
        return None
    except Exception as error:
        _browser_failed = True
        _warn_unavailable(f'Vote unavailable (failed to download Chrome: {error})')
        return None
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def _user_agent():
    if os.name == 'nt':
        return 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
    if sys.platform == 'darwin':
        return 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
    return 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'


def _build_options(chromium_options_cls, path, profile_dir):
    options = chromium_options_cls().set_browser_path(path).set_tmp_path(profile_dir).auto_port()
    options.headless(True)
    options.set_argument('--disable-gpu')
    options.set_argument('--mute-audio')
    options.set_argument('--window-size', '1280,800')
    options.set_argument('--disable-blink-features', 'AutomationControlled')
    options.set_user_agent(_user_agent())
    if sys.platform.startswith(('linux', 'android')) or _is_termux():
        options.set_argument('--no-sandbox')
        options.set_argument('--disable-setuid-sandbox')
        options.set_argument('--disable-dev-shm-usage')
    return options


def _wait_url(page, text, steps):
    for _ in range(steps):
        if _stop.is_set():
            return False
        if text in page.url:
            return True
        if _stop.wait(0.5):
            return False
    return False


def _authorize_oauth(auth_url, token):
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:109.0) Gecko/20100101 Firefox/111.0',
        'Accept': '*/*',
        'Accept-Language': 'en-US,en;q=0.5',
        'Content-Type': 'application/json',
        'Origin': 'https://discord.com',
        'Referer': auth_url,
        'Authorization': token,
        'Sec-Fetch-Dest': 'empty',
        'Sec-Fetch-Mode': 'cors',
        'Sec-Fetch-Site': 'same-origin',
    }
    endpoint = 'https://discord.com/api/v9/oauth2/authorize?' + urlparse(auth_url).query

    for attempt in range(1, http.DEFAULT_ATTEMPTS + 1):
        if _stop.is_set():
            return None
        try:
            response = curl.post(
                endpoint,
                headers=headers,
                json={'permissions': '0', 'authorize': True},
                impersonate='chrome',
                timeout=30,
            )
            if response.status_code == 200:
                return response.json().get('location')
            if response.status_code in http.RETRYABLE_STATUSES and attempt < http.DEFAULT_ATTEMPTS:
                delay = 2 ** (attempt - 1)
                logger.warning(f'Discord OAuth consent failed (HTTP {response.status_code}), retry {attempt}/{http.DEFAULT_ATTEMPTS} in {delay}s')
                if _stop.wait(delay):
                    return None
                continue
            logger.warning(f'Discord OAuth consent failed (HTTP {response.status_code})')
            return None
        except Exception as error:
            if attempt >= http.DEFAULT_ATTEMPTS:
                logger.warning(f'Discord OAuth consent failed after {http.DEFAULT_ATTEMPTS} attempts: {error}')
                return None
            delay = 2 ** (attempt - 1)
            logger.warning(f'Discord OAuth consent error ({error}), retry {attempt}/{http.DEFAULT_ATTEMPTS} in {delay}s')
            if _stop.wait(delay):
                return None
    return None


def _vote(bot_id, token):
    global _browser_failed
    if _browser_failed:
        return 'unavailable', 0

    try:
        from DrissionPage import ChromiumOptions, ChromiumPage
    except ImportError as error:
        _browser_failed = True
        _warn_unavailable(f'Vote unavailable ({error})')
        return 'unavailable', 0

    path = find_browser() or install_browser()
    if not path or _stop.is_set():
        return ('unavailable' if not path else None), 0
    logger.debug(f'Starting vote for bot {bot_id}')

    vote_url = f'https://top.gg/bot/{bot_id}/vote'
    login_url = f'https://top.gg/auth/login?redir=%2Fbot%2F{bot_id}%2Fvote'

    profile_dir = tempfile.mkdtemp(prefix='topgg_profile_')
    page = None
    try:
        try:
            page = ChromiumPage(_build_options(ChromiumOptions, path, profile_dir))
        except Exception as error:
            _browser_failed = True
            _warn_unavailable(f'Vote unavailable (Chrome failed to start: {error})')
            return 'unavailable', 0

        for attempt in range(1, http.DEFAULT_ATTEMPTS + 1):
            if _stop.is_set():
                return None, 0
            logger.debug(f'Opening login ({attempt}/{http.DEFAULT_ATTEMPTS})')
            page.get(login_url)
            if not page.wait.ele_displayed('xpath://button[contains(., "Login with Discord")]', timeout=25):
                continue
            page.run_js(
                'document.querySelectorAll("button").forEach(e=>{let t=(e.textContent||"").trim().toLowerCase();'
                'if(t.indexOf("login with discord")>=0)e.click();});'
            )
            if _wait_url(page, 'discord.com/oauth2/authorize', 30):
                break
        authorize_url = page.url
        if 'discord.com/oauth2/authorize' not in authorize_url:
            logger.warning('Failed to reach Discord OAuth page')
            return None, 0
        logger.debug('Discord OAuth page loaded')

        location = _authorize_oauth(authorize_url, token)
        if not location:
            return None, 0
        logger.debug('Discord OAuth consent accepted')

        if _stop.is_set():
            return None, 0
        page.get(location)
        page.wait.doc_loaded(timeout=20)
        if _stop.is_set():
            return None, 0
        page.get(vote_url)
        page.wait.doc_loaded(timeout=20)
        logger.debug('Vote page loaded')

        _dismiss_consent(page)
        button = _wait_vote_ready(page)
        if button == 'already':
            cooldown = _resolve_cooldown(page)
            logger.debug(f'Already voted (remaining {format_duration(cooldown)})')
            return 'already', cooldown
        if button is None:
            logger.warning('Vote button timed out before becoming ready')
            return None, 0

        if not _click_vote(page, button):
            logger.warning('Failed to click vote button')
            return None, 0
        logger.debug('Clicked vote button, awaiting confirmation')

        outcome = _wait_confirmation(page)
        logger.debug(f'Vote confirmation result: {outcome}')
        if not outcome:
            return None, 0

        if outcome == 'voted' and not _stop.is_set():
            try:
                page.get(vote_url)
                page.wait.doc_loaded(timeout=15)
            except Exception:
                pass
        cooldown = _resolve_cooldown(page)
        return outcome, cooldown
    finally:
        if page is not None:
            try:
                page.quit()
            except Exception:
                pass
        shutil.rmtree(profile_dir, ignore_errors=True)


def _click_containing(page, *words):
    for button in (page.eles('css:button') or []):
        try:
            if any(word in (button.text or '').lower() for word in words):
                button.click()
                return True
        except Exception:
            pass
    return False


def _dismiss_consent(page):
    _click_containing(page, 'agree', 'accept')
    _click_containing(page, 'reject', 'refuse', 'decline')
    _stop.wait(0.5)


def _body(page):
    try:
        element = page.ele('tag:body')
        return (element.text or '').lower() if element else ''
    except Exception:
        return ''


def _parse_cooldown_text(body_text):
    match = re.search(r'vote again in\s+([^\n.]+)', body_text or '', re.IGNORECASE)
    segment = match.group(1).lower() if match else (body_text or '').lower()
    if any(phrase in segment for phrase in ('less than a minute', 'a moment', 'few seconds')):
        return 60

    clock = re.search(r'\b(\d{1,2}):(\d{2}):(\d{2})\b', segment)
    if clock:
        return int(clock.group(1)) * 3600 + int(clock.group(2)) * 60 + int(clock.group(3))

    if match:
        normalized = re.sub(r'\ban?\s+(hour|minute|second)\b', r'1 \1', segment)
        total = 0.0
        for value, unit in re.findall(r'(\d+(?:\.\d+)?)\s*(h(?:ours?|rs?)?|m(?:in(?:ute)?s?)?|s(?:ec(?:ond)?s?)?)\b', normalized):
            amount = float(value)
            if unit.startswith('h'):
                total += amount * 3600
            elif unit.startswith('m'):
                total += amount * 60
            else:
                total += amount
        if total > 0:
            return int(total)
    return 0


def _extract_cooldown(page):
    try:
        exact = int(page.run_js(COOLDOWN_SCRIPT) or 0)
        if exact > 0:
            return exact + COOLDOWN_BUFFER
    except Exception:
        pass

    parsed = _parse_cooldown_text(_body(page))
    if parsed > 0:
        return parsed + COOLDOWN_BUFFER
    return 0


def _resolve_cooldown(page):
    for _ in range(6):
        if _stop.is_set():
            break
        cooldown = _extract_cooldown(page)
        if cooldown > 0:
            return cooldown
        if _stop.wait(0.8):
            break
    return DEFAULT_COOLDOWN


def _wait_vote_ready(page):
    for _ in range(45):
        if _stop.is_set():
            return None
        body_text = _body(page)
        if 'already voted' in body_text or 'you can vote again in' in body_text:
            return 'already'
        try:
            button = page.ele('css:button.button-primary', timeout=1)
        except Exception:
            button = None
        if button is not None:
            try:
                label = (button.text or '').strip().lower()
                if button.states.is_enabled and 'vote' in label:
                    return button
            except Exception:
                pass
        _dismiss_consent(page)
        if _stop.wait(1):
            return None
    return None


def _click_vote(page, button):
    try:
        button.click()
        return True
    except Exception:
        pass
    try:
        page.run_js('let b=document.querySelector("button.button-primary");if(b)b.click();')
        return True
    except Exception:
        return False


def _wait_confirmation(page):
    for _ in range(15):
        if _stop.is_set():
            return None
        if _stop.wait(1):
            return None
        body_text = _body(page)
        if any(keyword in body_text for keyword in ('thanks for voting', 'thank you for voting', 'voted for', 'vote received')):
            return 'voted'
        if 'already voted' in body_text or 'you can vote again in' in body_text:
            return 'already'
    return None


def vote(bot_id, token):
    with _lock:
        if _stop.is_set():
            logger.debug('Vote skipped (stop requested)')
            return None, 0
        return _vote(bot_id, token)
