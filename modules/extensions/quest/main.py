import base64
import json
import logging
import os
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.parse import parse_qs, quote, urlparse

import requests
from requests.adapters import HTTPAdapter

logger = logging.getLogger('quest')

API_BASE = 'https://discord.com/api/v9'
DEFAULT_BUILD_NUMBER = 504649
POLL_INTERVAL = 300
AUTO_ACCEPT = True
CLAIM_REWARDS = True
ACHIEVEMENT_BYPASS = False
VIDEO_WORKERS = 2
GAME_WORKERS = 1
EXCLUDED_QUESTS = set()
PLACEHOLDER_TOKENS = {'token', 'DISCORD_TOKEN_HERE'}

USER_AGENT = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
    '(KHTML, like Gecko) discord/1.0.9175 Chrome/128.0.6613.186 '
    'Electron/32.2.7 Safari/537.36'
)

BLACKLISTED_QUEST_ID = '1412491570820812933'
CONSOLE_KEYS = {'PLAY_ON_XBOX', 'PLAY_ON_PLAYSTATION'}
UNAUTOMATABLE_KEYS = {'ACHIEVEMENT_IN_GAME': 'needs the game linked and an achievement earned in-game'}
TASK_FAMILIES = (
    ('ACHIEVEMENT', lambda task_key: task_key == 'ACHIEVEMENT_IN_ACTIVITY', ('ACHIEVEMENT_IN_ACTIVITY',)),
    ('ACTIVITY', lambda task_key: task_key == 'PLAY_ACTIVITY', ('PLAY_ACTIVITY',)),
    ('VIDEO', lambda task_key: 'VIDEO' in task_key, ('WATCH_VIDEO',)),
    ('GAME', lambda task_key: task_key.startswith('PLAY'), ('PLAY_ON_DESKTOP',)),
    ('STREAM', lambda task_key: task_key.startswith('STREAM'), ('STREAM_ON_DESKTOP',)),
    ('ACTIVITY', lambda task_key: 'ACTIVITY' in task_key, ()),
)
CLIENT_ERRORS = {400, 403, 404, 409, 410}
MAX_ATTEMPTS = 3
MAX_FAILURES = 3
MAX_TIME = 25 * 60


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


def read_tokens():
    for path in ('data/extensions/quest.txt', 'quest.txt'):
        if not os.path.isfile(path):
            continue
        with open(path, encoding='utf-8') as handle:
            return list(dict.fromkeys(
                stripped
                for line in handle
                if (stripped := line.strip()) and not stripped.startswith('#') and stripped not in PLACEHOLDER_TOKENS
            ))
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
    return base64.b64encode(json.dumps({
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
    }).encode()).decode()


class DiscordAPI:
    def __init__(self, token, build_number):
        self.session = requests.Session()
        pool = HTTPAdapter(pool_connections=4, pool_maxsize=4)
        self.session.mount('https://', pool)
        self.session.mount('http://', pool)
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

    def get(self, path, **kwargs):
        return self.session.get(f'{API_BASE}{path}', timeout=15, **kwargs)

    def post(self, path, payload=None, **kwargs):
        return self.session.post(f'{API_BASE}{path}', json=payload, timeout=15, **kwargs)

    def delete(self, path, **kwargs):
        return self.session.delete(f'{API_BASE}{path}', timeout=15, **kwargs)

    def validate_token(self, index=1):
        try:
            response = self.get('/users/@me')
            if response.status_code == 200:
                user = response.json()
                logging.getLogger(f"quest.{user['username']}").info('Ready')
                return user
            logger.error(f'Account #{index} login failed (HTTP {response.status_code})')
        except Exception as error:
            logger.error(f'Account #{index} connection failed: {error}')
        return None


def build_stream_key(api, user_id):
    try:
        response = api.get('/users/@me/channels')
        if response.status_code == 200:
            for channel in response.json():
                if channel.get('type') == 1:
                    return f"call:{channel['id']}:{user_id}"
    except Exception:
        pass
    return f'call:0:{user_id}'


