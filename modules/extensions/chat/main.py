import asyncio
import logging
import os
import random
import threading
import time

import discord

logger = logging.getLogger('chat')

MAX_ATTEMPTS = 3
MULTI_TURN_DELAY = (2.5, 4.5)
SOLO_TURN_DELAY = (4.0, 6.5)
ACCOUNT_MIN_GAP = (1.8, 3.0)
PLACEHOLDER_TOKENS = {'token', 'DISCORD_TOKEN_HERE'}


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
    lines = read_config_lines('data/extensions/chat/tokens.txt', 'tokens.txt')
    return list(dict.fromkeys(line for line in lines if line not in PLACEHOLDER_TOKENS))


def read_channels():
    lines = read_config_lines('data/extensions/chat/channels.txt', 'channels.txt')
    return list(dict.fromkeys(line for line in lines if line.isdigit()))


def read_messages():
    for path in ('assets/messages.txt', 'messages.txt'):
        if not os.path.isfile(path):
            continue
        with open(path, encoding='utf-8') as handle:
            return [stripped[:2000] for line in handle if (stripped := line.strip())]
    return []


class MessageDeck:
    def __init__(self, messages):
        self._source = tuple(messages)
        self._deck = []
        self._last_message = None
        self._lock = threading.Lock()

    def next_message(self):
        with self._lock:
            if not self._deck:
                self._deck = list(self._source)
                random.shuffle(self._deck)
                if len(self._deck) > 1 and self._deck[-1] == self._last_message:
                    swap_index = random.randrange(len(self._deck) - 1)
                    self._deck[-1], self._deck[swap_index] = self._deck[swap_index], self._deck[-1]
            selected = self._deck.pop()
            self._last_message = selected
            return selected


class ChatAccount(discord.Client):
    def __init__(self, index):
        super().__init__(chunk_guilds_at_startup=False)
        self.index = index
        self.user_id = None
        self.username = None
        self.logger = logger
        self.disabled = False
        self.ready = False
        self.ready_event = asyncio.Event()

        self._send_lock = asyncio.Lock()
        self._next_send_at = 0.0
        self._channel_ready_at = {}

    async def on_ready(self):
        if self.ready:
            self.logger.info('Reconnected')
            return
        self.ready = True
        self.user_id = str(self.user.id)
        self.username = self.user.name
        self.logger = logging.getLogger(f'chat.{self.username}')
        self.logger.info('Ready')
        self.ready_event.set()

    def ready_at(self, channel_id):
        return max(self._next_send_at, self._channel_ready_at.get(channel_id, 0.0))

    def _set_global_delay(self, seconds):
        target = time.time() + seconds
        if target > self._next_send_at:
            self._next_send_at = target

    def _set_channel_delay(self, channel_id, seconds):
        target = time.time() + seconds
        if target > self._channel_ready_at.get(channel_id, 0.0):
            self._channel_ready_at[channel_id] = target

    async def send_message(self, channel_id, content, stop_event):
        for attempt in range(1, MAX_ATTEMPTS + 1):
            if stop_event.is_set():
                return 'stopped'
            if self.disabled:
                return 'account_disabled'

            wait = self.ready_at(channel_id) - time.time()
            if wait > 0 and await wait_for_stop(stop_event, wait):
                return 'stopped'

            async with self._send_lock:
                if stop_event.is_set():
                    return 'stopped'
                if self.disabled:
                    return 'account_disabled'
                gap_wait = self.ready_at(channel_id) - time.time()
                if gap_wait > 0 and await wait_for_stop(stop_event, gap_wait):
                    return 'stopped'
                self._set_global_delay(random.uniform(*ACCOUNT_MIN_GAP))
                try:
                    channel = self.get_channel(int(channel_id))
                    if channel is None:
                        channel = await self.fetch_channel(int(channel_id))
                    await channel.send("ㅤ" + content)
                except discord.NotFound:
                    return 'channel_not_found'
                except discord.Forbidden:
                    self.logger.warning(f'Cannot access channel {channel_id}, skipping channel')
                    return 'forbidden'
                except discord.RateLimited as error:
                    delay = error.retry_after
                    self._set_channel_delay(channel_id, delay)
                    self.logger.warning(f'Rate limited in channel {channel_id}, waiting {format_duration(delay)}')
                    return 'throttled'
                except discord.HTTPException as error:
                    if error.status == 401 or (error.status == 403 and error.code in (40002, 40003)):
                        self.disabled = True
                        self.logger.error(
                            f'Account unauthorized or restricted (HTTP {error.status}), disabling'
                        )
                        return 'account_disabled'
                    if error.status == 429:
                        retry_after = float(error.json.get('retry_after') or (2 ** (attempt - 1)))
                        if error.code == 20016:
                            self._set_channel_delay(channel_id, retry_after + 0.5)
                            self.logger.debug(
                                f'Channel {channel_id} slowmode ({format_duration(retry_after)})'
                            )
                            return 'slowmode'
                        self._set_channel_delay(channel_id, retry_after)
                        return 'throttled'
                    if error.status == 408 or error.status >= 500:
                        if attempt < MAX_ATTEMPTS:
                            delay = (2 ** (attempt - 1)) + random.uniform(0.2, 0.8)
                            self.logger.warning(
                                f'Server error (HTTP {error.status}) in channel {channel_id}, '
                                f'retry {attempt}/{MAX_ATTEMPTS} in {format_duration(delay)}'
                            )
                            if await wait_for_stop(stop_event, delay):
                                return 'stopped'
                            continue
                    self.logger.warning(f'Failed to send in channel {channel_id} (HTTP {error.status})')
                    return 'failed'
                except Exception as error:
                    if attempt >= MAX_ATTEMPTS:
                        self.logger.warning(f'Network error in channel {channel_id}: {error}')
                        return 'failed'
                    delay = (2 ** (attempt - 1)) + random.uniform(0.2, 0.8)
                    self.logger.warning(
                        f'Send error in channel {channel_id} ({error}), '
                        f'retry {attempt}/{MAX_ATTEMPTS} in {format_duration(delay)}'
                    )
                    if await wait_for_stop(stop_event, delay):
                        return 'stopped'
                    continue

            preview = content if len(content) <= 72 else f'{content[:69].rstrip()}...'
            self.logger.debug(f'Sent to {channel_id}: {preview}')
            return 'sent'

        return 'failed'


