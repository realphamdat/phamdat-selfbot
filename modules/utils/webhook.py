import asyncio
import datetime

import aiohttp
import discord

from modules.utils import http
from modules.utils.logger import get_logger

logger = get_logger('webhook')


class DiscordWebhook:
    @staticmethod
    async def send(
        webhook_url,
        user_name,
        user_avatar,
        content,
        title=None,
        description=None,
        color=None,
        image=None,
        thumbnail=None,
        attempts=http.DEFAULT_ATTEMPTS,
    ):
        if not webhook_url.startswith('http') or webhook_url.endswith('...'):
            return

        embed = None
        if title:
            embed = discord.Embed(title=title, description=description, color=color)
            embed.set_author(name=user_name, icon_url=user_avatar)
            if image:
                embed.set_image(url=image)
            if thumbnail:
                embed.set_thumbnail(url=thumbnail)
            embed.timestamp = datetime.datetime.now(datetime.timezone.utc)
            embed.set_footer(
                text='Phamdat Selfbot',
                icon_url='https://raw.githubusercontent.com/realphamdat/phamdat-selfbot/refs/heads/main/assets/logo.png',
            )

        timeout = aiohttp.ClientTimeout(total=10)
        for attempt in range(1, attempts + 1):
            try:
                async with aiohttp.ClientSession(timeout=timeout) as session:
                    webhook = discord.Webhook.from_url(webhook_url, session=session)
                    if embed:
                        await webhook.send(content=content, embed=embed)
                    else:
                        await webhook.send(content=content)
                logger.debug(f'Sent alert for {user_name}')
                return
            except discord.HTTPException as error:
                retryable = error.status in http.RETRYABLE_STATUSES
                if retryable and attempt < attempts:
                    delay = 2 ** (attempt - 1)
                    logger.warning(f'Alert failed (HTTP {error.status}), retry {attempt}/{attempts} in {delay}s')
                    await asyncio.sleep(delay)
                    continue
                logger.error(f'Alert failed (HTTP {error.status})')
                return
            except (aiohttp.ClientError, asyncio.TimeoutError) as error:
                if attempt >= attempts:
                    logger.error(f'Alert failed after {attempts} attempts: {error}')
                    return
                delay = 2 ** (attempt - 1)
                logger.warning(f'Alert error ({error}), retry {attempt}/{attempts} in {delay}s')
                await asyncio.sleep(delay)
            except Exception:
                logger.exception('Unexpected alert error')
                return
