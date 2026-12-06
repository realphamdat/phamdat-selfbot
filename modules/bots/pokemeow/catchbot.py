import asyncio
import datetime
import time

from modules.bots.pokemeow.daily import Daily


class Catchbot:
    @staticmethod
    def _full_text(message):
        parts = [message.content or '']
        for embed in message.embeds:
            if embed.title:
                parts.append(embed.title)
            if embed.description:
                parts.append(embed.description)
            for field in embed.fields:
                parts.append(f'{field.name} {field.value}')
            if embed.footer and embed.footer.text:
                parts.append(embed.footer.text)
        return '\n'.join(parts)

    @staticmethod
    async def run(client):
        if not client.can_run() or time.time() < client.cooldown_catchbot:
            return
        if not client.current_channel:
            return

        async with client._action_lock:
            if not client.can_run() or time.time() < client.cooldown_catchbot or not client.current_channel:
                return

            channel = client.current_channel
            await client.send_command(channel, f'{client.prefix}cb')
            client.logger.info(f'Sent {client.prefix}cb')

            try:
                message = await client.wait_for(
                    'message',
                    check=lambda item: client.is_bot_message(item, in_channel=True) and client.is_for_me(item),
                    timeout=8,
                )
            except asyncio.TimeoutError:
                client.logger.warning('Catchbot status timeout')
                return

            text = Catchbot._full_text(message)
            lower = text.lower()
            if 'captcha' in lower:
                return

            if any(key in lower for key in ('returned', 'ready to', 'cb run', 'catchbot run', 'not currently', 'idle')):
                if not client.can_run():
                    return
                await client.send_command(channel, f'{client.prefix}cb run')
                client.logger.info(f'Sent {client.prefix}cb run')
                try:
                    run_message = await client.wait_for(
                        'message',
                        check=lambda item: client.is_bot_message(item, in_channel=True) and client.is_for_me(item),
                        timeout=8,
                    )
                    run_text = Catchbot._full_text(run_message)
                    if 'not enough' in run_text.lower() or "don't have enough" in run_text.lower():
                        client.cooldown_catchbot = time.time() + 1800
                        client.logger.warning('Not enough PokeCoins for catchbot, retry in 30m')
                        return
                    wait = Daily.parse_wait(run_text) or 3600
                except asyncio.TimeoutError:
                    wait = 3600
                client.cooldown_catchbot = time.time() + wait
                client.logger.info(f'Catchbot running (returns in {datetime.timedelta(seconds=wait)})')
                return

            wait = Daily.parse_wait(text) or 1800
            client.cooldown_catchbot = time.time() + wait
            client.logger.info(f'Catchbot returns in {datetime.timedelta(seconds=wait)}')
