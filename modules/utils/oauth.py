import asyncio

import aiohttp

from modules.utils import http
from modules.utils.logger import get_logger

logger = get_logger('oauth')


class DiscordOAuth:
    DEFAULT_HEADERS = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:109.0) Gecko/20100101 Firefox/111.0',
        'Accept': '*/*',
        'Accept-Language': 'en-US,en;q=0.5',
        'Accept-Encoding': 'gzip, deflate, br',
        'Content-Type': 'application/json',
        'Origin': 'https://discord.com',
        'Connection': 'keep-alive',
        'Sec-Fetch-Dest': 'empty',
        'Sec-Fetch-Mode': 'cors',
        'Sec-Fetch-Site': 'same-origin',
    }

    @staticmethod
    async def authorize(token, client_id, redirect_uri, scope, referer=None, permissions='0', attempts=http.DEFAULT_ATTEMPTS):
        url = (
            'https://discord.com/api/v9/oauth2/authorize'
            f'?response_type=code&redirect_uri={redirect_uri}&scope={scope}&client_id={client_id}'
        )
        headers = dict(DiscordOAuth.DEFAULT_HEADERS)
        headers['Authorization'] = token
        headers['Referer'] = referer or f'https://discord.com/oauth2/authorize?client_id={client_id}'
        timeout = aiohttp.ClientTimeout(total=30, connect=10)

        for attempt in range(1, attempts + 1):
            try:
                async with aiohttp.ClientSession(timeout=timeout) as session:
                    async with session.post(url, headers=headers, json={'permissions': permissions, 'authorize': True}) as response:
                        if response.status == 200:
                            logger.debug('Authorize consent granted')
                            return (await response.json()).get('location')
                        if response.status in http.RETRYABLE_STATUSES and attempt < attempts:
                            delay = 2 ** (attempt - 1)
                            logger.warning(f'Authorize failed (HTTP {response.status}), retry {attempt}/{attempts} in {delay}s')
                            await asyncio.sleep(delay)
                            continue
                        logger.error(f'Authorize failed (HTTP {response.status})')
                        return None
            except (aiohttp.ClientError, asyncio.TimeoutError) as error:
                if attempt >= attempts:
                    logger.error(f'Authorize failed after {attempts} attempts: {error}')
                    return None
                delay = 2 ** (attempt - 1)
                logger.warning(f'Authorize error ({error}), retry {attempt}/{attempts} in {delay}s')
                await asyncio.sleep(delay)
            except Exception:
                logger.exception('Unexpected authorize error')
                return None
        return None

    @staticmethod
    async def submit_redirect(location, host, referer='https://discord.com/', attempts=http.DEFAULT_ATTEMPTS):
        headers = {
            'accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8',
            'accept-language': 'en-US,en;q=0.5',
            'connection': 'keep-alive',
            'host': host,
            'referer': referer,
            'sec-fetch-dest': 'document',
            'sec-fetch-mode': 'navigate',
            'sec-fetch-site': 'cross-site',
            'sec-fetch-user': '?1',
            'upgrade-insecure-requests': '1',
            'user-agent': DiscordOAuth.DEFAULT_HEADERS['User-Agent'],
        }
        timeout = aiohttp.ClientTimeout(total=30, connect=10)

        for attempt in range(1, attempts + 1):
            session = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(), timeout=timeout)
            try:
                async with session.get(location, headers=headers, allow_redirects=False) as response:
                    if response.status in (302, 307):
                        logger.debug(f'Redirect accepted ({host})')
                        return session
                    await session.close()
                    if response.status in http.RETRYABLE_STATUSES and attempt < attempts:
                        delay = 2 ** (attempt - 1)
                        logger.warning(f'Redirect failed (HTTP {response.status}), retry {attempt}/{attempts} in {delay}s')
                        await asyncio.sleep(delay)
                        continue
                    logger.error(f'Redirect failed (HTTP {response.status})')
                    return None
            except (aiohttp.ClientError, asyncio.TimeoutError) as error:
                await session.close()
                if attempt >= attempts:
                    logger.error(f'Redirect failed after {attempts} attempts: {error}')
                    return None
                delay = 2 ** (attempt - 1)
                logger.warning(f'Redirect error ({error}), retry {attempt}/{attempts} in {delay}s')
                await asyncio.sleep(delay)
            except Exception:
                await session.close()
                logger.exception('Unexpected redirect error')
                return None
        return None

    @staticmethod
    async def post_json(session, url, payload, headers=None, attempts=http.DEFAULT_ATTEMPTS):
        timeout = aiohttp.ClientTimeout(total=30, connect=10)
        for attempt in range(1, attempts + 1):
            try:
                async with session.post(url, headers=headers or {}, json=payload, timeout=timeout) as response:
                    if response.status == 200:
                        return True
                    if response.status in http.RETRYABLE_STATUSES and attempt < attempts:
                        delay = 2 ** (attempt - 1)
                        logger.warning(f'POST failed (HTTP {response.status}), retry {attempt}/{attempts} in {delay}s')
                        await asyncio.sleep(delay)
                        continue
                    logger.error(f'POST failed (HTTP {response.status})')
                    return False
            except (aiohttp.ClientError, asyncio.TimeoutError) as error:
                if attempt >= attempts:
                    logger.error(f'POST failed after {attempts} attempts: {error}')
                    return False
                delay = 2 ** (attempt - 1)
                logger.warning(f'POST error ({error}), retry {attempt}/{attempts} in {delay}s')
                await asyncio.sleep(delay)
            except Exception:
                logger.exception('Unexpected POST error')
                return False
        return False
