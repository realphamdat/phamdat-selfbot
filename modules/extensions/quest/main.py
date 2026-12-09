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
POLL_INTERVAL = 300
AUTO_ACCEPT = True
CLAIM_REWARDS = True
ACHIEVEMENT_BYPASS = False
VIDEO_WORKERS = 2
GAME_WORKERS = 1
EXCLUDED_QUESTS = set()

BLACKLISTED_QUEST_ID = '1412491570820812933'
CONSOLE_KEYS = {'PLAY_ON_XBOX', 'PLAY_ON_PLAYSTATION'}
UNAUTOMATABLE_KEYS = {'ACHIEVEMENT_IN_GAME': 'needs the game linked and an achievement earned in-game'}
TASK_FAMILIES = (
    ('ACHIEVEMENT', lambda k: k == 'ACHIEVEMENT_IN_ACTIVITY', ('ACHIEVEMENT_IN_ACTIVITY',)),
    ('ACTIVITY', lambda k: k == 'PLAY_ACTIVITY', ('PLAY_ACTIVITY',)),
    ('VIDEO', lambda k: 'VIDEO' in k, ('WATCH_VIDEO',)),
    ('GAME', lambda k: k.startswith('PLAY'), ('PLAY_ON_DESKTOP',)),
    ('STREAM', lambda k: k.startswith('STREAM'), ('STREAM_ON_DESKTOP',)),
    ('ACTIVITY', lambda k: 'ACTIVITY' in k, ()),
)
CLIENT_ERRORS = {400, 403, 404, 409, 410}
MAX_ATTEMPTS = 3
MAX_FAILURES = 3
MAX_TIME = 25 * 60


def format_duration(seconds):
    total = max(0, int(round(float(seconds))))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    parts = []
    if hours:
        parts.append(f'{hours}h')
    if minutes:
        parts.append(f'{minutes}m')
    if secs or not parts:
        parts.append(f'{secs}s')
    return ' '.join(parts)

UA_CLIENT = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
             '(KHTML, like Gecko) discord/1.0.9175 Chrome/128.0.6613.186 '
             'Electron/32.2.7 Safari/537.36')


def _read_lines():
    for path in ('data/extensions/quest.txt', 'quest.txt'):
        if os.path.isfile(path):
            with open(path, encoding='utf-8') as handle:
                return [
                    stripped
                    for line in handle
                    if (stripped := line.strip()) and not stripped.startswith('#') and stripped != 'token'
                ]
    return []


def fetch_latest_build_number():
    FALLBACK = 504649
    ua = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36'
    try:
        r = requests.get('https://discord.com/app', headers={'User-Agent': ua}, timeout=15)
        if r.status_code == 200:
            scripts = re.findall(r'/assets/([a-f0-9]+)\.js', r.text) or \
                      [m.split('/')[-1][:-3] for m in re.findall(r'src="(/assets/[^"]+\.js)"', r.text)]
            for asset_hash in scripts[-5:]:
                ar = requests.get(f'https://discord.com/assets/{asset_hash}.js', headers={'User-Agent': ua}, timeout=15)
                m = re.search(r'buildNumber["\s:]+["\s]*(\d{5,7})', ar.text)
                if m:
                    return int(m.group(1))
    except Exception:
        pass
    return FALLBACK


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
        'browser_user_agent': UA_CLIENT,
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
            'User-Agent': UA_CLIENT,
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

    def validate_token(self):
        try:
            r = self.get('/users/@me')
            if r.status_code == 200:
                user = r.json()
                logging.getLogger(f'quest.{user["username"]}').info(f'Logged in (ID: {user["id"]})')
                return user
            logger.error(f'Invalid token (HTTP {r.status_code})')
        except Exception as e:
            logger.error(f'Discord connection failed: {e}')
        return None


def build_stream_key(api, user_id):
    try:
        r = api.get('/users/@me/channels')
        if r.status_code == 200:
            for ch in r.json():
                if ch.get('type') == 1:
                    return f'call:{ch["id"]}:{user_id}'
    except Exception:
        pass
    return f'call:0:{user_id}'


