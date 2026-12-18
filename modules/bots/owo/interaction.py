import asyncio
import collections
import random
import time

import discord

from modules.bots.owo.daily import Daily
from modules.bots.owo.quest import Quest

FLAGS = {'pray': 'pray', 'curse': 'curse', 'battle': 'battle_friend', 'action': 'action_you', 'cookie': 'cookie'}

COOLDOWNS = {'pray': 305, 'curse': 305, 'battle': 16, 'action': 11}


class Interaction:
    def __init__(self, clients):
        self._clients = clients
        self._queue = collections.defaultdict(collections.deque)
        self._current = {}
        self._tasks = {}

    def ensure(self, kind):
        if kind in self._tasks:
            return

        if kind == 'action':
            task = self._worker_action()
        elif kind == 'cookie':
            task = self._worker_cookie()
        else:
            task = self._worker(kind)

        self._tasks[kind] = asyncio.create_task(task, name=f'owo_interaction_{kind}')

    def register(self, client, kind):
        queue = self._queue[kind]
        if client not in queue and self._current.get(kind) is not client:
            queue.append(client)
        self.ensure(kind)

    def unregister(self, client, kind):
        queue = self._queue.get(kind)
        if queue and client in queue:
            queue.remove(client)
        if self._current.get(kind) is client:
            self._advance(kind)

    def stop(self):
        for task in self._tasks.values():
            task.cancel()
        self._tasks.clear()

    def reset(self):
        self.stop()
        self._queue.clear()
        self._current.clear()

    def _needs(self, client, kind):
        flag = FLAGS[kind]
        return bool(client.quest_flags.get(flag)) and client.quest_targets.get(flag, 1) > 0

    def _advance(self, kind):
        self._current[kind] = None
        if kind == 'battle':
            for client in self._clients:
                client.block_battle = False

    async def _pick(self, kind):
        while True:
            queue = self._queue.get(kind)
            if queue:
                queue.rotate(-random.randrange(len(queue)))
                target = queue.popleft()
                self._current[kind] = target
                if kind == 'battle':
                    for client in self._clients:
                        client.block_battle = True
                return
            await asyncio.sleep(5)

    def _ready(self, sender, kind):
        return time.time() >= sender.interaction_cooldown.get(kind, 0)

    def _mark(self, sender, kind):
        cooldown = time.time() + COOLDOWNS[kind]
        if kind in ('pray', 'curse'):
            sender.interaction_cooldown['pray'] = cooldown
            sender.interaction_cooldown['curse'] = cooldown
            return
        sender.interaction_cooldown[kind] = cooldown

    def _command(self, kind, sender, target):
        if kind == 'battle':
            return f'{sender.prefix}b {target.user.mention}'
        return f'{sender.prefix}{kind} {target.user.id}'

    def _resolve_channel(self, sender, target, kind):
        channel = sender.current_channel
        if not channel or target is None:
            return channel
        target_channel = target.current_channel
        if kind == 'battle':
            if target.get_channel(channel.id) is not None:
                return channel
            if target_channel and sender.get_channel(target_channel.id) is not None:
                return target_channel
            return None
        if channel.guild and target.get_guild(channel.guild.id) is not None:
            return channel
        if target_channel and target_channel.guild and sender.get_guild(target_channel.guild.id) is not None:
            return target_channel
        return channel

    def _message_text(self, message):
        parts = [message.content or '']
        for embed in message.embeds:
            if embed.author and embed.author.name:
                parts.append(embed.author.name)
            if embed.title:
                parts.append(embed.title)
            if embed.description:
                parts.append(embed.description)
            if embed.footer and embed.footer.text:
                parts.append(embed.footer.text)
        return '\n'.join(parts)

    def _mentions(self, client, text):
        return any(
            marker and marker in text
            for marker in (client.nickname, client.user.name, client.user.mention, str(client.user.id))
        )

    def _matches_response(self, message, sender, target, channel, kind):
        if not sender.is_owo_message(message) or message.channel.id != channel.id:
            return False
        text = self._message_text(message)
        lower = text.lower()
        sender_mentioned = self._mentions(sender, text)
        other_mentioned = any(
            other is not sender and other is not target and self._mentions(other, text)
            for other in self._clients
        )
        if other_mentioned and not sender_mentioned:
            return False
        if 'slow down' in lower or 'you need to wait' in lower or 'must wait' in lower:
            return True
        if kind == 'cookie':
            return 'you got a cookie' in lower and (sender_mentioned or (target is not None and self._mentions(target, text)))
        if kind == 'battle':
            if 'active battle team' in lower:
                return sender_mentioned
            return sender_mentioned or (target is not None and self._mentions(target, text))
        return sender_mentioned

    def _matches_battle_start(self, message, sender, target, channel):
        if not sender.is_owo_message(message) or message.channel.id != channel.id:
            return False
        text = self._message_text(message)
        return 'goes into battle' in text.lower() and (
            self._mentions(sender, text) or (target is not None and self._mentions(target, text))
        )

    async def _send_and_confirm(self, sender, target, channel, command, kind):
        waiter = asyncio.create_task(sender.wait_for(
            'message',
            check=lambda message: self._matches_response(message, sender, target, channel, kind),
            timeout=5,
        ))
        sender.logger.debug(f'Sending {command}')
        try:
            await channel.send(command)
        except discord.HTTPException as error:
            waiter.cancel()
            await asyncio.gather(waiter, return_exceptions=True)
            sender.logger.warning(f'Failed to send {command} (HTTP {error.status})')
            return 'error'

        try:
            reply = await waiter
        except asyncio.TimeoutError:
            return 'timeout'

        lower = self._message_text(reply).lower()
        if 'slow down' in lower:
            return 'rate_limit'
        if 'active battle team' in lower:
            return 'no_team'
        if 'you need to wait' in lower or 'must wait' in lower:
            return 'wait'

        if kind == 'battle' and ('expires in' in lower or f'{sender.prefix}ab' in lower or 'owo ab' in lower):
            try:
                await sender.wait_for(
                    'message',
                    check=lambda message: self._matches_battle_start(message, sender, target, channel),
                    timeout=8,
                )
            except asyncio.TimeoutError:
                return 'timeout'

        sender.logger.info(f'Sent {command}')
        return 'ok'

    async def _cycle(self, kind, target):
        for sender in list(self._clients):
            if not self._needs(target, kind):
                return
            if sender is target or not sender.can_run() or not self._ready(sender, kind):
                continue
            channel = self._resolve_channel(sender, target, kind)
            if not channel:
                continue

            status = await self._send_and_confirm(sender, target, channel, self._command(kind, sender, target), kind)
            if status == 'ok':
                self._mark(sender, kind)
                Quest.record_progress(target, FLAGS[kind], 1)
            elif status == 'wait':
                self._mark(sender, kind)
            elif status == 'no_team':
                sender.interaction_cooldown['battle'] = time.time() + 1800
                sender.logger.warning('Battle friend skipped: no active battle team')

            await asyncio.sleep(random.uniform(2, 5))

    async def _worker(self, kind):
        try:
            while True:
                target = self._current.get(kind)
                if target is None:
                    await self._pick(kind)
                    continue
                if not self._needs(target, kind):
                    self._advance(kind)
                    await asyncio.sleep(1)
                    continue
                await self._cycle(kind, target)
                await asyncio.sleep(random.uniform(2, 5))
        except asyncio.CancelledError:
            pass

    async def _worker_action(self):
        try:
            while True:
                target = self._current.get('action')
                if target is not None and not self._needs(target, 'action'):
                    self._advance('action')
                    target = None
                if target is None and self._queue.get('action'):
                    target = self._queue['action'].popleft()
                    self._current['action'] = target

                senders = [client for client in self._clients if client is not target and client.quest_flags.get('action_someone') and client.can_run()]
                if target is not None:
                    senders = senders or [client for client in self._clients if client is not target and client.can_run()]
                    if target.quest_flags.get('action_someone') and target.can_run():
                        senders.append(target)

                if not senders:
                    await asyncio.sleep(5)
                    continue

                for sender in senders:
                    if not sender.can_run() or not self._ready(sender, 'action') or not sender.current_channel:
                        continue
                    recipient = target if target is not None and target is not sender else None
                    if recipient is not None and not self._needs(recipient, 'action') and not sender.quest_flags.get('action_someone'):
                        continue
                    partner = recipient or next((client for client in self._clients if client is not sender and client.can_run()), None)
                    subject = recipient.user if recipient is not None else (partner.user if partner is not None else sender.owo_bot)
                    if subject is None:
                        continue
                    channel = self._resolve_channel(sender, recipient or partner, 'action')
                    if not channel:
                        continue

                    command = f'{sender.prefix}{random.choice(sender.owo_actions)} {subject.mention}'
                    status = await self._send_and_confirm(sender, recipient, channel, command, 'action')
                    if status == 'ok':
                        self._mark(sender, 'action')
                        if recipient is not None:
                            Quest.record_progress(recipient, 'action_you', 1)
                        if sender.quest_flags.get('action_someone'):
                            Quest.record_progress(sender, 'action_someone', 1)
                    elif status == 'wait':
                        self._mark(sender, 'action')

                    if target is not None and not self._needs(target, 'action'):
                        self._advance('action')
                        target = None

                    await asyncio.sleep(random.uniform(2, 5))
                await asyncio.sleep(1)
        except asyncio.CancelledError:
            pass

    async def _worker_cookie(self):
        try:
            while True:
                pending = [client for client in self._clients if self._needs(client, 'cookie')]
                unfetched = [client for client in self._clients if client.config['quest'] and not client.quest_fetched]
                if not pending and (unfetched or not any(client.cookie_available for client in self._clients)):
                    await asyncio.sleep(30)
                    continue

                senders = [client for client in self._clients if client.can_run() and time.time() >= client.cooldown_cookie]
                if not senders:
                    first_client = next((client for client in self._clients if client is not None), None)
                    await asyncio.sleep(Daily.reset_time(first_client.reset_at if first_client else 0))
                    continue

                for sender in senders:
                    if not sender.can_run() or time.time() < sender.cooldown_cookie or not sender.current_channel:
                        continue
                    helpers = [client for client in self._clients if client is not sender and self._needs(client, 'cookie')]
                    if not sender.cookie_available and not helpers:
                        continue

                    partners = helpers or [client for client in self._clients if client is not sender and client.can_run()]
                    recipient = random.choice(partners) if partners else None
                    recipient_id = recipient.user.id if recipient is not None else (sender.owo_bot.id if sender.owo_bot else None)
                    channel = self._resolve_channel(sender, recipient, 'cookie')
                    if recipient_id is None or not channel:
                        continue

                    status = await self._send_and_confirm(sender, recipient, channel, f'{sender.prefix}cookie {recipient_id}', 'cookie')
                    if status in ('ok', 'wait'):
                        sender.cooldown_cookie = time.time() + Daily.reset_time(sender.reset_at)
                        sender.cookie_available = False
                    if status == 'ok' and recipient is not None and self._needs(recipient, 'cookie'):
                        Quest.record_progress(recipient, 'cookie', 1)

                    await asyncio.sleep(random.uniform(2, 5))

                await asyncio.sleep(30)
        except asyncio.CancelledError:
            pass