def _get(source, *keys):
    if source is None:
        return None
    for key in keys:
        if key in source:
            return source[key]
    return None


def get_task_config(config):
    task_config_v2 = _get(config, 'taskConfigV2', 'task_config_v2')
    if task_config_v2 and task_config_v2.get('tasks'):
        return task_config_v2
    legacy = _get(config, 'taskConfig', 'task_config')
    if legacy and legacy.get('tasks'):
        return legacy
    return task_config_v2 or legacy or {}


def get_quest_name(quest):
    config = quest.get('config', {})
    messages = config.get('messages', {})
    name = _get(messages, 'questName', 'quest_name') or _get(messages, 'gameTitle', 'game_title')
    if name:
        return name.strip()
    return config.get('application', {}).get('name') or f"Quest#{quest.get('id', '?')}"


def get_user_status(quest):
    user_status = _get(quest, 'userStatus', 'user_status')
    return user_status if isinstance(user_status, dict) else {}


def is_expired(quest):
    expires = _get(quest.get('config', {}), 'expiresAt', 'expires_at')
    if not expires:
        return False
    try:
        return datetime.fromisoformat(expires.replace('Z', '+00:00')) <= datetime.now(timezone.utc)
    except ValueError:
        return False


def is_enrolled(quest):
    return bool(_get(get_user_status(quest), 'enrolledAt', 'enrolled_at'))


def is_completed(quest):
    return bool(_get(get_user_status(quest), 'completedAt', 'completed_at'))


def select_task(quest):
    config = quest.get('config', {})
    tasks = get_task_config(config).get('tasks') or {}
    for family, matcher, preferred_keys in TASK_FAMILIES:
        selected_key = (
            next((task_key for task_key in preferred_keys if task_key in tasks), None)
            or next((task_key for task_key in tasks if matcher(task_key) and task_key not in CONSOLE_KEYS), None)
        )
        if selected_key:
            task = tasks[selected_key] or {}
            applications = task.get('applications') or []
            application_id = (applications[0].get('id') if applications else None) or config.get('application', {}).get('id')
            return {'family': family, 'key': selected_key, 'target': task.get('target', 0), 'application_id': application_id}
    return None


def quest_blocker(quest):
    keys = list(get_task_config(quest.get('config', {})).get('tasks') or {})
    task = select_task(quest)
    if not task:
        if not keys:
            return 'no tasks listed'
        if all(task_key in CONSOLE_KEYS for task_key in keys):
            joined = ', '.join(keys)
            return f'console-only ({joined})'
        named = next((task_key for task_key in keys if task_key in UNAUTOMATABLE_KEYS), None)
        if named:
            return f'{named}: {UNAUTOMATABLE_KEYS[named]}'
        joined = ', '.join(keys)
        return f'unsupported task type ({joined})'
    if task['target'] <= 0:
        return f"invalid target ({task['target']})"
    if task['family'] in ('GAME', 'STREAM') and not task['application_id']:
        return 'no application id in config'
    return None


def get_progress(quest, key):
    user_status = get_user_status(quest)
    entry = (user_status.get('progress') or {}).get(key) or {}
    return entry.get('value') or user_status.get('streamProgressSeconds') or 0


def quest_orbs(quest):
    rewards_config = _get(quest.get('config', {}), 'rewardsConfig', 'rewards_config') or {}
    return sum(reward.get('orbQuantity') or 0 for reward in rewards_config.get('rewards') or [] if isinstance(reward, dict))


def _in_future(raw):
    if not raw:
        return False
    try:
        return datetime.fromisoformat(str(raw).replace('Z', '+00:00')) > datetime.now(timezone.utc)
    except ValueError:
        return False


class QuestStopped(Exception):
    pass


class QuestHTTPError(Exception):
    def __init__(self, status, body):
        self.status = status
        self.body = body if isinstance(body, dict) else {}
        detail = self.body.get('message') or json.dumps(self.body)[:150]
        super().__init__(f'HTTP {status}: {detail}')


