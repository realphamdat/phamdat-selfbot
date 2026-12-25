import asyncio
import base64
import copy
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import uuid

import curl_cffi
from curl_cffi import requests as curl_requests
import tzlocal

from modules.utils.logger import get_logger

logger = get_logger('identity')

DEFAULT_SOURCE = 'chrome'
ROTATE_INTERVAL = 30 * 60
METADATA_TTL = 30 * 60
SESSION_CHECK_TTL = 5 * 60

FALLBACK_BUILD_NUMBER = 700817
FALLBACK_CHROME_MAJOR = 160
FALLBACK_FIREFOX_MAJOR = 162
FALLBACK_EDGE_MAJOR = 159
FALLBACK_SAFARI_VERSION = '26.0'
FALLBACK_DESKTOP_VERSION = '1.0.9275'
FALLBACK_ELECTRON_VERSION = '44.13.2'
FALLBACK_ELECTRON_CHROMIUM = '152.0.7977.169'
FALLBACK_NATIVE_BUILD = 101988

LOGIN_URL = 'https://discord.com/login'
APP_URL = 'https://discord.com/app'
SESSIONS_URL = 'https://discord.com/api/v9/auth/sessions'
EXPERIMENTS_URL = 'https://discord.com/api/v9/experiments?with_guild_experiments=true'
CHROME_VERSION_URL = 'https://versionhistory.googleapis.com/v1/chrome/platforms/win/channels/stable/versions'
FIREFOX_VERSION_URL = 'https://product-details.mozilla.org/1.0/firefox_versions.json'
EDGE_VERSION_URL = 'https://edgeupdates.microsoft.com/api/products'
SAFARI_VERSION_URL = 'https://developer.apple.com/tutorials/data/documentation/safari-release-notes.json'
DESKTOP_MANIFEST_URL = 'https://updates.discord.com/distributions/app/manifests/latest?channel=stable&platform=win&arch=x64'
CORDAPI_BASE_URL = 'https://cordapi.dolfi.es/api/v2/properties'

BUILD_NUMBER_PATTERNS = (
    re.compile(r'"BUILD_NUMBER"\s*:\s*"(\d{4,8})"'),
    re.compile(r'build(?:_?[nN]umber|Number)["\s:]+["\s]*(\d{4,8})'),
)
ASSET_PATTERN = re.compile(r'/assets/([a-zA-Z0-9._-]+)\.js')
USER_AGENT_BROWSER_PATTERNS = (
    ('discord_desktop', re.compile(r'discord/\d', re.IGNORECASE)),
    ('edge', re.compile(r'\bEdg(?:e|A|iOS)?/\d')),
    ('opera', re.compile(r'\b(?:OPR|Opera)/\d')),
    ('firefox', re.compile(r'\bFirefox/\d')),
    ('safari', re.compile(r'\bVersion/[\d.]+.*Safari/')),
    ('chrome', re.compile(r'\bChrome/\d')),
)

LAUNCH_SIGNATURE_MASK = (
    ~0b00000000100000000001000000010000000010000001000000001000000000000010000010000001000000000100000000000001000000000000100000000000
    & ((1 << 128) - 1)
)
CHROMIUM_GREASE_CHARS = (' ', '(', ':', '-', '.', '/', ')', ';', '=', '?', '_')
CHROMIUM_GREASE_VERSIONS = ('8', '99', '24')
CHROMIUM_ORDERS_2 = ((0, 1), (1, 0))
CHROMIUM_ORDERS_3 = ((0, 1, 2), (0, 2, 1), (1, 0, 2), (1, 2, 0), (2, 0, 1), (2, 1, 0))

PROFILES = {
    'chrome': {
        'kind': 'web',
        'browser': 'Chrome',
        'os_name': 'Windows',
        'os_version': '10',
        'platform': 'Windows',
        'library_browser_type': 'chrome',
        'hint_brand': 'Google Chrome',
    },
    'brave': {
        'kind': 'web',
        'browser': 'Chrome',
        'os_name': 'Windows',
        'os_version': '10',
        'platform': 'Windows',
        'library_browser_type': 'chrome',
        'hint_brand': 'Brave',
    },
    'edge': {
        'kind': 'web',
        'browser': 'Edge',
        'os_name': 'Windows',
        'os_version': '10',
        'platform': 'Windows',
        'library_browser_type': 'edge',
        'hint_brand': 'Microsoft Edge',
    },
    'firefox': {
        'kind': 'web',
        'browser': 'Firefox',
        'os_name': 'Windows',
        'os_version': '10',
        'platform': 'Windows',
        'library_browser_type': 'firefox',
        'hint_brand': None,
    },
    'safari': {
        'kind': 'web',
        'browser': 'Safari',
        'os_name': 'Mac OS X',
        'os_version': '10.15.7',
        'platform': 'macOS',
        'library_browser_type': 'safari',
        'hint_brand': None,
    },
    'opera': {
        'kind': 'web',
        'browser': 'Opera',
        'os_name': 'Windows',
        'os_version': '10',
        'platform': 'Windows',
        'library_browser_type': 'chrome',
        'hint_brand': 'Opera',
    },
    'discord_desktop': {
        'kind': 'desktop',
        'browser': 'Discord Client',
        'os_name': 'Windows',
        'os_version': '10.0.26100',
        'platform': 'Windows',
        'library_browser_type': 'electron',
        'hint_brand': None,
    },
    'discord_android': {
        'kind': 'mobile',
        'browser': 'Discord Android',
        'os_name': 'Android',
        'os_version': '14',
        'platform': 'Android',
        'library_browser_type': 'chrome',
        'hint_brand': None,
        'user_agent': 'Discord-Android/260013;RNA',
    },
    'discord_ios': {
        'kind': 'mobile',
        'browser': 'Discord iOS',
        'os_name': 'iOS',
        'os_version': '18.6',
        'platform': 'iOS',
        'library_browser_type': 'safari',
        'hint_brand': None,
        'user_agent': 'Discord/70000 CFNetwork/1568.300.101 Darwin/24.2.0',
    },
    'chrome_android': {
        'kind': 'web',
        'browser': 'Android Chrome',
        'os_name': 'Android',
        'os_version': '10',
        'platform': 'Android',
        'library_browser_type': 'chrome',
        'hint_brand': 'Google Chrome',
    },
    'firefox_android': {
        'kind': 'web',
        'browser': 'Android Firefox',
        'os_name': 'Android',
        'os_version': '10',
        'platform': 'Android',
        'library_browser_type': 'firefox',
        'hint_brand': None,
    },
    'safari_ios': {
        'kind': 'web',
        'browser': 'Mobile Safari',
        'os_name': 'iOS',
        'os_version': '18.6',
        'platform': 'iOS',
        'library_browser_type': 'safari',
        'hint_brand': None,
    },
}

