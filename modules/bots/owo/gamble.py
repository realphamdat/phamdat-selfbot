import asyncio
import random
import re
import time

import discord

from modules.bots.owo.daily import Daily
from modules.bots.owo.quest import Quest
from modules.utils.component import Component
from modules.utils.logger import format_duration


class Gamble:
    @staticmethod
    def _mark_seen(client, key):
        if key in client._gamble_seen:
            return False
        client._gamble_seen.append(key)
        return True

    @staticmethod
    def check_slot(client, message):
        if message.channel.id != client.current_channel_id or str(client.nickname) not in message.content:
            return

        slot_config = client.config['gamble']['slot']
        bet = client.bet_slot if slot_config['mode'] else 1
        content = message.content
        if 'won nothing' in content:
            if not Gamble._mark_seen(client, ('slot', message.id)):
                return
            client.logger.info(f'Slot lost {bet}')
            if slot_config['mode']:
                client.bet_slot *= int(slot_config['rate'])
            Quest.record_progress(client, 'gamble', 1)
            return

        match = re.search(r'and won (?:<:[^:]+:\d+>\s*)?\*{0,2}([\d,]+)\*{0,2}', content)
        if match:
            if not Gamble._mark_seen(client, ('slot', message.id)):
                return
            won = int(match.group(1).replace(',', ''))
            if won <= bet:
                client.logger.info(f'Slot draw {bet} (x1)')
            else:
                multiplier = round(won / max(1, bet), 1)
                client.logger.info(f'Slot won {won} (x{multiplier:g})')
                if slot_config['mode']:
                    client.bet_slot = int(slot_config['bet'])
            Quest.record_progress(client, 'gamble', 1)

    @staticmethod
    def check_coinflip(client, message):
        if message.channel.id != client.current_channel_id or str(client.nickname) not in message.content:
            return

        coinflip_config = client.config['gamble']['coinflip']
        bet = client.bet_coinflip if coinflip_config['mode'] else 1
        lower = message.content.lower()
        if 'you lost' in lower or 'lost it all' in lower:
            if not Gamble._mark_seen(client, ('cf', message.id)):
                return
            client.logger.info(f'Coinflip lost {bet}')
            if coinflip_config['mode']:
                client.bet_coinflip *= int(coinflip_config['rate'])
            Quest.record_progress(client, 'gamble', 1)
        elif 'you won' in lower:
            if not Gamble._mark_seen(client, ('cf', message.id)):
                return
            client.logger.info(f'Coinflip won {bet}')
            if coinflip_config['mode']:
                client.bet_coinflip = int(coinflip_config['bet'])
            Quest.record_progress(client, 'gamble', 1)

    @staticmethod
    async def lottery(client):
        if not client.can_run():
            return
        lottery = client.config['gamble']['lottery']
        if not lottery['mode']:
            return
        if time.time() < client.cooldown_lottery:
            return
        if not client.current_channel:
            return

        amount = lottery['amount']
        await client.current_channel.send(f'{client.prefix}lottery {amount}')
        client.logger.debug(f'Sent {client.prefix}lottery {amount}')

        try:
            await client.wait_for(
                'message',
                check=lambda item: (
                    client.is_owo_message(item, in_channel=True)
                    and item.embeds
                    and str(item.embeds[0].author.name) == f"{client.nickname}'s Lottery Submission"
                ),
                timeout=5,
            )
        except asyncio.TimeoutError:
            client.logger.warning('Lottery response timeout')
            return

        wait = Daily.reset_time(client.reset_at)
        client.cooldown_lottery = wait + time.time()
        client.logger.info(f'Lottery entered ({amount}, ends in {format_duration(wait)})')

    @staticmethod
    async def play_slot(client, bet=None):
        if not client.can_run() or not client.current_channel:
            return

        if bet is None:
            max_bet = int(client.config['gamble']['slot']['max'])
            if client.bet_slot > max_bet:
                client.bet_slot = int(client.config['gamble']['slot']['bet'])
            bet = client.bet_slot

        await client.current_channel.send(f'{client.prefix}s {bet}')
        client.logger.debug(f'Sent {client.prefix}s {bet}')

    @staticmethod
    async def play_coinflip(client, bet=None):
        if not client.can_run() or not client.current_channel:
            return

        if bet is None:
            max_bet = int(client.config['gamble']['coinflip']['max'])
            if client.bet_coinflip > max_bet:
                client.bet_coinflip = int(client.config['gamble']['coinflip']['bet'])
            bet = client.bet_coinflip

        await client.current_channel.send(f'{client.prefix}cf {bet}')
        client.logger.debug(f'Sent {client.prefix}cf {bet}')

    @staticmethod
    def _blackjack_action(player, soft, dealer):
        if player >= 21:
            return 'stand'
        ace_or_high = dealer in (1, 11) or dealer >= 7
        if soft:
            if player <= 17:
                return 'hit'
            if player == 18:
                return 'hit' if dealer in (1, 9, 10, 11) else 'stand'
            return 'stand'
        if player <= 11:
            return 'hit'
        if player == 12:
            return 'hit' if dealer in (2, 3) or ace_or_high else 'stand'
        if player <= 16:
            return 'hit' if ace_or_high else 'stand'
        return 'stand'

    @staticmethod
    async def play_blackjack(client):
        if not client.can_run() or not client.current_channel:
            return

        max_bet = int(client.config['gamble']['blackjack']['max'])
        if client.bet_blackjack > max_bet:
            client.bet_blackjack = int(client.config['gamble']['blackjack']['bet'])

        await client.current_channel.send(f'{client.prefix}bj {client.bet_blackjack}')
        client.logger.debug(f'Sent {client.prefix}bj {client.bet_blackjack}')

        try:
            message = await client.wait_for(
                'message',
                check=lambda item: (
                    client.is_owo_message(item, in_channel=True)
                    and item.embeds
                    and str(client.user.name) in str(item.embeds[0].author.name)
                    and 'blackjack' in str(item.embeds[0].author.name).lower()
                ),
                timeout=5,
            )
        except asyncio.TimeoutError:
            client.logger.warning('Blackjack response timeout')
            return

        await asyncio.sleep(1.2)
        seen_states = set()
        hit_added = False

        if message.embeds and message.embeds[0].footer and 'resuming previous' in str(message.embeds[0].footer.text).lower():
            try:
                message = await client.current_channel.fetch_message(message.id)
                hit_added = any(str(reaction.emoji) == '👊' and reaction.me for reaction in message.reactions)
            except Exception:
                pass

        for _ in range(15):
            if not message.embeds:
                break
            embed = message.embeds[0]
            footer = str(embed.footer.text) if embed.footer else ''
            lower_footer = footer.lower()

            if 'you won' in lower_footer:
                if Gamble._mark_seen(client, ('bj', message.id)):
                    client.logger.info(f'Blackjack won {client.bet_blackjack}')
                    client.bet_blackjack = int(client.config['gamble']['blackjack']['bet'])
                    Quest.record_progress(client, 'gamble', 1)
                break
            if 'you lost' in lower_footer:
                if Gamble._mark_seen(client, ('bj', message.id)):
                    client.logger.info(f'Blackjack lost {client.bet_blackjack}')
                    client.bet_blackjack *= int(client.config['gamble']['blackjack']['rate'])
                    Quest.record_progress(client, 'gamble', 1)
                break
            if 'you tied' in lower_footer or 'both bust' in lower_footer:
                if Gamble._mark_seen(client, ('bj', message.id)):
                    client.logger.info('Blackjack draw')
                    Quest.record_progress(client, 'gamble', 1)
                break
            if 'in progress' not in lower_footer and 'resuming previous' not in lower_footer:
                break

            if len(embed.fields) < 2:
                break
            dealer_match = re.search(r'\[(\d+)', embed.fields[0].name)
            player_match = re.search(r'\[(\d+)(\*?)\]', embed.fields[1].name)
            if not player_match:
                break

            dealer = int(dealer_match.group(1)) if dealer_match else 10
            player = int(player_match.group(1))
            soft = bool(player_match.group(2))
            state = (dealer, player, soft, embed.fields[1].value)

            if state not in seen_states:
                seen_states.add(state)
                action = Gamble._blackjack_action(player, soft, dealer)
                emoji = '👊' if action == 'hit' else '🛑'

                waiter = asyncio.create_task(client.wait_for(
                    'raw_message_edit',
                    check=lambda raw: raw.message_id == message.id and getattr(raw, 'message', None) is not None,
                    timeout=15,
                ))
                try:
                    buttons = [item for item in Component.buttons(message) if not item.disabled]
                    button = next(
                        (item for item in buttons if action in (item.label or '').lower() or action in (item.custom_id or '').lower() or emoji in str(item.emoji or '')),
                        None,
                    )
                    if button is not None:
                        await button.click()
                    elif action == 'hit':
                        if hit_added:
                            await message.remove_reaction('👊', client.user)
                            hit_added = False
                        else:
                            await message.add_reaction('👊')
                            hit_added = True
                    else:
                        await message.add_reaction('🛑')
                    tag = f'{player}*' if soft else str(player)
                    client.logger.debug(f'Blackjack {tag} vs {dealer} ({action})')
                except discord.HTTPException:
                    waiter.cancel()
                    await asyncio.gather(waiter, return_exceptions=True)
                    client.logger.warning('Failed to act on blackjack hand')
                    break
                except Exception:
                    waiter.cancel()
                    await asyncio.gather(waiter, return_exceptions=True)
                    client.logger.exception('Blackjack action error')
                    break

                try:
                    raw = await waiter
                    message = raw.message
                    continue
                except asyncio.TimeoutError:
                    try:
                        message = await client.current_channel.fetch_message(message.id)
                        continue
                    except Exception:
                        break

            try:
                raw = await client.wait_for(
                    'raw_message_edit',
                    check=lambda item: item.message_id == message.id and getattr(item, 'message', None) is not None,
                    timeout=15,
                )
                message = raw.message
            except asyncio.TimeoutError:
                break

    @staticmethod
    def _is_highlow_start(client, message):
        if not message.components:
            return False
        text = Component.text(message)
        return client.message_contains(text, all_of=[client.user.mention, '**Bet**:', '**Streak**:', '**Cash Out**:'])

    @staticmethod
    async def play_highlow(client):
        if not client.can_run() or not client.current_channel:
            return

        highlow = client.config['gamble']['highlow']
        if client.bet_highlow > int(highlow['max']):
            client.bet_highlow = int(highlow['bet'])

        await client.current_channel.send(f'{client.prefix}hl {client.bet_highlow}')
        client.logger.debug(f'Sent {client.prefix}hl {client.bet_highlow}')

        try:
            message = await client.wait_for(
                'message',
                check=lambda item: client.is_owo_message(item, in_channel=True) and Gamble._is_highlow_start(client, item),
                timeout=5,
            )
        except asyncio.TimeoutError:
            client.logger.warning('HighLow response timeout')
            return

        seen_texts = set()
        for _ in range(15):
            text = Component.text(message)
            if text not in seen_texts:
                seen_texts.add(text)
                waiter = asyncio.create_task(client.wait_for(
                    'raw_message_edit',
                    check=lambda raw: raw.message_id == message.id and getattr(raw, 'message', None) is not None,
                    timeout=15,
                ))
                done = await Gamble._handle_highlow(client, message, text)
                if done:
                    waiter.cancel()
                    await asyncio.gather(waiter, return_exceptions=True)
                    break
                try:
                    raw = await waiter
                    message = raw.message
                    continue
                except asyncio.TimeoutError:
                    try:
                        message = await client.current_channel.fetch_message(message.id)
                        continue
                    except discord.HTTPException:
                        break
            else:
                try:
                    raw = await client.wait_for(
                        'raw_message_edit',
                        check=lambda item: item.message_id == message.id and getattr(item, 'message', None) is not None,
                        timeout=15,
                    )
                    message = raw.message
                except asyncio.TimeoutError:
                    break

    @staticmethod
    async def _handle_highlow(client, message, text):
        match = re.search(r'\(([\d.]+)x\)', text)
        multiple = float(match.group(1)) if match else 0.0

        if 'cashed out!' in text:
            if Gamble._mark_seen(client, ('hl', message.id)):
                client.logger.info(f'HighLow won {client.bet_highlow * multiple:g} (x{multiple})')
                client.bet_highlow = int(client.config['gamble']['highlow']['bet'])
                Quest.record_progress(client, 'gamble', 1)
            return True

        if 'guessed incorrectly!' in text:
            if Gamble._mark_seen(client, ('hl', message.id)):
                client.logger.info(f'HighLow lost {client.bet_highlow}')
                client.bet_highlow *= int(client.config['gamble']['highlow']['rate'])
                Quest.record_progress(client, 'gamble', 1)
            return True

        if multiple >= 2.0:
            return await Gamble._highlow_cashout(client, message)

        return await Gamble._highlow_guess(client, message)

    @staticmethod
    async def _highlow_cashout(client, message):
        for button in Component.buttons(message):
            if ('cashout' in (button.custom_id or '').lower() or 'cash out' in (button.label or '').lower()) and not button.disabled:
                try:
                    await button.click()
                except discord.HTTPException:
                    client.logger.warning('Failed to click HighLow cashout button')
                    return True
                client.logger.debug('HighLow cashed out')
                return False
        client.logger.warning('HighLow cashout button not found')
        return True

    @staticmethod
    async def _highlow_guess(client, message):
        guesses = []
        for button in Component.buttons(message):
            match = re.match(r'(Higher|Lower) \(\+([\d,]+)\)', button.label or '')
            if match and not button.disabled:
                guesses.append((int(match.group(2).replace(',', '')), button))
        if not guesses:
            client.logger.warning('HighLow guess buttons not found')
            return True
        _, button = min(guesses, key=lambda item: item[0])
        try:
            await button.click()
        except discord.HTTPException:
            client.logger.warning('Failed to click HighLow guess button')
            return True
        client.logger.debug(f'HighLow guessed {button.label}')
        return False

    @staticmethod
    async def gamble_cycle(client):
        gamble = client.config['gamble']
        delay_min = gamble['delay']['min']
        delay_max = gamble['delay']['max']

        if gamble['lottery']['mode']:
            await Gamble.lottery(client)
            await asyncio.sleep(random.uniform(delay_min, delay_max))

        user_gamble = any(gamble[name]['mode'] for name in ('slot', 'coinflip', 'blackjack', 'highlow'))

        if gamble['slot']['mode'] or (client.quest_flags.get('gamble') and not user_gamble):
            await Gamble.play_slot(client, bet=None if gamble['slot']['mode'] else 1)
            await asyncio.sleep(random.uniform(delay_min, delay_max))

        if gamble['coinflip']['mode'] or (client.quest_flags.get('gamble') and not user_gamble):
            await Gamble.play_coinflip(client, bet=None if gamble['coinflip']['mode'] else 1)
            await asyncio.sleep(random.uniform(delay_min, delay_max))

        if gamble['blackjack']['mode']:
            await Gamble.play_blackjack(client)
            await asyncio.sleep(random.uniform(delay_min, delay_max))

        if gamble['highlow']['mode']:
            await Gamble.play_highlow(client)
