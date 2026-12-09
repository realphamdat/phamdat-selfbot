import asyncio

import aiohttp

from modules.utils.logger import get_logger

logger = get_logger('http')

DEFAULT_ATTEMPTS = 3
RETRYABLE_STATUSES = {408, 429, 500, 502, 503, 504}


async def fetch_bytes(url, timeout=15, attempts=DEFAULT_ATTEMPTS, headers=None):
    client_timeout = aiohttp.ClientTimeout(total=timeout, connect=min(10, timeout))
    last_error = None

    for attempt in range(1, attempts + 1):
        try:
            async with aiohttp.ClientSession(timeout=client_timeout) as session:
                async with session.get(url, headers=headers) as response:
                    if response.status == 200:
                        return await response.read()
                    reason = f'HTTP {response.status}'
                    if response.status in RETRYABLE_STATUSES and attempt < attempts:
                        delay = 2 ** (attempt - 1)
                        logger.warning(f'Download failed ({reason}), retry {attempt}/{attempts} in {delay}s')
                        await asyncio.sleep(delay)
                        continue
                    raise aiohttp.ClientResponseError(
                        response.request_info,
                        response.history,
                        status=response.status,
                        message=response.reason,
                    )
        except (aiohttp.ClientError, asyncio.TimeoutError) as error:
            last_error = error
            if attempt >= attempts:
                break
            delay = 2 ** (attempt - 1)
            logger.warning(f'Download error ({error}), retry {attempt}/{attempts} in {delay}s')
            await asyncio.sleep(delay)

    raise last_error or aiohttp.ClientError('Download failed')