SOURCE_ALIASES = {
    'desktop': 'discord_desktop',
    'discord': 'discord_desktop',
    'discord client': 'discord_desktop',
    'discord_client': 'discord_desktop',
    'electron': 'discord_desktop',
    'windows': 'discord_desktop',
    'microsoft edge': 'edge',
    'android': 'discord_android',
    'ios': 'discord_ios',
    'android chrome': 'chrome_android',
    'android firefox': 'firefox_android',
    'mobile safari': 'safari_ios',
}

PLATFORM_TO_SOURCE = {
    'Chrome': 'chrome',
    'Edge': 'edge',
    'Firefox': 'firefox',
    'Safari': 'safari',
    'Opera': 'opera',
    'Discord Client': 'discord_desktop',
    'Discord Android': 'discord_android',
    'Discord iOS': 'discord_ios',
    'Android Chrome': 'chrome_android',
    'Android Firefox': 'firefox_android',
    'Mobile Safari': 'safari_ios',
}

LOCAL_BROWSER_SUBPATHS = (
    ('chrome-win64', 'chrome.exe'),
    ('chrome-win32', 'chrome.exe'),
    ('chrome-linux64', 'chrome'),
    ('chrome-linux-arm64', 'chrome'),
    ('chrome-linux', 'chrome'),
    ('chrome-mac-arm64', 'Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'),
    ('chrome-mac-x64', 'Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'),
)
SYSTEM_BROWSER_BINARIES = ('google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser', 'microsoft-edge', 'brave-browser')

_metadata_lock = threading.Lock()
_metadata_cache = {}
_session_lock = threading.Lock()
_session_cache = {}
_http_patched = False


class InvalidTokenError(ValueError):
    pass


def normalize_source(raw):
    if not raw:
        return None
    cleaned = str(raw).strip().lower()
    if cleaned in ('auto', 'browser'):
        return cleaned
    if cleaned in PROFILES:
        return cleaned
    return SOURCE_ALIASES.get(cleaned)


def supported_sources():
    return tuple(PROFILES) + ('auto', 'browser')


def default_source():
    try:
        with open('data/settings.json', encoding='utf-8') as handle:
            settings = json.load(handle)
        if isinstance(settings, dict):
            normalized = normalize_source(settings.get('client_source'))
            if normalized:
                return normalized
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        pass
    return DEFAULT_SOURCE


def local_timezone():
    try:
        timezone_name = tzlocal.get_localzone_name()
        if timezone_name:
            return timezone_name
    except Exception:
        pass
    return 'UTC'


def generate_launch_signature():
    return str(uuid.UUID(int=uuid.uuid4().int & LAUNCH_SIGNATURE_MASK))


def impersonate_for(library_browser_type, platform='Windows'):
    impersonate = curl_requests.impersonate
    try:
        if platform == 'iOS':
            return impersonate.DEFAULT_SAFARI_IOS
        if library_browser_type == 'firefox':
            return impersonate.DEFAULT_FIREFOX
        if library_browser_type == 'safari':
            return impersonate.DEFAULT_SAFARI
        if platform == 'Android':
            return impersonate.DEFAULT_CHROME_ANDROID
        return impersonate.DEFAULT_CHROME
    except Exception:
        return 'chrome'


def chromium_user_agent(major, source='chrome', platform='Windows'):
    if platform == 'Android':
        platform_token = 'Linux; Android 10; K'
        tail = 'Mobile Safari/537.36'
    elif platform == 'macOS':
        platform_token = 'Macintosh; Intel Mac OS X 10_15_7'
        tail = 'Safari/537.36'
    else:
        platform_token = 'Windows NT 10.0; Win64; x64'
        tail = 'Safari/537.36'
    agent = f'Mozilla/5.0 ({platform_token}) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{major}.0.0.0 {tail}'
    if source in ('edge', 'edge_android'):
        return f'{agent} Edg/{major}.0.0.0'
    if source == 'opera':
        return f'{agent} OPR/142.0.0.0'
    return agent


def firefox_user_agent(major, platform='Windows'):
    if platform == 'Android':
        return f'Mozilla/5.0 (Android 10; Mobile; rv:{major}.0) Gecko/{major}.0 Firefox/{major}.0'
    return f'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:{major}.0) Gecko/20100101 Firefox/{major}.0'


def safari_user_agent(version, platform='macOS'):
    if platform == 'iOS':
        return (
            'Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 '
            f'(KHTML, like Gecko) Version/{version} Mobile/15E148 Safari/604.1'
        )
    return (
        'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 '
        f'(KHTML, like Gecko) Version/{version} Safari/605.1.15'
    )


def chromium_brand_version_list(major, brand='Google Chrome'):
    grease_brand = (
        f'Not{CHROMIUM_GREASE_CHARS[major % len(CHROMIUM_GREASE_CHARS)]}'
        f'A{CHROMIUM_GREASE_CHARS[(major + 1) % len(CHROMIUM_GREASE_CHARS)]}Brand'
    )
    grease_version = CHROMIUM_GREASE_VERSIONS[major % len(CHROMIUM_GREASE_VERSIONS)]
    items = [(grease_brand, grease_version), ('Chromium', str(major))]
    if brand:
        items.append((brand, str(major)))
    orders = CHROMIUM_ORDERS_3 if len(items) == 3 else CHROMIUM_ORDERS_2
    order = orders[major % len(orders)]
    arranged = [None] * len(items)
    for position, item_index in enumerate(order):
        arranged[item_index] = items[position]
    return arranged


