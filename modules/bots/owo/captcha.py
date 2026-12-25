import asyncio
import io
import re

import aiohttp
import discord
from PIL import Image

from modules.bots.owo.oauth import CaptchaSolver
from modules.utils import cache, http, solver, websocket
from modules.utils.component import Component
from modules.utils.logger import get_logger
from modules.utils.onnx import OnnxSolver

logger = get_logger('owo.captcha')

HCAPTCHA_PAGE_URL = 'https://owobot.com/captcha'
HCAPTCHA_SITEKEY = 'a6a1d5ce-612d-472d-8e37-7601408fbc09'
MAX_HCAPTCHA_ATTEMPTS = http.DEFAULT_ATTEMPTS
MODEL_URL = 'https://github.com/realphamdat/phamdat-selfbot/releases/download/assets/owo_captcha.onnx'

_solver = OnnxSolver('assets/models/owo_captcha.onnx', 'abcdefghijklmnopqrstuvwxyz', 384, 0.3, model_url=MODEL_URL)


class Captcha:
    @staticmethod
    def preload():
        try:
            _solver.preload()
        except Exception as error:
            logger.warning(f'Image captcha auto-solver unavailable ({error}), using web solve')

    @staticmethod
    def _cancel_hcaptcha_task(client):
        task = getattr(client, '_hcaptcha_task', None)
        current = asyncio.current_task()
        if task and task is not current and not task.done():
            task.cancel()
        if task is not current:
            client._hcaptcha_task = None

    @staticmethod
    async def get_image_height(attachment):
        if attachment.height is not None:
            return attachment.height
        try:
            data = await http.fetch_bytes(attachment.url, timeout=15, attempts=http.DEFAULT_ATTEMPTS)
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
                websocket.emit('captcha_update', {'id': f'{client.bot_name}_{client.user.id}', 'bot': client.bot_name, 'action': 'wrong'})
                client._current_captcha_id = None
                client._current_answer = ''
                client.logger.warning('Wrong captcha answer')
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
            client,
            'image',
            message.jump_url,
            {'render_type': 'image_input', 'image_url': image_url, 'length': length},
            expires_in=600,
        )

        if client.config.get('solve_image_captcha') and image_url:
            try:
                answer = await _solver.solve(image_url, count)
            except (aiohttp.ClientError, asyncio.TimeoutError) as error:
                client.logger.warning(f'Failed to download image captcha: {error}')
                return
            except (ImportError, OSError) as error:
                client.logger.warning(f'Image captcha auto-solver unavailable ({error}), waiting for web solve')
                return
            except Exception:
                client.logger.exception('Failed to auto-solve image captcha')
                return

            if not answer or (count and len(answer) != count):
                client.logger.warning('Image captcha auto-solver returned invalid length, waiting for web solve')
                return

            if client.captcha_pending:
                client._current_captcha_id = f'{client.bot_name}_{client.user.id}'
                client._current_answer = answer
                try:
                    await Captcha._send_dm(client, answer)
                    client.logger.info(f'Auto-solved image captcha: {answer}')
                except discord.HTTPException as error:
                    client.logger.warning(f'Failed to submit image captcha answer (HTTP {error.status})')

    @staticmethod
    async def handle_hcaptcha(client, message):
        client.logger.warning('hCaptcha detected')
        await cache.notify(
            client,
            'hcaptcha',
            message.jump_url,
            {'render_type': 'widget', 'widget_provider': 'hcaptcha', 'sitekey': HCAPTCHA_SITEKEY},
            expires_in=600,
        )
        Captcha._start_hcaptcha_auto_solve(client)

    @staticmethod
    def _start_hcaptcha_auto_solve(client):
        if not client.config.get('solve_hcaptcha') or not solver.has_keys():
            return
        Captcha._cancel_hcaptcha_task(client)
        client._hcaptcha_task = asyncio.create_task(Captcha._auto_solve_hcaptcha(client))

    @staticmethod
    async def _auto_solve_hcaptcha(client):
        try:
            for attempt in range(1, MAX_HCAPTCHA_ATTEMPTS + 1):
                if not client.captcha_pending or not solver.has_keys():
                    return

                provider, token = await solver.solve_hcaptcha(HCAPTCHA_PAGE_URL, HCAPTCHA_SITEKEY)
                if not client.captcha_pending:
                    return

                if not token:
                    if not solver.has_keys():
                        client.logger.warning('No active captcha solver keys available, waiting for web solve')
                        return
                    if attempt < MAX_HCAPTCHA_ATTEMPTS:
                        await asyncio.sleep(3 * attempt)
                    continue

                websocket.emit('captcha_update', {'id': f'{client.bot_name}_{client.user.id}', 'bot': client.bot_name, 'action': 'processing'})
                verified = await Captcha._verify_hcaptcha_token(
                    client,
                    token,
                    reset_on_fail=(attempt == MAX_HCAPTCHA_ATTEMPTS),
                    solved_message=f'Auto-solved hCaptcha ({provider}), resuming',
                )
                if verified:
                    return

                if attempt < MAX_HCAPTCHA_ATTEMPTS and client.captcha_pending:
                    websocket.emit('captcha_update', {'id': f'{client.bot_name}_{client.user.id}', 'bot': client.bot_name, 'action': 'failed'})
                    await asyncio.sleep(3)

            if client.captcha_pending:
                client.logger.warning(f'Reached max hCaptcha auto-solve attempts ({MAX_HCAPTCHA_ATTEMPTS}), waiting for web solve')
        except asyncio.CancelledError:
            return
        except Exception:
            client.logger.exception('Failed to auto-solve hCaptcha')
        finally:
            if getattr(client, '_hcaptcha_task', None) is asyncio.current_task():
                client._hcaptcha_task = None

    @staticmethod
    async def _verify_hcaptcha_token(client, token, reset_on_fail=True, solved_message='hCaptcha verified, resuming'):
        lock = getattr(client, '_captcha_lock', None)
        if lock is not None:
            async with lock:
                return await Captcha._run_hcaptcha_verification(client, token, reset_on_fail, solved_message)
        return await Captcha._run_hcaptcha_verification(client, token, reset_on_fail, solved_message)

    @staticmethod
    async def _run_hcaptcha_verification(client, token, reset_on_fail, solved_message):
        if not client.captcha_pending:
            return True

        client.logger.debug('Verifying hCaptcha token')
        verifier = CaptchaSolver(client.token, client.owo_bot.id, client_http=client.http)
        oauth_session = await verifier.get_oauth()
        if not oauth_session:
            client.logger.error('Failed to establish OAuth session for hCaptcha')
            if reset_on_fail and client.captcha_pending:
                cache.update(client.bot_name, client.user.id, {'status': 'pending', 'answer': None})
                websocket.emit('captcha_update', {'id': f'{client.bot_name}_{client.user.id}', 'bot': client.bot_name, 'action': 'failed'})
            return False

        try:
            success = await verifier.verify_captcha(
                oauth_session,
                token,
                attempts=http.DEFAULT_ATTEMPTS,
                user_agent=verifier.user_agent,
            )
        except Exception:
            client.logger.exception('hCaptcha verification error')
            success = False
        finally:
            await oauth_session.close()

        if success:
            await Captcha.mark_solved(client, solved_message)
            return True

        client.logger.warning('hCaptcha token rejected')
        if reset_on_fail and client.captcha_pending:
            await verifier.reset_hcaptcha(user_agent=verifier.user_agent)
            cache.update(client.bot_name, client.user.id, {'status': 'pending', 'answer': None})
            websocket.emit('captcha_update', {'id': f'{client.bot_name}_{client.user.id}', 'bot': client.bot_name, 'action': 'failed'})
        return False

    @staticmethod
    async def mark_solved(client, message='Captcha solved, resuming'):
        client.captcha_pending = False
        client._current_captcha_id = None
        client._current_answer = ''
        Captcha._cancel_hcaptcha_task(client)
        cache.resolve(client.bot_name, client.user.id, 'solved')
        client.logger.info(message)

    @staticmethod
    async def process_pending(client):
        pending = cache.all(client.bot_name)
        account_pending = [item for item in pending if str(item.get('user_id', '')) == str(client.user.id)]
        if not account_pending:
            return

        client.captcha_pending = True
        client.logger.warning('Pending captcha found on startup')

        for captcha in account_pending:
            if captcha.get('status') == 'solved' and captcha.get('answer'):
                await Captcha.handle_web_solve(client, captcha, captcha.get('answer'))
            elif captcha.get('type') == 'hcaptcha' and client.captcha_pending:
                Captcha._start_hcaptcha_auto_solve(client)

    @staticmethod
    async def handle_web_solve(client, captcha, answer=None):
        captcha_type = captcha.get('type', 'unknown')

        if captcha_type == 'image' and answer:
            wrong = cache.get_wrong_answers(client.bot_name, client.user.id)
            if answer in wrong:
                client.logger.warning('Duplicate wrong captcha answer ignored')
                return False

            if not client.owo_bot:
                client.logger.error('DM unavailable for captcha answer')
                return False

            client._current_captcha_id = captcha.get('id')
            client._current_answer = answer
            try:
                await Captcha._send_dm(client, answer)
                client.logger.debug(f'Submitted web image captcha answer: {answer}')
                return True
            except discord.HTTPException as error:
                client.logger.warning(f'Failed to send web captcha answer (HTTP {error.status})')
                return False
            except Exception:
                client.logger.exception('Unexpected web captcha submission error')
                return False

        if captcha_type == 'hcaptcha' and answer:
            Captcha._cancel_hcaptcha_task(client)
            return await Captcha._verify_hcaptcha_token(client, answer, reset_on_fail=True)

        client.logger.error(f'Unsupported captcha type: {captcha_type}')
        return False

    @staticmethod
    async def handle_web_delete(client):
        client.captcha_pending = False
        client._current_captcha_id = None
        client._current_answer = ''
        Captcha._cancel_hcaptcha_task(client)
        client.logger.info('Captcha cleared, resuming')
        return True
