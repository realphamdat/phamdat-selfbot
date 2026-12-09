import os
import sys
import threading
import time
from urllib.parse import urlparse

from curl_cffi import requests as curl
from DrissionPage import ChromiumOptions, ChromiumPage

from modules.utils import http
from modules.utils.logger import get_logger

logger = get_logger('top.gg')

_lock = threading.Lock()
_stop = threading.Event()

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
    base = os.path.dirname(os.path.abspath(sys.argv[0]))
    for folder, binary in BROWSERS:
        path = os.path.join(base, folder, binary)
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
        return False
    logger.debug(f'Starting vote for bot {bot_id}')

    vote_url = f'https://top.gg/bot/{bot_id}/vote'
    login_url = f'https://top.gg/auth/login?redir=%2Fbot%2F{bot_id}%2Fvote'

    page = ChromiumPage(ChromiumOptions().set_browser_path(path).auto_port())
    try:
        for attempt in range(1, http.DEFAULT_ATTEMPTS + 1):
            if _stop.is_set():
                return False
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
        auth = page.url
        if 'discord.com/oauth2/authorize' not in auth:
            logger.warning('Failed to reach Discord OAuth page')
            return False
        logger.debug('Discord OAuth page loaded')

        location = _authorize_oauth(auth, token)
        if not location:
            return False
        logger.debug('Discord OAuth consent accepted')

        if _stop.is_set():
            return False
        page.get(location)
        page.wait.doc_loaded(timeout=20)
        if _stop.is_set():
            return False
        page.get(vote_url)
        page.wait.doc_loaded(timeout=20)
        logger.debug('Vote page loaded')

        _dismiss_consent(page)
        button = _wait_vote_ready(page)
        if button == 'already':
            logger.debug('Already voted within current 12h window')
            return True
        if button is None:
            logger.warning('Vote button timed out before becoming ready')
            return False

        if not _click_vote(page, button):
            logger.warning('Failed to click vote button')
            return False
        logger.debug('Clicked vote button, awaiting confirmation')

        success = _wait_confirmation(page)
        logger.debug(f'Vote confirmation result: {success}')
        time.sleep(1)
        return success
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


def _wait_vote_ready(page):
    for _ in range(45):
        if _stop.is_set():
            return None
        try:
            button = page.ele('css:button.button-primary', timeout=1)
        except Exception:
            button = None
        if button is not None:
            try:
                if button.states.is_enabled:
                    return button
            except Exception:
                pass
        if 'already' in _body(page) or 'vote again' in _body(page):
            return 'already'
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
            return False
        time.sleep(1)
        body_text = _body(page)
        if any(keyword in body_text for keyword in ('thanks for voting', 'thank you for voting', 'voted for', 'vote received')):
            return True
        try:
            button = page.ele('css:button.button-primary', timeout=1)
            if button is not None and not button.states.is_enabled:
                return True
        except Exception:
            pass
        if 'already' in body_text or 'vote again' in body_text:
            return False
    return False


def vote(bot_id, token):
    with _lock:
        if _stop.is_set():
            logger.debug('Vote skipped (stop requested)')
            return False
        return _vote(bot_id, token)
