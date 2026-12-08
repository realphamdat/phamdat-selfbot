import asyncio
import time

import aiohttp

from modules.utils.data_store import read_json
from modules.utils.logger import get_logger

logger = get_logger('solver')

PROVIDER_LABELS = {
    'captchasonic': 'CaptchaSonic',
    'nonecap': 'NoneCap',
}
PLACEHOLDER_KEYS = {'', '...', 'api_key', 'your_api_key', 'sonic_...', 'nc_live_...'}
CAPTCHASONIC_RETRYABLE_TERMS = (
    'NO_SLOT',
    'UNSOLVABLE',
    'TIMEOUT',
    'UNAVAILABLE',
    'MINUTE_LIMIT',
    'RATE_LIMIT',
    'DUPLICATE',
)
CAPTCHASONIC_FATAL_TERMS = (
    'KEY',
    'BALANCE',
    'NO_PLAN',
    'PLAN_',
    'QUOTA',
    'DAILY_LIMIT',
    'BILLING',
    'NOT_SUPPORTED',
    'BAD_PARAMETERS',
    'NO_SUCH_METHOD',
    'UNAUTHORIZED',
    'FORBIDDEN',
)
CAPTCHASONIC_FATAL_IDS = {1, 10, 11, 14, 17, 18, 20, 23, 24, 25, 110}
NONECAP_FATAL_STATUSES = {400, 401, 402, 403, 413, 415, 422}


def has_keys(excluded_keys=None):
    excluded = excluded_keys or set()
    for provider, api_keys in _load_providers():
        if any((provider, api_key) not in excluded for api_key in api_keys):
            return True
    return False


async def solve_hcaptcha(page_url, sitekey, excluded_keys=None):
    excluded = excluded_keys if excluded_keys is not None else set()
    handlers = {
        'captchasonic': _solve_captchasonic,
        'nonecap': _solve_nonecap,
    }

    for provider, api_keys in _load_providers():
        label = PROVIDER_LABELS[provider]
        handler = handlers[provider]
        total_keys = len(api_keys)

        for index, api_key in enumerate(api_keys, 1):
            if (provider, api_key) in excluded:
                continue

            logger.debug(f'Requesting {label} hCaptcha token (key #{index}/{total_keys})')
            result = await handler(api_key, page_url, sitekey)
            if result['ok']:
                return {
                    'provider': label,
                    'token': result['token'],
                    'user_agent': result['user_agent'],
                }

            if result['fatal']:
                excluded.add((provider, api_key))
                logger.warning(f"{label} key #{index} skipped ({result['code']}): {result['error']}")
            else:
                logger.warning(f"{label} key #{index} failed ({result['code']}): {result['error']}")

    return None


def _load_providers():
    settings = read_json('data/settings.json', {}) or {}
    solver_config = settings.get('captcha_solver')
    if not isinstance(solver_config, dict):
        return []

    providers = []
    for raw_provider, raw_keys in solver_config.items():
        provider = str(raw_provider).strip().lower()
        if provider not in PROVIDER_LABELS or not isinstance(raw_keys, list):
            continue

        cleaned_keys = []
        seen = set()
        for item in raw_keys:
            if not isinstance(item, str):
                continue
            key = item.strip()
            if key.lower() in PLACEHOLDER_KEYS or key in seen:
                continue
            seen.add(key)
            cleaned_keys.append(key)

        if cleaned_keys:
            providers.append((provider, cleaned_keys))

    return providers


async def _solve_captchasonic(api_key, page_url, sitekey):
    create_payload = {
        'apiKey': api_key,
        'task': {
            'type': 'PopularTaskProxyless',
            'websiteURL': page_url,
            'websiteKey': sitekey,
        },
    }
    timeout = aiohttp.ClientTimeout(total=30, connect=10)

    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post('https://api.captchasonic.com/createTask', json=create_payload) as response:
                data = await _read_json_body(response)
                if _has_captchasonic_error(response.status, data):
                    return _classify_captchasonic_error(response.status, data)

            ready_result = _extract_captchasonic_solution(data)
            if ready_result:
                return ready_result

            task_id = str(data.get('taskId') or '').strip()
            if not task_id:
                return _failure('MISSING_TASK_ID', 'No taskId returned by createTask', fatal=False)

            deadline = time.monotonic() + 120.0
            poll_payload = {'apiKey': api_key, 'taskId': task_id}
            while time.monotonic() < deadline:
                await asyncio.sleep(2.0)
                async with session.post('https://api.captchasonic.com/getTaskResult', json=poll_payload) as poll_response:
                    poll_data = await _read_json_body(poll_response)
                    if _has_captchasonic_error(poll_response.status, poll_data):
                        return _classify_captchasonic_error(poll_response.status, poll_data)

                status = str(poll_data.get('status') or '').lower()
                if status == 'ready':
                    solved = _extract_captchasonic_solution(poll_data)
                    if solved:
                        return solved
                    return _failure('EMPTY_SOLUTION', 'Task ready without token', fatal=False)

                if status not in ('idle', 'processing', 'pending', ''):
                    return _failure(f'STATUS_{status.upper()}', f'Unexpected task status: {status}', fatal=False)

            return _failure('POLL_TIMEOUT', 'Task timed out after 120s', fatal=False)
    except asyncio.TimeoutError:
        return _failure('CLIENT_TIMEOUT', 'Request timed out', fatal=False)
    except aiohttp.ClientError as error:
        return _failure('NETWORK_ERROR', str(error), fatal=False)


