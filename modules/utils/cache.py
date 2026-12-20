import random
import threading
import time

from modules.utils import solver, websocket
from modules.utils.data_store import read_json, write_json
from modules.utils.webhook import DiscordWebhook

_lock = threading.RLock()


def _load():
    data = read_json('data/caches.json', {}) or {}
    data.setdefault('captchas', {})
    return data


def _key(bot, user_id):
    return f'{bot}_{user_id}'


def _now(offset=0):
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() + offset))


def all(bot=None):
    with _lock:
        captchas = _load()['captchas'].values()
        return [item for item in captchas if not bot or item.get('bot') == bot]


def count(bot=None):
    return len(all(bot))


def get(bot, user_id):
    with _lock:
        return _load()['captchas'].get(_key(bot, user_id))


def add(bot, user_id, payload):
    with _lock:
        data = _load()
        data['captchas'][_key(bot, user_id)] = payload
        write_json('data/caches.json', data)


def update(bot, user_id, patch):
    with _lock:
        data = _load()
        captcha = data['captchas'].get(_key(bot, user_id))
        if not captcha:
            return None
        captcha.update(patch)
        captcha['updated_at'] = _now()
        write_json('data/caches.json', data)
        return captcha


def remove(bot, user_id):
    with _lock:
        data = _load()
        if data['captchas'].pop(_key(bot, user_id), None) is None:
            return False
        write_json('data/caches.json', data)
        return True


def add_wrong_answer(bot, user_id, answer):
    with _lock:
        data = _load()
        captcha = data['captchas'].get(_key(bot, user_id))
        if captcha and answer not in captcha['wrong_answers']:
            captcha['wrong_answers'] = [*captcha['wrong_answers'], answer][-50:]
            write_json('data/caches.json', data)


def get_wrong_answers(bot, user_id):
    captcha = get(bot, user_id)
    return captcha['wrong_answers'] if captcha else []


def find_by_id(captcha_id):
    with _lock:
        return _load()['captchas'].get(captcha_id)


async def notify(client, captcha_type, message_url, data, expires_in=None):
    user = client.user
    avatar_url = str(user.avatar.url) if user.avatar else f'https://cdn.discordapp.com/embed/avatars/{random.randint(0, 5)}.png'
    payload = {
        'id': _key(client.bot_name, user.id),
        'user_id': str(user.id),
        'display_name': user.display_name,
        'username': str(user.name),
        'avatar_url': avatar_url,
        'bot': client.bot_name,
        'type': captcha_type,
        'status': 'pending',
        'answer': None,
        'data': data,
        'message_url': message_url,
        'created_at': _now(),
        'expires_at': _now(expires_in) if expires_in else None,
        'wrong_answers': [],
    }
    add(client.bot_name, user.id, payload)
    websocket.emit('captcha_config', {'auto_open': solver.is_auto_open()})
    websocket.emit('captcha_new', payload)
    websocket.emit('captcha_count', {'count': count()})
    websocket.emit('notification', {'title': f'Captcha [{client.bot_name}] - {user.display_name}', 'body': f'{captcha_type} captcha detected!', 'tag': f'captcha_{user.id}'})
    client.logger.debug(f'Captcha queued on web UI ({captcha_type})')

    webhook = (read_json('data/settings.json', {}) or {}).get('discord_webhook')
    if webhook:
        await DiscordWebhook.send(
            webhook_url=webhook.get('url', ''),
            user_name=user.display_name,
            user_avatar=avatar_url,
            content=webhook.get('content', '@everyone @here'),
            title='CAPTCHA DETECTED',
            description=message_url,
        )


def resolve(bot, user_id, action='solved'):
    remove(bot, user_id)
    websocket.emit('captcha_update', {'id': _key(bot, user_id), 'bot': bot, 'action': action})
    websocket.emit('captcha_count', {'count': count()})
