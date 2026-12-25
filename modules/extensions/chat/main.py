import asyncio
import collections
import logging
import os
import random
import threading
import time

import discord
import emoji

from modules.utils import identity

logger = logging.getLogger('chat')

INVISIBLE_CHARS = ('ㅤ', '\u200b', '\u200c', '\u200d', '\u2060', '\ufeff')
REACTION_EMOJIS = tuple(
    value for value, data in emoji.EMOJI_DATA.items()
    if data['status'] == emoji.STATUS['fully_qualified']
)
MAX_ATTEMPTS = 3
HISTORY_LIMIT = 30
MULTI_TURN_DELAY = (2.0, 4.0)
SOLO_TURN_DELAY = (3.5, 6.0)
SIDE_ACTION_DELAY = (0.9, 1.9)
TYPING_DURATION = (0.6, 1.5)
ACCOUNT_MIN_GAP = (1.5, 2.6)


def format_duration(seconds):
    total = max(0, int(round(float(seconds))))
    hours, remainder = divmod(total, 3600)
    minutes, remaining_seconds = divmod(remainder, 60)
    parts = []
    if hours:
        parts.append(f'{hours}h')
    if minutes:
        parts.append(f'{minutes}m')
    if remaining_seconds or not parts:
        parts.append(f'{remaining_seconds}s')
    return ' '.join(parts)


def _preview(content):
    return content if len(content) <= 72 else f'{content[:69].rstrip()}...'


def read_config_lines(*paths):
    for path in paths:
        if not os.path.isfile(path):
            continue
        with open(path, encoding='utf-8') as handle:
            return [
                stripped
                for line in handle
                if (stripped := line.strip()) and not stripped.startswith('#')
            ]
    return []


def read_tokens():
    entries = []
    seen = set()
    for line in read_config_lines('data/extensions/chat/tokens.txt', 'tokens.txt'):
        token, source, payload = identity.parse_token_entry(line)
        if not token or token in seen:
            continue
        seen.add(token)
        entries.append((token, source, payload))
    return entries


def read_channels():
    lines = read_config_lines('data/extensions/chat/channels.txt', 'channels.txt')
    return [int(line) for line in dict.fromkeys(lines) if line.isdigit() and int(line) > 0]


def read_messages():
    for path in ('assets/messages.txt', 'messages.txt'):
        if not os.path.isfile(path):
            continue
        with open(path, encoding='utf-8') as handle:
            return [stripped[:2000] for line in handle if (stripped := line.strip())]
    return []


async def sleep_or_stop(async_stop, seconds):
    if seconds <= 0:
        return async_stop.is_set()
    try:
        await asyncio.wait_for(async_stop.wait(), timeout=seconds)
        return True
    except asyncio.TimeoutError:
        return False


class MessageDeck:
    def __init__(self, messages):
        self._source = tuple(messages)
        self._deck = []
        self._last_message = None
        self._lock = threading.Lock()

    def _refill(self):
        self._deck = list(self._source)
        random.shuffle(self._deck)
        if len(self._deck) > 1 and self._deck[-1] == self._last_message:
            swap_index = random.randrange(len(self._deck) - 1)
            self._deck[-1], self._deck[swap_index] = self._deck[swap_index], self._deck[-1]

    def next_message(self, exclude=None):
        with self._lock:
            if not self._deck:
                self._refill()
            if exclude is not None and len(self._source) > 1 and self._deck[-1] == exclude:
                alternatives = [index for index, item in enumerate(self._deck) if item != exclude]
                if not alternatives:
                    self._refill()
                    alternatives = [index for index, item in enumerate(self._deck) if item != exclude]
                if alternatives:
                    swap_index = random.choice(alternatives)
                    self._deck[-1], self._deck[swap_index] = self._deck[swap_index], self._deck[-1]
            selected = self._deck.pop()
            self._last_message = selected
            return selected


