import asyncio
import random
import re
import time

import discord

from modules.bots.owo.daily import Daily
from modules.utils.component import Component
from modules.utils.logger import format_duration

SPAM_QUEST = [
    r"Say ['\"]owo['\"] [0-9,]+ times?!",
    r'[0-9,]+ xp from hunting and battling!',
    r'Manually hunt [0-9,]+ times?!',
    r'(?:Hunt|Find) [0-9,]+ .*?animals?[^!]*!',
    r'Battle [0-9,]+ times?!',
]

SINGLE_QUEST = SPAM_QUEST + [
    r'Gamble [0-9,]+ times?!',
    r'Use an (?:action|emote) command on someone [0-9,]+ times?!',
]

MULTI_QUEST = [
    r'Battle with a friend [0-9,]+ times?!',
    r'Receive a cookie from [0-9,]+ friends?!',
    r'Have a friend pray to you [0-9,]+ times?!',
    r'Have a friend curse you [0-9,]+ times?!',
    r'Have a friend use an (?:action|emote) command on you [0-9,]+ times?!',
]


class Quest:
    @staticmethod
    def is_single_quest(quest_text):
        return any(re.search(pattern, quest_text) for pattern in SINGLE_QUEST)

    @staticmethod
    def is_multi_quest(quest_text):
        return any(re.search(pattern, quest_text) for pattern in MULTI_QUEST)

    @staticmethod
    def quest_progress(client, message):
        if not client.doing_quest or not client.current_quest:
            return

        full_text = f'{message.content}\n{Component.text(message)}'
        if (
            f'🎉 | {client.user.mention}, Quest complete:' not in full_text
            and f'🎉 **|** {client.user.mention}, You completed a quest:' not in full_text
        ):
            return

        summary = ', '.join(client.current_quest)
        client.logger.info(f'Quest completed: {summary}')
        client.reset_quest_state()

    @staticmethod
    def _has_quest_log_header(message, user):
        text = Component.text(message)
        return user in text and 'Quest' in text

    @staticmethod
    async def _claim_quest(client, channel, message):
        button = next((item for item in Component.buttons(message) if item.custom_id == 'quests:claim' and not item.disabled), None)
        if button is None:
            return message

        waiter = asyncio.create_task(client.wait_for(
            'raw_message_edit',
            check=lambda raw: raw.message_id == message.id and getattr(raw, 'message', None) is not None,
            timeout=8,
        ))
        try:
            await button.click()
            client.logger.info('Claimed quest reward')
        except discord.HTTPException:
            waiter.cancel()
            await asyncio.gather(waiter, return_exceptions=True)
            client.logger.warning('Failed to claim quest reward')
            return message

        try:
            raw = await waiter
            return raw.message
        except asyncio.TimeoutError:
            try:
                return await channel.fetch_message(message.id)
            except discord.HTTPException:
                return message

    @staticmethod
    def _extract_quests(client, message):
        quests = []
        skipped = 0
        done_or_locked = 0

        for node in Component.nodes(message):
            content = getattr(node, 'content', None)
            if not content:
                continue
            for match in re.finditer(r'(?:^|\n)>\s*([^\n]+?)\n>\s*([^\n]*)', content):
                quest_text = match.group(1).strip()
                progress_line = match.group(2).strip()
                if not quest_text:
                    continue

                lower_quest = quest_text.lower()
                if 'locked' in lower_quest or '🔒' in quest_text or '✅' in quest_text or '✅' in progress_line:
                    done_or_locked += 1
                    continue

                progress = re.search(r'\[([\d,]+)\s*/\s*([\d,]+)\]', progress_line)
                if progress and progress.group(1) == progress.group(2):
                    done_or_locked += 1
                    continue

                if re.search(r'Defeat [0-9,]+ boss(?:es)?!', quest_text):
                    client.logger.info('Detected boss quest, enabling boss join')
                    client.config['boss'] = True
                    skipped += 1
                    continue

                if not (Quest.is_single_quest(quest_text) or Quest.is_multi_quest(quest_text)):
                    client.logger.warning(f'Unknown quest: {quest_text}')
                    skipped += 1
                    continue

                quests.append(quest_text)

        return list(dict.fromkeys(quests)), skipped, done_or_locked

    @staticmethod
    async def do_quest(client):
        if not client.can_run() or not client.config['quest']:
            return
        if client.doing_quest or client._quest_lock.locked():
            return
        if time.time() < client.cooldown_quest:
            return
        channel = client.current_channel
        if not channel:
            return

        async with client._quest_lock:
            if not client.can_run() or client.doing_quest or time.time() < client.cooldown_quest:
                return

            await channel.send(f'{client.prefix}q')
            client.logger.debug(f'Sent {client.prefix}q')

            try:
                message = await client.wait_for(
                    'message',
                    check=lambda item: (
                        client.is_owo_message(item, in_channel=True)
                        and item.components
                        and Quest._has_quest_log_header(item, client.user.mention)
                    ),
                    timeout=5,
                )

                message = await Quest._claim_quest(client, channel, message)
                quests, skipped, done_or_locked = Quest._extract_quests(client, message)
                client.quest_fetched = True

                if not quests:
                    if skipped > 0:
                        wait = random.randint(1800, 3600)
                        client.cooldown_quest = time.time() + wait
                        client.logger.info(f'No actionable quests ({skipped} skipped, retry in {format_duration(wait)})')
                        return
                    body = Component.text(message).lower()
                    if done_or_locked > 0 or any(key in body for key in ('all quests', 'next quest', 'locked', '🔒')):
                        wait = Daily.reset_time(client.reset_at)
                        client.cooldown_quest = time.time() + wait
                        client.logger.info(f'All quests done (next in {format_duration(wait)})')
                        return
                    client.cooldown_quest = time.time() + 1800
                    client.logger.warning('Quest log unreadable (set Quest Display to Text)')
                    return

                if len(client.clients) == 1:
                    quests = [quest for quest in quests if Quest.is_single_quest(quest)]
                    if not quests:
                        wait = Daily.reset_time(client.reset_at)
                        client.cooldown_quest = time.time() + wait
                        client.logger.warning(f'No solo quest available (next in {format_duration(wait)})')
                        return

                client.current_quest = quests
                client.doing_quest = True
                for quest in quests:
                    client.logger.info(f'Quest active: {quest}')
                    Quest.set_quest_flag(client, quest)
            except asyncio.TimeoutError:
                client.logger.warning('Quest response timeout')
            except Exception:
                client.logger.exception('Quest error')

    @staticmethod
    def set_spam_flags(client):
        client.quest_flags['owo'] = True
        client.quest_flags['hunt'] = True
        client.quest_flags['battle'] = True

    @staticmethod
    def set_quest_flag(client, quest_text):
        if any(re.search(pattern, quest_text) for pattern in SPAM_QUEST):
            Quest.set_spam_flags(client)
        elif re.search(r'Gamble [0-9,]+ times?!', quest_text):
            client.quest_flags['gamble'] = True
        elif re.search(r'Use an (?:action|emote) command on someone [0-9,]+ times?!', quest_text):
            client.quest_flags['action_someone'] = True
            client.interaction.ensure('action')
        elif re.search(r'Battle with a friend [0-9,]+ times?!', quest_text):
            client.quest_flags['battle_friend'] = True
            client.interaction.register(client, 'battle')
        elif re.search(r'Receive a cookie from [0-9,]+ friends?!', quest_text):
            client.quest_flags['cookie'] = True
            client.interaction.register(client, 'cookie')
        elif re.search(r'Have a friend pray to you [0-9,]+ times?!', quest_text):
            client.quest_flags['pray'] = True
            client.interaction.register(client, 'pray')
        elif re.search(r'Have a friend curse you [0-9,]+ times?!', quest_text):
            client.quest_flags['curse'] = True
            client.interaction.register(client, 'curse')
        elif re.search(r'Have a friend use an (?:action|emote) command on you [0-9,]+ times?!', quest_text):
            client.quest_flags['action_you'] = True
            client.interaction.register(client, 'action')