def _get(source, *keys):
    if source is None:
        return None
    for k in keys:
        if k in source:
            return source[k]
    return None


def get_task_config(config):
    v2 = _get(config, 'taskConfigV2', 'task_config_v2')
    if v2 and v2.get('tasks'):
        return v2
    legacy = _get(config, 'taskConfig', 'task_config')
    if legacy and legacy.get('tasks'):
        return legacy
    return v2 or legacy or {}


def get_quest_name(quest):
    cfg = quest.get('config', {})
    msgs = cfg.get('messages', {})
    name = _get(msgs, 'questName', 'quest_name') or _get(msgs, 'gameTitle', 'game_title')
    if name:
        return name.strip()
    return cfg.get('application', {}).get('name') or f"Quest#{quest.get('id', '?')}"


def get_user_status(quest):
    us = _get(quest, 'userStatus', 'user_status')
    return us if isinstance(us, dict) else {}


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
    cfg = quest.get('config', {})
    tasks = get_task_config(cfg).get('tasks') or {}
    for family, match, prefer in TASK_FAMILIES:
        key = next((k for k in prefer if k in tasks), None) or \
              next((k for k in tasks if match(k) and k not in CONSOLE_KEYS), None)
        if key:
            task = tasks[key] or {}
            apps = task.get('applications') or []
            app_id = (apps[0].get('id') if apps else None) or cfg.get('application', {}).get('id')
            return {'family': family, 'key': key, 'target': task.get('target', 0), 'app_id': app_id}
    return None


def quest_blocker(quest):
    keys = list(get_task_config(quest.get('config', {})).get('tasks') or {})
    task = select_task(quest)
    if not task:
        if not keys:
            return 'no tasks listed'
        if all(k in CONSOLE_KEYS for k in keys):
            return f'console-only ({", ".join(keys)})'
        named = next((k for k in keys if k in UNAUTOMATABLE_KEYS), None)
        if named:
            return f'{named}: {UNAUTOMATABLE_KEYS[named]}'
        return f'unsupported task type ({", ".join(keys)})'
    if task['target'] <= 0:
        return f'invalid target ({task["target"]})'
    if task['family'] in ('GAME', 'STREAM') and not task['app_id']:
        return 'no application id in config'
    return None


def get_progress(quest, key):
    us = get_user_status(quest)
    entry = (us.get('progress') or {}).get(key) or {}
    return entry.get('value') or us.get('streamProgressSeconds') or 0


def quest_orbs(quest):
    cfg = _get(quest.get('config', {}), 'rewardsConfig', 'rewards_config') or {}
    return sum(r.get('orbQuantity') or 0 for r in cfg.get('rewards') or [] if isinstance(r, dict))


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
        super().__init__(f'HTTP {status}: {self.body.get("message") or json.dumps(self.body)[:150]}')


class Traffic:
    def __init__(self, api, stop_event, log=None):
        self.api = api
        self.stop_event = stop_event
        self.log = log or logger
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
                r = self.api.post(path, payload)
            except requests.RequestException as e:
                if attempt >= MAX_ATTEMPTS:
                    raise QuestHTTPError(0, {'message': str(e)})
                delay = 2 ** (attempt - 1) + random.uniform(0.2, 0.8)
                self.log.warning(f'Request error on {path} ({e}), retry {attempt}/{MAX_ATTEMPTS} in {format_duration(delay)}')
                if self.stop_event.wait(delay):
                    raise QuestStopped()
                continue
            if self.stop_event.is_set():
                raise QuestStopped()
            if r.status_code in (200, 201, 202, 204):
                return r.json() if r.content else {}
            try:
                body = r.json()
            except ValueError:
                body = {}
            if not isinstance(body, dict):
                body = {}
            retryable = r.status_code in (408, 429) or r.status_code >= 500
            if retryable and attempt < MAX_ATTEMPTS:
                delay = (body.get('retry_after') or 2 ** (attempt - 1)) + random.uniform(0.2, 0.8)
                if body.get('global'):
                    with self._lock:
                        self._global_until = max(self._global_until, time.time() + delay)
                self.log.warning(f'Rate limited (HTTP {r.status_code}) on {path}, retry {attempt}/{MAX_ATTEMPTS} in {format_duration(delay)}')
                if self.stop_event.wait(delay):
                    raise QuestStopped()
                continue
            raise QuestHTTPError(r.status_code, body)


