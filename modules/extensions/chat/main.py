import base64
import json
import logging
import os
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests
from requests.adapters import HTTPAdapter

logger = logging.getLogger('chat')

API_BASE = 'https://discord.com/api/v9'
DISCORD_EPOCH_MS = 1420070400000
DEFAULT_BUILD_NUMBER = 504649
MAX_ATTEMPTS = 3
MULTI_TURN_DELAY = (2.5, 4.5)
SOLO_TURN_DELAY = (4.0, 6.5)
ACCOUNT_MIN_GAP = (1.8, 3.0)
PLACEHOLDER_TOKENS = {'token', 'DISCORD_TOKEN_HERE'}

USER_AGENT = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
    '(KHTML, like Gecko) discord/1.0.9175 Chrome/128.0.6613.186 '
    'Electron/32.2.7 Safari/537.36'
)


def format_duration(seconds):
    total = max(0, int(round(float(seconds))))
    hours, remainder = divmod(total, 3600)
    minutes, remaining_seconds = divmod(remainder, 60)
    parts = []
    if hours:
        parts.append(f'{hours}h')
    if minutes:
        parts.append(f'{minutes}m')
    if remaining_seconds or not parts:
        parts.append(f'{remaining_seconds}s')
    return ' '.join(parts)


def make_nonce():
    timestamp_ms = int(time.time() * 1000) - DISCORD_EPOCH_MS
    return str((timestamp_ms << 22) + random.getrandbits(22))


def read_config_lines(*paths):
    for path in paths:
        if not os.path.isfile(path):
            continue
        with open(path, encoding='utf-8') as handle:
            return [
                stripped
                for line in handle
                if (stripped := line.strip()) and not stripped.startswith('#')
            ]
    return []


def read_tokens():
    lines = read_config_lines('data/extensions/chat/tokens.txt', 'tokens.txt')
    return list(dict.fromkeys(line for line in lines if line not in PLACEHOLDER_TOKENS))


def read_channels():
    lines = read_config_lines('data/extensions/chat/channels.txt', 'channels.txt')
    return list(dict.fromkeys(line for line in lines if line.isdigit()))


def read_messages():
    for path in ('assets/messages.txt', 'messages.txt'):
        if not os.path.isfile(path):
            continue
        with open(path, encoding='utf-8') as handle:
            return [stripped[:2000] for line in handle if (stripped := line.strip())]
    return []


def fetch_latest_build_number():
    browser_agent = (
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
        '(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36'
    )
    try:
        response = requests.get('https://discord.com/app', headers={'User-Agent': browser_agent}, timeout=15)
        if response.status_code == 200:
            scripts = (
                re.findall(r'/assets/([a-f0-9]+)\.js', response.text)
                or [match.split('/')[-1][:-3] for match in re.findall(r'src="(/assets/[^"]+\.js)"', response.text)]
            )
            for asset_hash in scripts[-5:]:
                asset_response = requests.get(
                    f'https://discord.com/assets/{asset_hash}.js',
                    headers={'User-Agent': browser_agent},
                    timeout=15,
                )
                match = re.search(r'buildNumber["\s:]+["\s]*(\d{5,7})', asset_response.text)
                if match:
                    return int(match.group(1))
    except Exception:
        pass
    return DEFAULT_BUILD_NUMBER


def make_super_properties(build_number):
    payload = {
        'os': 'Windows',
        'browser': 'Discord Client',
        'release_channel': 'stable',
        'client_version': '1.0.9175',
        'os_version': '10.0.26100',
        'os_arch': 'x64',
        'app_arch': 'x64',
        'system_locale': 'en-US',
        'browser_user_agent': USER_AGENT,
        'browser_version': '32.2.7',
        'client_build_number': build_number,
        'native_build_number': 59498,
        'client_event_source': None,
    }
    return base64.b64encode(json.dumps(payload).encode()).decode()


class MessageDeck:
    def __init__(self, messages):
        self._source = tuple(messages)
        self._deck = []
        self._last_message = None
        self._lock = threading.Lock()

    def next_message(self):
        with self._lock:
            if not self._deck:
                self._deck = list(self._source)
                random.shuffle(self._deck)
                if len(self._deck) > 1 and self._deck[-1] == self._last_message:
                    swap_index = random.randrange(len(self._deck) - 1)
                    self._deck[-1], self._deck[swap_index] = self._deck[swap_index], self._deck[-1]
            selected = self._deck.pop()
            self._last_message = selected
            return selected


