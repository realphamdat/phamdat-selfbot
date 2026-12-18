import asyncio
import random
import re
import time

from modules.bots.owo.daily import Daily
from modules.utils.component import Component
from modules.utils.logger import format_duration

QUEST_SPECS = (
    ('owo', r"Say ['\"]owo['\"].*?!", r'\bsay\b.*\bowo\b'),
    ('hunt', r'Manually hunt [\d,]+ times?!', r'\bmanually hunt\b'),
    ('find_animal', r'(?:Hunt|Find) [\d,]+ .*?animals?[^!]*!', r'\bfind\b.*\banimals?\b'),
    ('battle_xp', r'[\d,]+ xp from hunting and battling!', r'\bbattle xp\b'),
    ('battle_friend', r'Battle with a friend [\d,]+ times?!', r'\bbattle with a friend\b'),
    ('battle', r'^Battle [\d,]+ times?!', r'\bbattle\b'),
    ('gamble', r'Gamble [\d,]+ times?!', r'\bgamble\b'),
    ('action_someone', r'Use an (?:action|emote) command on someone [\d,]+ times?!', r'\bsend an action\b'),
    ('cookie', r'Receive a cookie from [\d,]+ friends?!', r'\breceive cookies?\b'),
    ('pray', r'Have a friend pray to you [\d,]+ times?!', r'\breceive prayers?\b'),
    ('curse', r'Have a friend curse you [\d,]+ times?!', r'\breceive curses?\b'),
    ('action_you', r'Have a friend use an (?:action|emote) command on you [\d,]+ times?!', r'\breceive an action\b'),
    ('boss', r'Defeat [\d,]+ boss(?:es)?!', r'\bdefeat boss'),
)

HELP_KINDS = {
    'battle_friend': 'battle',
    'cookie': 'cookie',
    'pray': 'pray',
    'curse': 'curse',
    'action_you': 'action',
}

ANIMAL_RANKS = {
    'common', 'uncommon', 'rare', 'epic', 'special',
    'mythical', 'mythic', 'gem', 'legendary', 'fabled', 'distorted', 'hidden',
}

RANK_EMOJIS = {
    rank: tokens.split()
    for rank, tokens in {
        'distorted': '<a:glitchzebra:727735573246247045> <a:glitchflamingo:726699199051333643> <a:glitchraccoon:727736031058853969> <a:glitchotter:726699199592398898> <a:glitchparrot:727735572667564034>',
        'hidden': '<a:hlizard:459203643732918283> <a:hsnake:459203694878130177> <a:hsquid:459204137264087061> <a:hmonkey:459203661407453184> <a:hkoala:459203626766958612>',
        'fabled': '<a:dwolf:435592220758769684> <a:dgorilla:438842240865927180> <a:dfrog:435592209883070474> <a:deagle:438844624887480320> <a:dboar:438847718459179018>',
        'legendary': '<a:gsquid:417968419984375808> <a:gowl:418284974593277954> <a:gfox:418291892376305664> <a:glion:418289164736528404> <a:gdeer:418290217989046274>',
        'gem': '<a:gspider:510023576775032844> <a:gshrimp:510023577295388672> <a:gpanda:510023577320292353> <a:gfish:510023576892473364> <a:gcamel:510023576573837322>',
        'mythical': ':dove: :ghost: :snowman2: :unicorn: :dragon: 🕊 👻 ⛄ 🦄 🐉',
        'epic': ':whale: :elephant: :penguin: :tiger2: :crocodile: 🐳 🐘 🐧 🐯 🐊',
        'rare': ':cat2: :dog2: :cow2: :pig2: :sheep: 🐈 🐕 🐄 🐖 🐑',
        'uncommon': ':chipmunk: :rabbit2: :rooster: :mouse: :mouse2: :baby_chick: 🐿 🐇 🐓 🐁 🐤 🐣',
        'common': ':butterfly: :lady_beetle: :beetle: :bug: :bee: :snail: 🦋 🐞 🪲 🐛 🐝 🐌',
    }.items()
}


