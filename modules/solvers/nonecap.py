import asyncio
import time

import aiohttp

from modules.utils.solver import SolverError, read_response

SOLVES_URL = 'https://api.nonecap.com/v1/solves'
FATAL_STATUSES = {400, 401, 402, 403, 413, 415, 422}


async def solve_hcaptcha(session, api_key, page_url, sitekey):
    headers = {'Authorization': f'Bearer {api_key}'}
    payload = {'type': 'hcaptcha', 'sitekey': sitekey, 'url': page_url}
    solve_id = None
    finished = False

    try:
        async with session.post(SOLVES_URL, headers=headers, json=payload) as response:
            data = await read_response(response)
            status_code = response.status

        if status_code not in (200, 202):
            finished = True
            _raise_http_error(status_code, data)

        solve_id = data.get('id')
        deadline = time.monotonic() + 120
        while status_code == 202 and time.monotonic() < deadline:
            if not solve_id:
                finished = True
                raise SolverError('missing solve id')
            wait = max(1, min(25, int(deadline - time.monotonic())))
            async with session.get(f'{SOLVES_URL}/{solve_id}', params={'wait': wait}, headers=headers) as response:
                data = await read_response(response)
                status_code = response.status
            if status_code not in (200, 202):
                finished = True
                _raise_http_error(status_code, data)

        if status_code == 202:
            raise SolverError('timeout')

        finished = True
        if data.get('status') == 'solved' and data.get('token'):
            return str(data['token'])
        error = data.get('error') or {}
        raise SolverError(str(error.get('code') or data.get('status') or 'failed'))
    except asyncio.CancelledError:
        if solve_id and not finished:
            await asyncio.shield(_cancel_solve(api_key, solve_id))
        raise


def _raise_http_error(http_status, data):
    error = data.get('error') or {}
    message = str(error.get('message') or '')
    code = str(error.get('code') or f'HTTP {http_status}')
    fatal = http_status in FATAL_STATUSES or (http_status == 429 and 'no credits' in message.lower())
    raise SolverError(code, fatal=fatal)


async def _cancel_solve(api_key, solve_id):
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3)) as session:
            async with session.delete(f'{SOLVES_URL}/{solve_id}', headers={'Authorization': f'Bearer {api_key}'}):
                return
    except Exception:
        return
