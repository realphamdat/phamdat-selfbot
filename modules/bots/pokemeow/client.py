import asyncio
import collections
import random
import time

import discord

from modules.bots.pokemeow.captcha import Captcha
from modules.bots.pokemeow.channel import Channel
from modules.bots.pokemeow.default import POKEMEOW_DEFAULT_CONFIG
from modules.bots.pokemeow.shop import normalize_name
from modules.bots.pokemeow.task import TaskManager
from modules.utils.data_store import deep_merge
from modules.utils.logger import get_logger


class PokeMeowClient(discord.Client):
    BOT_ID = 664508672713424926

    def __init__(self, token, config, clients):
        super().__init__(chunk_guilds_at_startup=False)
        self.token = token
        self.config = deep_merge(POKEMEOW_DEFAULT_CONFIG, config or {})
        self.client_source = self.config.get('client_source')
        self.client_identity_payload = self.config.get('client_identity')
        self.clients = clients
        self.bot_name = 'pokemeow'
        self.prefix = self.config['prefix']

        self.pokemon_overrides = {
            normalize_name(name): str(ball).lower()
            for name, ball in (self.config.get('pokemon') or {}).items()
            if name and ball
        }

        self.current_channel = None
        self.current_channel_id = None
        self.nickname = ''

        self.macro_enabled = False
        self.captcha_pending = False
        self.paused = False
        self.is_blocked = False
        self.is_banned = False
        self.fish_disabled = False

        self.reset_at = 0
        self.last_command_at = 0.0
        self.cooldown_daily = 0
        self.cooldown_catchbot = 0
        self.cooldown_hunt = 0
        self.cooldown_fish = 0
        self.broke_balls = {}
        self.pending_balls = set()
        self._recent_command_ids = collections.deque(maxlen=50)

        self._action_lock = asyncio.Lock()
        self._captcha_lock = asyncio.Lock()
        self._captcha_message_id = None
        self._captcha_channel = None
        self._captcha_attempts = 0
        self._last_captcha_url = None
        self._current_answer = ''
        self._wrong_for_current_image = set()

        self.task_manager = None
        self.logger = None
        self._on_ready_done = False

    def can_run(self):
        return self.macro_enabled and not self.captcha_pending and not self.paused and not self.is_blocked

    def record_sent(self, sent):
        message_id = getattr(sent, 'id', None)
        if message_id is not None:
            self._recent_command_ids.append(message_id)

    async def send_command(self, channel, content):
        elapsed = time.time() - self.last_command_at
        if elapsed < 2.8:
            await asyncio.sleep(random.uniform(2.8, 3.6) - elapsed)
        sent = await channel.send(content)
        self.last_command_at = time.time()
        self.record_sent(sent)
        return sent

    def is_bot_message(self, message, in_channel=False):
        if message.author.id != self.BOT_ID:
            return False
        if in_channel and message.channel.id != self.current_channel_id:
            return False
        return True

    def is_for_me(self, message):
        if getattr(message, 'guild', True) is None:
            return True

        reference = getattr(message, 'reference', None)
        if reference is not None:
            reference_id = getattr(reference, 'message_id', None)
            if reference_id is not None and reference_id in self._recent_command_ids:
                return True
            resolved = getattr(reference, 'resolved', None) or getattr(reference, 'cached_message', None)
            author_id = getattr(getattr(resolved, 'author', None), 'id', None)
            if author_id is not None:
                return author_id == self.user.id

        mentions = getattr(message, 'mentions', None) or ()
        if any(getattr(member, 'id', None) == self.user.id for member in mentions):
            return True

        parts = [message.content or '']
        for embed in message.embeds:
            if embed.title:
                parts.append(embed.title)
            if embed.description:
                parts.append(embed.description)
            if embed.author and embed.author.name:
                parts.append(embed.author.name)
            for field in getattr(embed, 'fields', None) or ():
                if field.name:
                    parts.append(field.name)
                if field.value:
                    parts.append(field.value)
            if embed.footer and embed.footer.text:
                parts.append(embed.footer.text)
        haystack = '\n'.join(parts).lower()
        tokens = [
            str(self.user.id),
            self.user.name.lower(),
            self.user.display_name.lower(),
        ]
        if self.nickname:
            tokens.append(self.nickname.lower())
        return any(token and token in haystack for token in tokens)

    async def on_ready(self):
        if not self.logger:
            self.logger = get_logger(f'pokemeow.{self.user.name}')

        await Captcha.process_pending(self)
        await Channel.init_channel(self)

        if self._on_ready_done:
            self.logger.info('Reconnected')
            return

        self._on_ready_done = True
        self.task_manager = TaskManager(self)
        if self.current_channel:
            self.logger.info(f'Ready in #{self.current_channel} ({self.current_channel_id})')
        else:
            self.logger.warning('Ready without an active channel')
        await self.task_manager.start()

    async def on_message(self, message):
        if message.author.id != self.BOT_ID:
            return
        await Captcha.detect(self, message)

    async def on_raw_message_edit(self, raw):
        after = getattr(raw, 'message', None)
        if not after or after.author.id != self.BOT_ID:
            return
        await Captcha.detect_edit(self, after)

    async def close(self):
        task = self._connection._ready_task
        if task is not None:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        await super().close()
        self._connection.subscriptions._cancel()

    async def stop_runtime(self):
        if self.task_manager:
            await self.task_manager.stop()
        if not self.is_closed():
            await self.close()
