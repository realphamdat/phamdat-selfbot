import asyncio
import time

from modules.utils.solver import SolverError, read_response

API_URL = 'https://api.captchasonic.com'
RETRYABLE_TAGS = ('UNSOLVABLE', 'SLOT', 'TIMEOUT', 'UNAVAILABLE', 'MINUTE')
FATAL_TAGS = ('KEY', 'BALANCE', 'QUOTA', 'DAILY', 'PLAN', 'BILLING', 'PARAM', 'SUPPORT')
FATAL_ERROR_IDS = {10, 11, 17, 18, 20, 23, 24, 25, 110}


async def solve_hcaptcha(session, api_key, page_url, sitekey):
    payload = {
        'apiKey': api_key,
        'task': {
            'type': 'PopularTaskProxyless',
            'websiteURL': page_url,
            'websiteKey': sitekey,
        },
    }
    async with session.post(f'{API_URL}/createTask', json=payload) as response:
        data = await read_response(response)
        _check_error(response.status, data)

    if data.get('status') == 'ready':
        return _extract_token(data)

    task_id = data.get('taskId')
    if not task_id:
        raise SolverError('missing taskId')

    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        await asyncio.sleep(2)
        async with session.post(f'{API_URL}/getTaskResult', json={'apiKey': api_key, 'taskId': task_id}) as response:
            data = await read_response(response)
            _check_error(response.status, data)

        status = data.get('status')
        if status == 'ready':
            return _extract_token(data)
        if status not in ('idle', 'processing', 'pending', None):
            raise SolverError(f'status {status}')

    raise SolverError('timeout')


def _check_error(http_status, data):
    error_id = data.get('errorId') or 0
    if http_status == 200 and not error_id and data.get('code') in (None, 0, 200):
        return
    reason = str(data.get('errorCode') or data.get('errorDescription') or data.get('msg') or f'HTTP {http_status}')
    upper = reason.upper()
    retryable = http_status in {429, 500, 502, 503, 504} or any(tag in upper for tag in RETRYABLE_TAGS)
    fatal = not retryable and (
        http_status in {400, 401, 402, 403, 422}
        or error_id in FATAL_ERROR_IDS
        or any(tag in upper for tag in FATAL_TAGS)
    )
    raise SolverError(reason, fatal=fatal)


def _extract_token(data):
    solution = data.get('solution') or {}
    token = solution.get('token') or solution.get('gRecaptchaResponse')
    if not token:
        raise SolverError('empty solution')
    return str(token)
