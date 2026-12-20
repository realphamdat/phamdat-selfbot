import discord

from modules.utils.component import Component


class Giveaway:
    @staticmethod
    async def join(client, message):
        if message.id in client.giveaway_joined or not message.embeds or not message.components:
            return
        if 'New Giveaway' not in str(message.embeds[0].author.name):
            return

        button = next((item for item in Component.buttons(message) if not item.disabled), None)
        if button is None:
            client.giveaway_joined.append(message.id)
            return

        try:
            await button.click()
            client.giveaway_joined.append(message.id)
            client.logger.info(f'Joined giveaway ({message.id})')
        except discord.HTTPException as error:
            if 'COMPONENT_VALIDATION_FAILED' in str(error):
                client.giveaway_joined.append(message.id)
            else:
                client.logger.warning(f'Failed to join giveaway {message.id} (HTTP {error.status})')
