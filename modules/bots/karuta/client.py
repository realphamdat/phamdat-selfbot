import asyncio
import random

import discord

from modules.utils import topgg
from modules.utils.logger import format_duration, get_logger


class KarutaClient(discord.Client):
    BOT_ID = 646937666251915264

    def __init__(self, token, config, coordinator, client_source=None, client_identity_payload=None):
        super().__init__(chunk_guilds_at_startup=False)
        self.token = token
        self.config = config
        self.coordinator = coordinator
        self.client_source = client_source
        self.client_identity_payload = client_identity_payload
        self.bot_name = 'karuta'
        self.prefix = config['prefix']

        self.macro_enabled = False
        self.paused = False
        self.is_blocked = False

        self.cooldown_grab = 0.0
        self.cooldown_drop = 0.0
        self.cooldown_daily = 0.0
        self.cooldown_lookup = 0.0
        self.reminders_synced = False
        self._sync_lock = asyncio.Lock()

        self.logger = None
        self._tasks = []
        self._on_ready_done = False
        self._inaccessible_channels = set()
        self._unwritable_channels = set()

    def can_run(self):
        return self.macro_enabled and not self.paused and not self.is_blocked and self.user is not None

    def reset_channel_cache(self):
        self._inaccessible_channels.clear()
        self._unwritable_channels.clear()

    async def resolve_channel(self, channel_id):
        if not channel_id:
            return None
        target_id = int(channel_id)
        if target_id in self._inaccessible_channels:
            return None
        channel = self.get_channel(target_id)
        if channel is not None:
            return channel
        try:
            return await self.fetch_channel(target_id)
        except (discord.NotFound, discord.Forbidden):
            self._inaccessible_channels.add(target_id)
            return None
        except Exception:
            return None

    async def ensure_reminders(self):
        if self.reminders_synced:
            return
        async with self._sync_lock:
            if not self.reminders_synced and self.can_run():
                await self.coordinator.sync_reminders(self)
                self.reminders_synced = True

    async def on_ready(self):
        if not self.logger:
            self.logger = get_logger(f'karuta.{self.user.name}')

        if self._on_ready_done:
            self.reset_channel_cache()
            self.logger.info('Reconnected')
            return

        self._on_ready_done = True
        self.logger.info('Ready')

        if self.config.get('vote'):
            self._tasks.append(asyncio.create_task(self._loop_vote(), name=f'karuta_vote_{self.user.id}'))
        if self.config.get('daily'):
            self._tasks.append(asyncio.create_task(self._loop_daily(), name=f'karuta_daily_{self.user.id}'))
        if self.config.get('drop', {}).get('enabled'):
            self._tasks.append(asyncio.create_task(self._loop_drop(), name=f'karuta_drop_{self.user.id}'))

    async def _loop_vote(self):
        await asyncio.sleep(random.uniform(5, 20))
        try:
            while True:
                if self.can_run():
                    try:
                        self.logger.debug('Voting on top.gg')
                        outcome, cooldown = await asyncio.to_thread(topgg.vote, self.BOT_ID, self.token, self.client_source)
                        if outcome == 'voted':
                            self.logger.info(f'Voted on top.gg (next in {format_duration(cooldown)})')
                            await asyncio.sleep(cooldown)
                            continue
                        if outcome == 'already':
                            self.logger.info(f'Already voted on top.gg (next in {format_duration(cooldown)})')
                            await asyncio.sleep(cooldown)
                            continue
                        if outcome == 'unavailable':
                            break
                        wait = random.randint(600, 1200)
                        self.logger.warning(f'Top.gg vote failed, retry in {format_duration(wait)}')
                        await asyncio.sleep(wait)
                        continue
                    except Exception:
                        self.logger.exception('Vote error')
                await asyncio.sleep(random.uniform(30, 60))
        except asyncio.CancelledError:
            pass

    async def _loop_daily(self):
        await asyncio.sleep(random.uniform(3, 12))
        try:
            while True:
                if self.can_run():
                    try:
                        await self.ensure_reminders()
                        await self.coordinator.try_daily(self)
                    except Exception:
                        self.logger.exception('Daily error')
                await asyncio.sleep(random.uniform(30, 60))
        except asyncio.CancelledError:
            pass

    async def _loop_drop(self):
        await asyncio.sleep(random.uniform(5, 25))
        try:
            while True:
                if self.can_run():
                    try:
                        await self.ensure_reminders()
                        await self.coordinator.try_drop(self)
                    except Exception:
                        self.logger.exception('Drop error')
                await asyncio.sleep(random.uniform(15, 30))
        except asyncio.CancelledError:
            pass

    async def on_message(self, message):
        if message.author.id == self.BOT_ID:
            await self.coordinator.handle_karuta_message(message)
        elif getattr(message.author, 'bot', False):
            await self.coordinator.handle_analyzer_message(message)

    async def on_raw_message_edit(self, raw):
        after = getattr(raw, 'message', None)
        if not after:
            return
        if after.author.id == self.BOT_ID:
            await self.coordinator.handle_karuta_edit(after)
        elif getattr(after.author, 'bot', False):
            await self.coordinator.handle_analyzer_message(after)

    async def on_raw_reaction_add(self, payload):
        if payload.user_id == self.BOT_ID:
            await self.coordinator.handle_karuta_reaction(payload)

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
        for task in self._tasks:
            if not task.done():
                task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        if not self.is_closed():
            await self.close()
