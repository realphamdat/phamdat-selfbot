import asyncio
import collections
import random
import re
import time

import aiohttp
import discord

from modules.bots.karuta import ocr
from modules.utils import http
from modules.utils.component import Component
from modules.utils.data_store import read_lines
from modules.utils.logger import format_duration, get_logger

logger = get_logger('karuta')

CARD_EMOJIS = ('1️⃣', '2️⃣', '3️⃣', '4️⃣', '5️⃣', '6️⃣', '7️⃣', '8️⃣', '9️⃣')
GRAB_COOLDOWN = 600
DAILY_COOLDOWN = 86400
LU_COOLDOWN = 11
LU_CACHE_TTL = 7200
DROP_GRAB_CUTOFF = 50
DROP_MIN_LOOKUP_TIME_LEFT = 1
ANALYSIS_TIMEOUT = 12
ANALYSIS_SETTLE_DELAY = 0.8
COMMAND_TIMEOUT = 10
REMINDER_KEYS = ('Daily', 'Drop', 'Grab')

ANALYSIS_WISH_PATTERN = re.compile(
    r'[`*_]*(?:[♡♥❤]\ufe0f?|<a?:[a-zA-Z0-9_]*(?:heart|wish)[a-zA-Z0-9_]*:\d+>)[\s`*_]*([\d,]+)[\s`*_]*'
)
ANALYSIS_BADGE_PATTERN = re.compile(
    r'\[(?:LOW|MID|HIGH|SINGLE)[- ]?(?:PRINT|WISH)[^\]]*\]|\(\d{1,3}%\)|<@[!&]?\d+>|<#\d+>|<a?:[a-zA-Z0-9_]+:\d+>',
    re.IGNORECASE,
)