class Traffic:
    def __init__(self, api, stop_event, account_logger=None):
        self.api = api
        self.stop_event = stop_event
        self.logger = account_logger or logger
        self._lock = threading.Lock()
        self._next_at = 0.0
        self._global_until = 0.0

    def _slot(self):
        with self._lock:
            now = time.time()
            start = max(now, self._next_at, self._global_until)
            self._next_at = start + random.uniform(1.2, 1.8)
        return start - now

    def post(self, path, payload):
        for attempt in range(1, MAX_ATTEMPTS + 1):
            if self.stop_event.is_set():
                raise QuestStopped()
            wait = self._slot()
            if wait > 0 and self.stop_event.wait(wait):
                raise QuestStopped()
            try:
                response = self.api.post(path, payload)
            except requests.RequestException as error:
                if attempt >= MAX_ATTEMPTS:
                    raise QuestHTTPError(0, {'message': str(error)})
                delay = 2 ** (attempt - 1) + random.uniform(0.2, 0.8)
                self.logger.warning(f'Request error on {path} ({error}), retry {attempt}/{MAX_ATTEMPTS} in {format_duration(delay)}')
                if self.stop_event.wait(delay):
                    raise QuestStopped()
                continue
            if self.stop_event.is_set():
                raise QuestStopped()
            if response.status_code in (200, 201, 202, 204):
                return response.json() if response.content else {}
            try:
                body = response.json()
            except ValueError:
                body = {}
            if not isinstance(body, dict):
                body = {}
            retryable = response.status_code in (408, 429) or response.status_code >= 500
            if retryable and attempt < MAX_ATTEMPTS:
                delay = (body.get('retry_after') or 2 ** (attempt - 1)) + random.uniform(0.2, 0.8)
                if body.get('global'):
                    with self._lock:
                        self._global_until = max(self._global_until, time.time() + delay)
                self.logger.warning(f'Rate limited (HTTP {response.status_code}) on {path}, retry {attempt}/{MAX_ATTEMPTS} in {format_duration(delay)}')
                if self.stop_event.wait(delay):
                    raise QuestStopped()
                continue
            raise QuestHTTPError(response.status_code, body)


