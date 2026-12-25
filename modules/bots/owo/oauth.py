import asyncio

import aiohttp

from modules.utils import http
from modules.utils.logger import get_logger
from modules.utils.oauth import DiscordOAuth

logger = get_logger('owo.oauth')


class CaptchaSolver:
    REDIRECT_URI = 'https%3A%2F%2Fowobot.com%2Fapi%2Fauth%2Fdiscord%2Fredirect'
    SCOPE = 'identify%20guilds%20email%20guilds.members.read'
    VERIFY_URL = 'https://owobot.com/api/captcha/verify'

    def __init__(self, user_token, bot_id, client_http=None):
        self.user_token = user_token
        self.bot_id = bot_id
        self.client_http = client_http
        headers_context = getattr(client_http, 'headers', None)
        self.user_agent = getattr(headers_context, 'user_agent', None) or DiscordOAuth.default_user_agent()

    async def get_oauth(self):
        referer = (
            'https://discord.com/oauth2/authorize'
            f'?response_type=code&redirect_uri={self.REDIRECT_URI}&scope={self.SCOPE}&client_id={self.bot_id}'
        )
        location = await DiscordOAuth.authorize(
            token=self.user_token,
            client_id=self.bot_id,
            redirect_uri=self.REDIRECT_URI,
            scope=self.SCOPE,
            referer=referer,
            attempts=http.DEFAULT_ATTEMPTS,
            headers_context=getattr(self.client_http, 'headers', None),
            client_identity=getattr(self.client_http, '_client_identity', None),
        )
        if not location:
            return None
        return await DiscordOAuth.submit_redirect(
            location,
            host='owobot.com',
            attempts=http.DEFAULT_ATTEMPTS,
            user_agent=self.user_agent,
        )

    @staticmethod
    async def verify_captcha(oauth_session, captcha_token, attempts=http.DEFAULT_ATTEMPTS, user_agent=None):
        headers = {
            'Accept': 'application/json, text/plain, */*',
            'Accept-Language': 'en-US;en;q=0.8',
            'Content-Type': 'application/json;charset=UTF-8',
            'Origin': 'https://owobot.com',
            'Referer': 'https://owobot.com/captcha',
            'Sec-Fetch-Dest': 'empty',
            'Sec-Fetch-Mode': 'cors',
            'Sec-Fetch-Site': 'same-origin',
            'User-Agent': user_agent or DiscordOAuth.default_user_agent(),
        }
        return await DiscordOAuth.post_json(
            oauth_session,
            CaptchaSolver.VERIFY_URL,
            {'token': captcha_token},
            headers,
            attempts=attempts,
        )

    @staticmethod
    async def reset_hcaptcha(attempts=http.DEFAULT_ATTEMPTS, user_agent=None):
        headers = {'User-Agent': user_agent or DiscordOAuth.default_user_agent()}
        timeout = aiohttp.ClientTimeout(total=30, connect=10)
        for attempt in range(1, attempts + 1):
            try:
                async with aiohttp.ClientSession(timeout=timeout) as session:
                    async with session.get('https://owobot.com/captcha', headers=headers) as response:
                        logger.debug(f'Reset captcha page (HTTP {response.status})')
                        return
            except (aiohttp.ClientError, asyncio.TimeoutError) as error:
                if attempt >= attempts:
                    logger.warning(f'Reset captcha page failed after {attempts} attempts: {error}')
                    return
                delay = 2 ** (attempt - 1)
                logger.warning(f'Reset captcha page error ({error}), retry {attempt}/{attempts} in {delay}s')
                await asyncio.sleep(delay)
            except Exception:
                logger.exception('Unexpected reset captcha error')
                return
