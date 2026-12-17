import asyncio
import time

import discord

from modules.bots.owo.daily import Daily
from modules.utils.component import Component
from modules.utils.logger import format_duration


class Boss:
    @staticmethod
    def _battle_id(message):
        for media in Component.media(message):
            placeholder = getattr(media, 'placeholder', None)
            url = getattr(media, 'url', None) or ''
            if placeholder and 'reward' in url:
                return placeholder
        return f'message_{message.id}'

    @staticmethod
    async def handle(client, message):
        if time.time() < client.cooldown_boss or not message.components:
            return

        text = f'{message.content}\n{Component.text(message)}'.lower()
        if 'a guild boss appeared!' not in text and 'guild boss' not in text:
            return

        fight = next(
            (button for button in Component.buttons(message) if button.custom_id == 'guildboss_fight' and not button.disabled),
            None,
        )
        if fight is None:
            return

        battle_id = Boss._battle_id(message)
        if battle_id in client.boss_joined:
            return

        channel = message.channel
        watch_task = asyncio.create_task(Boss._watch_ticket_response(client, channel))
        try:
            await fight.click()
            client.boss_joined.add(battle_id)
            if len(client.boss_joined) > 200:
                client.boss_joined.clear()
                client.boss_joined.add(battle_id)
        except discord.HTTPException:
            watch_task.cancel()
            await asyncio.gather(watch_task, return_exceptions=True)
            client.logger.warning('Failed to click boss fight button')
            return

        client.logger.info(f'Joined boss battle in #{channel}')
        await watch_task

    @staticmethod
    async def _watch_ticket_response(client, channel):
        def is_ticket_response(message):
            if message.channel.id != channel.id or not client.is_owo_message(message):
                return False
            body = f'{message.content}\n{Component.text(message)}'.lower()
            return (
                "you don't have any boss tickets" in body
                or 'ran out of boss tickets' in body
                or 'already joined' in body
            )

        try:
            response = await client.wait_for('message', check=is_ticket_response, timeout=5)
        except asyncio.TimeoutError:
            return

        body = f'{response.content}\n{Component.text(response)}'.lower()
        if 'already joined' in body:
            return

        wait = Daily.reset_time(client.reset_at)
        client.cooldown_boss = wait + time.time()
        client.logger.info(f'Out of boss tickets (reset in {format_duration(wait)})')
