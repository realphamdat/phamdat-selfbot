KARUTA_DEFAULT_CONFIG = {
    'prefix': 'k!',
    'vote': True,

    'channel': {
        'drop': 0,
        'spam': [],
    },

    'spam': {
        'enabled': True,
        'cooldown': {'min': 10, 'max': 20},
    },

    'drop': {
        'enabled': True,
        'cooldown': {'min': 1800, 'max': 3600},
    },

    'filter': {
        'print': 1000,
        'character': True,
        'series': True,
    },
}
