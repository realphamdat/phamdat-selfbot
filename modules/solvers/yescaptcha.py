import asyncio
import time

from modules.utils.solver import SolverError, read_response

API_URL = 'https://api.yescaptcha.com'
FATAL_CODES = {
    'ERROR_KEY_DOES_NOT_EXIST',
    'ERROR_KEY_EXPIRED',
    'ERROR_KEY_IP_NOT_ALLOWED',
    'ERROR_KEY_QUOTA_EXCEEDED',
    'ERROR_ZERO_BALANCE',
    'ERROR_SETTLEMENT_FAILED',
    'ERROR_REQUIRED_FIELDS',
    'ERROR_REQUEST_FORMATS',
    'ERROR_TASK_ABSENT',
    'ERROR_TASK_NOT_SUPPORTED',
    'ERROR_BAD_REQUEST',
    'ERROR_ILLEGAL_PARAMETERS',
    'ERROR_INVALID_KEY_TYPE',
}


async def solve_hcaptcha(session, api_key, page_url, sitekey):
    payload = {
        'clientKey': api_key,
        'task': {
            'type': 'HCaptchaTaskProxyless',
            'websiteURL': page_url,
            'websiteKey': sitekey,
        },
    }
    async with session.post(f'{API_URL}/createTask', json=payload) as response:
        data = await read_response(response)
        _check_error(response.status, data)

    task_id = data.get('taskId')
    if not task_id:
        raise SolverError('missing taskId')

    deadline = time.monotonic() + 180
    poll_payload = {'clientKey': api_key, 'taskId': task_id}
    while time.monotonic() < deadline:
        await asyncio.sleep(5)
        async with session.post(f'{API_URL}/getTaskResult', json=poll_payload) as response:
            data = await read_response(response)
            _check_error(response.status, data)

        status = data.get('status')
        if status == 'ready':
            solution = data.get('solution') or {}
            token = solution.get('gRecaptchaResponse') or solution.get('token')
            if not token:
                raise SolverError('empty solution')
            return str(token)
        if status not in ('processing', 'idle', 'pending', None):
            raise SolverError(f'status {status}')

    raise SolverError('timeout')


def _check_error(http_status, data):
    if http_status == 200 and not data.get('errorId'):
        return
    code = str(data.get('errorCode') or f'HTTP {http_status}')
    fatal = http_status in {400, 401, 402, 403, 422} or code in FATAL_CODES
    raise SolverError(code, fatal=fatal)
