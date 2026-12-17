import asyncio
import random
import time

import discord

from modules.bots.owo.daily import Daily
from modules.utils.component import Component


class Checklist:
    @staticmethod
    def _has_header(message, user, header):
        text = f'{message.content}\n{Component.text(message)}'
        return header in text and user in text

    @staticmethod
    def scan(message):
        spam = cookie = False
        for line in Component.text(message).splitlines():
            if '<:blank_box:' not in line:
                continue
            if any(key in line for key in ('<:box:', '<:crate:', '🌱', '⚔️')):
                spam = True
            if '<a:cookieeat:' in line:
                cookie = True
        return spam, cookie

    @staticmethod
    async def _claim(client, message):
        for button in Component.buttons(message):
            if button.custom_id in ('checklist:claim', 'weeklyChecklist:claim') and not button.disabled:
                try:
                    await button.click()
                    client.logger.info('Claimed checklist reward')
                except discord.HTTPException:
                    client.logger.warning('Failed to claim checklist reward')

    @staticmethod
    async def _switch_to_weekly(client, message):
        button = next((item for item in Component.buttons(message) if item.custom_id == 'quest_tabs_weekly' and not item.disabled), None)
        if button is None:
            return None

        waiter = asyncio.create_task(client.wait_for(
            'raw_message_edit',
            check=lambda raw: (
                raw.message_id == message.id
                and getattr(raw, 'message', None) is not None
                and Checklist._has_header(raw.message, client.user.mention, 'Weekly Checklist')
            ),
            timeout=8,
        ))
        try:
            await button.click()
        except discord.HTTPException:
            waiter.cancel()
            await asyncio.gather(waiter, return_exceptions=True)
            client.logger.warning('Failed to switch to weekly tab')
            return None

        try:
            raw = await waiter
            return raw.message
        except asyncio.TimeoutError:
            try:
                fetched = await client.current_channel.fetch_message(message.id)
                if Checklist._has_header(fetched, client.user.mention, 'Weekly Checklist'):
                    return fetched
            except discord.HTTPException:
                pass
            return None

    @staticmethod
    async def check(client):
        if not client.can_run() or not client.current_channel:
            return False
        await client.current_channel.send(f'{client.prefix}cl')
        client.logger.debug(f'Sent {client.prefix}cl')

        try:
            message = await client.wait_for(
                'message',
                check=lambda item: (
                    client.is_owo_message(item, in_channel=True)
                    and Checklist._has_header(item, client.user.mention, 'Daily Checklist')
                ),
                timeout=5,
            )
        except asyncio.TimeoutError:
            client.logger.warning('Daily checklist response timeout')
            return False

        daily = Checklist.scan(message)
        client.cookie_available = bool(daily[1])
        await Checklist._claim(client, message)
        await asyncio.sleep(1.5)

        week = (False, False)
        if any(item.custom_id == 'quest_tabs_weekly' and not item.disabled for item in Component.buttons(message)):
            weekly_message = await Checklist._switch_to_weekly(client, message)
            if weekly_message is None:
                client.logger.warning('Weekly checklist response timeout')
                return False
            week = Checklist.scan(weekly_message)
            await Checklist._claim(client, weekly_message)

        client.checklist_spam = bool(daily[0] or week[0])
        spam_state = 'ON' if client.checklist_spam else 'OFF'
        cookie_state = 'ready' if client.cookie_available else 'done'
        client.logger.info(f'Checklist synced (spam: {spam_state}, cookie: {cookie_state})')
        return True

    @staticmethod
    def schedule(client):
        if client.checklist_spam:
            return random.randint(600, 1200)
        now = time.time()
        next_reset = now + Daily.reset_time(client.reset_at)
        previous_reset = next_reset - 86400
        windows = [
            previous_reset - 7200 + random.randint(0, 3600),
            previous_reset + 3600 + random.randint(0, 3600),
            next_reset - 7200 + random.randint(0, 3600),
            next_reset + 3600 + random.randint(0, 3600),
        ]
        return int(min(window for window in windows if window > now) - now)
