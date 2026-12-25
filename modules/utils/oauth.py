import asyncio

import aiohttp
from curl_cffi import requests as curl_requests

from modules.utils import http, identity
from modules.utils.logger import get_logger

logger = get_logger('oauth')


def _build_authorize_context(token, headers_context=None, client_identity=None):
    if headers_context is not None:
        headers = {
            **headers_context.client_hints,
            'Accept': '*/*',
            'Accept-Encoding': 'gzip, deflate, br, zstd',
            'Accept-Language': 'en-US,en;q=0.9',
            'Content-Type': 'application/json',
            'Origin': 'https://discord.com',
            'Sec-Fetch-Dest': 'empty',
            'Sec-Fetch-Mode': 'cors',
            'Sec-Fetch-Site': 'same-origin',
            'User-Agent': headers_context.user_agent,
            'X-Debug-Options': 'bugReporterEnabled',
            'X-Discord-Locale': 'en-US',
            'X-Discord-Timezone': getattr(client_identity, 'timezone', None) or identity.local_timezone(),
            'X-Super-Properties': headers_context.encoded_super_properties,
        }
        cookie_header = getattr(client_identity, 'cookie_header', '')
        if cookie_header:
            headers['Cookie'] = cookie_header
        return headers, headers_context.impersonate

    resolved = client_identity or identity.for_token(token)
    headers = {
        **resolved.rest_headers(),
        'Content-Type': 'application/json',
    }
    return headers, resolved.impersonate


class DiscordOAuth:
    @staticmethod
    def default_user_agent():
        return identity.chromium_user_agent(identity.chrome_major_version())

    @staticmethod
    async def authorize(
        token,
        client_id,
        redirect_uri,
        scope,
        referer=None,
        permissions='0',
        attempts=http.DEFAULT_ATTEMPTS,
        headers_context=None,
        client_identity=None,
    ):
        url = (
            'https://discord.com/api/v9/oauth2/authorize'
            f'?response_type=code&redirect_uri={redirect_uri}&scope={scope}&client_id={client_id}'
        )
        try:
            headers, impersonate = await asyncio.to_thread(
                _build_authorize_context,
                token,
                headers_context,
                client_identity,
            )
        except Exception as error:
            logger.error(f'Authorize failed: {error}')
            return None

        headers['Authorization'] = token
        headers['Referer'] = referer or f'https://discord.com/oauth2/authorize?client_id={client_id}'

        for attempt in range(1, attempts + 1):
            try:
                async with curl_requests.AsyncSession(impersonate=impersonate, default_headers=False) as session:
                    response = await session.post(
                        url,
                        headers=headers,
                        json={'permissions': permissions, 'authorize': True},
                        timeout=30,
                    )
                    if response.status_code == 200:
                        logger.debug('Authorize consent granted')
                        return response.json().get('location')
                    if response.status_code in http.RETRYABLE_STATUSES and attempt < attempts:
                        delay = 2 ** (attempt - 1)
                        logger.warning(f'Authorize failed (HTTP {response.status_code}), retry {attempt}/{attempts} in {delay}s')
                        await asyncio.sleep(delay)
                        continue
                    logger.error(f'Authorize failed (HTTP {response.status_code})')
                    return None
            except (curl_requests.RequestsError, OSError) as error:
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
    async def submit_redirect(
        location,
        host,
        referer='https://discord.com/',
        attempts=http.DEFAULT_ATTEMPTS,
        user_agent=None,
    ):
        headers = {
            'accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8',
            'accept-language': 'en-US,en;q=0.9',
            'connection': 'keep-alive',
            'host': host,
            'referer': referer,
            'sec-fetch-dest': 'document',
            'sec-fetch-mode': 'navigate',
            'sec-fetch-site': 'cross-site',
            'sec-fetch-user': '?1',
            'upgrade-insecure-requests': '1',
            'user-agent': user_agent or DiscordOAuth.default_user_agent(),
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