def build_client_hints(library_browser_type, major, hint_brand=None, platform='Windows'):
    if library_browser_type in ('chrome', 'edge', 'electron'):
        brands = ', '.join(
            f'"{brand}";v="{version}"'
            for brand, version in chromium_brand_version_list(major, hint_brand)
        )
        return {
            'Priority': 'u=0, i',
            'Sec-CH-UA': brands,
            'Sec-CH-UA-Mobile': '?1' if platform in ('Android', 'iOS') else '?0',
            'Sec-CH-UA-Platform': f'"{platform}"',
        }
    if library_browser_type == 'firefox':
        return {'Alt-Used': 'discord.com', 'TE': 'trailers'}
    if library_browser_type == 'safari':
        return {'Priority': 'u=3, i'}
    return {}


def ws_upgrade_headers(user_agent, client_hints=None):
    headers = {
        'Accept': '*/*',
        'Accept-Encoding': 'gzip, deflate, br, zstd',
        'Accept-Language': 'en-US,en;q=0.9',
        'Cache-Control': 'no-cache',
        'Origin': 'https://discord.com',
        'Pragma': 'no-cache',
        'Sec-Fetch-Dest': 'empty',
        'Sec-Fetch-Mode': 'websocket',
        'Sec-Fetch-Site': 'cross-site',
        'Sec-WebSocket-Extensions': 'permessage-deflate; client_max_window_bits',
        'User-Agent': user_agent,
    }
    if client_hints:
        for key, value in client_hints.items():
            if key.lower().startswith('sec-ch-ua'):
                headers[key] = value
    return headers


def _cached_fetch(key, loader, ttl=METADATA_TTL):
    now = time.time()
    with _metadata_lock:
        entry = _metadata_cache.get(key)
        if entry and now - entry[0] < ttl:
            return copy.deepcopy(entry[1])
    value = loader()
    with _metadata_lock:
        _metadata_cache[key] = (time.time(), copy.deepcopy(value))
    return value


def _curl_request(method, url, impersonate='chrome', headers=None, timeout=15, attempts=2):
    last_error = None
    for attempt in range(1, attempts + 1):
        try:
            with curl_requests.Session(impersonate=impersonate, default_headers=False) as session:
                response = session.request(method, url, headers=headers or {}, timeout=timeout)
                if response.status_code in (200, 202):
                    return response, session.cookies.get_dict()
                last_error = RuntimeError(f'HTTP {response.status_code}')
        except Exception as error:
            last_error = error
        if attempt < attempts:
            time.sleep(2 ** (attempt - 1))
    raise last_error


def _fetch_chrome_major():
    try:
        response, _ = _curl_request('GET', CHROME_VERSION_URL, impersonate='chrome', timeout=10)
        data = response.json()
        return int(str(data['versions'][0]['version']).split('.')[0])
    except Exception:
        return FALLBACK_CHROME_MAJOR


def _fetch_firefox_major():
    try:
        response, _ = _curl_request('GET', FIREFOX_VERSION_URL, impersonate='chrome', timeout=10)
        data = response.json()
        return int(str(data['LATEST_FIREFOX_VERSION']).split('.')[0])
    except Exception:
        return FALLBACK_FIREFOX_MAJOR


def _fetch_edge_major():
    try:
        response, _ = _curl_request('GET', EDGE_VERSION_URL, impersonate='chrome', timeout=10)
        versions = []
        for product in response.json():
            if product.get('Product') != 'Stable':
                continue
            for release in product.get('Releases') or []:
                if release.get('Platform') == 'Windows' and release.get('ProductVersion'):
                    versions.append(release['ProductVersion'])
        if versions:
            newest = max(versions, key=lambda item: [int(part) for part in re.findall(r'\d+', item)] or [0])
            return int(newest.split('.')[0])
    except Exception:
        pass
    return FALLBACK_EDGE_MAJOR


def _fetch_safari_version():
    try:
        response, _ = _curl_request('GET', SAFARI_VERSION_URL, impersonate='chrome', timeout=10)
        data = response.json()
        for section in data.get('topicSections') or []:
            for identifier in section.get('identifiers') or []:
                reference = (data.get('references') or {}).get(identifier) or {}
                abstract = reference.get('abstract') or []
                if abstract and 'Beta' not in abstract[0].get('title', ''):
                    return reference['title'].split(' ')[1]
    except Exception:
        pass
    return FALLBACK_SAFARI_VERSION


def chrome_major_version():
    return _cached_fetch('chrome_major', _fetch_chrome_major)


def _extract_build_number(text):
    for pattern in BUILD_NUMBER_PATTERNS:
        match = pattern.search(text)
        if match:
            return int(match.group(1))
    return None


def _find_browser_binary():
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
    for folder, binary in LOCAL_BROWSER_SUBPATHS:
        candidate = os.path.join(root, folder, binary)
        if os.path.isfile(candidate):
            return candidate
    for binary in SYSTEM_BROWSER_BINARIES:
        found = shutil.which(binary)
        if found:
            return found
    if os.name == 'nt':
        roots = (os.environ.get('PROGRAMFILES'), os.environ.get('PROGRAMFILES(X86)'), os.environ.get('LOCALAPPDATA'))
        suffixes = (
            ('Google', 'Chrome', 'Application', 'chrome.exe'),
            ('Microsoft', 'Edge', 'Application', 'msedge.exe'),
            ('BraveSoftware', 'Brave-Browser', 'Application', 'brave.exe'),
        )
        for base in roots:
            if not base:
                continue
            for parts in suffixes:
                candidate = os.path.join(base, *parts)
                if os.path.isfile(candidate):
                    return candidate
    elif sys.platform == 'darwin':
        for candidate in (
            '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
            '/Applications/Chromium.app/Contents/MacOS/Chromium',
            '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
        ):
            if os.path.isfile(candidate):
                return candidate
    return None