async def wait_for_stop(stop_event, seconds):
    deadline = time.time() + max(0.0, seconds)
    while not stop_event.is_set():
        remaining = deadline - time.time()
        if remaining <= 0:
            return False
        await asyncio.sleep(min(remaining, 0.25))
    return True


async def _pick_next_speaker(deck, members, last_speaker, channel_id, stop_event):
    now = time.time()
    preferred = [account for account in deck if len(members) == 1 or account is not last_speaker] or list(deck)
    ready_now = next((account for account in preferred if account.ready_at(channel_id) <= now), None)
    if ready_now is not None:
        deck.remove(ready_now)
        return ready_now

    soonest = min(preferred, key=lambda account: account.ready_at(channel_id))
    wait = soonest.ready_at(channel_id) - now
    if wait > 0 and await wait_for_stop(stop_event, wait):
        return None
    deck.remove(soonest)
    return soonest


async def run_channel(channel_id, accounts, message_deck, stop_event):
    if await wait_for_stop(stop_event, random.uniform(0.2, 1.5)):
        return

    members = list(accounts)
    deck = []
    last_speaker = None

    while not stop_event.is_set():
        members = [account for account in members if not account.disabled]
        if not members:
            logger.warning(f'No active accounts remaining for channel {channel_id}')
            return

        deck = [account for account in deck if account in members]
        if not deck:
            deck = list(members)
            random.shuffle(deck)
            if len(deck) > 1 and deck[0] is last_speaker:
                swap_index = random.randrange(1, len(deck))
                deck[0], deck[swap_index] = deck[swap_index], deck[0]

        speaker = await _pick_next_speaker(deck, members, last_speaker, channel_id, stop_event)
        if speaker is None or stop_event.is_set():
            return
        if speaker.disabled:
            continue

        outcome = await speaker.send_message(channel_id, message_deck.next_message(), stop_event)
        if outcome == 'stopped':
            return
        if outcome == 'channel_not_found':
            logger.error(f'Channel {channel_id} not found, stopping channel worker')
            return
        if outcome == 'forbidden':
            if speaker in members:
                members.remove(speaker)
            continue
        if outcome == 'account_disabled':
            continue
        if outcome == 'slowmode':
            if len(members) > 1 and await wait_for_stop(stop_event, random.uniform(0.5, 1.2)):
                return
            continue
        if outcome == 'sent':
            last_speaker = speaker
            delay_bounds = MULTI_TURN_DELAY if len(members) > 1 else SOLO_TURN_DELAY
            if await wait_for_stop(stop_event, random.uniform(*delay_bounds)):
                return
            continue
        if await wait_for_stop(stop_event, random.uniform(2.0, 4.0)):
            return


async def _connect_account(account, token, index):
    try:
        await account.start(token)
    except asyncio.CancelledError:
        pass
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


async def _wait_for_stop(stop_event):
    while not stop_event.is_set():
        await asyncio.sleep(0.25)


async def _main_async(stop_event):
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
    candidates = [ChatAccount(index) for index in range(1, len(tokens) + 1)]
    connect_tasks = [
        asyncio.create_task(_connect_account(account, token, index), name=f'chat_account_{index}')
        for index, (account, token) in enumerate(zip(candidates, tokens), 1)
    ]
    try:
        ready_group = asyncio.gather(*(account.ready_event.wait() for account in candidates))
        stop_task = asyncio.create_task(_wait_for_stop(stop_event), name='chat_stop')
        done, _ = await asyncio.wait((ready_group, stop_task), return_when=asyncio.FIRST_COMPLETED)

        if stop_task in done:
            ready_group.cancel()
            try:
                await ready_group
            except asyncio.CancelledError:
                pass
            for task in connect_tasks:
                task.cancel()
            return

        stop_task.cancel()
        try:
            await stop_task
        except asyncio.CancelledError:
            pass

        accounts = [account for account in candidates if account.ready]
        if not accounts or stop_event.is_set():
            return

        message_deck = MessageDeck(messages)
        channel_tasks = [
            asyncio.create_task(
                run_channel(channel_id, accounts, message_deck, stop_event),
                name=f'chat_channel_{channel_id}',
            )
            for channel_id in channels
        ]
        channel_group = asyncio.gather(*channel_tasks)
        stop_task = asyncio.create_task(_wait_for_stop(stop_event), name='chat_stop')
        done, _ = await asyncio.wait((channel_group, stop_task), return_when=asyncio.FIRST_COMPLETED)

        if stop_task in done:
            channel_group.cancel()
            try:
                await channel_group
            except asyncio.CancelledError:
                pass
        else:
            stop_task.cancel()
            try:
                await stop_task
            except asyncio.CancelledError:
                pass
            try:
                await channel_group
            except Exception:
                logger.exception('Chat channel worker failed')
    finally:
        await asyncio.gather(*(
            _close_account(account)
            for account in candidates
            if not account.is_closed()
        ))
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
