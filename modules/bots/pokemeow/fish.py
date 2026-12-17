import asyncio
import random
import re
import threading
import time

import discord

from modules.bots.pokemeow.shop import Shop, extract_pokemon_name, normalize_name, parse_rarity, select_ball_button
from modules.utils.component import Component
from modules.utils.data_store import read_json
from modules.utils.logger import format_duration

_fishes = None
_fish_lock = threading.Lock()


def _load_fishes():
    global _fishes
    with _fish_lock:
        if _fishes is None:
            _fishes = read_json('assets/pokemeow/fishes.json', {}) or {}
        return _fishes


class Fish:
    @staticmethod
    def _next_cooldown(client):
        cooldown = client.config['fish']['cooldown']
        return time.time() + random.uniform(float(cooldown['min']), float(cooldown['max']))

    @staticmethod
    def _message_text(message):
        parts = [message.content or '']
        for embed in message.embeds:
            if embed.title:
                parts.append(embed.title)
            if embed.description:
                parts.append(embed.description)
            if embed.footer and embed.footer.text:
                parts.append(embed.footer.text)
        return '\n'.join(parts)

    @staticmethod
    async def _handle_early_stop(client, lower, nibble_phrase):
        if 'captcha' in lower:
            return True
        if 'you do not have a fishing rod' in lower:
            client.fish_disabled = True
            client.logger.warning('No fishing rod, fishing disabled')
            return True
        if 'out of balls' in lower:
            client.logger.warning('Out of balls, restocking from shop')
            await Shop.check_and_buy(client, out_of_balls=True)
            return True
        if nibble_phrase in lower or 'got away' in lower:
            client.cooldown_fish = Fish._next_cooldown(client)
            client.logger.info('Fished: no nibble')
            return True
        return False

    @staticmethod
    async def run(client):
        if not client.can_run() or client.fish_disabled or time.time() < client.cooldown_fish:
            return
        if not client.current_channel:
            return

        fishes = _load_fishes()

        async with client._action_lock:
            if not client.can_run() or client.fish_disabled or time.time() < client.cooldown_fish or not client.current_channel:
                return

            if client.pending_balls:
                missing = list(client.pending_balls)
                client.pending_balls.clear()
                await Shop.check_and_buy(client, extra_missing=missing)
                if not client.can_run():
                    return

            channel = client.current_channel
            await client.send_command(channel, f'{client.prefix}f')
            client.cooldown_fish = Fish._next_cooldown(client)
            client.logger.debug(f'Sent {client.prefix}f')

            try:
                message = await client.wait_for(
                    'message',
                    check=lambda item: client.is_bot_message(item, in_channel=True) and client.is_for_me(item),
                    timeout=10,
                )
            except asyncio.TimeoutError:
                client.logger.warning('Fish cast timeout')
                return

            lower = Fish._message_text(message).lower()
            if 'please wait' in lower or 'type slower' in lower or 'must wait' in lower:
                wait_match = re.search(r'(\d+(?:\.\d+)?)\s*s', lower)
                wait_seconds = float(wait_match.group(1)) + 1.0 if wait_match else 5.0
                client.cooldown_fish = time.time() + wait_seconds
                client.logger.debug(f'Fish throttled, waiting {format_duration(wait_seconds)}')
                return
            if await Fish._handle_early_stop(client, lower, 'not even a nibble'):
                return

            if 'bite' not in lower and 'click the' not in lower and not list(Component.buttons(message)):
                try:
                    raw_bite = await client.wait_for(
                        'raw_message_edit',
                        check=lambda raw_event: (
                            raw_event.message_id == message.id
                            and getattr(raw_event, 'message', None) is not None
                            and any(
                                keyword in Fish._message_text(raw_event.message).lower()
                                for keyword in ('bite', 'nibble', 'got away', 'click the', 'captcha', 'out of balls', 'fishing rod')
                            )
                        ),
                        timeout=20,
                    )
                    message = raw_bite.message
                    lower = Fish._message_text(message).lower()
                except asyncio.TimeoutError:
                    client.logger.warning('Fish bite timeout')
                    return

            if await Fish._handle_early_stop(client, lower, 'nibble'):
                return

            pull_button = next((button for button in Component.buttons(message) if not button.disabled), None)
            if pull_button is None:
                client.logger.warning('Fish pull button not found')
                return

            spawn_waiter = asyncio.create_task(client.wait_for(
                'raw_message_edit',
                check=lambda raw_event: (
                    raw_event.message_id == message.id
                    and getattr(raw_event, 'message', None) is not None
                    and any(
                        keyword in Fish._message_text(raw_event.message).lower()
                        for keyword in ('fished', 'found a wild', 'got away', 'captcha', 'out of balls')
                    )
                ),
                timeout=15,
            ))
            await asyncio.sleep(random.uniform(0.3, 0.7))
            try:
                await pull_button.click()
            except discord.HTTPException:
                spawn_waiter.cancel()
                await asyncio.gather(spawn_waiter, return_exceptions=True)
                client.logger.warning('Failed to click fish pull button')
                return

            try:
                raw_spawn = await spawn_waiter
                spawn_message = raw_spawn.message
            except asyncio.TimeoutError:
                client.logger.warning('Fish spawn edit timeout')
                return

            spawn_text = Fish._message_text(spawn_message)
            spawn_lower = spawn_text.lower()
            if 'captcha' in spawn_lower:
                return
            if 'out of balls' in spawn_lower:
                client.logger.warning('Out of balls, restocking from shop')
                await Shop.check_and_buy(client, out_of_balls=True)
                return
            if 'got away' in spawn_lower:
                client.cooldown_fish = Fish._next_cooldown(client)
                client.logger.info('Fished: got away')
                return
            if not spawn_message.embeds:
                return

            description = spawn_message.embeds[0].description or ''
            footer = (spawn_message.embeds[0].footer.text if spawn_message.embeds[0].footer else '') or ''
            name = extract_pokemon_name(description)
            normalized = normalize_name(name)

            is_golden = 'golden' in normalized or 'golden' in description.lower()
            is_shiny = 'shiny' in normalized or 'shiny' in description.lower()
            override = client.pokemon_overrides.get(normalized)
            if (is_golden or is_shiny) and 'golden' not in normalized and 'shiny' not in normalized:
                override = None

            if override:
                rarity = 'custom'
                desired_ball = override
            else:
                footer_rarity = parse_rarity(footer)
                if is_golden or footer_rarity == 'golden':
                    rarity = 'golden'
                elif footer_rarity in ('shiny_full_odds', 'shiny_event', 'shiny'):
                    rarity = footer_rarity
                elif is_shiny:
                    rarity = 'shiny'
                else:
                    rarity = fishes.get(normalized) or footer_rarity
                desired_ball = client.config['rarity']['fish'].get(rarity, 'pokeball')

            chosen_ball, ball_button, missing_desired = select_ball_button(spawn_message, desired_ball)
            extra_missing = [desired_ball] if missing_desired else []

            if ball_button is None:
                target_name = name or 'Pokemon'
                client.logger.warning(f'No usable ball button for fish {target_name} ({rarity})')
                client.pending_balls.update(item for item in (extra_missing or ('pokeball',)) if item in ('pokeball', 'greatball', 'ultraball', 'diveball', 'masterball'))
                client.cooldown_fish = max(Fish._next_cooldown(client), time.time() + 25)
                return

            result_waiter = asyncio.create_task(client.wait_for(
                'raw_message_edit',
                check=lambda raw_event: raw_event.message_id == spawn_message.id and getattr(raw_event, 'message', None) is not None,
                timeout=12,
            ))
            await asyncio.sleep(random.uniform(0.4, 0.9))
            try:
                await ball_button.click()
                client.logger.debug(f'Fished {name} ({rarity}) -> {chosen_ball}')
            except discord.HTTPException:
                result_waiter.cancel()
                await asyncio.gather(result_waiter, return_exceptions=True)
                client.logger.warning('Failed to click fish ball button')
                return

            try:
                raw_result = await result_waiter
                after = raw_result.message
            except asyncio.TimeoutError:
                try:
                    after = await channel.fetch_message(spawn_message.id)
                except discord.HTTPException as error:
                    client.logger.warning(f'Failed to fetch fish result (HTTP {error.status})')
                    return

            client.cooldown_fish = Fish._next_cooldown(client)

            after_description = (after.embeds[0].description if after.embeds and after.embeds[0].description else '').lower()
            if 'caught' in after_description:
                client.logger.info(f'Fished: caught {name} ({rarity}) [{chosen_ball}]')
            elif 'broke out' in after_description:
                client.logger.info(f'Fished: {name} ({rarity}) broke out [{chosen_ball}]')
            else:
                client.logger.info(f'Fished: {name} ({rarity}) fled [{chosen_ball}]')

            await Shop.check_and_buy(client, after, extra_missing=extra_missing)