class ChatAccount:
    def __init__(self, token, build_number, index):
        self.index = index
        self.user_id = None
        self.username = None
        self.logger = logger
        self.disabled = False

        self._state_lock = threading.Lock()
        self._send_lock = threading.Lock()
        self._next_send_at = 0.0
        self._channel_ready_at = {}

        self.session = requests.Session()
        adapter = HTTPAdapter(pool_connections=4, pool_maxsize=8)
        self.session.mount('https://', adapter)
        self.session.mount('http://', adapter)
        self.session.headers.update({
            'Authorization': token,
            'Content-Type': 'application/json',
            'Accept': '*/*',
            'Accept-Language': 'en-US,en;q=0.9',
            'User-Agent': USER_AGENT,
            'X-Super-Properties': make_super_properties(build_number),
            'X-Discord-Locale': 'en-US',
            'X-Discord-Timezone': 'Asia/Ho_Chi_Minh',
            'Origin': 'https://discord.com',
            'Referer': 'https://discord.com/channels/@me',
        })

    def close(self):
        self.session.close()

    def validate(self, stop_event):
        if stop_event.is_set():
            return False
        try:
            response = self.session.get(f'{API_BASE}/users/@me', timeout=15)
            if response.status_code == 200:
                user = response.json()
                self.user_id = str(user['id'])
                self.username = user['username']
                self.logger = logging.getLogger(f'chat.{self.username}')
                self.logger.info('Ready')
                return True
            logger.error(f'Account #{self.index} login failed (HTTP {response.status_code})')
        except Exception as error:
            logger.error(f'Account #{self.index} connection failed: {error}')
        return False

    def ready_at(self, channel_id):
        with self._state_lock:
            return max(self._next_send_at, self._channel_ready_at.get(channel_id, 0.0))

    def _set_global_delay(self, seconds):
        target = time.time() + seconds
        with self._state_lock:
            if target > self._next_send_at:
                self._next_send_at = target

    def _set_channel_delay(self, channel_id, seconds):
        target = time.time() + seconds
        with self._state_lock:
            if target > self._channel_ready_at.get(channel_id, 0.0):
                self._channel_ready_at[channel_id] = target

    def send_message(self, channel_id, content, stop_event):
        nonce = make_nonce()
        payload = {'content': content, 'nonce': nonce, 'tts': False}
        url = f'{API_BASE}/channels/{channel_id}/messages'

        for attempt in range(1, MAX_ATTEMPTS + 1):
            if stop_event.is_set():
                return 'stopped'
            if self.disabled:
                return 'account_disabled'

            wait = self.ready_at(channel_id) - time.time()
            if wait > 0 and stop_event.wait(wait):
                return 'stopped'

            with self._send_lock:
                if stop_event.is_set():
                    return 'stopped'
                if self.disabled:
                    return 'account_disabled'
                gap_wait = self.ready_at(channel_id) - time.time()
                if gap_wait > 0 and stop_event.wait(gap_wait):
                    return 'stopped'
                self._set_global_delay(random.uniform(*ACCOUNT_MIN_GAP))
                try:
                    response = self.session.post(url, json=payload, timeout=15)
                except requests.RequestException as error:
                    if attempt >= MAX_ATTEMPTS:
                        self.logger.warning(f'Network error in channel {channel_id}: {error}')
                        return 'failed'
                    delay = (2 ** (attempt - 1)) + random.uniform(0.2, 0.8)
                    self.logger.warning(
                        f'Send error in channel {channel_id} ({error}), '
                        f'retry {attempt}/{MAX_ATTEMPTS} in {format_duration(delay)}'
                    )
                    if stop_event.wait(delay):
                        return 'stopped'
                    continue

            if response.status_code in (200, 201):
                preview = content if len(content) <= 72 else f'{content[:69].rstrip()}...'
                self.logger.debug(f'Sent to {channel_id}: {preview}')
                return 'sent'

            try:
                body = response.json()
            except ValueError:
                body = {}
            if not isinstance(body, dict):
                body = {}
            error_code = body.get('code')

            if response.status_code == 401 or (response.status_code == 403 and error_code in (40002, 40003)):
                self.disabled = True
                self.logger.error(f'Account unauthorized or restricted (HTTP {response.status_code}), disabling')
                return 'account_disabled'

            if response.status_code == 404 and error_code == 10003:
                return 'channel_not_found'

            if response.status_code in (403, 404):
                self.logger.warning(f'Cannot access channel {channel_id} (HTTP {response.status_code}), skipping channel')
                return 'forbidden'

            if response.status_code == 429:
                retry_after = float(body.get('retry_after') or (2 ** (attempt - 1)))
                if error_code == 20016:
                    self._set_channel_delay(channel_id, retry_after + 0.5)
                    self.logger.debug(f'Channel {channel_id} slowmode ({format_duration(retry_after)})')
                    return 'slowmode'

                delay = retry_after + random.uniform(0.2, 0.8)
                if body.get('global'):
                    self._set_global_delay(delay)
                else:
                    self._set_channel_delay(channel_id, delay)
                self.logger.warning(f'Rate limited in channel {channel_id}, waiting {format_duration(delay)}')
                if attempt < MAX_ATTEMPTS:
                    if stop_event.wait(delay):
                        return 'stopped'
                    continue
                return 'throttled'

            if response.status_code == 408 or response.status_code >= 500:
                if attempt < MAX_ATTEMPTS:
                    delay = (2 ** (attempt - 1)) + random.uniform(0.2, 0.8)
                    self.logger.warning(
                        f'Server error (HTTP {response.status_code}) in channel {channel_id}, '
                        f'retry {attempt}/{MAX_ATTEMPTS} in {format_duration(delay)}'
                    )
                    if stop_event.wait(delay):
                        return 'stopped'
                    continue

            self.logger.warning(f'Failed to send in channel {channel_id} (HTTP {response.status_code})')
            return 'failed'

        return 'failed'


