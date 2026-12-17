import os
import re
import sys
import threading
import time
from urllib.parse import urlparse

from curl_cffi import requests as curl
from DrissionPage import ChromiumOptions, ChromiumPage

from modules.utils import http
from modules.utils.logger import format_duration, get_logger

logger = get_logger('topgg')

DEFAULT_COOLDOWN = 12 * 3600
COOLDOWN_BUFFER = 5

_lock = threading.Lock()
_stop = threading.Event()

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
    ('chrome-linux', 'chrome'),
    ('chrome-mac-arm64', 'Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'),
    ('chrome-mac-x64', 'Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'),
    ('chrome', 'chrome.exe'),
    ('chrome', 'chrome'),
    ('chrome', 'Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'),
]


def stop():
    _stop.set()


def clear_stop():
    _stop.clear()


def find_browser():
    roots = (os.getcwd(), os.path.dirname(os.path.abspath(sys.argv[0])))
    for root in dict.fromkeys(roots):
        for folder, binary in BROWSERS:
            path = os.path.join(root, folder, binary)
            if os.path.isfile(path):
                return path
    return None


def _wait_url(page, text, steps):
    for _ in range(steps):
        if _stop.is_set():
            return False
        if text in page.url:
            return True
        time.sleep(0.5)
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
    path = find_browser()
    if not path:
        logger.error('Chrome for Testing binary not found')
        return None, 0
    logger.debug(f'Starting vote for bot {bot_id}')

    vote_url = f'https://top.gg/bot/{bot_id}/vote'
    login_url = f'https://top.gg/auth/login?redir=%2Fbot%2F{bot_id}%2Fvote'

    page = ChromiumPage(ChromiumOptions().set_browser_path(path).auto_port())
    try:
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
        try:
            page.quit()
        except Exception:
            pass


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
    time.sleep(0.5)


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
        time.sleep(0.8)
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
        time.sleep(1)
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
        time.sleep(1)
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
