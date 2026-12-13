import asyncio
import random
import re
import time

import discord

from modules.bots.pokemeow.daily import Daily
from modules.bots.pokemeow.shop import Shop, extract_pokemon_name, normalize_name, parse_rarity, select_ball_button
from modules.utils.logger import format_duration


class Hunt:
    @staticmethod
    def _next_cooldown(client):
        cooldown = client.config['hunt']['cooldown']
        return time.time() + random.uniform(float(cooldown['min']), float(cooldown['max']))

    @staticmethod
    async def run(client):
        if not client.can_run() or time.time() < client.cooldown_hunt:
            return
        if not client.current_channel:
            return

        async with client._action_lock:
            if not client.can_run() or time.time() < client.cooldown_hunt or not client.current_channel:
                return

            if client.pending_balls:
                missing = list(client.pending_balls)
                client.pending_balls.clear()
                await Shop.check_and_buy(client, extra_missing=missing)
                if not client.can_run():
                    return

            channel = client.current_channel
            await client.send_command(channel, f'{client.prefix}p')
            client.cooldown_hunt = Hunt._next_cooldown(client)
            client.logger.debug(f'Sent {client.prefix}p')

            try:
                message = await client.wait_for(
                    'message',
                    check=lambda item: client.is_bot_message(item, in_channel=True) and client.is_for_me(item),
                    timeout=10,
                )
            except asyncio.TimeoutError:
                client.logger.warning('Hunt response timeout')
                return

            content_lower = (message.content or '').lower()
            description = (message.embeds[0].description if message.embeds and message.embeds[0].description else '') or ''
            footer = (message.embeds[0].footer.text if message.embeds and message.embeds[0].footer else '') or ''
            combined_lower = f'{content_lower}\n{description.lower()}\n{footer.lower()}'

            if 'captcha' in combined_lower:
                return

            if 'out of balls' in combined_lower:
                client.logger.warning('Out of balls, restocking from shop')
                await Shop.check_and_buy(client, out_of_balls=True)
                return

            if 'catch limit' in combined_lower or 'reached your daily catch' in combined_lower or 'have reached the daily' in combined_lower:
                wait = Daily.reset_time(client.reset_at)
                client.cooldown_hunt = time.time() + wait
                client.logger.warning(f'Daily catch limit reached (reset in {format_duration(wait)})')
                return

            if 'please wait' in content_lower or 'type slower' in content_lower or 'must wait' in content_lower or 'already spawned' in content_lower or 'spawned first' in content_lower:
                wait_match = re.search(r'(\d+(?:\.\d+)?)\s*s', content_lower)
                if wait_match:
                    wait_seconds = float(wait_match.group(1)) + 1.0
                elif 'spawned' in content_lower:
                    wait_seconds = 10.0
                else:
                    wait_seconds = 5.0
                client.cooldown_hunt = time.time() + wait_seconds
                client.logger.debug(f'Hunt throttled, waiting {format_duration(wait_seconds)}')
                return

            if 'found a wild' not in combined_lower or not message.embeds:
                return

            name = extract_pokemon_name(description) or extract_pokemon_name(message.content or '')
            normalized = normalize_name(name)
            rarity = parse_rarity(footer)
            override = client.pokemon_overrides.get(normalized)
            if rarity in ('shiny', 'shiny_event', 'shiny_full_odds', 'golden') and 'shiny' not in normalized and 'golden' not in normalized:
                override = None
            desired_ball = override or client.config['rarity']['hunt'].get(rarity, 'pokeball')

            chosen_ball, button, missing_desired = select_ball_button(message, desired_ball)
            extra_missing = [desired_ball] if missing_desired else []

            if button is None:
                target_name = name or 'Pokemon'
                client.logger.warning(f'No usable ball button for {target_name} ({rarity})')
                client.pending_balls.update(item for item in (extra_missing or ('pokeball',)) if item in ('pokeball', 'greatball', 'ultraball', 'diveball', 'masterball'))
                client.cooldown_hunt = max(Hunt._next_cooldown(client), time.time() + 25)
                return

            waiter = asyncio.create_task(client.wait_for(
                'raw_message_edit',
                check=lambda raw_event: raw_event.message_id == message.id and getattr(raw_event, 'message', None) is not None,
                timeout=12,
            ))
            await asyncio.sleep(random.uniform(0.4, 0.9))
            try:
                await button.click()
                client.logger.debug(f'Wild {name} ({rarity}) -> {chosen_ball}')
            except discord.HTTPException:
                waiter.cancel()
                await asyncio.gather(waiter, return_exceptions=True)
                client.logger.warning('Failed to click hunt ball button')
                return

            try:
                raw_result = await waiter
                after = raw_result.message
            except asyncio.TimeoutError:
                try:
                    after = await channel.fetch_message(message.id)
                except discord.HTTPException as error:
                    client.logger.warning(f'Failed to fetch hunt result (HTTP {error.status})')
                    return

            client.cooldown_hunt = Hunt._next_cooldown(client)

            after_description = (after.embeds[0].description if after.embeds and after.embeds[0].description else '').lower()
            if 'caught' in after_description:
                client.logger.info(f'Caught {name} ({rarity}) [{chosen_ball}]')
            elif 'broke out' in after_description:
                client.logger.info(f'{name} ({rarity}) broke out [{chosen_ball}]')
            else:
                client.logger.info(f'{name} ({rarity}) fled [{chosen_ball}]')

            await Shop.check_and_buy(client, after, extra_missing=extra_missing)