class Quest:
    @staticmethod
    def _quest_due(client):
        now = time.time()
        if client.doing_quest:
            return bool(client.quest_sync_at and now >= client.quest_sync_at)
        return now >= client.cooldown_quest

    @staticmethod
    def _has_quest_log_header(message, user):
        text = Component.text(message)
        return user in text and 'Quest' in text

    @staticmethod
    def _find_claim_button(message):
        return next(
            (button for button in Component.buttons(message) if button.custom_id == 'quests:claim' and not button.disabled),
            None,
        )

    @staticmethod
    def _normalize_rank(rank):
        lower = rank.lower()
        return 'mythical' if lower == 'mythic' else lower

    @staticmethod
    def _extract_rank(description, title):
        match = re.search(
            r'(?:Hunt|Find)\s+[\d,]+\s+(?:<a?:(\w+):\d+>\s*)?\*{0,2}([a-z]+)\*{0,2}\s+animals?',
            description,
            re.IGNORECASE,
        )
        if match:
            for group in match.groups():
                if group and group.lower() in ANIMAL_RANKS:
                    return Quest._normalize_rank(group)
        for token in re.findall(r'[a-z]+', title.lower()):
            if token in ANIMAL_RANKS:
                return Quest._normalize_rank(token)
        return ''

    @staticmethod
    def _identify_quest(description, title):
        for key, desc_pattern, title_pattern in QUEST_SPECS:
            if (description and re.search(desc_pattern, description, re.IGNORECASE)) or re.search(title_pattern, title.lower()):
                if key == 'find_animal':
                    rank = Quest._extract_rank(description, title)
                    return f'find_animal:{rank}' if rank else 'hunt'
                return key
        return None

    @staticmethod
    def _iter_blocks(message):
        next_timestamp = 0
        finished_all = False
        blocks = []

        for node in Component.nodes(message):
            content = getattr(node, 'content', None)
            if not content:
                continue
            lower = content.lower()
            if 'uwu you finished all of your quests' in lower:
                finished_all = True
            if 'next quest' in lower:
                timestamp_match = re.search(r'<t:(\d+)(?::[a-z])?>', lower)
                if timestamp_match:
                    next_timestamp = max(next_timestamp, int(timestamp_match.group(1)))

            if re.search(r'(?:<:blank_box:\d+>|✅|🔒)\s*\*\*', content):
                blocks.extend(re.split(r'\n(?=(?:<:blank_box:\d+>|✅|🔒)\s*\*\*)', content))
            elif '\n>' in f'\n{content}':
                for match in re.finditer(r'(?:^|\n)>\s*([^\n]+?)\n>\s*([^\n]*)', content):
                    blocks.append(f'> {match.group(1).strip()}\n> {match.group(2).strip()}')

        return blocks, next_timestamp, finished_all

    @staticmethod
    def _inspect_block(block):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if not lines:
            return 'ignore', None, '', 0

        lower = block.lower()
        progress = re.search(r'[`\[]\s*([\d,]+)\s*/\s*([\d,]+)\s*[`\]]', block)
        remaining = max(0, int(progress.group(2).replace(',', '')) - int(progress.group(1).replace(',', ''))) if progress else 1
        locked = '🔒' in block or 'locked' in lower
        claimed = '`claimed`' in lower or 'rewards earned:' in lower
        finished = '✅' in block or (progress is not None and remaining == 0)

        if locked or claimed:
            return 'done', None, '', 0
        if finished:
            return 'unclaimed', None, '', 0

        header = '' if lines[0].startswith('>') else lines[0]
        title = re.sub(r'^[✅🔒\s\d.]+', '', re.sub(r'<a?:\w+:\d+>|[*_`]', '', header)).strip()
        quotes = [
            line[1:].strip()
            for line in lines
            if line.startswith('>') and not line[1:].strip().lower().startswith(('reward:', 'rewards earned:'))
        ]
        description = quotes[0] if quotes else ''
        if not description and not title:
            return 'ignore', None, '', 0

        key = Quest._identify_quest(description, title)
        label = description or title
        if key == 'boss':
            return 'boss', 'boss', label, remaining
        if key is None:
            return 'unknown', None, label, remaining
        return 'active', key, label, remaining

    @staticmethod
    def _has_unclaimed_complete(message):
        return any(Quest._inspect_block(block)[0] == 'unclaimed' for block in Quest._iter_blocks(message)[0])

    @staticmethod
    def _extract_quests(client, message):
        blocks, next_timestamp, finished_all = Quest._iter_blocks(message)
        labels = []
        targets = {}
        skipped = 0
        done_or_locked = 0

        for block in blocks:
            status, key, label, remaining = Quest._inspect_block(block)
            if status == 'ignore':
                continue
            if status in ('done', 'unclaimed'):
                done_or_locked += 1
                continue
            if status == 'boss':
                if not client.config['boss']:
                    client.logger.info('Detected boss quest, enabling boss join')
                    client.config['boss'] = True
                skipped += 1
                continue
            if status == 'unknown':
                client.logger.warning(f'Unknown quest: {label}')
                skipped += 1
                continue

            targets[key] = max(targets.get(key, 0), remaining)
            if label not in labels and (len(client.clients) > 1 or key not in HELP_KINDS):
                labels.append(label)

        return labels, targets, skipped, done_or_locked, next_timestamp, finished_all

    @staticmethod
    async def _claim_quest(client, message):
        if Quest._find_claim_button(message) is None:
            return message
        updated, verified = await Component.click_until(
            client,
            message,
            Quest._find_claim_button,
            lambda item: Quest._find_claim_button(item) is None and not Quest._has_unclaimed_complete(item),
        )
        if verified:
            client.logger.info('Claimed quest reward')
        return updated

    @staticmethod
    def _sync_flags(client):
        targets = client.quest_targets
        need_animal = any(key.startswith('find_animal:') and value > 0 for key, value in targets.items())
        client.quest_flags['owo'] = targets.get('owo', 0) > 0
        client.quest_flags['hunt'] = targets.get('hunt', 0) > 0 or targets.get('battle_xp', 0) > 0 or need_animal
        client.quest_flags['battle'] = targets.get('battle', 0) > 0 or targets.get('battle_xp', 0) > 0
        client.quest_flags['gamble'] = targets.get('gamble', 0) > 0
        client.quest_flags['action_someone'] = targets.get('action_someone', 0) > 0
        for key, kind in HELP_KINDS.items():
            client.quest_flags[key] = targets.get(key, 0) > 0
            if client.interaction:
                if client.quest_flags[key]:
                    client.interaction.register(client, kind)
                else:
                    client.interaction.unregister(client, kind)
        if client.interaction and client.quest_flags['action_someone']:
            client.interaction.ensure('action')

    @staticmethod
    def _next_reset_wait(client, next_timestamp):
        now = time.time()
        if next_timestamp > now:
            return int(next_timestamp - now) + random.randint(10, 60)
        return Daily.reset_time(client.reset_at)

    @staticmethod
    def verify_soon(client, delay=2.5):
        if client._quest_verify_task and not client._quest_verify_task.done():
            return

        async def _runner():
            try:
                await asyncio.sleep(delay)
                if not client.can_run():
                    return
                if client.doing_quest:
                    client.quest_sync_at = time.time()
                else:
                    client.cooldown_quest = 0
                await Quest.do_quest(client)
            except asyncio.CancelledError:
                pass
            except Exception:
                client.logger.exception('Quest verification error')

        client._quest_verify_task = asyncio.create_task(_runner(), name=f'owo_quest_verify_{client.user.id}')

    @staticmethod
    def record_progress(client, key, amount=1):
        if not client.doing_quest or client.quest_targets.get(key, 0) <= 0:
            return
        client.quest_targets[key] = max(0, client.quest_targets[key] - amount)
        if client.quest_targets[key] > 0:
            return
        Quest._sync_flags(client)
        Quest.verify_soon(client)

    @staticmethod
    def _mark_seen(client, key):
        if key in client._quest_seen:
            return False
        client._quest_seen.append(key)
        return True

    @staticmethod
    def _matched_animal_rank(content, rank):
        lower = content.lower()
        tags = (f'<:{rank}:', f'<a:{rank}:', f':{rank}:', f'**{rank}**')
        if rank == 'mythical':
            tags += ('<:mythic:', '<a:mythic:', ':mythic:', '**mythic**')
        return any(tag in lower for tag in tags) or any(emoji in content for emoji in RANK_EMOJIS.get(rank, ()))

    @staticmethod
    def quest_progress(client, message):
        full_text = f'{message.content}\n{Component.text(message)}'
        if client.doing_quest and client.current_quest and (
            f'🎉 | {client.user.mention}, Quest complete:' in full_text
            or f'🎉 **|** {client.user.mention}, You completed a quest:' in full_text
        ):
            client.logger.info(f"Quest completed: {', '.join(client.current_quest)}")
            client.reset_quest_state()
            Quest.verify_soon(client)
            return

        if not client.doing_quest or message.channel.id != client.current_channel_id:
            return

        if client.quest_targets.get('battle', 0) > 0 or client.quest_targets.get('battle_xp', 0) > 0:
            for embed in message.embeds:
                author = embed.author.name if embed.author else ''
                if not author or 'goes into battle!' not in author:
                    continue
                if client.nickname not in author and client.user.display_name not in author:
                    continue
                if client.quest_targets.get('battle', 0) > 0 and Quest._mark_seen(client, ('battle', message.id)):
                    Quest.record_progress(client, 'battle', 1)
                if embed.footer and embed.footer.text and client.quest_targets.get('battle_xp', 0) > 0:
                    xp_match = re.search(r'\+([\d,]+)\s*xp', embed.footer.text, re.IGNORECASE)
                    if xp_match and Quest._mark_seen(client, ('xp', message.id)):
                        Quest.record_progress(client, 'battle_xp', int(xp_match.group(1).replace(',', '')))
                break

        content = message.content or ''
        if client.nickname not in content and client.user.mention not in content:
            return
        lower = content.lower()
        if 'you found:' not in lower and 'caught' not in lower and not ('🌱' in content and 'gained' in lower):
            return

        if client.quest_targets.get('hunt', 0) > 0 and Quest._mark_seen(client, ('hunt', message.id)):
            Quest.record_progress(client, 'hunt', 1)

        for key in list(client.quest_targets):
            if key.startswith('find_animal:') and client.quest_targets[key] > 0:
                if Quest._matched_animal_rank(content, key.split(':', 1)[1]) and Quest._mark_seen(client, (key, message.id)):
                    Quest.record_progress(client, key, 1)

        if client.quest_targets.get('battle_xp', 0) > 0:
            xp_match = re.search(r'gained\s+\*{0,2}([\d,]+)\s*xp\*{0,2}', lower)
            if xp_match and Quest._mark_seen(client, ('xp', message.id)):
                Quest.record_progress(client, 'battle_xp', int(xp_match.group(1).replace(',', '')))

    @staticmethod
    async def do_quest(client):
        if not client.can_run() or not client.config['quest'] or client._quest_lock.locked():
            return
        if not Quest._quest_due(client) or not client.current_channel:
            return

        async with client._quest_lock:
            if not client.can_run() or not Quest._quest_due(client):
                return

            await client.current_channel.send(f'{client.prefix}q')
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

                message = await Quest._claim_quest(client, message)
                if Quest._has_unclaimed_complete(message):
                    client.reset_quest_state()
                    wait = random.randint(45, 90)
                    client.cooldown_quest = time.time() + wait
                    client.logger.warning(f'Failed to claim quest reward, retrying in {format_duration(wait)}')
                    return

                labels, targets, skipped, done_or_locked, next_timestamp, finished_all = Quest._extract_quests(client, message)
                client.quest_fetched = True

                if len(client.clients) == 1 and targets:
                    targets = {key: value for key, value in targets.items() if key not in HELP_KINDS}
                    if not targets:
                        client.reset_quest_state()
                        wait = Quest._next_reset_wait(client, next_timestamp)
                        client.cooldown_quest = time.time() + wait
                        client.logger.warning(f'No solo quest available (next in {format_duration(wait)})')
                        return

                if not targets:
                    client.reset_quest_state()
                    if skipped > 0:
                        wait = random.randint(1800, 3600)
                        client.cooldown_quest = time.time() + wait
                        client.logger.info(f'No actionable quests ({skipped} skipped, retry in {format_duration(wait)})')
                        return
                    body = Component.text(message).lower()
                    if finished_all or done_or_locked > 0 or any(key in body for key in ('all quests', 'next quest', 'locked', '🔒')):
                        wait = Quest._next_reset_wait(client, next_timestamp)
                        client.cooldown_quest = time.time() + wait
                        client.logger.info(f'All quests done (next in {format_duration(wait)})')
                        return
                    client.cooldown_quest = time.time() + 1800
                    client.logger.warning('Quest log unreadable (set Quest Display to Text)')
                    return

                previous_labels = set(client.current_quest)
                client.current_quest = labels
                client.quest_targets = targets
                client.doing_quest = True
                client.quest_sync_at = time.time() + random.randint(180, 240)
                for label in labels:
                    if label not in previous_labels:
                        client.logger.info(f'Quest active: {label}')
                Quest._sync_flags(client)
            except asyncio.TimeoutError:
                client.logger.warning('Quest response timeout')
            except Exception:
                client.logger.exception('Quest error')
