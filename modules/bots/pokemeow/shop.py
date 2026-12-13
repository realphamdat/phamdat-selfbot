import asyncio
import random
import re
import time
import unicodedata

from modules.utils.component import Component

SHOP_IDS = {
    'pokeball': 1,
    'greatball': 2,
    'ultraball': 3,
    'masterball': 4,
    'diveball': 14,
}

BALL_CODES = {
    'pokeball': 'pb',
    'greatball': 'gb',
    'ultraball': 'ub',
    'premierball': 'prb',
    'diveball': 'db',
    'masterball': 'mb',
}

CODE_TO_BALL = {code: ball for ball, code in BALL_CODES.items()}

BALL_FALLBACKS = {
    'pokeball': ('pokeball',),
    'greatball': ('greatball', 'pokeball'),
    'ultraball': ('ultraball', 'greatball', 'pokeball'),
    'diveball': ('diveball', 'ultraball', 'greatball', 'pokeball'),
    'premierball': ('premierball', 'ultraball', 'greatball', 'pokeball'),
    'masterball': ('masterball', 'premierball', 'ultraball', 'greatball', 'pokeball'),
}

BUY_PRIORITY = ('pokeball', 'greatball', 'ultraball', 'diveball', 'masterball')


def normalize_name(name):
    text = (name or '').replace('♀', 'f').replace('♂', 'm')
    ascii_text = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode('ascii')
    return re.sub(r'[^a-z0-9]', '', ascii_text.lower())


def parse_rarity(footer):
    lower = re.sub(r'<a?:\w*lootbox\w*:\d+>|:\w*lootbox\w*:', '', (footer or '').lower())
    if 'shiny' in lower and 'full-odds' in lower:
        return 'shiny_full_odds'
    if 'shiny' in lower and 'event' in lower:
        return 'shiny_event'
    if 'shiny' in lower:
        return 'shiny'
    if 'golden' in lower:
        return 'golden'
    if 'legendary' in lower or 'mythical' in lower:
        return 'legendary'
    if 'super rare' in lower or 'super-rare' in lower:
        return 'super_rare'
    if 'uncommon' in lower:
        return 'uncommon'
    if 'rare' in lower:
        return 'rare'
    if 'common' in lower:
        return 'common'
    return 'common'


def extract_pokemon_name(description):
    if not description:
        return ''
    match = re.search(r'(?:found|fished) a wild .*?\*\*([^*]+)\*\*', description, re.IGNORECASE | re.DOTALL)
    if match:
        return match.group(1).strip()
    bolds = re.findall(r'\*\*([^*]+)\*\*', description)
    return bolds[-1].strip() if bolds else ''


def _identify_button_ball(button):
    custom_id = (button.custom_id or '').lower().split('_')[0]
    if custom_id in CODE_TO_BALL:
        return CODE_TO_BALL[custom_id]
    if custom_id in BALL_CODES:
        return custom_id

    emoji_name = getattr(button.emoji, 'name', '') or button.emoji or ''
    label = button.label or ''
    raw = f'{emoji_name} {label}'.lower()
    if 'master' in raw:
        return 'masterball'
    if 'dive' in raw:
        return 'diveball'
    if 'premier' in raw:
        return 'premierball'
    if 'ultra' in raw:
        return 'ultraball'
    if 'great' in raw:
        return 'greatball'
    if 'poke' in raw or 'poké' in raw:
        return 'pokeball'
    return None


def select_ball_button(message, desired_ball):
    desired = (desired_ball or 'pokeball').lower()
    available = {}
    for button in Component.buttons(message):
        if button.disabled:
            continue
        ball = _identify_button_ball(button)
        if ball and ball not in available:
            available[ball] = button

    if desired in available:
        return desired, available[desired], False

    for fallback in BALL_FALLBACKS.get(desired, ()):
        if fallback != desired and fallback in available:
            return fallback, available[fallback], True

    return None, None, True