class QuestAutocompleter:
    def __init__(self, api, stream_key, stop_event, log=None):
        self.api = api
        self.stream_key = stream_key
        self.stop_event = stop_event
        self.log = log or logger
        self.traffic = Traffic(api, stop_event, self.log)
        self.completed_ids = set()
        self.skipped_ids = set()
        self.in_progress_ids = set()
        self.lock = threading.Lock()
        self.enrollment_blocked_until = None
        self.access_suspended_until = None
        self.access_suspended = False

    def _skip(self, qid):
        with self.lock:
            self.skipped_ids.add(qid)

    def _fail(self, quest, reason):
        self.log.warning(f'Failed {get_quest_name(quest)!r}: {reason}')
        self._skip(quest['id'])

    def _finish(self, quest):
        name = get_quest_name(quest)
        orbs = quest_orbs(quest)
        self.log.info(f'Completed: {name}' + (f' (+{orbs} Orbs)' if orbs else ''))
        with self.lock:
            self.completed_ids.add(quest['id'])
        self.claim_reward(quest)

    def fetch_quests(self):
        while not self.stop_event.is_set():
            try:
                r = self.api.get('/quests/@me')
            except Exception as e:
                self.log.warning(f'Error fetching quests: {e}')
                return []
            if self.stop_event.is_set():
                return []
            if r.status_code == 200:
                data = r.json()
                if isinstance(data, dict):
                    self.enrollment_blocked_until = data.get('quest_enrollment_blocked_until')
                    self.access_suspended_until = data.get('quest_access_suspended_until')
                    self.access_suspended = bool(data.get('is_quest_access_suspended'))
                    return data.get('quests', [])
                return data if isinstance(data, list) else []
            if r.status_code == 429:
                retry_after = r.json().get('retry_after', 10)
                self.log.warning(f'Rate limited fetching quests, waiting {format_duration(retry_after)}')
                if self.stop_event.wait(retry_after):
                    return []
                continue
            self.log.error(f'Fetch failed (HTTP {r.status_code})')
            return []
        return []

    def enroll_quest(self, quest):
        name = get_quest_name(quest)
        try:
            self.traffic.post(f'/quests/{quest["id"]}/enroll', {
                'location': 11,
                'is_targeted': False,
                'metadata_sealed': None,
                'traffic_metadata_sealed': quest.get('traffic_metadata_sealed'),
            })
            self.log.debug(f'Enrolled: {name}')
            return True
        except QuestStopped:
            return False
        except QuestHTTPError as e:
            self.log.warning(f'Enroll {name!r} failed: {e}')
            self._skip(quest['id'])
            return False

    def claim_reward(self, quest):
        if not CLAIM_REWARDS:
            return
        if self.stop_event.wait(random.uniform(2.5, 6.0)):
            return
        name = get_quest_name(quest)
        try:
            body = self.traffic.post(f'/quests/{quest["id"]}/claim-reward', {
                'platform': 0,
                'location': 11,
                'is_targeted': False,
                'metadata_sealed': None,
                'traffic_metadata_sealed': quest.get('traffic_metadata_sealed'),
            })
            if body.get('claimed_at'):
                self.log.info(f'Claimed reward: {name}')
        except QuestStopped:
            pass
        except QuestHTTPError as e:
            if e.body.get('captcha_key') or e.body.get('captcha_sitekey'):
                self.log.warning(f'Claim {name!r} requires captcha in Discord Quests tab')
            else:
                self.log.warning(f'Claim {name!r} failed: {e}')

    def auto_accept(self, quests):
        if not AUTO_ACCEPT:
            return quests
        unaccepted = [
            q for q in quests
            if not is_enrolled(q) and not is_completed(q) and not is_expired(q)
            and q['id'] not in self.skipped_ids and q['id'] not in EXCLUDED_QUESTS
            and q['id'] != BLACKLISTED_QUEST_ID
        ]
        if not unaccepted:
            return quests
        self.log.debug(f'Auto-accepting {len(unaccepted)} quest(s)')
        for q in unaccepted:
            if self.stop_event.is_set():
                return quests
            self.enroll_quest(q)
        if self.stop_event.wait(2):
            return quests
        return self.fetch_quests()

    def complete_video(self, quest, task):
        name = get_quest_name(quest)
        qid, key, target = quest['id'], task['key'], task['target']
        cur = get_progress(quest, key)
        self.log.info(f'Video quest: {name} ({format_duration(cur)} / {format_duration(target)})')
        fails = 0
        start = time.time()
        while cur < target and not self.stop_event.is_set():
            delay = random.uniform(7.0, 9.5)
            if self.stop_event.wait(delay):
                return 'stopped'
            cur += delay + random.uniform(-0.01, 0.01)
            try:
                body = self.traffic.post(f'/quests/{qid}/video-progress', {'timestamp': round(min(target, cur), 6)})
            except QuestStopped:
                return 'stopped'
            except QuestHTTPError as e:
                if e.status in CLIENT_ERRORS:
                    self._fail(quest, f'video unavailable (HTTP {e.status})')
                    return 'failed'
                fails += 1
                if fails >= MAX_FAILURES:
                    self._fail(quest, 'too many network failures')
                    return 'failed'
                continue
            if self.stop_event.is_set():
                return 'stopped'
            fails = 0
            server = ((body.get('progress') or {}).get(key) or {}).get('value')
            if server is not None and server > cur:
                cur = min(target, server)
            if body.get('completed_at'):
                return 'completed'
            self.log.debug(f'[{name}] {format_duration(cur)} / {format_duration(target)}')
            if time.time() - start > MAX_TIME:
                self._fail(quest, 'timeout exceeded')
                return 'failed'
        return 'completed' if cur >= target and not self.stop_event.is_set() else 'stopped'

    def _heartbeat_abort(self, quest, task, reason):
        if task['family'] == 'ACHIEVEMENT':
            return 'rejected'
        self._fail(quest, reason)
        return 'failed'

    def complete_heartbeat(self, quest, task):
        name = get_quest_name(quest)
        qid, key, target = quest['id'], task['key'], task['target']
        interval = (19.0, 22.0) if task['family'] in ('ACTIVITY', 'ACHIEVEMENT') else (60.0, 61.0)
        beat = {'stream_key': self.stream_key, 'application_id': str(task['app_id'] or ''), 'terminal': False}
        cur = get_progress(quest, key)
        self.log.info(f'Running {name} ({key}, ~{format_duration(max(0, target - cur))} left)')
        fails = 0
        stalled = 0
        start = time.time()
        while cur < target and not self.stop_event.is_set():
            try:
                body = self.traffic.post(f'/quests/{qid}/heartbeat', beat)
            except QuestStopped:
                return 'stopped'
            except QuestHTTPError as e:
                if e.status in CLIENT_ERRORS:
                    return self._heartbeat_abort(quest, task, f'heartbeat rejected (HTTP {e.status})')
                fails += 1
                if fails >= MAX_FAILURES:
                    return self._heartbeat_abort(quest, task, 'too many network failures')
                if self.stop_event.wait(random.uniform(*interval)):
                    return 'stopped'
                continue
            if self.stop_event.is_set():
                return 'stopped'
            fails = 0
            value = ((body.get('progress') or {}).get(key) or {}).get('value')
            if value is not None:
                stalled = stalled + 1 if value <= cur else 0
                cur = value
                if stalled >= MAX_FAILURES:
                    return self._heartbeat_abort(quest, task, 'Discord credited no progress')
            self.log.debug(f'[{name}] {format_duration(cur)} / {format_duration(target)}')
            if body.get('completed_at') or cur >= target:
                try:
                    self.traffic.post(f'/quests/{qid}/heartbeat', {**beat, 'terminal': True})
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
        qid, app_id = quest['id'], str(task['app_id'] or '')
        if not app_id.isdigit():
            self.log.warning(f'Bypass {name!r}: non-numeric application id')
            return False
        try:
            r = self.api.get('/oauth2/tokens')
            if r.status_code != 200:
                self.log.warning(f'Bypass {name!r}: cannot snapshot OAuth grants (HTTP {r.status_code})')
                return False
            pre_ids = {t['id'] for t in r.json() if (t.get('application') or {}).get('id') == app_id}
        except Exception as e:
            self.log.warning(f'Bypass {name!r}: grant snapshot failed: {e}')
            return False
        authorized = False
        try:
            r = self.api.post(
                f'/oauth2/authorize?response_type=code&client_id={app_id}'
                '&scope=identify%20applications.commands%20applications.entitlements',
                {'permissions': '0', 'authorize': True, 'integration_type': 1,
                 'location_context': {'guild_id': '10000', 'channel_id': '10000', 'channel_type': 10000}})
            authorized = True
            if r.status_code != 200:
                raise QuestHTTPError(r.status_code, r.json() if r.content else {})
            code = (parse_qs(urlparse(r.json().get('location') or '').query).get('code') or [None])[0]
            if not code:
                raise ValueError('no code in authorize response')
            r = self.api.post(f'/applications/{app_id}/proxy-tickets', {})
            if r.status_code != 200:
                raise QuestHTTPError(r.status_code, r.json() if r.content else {})
            ticket = r.json().get('ticket')
            if not ticket:
                raise ValueError('no proxy ticket')
            referrer = (f'https://{app_id}.discordsays.com/?instance_id=example-cl-instance'
                        f'&platform=desktop&discord_proxy_ticket={quote(ticket)}')
            headers = {'Content-Type': 'application/json', 'X-Auth-Token': '',
                       'X-Discord-Quest-ID': qid, 'Referer': referrer}
            base = f'https://{app_id}.discordsays.com/.proxy/acf'
            auth = requests.post(f'{base}/authorize', json={'code': code}, headers=headers, timeout=15, allow_redirects=False)
            if auth.status_code != 200:
                raise QuestHTTPError(auth.status_code, auth.json() if auth.content else {})
            token = auth.json().get('token')
            if not token:
                raise ValueError('no discordsays token')
            headers['X-Auth-Token'] = token
            prog = requests.post(f'{base}/quest/progress', json={'progress': task['target']}, headers=headers, timeout=15, allow_redirects=False)
            if prog.status_code != 200:
                raise QuestHTTPError(prog.status_code, prog.json() if prog.content else {})
            self.log.info(f'Bypass succeeded: {name}')
            return True
        except Exception as e:
            body = e.body if isinstance(e, QuestHTTPError) else {}
            if body.get('code') == 50165:
                self.log.warning(f'Bypass {name!r}: activity age-gated or delisted')
            else:
                self.log.warning(f'Bypass {name!r} failed: {e}')
            return False
        finally:
            if authorized:
                self._revoke_new_grants(app_id, pre_ids)

    def _revoke_new_grants(self, app_id, pre_ids):
        try:
            r = self.api.get('/oauth2/tokens')
            if r.status_code != 200:
                return
            for t in r.json():
                if (t.get('application') or {}).get('id') == app_id and t['id'] not in pre_ids:
                    self.api.delete(f'/oauth2/tokens/{t["id"]}')
        except Exception as e:
            self.log.warning(f'OAuth grant cleanup failed: {e}')

    def process_quest(self, quest):
        if self.stop_event.is_set():
            return
        task = select_task(quest)
        if not task:
            return
        name = get_quest_name(quest)
        self.log.debug(f'Starting {name} (task: {task["key"]})')
        if task['family'] == 'VIDEO':
            status = self.complete_video(quest, task)
        elif task['family'] == 'ACHIEVEMENT':
            status = self.complete_heartbeat(quest, task)
            if status in ('rejected', 'failed'):
                if not ACHIEVEMENT_BYPASS:
                    self._fail(quest, 'heartbeat rejected and ACHIEVEMENT_BYPASS is off')
                    return
                self.log.debug(f'Attempting Discord Says bypass: {name}')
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
        except Exception as e:
            self.log.error(f'Unexpected error on quest {quest["id"]}: {e}')
            self._skip(quest['id'])
        finally:
            with self.lock:
                self.in_progress_ids.discard(quest['id'])

    def _mark_blockers(self, quests):
        for q in quests:
            qid = q['id']
            if qid in self.skipped_ids or qid in self.completed_ids or qid in EXCLUDED_QUESTS \
                    or qid == BLACKLISTED_QUEST_ID or is_completed(q) or is_expired(q):
                continue
            reason = quest_blocker(q)
            if reason:
                self.log.warning(f'Skipping {get_quest_name(q)!r}: {reason}')
                self._skip(qid)

    def run(self):
        self.log.debug(f'Auto-accept: {"ON" if AUTO_ACCEPT else "OFF"} | Claim: {"ON" if CLAIM_REWARDS else "OFF"} | Poll: {format_duration(POLL_INTERVAL)}')
        video_pool = ThreadPoolExecutor(max_workers=VIDEO_WORKERS)
        game_pool = ThreadPoolExecutor(max_workers=GAME_WORKERS)
        cycle = 0
        while not self.stop_event.is_set():
            cycle += 1
            self.log.debug(f'Scan #{cycle}')
            quests = self.fetch_quests()
            if self.stop_event.is_set():
                break
            if self.access_suspended or _in_future(self.access_suspended_until):
                self.log.critical('Access suspended by Discord, stopping')
                break
            if _in_future(self.enrollment_blocked_until):
                self.log.error(f'Enrollment blocked until {self.enrollment_blocked_until}, stopping')
                break
            if not quests:
                self.log.debug('No quests available')
                if self.stop_event.wait(POLL_INTERVAL):
                    break
                continue
            self.log.debug(f'Total: {len(quests)} | Enrolled: {sum(is_enrolled(q) for q in quests)} | Completed: {sum(is_completed(q) for q in quests)}')
            self._mark_blockers(quests)
            quests = self.auto_accept(quests)
            if self.stop_event.is_set():
                break
            with self.lock:
                actionable = [
                    q for q in quests
                    if is_enrolled(q) and not is_completed(q) and not is_expired(q)
                    and q['id'] not in self.completed_ids and q['id'] not in self.skipped_ids
                    and q['id'] not in self.in_progress_ids and q['id'] not in EXCLUDED_QUESTS
                    and q['id'] != BLACKLISTED_QUEST_ID
                ]
                for q in actionable:
                    self.in_progress_ids.add(q['id'])
            if actionable:
                for q in actionable:
                    task = select_task(q)
                    pool = video_pool if task and task['family'] == 'VIDEO' else game_pool
                    pool.submit(self._process_and_cleanup, q)
                self.log.info(f'Dispatched {len(actionable)} quest(s)')
            else:
                self.log.debug(f'Idle ({len(self.completed_ids)} completed, {len(self.skipped_ids)} skipped)')
            if self.stop_event.wait(POLL_INTERVAL):
                break
        video_pool.shutdown(wait=False, cancel_futures=True)
        game_pool.shutdown(wait=False, cancel_futures=True)
        self.log.debug('Stopped')


def run_account(token, build_number, stop_event):
    if stop_event.is_set():
        return
    api = DiscordAPI(token, build_number)
    user = api.validate_token()
    if not user or stop_event.is_set():
        return
    account_logger = logging.getLogger(f'quest.{user["username"]}')
    QuestAutocompleter(api, build_stream_key(api, user['id']), stop_event, account_logger).run()


def main(stop_event=None):
    stop_event = stop_event or threading.Event()
    tokens = _read_lines()
    if not tokens:
        logger.debug('No accounts configured')
        return
    logger.info(f'Connecting {len(tokens)} account(s)')
    build_number = fetch_latest_build_number()
    if stop_event.is_set():
        return
    account_threads = [threading.Thread(target=run_account, args=(t, build_number, stop_event), daemon=True) for t in tokens]
    for t in account_threads:
        t.start()
    while any(t.is_alive() for t in account_threads):
        if stop_event.wait(1):
            break


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] [%(name)s] %(message)s', datefmt='%H:%M:%S')
    event = threading.Event()
    try:
        main(event)
    except KeyboardInterrupt:
        event.set()
