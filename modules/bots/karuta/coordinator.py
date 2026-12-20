import asyncio
import collections
import random
import re
import time

import aiohttp
import discord

from modules.bots.karuta import analyzer, ocr
from modules.utils import http
from modules.utils.component import Component
from modules.utils.data_store import read_lines
from modules.utils.logger import format_duration, get_logger

logger = get_logger('karuta')

CARD_EMOJIS = ('1️⃣', '2️⃣', '3️⃣', '4️⃣', '5️⃣', '6️⃣', '7️⃣', '8️⃣', '9️⃣', '🔟')
CARD_SLOT_CLEAN_EMOJIS = frozenset(emoji.replace('\ufe0f', '') for emoji in CARD_EMOJIS)
CARD_SLOT_NAME_PATTERN = re.compile(r'^(?:no_|num_|number_|k_)?(?:[1-9]|10)$', re.IGNORECASE)

GRAB_COOLDOWN = 600
DAILY_COOLDOWN = 86400
LOOKUP_COOLDOWN = 11
LOOKUP_CACHE_TTL = 7200
DROP_GRAB_CUTOFF = 50
DROP_MIN_LOOKUP_TIME_LEFT = 1
DROP_BUTTON_READY_WAIT = 2.0
DROP_REACTION_READY_WAIT = 5.0
ANALYSIS_TIMEOUT = 12
ANALYSIS_SETTLE_DELAY = 0.8
ANALYSIS_MERGE_GRACE = 0.25
COMMAND_TIMEOUT = 10
REMINDER_KEYS = ('Daily', 'Drop', 'Grab')


