import asyncio
import datetime
import random
import re

from modules.utils import cache, ws
from modules.utils.onnx import OnnxSolver

_solver = OnnxSolver('assets/pokemeow/captcha.onnx', '0123456789', 320, 0.35)


class Captcha:
    @staticmethod
    def _embed_text(message):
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
            client.logger.critical('Permanently banned on PokeMeow, macro stopped')
            return True

        if 'temporarily banned' in lower:
            hours = re.search(r'(\d+)\s*hour', lower)
            minutes = re.search(r'(\d+)\s*min', lower)
            wait = (int(hours.group(1)) * 3600 if hours else 0) + (int(minutes.group(1)) * 60 if minutes else 0)
            wait = wait or 3600
            if client.captcha_pending:
                await Captcha.mark_solved(client, action='deleted')
            client.logger.warning(f'Temporarily banned, pausing for {datetime.timedelta(seconds=wait)}')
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
            client.logger.info('Resuming after temporary ban')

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
            return

        if 'a wild captcha appeared' not in lower and 'need help with your captcha' not in lower:
            return

        image_url = Captcha._image_url(message)
        client.captcha_pending = True
        client._captcha_message_id = message.id
        client._captcha_channel = message.channel
        client._captcha_attempts = 0
        client._last_captcha_url = None
        client._current_answer = ''
        client._wrong_for_current_image.clear()
        client.logger.warning('PokeMeow captcha detected')

        await cache.notify(
            client, 'image', message.jump_url,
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
            ws.emit('captcha_update', {
                'id': f'{client.bot_name}_{client.user.id}',
                'bot': client.bot_name,
                'action': 'wrong',
                'image_url': new_url,
            })
            client.logger.warning('Wrong PokeMeow captcha answer')

            if new_url and new_url != client._last_captcha_url:
                await Captcha._try_auto_solve(client, new_url)

    @staticmethod
    async def _try_auto_solve(client, image_url):
        captcha_config = client.config.get('captcha') or {}
        if not captcha_config.get('solve'):
            return
        max_attempts = int(captcha_config.get('attempt', 4))
        if client._captcha_attempts >= max_attempts:
            client.logger.warning(f'Reached max auto-solve attempts ({max_attempts}), waiting for web solve')
            return

        async with client._captcha_lock:
            if not client.captcha_pending or client._captcha_attempts >= max_attempts:
                return
            if image_url == client._last_captcha_url:
                return

            client._last_captcha_url = image_url
            client._captcha_attempts += 1
            attempt_number = client._captcha_attempts

            try:
                answer = await _solver.solve(image_url, max_count=6)
            except Exception:
                client.logger.exception('PokeMeow ONNX captcha solver error')
                return

            if not answer:
                client.logger.warning(f'Solver returned empty answer on attempt {attempt_number}/{max_attempts}')
                return

            await asyncio.sleep(random.uniform(1.5, 2.5))
            if not client.captcha_pending:
                return

            channel = client._captcha_channel or client.current_channel
            if not channel:
                return

            client._current_answer = answer
            sent = await channel.send(answer)
            if hasattr(client, 'record_sent'):
                client.record_sent(sent)
            client.logger.info(f'Auto-solved captcha ({attempt_number}/{max_attempts}): {answer}')

    @staticmethod
    async def mark_solved(client, action='solved'):
        client.captcha_pending = False
        client._captcha_message_id = None
        client._captcha_attempts = 0
        client._last_captcha_url = None
        client._current_answer = ''
        client._wrong_for_current_image.clear()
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
    async def handle_web_solve(client, captcha, answer=None):
        if not answer:
            return False
        clean_answer = str(answer).strip()
        if clean_answer in client._wrong_for_current_image:
            client.logger.warning('Answer already failed for current captcha image, skipping')
            return False

        channel = client._captcha_channel or client.current_channel
        if not channel:
            client.logger.error('PokeMeow channel not ready for captcha answer')
            return False

        try:
            client._current_answer = clean_answer
            sent = await channel.send(clean_answer)
            if hasattr(client, 'record_sent'):
                client.record_sent(sent)
            client.logger.info('Sent web captcha answer')
            return True
        except Exception:
            client.logger.exception('Failed to send web captcha answer')
            return False

    @staticmethod
    async def handle_web_delete(client):
        client.captcha_pending = False
        client._captcha_message_id = None
        client._captcha_attempts = 0
        client._last_captcha_url = None
        client._current_answer = ''
        client._wrong_for_current_image.clear()
        client.logger.info('Captcha cleared, resuming')
        return True
