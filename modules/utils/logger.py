import logging
import re
import sys
import time
from collections import deque

_websocket_handler = None
_streams_hooked = False
_ANSI_ESCAPE = re.compile(r'\x1b\[[0-9;]*[a-zA-Z]')


def format_duration(seconds):
    total = max(0, int(round(float(seconds))))
    hours, remainder = divmod(total, 3600)
    minutes, remaining_seconds = divmod(remainder, 60)
    parts = []
    if hours:
        parts.append(f'{hours}h')
    if minutes:
        parts.append(f'{minutes}m')
    if remaining_seconds or not parts:
        parts.append(f'{remaining_seconds}s')
    return ' '.join(parts)


class WebSocketHandler(logging.Handler):
    def __init__(self, max_buffer=100000):
        super().__init__()
        self.buffer = deque(maxlen=max_buffer)
        self.names = {}
        self.socketio = None
        self.seq = 0

    def set_socketio(self, socketio):
        self.socketio = socketio

    def emit(self, record):
        try:
            self.push(record.levelname, record.name, self.format(record), record.created)
        except Exception:
            self.handleError(record)

    def push(self, level, name, message, created=None):
        self.seq += 1
        entry = {
            'seq': self.seq,
            'time': time.strftime('%H:%M:%S', time.localtime(created or time.time())),
            'level': level,
            'name': name,
            'message': message.rstrip(),
        }
        if len(self.buffer) == self.buffer.maxlen:
            dropped = self.buffer[0]['name']
            count = self.names.get(dropped, 0) - 1
            if count:
                self.names[dropped] = count
            else:
                self.names.pop(dropped, None)
        self.buffer.append(entry)
        self.names[name] = self.names.get(name, 0) + 1
        if self.socketio:
            self.socketio.emit('log', entry, namespace='/')

    def get_buffer(self, limit=1000, before=None, after=None):
        if before is not None:
            filtered = [entry for entry in self.buffer if entry['seq'] < before]
            return filtered[-limit:], len(filtered) > limit
        if after is not None:
            filtered = [entry for entry in self.buffer if entry['seq'] > after]
            return filtered[:limit], len(filtered) > limit
        logs = list(self.buffer)
        return logs[-limit:], len(logs) > limit

    def get_names(self):
        return sorted(self.names)


class TerminalStream:
    def __init__(self, stream, level):
        self.stream = stream
        self.level = level
        self.line = ''

    def write(self, text):
        self.stream.write(text)
        self.line += text
        while '\n' in self.line:
            line, self.line = self.line.split('\n', 1)
            cleaned = _ANSI_ESCAPE.sub('', line).strip()
            if cleaned:
                get_websocket_handler().push(self.level, 'terminal', cleaned)

    def flush(self):
        self.stream.flush()
        cleaned = _ANSI_ESCAPE.sub('', self.line).strip()
        if cleaned:
            get_websocket_handler().push(self.level, 'terminal', cleaned)
        self.line = ''


def get_websocket_handler():
    global _websocket_handler
    if _websocket_handler is None:
        _websocket_handler = WebSocketHandler()
        _websocket_handler.setFormatter(logging.Formatter('%(message)s'))
    return _websocket_handler


def setup_logging():
    global _streams_hooked
    root = logging.getLogger()
    root.setLevel(logging.WARNING)

    for stream in (sys.__stdout__, sys.__stderr__):
        if stream is None:
            continue
        try:
            stream.reconfigure(encoding='utf-8', errors='replace', line_buffering=True)
        except Exception:
            try:
                stream.reconfigure(encoding='utf-8', errors='replace')
            except Exception:
                pass

    for existing in list(root.handlers):
        root.removeHandler(existing)

    console = logging.StreamHandler(sys.__stdout__ or sys.stdout)
    console.setLevel(logging.INFO)
    console.setFormatter(logging.Formatter(
        '%(asctime)s [%(levelname)s] [%(name)s] %(message)s',
        datefmt='%H:%M:%S',
    ))

    handler = get_websocket_handler()
    handler.setLevel(logging.DEBUG)

    root.addHandler(console)
    root.addHandler(handler)
    logging.captureWarnings(True)

    if not _streams_hooked and sys.__stdout__ is not None and sys.__stderr__ is not None:
        sys.stdout = TerminalStream(sys.__stdout__, 'INFO')
        sys.stderr = TerminalStream(sys.__stderr__, 'ERROR')
        _streams_hooked = True

    for noisy_name in (
        'werkzeug',
        'engineio',
        'socketio',
        'discord',
        'paddle',
        'paddlex',
        'paddleocr',
        'huggingface_hub',
        'modelscope',
        'filelock',
        'urllib3',
        'PIL',
        'asyncio',
        'curl_cffi',
        'DrissionPage',
    ):
        noisy_logger = logging.getLogger(noisy_name)
        noisy_logger.setLevel(logging.CRITICAL + 1)
        noisy_logger.propagate = True

    return handler


def get_logger(name):
    target = logging.getLogger(name)
    target.setLevel(logging.DEBUG)
    return target