class ChatAccount(discord.Client):
    def __init__(self, index, client_source=None, client_identity_payload=None):
        super().__init__(chunk_guilds_at_startup=False)
        self.index = index
        self.client_source = client_source
        self.client_identity_payload = client_identity_payload
        self.logger = logger
        self.disabled = False
        self.ready = False
        self.ready_event = asyncio.Event()

        self._action_lock = asyncio.Lock()
        self._next_action_at = 0.0
        self._channel_ready_at = {}
        self._inaccessible_channels = set()
        self._no_reaction_channels = set()

    async def on_ready(self):
        if self.ready:
            self._inaccessible_channels.clear()
            self._no_reaction_channels.clear()
            self.logger.info('Reconnected')
            return
        self.ready = True
        self.logger = logging.getLogger(f'chat.{self.user.name}')
        self.logger.info('Ready')
        self.ready_event.set()

    async def close(self):
        task = self._connection._ready_task
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                self.logger.debug('Connection ready task cancelled')
            except Exception as error:
                self.logger.debug(f'Connection ready task failed: {error}')
        await super().close()
        self._connection.subscriptions._cancel()

    def ready_at(self, channel_id):
        return max(self._next_action_at, self._channel_ready_at.get(channel_id, 0.0))

    def _set_global_delay(self, seconds):
        target = time.time() + seconds
        if target > self._next_action_at:
            self._next_action_at = target

    def _set_channel_delay(self, channel_id, seconds):
        target = time.time() + seconds
        if target > self._channel_ready_at.get(channel_id, 0.0):
            self._channel_ready_at[channel_id] = target

    async def resolve_channel(self, channel_id):
        if channel_id in self._inaccessible_channels:
            return None
        channel = self.get_channel(channel_id)
        if channel is not None:
            return channel
        try:
            return await self.fetch_channel(channel_id)
        except discord.NotFound:
            self._inaccessible_channels.add(channel_id)
            return None
        except discord.Forbidden:
            self._inaccessible_channels.add(channel_id)
            return None

    async def _execute(self, channel_id, operation, async_stop, reaction_only=False):
        for attempt in range(1, MAX_ATTEMPTS + 1):
            if async_stop.is_set():
                return 'stopped', None
            if self.disabled:
                return 'account_disabled', None

            wait = self.ready_at(channel_id) - time.time()
            if wait > 0 and await sleep_or_stop(async_stop, wait):
                return 'stopped', None

            async with self._action_lock:
                if async_stop.is_set():
                    return 'stopped', None
                if self.disabled:
                    return 'account_disabled', None
                gap_wait = self.ready_at(channel_id) - time.time()
                if gap_wait > 0 and await sleep_or_stop(async_stop, gap_wait):
                    return 'stopped', None
                self._set_global_delay(random.uniform(*ACCOUNT_MIN_GAP))

                try:
                    result = await operation()
                    return 'ok', result
                except discord.RateLimited as error:
                    self._set_channel_delay(channel_id, error.retry_after)
                    self.logger.warning(
                        f'Rate limited in channel {channel_id}, waiting {format_duration(error.retry_after)}'
                    )
                    return 'throttled', None
                except discord.NotFound as error:
                    if error.code == 10008:
                        return 'message_not_found', None
                    self._inaccessible_channels.add(channel_id)
                    return 'channel_not_found', None
                except discord.Forbidden as error:
                    if error.code in (40001, 40002, 40003):
                        self.disabled = True
                        self.logger.error(f'Account restricted ({error.code}), disabling')
                        return 'account_disabled', None
                    if reaction_only:
                        if error.code != 90001:
                            self._no_reaction_channels.add(channel_id)
                        return 'reaction_blocked', None
                    self._inaccessible_channels.add(channel_id)
                    self.logger.warning(f'Cannot access channel {channel_id}, skipping channel')
                    return 'forbidden', None
                except discord.HTTPException as error:
                    if error.status == 401 or (error.status == 403 and error.code in (40001, 40002, 40003)):
                        self.disabled = True
                        self.logger.error(f'Account unauthorized (HTTP {error.status}), disabling')
                        return 'account_disabled', None
                    if error.status == 400 and error.code == 50035:
                        return 'invalid_target', None
                    if error.status == 429:
                        retry_after = float(getattr(error, 'retry_after', None) or (2 ** (attempt - 1)))
                        if error.code in (20016, 20028):
                            self._set_channel_delay(channel_id, retry_after + 0.5)
                            self.logger.debug(
                                f'Channel {channel_id} slowmode ({format_duration(retry_after)})'
                            )
                            return 'slowmode', None
                        self._set_channel_delay(channel_id, retry_after)
                        return 'throttled', None
                    if (error.status == 408 or error.status >= 500) and attempt < MAX_ATTEMPTS:
                        delay = (2 ** (attempt - 1)) + random.uniform(0.2, 0.8)
                        self.logger.warning(
                            f'Server error (HTTP {error.status}) in channel {channel_id}, '
                            f'retry {attempt}/{MAX_ATTEMPTS} in {format_duration(delay)}'
                        )
                        if await sleep_or_stop(async_stop, delay):
                            return 'stopped', None
                        continue
                    self.logger.warning(f'Action failed in channel {channel_id} (HTTP {error.status})')
                    return 'failed', None
                except Exception as error:
                    if attempt >= MAX_ATTEMPTS:
                        self.logger.warning(f'Network error in channel {channel_id}: {error}')
                        return 'failed', None
                    delay = (2 ** (attempt - 1)) + random.uniform(0.2, 0.8)
                    self.logger.warning(
                        f'Action error in channel {channel_id} ({error}), '
                        f'retry {attempt}/{MAX_ATTEMPTS} in {format_duration(delay)}'
                    )
                    if await sleep_or_stop(async_stop, delay):
                        return 'stopped', None
        return 'failed', None

    async def send_chat(self, channel_id, content, async_stop, reply_message_id=None):
        content = random.choice(INVISIBLE_CHARS) + content
        channel = await self.resolve_channel(channel_id)
        if channel is None:
            return 'forbidden', None

        if random.random() < 0.6 and self.ready_at(channel_id) <= time.time():
            try:
                async with channel.typing():
                    if await sleep_or_stop(async_stop, random.uniform(*TYPING_DURATION)):
                        return 'stopped', None
            except Exception as error:
                self.logger.debug(f'Typing unavailable in channel {channel_id}: {error}')

        if reply_message_id is not None:
            mention_author = random.random() < 0.35
            partial = channel.get_partial_message(reply_message_id)
            status, sent = await self._execute(
                channel_id,
                lambda: partial.reply(content, mention_author=mention_author),
                async_stop,
            )
            if status == 'ok':
                self.logger.debug(f'Replied in {channel_id}: {_preview(content)}')
                return 'sent', sent
            if status not in ('invalid_target', 'message_not_found'):
                return status, None

        status, sent = await self._execute(channel_id, lambda: channel.send(content), async_stop)
        if status == 'ok':
            self.logger.debug(f'Sent to {channel_id}: {_preview(content)}')
            return 'sent', sent
        return status, None

    async def edit_chat(self, channel_id, message_id, new_content, async_stop):
        new_content = random.choice(INVISIBLE_CHARS) + new_content
        channel = await self.resolve_channel(channel_id)
        if channel is None:
            return 'forbidden'
        partial = channel.get_partial_message(message_id)
        status, _ = await self._execute(
            channel_id,
            lambda: partial.edit(content=new_content),
            async_stop,
        )
        if status == 'ok':
            self.logger.debug(f'Edited message in {channel_id}: {_preview(new_content)}')
        return status

    async def delete_chat(self, channel_id, message_id, async_stop):
        channel = await self.resolve_channel(channel_id)
        if channel is None:
            return 'forbidden'
        partial = channel.get_partial_message(message_id)
        status, _ = await self._execute(channel_id, partial.delete, async_stop)
        if status == 'ok':
            self.logger.debug(f'Deleted message in {channel_id}')
        return status

    async def add_chat_reaction(self, channel_id, message_id, emoji, async_stop):
        channel = await self.resolve_channel(channel_id)
        if channel is None:
            return 'forbidden'
        partial = channel.get_partial_message(message_id)
        status, _ = await self._execute(
            channel_id,
            lambda: partial.add_reaction(emoji),
            async_stop,
            reaction_only=True,
        )
        if status == 'ok':
            self.logger.debug(f'Reacted {emoji} in {channel_id}')
        return status

    async def remove_chat_reaction(self, channel_id, message_id, emoji, async_stop):
        if self.user is None:
            return 'failed'
        channel = await self.resolve_channel(channel_id)
        if channel is None:
            return 'forbidden'
        partial = channel.get_partial_message(message_id)
        status, _ = await self._execute(
            channel_id,
            lambda: partial.remove_reaction(emoji, self.user),
            async_stop,
            reaction_only=True,
        )
        if status == 'ok':
            self.logger.debug(f'Removed reaction {emoji} in {channel_id}')
        return status


