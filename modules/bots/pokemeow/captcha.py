import asyncio
import random
import re

import aiohttp
import discord

from modules.utils import cache, http, websocket
from modules.utils.logger import format_duration, get_logger
from modules.utils.yolo import YoloSolver

logger = get_logger('pokemeow.captcha')

MODEL_URL = 'https://github.com/realphamdat/phamdat-selfbot/releases/download/assets/pokemeow_captcha.pt'

_solver = YoloSolver(
    'assets/models/pokemeow_captcha.pt',
    size=640,
    confidence=0.25,
    iou_threshold=0.45,
    model_url=MODEL_URL,
)


class Captcha:
    @staticmethod
    def preload():
        try:
            _solver.preload()
        except Exception as error:
            logger.warning(f'Captcha auto-solver unavailable ({error}), using web solve')

    @staticmethod
    def _embed_text(message):
        parts = [message.content or '']
        for embed in message.embeds:
            if embed.title:
                parts.append(embed.title)
            if embed.description:
                parts.append(embed.description)
            for field in getattr(embed, 'fields', None) or ():
                if field.name:
                    parts.append(field.name)
                if field.value:
                    parts.append(field.value)
            if embed.footer and embed.footer.text:
                parts.append(embed.footer.text)
        return '\n'.join(parts)

    @staticmethod
    def _image_url(message):
        for embed in message.embeds:
            if embed.image and embed.image.url:
                return embed.image.url
        if message.attachments:
            return message.attachments[0].url
        return None

    @staticmethod
    async def _check_ban(client, lower):
        if 'banned for breaking' in lower or 'permanently banned' in lower:
            client.is_banned = True
            client.is_blocked = True
            if client.captcha_pending:
                await Captcha.mark_solved(client, action='deleted')
            client.logger.critical('Permanently banned, macro stopped')
            return True

        if 'temporarily banned' in lower:
            hours = re.search(r'(\d+)\s*hour', lower)
            minutes = re.search(r'(\d+)\s*min', lower)
            wait = (int(hours.group(1)) * 3600 if hours else 0) + (int(minutes.group(1)) * 60 if minutes else 0)
            wait = wait or 3600
            if client.captcha_pending:
                await Captcha.mark_solved(client, action='deleted')
            client.logger.warning(f'Temporarily banned, pausing for {format_duration(wait)}')
            asyncio.create_task(Captcha._pause_for(client, wait))
            return True

        return False

    @staticmethod
    async def _pause_for(client, seconds):
        client.paused = True
        try:
            await asyncio.sleep(seconds)
        finally:
            client.paused = False
            client.logger.info('Resumed after temporary ban')

    @staticmethod
    async def detect(client, message):
        if not client.is_for_me(message):
            return

        text = Captcha._embed_text(message)
        lower = text.lower()

        if await Captcha._check_ban(client, lower):
            return

        if client.captcha_pending:
            if 'you may continue playing' in lower or 'thank you, you may continue' in lower:
                await Captcha.mark_solved(client)
            elif 'incorrect' in lower or 'try again' in lower:
                await Captcha._handle_wrong(client, message)
            return

        if 'a wild captcha appeared' not in lower and 'need help with your captcha' not in lower:
            return

        image_url = Captcha._image_url(message)
        Captcha._reset_state(client)
        client.captcha_pending = True
        client._captcha_message_id = message.id
        client._captcha_channel = message.channel
        client.logger.warning('Image captcha detected')

        await cache.notify(
            client,
            'image',
            message.jump_url,
            {'render_type': 'image_input', 'image_url': image_url, 'length': '?'},
            expires_in=90,
        )

        if image_url:
            await Captcha._try_auto_solve(client, image_url)

    @staticmethod
    async def detect_edit(client, message):
        if not client.captcha_pending:
            return
        if client._captcha_message_id and message.id != client._captcha_message_id:
            if message.channel.id != client.current_channel_id:
                return

        text = Captcha._embed_text(message)
        lower = text.lower()

        if await Captcha._check_ban(client, lower):
            return

        if 'you may continue playing' in lower or 'thank you, you may continue' in lower:
            await Captcha.mark_solved(client)
            return

        if 'incorrect' in lower or 'try again' in lower or 'attempt' in lower:
            await Captcha._handle_wrong(client, message)

    @staticmethod
    async def _handle_wrong(client, message):
        new_url = Captcha._image_url(message)
        if new_url and new_url != client._last_captcha_url:
            client._wrong_for_current_image.clear()
        elif client._current_answer:
            client._wrong_for_current_image.add(client._current_answer)
        client._current_answer = ''

        patch = {'status': 'pending', 'answer': None}
        if new_url:
            patch['data'] = {'render_type': 'image_input', 'image_url': new_url, 'length': '?'}
        cache.update(client.bot_name, client.user.id, patch)
        websocket.emit('captcha_update', {
            'id': f'{client.bot_name}_{client.user.id}',
            'bot': client.bot_name,
            'action': 'wrong',
            'image_url': new_url,
        })
        client.logger.warning('Wrong captcha answer')

        if new_url and new_url != client._last_captcha_url:
            await Captcha._try_auto_solve(client, new_url)

    @staticmethod
    async def _try_auto_solve(client, image_url):
        captcha_config = client.config.get('captcha') or {}
        if not captcha_config.get('solve'):
            return
        max_attempts = int(captcha_config.get('attempt', http.DEFAULT_ATTEMPTS))
        if client._captcha_attempts >= max_attempts:
            client.logger.warning(f'Reached max auto-solve attempts ({max_attempts}), waiting for web solve')
            return

        async with client._captcha_lock:
            if not client.captcha_pending or client._captcha_attempts >= max_attempts:
                return
            if image_url == client._last_captcha_url:
                return

            try:
                answer = await _solver.solve(image_url, max_count=6)
            except (aiohttp.ClientError, asyncio.TimeoutError) as error:
                client.logger.warning(f'Failed to download captcha image: {error}')
                return
            except (ImportError, OSError) as error:
                client.logger.warning(f'Captcha auto-solver unavailable ({error}), waiting for web solve')
                return
            except Exception:
                client.logger.exception('Captcha solver error')
                return

            client._last_captcha_url = image_url
            client._captcha_attempts += 1
            attempt_number = client._captcha_attempts

            if not answer:
                client.logger.warning(f'Auto-solver returned empty answer ({attempt_number}/{max_attempts})')
                return

            await asyncio.sleep(random.uniform(1.5, 2.5))
            if not client.captcha_pending:
                return

            channel = client._captcha_channel or client.current_channel
            if not channel:
                return

            client._current_answer = answer
            try:
                sent = await channel.send(answer)
            except discord.HTTPException as error:
                client.logger.warning(f'Failed to submit captcha answer (HTTP {error.status})')
                return

            if hasattr(client, 'record_sent'):
                client.record_sent(sent)
            client.logger.info(f'Auto-solved captcha ({attempt_number}/{max_attempts}): {answer}')

    @staticmethod
    def _reset_state(client):
        client.captcha_pending = False
        client._captcha_message_id = None
        client._captcha_attempts = 0
        client._last_captcha_url = None
        client._current_answer = ''
        client._wrong_for_current_image.clear()

    @staticmethod
    async def mark_solved(client, action='solved'):
        Captcha._reset_state(client)
        cache.resolve(client.bot_name, client.user.id, action)
        if action == 'solved':
            client.logger.info('Captcha solved, resuming')

    @staticmethod
    async def process_pending(client):
        pending = cache.all(client.bot_name)
        account_pending = [item for item in pending if str(item.get('user_id', '')) == str(client.user.id)]
        for _ in account_pending:
            cache.resolve(client.bot_name, client.user.id, 'deleted')

    @staticmethod
    async def handle_web_solve(client, answer=None):
        if not answer:
            return False
        clean_answer = str(answer).strip()
        if clean_answer in client._wrong_for_current_image:
            client.logger.warning('Duplicate wrong answer for current captcha ignored')
            return False

        channel = client._captcha_channel or client.current_channel
        if not channel:
            client.logger.error('Channel unavailable for captcha answer')
            return False

        try:
            client._current_answer = clean_answer
            sent = await channel.send(clean_answer)
            if hasattr(client, 'record_sent'):
                client.record_sent(sent)
            client.logger.debug(f'Submitted web captcha answer: {clean_answer}')
            return True
        except discord.HTTPException as error:
            client.logger.warning(f'Failed to send web captcha answer (HTTP {error.status})')
            return False
        except Exception:
            client.logger.exception('Unexpected web captcha submission error')
            return False

    @staticmethod
    async def handle_web_delete(client):
        Captcha._reset_state(client)
        client.logger.info('Captcha cleared, resuming')
        return True