def _has_captchasonic_error(http_status, data):
    if http_status != 200:
        return True
    if 'errorId' in data:
        return bool(data.get('errorId'))
    if 'code' in data:
        return data.get('code') not in (0, 200)
    return False


def _extract_captchasonic_solution(data):
    if str(data.get('status') or '').lower() != 'ready':
        return None
    solution = data.get('solution')
    if not isinstance(solution, dict):
        return None
    token = str(solution.get('token') or solution.get('gRecaptchaResponse') or '').strip()
    if not token:
        return None
    user_agent = str(solution.get('userAgent') or solution.get('user_agent') or '').strip() or None
    return {
        'ok': True,
        'token': token,
        'user_agent': user_agent,
        'fatal': False,
        'code': None,
        'error': None,
    }


def _classify_captchasonic_error(http_status, data):
    raw_error_id = data.get('errorId')
    error_id = raw_error_id if isinstance(raw_error_id, int) else 0
    raw_code = data.get('errorCode') or data.get('code')
    code = str(raw_code if raw_code not in (None, '', 0) else (f'ERROR_{error_id}' if error_id else f'HTTP_{http_status}'))
    description = str(data.get('errorDescription') or data.get('msg') or code)
    combined = f'{code} {description}'.upper()

    if http_status in {429, 500, 502, 503, 504} or any(term in combined for term in CAPTCHASONIC_RETRYABLE_TERMS):
        return _failure(code, description, fatal=False)

    fatal = (
        http_status in {400, 401, 402, 403, 422}
        or error_id in CAPTCHASONIC_FATAL_IDS
        or any(term in combined for term in CAPTCHASONIC_FATAL_TERMS)
    )
    return _failure(code, description, fatal=fatal)


async def _solve_nonecap(api_key, page_url, sitekey):
    headers = {
        'Authorization': f'Bearer {api_key}',
        'Content-Type': 'application/json',
    }
    payload = {
        'type': 'hcaptcha',
        'sitekey': sitekey,
        'url': page_url,
    }
    solve_id = None
    terminal = False

    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=40, connect=10)) as session:
            async with session.post('https://api.nonecap.com/v1/solves', headers=headers, json=payload) as response:
                data = await _read_json_body(response)
                status_code = response.status

            if status_code not in (200, 202):
                terminal = True
                return _classify_nonecap_http_error(status_code, data)

            solve_id = str(data.get('id') or '').strip() or None
            deadline = time.monotonic() + 120.0

            while status_code == 202 and time.monotonic() < deadline:
                if not solve_id:
                    terminal = True
                    return _failure('MISSING_SOLVE_ID', 'No solve id returned', fatal=False)
                remaining = max(1, min(25, int(deadline - time.monotonic())))
                poll_url = f'https://api.nonecap.com/v1/solves/{solve_id}'
                async with session.get(poll_url, params={'wait': remaining}, headers=headers) as poll_response:
                    data = await _read_json_body(poll_response)
                    status_code = poll_response.status

                if status_code not in (200, 202):
                    terminal = True
                    return _classify_nonecap_http_error(status_code, data)

            if status_code == 202:
                return _failure('POLL_TIMEOUT', 'Solve timed out after 120s', fatal=False)

            terminal = True
            solve_status = str(data.get('status') or '').lower()
            token = str(data.get('token') or '').strip()
            if solve_status == 'solved' and token:
                user_agent = str(data.get('user_agent') or '').strip() or None
                return {
                    'ok': True,
                    'token': token,
                    'user_agent': user_agent,
                    'fatal': False,
                    'code': None,
                    'error': None,
                }

            error_info = data.get('error') if isinstance(data.get('error'), dict) else {}
            code = str(error_info.get('code') or solve_status or 'SOLVE_FAILED')
            message = str(error_info.get('message') or f'Solve ended with status {solve_status}')
            return _failure(code, message, fatal=False)
    except asyncio.CancelledError:
        if solve_id and not terminal:
            await asyncio.shield(_cancel_nonecap_solve(api_key, solve_id))
        raise
    except asyncio.TimeoutError:
        return _failure('CLIENT_TIMEOUT', 'Request timed out', fatal=False)
    except aiohttp.ClientError as error:
        return _failure('NETWORK_ERROR', str(error), fatal=False)


async def _cancel_nonecap_solve(api_key, solve_id):
    headers = {'Authorization': f'Bearer {api_key}'}
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3, connect=2)) as session:
            async with session.delete(f'https://api.nonecap.com/v1/solves/{solve_id}', headers=headers):
                return
    except Exception:
        return


def _classify_nonecap_http_error(http_status, data):
    error_info = data.get('error') if isinstance(data.get('error'), dict) else {}
    code = str(error_info.get('code') or f'HTTP_{http_status}')
    message = str(error_info.get('message') or f'HTTP {http_status}')
    fatal = http_status in NONECAP_FATAL_STATUSES or (
        http_status == 429 and 'no credits' in message.lower()
    )
    return _failure(code, message, fatal=fatal)


async def _read_json_body(response):
    try:
        data = await response.json(content_type=None)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _failure(code, error, fatal):
    return {
        'ok': False,
        'token': None,
        'user_agent': None,
        'fatal': bool(fatal),
        'code': code,
        'error': error,
    }
