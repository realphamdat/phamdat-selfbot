_socketio = None


def set_socketio(socketio):
    global _socketio
    _socketio = socketio


def emit(event, data, room=None):
    if _socketio:
        if room:
            _socketio.emit(event, data, room=room, namespace='/')
        else:
            _socketio.emit(event, data, namespace='/')
