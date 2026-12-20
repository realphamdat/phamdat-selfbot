import asyncio
import datetime
import re
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from modules.utils.logger import format_duration


class Daily:
    @staticmethod
    def reset_time(reset_at=0):
        current_time = time.time()
        if reset_at > current_time:
            return int(reset_at - current_time) + 60

        try:
            now = datetime.datetime.now(ZoneInfo('America/New_York'))
        except ZoneInfoNotFoundError:
            now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-5)))
        reset = (now + datetime.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        return int(reset.timestamp() - now.timestamp()) + 60

    @staticmethod
    def parse_wait(text):
        hours = re.search(r'\b(\d+)\s*h(?:ours?|rs?)?\b', text, re.IGNORECASE)
        minutes = re.search(r'\b(\d+)\s*m(?:in(?:ute)?s?)?\b', text, re.IGNORECASE)
        seconds = re.search(r'\b(\d+)\s*s(?:ec(?:ond)?s?)?\b', text, re.IGNORECASE)
        duration = (
            (int(hours.group(1)) * 3600 if hours else 0)
            + (int(minutes.group(1)) * 60 if minutes else 0)
            + (int(seconds.group(1)) if seconds else 0)
        )
        if duration > 0:
            return duration

        timestamp_match = re.search(r'<t:(\d+)(?::[a-zA-Z])?>', text)
        if timestamp_match:
            remaining = int(timestamp_match.group(1)) - int(time.time())
            if remaining > 0:
                return remaining
        return 0

    @staticmethod
    async def claim(client):
        if not client.can_run() or time.time() < client.cooldown_daily:
            return
        if not client.current_channel:
            return

        async with client._action_lock:
            if not client.can_run() or time.time() < client.cooldown_daily or not client.current_channel:
                return

            channel = client.current_channel
            await client.send_command(channel, f'{client.prefix}daily')
            client.logger.debug(f'Sent {client.prefix}daily')

            try:
                message = await client.wait_for(
                    'message',
                    check=lambda item: client.is_bot_message(item, in_channel=True) and client.is_for_me(item),
                    timeout=8,
                )
            except asyncio.TimeoutError:
                client.logger.warning('Daily response timeout')
                return

            parts = [message.content or '']
            for embed in message.embeds:
                if embed.description:
                    parts.append(embed.description)
                if embed.footer and embed.footer.text:
                    parts.append(embed.footer.text)
            text = '\n'.join(parts)
            lower = text.lower()

            if 'captcha' in lower:
                return

            wait = Daily.parse_wait(text)
            if wait <= 0:
                wait = Daily.reset_time()

            client.reset_at = time.time() + wait
            client.cooldown_daily = client.reset_at + 5

            if any(phrase in lower for phrase in ('must wait', 'next daily', 'already claimed', 'please wait')):
                client.logger.info(f'Daily already claimed (next in {format_duration(wait)})')
            else:
                client.logger.info(f'Claimed daily (next in {format_duration(wait)})')
