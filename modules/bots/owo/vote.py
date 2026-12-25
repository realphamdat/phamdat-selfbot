import asyncio
import random

from modules.utils import topgg
from modules.utils.logger import format_duration


class Vote:
    @staticmethod
    async def vote(client):
        if not client.can_run():
            return True
        client.logger.debug('Voting on top.gg')
        outcome, cooldown = await asyncio.to_thread(topgg.vote, client.BOT_ID, client.token, client.client_source)
        if outcome == 'voted':
            client.logger.info(f'Voted on top.gg (next in {format_duration(cooldown)})')
            await asyncio.sleep(cooldown)
        elif outcome == 'already':
            client.logger.info(f'Already voted on top.gg (next in {format_duration(cooldown)})')
            await asyncio.sleep(cooldown)
        elif outcome == 'unavailable':
            return False
        else:
            wait = random.randint(600, 1200)
            client.logger.warning(f'Top.gg vote failed, retry in {format_duration(wait)}')
            await asyncio.sleep(wait)
        return True