def _capture_browser_snapshot():
    browser_path = _find_browser_binary()
    if not browser_path:
        return None
    try:
        from DrissionPage import ChromiumOptions, ChromiumPage
    except ImportError:
        return None

    profile_dir = tempfile.mkdtemp(prefix='identity_browser_')
    page = None
    try:
        options = ChromiumOptions().set_browser_path(browser_path).set_tmp_path(profile_dir).auto_port()
        options.headless(True)
        options.set_argument('--disable-gpu')
        options.set_argument('--mute-audio')
        options.set_argument('--disable-blink-features', 'AutomationControlled')
        if sys.platform.startswith(('linux', 'android')):
            options.set_argument('--no-sandbox')
            options.set_argument('--disable-dev-shm-usage')

        page = ChromiumPage(options)
        page.listen.start('discord.com/api/v9')
        page.get(LOGIN_URL)
        packet = page.listen.wait(timeout=15)

        build_number = None
        global_env = page.run_js(
            'return window.GLOBAL_ENV ? {BUILD_NUMBER: window.GLOBAL_ENV.BUILD_NUMBER} : null'
        )
        if isinstance(global_env, dict) and str(global_env.get('BUILD_NUMBER', '')).isdigit():
            build_number = int(global_env['BUILD_NUMBER'])

        raw_user_agent = str(page.run_js('return navigator.userAgent') or '')
        user_agent = raw_user_agent.replace('HeadlessChrome/', 'Chrome/')
        user_agent_data = page.run_js(
            'return navigator.userAgentData ? {brands: navigator.userAgentData.brands, '
            'mobile: navigator.userAgentData.mobile, platform: navigator.userAgentData.platform} : null'
        )

        cookies = {item['name']: item['value'] for item in (page.cookies() or []) if item.get('name') and item.get('value')}
        super_properties = None
        if packet:
            headers = {key.lower(): value for key, value in packet.request.headers.items()}
            encoded = headers.get('x-super-properties')
            if encoded:
                try:
                    super_properties = json.loads(base64.b64decode(encoded).decode('utf-8'))
                    if isinstance(super_properties, dict):
                        if 'browser_user_agent' in super_properties:
                            super_properties['browser_user_agent'] = str(super_properties['browser_user_agent']).replace(
                                'HeadlessChrome/', 'Chrome/'
                            )
                        if not build_number and super_properties.get('client_build_number'):
                            build_number = int(super_properties['client_build_number'])
                except Exception:
                    super_properties = None

        sec_ch_ua = None
        if isinstance(user_agent_data, dict) and user_agent_data.get('brands'):
            sec_ch_ua = ', '.join(
                f'"{entry["brand"]}";v="{entry["version"]}"'
                for entry in user_agent_data['brands']
            )

        return {
            'build_number': build_number,
            'cookies': cookies,
            'user_agent': user_agent,
            'sec_ch_ua': sec_ch_ua,
            'super_properties': super_properties,
        }
    except Exception as error:
        logger.debug(f'Browser identity capture failed: {error}')
        return None
    finally:
        if page is not None:
            try:
                page.quit()
            except Exception:
                pass
        shutil.rmtree(profile_dir, ignore_errors=True)


def _fetch_http_login_snapshot(impersonate, user_agent, client_hints):
    headers = {
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        'Accept-Encoding': 'gzip, deflate, br, zstd',
        'Accept-Language': 'en-US,en;q=0.9',
        'Sec-Fetch-Dest': 'document',
        'Sec-Fetch-Mode': 'navigate',
        'Sec-Fetch-Site': 'none',
        'Sec-Fetch-User': '?1',
        'Upgrade-Insecure-Requests': '1',
        'User-Agent': user_agent,
    }
    for key, value in client_hints.items():
        if key.lower().startswith('sec-ch-ua'):
            headers[key] = value

    build_number = None
    cookies = {}
    with curl_requests.Session(impersonate=impersonate, default_headers=False) as session:
        login_response = session.get(LOGIN_URL, headers=headers, timeout=15)
        if login_response.status_code == 200:
            build_number = _extract_build_number(login_response.text)
            cookies.update(session.cookies.get_dict())
        if not build_number:
            app_response = session.get(APP_URL, headers=headers, timeout=15)
            cookies.update(session.cookies.get_dict())
            if app_response.status_code == 200:
                build_number = _extract_build_number(app_response.text)
                if not build_number:
                    scripts = ASSET_PATTERN.findall(app_response.text)
                    candidates = [name for name in scripts if name.startswith('web.')] + scripts[-5:]
                    for asset_name in dict.fromkeys(candidates):
                        asset_response = session.get(
                            f'https://discord.com/assets/{asset_name}.js',
                            headers={'User-Agent': user_agent, 'Accept': '*/*'},
                            timeout=15,
                        )
                        if asset_response.status_code == 200:
                            build_number = _extract_build_number(asset_response.text)
                            if build_number:
                                break
    return build_number, cookies


def _fetch_cordapi_properties(kind, browser=None):
    params = f'?browser={browser}' if browser else ''
    headers = {'User-Agent': f'curl_cffi/{curl_cffi.__version__}'}
    for attempt in range(3):
        response, _ = _curl_request(
            'POST',
            f'{CORDAPI_BASE_URL}/{kind}{params}',
            impersonate='chrome',
            headers=headers,
            timeout=10,
            attempts=1,
        )
        data = response.json()
        if response.status_code == 200 and isinstance(data, dict) and data.get('properties'):
            return data
        if response.status_code == 202 and attempt < 2:
            retry_after = float(data.get('retry_after', 2.0)) if isinstance(data, dict) else 2.0
            time.sleep(min(retry_after, 3.0))
            continue
        break
    raise RuntimeError(f'CordAPI properties unavailable for {kind}')