def _pick_reply_entry(history, speaker, solo):
    if not history:
        return None
    probability = 0.15 if solo else 0.35
    if random.random() >= probability:
        return None
    recent = list(history)[-6:]
    others = [entry for entry in recent if entry['account'] is not speaker]
    pool = others if others else recent
    weights = list(range(1, len(pool) + 1))
    return random.choices(pool, weights=weights, k=1)[0]


async def _try_reaction_turn(channel_id, members, history, async_stop):
    if not history:
        return None
    now = time.time()
    reactors = [
        account for account in members
        if channel_id not in account._no_reaction_channels and account.ready_at(channel_id) <= now + 0.5
    ]
    if not reactors:
        return None

    recent = list(history)[-8:]
    if random.random() < 0.15:
        removable = [
            (entry, account, emoji)
            for entry in recent
            for account in reactors
            for owner_index, emoji in entry['reactions']
            if owner_index == account.index
        ]
        if removable:
            entry, reactor, emoji = random.choice(removable)
            status = await reactor.remove_chat_reaction(channel_id, entry['message_id'], emoji, async_stop)
            if status == 'ok':
                entry['reactions'].discard((reactor.index, emoji))
            elif status == 'message_not_found' and entry in history:
                history.remove(entry)
            return status

    candidates = list(recent)
    random.shuffle(candidates)
    for entry in candidates:
        preferred = [account for account in reactors if account is not entry['account']] or reactors
        reactor = random.choice(preferred)
        available_emojis = [
            emoji for emoji in REACTION_EMOJIS
            if (reactor.index, emoji) not in entry['reactions']
        ]
        if not available_emojis:
            continue
        emoji = random.choice(available_emojis)
        status = await reactor.add_chat_reaction(channel_id, entry['message_id'], emoji, async_stop)
        if status == 'ok':
            entry['reactions'].add((reactor.index, emoji))
        elif status == 'message_not_found' and entry in history:
            history.remove(entry)
        return status
    return None


