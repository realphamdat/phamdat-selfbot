import base64
import json
import re
import threading
import time
import uuid

import requests

from modules.utils.logger import get_logger

logger = get_logger('identity')

DEFAULT_SOURCE = 'chrome'
WEB_SOURCES = ('chrome', 'brave', 'edge', 'firefox')
ROTATE_INTERVAL = 30 * 60
OS_VERSION = '10.0.26100'

LOGIN_URL = 'https://discord.com/login'
APP_URL = 'https://discord.com/app'
CHROME_VERSION_URL = 'https://versionhistory.googleapis.com/v1/chrome/platforms/win64/channels/stable/versions'
FIREFOX_VERSION_URL = 'https://product-details.mozilla.org/1.0/firefox_versions.json'
TRANSPORT_USER_AGENT = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
BUILD_NUMBER_PATTERN = re.compile(r'buildNumber["\s:]+["\s]*(\d{5,7})')
ASSET_PATTERN = re.compile(r'/assets/([a-f0-9]+)\.js')

BROWSER_NAMES = {'chrome': 'Chrome', 'brave': 'Chrome', 'edge': 'Microsoft Edge', 'firefox': 'Firefox'}
LIBRARY_BROWSER_TYPES = {'chrome': 'chrome', 'brave': 'chrome', 'edge': 'edge', 'firefox': 'firefox'}
HINT_BRANDS = {'chrome': 'Google Chrome', 'brave': 'Brave', 'edge': 'Microsoft Edge'}


def _get(url, user_agent=TRANSPORT_USER_AGENT, attempts=2, timeout=15):
    last_error = None
    for attempt in range(1, attempts + 1):
        try:
            response = requests.get(url, headers={'User-Agent': user_agent}, timeout=timeout)
            if response.status_code == 200:
                return response
            last_error = RuntimeError(f'HTTP {response.status_code}')
        except requests.RequestException as error:
            last_error = error
        if attempt < attempts:
            time.sleep(2 ** (attempt - 1))
    raise last_error


def fetch_chrome_major():
    data = _get(CHROME_VERSION_URL).json()
    return int(str(data['versions'][0]['version']).split('.')[0])


def fetch_firefox_major():
    data = _get(FIREFOX_VERSION_URL).json()
    return int(str(data['LATEST_FIREFOX_VERSION']).split('.')[0])


def fetch_login_identity(user_agent):
    login_response = _get(LOGIN_URL, user_agent=user_agent)
    match = BUILD_NUMBER_PATTERN.search(login_response.text)
    if not match:
        app_response = _get(APP_URL, user_agent=user_agent)
        scripts = ASSET_PATTERN.findall(app_response.text)
        for asset_hash in scripts[-5:]:
            asset_response = _get(f'https://discord.com/assets/{asset_hash}.js', user_agent=user_agent)
            match = BUILD_NUMBER_PATTERN.search(asset_response.text)
            if match:
                break
    if not match:
        raise RuntimeError('client build number not found on the Discord login page')
    cookies = {}
    for name in ('__dcfduid', '__sdcfduid'):
        value = login_response.cookies.get(name)
        if value:
            cookies[name] = value
    return int(match.group(1)), cookies


def chromium_user_agent(major, source):
    agent = (
        f'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
        f'(KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36'
    )
    if source == 'edge':
        return f'{agent} Edg/{major}.0.0.0'
    return agent


def firefox_user_agent(major):
    return f'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:{major}.0) Gecko/20100101 Firefox/{major}.0'


def chromium_hints(major, brand):
    return {
        'Sec-CH-UA': f'"{brand}";v="{major}", "Chromium";v="{major}", "Not_A Brand";v="24"',
        'Sec-CH-UA-Mobile': '?0',
        'Sec-CH-UA-Platform': '"Windows"',
        'Priority': 'u=1, i',
    }