def _fetch_desktop_properties():
    try:
        return _fetch_cordapi_properties('windows')
    except Exception:
        pass

    host_version = FALLBACK_DESKTOP_VERSION
    try:
        response, _ = _curl_request(
            'GET',
            DESKTOP_MANIFEST_URL,
            impersonate='chrome',
            headers={'User-Agent': 'Discord-Updater/1'},
            timeout=10,
            attempts=1,
        )
        raw_version = (response.json().get('full') or {}).get('host_version')
        if isinstance(raw_version, list) and raw_version:
            host_version = '.'.join(str(part) for part in raw_version[:3])
    except Exception:
        pass

    build_number, _ = fetch_login_identity('chrome', chromium_user_agent(chrome_major_version()), {})
    user_agent = (
        f'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) '
        f'discord/{host_version} Chrome/{FALLBACK_ELECTRON_CHROMIUM} Electron/{FALLBACK_ELECTRON_VERSION} Safari/537.36'
    )
    properties = {
        'os': 'Windows',
        'browser': 'Discord Client',
        'release_channel': 'stable',
        'client_version': host_version,
        'os_version': '10.0.26100',
        'os_arch': 'x64',
        'app_arch': 'x64',
        'system_locale': 'en-US',
        'has_client_mods': False,
        'client_launch_id': str(uuid.uuid4()),
        'browser_user_agent': user_agent,
        'browser_version': FALLBACK_ELECTRON_VERSION,
        'os_sdk_version': '26100',
        'client_build_number': build_number,
        'native_build_number': FALLBACK_NATIVE_BUILD,
        'client_event_source': None,
        'launch_signature': generate_launch_signature(),
        'client_heartbeat_session_id': str(uuid.uuid4()),
        'client_app_state': 'focused',
    }
    return {
        'properties': properties,
        'extra_gateway_properties': {'is_fast_connect': False, 'gateway_connect_reasons': 'AppSkeleton'},
        'metadata': {'native_chrome_version': FALLBACK_ELECTRON_CHROMIUM},
    }


def fetch_login_identity(impersonate, user_agent, client_hints):
    try:
        build_number, cookies = _fetch_http_login_snapshot(impersonate, user_agent, client_hints)
        if build_number:
            return build_number, cookies
    except Exception as error:
        logger.debug(f'HTTP login scrape failed: {error}')

    snapshot = _capture_browser_snapshot()
    if snapshot and snapshot.get('build_number'):
        return snapshot['build_number'], snapshot.get('cookies') or {}

    try:
        data = _fetch_cordapi_properties('web')
        build_number = int(data['properties']['client_build_number'])
        return build_number, {}
    except Exception:
        pass

    logger.warning(f'Could not fetch live client build number, using fallback {FALLBACK_BUILD_NUMBER}')
    return FALLBACK_BUILD_NUMBER, {}


def _detect_source_from_user_agent(user_agent):
    if not user_agent:
        return None
    for source, pattern in USER_AGENT_BROWSER_PATTERNS:
        if pattern.search(user_agent):
            return source
    return None


def _detect_source_from_payload(payload):
    if not isinstance(payload, dict):
        return None
    explicit = normalize_source(payload.get('source') or payload.get('client_source'))
    if explicit and explicit in PROFILES:
        return explicit
    super_properties = payload.get('super_properties')
    if isinstance(super_properties, dict):
        browser = super_properties.get('browser')
        if browser in PLATFORM_TO_SOURCE:
            detected = PLATFORM_TO_SOURCE[browser]
            if detected == 'chrome' and 'Brave' in str(payload.get('sec_ch_ua') or ''):
                return 'brave'
            return detected
    browser = payload.get('browser')
    if browser in PLATFORM_TO_SOURCE:
        return PLATFORM_TO_SOURCE[browser]
    sec_ch_ua = str(payload.get('sec_ch_ua') or '')
    if 'Brave' in sec_ch_ua:
        return 'brave'
    if 'Microsoft Edge' in sec_ch_ua:
        return 'edge'
    if 'Opera' in sec_ch_ua:
        return 'opera'
    return _detect_source_from_user_agent(payload.get('user_agent') or payload.get('browser_user_agent'))


def parse_token_entry(line, default=None):
    stripped = str(line or '').strip()
    if not stripped or stripped.startswith('#'):
        return None, None, None
    if stripped.startswith('{'):
        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict) and payload.get('token'):
            token = str(payload['token']).strip()
            source = _detect_source_from_payload(payload) or normalize_source(default)
            return token, source, payload
    token, separator, raw_source = stripped.partition('|')
    token = token.strip()
    if not token:
        return None, None, None
    source = normalize_source(raw_source) if separator and raw_source.strip() else normalize_source(default)
    return token, source, None


def _fetch_token_sessions(token):
    now = time.time()
    with _session_lock:
        entry = _session_cache.get(token)
        if entry and now - entry[0] < SESSION_CHECK_TTL:
            return entry[1]

    major = chrome_major_version()
    headers = {
        'Authorization': token,
        'Accept': '*/*',
        'Accept-Language': 'en-US,en;q=0.9',
        'User-Agent': chromium_user_agent(major),
        'X-Discord-Locale': 'en-US',
        'Content-Type': 'application/json',
    }
    try:
        with curl_requests.Session(impersonate=impersonate_for('chrome'), default_headers=False) as session:
            response = session.get(SESSIONS_URL, headers=headers, timeout=15)
    except Exception as error:
        logger.debug(f'Session check failed: {error}')
        return None

    if response.status_code == 401:
        raise InvalidTokenError('Improper token has been passed')
    if response.status_code != 200:
        return None

    try:
        sessions = response.json().get('user_sessions') or []
    except Exception:
        return None

    with _session_lock:
        _session_cache[token] = (time.time(), sessions)
    return sessions


