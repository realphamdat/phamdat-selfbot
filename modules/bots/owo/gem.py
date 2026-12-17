import asyncio
import random
import re
import time

from modules.bots.owo.daily import Daily
from modules.utils.logger import format_duration


class Gem:
    @staticmethod
    async def _send_use(client, gem_to_use):
        if not gem_to_use:
            client.no_gem = True
            wait = Daily.reset_time(client.reset_at)
            client.no_gem_since = wait + time.time()
            client.logger.info(f'No gems left, retry in {format_duration(wait)}')
            return
        if not client.can_run() or not client.current_channel:
            return
        await client.current_channel.send(f'{client.prefix}use {gem_to_use}')
        client.logger.info(f'Equipped gems: {gem_to_use}')
        try:
            await client.wait_for(
                'message',
                check=lambda message: (
                    client.is_owo_message(message, in_channel=True)
                    and client.message_contains(message.content, all_of=[str(client.nickname), 'active Special gem or you do not own'])
                ),
                timeout=5,
            )
            client.special_pet_available = False
        except asyncio.TimeoutError:
            pass

    @staticmethod
    async def _couple_gem(client, gem):
        inventory = await Gem.get_inventory(client)
        if not inventory:
            return
        gem_tiers = {
            'gem1': range(51, 58),
            'gem3': range(65, 72),
            'gem4': range(72, 79),
        }
        if gem['star'] and client.special_pet_available:
            gem_tiers['star'] = range(79, 86)
        start_values = {
            'gem1': 51,
            'gem3': 65,
            'gem4': 72,
            'star': 79,
        }
        active = [tier for tier in gem_tiers if tier in start_values]
        max_offset = min(gem_tiers[tier].stop - start_values[tier] for tier in active)
        valid = [
            [start_values[tier] + offset for tier in active]
            for offset in range(max_offset)
            if all((start_values[tier] + offset) in inventory and (start_values[tier] + offset) in gem_tiers[tier] for tier in active)
        ]
        selected = valid[-1] if valid and gem['best'] else (valid[0] if valid else [])
        gem_to_use = ' '.join(map(str, selected)) if selected else None
        await Gem._send_use(client, gem_to_use)

    @staticmethod
    async def _single_gem(client, gem, empty_gem):
        inventory = await Gem.get_inventory(client)
        if not inventory:
            return
        gem_tiers = {}
        if 'gem1' in empty_gem:
            gem_tiers['gem1'] = range(51, 58)
        if 'gem3' in empty_gem:
            gem_tiers['gem3'] = range(65, 72)
        if 'gem4' in empty_gem:
            gem_tiers['gem4'] = range(72, 79)
        if 'star' in empty_gem and gem['star'] and client.special_pet_available:
            gem_tiers['star'] = range(79, 86)
        selected = [
            (max if gem['best'] else min)([candidate for candidate in inventory if candidate in tier], default=None)
            for tier in gem_tiers.values()
        ]
        gem_to_use = ' '.join(str(gem_value) for gem_value in selected if gem_value is not None)
        await Gem._send_use(client, gem_to_use)

    @staticmethod
    async def check_gem(client, message):
        if client._gem_lock.locked() or message.channel.id != client.current_channel_id:
            return
        if not client.message_contains(message.content, all_of=[str(client.nickname), '🌱', 'gained']):
            return
        if client.no_gem and time.time() < client.no_gem_since:
            return

        gem = client.config['gem']
        if gem['couple'] and 'spent 5 <:cowoncy:416043450337853441> and caught a' not in message.content:
            return

        if not gem['couple']:
            inventory = client.inventory_text
            empty_gem = []
            if 'gem1' not in message.content and 'gem1' in inventory:
                empty_gem.append('gem1')
            if 'gem3' not in message.content and 'gem3' in inventory:
                empty_gem.append('gem3')
            if 'gem4' not in message.content and 'gem4' in inventory:
                empty_gem.append('gem4')
            if 'star' not in message.content and 'star' in inventory and gem['star'] and client.special_pet_available:
                empty_gem.append('star')
            if not empty_gem:
                return
        else:
            empty_gem = []

        async with client._gem_lock:
            if not client.can_run() or (client.no_gem and time.time() < client.no_gem_since):
                return
            client.no_gem = False
            await asyncio.sleep(5)
            if gem['couple']:
                await Gem._couple_gem(client, gem)
            else:
                await Gem._single_gem(client, gem, empty_gem)

    @staticmethod
    async def get_inventory(client):
        if not client.can_run() or not client.current_channel:
            return []
        await client.current_channel.send(f'{client.prefix}inv')
        client.logger.debug(f'Sent {client.prefix}inv')
        try:
            message = await client.wait_for(
                'message',
                check=lambda message: (
                    client.is_owo_message(message, in_channel=True)
                    and f"{client.nickname}'s Inventory" in message.content
                ),
                timeout=5,
            )
            client.inventory_text = message.content
            return [int(item) for item in re.findall(r'`(.*?)`', message.content) if item.isnumeric()]
        except asyncio.TimeoutError:
            client.logger.warning('Inventory response timeout')
            return []

    @staticmethod
    def glitch_available(client):
        return client.config['gem']['glitch'] and client.cooldown_glitch > time.time()

    @staticmethod
    async def check_glitch(client):
        if not client.can_run() or not client.current_channel:
            return
        if client.cooldown_glitch > time.time():
            return
        await client.current_channel.send(f'{client.prefix}dt')
        client.logger.debug(f'Sent {client.prefix}dt')
        try:
            message = await client.wait_for(
                'message',
                check=lambda message: (
                    client.is_owo_message(message, in_channel=True)
                    and client.message_contains(message.content, any_of=['are available', 'not available'])
                ),
                timeout=5,
            )
            if 'are available' in message.content:
                parts = re.findall(r'\*\*(.*?)\*\*', message.content)
                glitch_end = re.findall('[0-9]+', parts[2]) if len(parts) >= 3 else []
                if len(glitch_end) == 1:
                    duration = int(glitch_end[0])
                elif len(glitch_end) == 2:
                    duration = int(int(glitch_end[0]) * 60 + int(glitch_end[1]))
                elif len(glitch_end) == 3:
                    duration = int(int(glitch_end[0]) * 3600 + int(glitch_end[1]) * 60 + int(glitch_end[2]))
                else:
                    duration = 600
                client.cooldown_glitch = duration + time.time()
                client.logger.info(f'Double-time glitch active ({format_duration(duration)})')
            elif 'not available' in message.content:
                wait = random.randint(600, 1200)
                client.logger.debug(f'Double-time glitch unavailable, retry in {format_duration(wait)}')
                await asyncio.sleep(wait)
        except asyncio.TimeoutError:
            client.logger.warning('Double-time check timeout')
