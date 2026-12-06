import asyncio
import random

from modules.utils import topgg
from modules.utils.logger import format_duration


class Vote:
    @staticmethod
    async def vote(client):
        if not client.can_run():
            return
        client.logger.debug('Voting on top.gg')
        if await asyncio.to_thread(topgg.vote, client.BOT_ID, client.token):
            client.logger.info('Voted on top.gg (next in 12h)')
            await asyncio.sleep(12 * 3600)
        else:
            wait = random.randint(600, 1200)
            client.logger.warning(f'Top.gg vote failed, retry in {format_duration(wait)}')
            await asyncio.sleep(wait)