def _pick_next_speaker(deck, members, last_speaker, channel_id, stop_event):
    now = time.time()
    preferred = [account for account in deck if len(members) == 1 or account is not last_speaker] or list(deck)
    ready_now = next((account for account in preferred if account.ready_at(channel_id) <= now), None)
    if ready_now is not None:
        deck.remove(ready_now)
        return ready_now

    soonest = min(preferred, key=lambda account: account.ready_at(channel_id))
    wait = soonest.ready_at(channel_id) - now
    if wait > 0 and stop_event.wait(wait):
        return None
    deck.remove(soonest)
    return soonest


def run_channel(channel_id, accounts, message_deck, stop_event):
    if stop_event.wait(random.uniform(0.2, 1.5)):
        return

    members = list(accounts)
    deck = []
    last_speaker = None

    while not stop_event.is_set():
        members = [account for account in members if not account.disabled]
        if not members:
            logger.warning(f'No active accounts remaining for channel {channel_id}')
            return

        deck = [account for account in deck if account in members]
        if not deck:
            deck = list(members)
            random.shuffle(deck)
            if len(deck) > 1 and deck[0] is last_speaker:
                swap_index = random.randrange(1, len(deck))
                deck[0], deck[swap_index] = deck[swap_index], deck[0]

        speaker = _pick_next_speaker(deck, members, last_speaker, channel_id, stop_event)
        if speaker is None or stop_event.is_set():
            return
        if speaker.disabled:
            continue

        outcome = speaker.send_message(channel_id, message_deck.next_message(), stop_event)
        if outcome == 'stopped':
            return
        if outcome == 'channel_not_found':
            logger.error(f'Channel {channel_id} not found, stopping channel worker')
            return
        if outcome == 'forbidden':
            if speaker in members:
                members.remove(speaker)
            continue
        if outcome == 'account_disabled':
            continue
        if outcome == 'slowmode':
            if len(members) > 1 and stop_event.wait(random.uniform(0.5, 1.2)):
                return
            continue
        if outcome == 'sent':
            last_speaker = speaker
            delay_bounds = MULTI_TURN_DELAY if len(members) > 1 else SOLO_TURN_DELAY
            if stop_event.wait(random.uniform(*delay_bounds)):
                return
            continue
        if stop_event.wait(random.uniform(2.0, 4.0)):
            return


def main(stop_event=None):
    stop_event = stop_event or threading.Event()
    tokens = read_tokens()
    channels = read_channels()
    if not tokens:
        logger.debug('No accounts configured')
        return
    if not channels:
        logger.warning('No channels configured in data/extensions/chat/channels.txt')
        return

    messages = read_messages()
    if not messages:
        logger.error('No messages found in assets/messages.txt')
        return

    logger.info(f'Connecting {len(tokens)} account(s) across {len(channels)} channel(s)')
    build_number = fetch_latest_build_number()
    if stop_event.is_set():
        return

    candidates = [ChatAccount(token, build_number, index) for index, token in enumerate(tokens, 1)]
    try:
        with ThreadPoolExecutor(max_workers=min(8, len(candidates))) as executor:
            validations = list(executor.map(lambda account: account.validate(stop_event), candidates))
        accounts = []
        for account, valid in zip(candidates, validations):
            if valid:
                accounts.append(account)
            else:
                account.close()

        if not accounts or stop_event.is_set():
            return

        message_deck = MessageDeck(messages)
        channel_threads = [
            threading.Thread(
                target=run_channel,
                args=(channel_id, accounts, message_deck, stop_event),
                name=f'chat_channel_{channel_id}',
                daemon=True,
            )
            for channel_id in channels
        ]
        for thread in channel_threads:
            thread.start()
        while any(thread.is_alive() for thread in channel_threads):
            if stop_event.wait(1):
                break
        for thread in channel_threads:
            thread.join(timeout=5)
    finally:
        for account in candidates:
            account.close()


if __name__ == '__main__':
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s [%(levelname)s] [%(name)s] %(message)s',
        datefmt='%H:%M:%S',
    )
    event = threading.Event()
    try:
        main(event)
    except KeyboardInterrupt:
        event.set()