def resolve_source_for_token(token, configured_source=None):
    source = normalize_source(configured_source) or default_source()
    if not token:
        return DEFAULT_SOURCE if source in ('auto', 'browser') else source

    sessions = _fetch_token_sessions(token)
    if not sessions:
        return DEFAULT_SOURCE if source == 'auto' else source

    active_platforms = set()
    for item in sessions:
        platform = (item.get('client_info') or {}).get('platform')
        if platform:
            active_platforms.add(platform)

    if not active_platforms:
        return DEFAULT_SOURCE if source == 'auto' else source

    ordered = sorted(sessions, key=lambda item: item.get('approx_last_used_time') or '', reverse=True)
    detected = None
    for item in ordered:
        platform = (item.get('client_info') or {}).get('platform')
        if platform in PLATFORM_TO_SOURCE:
            detected = PLATFORM_TO_SOURCE[platform]
            break

    if source == 'auto':
        return detected or DEFAULT_SOURCE
    if source == 'browser':
        if 'Chrome' in active_platforms or 'Edge' in active_platforms:
            return 'browser'
        if detected:
            logger.warning(f'Token session uses {sorted(active_platforms)[0]!r}, switching from browser to {detected!r}')
            return detected
        return 'browser'

    expected_browser = PROFILES[source]['browser']
    if expected_browser in active_platforms:
        return source
    if detected:
        logger.warning(
            f'Configured client_source {source!r} ({expected_browser}) mismatches active session '
            f'{sorted(active_platforms)}, switching to {detected!r}'
        )
        return detected
    return source


def _build_client_headers_context_class():
    from discord.tracking import HeadersContext

    class _ClientHeadersContext(HeadersContext):
        def __init__(self, *, client_hints_override=None, user_agent_override=None, **kwargs):
            super().__init__(**kwargs)
            if client_hints_override is not None:
                self.client_hints = dict(client_hints_override)
            if user_agent_override:
                self.user_agent = user_agent_override

    return _ClientHeadersContext


