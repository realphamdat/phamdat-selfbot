import asyncio
import collections
import random
import re
import time

import discord

from modules.utils.component import Component
from modules.utils.data_store import read_lines
from modules.utils.logger import format_duration, get_logger
from modules.bots.karuta import ocr

logger = get_logger('karuta')

CARD_EMOJIS = ('1️⃣', '2️⃣', '3️⃣', '4️⃣', '5️⃣', '6️⃣', '7️⃣', '8️⃣', '9️⃣')
GRAB_COOLDOWN = 600


class Coordinator:
    def __init__(self, clients, config):
        self.clients = clients
        self.config = config
        self.messages = read_lines('assets/messages.txt')
        self.characters = read_lines('data/bots/karuta/character.txt')
        self.series_list = read_lines('data/bots/karuta/series.txt')

        self._seen_drops = collections.deque(maxlen=300)
        self._seen_events = collections.deque(maxlen=300)
        self._expired_drops = collections.deque(maxlen=300)
        self._claiming = set()
        self._drop_lock = asyncio.Lock()
        self._pending_drop_messages = 0
        self._last_drop_user_id = None
        self._spam_task = None
        self._last_spam_user = None

    def reload_filters(self, config):
        self.config = config
        self.messages = read_lines('assets/messages.txt')
        self.characters = read_lines('data/bots/karuta/character.txt')
        self.series_list = read_lines('data/bots/karuta/series.txt')
        for client in self.clients:
            client.config = config
            client.prefix = config['prefix']

    async def on_client_ready(self, client):
        if self._spam_task is None or self._spam_task.done():
            self._spam_task = asyncio.create_task(self._loop_spam(), name='karuta_spam')

    def stop(self):
        if self._spam_task and not self._spam_task.done():
            self._spam_task.cancel()
        self._spam_task = None
        self._claiming.clear()

    def _ready_clients(self):
        return [client for client in self.clients if client.can_run()]

    def _grab_ready_clients(self):
        now = time.time()
        return [
            client
            for client in self.clients
            if client.can_run() and now >= client.grab_ready_at and client.user.id not in self._claiming
        ]

    def _next_drop_client(self):
        now = time.time()
        ready = [client for client in self.clients if client.can_run() and now >= client.drop_ready_at]
        if not ready:
            return None

        last_index = next(
            (index for index, client in enumerate(self.clients)
             if client.user and client.user.id == self._last_drop_user_id),
            -1,
        )
        if last_index < 0:
            return ready[0]

        ordered = self.clients[last_index + 1:] + self.clients[:last_index + 1]
        return next((client for client in ordered if client in ready), ready[0])

    def _can_drop(self, client):
        return (
            self.config.get('drop', {}).get('enabled')
            and not self._pending_drop_messages
            and client is self._next_drop_client()
        )

    def _watched_channels(self):
        channels = self.config.get('channel') or {}
        ids = set()
        drop_id = int(channels.get('drop') or 0)
        if drop_id > 0:
            ids.add(drop_id)
        for spam_id in channels.get('spam') or ():
            if int(spam_id) > 0:
                ids.add(int(spam_id))
        return ids

    async def _loop_spam(self):
        await asyncio.sleep(random.uniform(3, 8))
        try:
            while True:
                spam_config = self.config.get('spam') or {}
                spam_channels = [
                    int(channel_id)
                    for channel_id in (self.config.get('channel', {}).get('spam') or ())
                    if int(channel_id) > 0
                ]
                ready = self._ready_clients()

                if spam_config.get('enabled') and spam_channels and self.messages and ready:
                    candidates = [client for client in ready if client.user.id != self._last_spam_user] or ready
                    sender = random.choice(candidates)
                    channel = await sender.resolve_channel(random.choice(spam_channels))
                    if channel is not None:
                        text = random.choice(self.messages)
                        try:
                            await channel.send(text)
                            self._last_spam_user = sender.user.id
                            sender.logger.debug(f'Sent chat in #{channel}')
                        except discord.HTTPException:
                            sender.logger.warning('Failed to send chat message')
                    cooldown = spam_config.get('cooldown') or {'min': 10, 'max': 20}
                    await asyncio.sleep(random.uniform(float(cooldown['min']), float(cooldown['max'])))
                else:
                    await asyncio.sleep(random.uniform(15, 30))
        except asyncio.CancelledError:
            pass

    async def try_drop(self, client):
        if not self._can_drop(client):
            return

        drop_channel_id = int(self.config.get('channel', {}).get('drop') or 0)
        if drop_channel_id <= 0:
            return

        async with self._drop_lock:
            if not self._can_drop(client):
                return

            channel = await client.resolve_channel(drop_channel_id)
            if channel is None:
                client.logger.error(f'Drop channel {drop_channel_id} not found')
                client.drop_ready_at = time.time() + 300
                return

            if not self._can_drop(client):
                return

            cooldown = self.config.get('drop', {}).get('cooldown') or {'min': 1800, 'max': 3600}
            wait = random.uniform(float(cooldown['min']), float(cooldown['max']))
            client.drop_ready_at = time.time() + wait

            await channel.send(f'{client.prefix}d')
            self._last_drop_user_id = client.user.id
            client.logger.info(f'Sent {client.prefix}d (next in {format_duration(wait)})')
            await asyncio.sleep(random.uniform(2.0, 4.0))

    @staticmethod
    def _parse_wait_seconds(text):
        clean = (text or '').replace('`', '')
        total = 0
        for number, unit in re.findall(r'(\d+(?:\.\d+)?)\s*(hour|minute|second)', clean, re.IGNORECASE):
            value = float(number)
            unit_lower = unit.lower()
            if unit_lower.startswith('h'):
                total += value * 3600
            elif unit_lower.startswith('m'):
                total += value * 60
            else:
                total += value
        return int(total)

    async def handle_karuta_edit(self, message):
        if 'this drop has expired' in (message.content or '').lower():
            if message.id not in self._expired_drops:
                self._expired_drops.append(message.id)

    async def handle_karuta_message(self, receiver, message):
        content = message.content or ''
        lower = content.lower()

        if 'took the' in lower:
            if message.id in self._seen_events:
                return
            self._seen_events.append(message.id)
            winner_match = re.search(r'<@!?(\d+)>\s+(?:fought off .*? and )?took the\b', content, re.IGNORECASE)
            if winner_match:
                winner_id = int(winner_match.group(1))
                for client in self.clients:
                    if client.user and client.user.id == winner_id:
                        client.grab_ready_at = time.time() + GRAB_COOLDOWN
                        card_match = re.search(r'took the \*\*(.+?)\*\* card', content, re.IGNORECASE)
                        card_label = card_match.group(1) if card_match else 'card'
                        client.logger.info(f'Grabbed {card_label} (cooldown 10m)')
                        break
            return

        if 'must wait' in lower and ('before grabbing' in lower or 'before dropping' in lower):
            if message.id in self._seen_events:
                return
            self._seen_events.append(message.id)
            user_match = re.search(r'<@!?(\d+)>', content)
            if user_match:
                user_id = int(user_match.group(1))
                wait = Coordinator._parse_wait_seconds(content) or 60
                for client in self.clients:
                    if client.user and client.user.id == user_id:
                        if 'before grabbing' in lower:
                            client.grab_ready_at = time.time() + wait
                            client.logger.warning(f'Grab on cooldown ({format_duration(wait)})')
                        else:
                            client.drop_ready_at = time.time() + wait
                            client.logger.warning(f'Drop on cooldown ({format_duration(wait)})')
                        break
            return

        if 'this drop has expired' in lower or not message.attachments:
            return

        watched = self._watched_channels()
        if watched and message.channel.id not in watched:
            return

        player_drop = re.search(r'<@!?(\d+)>\s+is dropping\s+(\d+)\s+cards', content, re.IGNORECASE)
        server_drop = re.search(r'dropping\s+(\d+)\s+cards\s+since this server is currently active', content, re.IGNORECASE)
        if not player_drop and not server_drop:
            return

        if message.id in self._seen_drops:
            return
        self._seen_drops.append(message.id)

        our_by_id = {client.user.id: client for client in self.clients if client.user is not None}
        dropper = None
        if player_drop:
            dropper_id = int(player_drop.group(1))
            if dropper_id not in our_by_id:
                return
            dropper = our_by_id[dropper_id]
            card_count = int(player_drop.group(2))
        else:
            card_count = int(server_drop.group(1))

        if not self._ready_clients():
            return

        self._pending_drop_messages += 1
        asyncio.create_task(self._process_drop(message, dropper, card_count))

    async def _process_drop(self, message, dropper, card_count):
        try:
            async with self._drop_lock:
                await self._process_drop_locked(message, dropper, card_count)
        finally:
            self._pending_drop_messages -= 1

    async def _process_drop_locked(self, message, dropper, card_count):
        try:
            cards = await ocr.fetch_and_parse(message.attachments[0].url, card_count=card_count)
        except Exception:
            logger.exception('Drop OCR failed')
            return

        if not cards or message.id in self._expired_drops:
            return

        summary = ', '.join(f"#{card['index'] + 1} {card['name']} [{card['series']}] (#{card['print']})" for card in cards)
        selected = ocr.select_cards(cards, self.config.get('filter') or {}, self.characters, self.series_list)
        if not selected:
            logger.debug(f'Drop skipped: {summary}')
            return

        logger.info(f'Drop matched: {summary}')
        ready = self._grab_ready_clients()
        if not ready:
            logger.warning('Matching card(s) found, all accounts on grab cooldown')
            return

        ordered_accounts = []
        if dropper is not None and dropper in ready:
            ordered_accounts.append(dropper)
        others = [client for client in ready if client is not dropper]
        random.shuffle(others)
        others.sort(key=lambda client: client.grab_ready_at)
        ordered_accounts.extend(others)

        assignments = list(zip(selected, ordered_accounts))
        for _, account in assignments:
            self._claiming.add(account.user.id)

        try:
            tasks = [
                self._grab_card(account, message.channel.id, message.id, card, is_own=(account is dropper), order=order)
                for order, (card, account) in enumerate(assignments)
            ]
            await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            await asyncio.sleep(4)
            for _, account in assignments:
                self._claiming.discard(account.user.id)

    async def _grab_card(self, client, channel_id, message_id, card, is_own=False, order=0):
        if not client.can_run() or message_id in self._expired_drops:
            return

        if not is_own:
            await asyncio.sleep(random.uniform(0.8, 1.6) + order * 0.4)
        else:
            await asyncio.sleep(random.uniform(0.3, 0.7))

        if message_id in self._expired_drops:
            return

        channel = await client.resolve_channel(channel_id)
        if channel is None:
            return

        index = card['index']
        emoji = CARD_EMOJIS[index] if index < len(CARD_EMOJIS) else None
        clean_emoji = emoji.replace('\ufe0f', '') if emoji else ''

        try:
            target = await channel.fetch_message(message_id)
        except discord.HTTPException:
            return

        buttons = [button for button in Component.buttons(target) if not button.disabled]
        if buttons:
            selected_button = next(
                (button for button in buttons if clean_emoji and clean_emoji in str(button.emoji or '').replace('\ufe0f', '')),
                None,
            )
            if selected_button is None and index < len(buttons):
                selected_button = buttons[index]
            if selected_button is not None:
                try:
                    await selected_button.click()
                    client.logger.debug(f"Attempting grab #{index + 1}: {card['name']} (#{card['print']})")
                except discord.HTTPException:
                    client.logger.warning('Failed to click card button')
                return

        if not emoji:
            return

        matched_reaction = None
        for _ in range(12):
            if message_id in self._expired_drops:
                return
            matched_reaction = next(
                (reaction for reaction in target.reactions if str(reaction.emoji).replace('\ufe0f', '') == clean_emoji),
                None,
            )
            if matched_reaction is not None:
                break
            await asyncio.sleep(0.5)
            try:
                target = await channel.fetch_message(message_id)
            except discord.HTTPException:
                return

        reaction_emoji = matched_reaction.emoji if matched_reaction is not None else emoji
        try:
            await target.add_reaction(reaction_emoji)
            client.logger.debug(f"Attempting grab #{index + 1}: {card['name']} (#{card['print']})")
        except discord.HTTPException:
            client.logger.warning('Failed to react to card drop')