class QuestAutocompleter:
    def __init__(self, api, stream_key, stop_event, account_logger=None):
        self.api = api
        self.stream_key = stream_key
        self.stop_event = stop_event
        self.logger = account_logger or logger
        self.traffic = Traffic(api, stop_event, self.logger)
        self.completed_ids = set()
        self.skipped_ids = set()
        self.in_progress_ids = set()
        self.lock = threading.Lock()
        self.enrollment_blocked_until = None
        self.access_suspended_until = None
        self.access_suspended = False

    def _skip(self, quest_id):
        with self.lock:
            self.skipped_ids.add(quest_id)

    def _fail(self, quest, reason):
        self.logger.warning(f'Failed {get_quest_name(quest)!r}: {reason}')
        self._skip(quest['id'])

    def _finish(self, quest):
        name = get_quest_name(quest)
        orbs = quest_orbs(quest)
        suffix = f' (+{orbs} Orbs)' if orbs else ''
        self.logger.info(f'Completed: {name}{suffix}')
        with self.lock:
            self.completed_ids.add(quest['id'])
        self.claim_reward(quest)

    def fetch_quests(self):
        while not self.stop_event.is_set():
            try:
                response = self.api.get('/quests/@me')
            except Exception as error:
                self.logger.warning(f'Error fetching quests: {error}')
                return []
            if self.stop_event.is_set():
                return []
            if response.status_code == 200:
                data = response.json()
                if isinstance(data, dict):
                    self.enrollment_blocked_until = data.get('quest_enrollment_blocked_until')
                    self.access_suspended_until = data.get('quest_access_suspended_until')
                    self.access_suspended = bool(data.get('is_quest_access_suspended'))
                    return data.get('quests', [])
                return data if isinstance(data, list) else []
            if response.status_code == 429:
                retry_after = response.json().get('retry_after', 10)
                self.logger.warning(f'Rate limited fetching quests, waiting {format_duration(retry_after)}')
                if self.stop_event.wait(retry_after):
                    return []
                continue
            self.logger.error(f'Fetch failed (HTTP {response.status_code})')
            return []
        return []

    def enroll_quest(self, quest):
        name = get_quest_name(quest)
        try:
            self.traffic.post(f"/quests/{quest['id']}/enroll", {
                'location': 11,
                'is_targeted': False,
                'metadata_sealed': None,
                'traffic_metadata_sealed': quest.get('traffic_metadata_sealed'),
            })
            self.logger.debug(f'Enrolled: {name}')
            return True
        except QuestStopped:
            return False
        except QuestHTTPError as error:
            self.logger.warning(f'Enroll {name!r} failed: {error}')
            self._skip(quest['id'])
            return False

    def claim_reward(self, quest):
        if not CLAIM_REWARDS:
            return
        if self.stop_event.wait(random.uniform(2.5, 6.0)):
            return
        name = get_quest_name(quest)
        try:
            body = self.traffic.post(f"/quests/{quest['id']}/claim-reward", {
                'platform': 0,
                'location': 11,
                'is_targeted': False,
                'metadata_sealed': None,
                'traffic_metadata_sealed': quest.get('traffic_metadata_sealed'),
            })
            if body.get('claimed_at'):
                self.logger.info(f'Claimed reward: {name}')
        except QuestStopped:
            pass
        except QuestHTTPError as error:
            if error.body.get('captcha_key') or error.body.get('captcha_sitekey'):
                self.logger.warning(f'Claim {name!r} requires captcha in Discord Quests tab')
            else:
                self.logger.warning(f'Claim {name!r} failed: {error}')

    def auto_accept(self, quests):
        if not AUTO_ACCEPT:
            return quests
        unaccepted = [
            quest for quest in quests
            if not is_enrolled(quest) and not is_completed(quest) and not is_expired(quest)
            and quest['id'] not in self.skipped_ids and quest['id'] not in EXCLUDED_QUESTS
            and quest['id'] != BLACKLISTED_QUEST_ID
        ]
        if not unaccepted:
            return quests
        self.logger.debug(f'Auto-accepting {len(unaccepted)} quest(s)')
        for quest in unaccepted:
            if self.stop_event.is_set():
                return quests
            self.enroll_quest(quest)
        if self.stop_event.wait(2):
            return quests
        return self.fetch_quests()

    def complete_video(self, quest, task):
        name = get_quest_name(quest)
        quest_id, key, target = quest['id'], task['key'], task['target']
        current = get_progress(quest, key)
        self.logger.info(f'Video quest: {name} ({format_duration(current)} / {format_duration(target)})')
        failures = 0
        start = time.time()
        while current < target and not self.stop_event.is_set():
            delay = random.uniform(7.0, 9.5)
            if self.stop_event.wait(delay):
                return 'stopped'
            current += delay + random.uniform(-0.01, 0.01)
            try:
                body = self.traffic.post(f'/quests/{quest_id}/video-progress', {'timestamp': round(min(target, current), 6)})
            except QuestStopped:
                return 'stopped'
            except QuestHTTPError as error:
                if error.status in CLIENT_ERRORS:
                    self._fail(quest, f'video unavailable (HTTP {error.status})')
                    return 'failed'
                failures += 1
                if failures >= MAX_FAILURES:
                    self._fail(quest, 'too many network failures')
                    return 'failed'
                continue
            if self.stop_event.is_set():
                return 'stopped'
            failures = 0
            server = ((body.get('progress') or {}).get(key) or {}).get('value')
            if server is not None and server > current:
                current = min(target, server)
            if body.get('completed_at'):
                return 'completed'
            self.logger.debug(f'[{name}] {format_duration(current)} / {format_duration(target)}')
            if time.time() - start > MAX_TIME:
                self._fail(quest, 'timeout exceeded')
                return 'failed'
        return 'completed' if current >= target and not self.stop_event.is_set() else 'stopped'

    def _heartbeat_abort(self, quest, task, reason):
        if task['family'] == 'ACHIEVEMENT':
            return 'rejected'
        self._fail(quest, reason)
        return 'failed'

    def complete_heartbeat(self, quest, task):
        name = get_quest_name(quest)
        quest_id, key, target = quest['id'], task['key'], task['target']
        interval = (19.0, 22.0) if task['family'] in ('ACTIVITY', 'ACHIEVEMENT') else (60.0, 61.0)
        beat = {'stream_key': self.stream_key, 'application_id': str(task['application_id'] or ''), 'terminal': False}
        current = get_progress(quest, key)
        self.logger.info(f'Running {name} ({key}, ~{format_duration(max(0, target - current))} left)')
        failures = 0
        stalled = 0
        start = time.time()
        while current < target and not self.stop_event.is_set():
            try:
                body = self.traffic.post(f'/quests/{quest_id}/heartbeat', beat)
            except QuestStopped:
                return 'stopped'
            except QuestHTTPError as error:
                if error.status in CLIENT_ERRORS:
                    return self._heartbeat_abort(quest, task, f'heartbeat rejected (HTTP {error.status})')
                failures += 1
                if failures >= MAX_FAILURES:
                    return self._heartbeat_abort(quest, task, 'too many network failures')
                if self.stop_event.wait(random.uniform(*interval)):
                    return 'stopped'
                continue
            if self.stop_event.is_set():
                return 'stopped'
            failures = 0
            value = ((body.get('progress') or {}).get(key) or {}).get('value')
            if value is not None:
                stalled = stalled + 1 if value <= current else 0
                current = value
                if stalled >= MAX_FAILURES:
                    return self._heartbeat_abort(quest, task, 'Discord credited no progress')
            self.logger.debug(f'[{name}] {format_duration(current)} / {format_duration(target)}')
            if body.get('completed_at') or current >= target:
                try:
                    self.traffic.post(f'/quests/{quest_id}/heartbeat', {**beat, 'terminal': True})
                except (QuestHTTPError, QuestStopped):
                    pass
                return 'completed'
            if time.time() - start > MAX_TIME:
                return self._heartbeat_abort(quest, task, 'timeout exceeded')
            if self.stop_event.wait(random.uniform(*interval)):
                return 'stopped'
        return 'stopped'

    def bypass_achievement(self, quest, task):
        if self.stop_event.is_set():
            return False
        name = get_quest_name(quest)
        quest_id = quest['id']
        application_id = str(task['application_id'] or '')
        if not application_id.isdigit():
            self.logger.warning(f'Bypass {name!r}: non-numeric application id')
            return False
        try:
            response = self.api.get('/oauth2/tokens')
            if response.status_code != 200:
                self.logger.warning(f'Bypass {name!r}: cannot snapshot OAuth grants (HTTP {response.status_code})')
                return False
            existing_ids = {
                token_entry['id']
                for token_entry in response.json()
                if (token_entry.get('application') or {}).get('id') == application_id
            }
        except Exception as error:
            self.logger.warning(f'Bypass {name!r}: grant snapshot failed: {error}')
            return False
        authorized = False
        try:
            response = self.api.post(
                f'/oauth2/authorize?response_type=code&client_id={application_id}'
                '&scope=identify%20applications.commands%20applications.entitlements',
                {
                    'permissions': '0',
                    'authorize': True,
                    'integration_type': 1,
                    'location_context': {'guild_id': '10000', 'channel_id': '10000', 'channel_type': 10000},
                },
            )
            authorized = True
            if response.status_code != 200:
                raise QuestHTTPError(response.status_code, response.json() if response.content else {})
            code = (parse_qs(urlparse(response.json().get('location') or '').query).get('code') or [None])[0]
            if not code:
                raise ValueError('no code in authorize response')
            response = self.api.post(f'/applications/{application_id}/proxy-tickets', {})
            if response.status_code != 200:
                raise QuestHTTPError(response.status_code, response.json() if response.content else {})
            ticket = response.json().get('ticket')
            if not ticket:
                raise ValueError('no proxy ticket')
            referrer = (
                f'https://{application_id}.discordsays.com/?instance_id=example-cl-instance'
                f'&platform=desktop&discord_proxy_ticket={quote(ticket)}'
            )
            headers = {
                'Content-Type': 'application/json',
                'X-Auth-Token': '',
                'X-Discord-Quest-ID': quest_id,
                'Referer': referrer,
            }
            base_url = f'https://{application_id}.discordsays.com/.proxy/acf'
            authorize_response = requests.post(
                f'{base_url}/authorize',
                json={'code': code},
                headers=headers,
                timeout=15,
                allow_redirects=False,
            )
            if authorize_response.status_code != 200:
                raise QuestHTTPError(
                    authorize_response.status_code,
                    authorize_response.json() if authorize_response.content else {},
                )
            token = authorize_response.json().get('token')
            if not token:
                raise ValueError('no discordsays token')
            headers['X-Auth-Token'] = token
            progress_response = requests.post(
                f'{base_url}/quest/progress',
                json={'progress': task['target']},
                headers=headers,
                timeout=15,
                allow_redirects=False,
            )
            if progress_response.status_code != 200:
                raise QuestHTTPError(
                    progress_response.status_code,
                    progress_response.json() if progress_response.content else {},
                )
            self.logger.info(f'Bypass succeeded: {name}')
            return True
        except Exception as error:
            body = error.body if isinstance(error, QuestHTTPError) else {}
            if body.get('code') == 50165:
                self.logger.warning(f'Bypass {name!r}: activity age-gated or delisted')
            else:
                self.logger.warning(f'Bypass {name!r} failed: {error}')
            return False
        finally:
            if authorized:
                self._revoke_new_grants(application_id, existing_ids)

    def _revoke_new_grants(self, application_id, existing_ids):
        try:
            response = self.api.get('/oauth2/tokens')
            if response.status_code != 200:
                return
            for token_entry in response.json():
                if (token_entry.get('application') or {}).get('id') == application_id and token_entry['id'] not in existing_ids:
                    self.api.delete(f"/oauth2/tokens/{token_entry['id']}")
        except Exception as error:
            self.logger.warning(f'OAuth grant cleanup failed: {error}')

    def process_quest(self, quest):
        if self.stop_event.is_set():
            return
        task = select_task(quest)
        if not task:
            return
        name = get_quest_name(quest)
        self.logger.debug(f"Starting {name} (task: {task['key']})")
        if task['family'] == 'VIDEO':
            status = self.complete_video(quest, task)
        elif task['family'] == 'ACHIEVEMENT':
            status = self.complete_heartbeat(quest, task)
            if status in ('rejected', 'failed'):
                if not ACHIEVEMENT_BYPASS:
                    self._fail(quest, 'heartbeat rejected and ACHIEVEMENT_BYPASS is off')
                    return
                self.logger.debug(f'Attempting Discord Says bypass: {name}')
                if not self.bypass_achievement(quest, task):
                    self._fail(quest, 'bypass failed (age-gated or delisted)')
                    return
                status = 'completed'
        else:
            status = self.complete_heartbeat(quest, task)
        if status == 'completed' and not self.stop_event.is_set():
            self._finish(quest)

    def _process_and_cleanup(self, quest):
        try:
            self.process_quest(quest)
        except QuestStopped:
            pass
        except Exception as error:
            self.logger.error(f"Unexpected error on quest {quest['id']}: {error}")
            self._skip(quest['id'])
        finally:
            with self.lock:
                self.in_progress_ids.discard(quest['id'])

    def _mark_blockers(self, quests):
        for quest in quests:
            quest_id = quest['id']
            if (
                quest_id in self.skipped_ids
                or quest_id in self.completed_ids
                or quest_id in EXCLUDED_QUESTS
                or quest_id == BLACKLISTED_QUEST_ID
                or is_completed(quest)
                or is_expired(quest)
            ):
                continue
            reason = quest_blocker(quest)
            if reason:
                self.logger.warning(f'Skipping {get_quest_name(quest)!r}: {reason}')
                self._skip(quest_id)

    def run(self):
        accept_state = 'ON' if AUTO_ACCEPT else 'OFF'
        claim_state = 'ON' if CLAIM_REWARDS else 'OFF'
        self.logger.debug(f'Auto-accept: {accept_state} | Claim: {claim_state} | Poll: {format_duration(POLL_INTERVAL)}')
        video_pool = ThreadPoolExecutor(max_workers=VIDEO_WORKERS)
        game_pool = ThreadPoolExecutor(max_workers=GAME_WORKERS)
        cycle = 0
        while not self.stop_event.is_set():
            cycle += 1
            self.logger.debug(f'Scan #{cycle}')
            quests = self.fetch_quests()
            if self.stop_event.is_set():
                break
            if self.access_suspended or _in_future(self.access_suspended_until):
                self.logger.critical('Access suspended by Discord, stopping')
                break
            if _in_future(self.enrollment_blocked_until):
                self.logger.error(f'Enrollment blocked until {self.enrollment_blocked_until}, stopping')
                break
            if not quests:
                self.logger.debug('No quests available')
                if self.stop_event.wait(POLL_INTERVAL):
                    break
                continue
            enrolled_count = sum(is_enrolled(quest) for quest in quests)
            completed_count = sum(is_completed(quest) for quest in quests)
            self.logger.debug(f'Total: {len(quests)} | Enrolled: {enrolled_count} | Completed: {completed_count}')
            self._mark_blockers(quests)
            quests = self.auto_accept(quests)
            if self.stop_event.is_set():
                break
            with self.lock:
                actionable = [
                    quest for quest in quests
                    if is_enrolled(quest) and not is_completed(quest) and not is_expired(quest)
                    and quest['id'] not in self.completed_ids and quest['id'] not in self.skipped_ids
                    and quest['id'] not in self.in_progress_ids and quest['id'] not in EXCLUDED_QUESTS
                    and quest['id'] != BLACKLISTED_QUEST_ID
                ]
                for quest in actionable:
                    self.in_progress_ids.add(quest['id'])
            if actionable:
                for quest in actionable:
                    task = select_task(quest)
                    pool = video_pool if task and task['family'] == 'VIDEO' else game_pool
                    pool.submit(self._process_and_cleanup, quest)
                self.logger.info(f'Dispatched {len(actionable)} quest(s)')
            else:
                self.logger.debug(f'Idle ({len(self.completed_ids)} completed, {len(self.skipped_ids)} skipped)')
            if self.stop_event.wait(POLL_INTERVAL):
                break
        video_pool.shutdown(wait=False, cancel_futures=True)
        game_pool.shutdown(wait=False, cancel_futures=True)
        self.logger.debug('Stopped')


def run_account(token, build_number, stop_event, index=1):
    if stop_event.is_set():
        return
    api = DiscordAPI(token, build_number)
    user = api.validate_token(index)
    if not user or stop_event.is_set():
        return
    account_logger = logging.getLogger(f"quest.{user['username']}")
    QuestAutocompleter(api, build_stream_key(api, user['id']), stop_event, account_logger).run()


def main(stop_event=None):
    stop_event = stop_event or threading.Event()
    tokens = read_tokens()
    if not tokens:
        logger.debug('No accounts configured')
        return
    logger.info(f'Connecting {len(tokens)} account(s)')
    build_number = fetch_latest_build_number()
    if stop_event.is_set():
        return
    account_threads = [
        threading.Thread(
            target=run_account,
            args=(token, build_number, stop_event, index),
            name=f'quest_account_{index}',
            daemon=True,
        )
        for index, token in enumerate(tokens, 1)
    ]
    for thread in account_threads:
        thread.start()
    while any(thread.is_alive() for thread in account_threads):
        if stop_event.wait(1):
            break


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] [%(name)s] %(message)s', datefmt='%H:%M:%S')
    event = threading.Event()
    try:
        main(event)
    except KeyboardInterrupt:
        event.set()
