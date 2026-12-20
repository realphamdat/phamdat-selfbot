import json
import os
import socket
import threading

import flask
from flask_socketio import SocketIO

from modules.utils import cache, solver, tunnel, websocket
from modules.utils.data_store import read_json, read_text, validate_json_text, write_text
from modules.utils.logger import get_logger, get_websocket_handler

logger = get_logger('app')

app = flask.Flask(__name__)
app.config['SECRET_KEY'] = 'Phamdat Selfbot'
socketio = SocketIO(app, cors_allowed_origins='*', async_mode='threading')

bot_manager = None


def set_bot_manager(manager):
    global bot_manager
    bot_manager = manager


def _build_data_tree(root, relative_prefix=''):
    directories = []
    files = []
    for name in sorted(os.listdir(root), key=str.lower):
        full_path = os.path.join(root, name)
        relative_path = f'{relative_prefix}/{name}' if relative_prefix else name
        if os.path.isdir(full_path):
            directories.append({
                'name': name,
                'path': relative_path,
                'type': 'dir',
                'children': _build_data_tree(full_path, relative_path),
            })
        elif os.path.isfile(full_path):
            files.append({
                'name': name,
                'path': relative_path,
                'type': 'file',
            })
    return directories + files


def _resolve_data_file(relative_path):
    if not relative_path or '\\' in relative_path:
        return None
    parts = [part for part in relative_path.split('/') if part]
    if not parts or any(part in ('.', '..') for part in parts):
        return None
    base = os.path.abspath('data')
    full_path = os.path.abspath(os.path.join(base, *parts))
    try:
        if os.path.commonpath([base, full_path]) != base or full_path == base:
            return None
    except ValueError:
        return None
    return full_path if os.path.isfile(full_path) else None


@app.context_processor
def inject_captcha_config():
    return {'captcha_auto_open': solver.is_auto_open()}


@app.route('/assets/<path:filename>')
def serve_assets(filename):
    return flask.send_from_directory('assets', filename)


@app.route('/')
@app.route('/terminal')
def page_terminal():
    return flask.render_template('terminal.html')


@app.route('/captcha')
def page_captcha():
    return flask.render_template('captcha.html')


@app.route('/data')
def page_data():
    return flask.render_template('data.html')


@app.route('/api/status')
def api_status():
    running = bot_manager.is_running() if bot_manager else False
    start_time = bot_manager.start_time() if bot_manager else None
    bots = bot_manager.status() if bot_manager else {}
    return flask.jsonify({'running': running, 'start_time': start_time if running else None, 'bots': bots})


@app.route('/api/start', methods=['POST'])
def api_start():
    if not bot_manager:
        return flask.jsonify({'ok': False, 'error': 'Bot manager not initialized'}), 500
    if bot_manager.is_running():
        return flask.jsonify({'ok': False, 'error': 'Already running'})
    try:
        bot_manager.start()
        return flask.jsonify({'ok': True})
    except Exception:
        logger.exception('Failed to start macro')
        return flask.jsonify({'ok': False, 'error': 'Failed to start'}), 500


@app.route('/api/stop', methods=['POST'])
def api_stop():
    if not bot_manager:
        return flask.jsonify({'ok': False, 'error': 'Bot manager not initialized'}), 500
    try:
        bot_manager.stop()
        return flask.jsonify({'ok': True})
    except Exception:
        logger.exception('Failed to stop macro')
        return flask.jsonify({'ok': False, 'error': 'Failed to stop'}), 500


@app.route('/api/captcha/list')
def api_captcha_list():
    bot = flask.request.args.get('bot')
    return flask.jsonify(cache.all(bot))


@app.route('/api/captcha/solve', methods=['POST'])
def api_captcha_solve():
    payload = flask.request.get_json() or {}
    captcha = cache.find_by_id(payload.get('id'))
    if not captcha:
        return flask.jsonify({'ok': False, 'error': 'Captcha not found'}), 404

    answer = payload.get('answer')
    bot = captcha.get('bot')
    user_id = captcha.get('user_id')

    cache.update(bot, user_id, {'answer': answer, 'status': 'solved'})

    if bot_manager:
        bot_manager.solve_captcha(captcha, answer)

    websocket.emit('captcha_update', {'id': captcha['id'], 'bot': bot, 'action': 'processing'})
    logger.debug(f"Submitted solve for captcha {captcha['id']}")
    return flask.jsonify({'ok': True, 'status': 'processing'})