class Identity:
    def __init__(self, source=DEFAULT_SOURCE, captured=None):
        normalized = normalize_source(source) or DEFAULT_SOURCE
        browser_snapshot = None
        if normalized == 'browser':
            browser_snapshot = _capture_browser_snapshot()
            if browser_snapshot:
                detected = _detect_source_from_user_agent(browser_snapshot.get('user_agent'))
                normalized = detected if detected in PROFILES else 'chrome'
            else:
                normalized = 'chrome'

        if captured and normalized not in PROFILES:
            normalized = _detect_source_from_payload(captured) or DEFAULT_SOURCE

        profile = PROFILES[normalized]
        self.source = normalized
        self.kind = profile['kind']
        self.browser = profile['browser']
        self.platform = profile['platform']
        self.library_browser_type = profile['library_browser_type']
        self.hint_brand = profile['hint_brand']
        self.impersonate = impersonate_for(self.library_browser_type, self.platform)
        self.extra_gateway_properties = {'is_fast_connect': False, 'gateway_connect_reasons': 'AppSkeleton'}
        self.cookies = {}
        self.cookie_header = ''
        self.locale = 'en-US'
        self.timezone = local_timezone()

        if self.kind == 'desktop':
            desktop_data = _cached_fetch('desktop_properties', _fetch_desktop_properties)
            properties = copy.deepcopy(desktop_data['properties'])
            properties['system_locale'] = self.locale
            properties['client_launch_id'] = str(uuid.uuid4())
            properties['launch_signature'] = generate_launch_signature()
            properties['client_heartbeat_session_id'] = str(uuid.uuid4())
            properties['client_app_state'] = 'focused'
            self.super_properties = properties
            self.extra_gateway_properties = dict(
                desktop_data.get('extra_gateway_properties') or self.extra_gateway_properties
            )
            self.user_agent = properties['browser_user_agent']
            self.browser_version = properties['browser_version']
            native_chrome = ((desktop_data.get('metadata') or {}).get('native_chrome_version') or str(FALLBACK_CHROME_MAJOR))
            self.browser_major_version = int(str(native_chrome).split('.')[0])
            self.build_number = int(properties['client_build_number'])
            self.client_hints = build_client_hints(
                self.library_browser_type,
                self.browser_major_version,
                self.hint_brand,
                self.platform,
            )
        else:
            self._init_web_or_mobile(profile, browser_snapshot, captured)

        self.encoded_super_properties = self._encode_super_properties(self.super_properties)
        self._lock = threading.Lock()
        self._refreshed_at = time.time()
        logger.debug(f'Identity ready: {self.source} (build {self.build_number}, {self.browser_version})')

    def _init_web_or_mobile(self, profile, browser_snapshot, captured):
        if self.kind == 'mobile':
            self.browser_major_version = chrome_major_version()
            self.user_agent = profile['user_agent']
            self.browser_version = ''
        elif self.library_browser_type == 'firefox':
            self.browser_major_version = _cached_fetch('firefox_major', _fetch_firefox_major)
            self.user_agent = firefox_user_agent(self.browser_major_version, self.platform)
            self.browser_version = f'{self.browser_major_version}.0'
        elif self.library_browser_type == 'safari':
            self.browser_version = _cached_fetch('safari_version', _fetch_safari_version)
            self.browser_major_version = int(str(self.browser_version).split('.')[0])
            self.user_agent = safari_user_agent(self.browser_version, self.platform)
        elif self.library_browser_type == 'edge':
            self.browser_major_version = _cached_fetch('edge_major', _fetch_edge_major)
            self.user_agent = chromium_user_agent(self.browser_major_version, self.source, self.platform)
            self.browser_version = f'{self.browser_major_version}.0.0.0'
        else:
            self.browser_major_version = chrome_major_version()
            self.user_agent = chromium_user_agent(self.browser_major_version, self.source, self.platform)
            self.browser_version = f'{self.browser_major_version}.0.0.0'

        self.client_hints = {} if self.kind == 'mobile' else build_client_hints(
            self.library_browser_type,
            self.browser_major_version,
            self.hint_brand,
            self.platform,
        )

        if browser_snapshot:
            if browser_snapshot.get('user_agent'):
                self.user_agent = browser_snapshot['user_agent']
                chrome_match = re.search(r'Chrome/(\d+)\.(\d+\.\d+\.\d+)', self.user_agent)
                if chrome_match:
                    self.browser_major_version = int(chrome_match.group(1))
                    self.browser_version = f'{self.browser_major_version}.{chrome_match.group(2)}'
                    self.client_hints = build_client_hints(
                        self.library_browser_type,
                        self.browser_major_version,
                        self.hint_brand,
                        self.platform,
                    )
            if browser_snapshot.get('sec_ch_ua') and 'Sec-CH-UA' in self.client_hints:
                self.client_hints['Sec-CH-UA'] = browser_snapshot['sec_ch_ua']

        if captured and isinstance(captured, dict):
            if captured.get('user_agent'):
                self.user_agent = str(captured['user_agent'])
            if captured.get('sec_ch_ua') and 'Sec-CH-UA' in self.client_hints:
                self.client_hints['Sec-CH-UA'] = str(captured['sec_ch_ua'])

        if browser_snapshot and browser_snapshot.get('build_number'):
            self.build_number = int(browser_snapshot['build_number'])
            cookies = dict(browser_snapshot.get('cookies') or {})
        else:
            self.build_number, cookies = _cached_fetch(
                f'login_snapshot:{self.impersonate}',
                lambda: fetch_login_identity(self.impersonate, self.user_agent, self.client_hints),
            )

        if captured and isinstance(captured.get('cookies'), dict):
            cookies = {**cookies, **captured['cookies']}
        self.cookies = cookies
        self.cookie_header = '; '.join(f'{name}={value}' for name, value in cookies.items())

        base_properties = {}
        if browser_snapshot and isinstance(browser_snapshot.get('super_properties'), dict):
            base_properties = dict(browser_snapshot['super_properties'])
        if captured and isinstance(captured.get('super_properties'), dict):
            base_properties.update(captured['super_properties'])

        self.super_properties = {
            'os': profile['os_name'],
            'browser': self.browser,
            'device': '',
            'device_model_name': '',
            'system_locale': self.locale,
            'has_client_mods': False,
            'browser_user_agent': '' if self.kind == 'mobile' else self.user_agent,
            'browser_version': '' if self.kind == 'mobile' else self.browser_version,
            'os_version': profile['os_version'],
            'referrer': '',
            'referring_domain': '',
            'referrer_current': '',
            'referring_domain_current': '',
            'release_channel': 'stable',
            'client_build_number': self.build_number,
            'client_event_source': None,
            'client_launch_id': str(uuid.uuid4()),
            'launch_signature': generate_launch_signature(),
            'client_heartbeat_session_id': str(uuid.uuid4()),
            'client_app_state': 'active',
        }
        if base_properties:
            for key, value in base_properties.items():
                if key not in ('browser', 'client_launch_id', 'launch_signature', 'client_heartbeat_session_id'):
                    self.super_properties[key] = value
            self.super_properties['browser'] = self.browser
            self.super_properties['client_build_number'] = self.build_number
            os_name = self.super_properties.get('os')
            if os_name == 'Mac OS X':
                self.platform = 'macOS'
                self.impersonate = impersonate_for(self.library_browser_type, self.platform)
            elif os_name in ('Windows', 'Linux', 'Android', 'iOS'):
                self.platform = os_name
                self.impersonate = impersonate_for(self.library_browser_type, self.platform)

    @staticmethod
    def _encode_super_properties(properties):
        raw = json.dumps(properties, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
        return base64.b64encode(raw).decode('ascii')

    def rest_headers(self, include_cookies=True):
        headers = {
            **self.client_hints,
            'Accept': '*/*',
            'Accept-Encoding': 'gzip, deflate, br, zstd',
            'Accept-Language': 'en-US,en;q=0.9',
            'Origin': 'https://discord.com',
            'Referer': 'https://discord.com/channels/@me',
            'Sec-Fetch-Dest': 'empty',
            'Sec-Fetch-Mode': 'cors',
            'Sec-Fetch-Site': 'same-origin',
            'User-Agent': self.user_agent,
            'X-Debug-Options': 'bugReporterEnabled',
            'X-Discord-Locale': self.locale,
            'X-Discord-Timezone': self.timezone,
            'X-Super-Properties': self.encoded_super_properties,
        }
        if include_cookies and self.cookie_header:
            headers['Cookie'] = self.cookie_header
        return headers

    def ws_headers(self):
        return ws_upgrade_headers(self.user_agent, self.client_hints)

    def refresh(self):
        with self._lock:
            if time.time() - self._refreshed_at < ROTATE_INTERVAL:
                return False
            self._refreshed_at = time.time()
            self.super_properties['client_heartbeat_session_id'] = str(uuid.uuid4())
            if self.kind != 'desktop':
                try:
                    build_number, cookies = fetch_login_identity(self.impersonate, self.user_agent, self.client_hints)
                    self.build_number = build_number
                    self.super_properties['client_build_number'] = build_number
                    if cookies:
                        self.cookies = cookies
                        self.cookie_header = '; '.join(f'{name}={value}' for name, value in cookies.items())
                except Exception as error:
                    logger.warning(f'Refresh failed: {error}')
            else:
                try:
                    desktop_data = _fetch_desktop_properties()
                    latest_build = int(desktop_data['properties']['client_build_number'])
                    self.build_number = latest_build
                    self.super_properties['client_build_number'] = latest_build
                except Exception as error:
                    logger.warning(f'Desktop refresh failed: {error}')
            self.encoded_super_properties = self._encode_super_properties(self.super_properties)
            return True

    def to_headers_context(self):
        context_cls = _build_client_headers_context_class()
        override_hints = self.client_hints if self.source in ('brave', 'opera') or self.kind == 'mobile' else None
        return context_cls(
            super_properties=copy.deepcopy(self.super_properties),
            encoded_super_properties=self.encoded_super_properties,
            extra_gateway_properties=dict(self.extra_gateway_properties),
            platform=self.platform,
            browser_type=self.library_browser_type,
            browser_major_version=self.browser_major_version,
            client_hints_override=override_hints,
            user_agent_override=self.user_agent if self.kind == 'mobile' else None,
        )


def build(source, captured=None):
    normalized = normalize_source(source)
    if not normalized:
        supported = ', '.join(supported_sources())
        raise ValueError(f'Unknown client source {source!r}. Choose one of: {supported}.')
    return Identity(normalized, captured=captured)


def load(source, captured=None):
    return build(source, captured=captured)


def for_token(token, source=None, captured=None):
    resolved_source = resolve_source_for_token(token, source or default_source())
    return Identity(resolved_source, captured=captured)


def patch_discord_library():
    import discord
    import discord.errors as discord_errors

    if getattr(discord.Client.headers_context, '_identity_patched', False):
        return

    async def headers_context(self):
        requested = getattr(self, 'client_source', None) or default_source()
        captured = getattr(self, 'client_identity_payload', None)
        token = self.http.token or getattr(self, 'token', None)
        try:
            client_identity = await asyncio.to_thread(for_token, token, requested, captured)
        except InvalidTokenError as error:
            raise discord_errors.LoginFailure(str(error)) from error
        self.http._client_identity = client_identity
        if client_identity.cookie_header:
            extra_headers = dict(self.http.extra_headers or {})
            extra_headers['Cookie'] = client_identity.cookie_header
            self.http.extra_headers = extra_headers
        return client_identity.to_headers_context()

    headers_context._identity_patched = True
    discord.Client.headers_context = headers_context
    _patch_http_client()


def _patch_http_client():
    global _http_patched
    if _http_patched:
        return

    import aiohttp
    import discord.http as discord_http

    original_request = discord_http.HTTPClient.request

    async def patched_request(self, route, *, files=None, form=None, **kwargs):
        client_identity = getattr(self, '_client_identity', None)
        if client_identity is not None and client_identity.refresh():
            self.headers.super_properties = copy.deepcopy(client_identity.super_properties)
            self.headers.encoded_super_properties = client_identity.encoded_super_properties
            if client_identity.cookie_header:
                extra_headers = dict(self.extra_headers or {})
                extra_headers['Cookie'] = client_identity.cookie_header
                self.extra_headers = extra_headers
        return await original_request(self, route, files=files, form=form, **kwargs)

    async def patched_ws_connect(self, url, **kwargs):
        await self.startup()
        headers = ws_upgrade_headers(self.user_agent, self.headers.client_hints)

        curl_version = tuple(map(int, curl_cffi.__version__.split('.')[:2]))
        if curl_version > (0, 14):
            kwargs['max_message_size'] = 15 * 1024 * 1024

        proxy = kwargs.pop('proxy', self.proxy if self.proxy_gateway else None)
        proxy_auth = kwargs.pop('proxy_auth', self.proxy_auth if self.proxy_gateway else None)
        interface = kwargs.pop('interface', self.interface if self.proxy_gateway else None)
        if proxy is not None:
            kwargs['proxies'] = {'all': proxy}
        if proxy_auth is not None:
            if isinstance(proxy_auth, aiohttp.BasicAuth):
                proxy_auth = (proxy_auth.login, proxy_auth.password)
            kwargs['proxy_auth'] = proxy_auth

        return await self._HTTPClient__session.ws_connect(url, headers=headers, interface=interface, timeout=30.0, **kwargs)

    discord_http.HTTPClient.request = patched_request
    discord_http.HTTPClient.ws_connect = patched_ws_connect
    _http_patched = True


def capture_browser_login(timeout=300):
    browser_path = _find_browser_binary()
    if not browser_path:
        raise RuntimeError('No Chromium-based browser found on this system')

    from DrissionPage import ChromiumOptions, ChromiumPage

    profile_dir = tempfile.mkdtemp(prefix='identity_login_')
    page = None
    try:
        options = ChromiumOptions().set_browser_path(browser_path).set_tmp_path(profile_dir).auto_port()
        options.set_argument('--disable-blink-features', 'AutomationControlled')
        page = ChromiumPage(options)
        page.listen.start('discord.com/api/v9')
        page.get(LOGIN_URL)

        deadline = time.time() + timeout
        captured = {}
        while time.time() < deadline:
            packet = page.listen.wait(timeout=2)
            if not packet:
                continue
            headers = {key.lower(): value for key, value in packet.request.headers.items()}
            token = headers.get('authorization')
            if not token or token == 'undefined':
                continue
            captured['token'] = token
            captured['user_agent'] = headers.get('user-agent') or str(page.run_js('return navigator.userAgent') or '')
            if headers.get('sec-ch-ua'):
                captured['sec_ch_ua'] = headers['sec-ch-ua']
            encoded = headers.get('x-super-properties')
            if encoded:
                try:
                    captured['super_properties'] = json.loads(base64.b64decode(encoded).decode('utf-8'))
                except Exception:
                    pass
            cookies = {
                item['name']: item['value']
                for item in (page.cookies() or [])
                if item.get('name') in ('__dcfduid', '__sdcfduid', '_cfuvid', 'cf_clearance')
            }
            if cookies:
                captured['cookies'] = cookies
            captured['source'] = _detect_source_from_payload(captured) or 'chrome'
            return captured
        raise TimeoutError('Timed out waiting for browser login')
    finally:
        if page is not None:
            try:
                page.quit()
            except Exception:
                pass
        shutil.rmtree(profile_dir, ignore_errors=True)


if __name__ == '__main__':
    print(json.dumps(capture_browser_login(), indent=2, ensure_ascii=False))