class Identity:
    def __init__(self, source):
        self.source = source
        self.browser = BROWSER_NAMES[source]
        self.library_browser_type = LIBRARY_BROWSER_TYPES[source]
        if source == 'firefox':
            self.browser_major_version = fetch_firefox_major()
            self.user_agent = firefox_user_agent(self.browser_major_version)
            self.browser_version = f'{self.browser_major_version}.0'
            self.client_hints = {}
            self.sec_ch_ua_override = {}
        else:
            self.browser_major_version = fetch_chrome_major()
            self.user_agent = chromium_user_agent(self.browser_major_version, source)
            self.browser_version = f'{self.browser_major_version}.0.0.0'
            self.client_hints = chromium_hints(self.browser_major_version, HINT_BRANDS[source])
            self.sec_ch_ua_override = self.client_hints if source in ('brave', 'edge') else {}
        self.build_number, cookies = fetch_login_identity(self.user_agent)
        self.cookies = cookies
        self.cookie_header = '; '.join(f'{name}={value}' for name, value in cookies.items())
        self.super_properties = {
            'os': 'Windows',
            'browser': self.browser,
            'device': '',
            'system_locale': 'en-US',
            'browser_user_agent': self.user_agent,
            'browser_version': self.browser_version,
            'os_version': OS_VERSION,
            'os_arch': 'x64',
            'release_channel': 'stable',
            'client_build_number': self.build_number,
            'client_event_source': None,
            'referrer': '',
            'referrer_current': '',
            'referrer_mobile': False,
            'has_client_mods': False,
            'client_launch_id': uuid.uuid4().hex,
            'client_app_state': 'active',
            'client_heartbeat_session_id': uuid.uuid4().hex,
        }
        self.encoded_super_properties = base64.b64encode(json.dumps(self.super_properties).encode()).decode()
        self.web_overrides = {
            'browser': self.browser,
            'browser_user_agent': self.user_agent,
            'browser_version': self.browser_version,
        }
        self._lock = threading.Lock()
        self._refreshed_at = time.time()
        logger.info('Client identity ready: %s (build %s, %s)', self.source, self.build_number, self.browser_version)

    def rest_headers(self):
        headers = {
            'User-Agent': self.user_agent,
            'X-Super-Properties': self.encoded_super_properties,
            **self.client_hints,
        }
        if self.cookie_header:
            headers['Cookie'] = self.cookie_header
        return headers

    def refresh(self):
        with self._lock:
            if time.time() - self._refreshed_at < ROTATE_INTERVAL:
                return False
            self._refreshed_at = time.time()
            self.super_properties['client_launch_id'] = uuid.uuid4().hex
            self.super_properties['client_heartbeat_session_id'] = uuid.uuid4().hex
            try:
                self.build_number, cookies = fetch_login_identity(self.user_agent)
                self.super_properties['client_build_number'] = self.build_number
                if cookies:
                    self.cookies = cookies
                    self.cookie_header = '; '.join(f'{name}={value}' for name, value in cookies.items())
            except Exception as error:
                logger.warning(f'Client identity refresh failed: {error}')
            self.encoded_super_properties = base64.b64encode(json.dumps(self.super_properties).encode()).decode()
            return True


class DesktopIdentity:
    source = 'discord_desktop'
    sec_ch_ua_override = {}
    cookie_header = ''


def build(source):
    if source not in WEB_SOURCES:
        raise ValueError(
            f"Unsupported client source {source!r}. Quest accounts accept chrome, brave, edge or firefox; "
            'Discord desktop tokens belong in the bot configs.'
        )
    return Identity(source)


def load(source):
    if source == 'discord_desktop':
        return DesktopIdentity()
    if source not in WEB_SOURCES:
        raise ValueError(f"Unknown client source {source!r}. Choose one of: chrome, brave, edge, firefox, discord_desktop.")
    return Identity(source)


def default_source():
    raw = None
    try:
        with open('data/settings.json', encoding='utf-8') as handle:
            settings = json.load(handle)
        if isinstance(settings, dict):
            raw = settings.get('client_source')
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        pass
    return DEFAULT_SOURCE if not raw else str(raw)


def patch_discord_library(client_identity):
    import discord

    discord.Client.headers_context = _build_headers_context(client_identity)
    _patch_http_client(client_identity)


def _build_headers_context(client_identity):
    from discord.tracking import HeadersContext

    source = client_identity.source

    async def headers_context(self):
        http = self.http
        session = http._HTTPClient__asession
        if source == 'discord_desktop':
            return await HeadersContext.desktop(session, http.proxy, http.proxy_auth)
        base = await HeadersContext.default(session, http.proxy, http.proxy_auth)
        if source == 'chrome':
            return base
        return HeadersContext(
            super_properties={**base.super_properties, **client_identity.web_overrides},
            extra_gateway_properties=base.extra_gateway_properties,
            initialization_timestamp=base.initialization_timestamp,
            platform=base.platform,
            browser_type=client_identity.library_browser_type,
            browser_major_version=client_identity.browser_major_version,
        )

    return headers_context


_http_patched = False


def _patch_http_client(client_identity):
    global _http_patched
    if _http_patched:
        return
    import aiohttp
    import curl_cffi
    import discord.http as discord_http

    original_init = discord_http.HTTPClient.__init__

    def patched_init(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        extra_headers = dict(self.extra_headers or {})
        extra_headers.update(client_identity.sec_ch_ua_override)
        if client_identity.cookie_header:
            extra_headers['Cookie'] = client_identity.cookie_header
        self.extra_headers = extra_headers

    async def patched_ws_connect(self, url, **kwargs):
        await self.startup()
        headers = {
            'Accept': '*/*',
            'Accept-Language': 'en-US,en;q=0.9',
            'Accept-Encoding': 'gzip, deflate, br, zstd',
            'Origin': f'https://{self.headers.BASE_DOMAIN}',
            'Sec-WebSocket-Extensions': 'permessage-deflate; client_max_window_bits',
            'User-Agent': self.user_agent,
            **self.headers.client_hints,
        }
        headers.update(client_identity.sec_ch_ua_override)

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

    discord_http.HTTPClient.__init__ = patched_init
    discord_http.HTTPClient.ws_connect = patched_ws_connect
    _http_patched = True
