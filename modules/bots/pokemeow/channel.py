import os
import random


class Channel:
    @staticmethod
    def _random_generator(client):
        generator = getattr(client, '_random_generator', None)
        if generator is None:
            generator = random.Random(os.urandom(32))
            client._random_generator = generator
        return generator

    @staticmethod
    async def _resolve(client, channel_id):
        channel = client.get_channel(channel_id)
        if channel is not None:
            return channel
        try:
            return await client.fetch_channel(channel_id)
        except Exception:
            return None

    @staticmethod
    async def init_channel(client):
        channels = client.config['channel']['ids']
        if not channels:
            client.logger.error('No channels configured')
            return

        in_use = {
            other.current_channel_id
            for other in client.clients
            if other is not client and other.current_channel_id is not None
        }
        candidates = [int(channel_id) for channel_id in channels]
        free = [channel_id for channel_id in candidates if channel_id not in in_use] or candidates

        client.current_channel_id = Channel._random_generator(client).choice(free)
        client.current_channel = await Channel._resolve(client, client.current_channel_id)

        if client.current_channel:
            await Channel.fetch_nickname(client)
        else:
            client.logger.error(f'Channel {client.current_channel_id} not found')

    @staticmethod
    async def fetch_nickname(client):
        try:
            guild = client.current_channel.guild
            member = await guild.fetch_member(client.user.id)
            client.nickname = member.nick or member.display_name
        except Exception:
            client.nickname = client.user.display_name

    @staticmethod
    async def change_channel(client):
        if not client.can_run():
            return
        channels = client.config['channel']['ids']
        if len(channels) <= 1:
            return

        available = [int(channel_id) for channel_id in channels if int(channel_id) != client.current_channel_id]
        if not available:
            return

        async with client._action_lock:
            client.current_channel_id = Channel._random_generator(client).choice(available)
            client.current_channel = await Channel._resolve(client, client.current_channel_id)

            if client.current_channel:
                await Channel.fetch_nickname(client)
                client.logger.info(f'Switched to #{client.current_channel.name} ({client.current_channel_id})')
            else:
                client.logger.error(f'Channel {client.current_channel_id} not found')