class Coordinator:
    def __init__(self, clients, config):
        self.clients = clients
        self.config = config
        self.channel_ids = Coordinator._parse_channel_ids(config)
        self.channel_set = frozenset(self.channel_ids)
        self.card_rules = ocr.parse_card_rules(read_lines('data/bots/karuta/cards.txt'))

        self._seen_drops = collections.deque(maxlen=300)
        self._seen_events = collections.deque(maxlen=300)
        self._seen_analysis = collections.deque(maxlen=300)
        self._claimed_event_items = collections.deque(maxlen=300)
        self._expired_drops = collections.deque(maxlen=300)
        self._active_drops = collections.OrderedDict()
        self._karuta_reactions = collections.OrderedDict()
        self._reaction_events = {}
        self._component_events = {}
        self._analysis_cards = collections.OrderedDict()
        self._analysis_events = {}
        self._reply_to_drop = collections.OrderedDict()
        self._claiming = set()
        self._lookup_cache = {}
        self._command_locks = collections.defaultdict(asyncio.Lock)
        self._drop_locks = collections.defaultdict(asyncio.Lock)
        self._schedule_drop_lock = asyncio.Lock()
        self._pending_drops = collections.Counter()
        self._last_channel_id = None
        self._last_drop_user_id = None
        self._last_event_user_id = None

    @staticmethod
    def _parse_channel_ids(config):
        raw = (config or {}).get('channel')
        items = [raw] if isinstance(raw, (int, str)) else (raw if isinstance(raw, list) else ())
        result = []
        for item in items:
            try:
                channel_id = int(item)
            except (TypeError, ValueError):
                continue
            if channel_id > 0 and channel_id not in result:
                result.append(channel_id)
        return tuple(result)

    def reload_filters(self, config):
        self.config = config
        self.channel_ids = Coordinator._parse_channel_ids(config)
        self.channel_set = frozenset(self.channel_ids)
        self.card_rules = ocr.parse_card_rules(read_lines('data/bots/karuta/cards.txt'))
        for client in self.clients:
            client.config = config
            client.prefix = config['prefix']
            client.reset_channel_cache()

    def stop(self):
        self._claiming.clear()
        self._active_drops.clear()
        self._karuta_reactions.clear()
        self._analysis_cards.clear()
        self._reply_to_drop.clear()
        self._pending_drops.clear()
        for event_map in (self._reaction_events, self._component_events):
            for waiters in list(event_map.values()):
                for event in list(waiters):
                    event.set()
        for event in list(self._analysis_events.values()):
            event.set()

    def _rotated_channel_ids(self):
        if len(self.channel_ids) <= 1 or self._last_channel_id not in self.channel_ids:
            return self.channel_ids
        index = self.channel_ids.index(self._last_channel_id)
        return self.channel_ids[index + 1:] + self.channel_ids[:index + 1]

    async def _pick_command_channel(self, client, avoid_busy=False):
        if not self.channel_ids:
            return None
        ordered = self._rotated_channel_ids()
        if avoid_busy:
            ordered = tuple(channel_id for channel_id in ordered if not self._pending_drops[channel_id])
        for channel_id in ordered:
            if channel_id in client._unwritable_channels:
                continue
            channel = await client.resolve_channel(channel_id)
            if channel is not None:
                self._last_channel_id = channel_id
                return channel
        return None

    def _ready_clients(self):
        return [client for client in self.clients if client.can_run()]

    def _is_grab_ready(self, client, now=None):
        current = time.time() if now is None else now
        return (
            self.config.get('grab')
            and client.can_run()
            and client.user is not None
            and current >= client.cooldown_grab
            and client.user.id not in self._claiming
        )

    def _grab_ready_clients(self):
        now = time.time()
        return [client for client in self.clients if self._is_grab_ready(client, now)]

    def _next_round_robin_client(self, pool, last_user_id):
        if not pool:
            return None
        last_index = next(
            (index for index, client in enumerate(self.clients)
             if client.user and client.user.id == last_user_id),
            -1,
        )
        if last_index < 0:
            return pool[0]
        ordered = self.clients[last_index + 1:] + self.clients[:last_index + 1]
        return next((client for client in ordered if client in pool), pool[0])

    def _next_drop_client(self):
        now = time.time()
        grab_enabled = bool(self.config.get('grab'))
        ready = [
            client
            for client in self.clients
            if client.can_run()
            and now >= client.cooldown_drop
            and (not grab_enabled or now >= client.cooldown_grab)
        ]
        return self._next_round_robin_client(ready, self._last_drop_user_id)

    async def _pick_event_client(self, dropper, channel_id):
        if dropper is not None and dropper.can_run():
            if await dropper.resolve_channel(channel_id) is not None:
                return dropper
        accessible = [
            client for client in self._ready_clients()
            if await client.resolve_channel(channel_id) is not None
        ]
        client = self._next_round_robin_client(accessible, self._last_event_user_id)
        if client is not None and client.user is not None:
            self._last_event_user_id = client.user.id
        return client

    def _uses_bot_filter(self):
        return bool((self.config.get('filter') or {}).get('bot', False))

    def _can_drop(self, client):
        if not self.channel_ids or not self.config.get('drop', {}).get('enabled'):
            return False
        ocr_required = bool(self.config.get('grab') and not self._uses_bot_filter())
        if ocr_required and not ocr.is_ready() and not ocr.is_failed():
            return False
        if all(self._pending_drops[channel_id] > 0 for channel_id in self.channel_ids):
            return False
        return client is self._next_drop_client()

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

    @staticmethod
    def _message_text(message):
        parts = [message.content or '']
        for embed in getattr(message, 'embeds', None) or ():
            if embed.title:
                parts.append(embed.title)
            if embed.description:
                parts.append(embed.description)
            for field in getattr(embed, 'fields', None) or ():
                if field.name:
                    parts.append(field.name)
                if field.value:
                    parts.append(field.value)
            if embed.footer and embed.footer.text:
                parts.append(embed.footer.text)
        component_text = Component.text(message)
        if component_text:
            parts.append(component_text)
        return '\n'.join(part for part in parts if part)

    @staticmethod
    def _matches_sent(message, sent_id):
        reference = getattr(message, 'reference', None)
        if reference is None or getattr(reference, 'message_id', None) is None:
            return True
        return reference.message_id == sent_id

    @staticmethod
    def _emoji_key(emoji):
        emoji_id = getattr(emoji, 'id', None)
        emoji_name = getattr(emoji, 'name', None)
        if emoji_id:
            return f"{emoji_name or ''}:{emoji_id}"
        return (emoji_name or str(emoji or '')).replace('\ufe0f', '').strip()

    @staticmethod
    def _is_card_slot_emoji(emoji):
        if emoji is None:
            return False
        name = (getattr(emoji, 'name', None) or str(emoji)).replace('\ufe0f', '').strip()
        if not name:
            return False
        if name in CARD_SLOT_CLEAN_EMOJIS:
            return True
        return bool(CARD_SLOT_NAME_PATTERN.fullmatch(name))

    @staticmethod
    def _is_card_slot_button(button):
        if getattr(button, 'emoji', None) is not None and Coordinator._is_card_slot_emoji(button.emoji):
            return True
        label = (getattr(button, 'label', None) or '').strip()
        return label.isdigit() and 1 <= int(label) <= 10

    @staticmethod
    def _is_quiz_button(button):
        label = (getattr(button, 'label', None) or '').strip().lower()
        emoji = str(getattr(button, 'emoji', None) or '')
        return 'quiz' in label or '🧠' in emoji

    @staticmethod
    def _find_quiz_buttons(buttons):
        exact = [
            button for button in buttons
            if 'quiz' in (getattr(button, 'label', None) or '').lower()
            and '🧠' in str(getattr(button, 'emoji', None) or '')
        ]
        if exact:
            return exact
        return [button for button in buttons if Coordinator._is_quiz_button(button)]

    @staticmethod
    def _is_daily_claimed_text(text):
        lower = (text or '').lower()
        return 'already' in lower or 'must wait' in lower

    @staticmethod
    def _is_daily_quiz_message(message):
        if not message:
            return False
        lower = Coordinator._message_text(message).lower()
        return 'daily quiz' in lower or 'answer the following quiz' in lower

    async def sync_reminders(self, client):
        if not self.channel_ids or not client.can_run():
            return
        channel = await self._pick_command_channel(client)
        if channel is None:
            return

        async with self._command_locks[channel.id]:
            if not client.can_run():
                return
            try:
                sent = await channel.send(f'{client.prefix}reminders')
                client.logger.debug(f'Sent {client.prefix}reminders')
            except discord.HTTPException as error:
                if error.status in (403, 404):
                    client._unwritable_channels.add(channel.id)
                client.logger.warning(f'Failed to send reminders (HTTP {error.status})')
                return

            def check(message):
                if message.channel.id != channel.id or message.author.id != client.BOT_ID:
                    return False
                if message.attachments or not message.embeds or not Coordinator._matches_sent(message, sent.id):
                    return False
                body = Coordinator._message_text(message).lower()
                return any(key.lower() in body for key in REMINDER_KEYS)

            try:
                response = await client.wait_for('message', check=check, timeout=COMMAND_TIMEOUT)
            except asyncio.TimeoutError:
                client.logger.warning('Reminders response timeout')
                return

            text = Coordinator._message_text(response).replace('**', '').replace('`', '')
            now = time.time()
            parsed = {}
            for key in REMINDER_KEYS:
                pattern = rf'{key}\s+(?:is\s+)?(ready|in\s+(?:[\d.]+\s*(?:hour|minute|second)s?\s*)+)'
                match = re.search(pattern, text, re.IGNORECASE)
                if not match:
                    continue
                if 'ready' in match.group(1).lower():
                    parsed[key] = 0
                else:
                    parsed[key] = Coordinator._parse_wait_seconds(match.group(0))

            if 'Daily' in parsed:
                client.cooldown_daily = now + parsed['Daily'] if parsed['Daily'] > 0 else 0.0
            if 'Drop' in parsed:
                client.cooldown_drop = now + parsed['Drop'] if parsed['Drop'] > 0 else 0.0
            if 'Grab' in parsed:
                client.cooldown_grab = now + parsed['Grab'] if parsed['Grab'] > 0 else 0.0

            summary = ', '.join(
                f"{key.lower()}={'ready' if value == 0 else format_duration(value)}"
                for key, value in parsed.items()
            )
            if summary:
                client.logger.debug(f'Reminders synced ({summary})')

    async def try_daily(self, client):
        if not self.channel_ids or not client.can_run() or not self.config.get('daily') or time.time() < client.cooldown_daily:
            return
        channel = await self._pick_command_channel(client)
        if channel is None:
            client.cooldown_daily = time.time() + 300
            return

        async with self._command_locks[channel.id]:
            if not client.can_run() or not self.config.get('daily') or time.time() < client.cooldown_daily:
                return
            try:
                sent = await channel.send(f'{client.prefix}daily')
                client.logger.debug(f'Sent {client.prefix}daily')
            except discord.HTTPException as error:
                if error.status in (403, 404):
                    client._unwritable_channels.add(channel.id)
                client.logger.warning(f'Failed to send daily (HTTP {error.status})')
                client.cooldown_daily = time.time() + 300
                return

            def check(message):
                if message.channel.id != channel.id or message.author.id != client.BOT_ID:
                    return False
                if message.attachments or not Coordinator._matches_sent(message, sent.id):
                    return False
                body = Coordinator._message_text(message)
                return bool(message.components) or Coordinator._is_daily_claimed_text(body)

            try:
                response = await client.wait_for('message', check=check, timeout=COMMAND_TIMEOUT)
            except asyncio.TimeoutError:
                client.cooldown_daily = time.time() + 1800
                client.logger.warning('Daily response timeout, retry in 30m')
                return

            body = Coordinator._message_text(response)
            if Coordinator._is_daily_claimed_text(body):
                wait = Coordinator._parse_wait_seconds(body) or DAILY_COOLDOWN
                client.cooldown_daily = time.time() + wait + 5
                client.logger.info(f'Daily already claimed (next in {format_duration(wait)})')
                return

            all_buttons = list(Component.buttons(response))
            if Coordinator._is_daily_quiz_message(response):
                quiz_message = response
            else:
                quiz_buttons = Coordinator._find_quiz_buttons(all_buttons)
                if quiz_buttons and all(button.disabled for button in quiz_buttons):
                    wait = Coordinator._parse_wait_seconds(body) or DAILY_COOLDOWN
                    client.cooldown_daily = time.time() + wait + 5
                    client.logger.info(f'Daily already claimed (next in {format_duration(wait)})')
                    return

                quiz_button = next((button for button in quiz_buttons if not button.disabled), None)
                if quiz_button is None:
                    client.cooldown_daily = time.time() + 1800
                    client.logger.warning('Daily quiz button missing, retry in 30m')
                    return

                await asyncio.sleep(random.uniform(0.4, 0.8))
                waiter = asyncio.create_task(client.wait_for(
                    'raw_message_edit',
                    check=lambda raw: (
                        raw.message_id == response.id
                        and getattr(raw, 'message', None) is not None
                        and (
                            Coordinator._is_daily_quiz_message(raw.message)
                            or Coordinator._is_daily_claimed_text(Coordinator._message_text(raw.message))
                        )
                    ),
                    timeout=COMMAND_TIMEOUT,
                ))
                try:
                    await quiz_button.click()
                except discord.HTTPException as error:
                    waiter.cancel()
                    await asyncio.gather(waiter, return_exceptions=True)
                    client.cooldown_daily = time.time() + 1800
                    client.logger.warning(f'Failed to click daily quiz button (HTTP {error.status})')
                    return

                try:
                    quiz_message = (await waiter).message
                except asyncio.TimeoutError:
                    try:
                        fetched = await channel.fetch_message(response.id)
                    except discord.HTTPException:
                        fetched = None
                    quiz_message = fetched if (
                        fetched and (
                            Coordinator._is_daily_quiz_message(fetched)
                            or Coordinator._is_daily_claimed_text(Coordinator._message_text(fetched))
                        )
                    ) else None

            if quiz_message is not None:
                quiz_body = Coordinator._message_text(quiz_message)
                if Coordinator._is_daily_claimed_text(quiz_body):
                    wait = Coordinator._parse_wait_seconds(quiz_body) or DAILY_COOLDOWN
                    client.cooldown_daily = time.time() + wait + 5
                    client.logger.info(f'Daily already claimed (next in {format_duration(wait)})')
                    return

            answer_buttons = [
                button for button in Component.buttons(quiz_message)
                if not button.disabled and not Coordinator._is_quiz_button(button)
            ] if quiz_message else []
            if not answer_buttons:
                client.cooldown_daily = time.time() + 1800
                client.logger.warning('Daily answer options timed out, retry in 30m')
                return

            await asyncio.sleep(random.uniform(0.5, 0.9))
            try:
                await answer_buttons[0].click()
            except discord.HTTPException as error:
                client.cooldown_daily = time.time() + 1800
                client.logger.warning(f'Failed to submit daily answer (HTTP {error.status})')
                return

            client.cooldown_daily = time.time() + DAILY_COOLDOWN
            client.logger.info('Claimed daily (next in 24h)')

    async def try_drop(self, client):
        if not self._can_drop(client):
            return

        async with self._schedule_drop_lock:
            if not self._can_drop(client):
                return

            channel = await self._pick_command_channel(client, avoid_busy=True)
            if channel is None:
                if await self._pick_command_channel(client, avoid_busy=False) is None:
                    client.logger.error('No accessible drop channel found')
                    client.cooldown_drop = time.time() + 300
                return

            cooldown = self.config.get('drop', {}).get('cooldown') or {'min': 1800, 'max': 3600}
            wait = random.uniform(float(cooldown['min']), float(cooldown['max']))
            client.cooldown_drop = time.time() + wait

            async with self._command_locks[channel.id]:
                try:
                    await channel.send(f'{client.prefix}d')
                except discord.HTTPException as error:
                    if error.status in (403, 404):
                        client._unwritable_channels.add(channel.id)
                    client.cooldown_drop = time.time() + 60
                    client.logger.warning(f'Failed to send drop command (HTTP {error.status})')
                    return
                self._last_drop_user_id = client.user.id
                client.logger.debug(f'Sent {client.prefix}d in {channel.id} (next in {format_duration(wait)})')

            await asyncio.sleep(random.uniform(2.0, 4.0))

    def _register_active_drop(self, message, dropper, card_count):
        self._active_drops[message.id] = {
            'channel_id': message.channel.id,
            'dropper': dropper,
            'card_count': card_count,
            'created_at': time.monotonic(),
        }
        while len(self._active_drops) > 100:
            self._active_drops.popitem(last=False)

        if self.config.get('event') and message.components:
            self._schedule_event_buttons(message)

    def _schedule_event_buttons(self, message):
        if not self.config.get('event') or message.id in self._expired_drops or message.id not in self._active_drops:
            return
        for button in Component.buttons(message):
            if button.disabled or Coordinator._is_card_slot_button(button):
                continue
            button_key = getattr(button, 'custom_id', None) or Coordinator._emoji_key(button.emoji or button.label or 'event')
            claim_key = (message.id, f'button:{button_key}')
            if claim_key in self._claimed_event_items:
                continue
            self._claimed_event_items.append(claim_key)
            label = str(button.emoji or button.label or 'item').strip()
            asyncio.create_task(self._grab_event_button(message.id, message.channel.id, button_key, label))

    async def handle_karuta_reaction(self, payload):
        if payload.channel_id not in self.channel_set:
            return

        emoji_key = Coordinator._emoji_key(payload.emoji)
        if not emoji_key:
            return

        reactions = self._karuta_reactions.setdefault(payload.message_id, {})
        if emoji_key in reactions:
            return
        reactions[emoji_key] = payload.emoji
        while len(self._karuta_reactions) > 100:
            self._karuta_reactions.popitem(last=False)

        for event in tuple(self._reaction_events.get(payload.message_id, ())):
            event.set()

        if not self.config.get('event') or Coordinator._is_card_slot_emoji(payload.emoji):
            return
        if payload.message_id in self._expired_drops:
            return

        asyncio.create_task(
            self._grab_event_reaction(payload.message_id, payload.channel_id, payload.emoji, emoji_key)
        )

    async def _grab_event_reaction(self, message_id, channel_id, emoji, emoji_key):
        drop = self._active_drops.get(message_id)
        if drop is None:
            await asyncio.sleep(0.3)
            drop = self._active_drops.get(message_id)
        if drop is None or message_id in self._expired_drops or not self.config.get('event'):
            return
        if (time.monotonic() - drop['created_at']) >= DROP_GRAB_CUTOFF:
            return

        claim_key = (message_id, emoji_key)
        if claim_key in self._claimed_event_items:
            return
        self._claimed_event_items.append(claim_key)

        client = await self._pick_event_client(drop['dropper'], channel_id)
        if client is None:
            return

        await asyncio.sleep(random.uniform(0.35, 0.75))
        if not client.can_run() or message_id in self._expired_drops:
            return

        channel = await client.resolve_channel(channel_id)
        if channel is None:
            return

        try:
            await channel.get_partial_message(message_id).add_reaction(emoji)
            client.logger.info(f'Grabbed event item {emoji}')
        except discord.HTTPException as error:
            client.logger.warning(f'Failed to grab event item (HTTP {error.status})')

    async def _grab_event_button(self, message_id, channel_id, button_key, label):
        drop = self._active_drops.get(message_id)
        if drop is None or message_id in self._expired_drops or not self.config.get('event'):
            return

        client = await self._pick_event_client(drop['dropper'], channel_id)
        if client is None:
            return

        min_ready_at = drop['created_at'] + random.uniform(0.85, 1.25)
        wait = max(random.uniform(0.25, 0.55), min_ready_at - time.monotonic())
        await asyncio.sleep(wait)
        if not client.can_run() or message_id in self._expired_drops:
            return

        channel = await client.resolve_channel(channel_id)
        if channel is None:
            return

        try:
            target = await channel.fetch_message(message_id)
        except discord.HTTPException:
            return

        event_button = next(
            (
                button for button in Component.buttons(target)
                if not button.disabled
                and not Coordinator._is_card_slot_button(button)
                and (
                    getattr(button, 'custom_id', None) == button_key
                    or Coordinator._emoji_key(button.emoji or button.label or 'event') == button_key
                )
            ),
            None,
        )
        if event_button is None:
            return

        try:
            await event_button.click()
            client.logger.info(f'Grabbed event item {label}')
        except discord.HTTPException as error:
            client.logger.warning(f'Failed to click event item button (HTTP {error.status})')

    async def handle_karuta_edit(self, message):
        if message.channel.id not in self.channel_set:
            return
        if 'this drop has expired' in (message.content or '').lower():
            if message.id not in self._expired_drops:
                self._expired_drops.append(message.id)
            self._active_drops.pop(message.id, None)
            analysis_event = self._analysis_events.get(message.id)
            if analysis_event is not None:
                analysis_event.set()
            for event_map in (self._reaction_events, self._component_events):
                for event in tuple(event_map.get(message.id, ())):
                    event.set()
            return

        if message.id in self._active_drops and message.components:
            for event in tuple(self._component_events.get(message.id, ())):
                event.set()
            if self.config.get('event'):
                self._schedule_event_buttons(message)

    async def handle_analyzer_message(self, message):
        if not self.config.get('grab') or not self._uses_bot_filter() or message.channel.id not in self.channel_set:
            return

        reference = getattr(message, 'reference', None)
        drop_id = getattr(reference, 'message_id', None) or self._reply_to_drop.get(message.id)
        if not drop_id:
            return

        self._reply_to_drop[message.id] = drop_id
        while len(self._reply_to_drop) > 200:
            self._reply_to_drop.popitem(last=False)

        text = Coordinator._message_text(message)
        if not text:
            return
        dedup_key = (message.id, text)
        if dedup_key in self._seen_analysis:
            return
        self._seen_analysis.append(dedup_key)

        author_id = getattr(getattr(message, 'author', None), 'id', None)
        bot_rank, parsed = analyzer.parse_analysis(text, author_id=author_id)
        if not parsed:
            return

        bucket = self._analysis_cards.setdefault(drop_id, {})
        analyzer.merge_cards(bucket, bot_rank, parsed)
        while len(self._analysis_cards) > 100:
            self._analysis_cards.popitem(last=False)

        event = self._analysis_events.get(drop_id)
        if event is not None:
            event.set()

    async def _wait_drop_analysis(self, drop_id, card_count, deadline):
        expected = max(1, int(card_count or 3))
        wait_limit = min(deadline, time.monotonic() + ANALYSIS_TIMEOUT)
        event = self._analysis_events.get(drop_id)
        if event is None:
            event = asyncio.Event()
            self._analysis_events[drop_id] = event

        first_partial_at = None
        first_complete_at = None
        try:
            while drop_id not in self._expired_drops and self._ready_clients():
                now = time.monotonic()
                bucket = self._analysis_cards.get(drop_id)
                if bucket:
                    if len(bucket) >= expected:
                        if first_complete_at is None:
                            first_complete_at = now
                        if now >= min(wait_limit, first_complete_at + ANALYSIS_MERGE_GRACE):
                            return [bucket[index] for index in sorted(bucket)]
                    elif first_partial_at is None:
                        first_partial_at = now

                if first_complete_at is not None:
                    target_end = min(wait_limit, first_complete_at + ANALYSIS_MERGE_GRACE)
                elif first_partial_at is not None:
                    target_end = min(wait_limit, first_partial_at + ANALYSIS_SETTLE_DELAY)
                else:
                    target_end = wait_limit

                remaining = target_end - now
                if remaining <= 0:
                    break

                event.clear()
                try:
                    await asyncio.wait_for(event.wait(), timeout=min(0.5, remaining))
                except asyncio.TimeoutError:
                    pass

            bucket = self._analysis_cards.get(drop_id) or {}
            return [bucket[index] for index in sorted(bucket)]
        finally:
            self._analysis_events.pop(drop_id, None)
            self._analysis_cards.pop(drop_id, None)

    async def handle_karuta_message(self, message):
        if message.channel.id not in self.channel_set:
            return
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
                        client.cooldown_grab = time.time() + GRAB_COOLDOWN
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
                            client.cooldown_grab = time.time() + wait
                            client.logger.warning(f'Grab on cooldown ({format_duration(wait)})')
                        else:
                            client.cooldown_drop = time.time() + wait
                            client.logger.warning(f'Drop on cooldown ({format_duration(wait)})')
                        break
            return

        if 'this drop has expired' in lower or not message.attachments:
            return

        player_drop = re.search(r'<@!?(\d+)>\s+is dropping\s+(\d+)\s+cards', content, re.IGNORECASE)
        server_drop = re.search(r'dropping\s+(\d+)\s+cards\s+since this server is currently active', content, re.IGNORECASE)
        if not player_drop and not server_drop:
            return

        if message.id in self._seen_drops:
            return
        self._seen_drops.append(message.id)

        our_by_id = {client.user.id: client for client in self.clients if client.user is not None}
        dropper = our_by_id.get(int(player_drop.group(1))) if player_drop else None
        card_count = int(player_drop.group(2) if player_drop else server_drop.group(1))
        self._register_active_drop(message, dropper, card_count)

        if not self.config.get('grab'):
            return

        if player_drop:
            if dropper is None:
                return
            if not self._is_grab_ready(dropper):
                dropper.logger.debug('Own drop ignored (grab unavailable)')
                return
        elif not await self._available_grab_accounts(None, message.channel.id):
            logger.debug('Server drop ignored (no grab-ready account)')
            return

        if not self._uses_bot_filter() and ocr.is_failed():
            return

        self._pending_drops[message.channel.id] += 1
        asyncio.create_task(self._process_drop(message, dropper, card_count))

    async def _process_drop(self, message, dropper, card_count):
        channel_id = message.channel.id
        try:
            async with self._drop_locks[channel_id]:
                await self._process_drop_locked(message, dropper, card_count)
        finally:
            remaining = self._pending_drops[channel_id] - 1
            if remaining > 0:
                self._pending_drops[channel_id] = remaining
            else:
                self._pending_drops.pop(channel_id, None)

    @staticmethod
    def _format_card_stats(card):
        stats = []
        if card.get('print') is not None and card['print'] < 999999:
            stats.append(f"#{card['print']}")
        elif card.get('print_tier'):
            stats.append(f"{card['print_tier']}-print")
        if card.get('wishes') is not None:
            stats.append(f"♡{card['wishes']}")
        return ', '.join(stats)

    @staticmethod
    def _format_cards(cards):
        parts = []
        for card in cards:
            series_part = f" [{card['series']}]" if card.get('series') else ''
            stats = Coordinator._format_card_stats(card)
            stats_part = f' ({stats})' if stats else ''
            parts.append(f"#{card['index'] + 1} {card['name']}{series_part}{stats_part}")
        return ', '.join(parts)

    async def _available_grab_accounts(self, dropper, channel_id):
        if dropper is not None:
            if not self._is_grab_ready(dropper):
                return []
            return [dropper] if await dropper.resolve_channel(channel_id) is not None else []
        candidates = sorted(
            self._grab_ready_clients(),
            key=lambda client: (-client.cooldown_drop, client.cooldown_grab),
        )
        accessible = []
        for client in candidates:
            if await client.resolve_channel(channel_id) is not None:
                accessible.append(client)
        return accessible

    async def _collect_ocr_cards(self, message, dropper, card_count, deadline, target_logger, filter_config):
        if ocr.is_failed():
            return None
        try:
            data = await ocr.fetch_drop_bytes(message.attachments[0].url)
        except (aiohttp.ClientError, asyncio.TimeoutError) as error:
            target_logger.warning(f'Failed to download drop image: {error}')
            return None
        except Exception:
            target_logger.exception('Unexpected error downloading drop image')
            return None

        if message.id in self._expired_drops or time.monotonic() >= deadline:
            return None
        try:
            cards = await asyncio.to_thread(ocr.parse_drop_bytes, data, card_count)
        except Exception:
            target_logger.exception('Drop OCR failed')
            return None

        if not cards or message.id in self._expired_drops or time.monotonic() >= deadline:
            return None

        target_logger.debug(f'OCR parsed: {Coordinator._format_cards(cards)}')

        available_accounts = await self._available_grab_accounts(dropper, message.channel.id)
        if not available_accounts:
            return None

        rule_tiers = [ocr.match_card_rule(card, self.card_rules) for card in cards]
        rule_matches = sum(1 for tier in rule_tiers if tier is not None)
        min_wishlist = int(filter_config.get('wishlist', 0) or 0)
        needs_lookup = min_wishlist > 0 and (
            (dropper is not None and rule_matches == 0)
            or (dropper is None and rule_matches < len(available_accounts))
        )

        if needs_lookup:
            for card, rule_tier in zip(cards, rule_tiers):
                if rule_tier is not None or message.id in self._expired_drops:
                    continue
                if not card.get('name') or card['name'] == f"Card {card['index'] + 1}":
                    continue
                time_left = deadline - time.monotonic()
                if time_left <= DROP_MIN_LOOKUP_TIME_LEFT:
                    target_logger.warning(f'Near grab cutoff ({format_duration(time_left)} left), skipping remaining lookups')
                    break
                card['wishes'] = await self._lookup_wishes(message.channel.id, card['name'], card.get('series'), deadline, message.id)

        return cards

    async def _process_drop_locked(self, message, dropper, card_count):
        drop_info = self._active_drops.get(message.id)
        drop_started = drop_info['created_at'] if drop_info else time.monotonic()
        deadline = drop_started + DROP_GRAB_CUTOFF
        target_logger = dropper.logger if dropper and dropper.logger else logger
        filter_config = self.config.get('filter') or {}
        label = 'Drop' if dropper is not None else 'Server drop'

        if bool(filter_config.get('bot', False)):
            cards = await self._wait_drop_analysis(message.id, card_count, deadline)
            if not cards:
                if message.id not in self._expired_drops:
                    if dropper is not None:
                        target_logger.warning('No analyzer bot reply received, drop skipped')
                    else:
                        target_logger.debug('No analyzer bot reply for server drop')
                return
            target_logger.debug(f'Bot analysis parsed: {Coordinator._format_cards(cards)}')
        else:
            cards = await self._collect_ocr_cards(message, dropper, card_count, deadline, target_logger, filter_config)
            if not cards:
                return

        if message.id in self._expired_drops or time.monotonic() >= deadline:
            return

        selected = ocr.select_cards(cards, self.card_rules, filter_config)
        summary = Coordinator._format_cards(cards)

        if not selected:
            target_logger.info(f'{label} skipped (below filter): {summary}')
            return

        available_accounts = await self._available_grab_accounts(dropper, message.channel.id)
        if message.id in self._expired_drops or time.monotonic() >= deadline:
            return
        available_accounts = [account for account in available_accounts if self._is_grab_ready(account)]
        if not available_accounts:
            target_logger.warning(f'{label} matched, no grab-ready account left: {summary}')
            return

        assignments = list(zip(selected, available_accounts))
        for _, account in assignments:
            self._claiming.add(account.user.id)

        if dropper is not None:
            chosen = assignments[0][0]
            stats = Coordinator._format_card_stats(chosen)
            stat_tokens = [token.strip() for token in stats.split(',') if token.strip()]
            if chosen['reason'] not in stat_tokens:
                stat_tokens.append(chosen['reason'])
            detail = ', '.join(stat_tokens)
            target_logger.info(
                f"Drop matched #{chosen['index'] + 1} {chosen['name']} ({detail}): {summary}"
            )
        else:
            picked = ', '.join(
                f"{account.user.name}->#{card['index'] + 1} {card['name']} ({card['reason']})"
                for card, account in assignments
            )
            target_logger.info(f'Server drop matched ({picked}): {summary}')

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

    @staticmethod
    def _make_lookup_variants(name):
        swapped_uv = re.sub(r'(?<=[a-z])u(?=[a-z])', 'v', name)
        swapped_vu = re.sub(r'(?<=[a-z])v(?=[a-z])', 'u', name)
        swapped_nw = re.sub(r'\bN([a-zA-Z])', r'W\1', name)
        swapped_nw_uv = re.sub(r'(?<=[a-z])u(?=[a-z])', 'v', swapped_nw)
        variants = []
        for candidate in (swapped_uv, swapped_vu, swapped_nw, swapped_nw_uv):
            if candidate != name and candidate not in variants:
                variants.append(candidate)
        return variants[:3]

    @staticmethod
    def _parse_wishes(message):
        if not message or not message.embeds:
            return None
        for embed in message.embeds:
            parts = [str(embed.title or ''), str(embed.description or '')]
            for field in embed.fields:
                parts.extend((str(field.name or ''), str(field.value or '')))
            text = ' '.join(parts).replace('**', '').replace('`', '')
            match = re.search(r'Wishlisted\s*[·:\-]?\s*([\d,]+)', text, re.IGNORECASE)
            if match:
                return int(match.group(1).replace(',', ''))
        return None

    @staticmethod
    def _parse_multi_result(message, series_hint):
        full_text = Coordinator._message_text(message)
        entries = []
        for raw_line in full_text.splitlines():
            line = raw_line.strip().replace('\u00b7', '·').replace('\u2022', '·').replace('\u2027', '·')
            match = re.match(r'`?(\d+)`?\.\s*`?♡([\d,]+)`?\s*[·\-]\s*(.+)', line)
            if not match:
                continue
            wishes = int(match.group(2).replace(',', ''))
            rest = match.group(3).strip()
            parts = [part.strip() for part in re.split(r'\s*·\s*', rest)]
            series = parts[0] if len(parts) >= 2 else ''
            name = parts[-1] if len(parts) >= 2 else rest
            entries.append({'wishes': wishes, 'series': series, 'name': name})

        if not entries:
            return None

        hint_words = set(re.findall(r'\w+', (series_hint or '').lower()))

        def score(entry):
            if not hint_words:
                return (0.0, entry['wishes'])
            candidate_words = set(re.findall(r'\w+', entry['series'].lower()))
            overlap = len(hint_words & candidate_words) / len(hint_words)
            return (overlap, entry['wishes'])

        return max(entries, key=score)

    def _pick_lookup_client(self, excluded=None):
        ready = [
            client for client in self._ready_clients()
            if not excluded or client.user.id not in excluded
        ]
        if not ready:
            return None
        now = time.time()
        return min(
            ready,
            key=lambda client: (
                max(0.0, client.cooldown_lookup - now),
                1 if client.user.id in self._claiming else 0,
                client.cooldown_lookup,
            ),
        )

    async def _sleep_for_lookup(self, client, wait, message_id):
        if wait <= 0:
            return True
        if wait >= 1:
            client.logger.debug(f'Waiting lookup cooldown ({format_duration(wait)})')
        end = time.monotonic() + wait
        while True:
            if not client.can_run():
                return False
            if message_id is not None and message_id in self._expired_drops:
                return False
            remaining = end - time.monotonic()
            if remaining <= 0:
                return True
            await asyncio.sleep(min(0.5, remaining))

    async def _send_lookup(self, channel_id, query, deadline, message_id=None):
        excluded = set()
        failures = 0
        max_steps = len(self.clients) + http.DEFAULT_ATTEMPTS

        for _ in range(max_steps):
            if message_id is not None and message_id in self._expired_drops:
                return None

            client = self._pick_lookup_client(excluded)
            if client is None:
                return None

            if channel_id in client._unwritable_channels:
                excluded.add(client.user.id)
                continue
            channel = await client.resolve_channel(channel_id)
            if channel is None:
                excluded.add(client.user.id)
                continue

            wait = client.cooldown_lookup - time.time()
            if wait > 0:
                if wait > (deadline - time.monotonic()) - 5:
                    return None
                if not await self._sleep_for_lookup(client, wait, message_id):
                    if message_id is not None and message_id in self._expired_drops:
                        return None
                    continue

            async with self._command_locks[channel_id]:
                if not client.can_run():
                    continue
                if message_id is not None and message_id in self._expired_drops:
                    return None
                try:
                    sent = await channel.send(f'{client.prefix}lu {query}')
                except discord.HTTPException as error:
                    if error.status in (403, 404):
                        client._unwritable_channels.add(channel_id)
                        excluded.add(client.user.id)
                        client.logger.debug(f'Cannot send lookup in channel (HTTP {error.status})')
                        continue
                    client.cooldown_lookup = time.time() + LOOKUP_COOLDOWN
                    failures += 1
                    client.logger.warning(f'Failed to send lookup (HTTP {error.status})')
                    if failures >= http.DEFAULT_ATTEMPTS:
                        return None
                    continue

                client.cooldown_lookup = time.time() + LOOKUP_COOLDOWN
                client.logger.debug(f'Sent {client.prefix}lu {query}')

                def check(message):
                    if message.channel.id != channel.id or message.author.id != client.BOT_ID:
                        return False
                    if message.attachments or not Coordinator._matches_sent(message, sent.id):
                        return False
                    lower = Coordinator._message_text(message).lower()
                    return bool(message.embeds) or 'cannot use' in lower or 'could not be found' in lower

                try:
                    response = await client.wait_for('message', check=check, timeout=COMMAND_TIMEOUT)
                except asyncio.TimeoutError:
                    failures += 1
                    client.logger.warning(f'Lookup timeout for {query!r}')
                    if failures >= http.DEFAULT_ATTEMPTS:
                        return None
                    continue

            response_text = Coordinator._message_text(response)
            if 'cannot use' in response_text.lower():
                seconds = Coordinator._parse_wait_seconds(response_text) or LOOKUP_COOLDOWN
                client.cooldown_lookup = time.time() + seconds + 1
                client.logger.debug(f'Lookup cooldown ({format_duration(seconds + 1)})')
                failures += 1
                if failures >= http.DEFAULT_ATTEMPTS:
                    return None
                continue

            client.cooldown_lookup = time.time() + LOOKUP_COOLDOWN
            return response

        return None

    async def _lookup_wishes(self, channel_id, card_name, series_hint, deadline, message_id=None):
        query = f'{card_name} {series_hint}'.strip() if series_hint else card_name
        cache_key = (ocr.normalize_text(card_name), ocr.normalize_text(series_hint or ''))
        cached = self._lookup_cache.get(cache_key)
        if cached and (time.time() - cached[1]) < LOOKUP_CACHE_TTL:
            logger.debug(f'Lookup cache hit: {query} (♡{cached[0]})')
            return cached[0]

        response = await self._send_lookup(channel_id, query, deadline, message_id)
        if response and 'could not be found' in Coordinator._message_text(response).lower():
            fallbacks = ([card_name] if series_hint else []) + Coordinator._make_lookup_variants(card_name)
            for candidate in fallbacks[:3]:
                if (message_id is not None and message_id in self._expired_drops) or (deadline - time.monotonic()) <= DROP_MIN_LOOKUP_TIME_LEFT:
                    break
                logger.debug(f'Retrying lookup with fallback: {candidate}')
                response = await self._send_lookup(channel_id, candidate, deadline, message_id)
                if response and 'could not be found' not in Coordinator._message_text(response).lower():
                    break
            else:
                logger.debug(f'Lookup not found: {query}')
                return None

        if not response:
            return None

        matched = Coordinator._parse_multi_result(response, series_hint)
        if matched:
            wishes = matched['wishes']
            logger.debug(f"Lookup multi-match: {matched['name']} [{matched['series']}] (♡{wishes})")
        else:
            wishes = Coordinator._parse_wishes(response)
            if wishes is not None:
                logger.debug(f'Lookup result: {query} (♡{wishes})')

        if wishes is not None:
            if len(self._lookup_cache) >= 1000:
                self._lookup_cache.clear()
            self._lookup_cache[cache_key] = (wishes, time.time())
        return wishes

    @staticmethod
    def _match_card_button(buttons, index, clean_emoji):
        enabled = [button for button in buttons if not button.disabled]
        if not enabled:
            return None
        slot_label = str(index + 1)
        by_slot = next(
            (
                button for button in enabled
                if (clean_emoji and clean_emoji in str(button.emoji or '').replace('\ufe0f', ''))
                or (button.label or '').strip() == slot_label
            ),
            None,
        )
        if by_slot is not None:
            return by_slot
        slot_buttons = [button for button in enabled if Coordinator._is_card_slot_button(button)]
        if index < len(slot_buttons):
            return slot_buttons[index]
        if index < len(enabled):
            return enabled[index]
        return None

    async def _wait_for_component_update(self, message_id, timeout):
        event = asyncio.Event()
        waiters = self._component_events.setdefault(message_id, set())
        waiters.add(event)
        try:
            await asyncio.wait_for(event.wait(), timeout=timeout)
            return message_id not in self._expired_drops
        except asyncio.TimeoutError:
            return False
        finally:
            waiters.discard(event)
            if not waiters:
                self._component_events.pop(message_id, None)

    async def _wait_for_karuta_reaction(self, message_id, clean_emoji, timeout):
        existing = (self._karuta_reactions.get(message_id) or {}).get(clean_emoji)
        if existing is not None:
            return existing, False

        event = asyncio.Event()
        waiters = self._reaction_events.setdefault(message_id, set())
        waiters.add(event)

        deadline = time.monotonic() + timeout
        try:
            while message_id not in self._expired_drops:
                existing = (self._karuta_reactions.get(message_id) or {}).get(clean_emoji)
                if existing is not None:
                    return existing, True
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                event.clear()
                existing = (self._karuta_reactions.get(message_id) or {}).get(clean_emoji)
                if existing is not None:
                    return existing, True
                try:
                    await asyncio.wait_for(event.wait(), timeout=min(0.5, remaining))
                except asyncio.TimeoutError:
                    pass
            return None, False
        finally:
            waiters.discard(event)
            if not waiters:
                self._reaction_events.pop(message_id, None)

    async def _click_drop_button(self, client, channel, target, message_id, index, clean_emoji, card):
        all_buttons = list(Component.buttons(target))
        selected_button = Coordinator._match_card_button(all_buttons, index, clean_emoji)
        if selected_button is None and any(button.disabled for button in all_buttons):
            await self._wait_for_component_update(message_id, DROP_BUTTON_READY_WAIT)
            if message_id in self._expired_drops or not client.can_run():
                return True
            try:
                target = await channel.fetch_message(message_id)
            except discord.HTTPException:
                return True
            selected_button = Coordinator._match_card_button(list(Component.buttons(target)), index, clean_emoji)

        if selected_button is None:
            return False

        for attempt in range(2):
            try:
                await selected_button.click()
                stats = Coordinator._format_card_stats(card)
                stats_suffix = f' ({stats})' if stats else ''
                client.logger.debug(f"Clicked grab #{index + 1}: {card['name']}{stats_suffix}")
                return True
            except discord.HTTPException as error:
                if attempt == 0 and error.status not in (403, 404) and message_id not in self._expired_drops:
                    await asyncio.sleep(0.5)
                    try:
                        target = await channel.fetch_message(message_id)
                    except discord.HTTPException:
                        return True
                    selected_button = Coordinator._match_card_button(list(Component.buttons(target)), index, clean_emoji)
                    if selected_button is not None:
                        continue
                client.logger.warning(f'Failed to click grab button (HTTP {error.status})')
                return True
        return True

    async def _grab_card(self, client, channel_id, message_id, card, is_own=False, order=0):
        if not client.can_run() or message_id in self._expired_drops:
            return

        drop_info = self._active_drops.get(message_id)
        created_at = drop_info['created_at'] if drop_info else time.monotonic()
        min_elapsed = random.uniform(0.85, 1.25) if is_own else (random.uniform(0.95, 1.35) + order * 0.4)
        wait = max(random.uniform(0.15, 0.35), (created_at + min_elapsed) - time.monotonic())
        await asyncio.sleep(wait)

        if not client.can_run() or message_id in self._expired_drops:
            return

        channel = await client.resolve_channel(channel_id)
        if channel is None:
            return

        index = card['index']
        emoji = CARD_EMOJIS[index] if index < len(CARD_EMOJIS) else None
        clean_emoji = emoji.replace('\ufe0f', '') if emoji else ''

        target = None
        if not self._karuta_reactions.get(message_id):
            try:
                target = await channel.fetch_message(message_id)
            except discord.HTTPException:
                return
            if list(Component.buttons(target)):
                if await self._click_drop_button(client, channel, target, message_id, index, clean_emoji, card):
                    return

        if not emoji:
            return

        reaction_emoji = None
        woke_from_event = False
        if target is not None:
            matched = next(
                (reaction.emoji for reaction in target.reactions if str(reaction.emoji).replace('\ufe0f', '') == clean_emoji),
                None,
            )
            if matched is not None:
                reaction_emoji = matched

        if reaction_emoji is None:
            reaction_emoji, woke_from_event = await self._wait_for_karuta_reaction(
                message_id, clean_emoji, DROP_REACTION_READY_WAIT
            )

        if reaction_emoji is None:
            if message_id in self._expired_drops or not client.can_run():
                return
            try:
                target = await channel.fetch_message(message_id)
            except discord.HTTPException:
                return
            if list(Component.buttons(target)):
                await self._click_drop_button(client, channel, target, message_id, index, clean_emoji, card)
                return
            matched = next(
                (reaction.emoji for reaction in target.reactions if str(reaction.emoji).replace('\ufe0f', '') == clean_emoji),
                None,
            )
            reaction_emoji = matched if matched is not None else emoji

        if woke_from_event:
            await asyncio.sleep(random.uniform(0.15, 0.35))
        if not client.can_run() or message_id in self._expired_drops:
            return

        try:
            await channel.get_partial_message(message_id).add_reaction(reaction_emoji)
            stats = Coordinator._format_card_stats(card)
            stats_suffix = f' ({stats})' if stats else ''
            client.logger.debug(f"Reacted grab #{index + 1}: {card['name']}{stats_suffix}")
        except discord.HTTPException as error:
            client.logger.warning(f'Failed to react to card drop (HTTP {error.status})')
