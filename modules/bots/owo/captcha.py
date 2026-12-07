import asyncio
import io
import re

import aiohttp
import discord
from PIL import Image

from modules.utils import cache, ws
from modules.utils.component import Component
from modules.utils.onnx import OnnxSolver
from modules.bots.owo.oauth import CaptchaSolver

_solver = OnnxSolver('assets/models/owo_captcha.onnx', 'abcdefghijklmnopqrstuvwxyz', 384, 0.3)


class Captcha:
    @staticmethod
    async def get_image_height(attachment):
        if attachment.height is not None:
            return attachment.height
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
                async with session.get(attachment.url) as response:
                    data = await response.read()
                    return Image.open(io.BytesIO(data)).height
        except Exception:
            return 0

    @staticmethod
    async def _send_dm(client, text):
        dm_channel = client.owo_bot.dm_channel or await client.owo_bot.create_dm()
        await dm_channel.send(text)

    @staticmethod
    async def detect(client, message):
        content = message.content
        lower = content.lower()
        is_dm = isinstance(message.channel, discord.DMChannel) or (
            client.owo_bot.dm_channel and message.channel.id == client.owo_bot.dm_channel.id
        )

        if client.captcha_pending and is_dm:
            if client.message_contains(lower, any_of=['\U0001f44d', 'thumbsup', 'verified that you are human', 'thank you! :3']):
                await Captcha.mark_solved(client)
                return

            if ('\U0001f6ab' in content or 'wrong verification code' in lower) and client._current_answer:
                cache.add_wrong_answer(client.bot_name, client.user.id, client._current_answer)
                cache.update(client.bot_name, client.user.id, {'status': 'pending', 'answer': None})
                ws.emit('captcha_update', {'id': f'{client.bot_name}_{client.user.id}', 'bot': client.bot_name, 'action': 'wrong'})
                client._current_captcha_id = None
                client._current_answer = ''
                client.logger.warning('Wrong captcha answer recorded')
                return

        if client.captcha_pending:
            return

        clean = re.sub(r'[^0-9a-zA-Z]', '', content)

        is_image = (
            message.attachments
            and await Captcha.get_image_height(message.attachments[0]) <= 100
            and (is_dm or f'**\u26a0\ufe0f | {client.user.name}**' in content or client.user.mention in content)
        )

        is_hcaptcha = (
            client.user.mention in content
            and message.components
            and any('verify' in (getattr(node, 'label', '') or '').lower() for node in Component.nodes(message))
        )

        if not (is_image or is_hcaptcha):
            return

        client.captcha_pending = True

        if is_image:
            await Captcha.handle_image(client, message, clean)
        elif is_hcaptcha:
            await Captcha.handle_hcaptcha(client, message)

    @staticmethod
    async def handle_image(client, message, clean):
        client.logger.warning('Image captcha detected')
        image_url = message.attachments[0].url if message.attachments else None
        match = re.search(r'(\d+)letter', clean, re.IGNORECASE)
        count = int(match.group(1)) if match else 0
        length = str(count) if count else '?'

        await cache.notify(
            client, 'image', message.jump_url,
            {'render_type': 'image_input', 'image_url': image_url, 'length': length},
            expires_in=600,
        )

        if client.config.get('solve_image_captcha') and image_url:
            try:
                answer = await _solver.solve(image_url, count)
                if answer and (not count or len(answer) == count) and client.captcha_pending:
                    client._current_captcha_id = f'{client.bot_name}_{client.user.id}'
                    client._current_answer = answer
                    await Captcha._send_dm(client, answer)
                    client.logger.info(f'Auto-solved image captcha: {answer}')
            except Exception:
                client.logger.exception('Failed to auto-solve image captcha')

    @staticmethod
    async def handle_hcaptcha(client, message):
        client.logger.warning('hCaptcha detected')
        await cache.notify(
            client, 'hcaptcha', message.jump_url,
            {'render_type': 'widget', 'widget_provider': 'hcaptcha', 'sitekey': 'a6a1d5ce-612d-472d-8e37-7601408fbc09'},
            expires_in=600,
        )

    @staticmethod
    async def mark_solved(client):
        client.captcha_pending = False
        client._current_captcha_id = None
        client._current_answer = ''
        cache.resolve(client.bot_name, client.user.id, 'solved')
        client.logger.info('Captcha solved, resuming')

    @staticmethod
    async def process_pending(client):
        pending = cache.all(client.bot_name)
        account_pending = [item for item in pending if str(item.get('user_id', '')) == str(client.user.id)]
        if not account_pending:
            return

        client.captcha_pending = True
        client.logger.warning('Has pending captcha')

        for captcha in account_pending:
            if captcha.get('status') == 'solved' and captcha.get('answer'):
                await Captcha.handle_web_solve(client, captcha, captcha.get('answer'))

    @staticmethod
    async def handle_web_solve(client, captcha, answer=None):
        captcha_type = captcha.get('type', 'unknown')

        if captcha_type == 'image' and answer:
            try:
                wrong = cache.get_wrong_answers(client.bot_name, client.user.id)
                if answer in wrong:
                    client.logger.warning('Duplicate wrong captcha answer ignored')
                    return False

                client._current_captcha_id = captcha.get('id')
                client._current_answer = answer

                if client.owo_bot:
                    await Captcha._send_dm(client, answer)
                    client.logger.debug('Submitted image captcha answer')
                    return True
                client.logger.error('OwO DM unavailable for captcha answer')
            except Exception:
                client.logger.exception('Failed to send image captcha answer')
            return False

        if captcha_type == 'hcaptcha' and answer:
            client.logger.debug('Verifying hCaptcha token')
            solver = CaptchaSolver(client.token, client.owo_bot.id)

            for attempt in range(3):
                oauth_session = await solver.get_oauth()
                if not oauth_session:
                    client.logger.warning(f'OAuth retry {attempt + 1}/3 failed')
                    if attempt < 2:
                        await asyncio.sleep(5 * (attempt + 1))
                    continue

                try:
                    success = await solver.verify_captcha(oauth_session, answer)
                except Exception:
                    client.logger.exception('hCaptcha verification error')
                    success = False
                finally:
                    await oauth_session.close()

                if success:
                    client.logger.info('hCaptcha verified via owobot.com')
                    await Captcha.mark_solved(client)
                    return True

                client.logger.warning(f'hCaptcha verification retry {attempt + 1}/3 failed')
                if attempt < 2:
                    await asyncio.sleep(3)

            client.logger.error('hCaptcha verification failed after 3 attempts')
            await solver.reset_hcaptcha()
            cache.update(client.bot_name, client.user.id, {'status': 'pending', 'answer': None})
            ws.emit('captcha_update', {'id': f'{client.bot_name}_{client.user.id}', 'bot': client.bot_name, 'action': 'failed'})
            return False

        client.logger.error(f'Unsupported captcha type: {captcha_type}')
        return False

    @staticmethod
    async def handle_web_delete(client):
        client.captcha_pending = False
        client._current_captcha_id = None
        client._current_answer = ''
        client.logger.info('Captcha cleared, resuming')
        return True
