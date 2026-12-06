import asyncio
import random
import time

from modules.bots.pokemeow.channel import Channel
from modules.bots.pokemeow.daily import Daily
from modules.bots.pokemeow.catchbot import Catchbot
from modules.bots.pokemeow.vote import Vote
from modules.bots.pokemeow.hunt import Hunt
from modules.bots.pokemeow.fish import Fish
from modules.utils.logger import format_duration


class TaskManager:
    def __init__(self, client):
        self.client = client
        self._tasks = []
        self._running = False

    async def start(self):
        if self._running:
            return
        self._running = True

        todo = []
        channels = self.client.config['channel']['ids']
        if channels and len(channels) > 1:
            todo.append(self._loop_channel)
        if self.client.config['daily']:
            todo.append(self._loop_daily)
        if self.client.config['catchbot']:
            todo.append(self._loop_catchbot)
        if self.client.config['vote']:
            todo.append(self._loop_vote)
        if self.client.config['hunt']['enabled']:
            todo.append(self._loop_hunt)
        if self.client.config['fish']['enabled']:
            todo.append(self._loop_fish)

        for coro_func in todo:
            await asyncio.sleep(random.uniform(2, 5))
            self._tasks.append(asyncio.create_task(coro_func()))

        self.client.logger.debug(f'Initialized {len(self._tasks)} background task(s)')

    async def stop(self):
        self._running = False
        for task in self._tasks:
            if not task.done():
                task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []
        self.client.logger.debug('Stopped all background tasks')

    async def _loop_channel(self):
        try:
            while self._running:
                channel = self.client.config['channel']
                if self.client.can_run() and len(channel['ids']) > 1:
                    cooldown = random.randint(int(channel['cooldown']['min']), int(channel['cooldown']['max']))
                    self.client.logger.debug(f'Next channel rotation in {format_duration(cooldown)}')
                    await asyncio.sleep(cooldown)
                    try:
                        await Channel.change_channel(self.client)
                    except Exception:
                        self.client.logger.exception('Channel rotation error')
                else:
                    await asyncio.sleep(random.uniform(30, 60))
        except asyncio.CancelledError:
            pass

    async def _loop_daily(self):
        try:
            while self._running:
                if self.client.can_run():
                    try:
                        await Daily.claim(self.client)
                    except Exception:
                        self.client.logger.exception('Daily error')
                await asyncio.sleep(random.uniform(30, 60))
        except asyncio.CancelledError:
            pass

    async def _loop_catchbot(self):
        try:
            while self._running:
                if self.client.can_run():
                    try:
                        await Catchbot.run(self.client)
                    except Exception:
                        self.client.logger.exception('Catchbot error')
                await asyncio.sleep(random.uniform(30, 60))
        except asyncio.CancelledError:
            pass

    async def _loop_vote(self):
        try:
            while self._running:
                if self.client.can_run():
                    try:
                        await Vote.vote(self.client)
                    except Exception:
                        self.client.logger.exception('Vote error')
                await asyncio.sleep(random.uniform(30, 60))
        except asyncio.CancelledError:
            pass

    async def _loop_hunt(self):
        try:
            while self._running:
                if self.client.can_run():
                    try:
                        await Hunt.run(self.client)
                    except Exception:
                        self.client.logger.exception('Hunt error')
                    remaining = self.client.cooldown_hunt - time.time()
                    await asyncio.sleep(max(0.5, remaining))
                else:
                    await asyncio.sleep(random.uniform(5, 10))
        except asyncio.CancelledError:
            pass

    async def _loop_fish(self):
        try:
            while self._running:
                if self.client.can_run() and not self.client.fish_disabled:
                    try:
                        await Fish.run(self.client)
                    except Exception:
                        self.client.logger.exception('Fish error')
                    if self.client.fish_disabled:
                        continue
                    remaining = self.client.cooldown_fish - time.time()
                    await asyncio.sleep(max(0.5, remaining))
                else:
                    await asyncio.sleep(random.uniform(5, 10))
        except asyncio.CancelledError:
            pass