class Shop:
    @staticmethod
    def parse_ball_counts(message):
        if not message or not message.embeds or not message.embeds[0].footer:
            return {}
        footer = (message.embeds[0].footer.text or '').lower()
        counts = {}
        for match in re.finditer(r'(pokeball|greatball|ultraball|premierball|diveball|masterball)s?\s*:\s*([\d,]+)', footer):
            counts[match.group(1)] = int(match.group(2).replace(',', ''))
        return counts

    @staticmethod
    def scan_empty_balls(message):
        counts = Shop.parse_ball_counts(message)
        return [ball for ball in BUY_PRIORITY if counts.get(ball) == 0]

    @staticmethod
    def _response_text(message):
        parts = [message.content or '']
        for embed in message.embeds:
            if embed.title:
                parts.append(embed.title)
            if embed.description:
                parts.append(embed.description)
            if embed.footer and embed.footer.text:
                parts.append(embed.footer.text)
        return '\n'.join(parts)

    @staticmethod
    def stop_out_of_balls(client, broke=False):
        client.is_blocked = True
        if broke:
            client.logger.critical('Out of balls and insufficient PokeCoins, macro stopped')
        else:
            client.logger.critical('Out of balls and auto-buy disabled, macro stopped')

    @staticmethod
    async def check_and_buy(client, message=None, extra_missing=None, out_of_balls=False):
        if not client.can_run():
            return False
        channel = client.current_channel
        if not channel:
            return False

        counts = Shop.parse_ball_counts(message)
        all_empty = bool(counts) and all(count == 0 for count in counts.values())
        depleted = out_of_balls or all_empty

        if out_of_balls:
            candidates = list(BUY_PRIORITY)
        else:
            raw_missing = set(Shop.scan_empty_balls(message))
            for ball in extra_missing or ():
                if ball in SHOP_IDS:
                    raw_missing.add(ball)
            candidates = [ball for ball in BUY_PRIORITY if ball in raw_missing]

        if not candidates:
            return False

        buy_config = client.config.get('buy') or {}
        configured = [
            (ball, int(buy_config.get(ball, 0)))
            for ball in candidates
            if int(buy_config.get(ball, 0)) > 0
        ]
        if not configured:
            if depleted:
                Shop.stop_out_of_balls(client, broke=False)
            return False

        now = time.time()
        to_buy = configured if depleted else [
            (ball, amount)
            for ball, amount in configured
            if now >= client.broke_balls.get(ball, 0)
        ]
        if not to_buy:
            return False

        bought_any = False
        hit_broke = False

        for ball, amount in to_buy:
            if not client.can_run():
                return bought_any
            await asyncio.sleep(random.uniform(1.2, 2.0))
            command = f'{client.prefix}shop buy {SHOP_IDS[ball]} {amount}'
            await client.send_command(channel, command)
            client.logger.debug(f'Sent {command} ({ball})')

            try:
                response = await client.wait_for(
                    'message',
                    check=lambda item: client.is_bot_message(item, in_channel=True) and client.is_for_me(item),
                    timeout=8,
                )
            except asyncio.TimeoutError:
                client.logger.warning(f'Shop buy timeout ({ball})')
                continue

            body = Shop._response_text(response).lower()
            if 'captcha' in body:
                return bought_any
            if 'already spawned' in body or 'spawned first' in body or 'in an encounter' in body:
                client.pending_balls.update(item for item, _ in to_buy)
                return bought_any
            if any(keyword in body for keyword in ('not enough pokecoins', 'not enough', "don't have enough", 'cannot afford', 'insufficient')):
                hit_broke = True
                client.broke_balls[ball] = time.time() + 1800
                client.logger.warning(f'Insufficient PokeCoins for {amount}x {ball}')
                continue
            if 'bought' in body or 'purchased' in body:
                bought_any = True
                client.broke_balls.pop(ball, None)
                client.logger.info(f'Bought {amount}x {ball}')

        if depleted and not bought_any and hit_broke and client.can_run():
            Shop.stop_out_of_balls(client, broke=True)

        return bought_any
