POKEMEOW_DEFAULT_CONFIG = {
    'prefix': ';',

    'channel': {
        'ids': [],
        'cooldown': {'min': 300, 'max': 600},
    },

    'captcha': {'solve': True, 'attempt': 4},
    'vote': True,
    'daily': True,
    'catchbot': True,

    'hunt': {
        'enabled': True,
        'cooldown': {'min': 8, 'max': 11},
    },

    'fish': {
        'enabled': True,
        'cooldown': {'min': 21, 'max': 24},
    },

    'pokemon': {},

    'rarity': {
        'hunt': {
            'common': 'pokeball',
            'uncommon': 'pokeball',
            'rare': 'greatball',
            'super_rare': 'ultraball',
            'legendary': 'masterball',
            'shiny': 'masterball',
            'shiny_event': 'masterball',
            'shiny_full_odds': 'premierball',
        },
        'fish': {
            'common': 'pokeball',
            'uncommon': 'greatball',
            'rare': 'ultraball',
            'super_rare': 'ultraball',
            'legendary': 'diveball',
            'shiny': 'masterball',
            'shiny_event': 'masterball',
            'shiny_full_odds': 'premierball',
            'golden': 'masterball',
        },
    },

    'buy': {
        'pokeball': 50,
        'greatball': 25,
        'ultraball': 5,
        'masterball': 1,
        'diveball': 0,
    },
}