@app.route('/api/captcha/delete', methods=['POST'])
def api_captcha_delete():
    payload = flask.request.get_json() or {}
    captcha = cache.find_by_id(payload.get('id'))
    if not captcha:
        return flask.jsonify({'ok': False, 'error': 'Captcha not found'}), 404

    bot = captcha.get('bot')
    user_id = captcha.get('user_id')

    if bot_manager:
        bot_manager.delete_captcha(captcha)

    cache.resolve(bot, user_id, 'deleted')
    logger.debug(f"Deleted captcha {captcha['id']}")
    return flask.jsonify({'ok': True, 'status': 'deleted', 'removed': True})


@app.route('/api/data/files')
def api_data_files():
    try:
        return flask.jsonify(_build_data_tree('data'))
    except Exception:
        logger.exception('Failed to list files')
        return flask.jsonify([])


@app.route('/api/data/read')
def api_data_read():
    filename = flask.request.args.get('file', '')
    filepath = _resolve_data_file(filename)
    if not filepath:
        return flask.jsonify({'ok': False, 'error': 'Invalid or missing file'}), 400

    try:
        content = read_text(filepath)
        return flask.jsonify({'ok': True, 'content': content, 'filename': filename})
    except Exception:
        logger.exception(f'Failed to read: {filename}')
        return flask.jsonify({'ok': False, 'error': 'Failed to read file'}), 500


@app.route('/api/data/write', methods=['POST'])
def api_data_write():
    payload = flask.request.get_json(silent=True)
    if not payload:
        return flask.jsonify({'ok': False, 'error': 'Empty payload'}), 400

    filename = payload.get('file', '')
    content = payload.get('content', '')

    filepath = _resolve_data_file(filename)
    if not filepath:
        return flask.jsonify({'ok': False, 'error': 'Invalid or missing file'}), 400

    try:
        if filename.endswith('.json'):
            validate_json_text(content)
        write_text(filepath, content)
        logger.info(f'Saved data/{filename}')
        if filename == 'settings.json':
            websocket.emit('captcha_config', {'auto_open': solver.is_auto_open()})
        if bot_manager and not bot_manager.is_running():
            threading.Thread(target=bot_manager.reload, daemon=True).start()
        return flask.jsonify({'ok': True})
    except json.JSONDecodeError as error:
        return flask.jsonify({'ok': False, 'error': f'Invalid JSON at line {error.lineno}, column {error.colno}: {error.msg}'}), 400
    except Exception:
        logger.exception(f'Failed to write: {filename}')
        return flask.jsonify({'ok': False, 'error': 'Failed to write file'}), 500


@app.route('/api/logs')
def api_logs():
    handler = get_websocket_handler()
    limit = flask.request.args.get('limit', 1000, type=int)
    before = flask.request.args.get('before', type=int)
    after = flask.request.args.get('after', type=int)
    limit = max(1, min(limit, 1000))
    logs, has_more = handler.get_buffer(limit=limit, before=before, after=after)
    return flask.jsonify({'logs': logs, 'has_more': has_more, 'names': handler.get_names()})


@socketio.on('connect')
def handle_connect():
    websocket.emit('captcha_count', {'count': cache.count()}, room=flask.request.sid)
    websocket.emit('captcha_config', {'auto_open': solver.is_auto_open()}, room=flask.request.sid)


def _get_lan_ip():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(('8.8.8.8', 80))
            return sock.getsockname()[0]
    except Exception:
        return None


def run_server(host, port):
    lan_ip = _get_lan_ip()
    lan_suffix = f' (LAN: http://{lan_ip}:{port})' if lan_ip else ''
    logger.info(f'Web server listening on http://localhost:{port}{lan_suffix}')
    if (read_json('data/settings.json', {}) or {}).get('cloudflared'):
        tunnel.start(port)
    try:
        socketio.run(app, host=host, port=port, debug=False, use_reloader=False, allow_unsafe_werkzeug=True)
    finally:
        tunnel.stop(port)
