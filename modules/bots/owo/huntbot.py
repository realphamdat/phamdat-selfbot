import asyncio
import glob
import io
import os
import re
import threading
import time

import aiohttp
import numpy as np
from PIL import Image

from modules.utils.logger import format_duration


class Huntbot:
    _templates = None
    _lock = threading.Lock()

    @staticmethod
    def _load_templates():
        with Huntbot._lock:
            if Huntbot._templates is not None:
                return Huntbot._templates

            templates = []
            for image_path in sorted(glob.glob(os.path.join('assets/owo/huntbot', '**', '*.png'), recursive=True)):
                with Image.open(image_path) as image:
                    array = np.array(image.convert('RGBA'))
                    width, height = image.size
                letter = image_path.replace('\\', '/').split('/')[-1].split('.')[0]
                templates.append((array, array[:, :, 3] > 0, width, height, letter))
            Huntbot._templates = templates
            return templates

    @staticmethod
    def _match_password(data):
        templates = Huntbot._load_templates()
        large_array = np.array(Image.open(io.BytesIO(data)).convert('RGBA'))
        matches = []
        for small_array, mask, width, height, letter in templates:
            target = small_array[mask]
            for pos_y in range(large_array.shape[0] - height + 1):
                for pos_x in range(large_array.shape[1] - width + 1):
                    if np.array_equal(large_array[pos_y:pos_y + height, pos_x:pos_x + width][mask], target):
                        if not any(
                            (existing[0] - width < pos_x < existing[0] + width)
                            and (existing[1] - height < pos_y < existing[1] + height)
                            for existing in matches
                        ):
                            matches.append((pos_x, pos_y, letter))
        return ''.join(item[2] for item in sorted(matches, key=lambda item: item[0]))

    @staticmethod
    async def solve_password(captcha_url):
        timeout = aiohttp.ClientTimeout(total=30, connect=10)
        data = None
        for attempt in range(3):
            try:
                async with aiohttp.ClientSession(timeout=timeout) as session:
                    async with session.get(captcha_url) as response:
                        data = await response.read()
                break
            except (aiohttp.ClientError, asyncio.TimeoutError):
                if attempt < 2:
                    await asyncio.sleep(5 * (attempt + 1))
                else:
                    raise

        return await asyncio.to_thread(Huntbot._match_password, data)

    @staticmethod
    async def claim_submit(client):
        if not client.can_run():
            return
        if time.time() < client.cooldown_huntbot:
            return
        if not client.current_channel:
            return

        await client.current_channel.send(f'{client.prefix}hb 1d')
        client.logger.debug(f'Sent {client.prefix}hb 1d')

        try:
            message = await client.wait_for(
                'message',
                check=lambda item: (
                    client.is_owo_message(item, in_channel=True)
                    and client.message_contains(item.content, any_of=[
                        'Please include your password', 'Here is your password!',
                        'STILL HUNTING', 'BACK WITH',
                    ])
                ),
                timeout=5,
            )
            content = message.content
            nickname = str(client.nickname)

            if 'Please include your password' in content and nickname in content:
                minutes = re.findall(r'Password will reset in (\d+)', content)
                if minutes:
                    wait = int(minutes[0]) * 60
                    client.cooldown_huntbot = wait + time.time()
                    client.logger.info(f'Huntbot password resets in {format_duration(wait)}')

            elif 'Here is your password!' in content and nickname in content and message.attachments:
                answer = await Huntbot.solve_password(message.attachments[0].url)
                if not answer:
                    client.logger.warning('Failed to solve huntbot password')
                    return
                if not client.can_run() or not client.current_channel:
                    return
                await client.current_channel.send(f'{client.prefix}hb 1d {answer}')
                client.logger.debug(f'Sent {client.prefix}hb 1d {answer}')

                try:
                    verify = await client.wait_for(
                        'message',
                        check=lambda item: (
                            client.is_owo_message(item, in_channel=True)
                            and client.message_contains(item.content, all_of=[nickname])
                            and client.message_contains(item.content, any_of=['YOU SPENT', 'Wrong password'])
                        ),
                        timeout=5,
                    )
                    if 'YOU SPENT' in verify.content:
                        client.logger.info(f'Huntbot started (password: {answer})')
                    elif 'Wrong password' in verify.content:
                        client.logger.warning('Huntbot wrong password')
                except asyncio.TimeoutError:
                    client.logger.warning('Huntbot verification timeout')

            elif 'STILL HUNTING' in content:
                match = re.search(r'`(.*?)`', content)
                numbers = re.findall(r'[0-9]+', match.group(1)) if match else []
                if len(numbers) == 1:
                    wait = int(numbers[0]) * 60
                elif len(numbers) >= 2:
                    wait = int(numbers[0]) * 3600 + int(numbers[1]) * 60
                else:
                    wait = 3600
                client.cooldown_huntbot = wait + time.time()
                client.logger.info(f'Huntbot active (returns in {format_duration(wait)})')

            elif 'BACK WITH' in content:
                client.logger.info('Claimed huntbot')

        except asyncio.TimeoutError:
            client.logger.warning('Huntbot response timeout')
