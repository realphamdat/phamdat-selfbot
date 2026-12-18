import asyncio
import random

import discord

from modules.utils.http import DEFAULT_ATTEMPTS


def _children(node):
    yield from getattr(node, 'children', None) or ()
    yield from getattr(node, 'components', None) or ()
    yield from getattr(node, 'items', None) or ()
    accessory = getattr(node, 'accessory', None)
    if accessory is not None:
        yield accessory
    inner = getattr(node, 'component', None)
    if inner is not None:
        yield inner


class Component:
    @staticmethod
    def walk(node):
        yield node
        for child in _children(node):
            yield from Component.walk(child)

    @staticmethod
    def nodes(message):
        for component in getattr(message, 'components', None) or ():
            yield from Component.walk(component)

    @staticmethod
    def text(target):
        if hasattr(target, 'embeds'):
            return '\n'.join(part for part in map(Component.text, target.components or ()) if part)
        parts = [getattr(target, 'content', None)]
        parts.extend(Component.text(child) for child in _children(target))
        return '\n'.join(part for part in parts if part)

    @staticmethod
    def buttons(message):
        for node in Component.nodes(message):
            if callable(getattr(node, 'click', None)) and node.url is None and node.sku_id is None:
                yield node

    @staticmethod
    def media(message):
        for node in Component.nodes(message):
            media = getattr(node, 'media', None)
            if media is not None:
                yield media

    @staticmethod
    async def click_until(client, message, find_button, is_done, attempts=DEFAULT_ATTEMPTS):
        for attempt in range(attempts):
            button = find_button(message)
            if button is None:
                return message, is_done(message)

            await asyncio.sleep(random.uniform(0.6, 1.1))
            waiter = asyncio.create_task(client.wait_for(
                'raw_message_edit',
                check=lambda raw: raw.message_id == message.id,
                timeout=8,
            ))
            try:
                await button.click()
            except discord.HTTPException:
                waiter.cancel()
                await asyncio.gather(waiter, return_exceptions=True)
            else:
                try:
                    raw = await waiter
                    updated = getattr(raw, 'message', None)
                    if updated is not None:
                        message = updated
                except asyncio.TimeoutError:
                    pass

            if not is_done(message):
                try:
                    message = await message.channel.fetch_message(message.id)
                except discord.HTTPException:
                    pass

            if is_done(message):
                return message, True
            if attempt + 1 < attempts:
                await asyncio.sleep(random.uniform(1.0, 2.0))

        return message, is_done(message)