async def _try_edit_turn(channel_id, members, history, message_deck, async_stop):
    now = time.time()
    editable = [
        entry for entry in list(history)[-6:]
        if not entry['edited']
        and entry['account'] in members
        and entry['account'].ready_at(channel_id) <= now + 0.5
    ]
    if not editable:
        return None

    entry = random.choice(editable)
    new_content = message_deck.next_message(exclude=entry['content'])
    status = await entry['account'].edit_chat(
        channel_id, entry['message_id'], new_content, async_stop
    )
    if status == 'ok':
        entry['content'] = new_content
        entry['edited'] = True
    elif status == 'message_not_found' and entry in history:
        history.remove(entry)
    return status


async def _try_delete_turn(channel_id, members, history, async_stop):
    if len(history) < 3:
        return None
    now = time.time()
    deletable = [
        entry for entry in list(history)[-6:]
        if entry['account'] in members and entry['account'].ready_at(channel_id) <= now + 0.5
    ]
    if not deletable:
        return None

    entry = random.choice(deletable)
    if entry in history:
        history.remove(entry)
    return await entry['account'].delete_chat(channel_id, entry['message_id'], async_stop)


async def _run_turn(channel_id, state, members, message_deck, async_stop, speaker):
    history = state['history']
    roll = random.random()
    side_status = None
    if roll < 0.14:
        async with state['history_lock']:
            side_status = await _try_reaction_turn(channel_id, members, history, async_stop)
    elif roll < 0.22:
        async with state['history_lock']:
            side_status = await _try_edit_turn(channel_id, members, history, message_deck, async_stop)
    elif roll < 0.28:
        async with state['history_lock']:
            side_status = await _try_delete_turn(channel_id, members, history, async_stop)

    if side_status is not None:
        if side_status in ('stopped', 'channel_not_found'):
            return side_status
        return 'stopped' if await sleep_or_stop(async_stop, random.uniform(*SIDE_ACTION_DELAY)) else None

    if speaker.disabled:
        return None

    async with state['history_lock']:
        reply_entry = _pick_reply_entry(history, speaker, solo=(len(members) == 1))
    reply_message_id = reply_entry['message_id'] if reply_entry is not None else None
    content = message_deck.next_message()
    outcome, sent_message = await speaker.send_chat(
        channel_id, content, async_stop, reply_message_id=reply_message_id
    )

    if outcome in ('stopped', 'channel_not_found'):
        return outcome
    if outcome in ('forbidden', 'account_disabled', 'slowmode'):
        return None
    if outcome != 'sent':
        return 'stopped' if await sleep_or_stop(async_stop, random.uniform(2.0, 4.0)) else None

    async with state['history_lock']:
        if sent_message is not None:
            history.append({
                'message_id': sent_message.id,
                'account': speaker,
                'content': content,
                'edited': False,
                'reactions': set(),
            })
    delay_bounds = MULTI_TURN_DELAY if len(members) > 1 else SOLO_TURN_DELAY
    return 'stopped' if await sleep_or_stop(async_stop, random.uniform(*delay_bounds)) else None