class Coordinator:
    def __init__(self, clients, config):
        self.clients = clients
        self.config = config
        self.card_rules = ocr.parse_card_rules(read_lines('data/bots/karuta/card.txt'))

        self._seen_drops = collections.deque(maxlen=300)
        self._seen_events = collections.deque(maxlen=300)
        self._seen_analysis = collections.deque(maxlen=300)
        self._expired_drops = collections.deque(maxlen=300)
        self._analysis_cards = collections.OrderedDict()
        self._analysis_events = {}
        self._reply_to_drop = collections.OrderedDict()
        self._claiming = set()
        self._lu_cache = {}
        self._command_lock = asyncio.Lock()
        self._drop_lock = asyncio.Lock()
        self._pending_drop_messages = 0
        self._last_drop_user_id = None

    def reload_filters(self, config):
        self.config = config
        self.card_rules = ocr.parse_card_rules(read_lines('data/bots/karuta/card.txt'))
        for client in self.clients:
            client.config = config
            client.prefix = config['prefix']

    def stop(self):
        self._claiming.clear()
        self._analysis_cards.clear()
        self._reply_to_drop.clear()
        for event in list(self._analysis_events.values()):
            event.set()

    def _drop_channel_id(self):
        return int(self.config.get('channel') or 0)

    def _ready_clients(self):
        return [client for client in self.clients if client.can_run()]

    def _is_grab_ready(self, client, now=None):
        current = time.time() if now is None else now
        return (
            self.config.get('grab')
            and client.can_run()
            and client.user is not None
            and current >= client.grab_ready_at
            and client.user.id not in self._claiming
        )

    def _grab_ready_clients(self):
        now = time.time()
        return [client for client in self.clients if self._is_grab_ready(client, now)]

    def _next_drop_client(self):
        now = time.time()
        grab_enabled = bool(self.config.get('grab'))
        ready = [
            client
            for client in self.clients
            if client.can_run()
            and now >= client.drop_ready_at
            and (not grab_enabled or now >= client.grab_ready_at)
        ]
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

    def _uses_bot_filter(self):
        return bool((self.config.get('filter') or {}).get('bot', True))

    def _can_drop(self, client):
        ocr_required = bool(self.config.get('grab') and not self._uses_bot_filter())
        return (
            bool(self.config.get('drop', {}).get('enabled'))
            and (not ocr_required or ocr.is_ready())
            and not self._pending_drop_messages
            and client is self._next_drop_client()
        )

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

    async def sync_reminders(self, client):
        drop_channel_id = self._drop_channel_id()
        if drop_channel_id <= 0 or not client.can_run():
            return

        async with self._command_lock:
            if not client.can_run():
                return
            channel = await client.resolve_channel(drop_channel_id)
            if channel is None:
                return

            try:
                sent = await channel.send(f'{client.prefix}reminders')
                client.logger.debug(f'Sent {client.prefix}reminders')
            except discord.HTTPException as error:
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
                client.daily_ready_at = now + parsed['Daily'] if parsed['Daily'] > 0 else 0.0
            if 'Drop' in parsed:
                client.drop_ready_at = now + parsed['Drop'] if parsed['Drop'] > 0 else 0.0
            if 'Grab' in parsed:
                client.grab_ready_at = now + parsed['Grab'] if parsed['Grab'] > 0 else 0.0

            summary = ', '.join(
                f"{key.lower()}={'ready' if value == 0 else format_duration(value)}"
                for key, value in parsed.items()
            )
            if summary:
                client.logger.debug(f'Reminders synced ({summary})')

    async def try_daily(self, client):
        if not client.can_run() or not self.config.get('daily') or time.time() < client.daily_ready_at:
            return
        drop_channel_id = self._drop_channel_id()
        if drop_channel_id <= 0:
            return

        async with self._command_lock:
            if not client.can_run() or not self.config.get('daily') or time.time() < client.daily_ready_at:
                return
            channel = await client.resolve_channel(drop_channel_id)
            if channel is None:
                client.daily_ready_at = time.time() + 300
                return

            try:
                sent = await channel.send(f'{client.prefix}daily')
                client.logger.debug(f'Sent {client.prefix}daily')
            except discord.HTTPException as error:
                client.logger.warning(f'Failed to send daily (HTTP {error.status})')
                client.daily_ready_at = time.time() + 300
                return

            def check(message):
                if message.channel.id != channel.id or message.author.id != client.BOT_ID:
                    return False
                if message.attachments or not Coordinator._matches_sent(message, sent.id):
                    return False
                lower = Coordinator._message_text(message).lower()
                return bool(message.components) or 'already' in lower or 'must wait' in lower

            try:
                response = await client.wait_for('message', check=check, timeout=COMMAND_TIMEOUT)
            except asyncio.TimeoutError:
                client.daily_ready_at = time.time() + 1800
                client.logger.warning('Daily response timeout, retry in 30m')
                return

            body = Coordinator._message_text(response)
            lower = body.lower()
            if 'already' in lower or 'must wait' in lower:
                wait = Coordinator._parse_wait_seconds(body) or DAILY_COOLDOWN
                client.daily_ready_at = time.time() + wait + 5
                client.logger.info(f'Daily already claimed (next in {format_duration(wait)})')
                return

            buttons = [button for button in Component.buttons(response) if not button.disabled]
            if not buttons:
                client.daily_ready_at = time.time() + 1800
                client.logger.warning('Daily quiz button missing, retry in 30m')
                return

            waiter = asyncio.create_task(client.wait_for(
                'raw_message_edit',
                check=lambda raw: raw.message_id == response.id and getattr(raw, 'message', None) is not None,
                timeout=COMMAND_TIMEOUT,
            ))
            try:
                await buttons[0].click()
            except discord.HTTPException as error:
                waiter.cancel()
                await asyncio.gather(waiter, return_exceptions=True)
                client.daily_ready_at = time.time() + 1800
                client.logger.warning(f'Failed to click daily quiz button (HTTP {error.status})')
                return

            try:
                edited = (await waiter).message
            except asyncio.TimeoutError:
                try:
                    edited = await channel.fetch_message(response.id)
                except discord.HTTPException:
                    edited = None

            answer_buttons = [button for button in Component.buttons(edited) if not button.disabled] if edited else []
            if not answer_buttons:
                client.daily_ready_at = time.time() + 1800
                client.logger.warning('Daily answer options timed out, retry in 30m')
                return

            await asyncio.sleep(random.uniform(0.4, 0.9))
            try:
                await answer_buttons[0].click()
            except discord.HTTPException as error:
                client.daily_ready_at = time.time() + 1800
                client.logger.warning(f'Failed to submit daily answer (HTTP {error.status})')
                return

            client.daily_ready_at = time.time() + DAILY_COOLDOWN
            client.logger.info('Claimed daily (next in 24h)')

    async def try_drop(self, client):
        if not self._can_drop(client):
            return
        drop_channel_id = self._drop_channel_id()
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

            cooldown = self.config.get('drop', {}).get('cooldown') or {'min': 1800, 'max': 3600}
            wait = random.uniform(float(cooldown['min']), float(cooldown['max']))
            client.drop_ready_at = time.time() + wait

            async with self._command_lock:
                try:
                    await channel.send(f'{client.prefix}d')
                except discord.HTTPException as error:
                    client.drop_ready_at = time.time() + 60
                    client.logger.warning(f'Failed to send drop command (HTTP {error.status})')
                    return
                self._last_drop_user_id = client.user.id
                client.logger.debug(f'Sent {client.prefix}d (next in {format_duration(wait)})')

            await asyncio.sleep(random.uniform(2.0, 4.0))

    async def handle_karuta_edit(self, message):
        if 'this drop has expired' in (message.content or '').lower():
            if message.id not in self._expired_drops:
                self._expired_drops.append(message.id)
            event = self._analysis_events.get(message.id)
            if event is not None:
                event.set()

    async def handle_analyzer_message(self, message):
        if not self.config.get('grab') or not self._uses_bot_filter():
            return
        drop_channel_id = self._drop_channel_id()
        if drop_channel_id > 0 and message.channel.id != drop_channel_id:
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

        parsed = Coordinator._parse_analysis_cards(text)
        if not parsed:
            return

        bucket = self._analysis_cards.setdefault(drop_id, {})
        for card in parsed:
            existing = bucket.get(card['index'])
            if existing is None or (not existing.get('series') and card.get('series')):
                bucket[card['index']] = card
        while len(self._analysis_cards) > 100:
            self._analysis_cards.popitem(last=False)

        event = self._analysis_events.get(drop_id)
        if event is not None:
            event.set()

    @staticmethod
    def _extract_slot_index(prefix):
        for emoji_name in reversed(re.findall(r'<a?:([a-zA-Z0-9_]+):\d+>', prefix)):
            digit_match = re.search(r'(?<!\d)([1-9])(?!\d)', emoji_name)
            if digit_match:
                return int(digit_match.group(1)) - 1

        clean_prefix = re.sub(r'<a?:[a-zA-Z0-9_]+:\d+>', ' ', prefix)
        keycap_match = re.search(r'([1-9])\ufe0f?\u20e3', clean_prefix)
        if keycap_match:
            return int(keycap_match.group(1)) - 1

        for index, symbol in enumerate('①②③④⑤⑥⑦⑧⑨'):
            if symbol in clean_prefix:
                return index

        plain_match = re.search(r'(?:^|[\s`*_\[(#])([1-9])(?:[\s`*_.\]):\-]|$)', clean_prefix)
        if plain_match:
            return int(plain_match.group(1)) - 1
        return None

    @staticmethod
    def _clean_analysis_field(raw):
        cleaned = ANALYSIS_BADGE_PATTERN.sub('', raw or '')
        cleaned = cleaned.replace('**', '').replace('__', '').replace('`', '')
        cleaned = re.sub(r'[\s🔥⭐✨💎🌸🎉🚨]+$', '', cleaned)
        return ocr.clean_name(cleaned)

    @staticmethod
    def _is_metadata_segment(segment):
        plain = segment.strip().strip('`*_ ')
        if not plain:
            return True
        if re.fullmatch(r'#\s*\d+|p\d+', plain, re.IGNORECASE):
            return True
        if re.fullmatch(r'(?:◈|ed(?:ition)?\s*)\s*\d+', plain, re.IGNORECASE):
            return True
        return False

    @staticmethod
    def _parse_analysis_cards(text):
        lower_text = (text or '').lower()
        series_first = 'dropped cards' in lower_text or 'apricot' in lower_text
        cards_by_index = {}

        for raw_line in (text or '').splitlines():
            line = raw_line.strip()
            if not line or line.startswith('-#') or line.startswith('```'):
                continue

            wish_match = ANALYSIS_WISH_PATTERN.search(line)
            if not wish_match:
                continue

            slot_index = Coordinator._extract_slot_index(line[:wish_match.start()])
            if slot_index is None:
                continue

            wishes = int(wish_match.group(1).replace(',', ''))
            tail = ANALYSIS_BADGE_PATTERN.sub('', line[wish_match.end():]).strip()
            tail = re.sub(r'^[\s·•‧|\-–—:]+', '', tail).strip()
            if not tail:
                continue

            if re.search(r'[·•‧|]', tail):
                raw_segments = re.split(r'\s*[·•‧|]\s*', tail)
            elif re.search(r'\s+[-–—]\s+', tail):
                raw_segments = re.split(r'\s+[-–—]\s+', tail)
            else:
                raw_segments = [tail]

            segments = [seg.strip() for seg in raw_segments if not Coordinator._is_metadata_segment(seg)]
            if len(segments) > 2:
                segments = [
                    seg for seg in segments
                    if not re.fullmatch(r'`[a-z0-9]{5,8}`', seg.strip())
                ]
            if not segments:
                continue

            if len(segments) == 1:
                bold = re.search(r'\*\*([^*\n]+)\*\*', segments[0])
                name = ocr.clean_name(bold.group(1)) if bold else Coordinator._clean_analysis_field(segments[0])
                series = ''
            else:
                first, second = segments[0], segments[-1]
                first_bold = re.search(r'\*\*([^*\n]+)\*\*', first)
                second_bold = re.search(r'\*\*([^*\n]+)\*\*', second)
                if first_bold and not second_bold:
                    name = ocr.clean_name(first_bold.group(1))
                    series = Coordinator._clean_analysis_field(second)
                elif second_bold and not first_bold:
                    name = ocr.clean_name(second_bold.group(1))
                    series = Coordinator._clean_analysis_field(first)
                elif series_first:
                    series = Coordinator._clean_analysis_field(first)
                    name = Coordinator._clean_analysis_field(second)
                else:
                    name = Coordinator._clean_analysis_field(first)
                    series = Coordinator._clean_analysis_field(second)

            if not name:
                continue

            cards_by_index[slot_index] = {
                'index': slot_index,
                'name': name,
                'series': series,
                'print': None,
                'wishes': wishes,
            }

        return [cards_by_index[index] for index in sorted(cards_by_index)]

    async def _wait_drop_analysis(self, drop_id, card_count, deadline):
        expected = max(1, int(card_count or 3))
        wait_limit = min(deadline, time.monotonic() + ANALYSIS_TIMEOUT)
        event = self._analysis_events.get(drop_id)
        if event is None:
            event = asyncio.Event()
            self._analysis_events[drop_id] = event

        first_partial_at = None
        try:
            while drop_id not in self._expired_drops and self._ready_clients():
                bucket = self._analysis_cards.get(drop_id)
                if bucket:
                    if len(bucket) >= expected:
                        return [bucket[index] for index in sorted(bucket)]
                    if first_partial_at is None:
                        first_partial_at = time.monotonic()

                now = time.monotonic()
                target_end = min(wait_limit, first_partial_at + ANALYSIS_SETTLE_DELAY) if first_partial_at else wait_limit
                remaining = target_end - now
                if remaining <= 0:
                    break

                event.clear()
                bucket = self._analysis_cards.get(drop_id)
                if bucket and len(bucket) >= expected:
                    return [bucket[index] for index in sorted(bucket)]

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

        drop_channel_id = self._drop_channel_id()
        if drop_channel_id > 0 and message.channel.id != drop_channel_id:
            return

        player_drop = re.search(r'<@!?(\d+)>\s+is dropping\s+(\d+)\s+cards', content, re.IGNORECASE)
        server_drop = re.search(r'dropping\s+(\d+)\s+cards\s+since this server is currently active', content, re.IGNORECASE)
        if not player_drop and not server_drop:
            return

        if message.id in self._seen_drops:
            return
        self._seen_drops.append(message.id)

        if not self.config.get('grab'):
            return

        our_by_id = {client.user.id: client for client in self.clients if client.user is not None}
        dropper = None
        if player_drop:
            dropper_id = int(player_drop.group(1))
            if dropper_id not in our_by_id:
                return
            dropper = our_by_id[dropper_id]
            card_count = int(player_drop.group(2))
            if not self._is_grab_ready(dropper):
                dropper.logger.debug('Own drop ignored (grab unavailable)')
                return
        else:
            card_count = int(server_drop.group(1))
            if not self._grab_ready_clients():
                logger.debug('Server drop ignored (no grab-ready account)')
                return

        self._pending_drop_messages += 1
        asyncio.create_task(self._process_drop(message, dropper, card_count))

    async def _process_drop(self, message, dropper, card_count):
        try:
            async with self._drop_lock:
                await self._process_drop_locked(message, dropper, card_count)
        finally:
            self._pending_drop_messages -= 1

    @staticmethod
    def _format_card_stats(card):
        stats = []
        if card.get('print') is not None and card['print'] < 999999:
            stats.append(f"#{card['print']}")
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

    def _available_grab_accounts(self, dropper):
        if dropper is not None:
            return [dropper] if self._is_grab_ready(dropper) else []
        return sorted(
            self._grab_ready_clients(),
            key=lambda client: (-client.drop_ready_at, client.grab_ready_at),
        )

    async def _collect_ocr_cards(self, message, dropper, card_count, deadline, target_logger, filter_config):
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

        available_accounts = self._available_grab_accounts(dropper)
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
        drop_started = time.monotonic()
        deadline = drop_started + DROP_GRAB_CUTOFF
        target_logger = dropper.logger if dropper and dropper.logger else logger
        filter_config = self.config.get('filter') or {}
        label = 'Drop' if dropper is not None else 'Server drop'

        if bool(filter_config.get('bot', True)):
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

        available_accounts = self._available_grab_accounts(dropper)
        if not available_accounts:
            target_logger.warning(f'{label} matched, no grab-ready account left: {summary}')
            return

        assignments = list(zip(selected, available_accounts))
        for _, account in assignments:
            self._claiming.add(account.user.id)

        if dropper is not None:
            chosen = assignments[0][0]
            stats = Coordinator._format_card_stats(chosen)
            detail = f"{stats}, {chosen['reason']}" if stats else chosen['reason']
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
    def _make_lu_variants(name):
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

    def _pick_lu_client(self, excluded=None):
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
                max(0.0, client.lu_ready_at - now),
                1 if client.user.id in self._claiming else 0,
                client.lu_ready_at,
            ),
        )

    async def _sleep_for_lu(self, client, wait, message_id):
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

    async def _send_lu(self, channel_id, query, deadline, message_id=None):
        excluded = set()
        failures = 0
        max_steps = len(self.clients) + http.DEFAULT_ATTEMPTS

        for _ in range(max_steps):
            if message_id is not None and message_id in self._expired_drops:
                return None

            client = self._pick_lu_client(excluded)
            if client is None:
                return None

            channel = await client.resolve_channel(channel_id)
            if channel is None:
                excluded.add(client.user.id)
                continue

            wait = client.lu_ready_at - time.time()
            if wait > 0:
                if wait > (deadline - time.monotonic()) - 5:
                    return None
                if not await self._sleep_for_lu(client, wait, message_id):
                    if message_id is not None and message_id in self._expired_drops:
                        return None
                    continue

            async with self._command_lock:
                if not client.can_run():
                    continue
                if message_id is not None and message_id in self._expired_drops:
                    return None
                try:
                    sent = await channel.send(f'{client.prefix}lu {query}')
                except discord.HTTPException as error:
                    if error.status in (403, 404):
                        excluded.add(client.user.id)
                        client.logger.debug(f'Cannot send lookup in channel (HTTP {error.status})')
                        continue
                    client.lu_ready_at = time.time() + LU_COOLDOWN
                    failures += 1
                    client.logger.warning(f'Failed to send lookup (HTTP {error.status})')
                    if failures >= http.DEFAULT_ATTEMPTS:
                        return None
                    continue

                client.lu_ready_at = time.time() + LU_COOLDOWN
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
                seconds = Coordinator._parse_wait_seconds(response_text) or LU_COOLDOWN
                client.lu_ready_at = time.time() + seconds + 1
                client.logger.debug(f'Lookup cooldown ({format_duration(seconds + 1)})')
                failures += 1
                if failures >= http.DEFAULT_ATTEMPTS:
                    return None
                continue

            client.lu_ready_at = time.time() + LU_COOLDOWN
            return response

        return None

    async def _lookup_wishes(self, channel_id, card_name, series_hint, deadline, message_id=None):
        query = f'{card_name} {series_hint}'.strip() if series_hint else card_name
        cache_key = (ocr.normalize_text(card_name), ocr.normalize_text(series_hint or ''))
        cached = self._lu_cache.get(cache_key)
        if cached and (time.time() - cached[1]) < LU_CACHE_TTL:
            logger.debug(f'Lookup cache hit: {query} (♡{cached[0]})')
            return cached[0]

        response = await self._send_lu(channel_id, query, deadline, message_id)
        if response and 'could not be found' in Coordinator._message_text(response).lower():
            fallbacks = ([card_name] if series_hint else []) + Coordinator._make_lu_variants(card_name)
            for candidate in fallbacks[:3]:
                if (message_id is not None and message_id in self._expired_drops) or (deadline - time.monotonic()) <= DROP_MIN_LOOKUP_TIME_LEFT:
                    break
                logger.debug(f'Retrying lookup with fallback: {candidate}')
                response = await self._send_lu(channel_id, candidate, deadline, message_id)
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
            if len(self._lu_cache) >= 1000:
                self._lu_cache.clear()
            self._lu_cache[cache_key] = (wishes, time.time())
        return wishes

    async def _grab_card(self, client, channel_id, message_id, card, is_own=False, order=0):
        if not client.can_run() or message_id in self._expired_drops:
            return

        if is_own:
            await asyncio.sleep(random.uniform(0.3, 0.7))
        else:
            await asyncio.sleep(random.uniform(0.4, 0.9) + order * 0.4)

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
                    stats = Coordinator._format_card_stats(card)
                    stats_suffix = f' ({stats})' if stats else ''
                    client.logger.debug(f"Clicked grab #{index + 1}: {card['name']}{stats_suffix}")
                except discord.HTTPException as error:
                    client.logger.warning(f'Failed to click grab button (HTTP {error.status})')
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
            stats = Coordinator._format_card_stats(card)
            stats_suffix = f' ({stats})' if stats else ''
            client.logger.debug(f"Reacted grab #{index + 1}: {card['name']}{stats_suffix}")
        except discord.HTTPException as error:
            client.logger.warning(f'Failed to react to card drop (HTTP {error.status})')
