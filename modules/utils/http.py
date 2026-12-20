import asyncio
import os
import shutil
import tempfile
import time
import urllib.error
import urllib.request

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


def download_file(url, path, timeout=300, attempts=DEFAULT_ATTEMPTS):
    folder = os.path.dirname(path) or '.'
    os.makedirs(folder, exist_ok=True)
    last_error = None

    for attempt in range(1, attempts + 1):
        temp_path = None
        try:
            request = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(request, timeout=timeout) as response:
                descriptor, temp_path = tempfile.mkstemp(prefix='.tmp-', dir=folder)
                with os.fdopen(descriptor, 'wb') as handle:
                    shutil.copyfileobj(response, handle, length=65536)
            os.replace(temp_path, path)
            return path
        except Exception as error:
            last_error = error
            if temp_path:
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
            if isinstance(error, urllib.error.HTTPError) and error.code not in RETRYABLE_STATUSES:
                break
            if attempt >= attempts:
                break
            delay = 2 ** (attempt - 1)
            logger.warning(f'File download error ({error}), retry {attempt}/{attempts} in {delay}s')
            time.sleep(delay)

    raise last_error or OSError(f'Failed to download {url}')