def _pick_channel_for_account(account, channel_deck, ready_channels, now):
    if not channel_deck:
        channel_deck.extend(ready_channels)
        random.shuffle(channel_deck)

    accessible = [
        channel_id for channel_id in channel_deck
        if channel_id not in account._inaccessible_channels
    ]
    if not accessible:
        return None

    immediate = [
        channel_id for channel_id in accessible
        if account.ready_at(channel_id) <= now
    ]
    channel_id = immediate[0] if immediate else min(
        accessible,
        key=lambda candidate: account.ready_at(candidate),
    )
    channel_deck.remove(channel_id)
    return channel_id


def _refresh_members(states, accounts):
    members_by_channel = {}
    for channel_id in list(states):
        members = [
            account for account in accounts
            if not account.disabled and channel_id not in account._inaccessible_channels
        ]
        if members:
            members_by_channel[channel_id] = members
        else:
            logger.warning(f'No active accounts remaining for channel {channel_id}')
            del states[channel_id]
    return members_by_channel


async def _wait_for_ready(members_by_channel, async_stop):
    now = time.time()
    ready = [
        channel_id for channel_id, members in members_by_channel.items()
        if any(account.ready_at(channel_id) <= now for account in members)
    ]
    if ready:
        return ready

    soonest = min(
        account.ready_at(channel_id)
        for channel_id, members in members_by_channel.items()
        for account in members
    )
    if await sleep_or_stop(async_stop, soonest - now):
        return None
    return []


def _assign_wave(accounts, ready_channels, channel_deck, now):
    channel_deck[:] = [channel_id for channel_id in channel_deck if channel_id in ready_channels]
    assignments = []
    for account in accounts:
        if account.disabled:
            continue
        channel_id = _pick_channel_for_account(account, channel_deck, ready_channels, now)
        if channel_id is not None:
            assignments.append((channel_id, account))
    return assignments


async def _run_wave(assignments, states, members_by_channel, message_deck, async_stop):
    tasks = [
        asyncio.create_task(
            _run_turn(
                channel_id,
                states[channel_id],
                members_by_channel[channel_id],
                message_deck,
                async_stop,
                account,
            ),
            name=f'chat_turn_{account.index}_{channel_id}',
        )
        for channel_id, account in assignments
    ]
    statuses = await asyncio.gather(*tasks)
    if 'stopped' in statuses:
        return 'stopped'

    missing_channels = {
        channel_id
        for (channel_id, _), status in zip(assignments, statuses)
        if status == 'channel_not_found'
    }
    for channel_id in missing_channels:
        logger.error(f'Channel {channel_id} not found, skipping channel')
        del states[channel_id]
    return None


async def run_chat(channel_ids, accounts, message_deck, async_stop):
    if await sleep_or_stop(async_stop, random.uniform(0.2, 1.5)):
        return

    states = {
        channel_id: {
            'history': collections.deque(maxlen=HISTORY_LIMIT),
            'history_lock': asyncio.Lock(),
        }
        for channel_id in channel_ids
    }
    channel_deck = []

    while states and not async_stop.is_set():
        members_by_channel = _refresh_members(states, accounts)
        if not states:
            return

        ready_channels = await _wait_for_ready(members_by_channel, async_stop)
        if ready_channels is None:
            return
        if not ready_channels:
            continue

        assignments = _assign_wave(accounts, ready_channels, channel_deck, time.time())
        if not assignments:
            continue

        if await _run_wave(assignments, states, members_by_channel, message_deck, async_stop) == 'stopped':
            return


async def _connect_account(account, token, index):
    try:
        await account.start(token)
    except asyncio.CancelledError:
        return
    except discord.LoginFailure:
        logger.error(f'Account #{index} login failed: invalid token')
    except discord.ConnectionClosed as error:
        if error.code == 4004:
            logger.error(f'Account #{index} gateway authentication failed (4004)')
        else:
            logger.error(f'Account #{index} gateway closed ({error.code}): {error.reason}')
    except Exception as error:
        logger.error(f'Account #{index} client error: {error}')
    finally:
        account.ready_event.set()
        if not account.is_closed():
            await _close_account(account)


async def _close_account(account):
    try:
        await account.close()
    except Exception:
        logger.exception(f'Account #{account.index} failed to close client')


async def _bridge_stop(stop_event, async_stop):
    await asyncio.to_thread(stop_event.wait)
    async_stop.set()


async def _await_or_stop(tasks, async_stop):
    if not tasks:
        return
    group = asyncio.gather(*tasks, return_exceptions=True)
    stop_waiter = asyncio.create_task(async_stop.wait(), name='chat_stop_waiter')
    try:
        done, _ = await asyncio.wait((group, stop_waiter), return_when=asyncio.FIRST_COMPLETED)
        if stop_waiter in done and not group.done():
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        if not stop_waiter.done():
            stop_waiter.cancel()
            await asyncio.gather(stop_waiter, return_exceptions=True)


async def _main_async(stop_event):
    identity.patch_discord_library()
    tokens = read_tokens()
    channels = read_channels()
    if not tokens:
        logger.debug('No accounts configured')
        return
    if not channels:
        logger.warning('No channels configured in data/extensions/chat/channels.txt')
        return

    messages = read_messages()
    if not messages:
        logger.error('No messages found in assets/messages.txt')
        return

    logger.info(f'Connecting {len(tokens)} account(s) across {len(channels)} channel(s)')
    async_stop = asyncio.Event()
    bridge_task = asyncio.create_task(_bridge_stop(stop_event, async_stop), name='chat_stop_bridge')
    candidates = [
        ChatAccount(index, client_source=source, client_identity_payload=payload)
        for index, (_, source, payload) in enumerate(tokens, 1)
    ]
    connect_tasks = [
        asyncio.create_task(_connect_account(account, token, index), name=f'chat_account_{index}')
        for index, (account, (token, _, _)) in enumerate(zip(candidates, tokens), 1)
    ]

    try:
        ready_tasks = [
            asyncio.create_task(account.ready_event.wait(), name=f'chat_ready_{account.index}')
            for account in candidates
        ]
        await _await_or_stop(ready_tasks, async_stop)
        if async_stop.is_set():
            return

        accounts = [account for account in candidates if account.ready and not account.disabled]
        if not accounts:
            return

        message_deck = MessageDeck(messages)
        chat_task = asyncio.create_task(
            run_chat(channels, accounts, message_deck, async_stop),
            name='chat_channels',
        )
        await _await_or_stop([chat_task], async_stop)
    finally:
        async_stop.set()
        stop_event.set()
        if not bridge_task.done():
            bridge_task.cancel()
        await asyncio.gather(bridge_task, return_exceptions=True)
        await asyncio.gather(*(
            _close_account(account)
            for account in candidates
            if not account.is_closed()
        ))
        for task in connect_tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*connect_tasks, return_exceptions=True)


def main(stop_event=None):
    stop_event = stop_event or threading.Event()
    asyncio.run(_main_async(stop_event))


if __name__ == '__main__':
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s [%(levelname)s] [%(name)s] %(message)s',
        datefmt='%H:%M:%S',
    )
    event = threading.Event()
    try:
        main(event)
    except KeyboardInterrupt:
        event.set()
