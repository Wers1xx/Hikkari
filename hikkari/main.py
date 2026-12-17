# ©️ Dan Gazizullin (hikariatama), 2021-2023
# This file is a part of Hikka Userbot
# 🌐 https://github.com/hikariatama/Hikka
# You can redistribute it and/or modify it under the terms of the GNU AGPLv3
# 🔑 https://www.gnu.org/licenses/agpl-3.0.html
#
# ©️ Codrago, 2024-2030
# This file is a part of Heroku Userbot
# 🌐 https://github.com/coddrago/Heroku
# You can redistribute it and/or modify it under the terms of the GNU AGPLv3
# 🔑 https://www.gnu.org/licenses/agpl-3.0.html
#
# ©️ Wers1xx, 2025-2026
# This file is a part of Hikkari Userbot
# 🌐 https://github.com/Wers1xx/Hikkari
# You can redistribute it and/or modify it under the terms of the GNU AGPLv3
# 🔑 https://www.gnu.org/licenses/agpl-3.0.html

"""Main script, where all the fun starts"""

import argparse
import asyncio
import contextlib
import collections
import importlib
import json
import logging
import os
import random
import shutil
import signal
import sqlite3
import string
import sys
import typing
from getpass import getpass
from pathlib import Path

from hikkaritl import events
from hikkaritl.errors import (
    ApiIdInvalidError,
    AuthKeyDuplicatedError,
    FloodWaitError,
    PasswordHashInvalidError,
    PhoneNumberInvalidError,
    SessionPasswordNeededError,
)
from hikkaritl.errors.rpcerrorlist import (
    AuthKeyUnregisteredError,
    YouBlockedUserError,
)
from hikkaritl.network.connection import (
    ConnectionTcpFull,
    ConnectionTcpMTProxyRandomizedIntermediate,
)
from hikkaritl.password import compute_check
from hikkaritl.sessions import MemorySession, SQLiteSession
from hikkaritl.tl.functions.account import GetPasswordRequest
from hikkaritl.tl.functions.auth import CheckPasswordRequest
from hikkaritl.tl.functions.contacts import UnblockRequest

from . import database, session_repair, loader, utils, version
from ._internal import print_banner, restart
from .dispatcher import CommandDispatcher
from .qr import QRCode
from .secure import patcher
from .tl_cache import CustomTelegramClient
from .translations import Translator
from .version import __version__


BASE_DIR = (
    "/data"
    if "DOCKER" in os.environ
    else os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
)

BASE_PATH = Path(BASE_DIR)
CONFIG_PATH = BASE_PATH / "config.json"
SESSIONS_DIR = os.path.join(BASE_DIR, "sessions")
_CONFIG_CACHE: dict | None = None
_CONFIG_MTIME_NS: int | None = None

# fmt: off
LATIN_MOCK = [
    "Amor", "Arbor", "Astra", "Aurum", "Bellum", "Caelum",
    "Calor", "Candor", "Carpe", "Celer", "Certo", "Cibus",
    "Civis", "Clemens", "Coetus", "Cogito", "Conexus",
    "Consilium", "Cresco", "Cura", "Cursus", "Decus",
    "Deus", "Dies", "Digitus", "Discipulus", "Dominus",
    "Donum", "Dulcis", "Durus", "Elementum", "Emendo",
    "Ensis", "Equus", "Espero", "Fidelis", "Fides",
    "Finis", "Flamma", "Flos", "Fortis", "Frater", "Fuga",
    "Fulgeo", "Genius", "Gloria", "Gratia", "Gravis",
    "Habitus", "Honor", "Hora", "Ignis", "Imago",
    "Imperium", "Inceptum", "Infinitus", "Ingenium",
    "Initium", "Intra", "Iunctus", "Iustitia", "Labor",
    "Laurus", "Lectus", "Legio", "Liberi", "Libertas",
    "Lumen", "Lux", "Magister", "Magnus", "Manus",
    "Memoria", "Mens", "Mors", "Mundo", "Natura",
    "Nexus", "Nobilis", "Nomen", "Novus", "Nox",
    "Oculus", "Omnis", "Opus", "Orbis", "Ordo", "Os",
    "Pax", "Perpetuus", "Persona", "Petra", "Pietas",
    "Pons", "Populus", "Potentia", "Primus", "Proelium",
    "Pulcher", "Purus", "Quaero", "Quies", "Ratio",
    "Regnum", "Sanguis", "Sapientia", "Sensus", "Serenus",
    "Sermo", "Signum", "Sol", "Solus", "Sors", "Spes",
    "Spiritus", "Stella", "Summus", "Teneo", "Terra",
    "Tigris", "Trans", "Tribuo", "Tristis", "Ultimus",
    "Unitas", "Universus", "Uterque", "Valde", "Vates",
    "Veritas", "Verus", "Vester", "Via", "Victoria",
    "Vita", "Vox", "Vultus", "Zephyrus", "Bimbalas", "Nywuctuu",
    "Anyone", "Draher", "Hackimo", "Silvyr",

]
# fmt: on


def generate_app_name() -> str:
    """
    Generate random app name
    :return: Random app name
    :example: "Cresco Cibus Consilium"
    """
    return " ".join(random.choices(LATIN_MOCK, k=3))


def get_app_name() -> str:
    """
    Generates random app name or gets the saved one of present
    :return: App name
    :example: "Cresco Cibus Consilium"
    """
    if not (app_name := get_config_key("app_name")):
        app_name = generate_app_name()
        save_config_key("app_name", app_name)

    return app_name


def generate_random_system_version():
    """
    Generates a random system version string similar to those used by Windows or Linux.

    This function generates a random version string that follows the format used by operating systems
    like Windows or Linux. The version string includes the major version, minor version, patch number,
    and build number, each of which is randomly generated within specified ranges. Additionally, it
    includes a random operating system name and version.

    :return: A randomly generated system version string.
    :example: "Windows 10.0.19042.1234" or "Ubuntu 20.04.19042.1234"
    """
    os_choices = [
        ("Windows", "3.1"),
        ("Windows", "95"),
        ("Windows", "98"),
        ("Windows", "ME"),
        ("Windows", "NT 4.0"),
        ("Windows", "2000"),
        ("Windows", "XP"),
        ("Windows", "Server 2003"),
        ("Windows", "Vista"),
        ("Windows", "7"),
        ("Windows", "8"),
        ("Windows", "8.1"),
        ("Windows", "10"),
        ("Windows", "11"),
        ("Windows", "Server 2016"),
        ("Windows", "Server 2019"),
        ("Windows", "Server 2022"),
        ("macOS", "10.9 Mavericks"),
        ("macOS", "10.10 Yosemite"),
        ("macOS", "10.11 El Capitan"),
        ("macOS", "10.12 Sierra"),
        ("macOS", "10.13 High Sierra"),
        ("macOS", "10.14 Mojave"),
        ("macOS", "10.15 Catalina"),
        ("macOS", "11 Big Sur"),
        ("macOS", "12 Monterey"),
        ("macOS", "13 Ventura"),
        ("macOS", "14 Sonoma"),
        ("iOS", "12.5.7"),
        ("iOS", "13.7"),
        ("iOS", "14.8"),
        ("iOS", "15.7"),
        ("iOS", "16.6"),
        ("iOS", "17.4"),
        ("iPadOS", "16.4"),
        ("Android", "4.4 KitKat"),
        ("Android", "5.0 Lollipop"),
        ("Android", "6.0 Marshmallow"),
        ("Android", "7.0 Nougat"),
        ("Android", "8.0 Oreo"),
        ("Android", "9 Pie"),
        ("Android", "10"),
        ("Android", "11"),
        ("Android", "12"),
        ("Android", "13"),
        ("Android", "14"),
        ("Android", "15"),
        ("Android", "16"),
        ("ChromeOS", "89"),
        ("ChromeOS", "96"),
        ("ChromeOS", "100"),
        ("ChromeOS", "110"),
        ("Ubuntu", "14.04"),
        ("Ubuntu", "16.04"),
        ("Ubuntu", "18.04"),
        ("Ubuntu", "19.10"),
        ("Ubuntu", "20.04"),
        ("Ubuntu", "21.04"),
        ("Ubuntu", "21.10"),
        ("Ubuntu", "22.04"),
        ("Ubuntu", "22.10"),
        ("Ubuntu", "23.04"),
        ("Ubuntu", "23.10"),
        ("Ubuntu", "24.04"),
        ("Debian", "7 wheezy"),
        ("Debian", "8 jessie"),
        ("Debian", "9 stretch"),
        ("Debian", "10 buster"),
        ("Debian", "11 bullseye"),
        ("Debian", "12 bookworm"),
        ("Fedora", "28"),
        ("Fedora", "29"),
        ("Fedora", "30"),
        ("Fedora", "31"),
        ("Fedora", "32"),
        ("Fedora", "33"),
        ("Fedora", "34"),
        ("Fedora", "35"),
        ("Fedora", "36"),
        ("Fedora", "37"),
        ("Fedora", "38"),
        ("Fedora", "39"),
        ("CentOS", "6"),
        ("CentOS", "7"),
        ("CentOS", "8"),
        ("CentOS Stream", "8"),
        ("CentOS Stream", "9"),
        ("AlmaLinux", "8.6"),
        ("AlmaLinux", "9.1"),
        ("Rocky Linux", "8.6"),
        ("Rocky Linux", "9.0"),
        ("Arch Linux", "rolling-2021.05.01"),
        ("Arch Linux", "rolling-2022.11.01"),
        ("Manjaro", "21.0"),
        ("Manjaro", "22.0"),
        ("Linux Mint", "18 Sarah"),
        ("Linux Mint", "19 Tara"),
        ("Linux Mint", "20 Ulyana"),
        ("Linux Mint", "21 Vanessa"),
        ("elementary OS", "5 Hera"),
        ("elementary OS", "6 Odin"),
        ("Pop!_OS", "20.04"),
        ("Pop!_OS", "22.04"),
        ("openSUSE Leap", "15.0"),
        ("openSUSE Leap", "15.3"),
        ("SUSE Enterprise", "15 SP1"),
        ("FreeBSD", "11.4"),
        ("FreeBSD", "12.3"),
        ("FreeBSD", "13.0"),
        ("FreeBSD", "14.0"),
        ("OpenBSD", "6.7"),
        ("OpenBSD", "7.0"),
        ("NetBSD", "9.2"),
        ("Solaris", "10"),
        ("Solaris", "11.4"),
        ("Haiku", "R1/beta3"),
        ("BeOS", "R5"),
        ("MorphOS", "3.18"),
        ("AROS", "2019"),
        ("ReactOS", "0.4.13"),
        ("QNX", "7.0"),
        ("Tizen", "5.5"),
        ("HarmonyOS", "2.0"),
        ("KaiOS", "2.5"),
        ("Raspberry Pi OS", "9 stretch"),
        ("Raspberry Pi OS", "10 buster"),
        ("Raspberry Pi OS", "11 bullseye"),
        ("Puppy Linux", "9.5"),
        ("Alpine Linux", "3.18.0"),
        ("Gentoo", "2023.0"),
        ("Slackware", "14.2"),
        ("TV OS", "Samsung Tizen 6"),
        ("Amazon Fire OS", "7"),
        ("MS-DOS", "6.22"),
        ("AmigaOS", "3.1"),
        ("Commodore", "64 OS"),
    ]
    os_name, os_version = random.choice(os_choices)

    version = f"{os_name} {os_version}"
    return version


def run_config():
    """Load configurator.py"""
    from . import configurator

    return configurator.api_config(None)


def _read_config() -> dict:
    global _CONFIG_CACHE, _CONFIG_MTIME_NS

    try:
        stat = CONFIG_PATH.stat()
    except FileNotFoundError:
        _CONFIG_CACHE = {}
        _CONFIG_MTIME_NS = None
        return {}

    if _CONFIG_CACHE is not None and _CONFIG_MTIME_NS == stat.st_mtime_ns:
        return _CONFIG_CACHE

    _CONFIG_CACHE = json.loads(CONFIG_PATH.read_text())
    _CONFIG_MTIME_NS = stat.st_mtime_ns
    return _CONFIG_CACHE


def get_config_key(key: str) -> str | bool:
    """
    Parse and return key from config
    :param key: Key name in config
    :return: Value of config key or `False`, if it doesn't exist
    """
    try:
        return _read_config().get(key, False)
    except FileNotFoundError:
        return False


def save_config_key(key: str, value: str) -> bool:
    """
    Save `key` with `value` to config
    :param key: Key name in config
    :param value: Desired value in config
    :return: `True` on success, otherwise `False`
    """
    global _CONFIG_CACHE, _CONFIG_MTIME_NS

    try:
        # Try to open our newly created json config
        config = _read_config().copy()
    except FileNotFoundError:
        # If it doesn't exist, just default config to none
        # It won't cause problems, bc after new save
        # we will create new one
        config = {}

    # Assign config value
    config[key] = value
    # And save config
    CONFIG_PATH.write_text(json.dumps(config, indent=4))
    _CONFIG_CACHE = config
    _CONFIG_MTIME_NS = CONFIG_PATH.stat().st_mtime_ns
    return True


def parse_arguments() -> dict:
    """
    Parses the arguments
    :returns: Dictionary with arguments
    """
    parser = argparse.ArgumentParser()
    parser.add_argument("--phone", "-p", action="append")
    parser.add_argument(
        "--qr-login",
        dest="qr_login",
        action="store_true",
        help=(
            "Use QR code login instead of phone number (will only work if scanned from"
            " another device)"
        ),
    )
    parser.add_argument(
        "--data-root",
        dest="data_root",
        default="",
        help="Root path to store session files in",
    )
    parser.add_argument(
        "--no-auth",
        dest="no_auth",
        action="store_true",
        help="Disable authentication and API token input, exitting if needed",
    )
    parser.add_argument(
        "--proxy-host",
        dest="proxy_host",
        action="store",
        help="Proxy host, without port",
    )
    parser.add_argument(
        "--proxy-port",
        dest="proxy_port",
        action="store",
        type=int,
        help="Proxy port",
    )
    parser.add_argument(
        "--type-proxy",
        dest="proxy_type",
        action="store",
        default="mtproxy",
        choices=("mtproxy", "socks5", "socks4", "http", "https"),
        help="Proxy type: mtproxy, socks5, socks4, http, https",
    )
    parser.add_argument(
        "--proxy-secret",
        dest="proxy_secret",
        action="store",
        help="MTProto proxy secret; required for --type-proxy mtproxy",
    )
    parser.add_argument(
        "--proxy-url",
        dest="proxy_url",
        action="store",
        help="Proxy URL e.g. socks5://user:pass@host:1080 or http://host:8080",
    )
    parser.add_argument(
        "--proxy-user",
        dest="proxy_user",
        action="store",
        help="Proxy username (optional)",
    )
    parser.add_argument(
        "--proxy-pass",
        dest="proxy_pass",
        action="store",
        help="Proxy password (optional)",
    )
    parser.add_argument(
        "--root",
        dest="disable_root_check",
        action="store_true",
        help="Disable `force_insecure` warning",
    )
    parser.add_argument(
        "--sandbox",
        dest="sandbox",
        action="store_true",
        help="Die instead of restart",
    )
    parser.add_argument(
        "--no-tty",
        dest="tty",
        action="store_false",
        default=True,
        help="Do not print colorful output using ANSI escapes",
    )
    parser.add_argument(
        "--no-git",
        dest="no_git",
        action="store_true",
        help="Disable git checks and updates",
    )
    parser.add_argument(
        "--no-web",
        dest="no_web",
        action="store_true",
        help="Disable WebUI login (use terminal phone/QR only)",
    )
    parser.add_argument(
        "--wipe",
        "-w",
        dest="wipe",
        action="store_true",
        help="Remove saved sessions and config, then exit",
    )
    arguments = parser.parse_args()
    logging.debug(arguments)
    return arguments


class SuperList(list):
    """
    Makes able: await self.allclients.send_message("foo", "bar")
    """

    def __getattribute__(self, attr: str) -> typing.Any:
        if hasattr(list, attr):
            return list.__getattribute__(self, attr)

        for obj in self:
            attribute = getattr(obj, attr)
            if callable(attribute):
                if asyncio.iscoroutinefunction(attribute):

                    async def foobar(*args, **kwargs):
                        return [await getattr(_, attr)(*args, **kwargs) for _ in self]

                    return foobar
                return lambda *args, **kwargs: [
                    getattr(_, attr)(*args, **kwargs) for _ in self
                ]

            return [getattr(x, attr) for x in self]


class InteractiveAuthRequired(Exception):
    """Is being rased by Telethon, if phone is required"""


def raise_auth():
    """Raises `InteractiveAuthRequired`"""
    raise InteractiveAuthRequired()


class Hikkari:
    """Main userbot instance, which can handle multiple clients"""

    def __init__(self):
        global BASE_DIR, BASE_PATH, CONFIG_PATH, SESSIONS_DIR
        self.omit_log = False
        self.arguments = parse_arguments()
        if self.arguments.no_git:
            os.environ["HEROKU_NO_GIT"] = "1"
        if self.arguments.data_root:
            BASE_DIR = self.arguments.data_root
            BASE_PATH = Path(BASE_DIR)
            CONFIG_PATH = BASE_PATH / "config.json"
            SESSIONS_DIR = os.path.join(BASE_DIR, "sessions")
        try:
            self.loop = asyncio.get_running_loop()

        except RuntimeError:
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)

        self.clients = SuperList()
        self.ready = asyncio.Event()
        self._migrate_sessions()
        self._read_sessions()
        self._get_api_token()
        self._get_proxy()

    def _get_proxy(self):
        """
        Resolve proxy from CLI / env / proxy.json.
        Supports: http, https, socks4, socks5, mtproxy.
        """
        from .proxy_util import (
            resolve_proxy_config,
            to_telethon_proxy,
            mask_proxy,
        )

        args = self.arguments
        try:
            cfg = resolve_proxy_config(
                cli_host=getattr(args, "proxy_host", None),
                cli_port=getattr(args, "proxy_port", None),
                cli_type=getattr(args, "proxy_type", None),
                cli_secret=getattr(args, "proxy_secret", None),
                cli_url=getattr(args, "proxy_url", None),
            )
        except Exception as e:
            raise ValueError(f"Proxy config error: {e}") from e

        # Optional CLI user/pass override
        if cfg and getattr(args, "proxy_user", None):
            cfg = dict(cfg)
            cfg["username"] = args.proxy_user
            if getattr(args, "proxy_pass", None):
                cfg["password"] = args.proxy_pass

        if not cfg:
            self.proxy, self.conn = None, ConnectionTcpFull
            self._proxy_cfg = None
            return

        try:
            proxy, conn_hint = to_telethon_proxy(cfg)
        except Exception as e:
            raise ValueError(f"Proxy config error: {e}") from e

        self._proxy_cfg = cfg
        self.proxy = proxy
        if conn_hint == "mtproxy":
            self.conn = ConnectionTcpMTProxyRandomizedIntermediate
        else:
            self.conn = ConnectionTcpFull
        logging.info("Proxy enabled: %s", mask_proxy(cfg))

    def _migrate_sessions(self):
        os.makedirs(SESSIONS_DIR, exist_ok=True)

        with os.scandir(BASE_DIR) as entries:
            legacy = [
                entry
                for entry in entries
                if entry.is_file()
                and entry.name.startswith("hikkari-")
                and ".session" in entry.name
            ]

        for entry in legacy:
            target = os.path.join(SESSIONS_DIR, entry.name)
            if os.path.exists(target):
                continue

            try:
                shutil.move(entry.path, target)
            except OSError:
                logging.exception(
                    "Failed to migrate legacy session file %s", entry.path
                )

    def _read_sessions(self):
        """Gets sessions from environment and data directory"""
        try:
            session_repair.patch_sqlite_session_class()
            n = session_repair.repair_sessions_dir(SESSIONS_DIR)
            if n:
                logging.debug("Repaired %s session file(s) missing entities table", n)
        except Exception:
            logging.exception("Session self-heal failed (non-fatal)")
        self.sessions = []
        with os.scandir(SESSIONS_DIR) as entries:
            self.sessions += [
                SQLiteSession(entry.path.rsplit(".session", maxsplit=1)[0])
                for entry in entries
                if entry.is_file()
                and entry.name.startswith("hikkari-")
                and entry.name.endswith(".session")
                and "-bot-" not in entry.name
            ]

    def _get_api_token(self):
        """Get API Token from disk or environment"""
        api_token_type = collections.namedtuple("api_token", ("ID", "HASH"))

        # Try to retrieve credintials from config, or from env vars
        try:
            # Legacy migration
            if not get_config_key("api_id"):
                api_id, api_hash = (
                    line.strip()
                    for line in (Path(BASE_DIR) / "api_token.txt")
                    .read_text()
                    .splitlines()
                )
                save_config_key("api_id", int(api_id))
                save_config_key("api_hash", api_hash)
                (Path(BASE_DIR) / "api_token.txt").unlink()
                logging.debug("Migrated api_token.txt to config.json")

            api_token = api_token_type(
                get_config_key("api_id"),
                get_config_key("api_hash"),
            )
        except FileNotFoundError:
            try:
                from . import api_token
            except ImportError:
                try:
                    api_token = api_token_type(
                        os.environ["api_id"],
                        os.environ["api_hash"],
                    )
                except KeyError:
                    api_token = None

        self.api_token = api_token

    async def _get_token(self):
        """Reads or waits for user to enter API credentials"""
        while self.api_token is None:
            if self.arguments.no_auth:
                return
            run_config()
            importlib.invalidate_caches()
            self._get_api_token()

    async def save_client_session(
        self,
        client: CustomTelegramClient,
        *,
        delay_restart: bool = False,
    ):
        if hasattr(client, "tg_id"):
            telegram_id = client.tg_id
        else:
            if not (me := await client.get_me()):
                raise RuntimeError("Attempted to save non-inited session")

            telegram_id = me.id
            client._tg_id = telegram_id
            client.tg_id = telegram_id
            client.hikka_me = me
            client.hikkari_me = me

        session = SQLiteSession(
            os.path.join(
                SESSIONS_DIR,
                f"hikkari-{telegram_id}",
            )
        )

        session.set_dc(
            client.session.dc_id,
            client.session.server_address,
            client.session.port,
        )

        session.auth_key = client.session.auth_key

        session.save()

        if not delay_restart:
            await client.disconnect()
            restart()

        client.session = session
        client.hikkari_db = database.Database(client)
        await client.hikkari_db.init()

        try:
            db = client.hikkari_db
            existing = db.get("hikkari.inline", "custom_bot", False)
        except Exception:
            existing = False

        if (
            getattr(self, "arguments", None)
            and getattr(self.arguments, "tty", False)
            and not existing
        ):
            while bot := input(
                "You can enter a custom bot username or leave it empty and Hikkari will generate a random one: "
            ):
                bot = bot.strip()
                bot = bot.lstrip("@")
                if any(
                    ch not in (string.ascii_letters + string.digits + "_") for ch in bot
                ):
                    print(
                        "Invalid username: use only ASCII letters, digits and underscore (_)."
                    )
                    continue
                if not (bot.lower().endswith("bot")):
                    print("Invalid username: must end with 'bot'.")
                    continue
                try:
                    if await self._check_bot(client, bot):
                        db.set("hikkari.inline", "custom_bot", bot)
                        print("Bot username saved!")
                        break
                    else:
                        print("Bot username is occupied. Try again or leave it empty")
                        continue
                except Exception:
                    print("Something went wrong")

        if delay_restart:
            await client.disconnect()
            await asyncio.sleep(3600)

    async def _phone_login(self, client: CustomTelegramClient) -> bool:
        phone = input(
            "\033[0;96mEnter phone: \033[0m" if self.arguments.tty else "Enter phone: "
        )

        await client.start(phone)

        me = await client.get_me()
        telegram_id = me.id
        client._tg_id = telegram_id
        client.tg_id = telegram_id
        client.hikka_me = me
        client.hikkari_me = me

        db = database.Database(client)
        await db.init()

        while bot := input(
            "You can enter a custom bot username or leave it empty and Hikkari will generate a random one: "
        ):
            try:
                if await self._check_bot(client, bot):
                    db.set("hikkari.inline", "custom_bot", bot)
                    print("Bot username saved!")
                    break
                else:
                    print("Bot username is occupied. Try again or leave it empty")
                    continue
            except Exception:
                print("Something went wrong")

        await self.save_client_session(client)
        self.clients += [client]
        return True

    async def _check_bot(
        self,
        client: CustomTelegramClient,
        username: str,
    ) -> bool:
        username = username.strip("@")
        async with client.conversation("@BotFather", exclusive=False) as conv:
            try:
                m = await conv.send_message("/token")
            except YouBlockedUserError:
                await client(UnblockRequest(id="@BotFather"))
                m = await conv.send_message("/token")
            r = await conv.get_response()

            await m.delete()
            await r.delete()

            if hasattr(r, "reply_markup") and hasattr(r.reply_markup, "rows"):
                for row in r.reply_markup.rows:
                    for button in row.buttons:
                        if username != button.text.strip("@"):
                            continue

                        m = await conv.send_message("/cancel")
                        r = await conv.get_response()

                        await m.delete()
                        await r.delete()

                        return True

        try:
            await client.get_entity(f"{username}")
        except Exception:
            return True

    async def _initial_setup(self) -> bool:
        """Responsible for first start"""
        if self.arguments.no_auth:
            return False

        client = CustomTelegramClient(
            MemorySession(),
            self.api_token.ID,
            self.api_token.HASH,
            connection=self.conn,
            proxy=self.proxy,
            connection_retries=None,
            device_model=get_app_name(),
            system_version=generate_random_system_version(),
            app_version=".".join(map(str, __version__)) + " x64",
            lang_code="en",
            system_lang_code="en-US",
        )
        await client.connect()

        def _c(msg: str) -> str:
            return ("\033[0;96m{}\033[0m" if self.arguments.tty else "{}").format(msg)

        print(_c("Login methods:"))
        print(_c("  1) Phone number (terminal)"))
        print(_c("  2) QR code"))
        print(_c("  3) WebUI (ngrok link)"))

        user_choice = input(
            _c("Choose [1/2/3] (default 1): ")
        ).strip().lower()

        if user_choice in {"3", "w", "web", "webui", "weburl"}:
            try:
                from .web_auth import WebAuth
                import os as _os

                ngrok_tok = (
                    _os.environ.get("NGROK_AUTHTOKEN")
                    or _os.environ.get("NGROK_TOKEN")
                    or ""
                ).strip()
                if not ngrok_tok:
                    print(_c("Enter ngrok Authtoken (https://dashboard.ngrok.com):"))
                    ngrok_tok = input(_c("NGROK_AUTHTOKEN: ")).strip()
                if not ngrok_tok:
                    print(_c("ngrok token required for WebUI."))
                    return False
                _os.environ["NGROK_AUTHTOKEN"] = ngrok_tok

                await client.disconnect()
                _need_api = not (
                    getattr(self, "api_token", None)
                    and getattr(self.api_token, "ID", None)
                    and getattr(self.api_token, "HASH", None)
                )
                web = WebAuth(
                    getattr(getattr(self, "api_token", None), "ID", None),
                    getattr(getattr(self, "api_token", None), "HASH", None),
                    proxy=self.proxy,
                    connection=self.conn,
                    device_model=get_app_name(),
                    app_version=".".join(map(str, __version__)),
                    need_api=_need_api,
                )
                web.weburl_mode = "ngrok"
                web.ngrok_token = ngrok_tok
                web.require_token = True
                client = await web.run_until_login(timeout=900)
                if client is None:
                    print(_c("WebUI login failed or timed out."))
                    return False
                me = await client.get_me()
                client._tg_id = me.id
                client.tg_id = me.id
                client.hikka_me = me
                client.hikkari_me = me
                print_banner("success.txt")
                print(_c("Logged in via WebUI!"))
                await self.save_client_session(client)
                self.clients += [client]
                return True
            except Exception:
                logging.exception("WebUI login error")
                return False

        if user_choice in {"2", "y", "qr"}:
            pass  # continue to QR below
        else:
            return await self._phone_login(client)


        print("\033[0;96mLoading QR code...\033[0m")
        qr_login = await client.qr_login()

        def print_qr():
            qr = QRCode()
            qr.add_data(qr_login.url)
            print("\033[2J\033[3;1f")
            qr.print_ascii(invert=True)
            print("\033[0;96mScan the QR code above to log in.\033[0m")
            print("\033[0;96mPress Ctrl+C to cancel.\033[0m")

        async def qr_login_poll() -> bool:
            logged_in = False
            while not logged_in:
                try:
                    logged_in = await qr_login.wait(10)
                except asyncio.TimeoutError:
                    try:
                        await qr_login.recreate()
                        print_qr()
                    except SessionPasswordNeededError:
                        return True
                except SessionPasswordNeededError:
                    return True
                except KeyboardInterrupt:
                    print("\033[2J\033[3;1f")
                    return None

            return False

        match await qr_login_poll():
            case None:
                return await self._phone_login(client)

            case True:
                print_banner("2fa.txt")
                password = await client(GetPasswordRequest())
                while True:
                    _2fa = getpass(
                        f"\033[0;96mEnter 2FA password ({password.hint}): \033[0m"
                        if self.arguments.tty
                        else f"Enter 2FA password ({password.hint}): "
                    )
                    try:
                        await client._on_login(
                            (
                                await client(
                                    CheckPasswordRequest(
                                        compute_check(password, _2fa.strip())
                                    )
                                )
                            ).user
                        )
                    except PasswordHashInvalidError:
                        print("\033[0;91mInvalid 2FA password!\033[0m")
                    except FloodWaitError as e:
                        seconds, minutes, hours = (
                            e.seconds % 3600 % 60,
                            e.seconds % 3600 // 60,
                            e.seconds // 3600,
                        )
                        seconds, minutes, hours = (
                            f"{seconds} second(-s)",
                            f"{minutes} minute(-s) " if minutes else "",
                            f"{hours} hour(-s) " if hours else "",
                        )
                        print(
                            "\033[0;91mYou got FloodWait error! Please wait"
                            f" {hours}{minutes}{seconds}\033[0m"
                        )
                        return False
                    else:
                        break
            case False:
                pass

        print_banner("success.txt")
        print("\033[0;92mLogged in successfully!\033[0m")
        await self.save_client_session(client)
        self.clients += [client]

        return True

    async def _init_clients(self) -> bool:
        """
        Reads session from disk and inits them
        :returns: `True` if at least one client started successfully
        """
        for session in self.sessions.copy():
            connected = False
            last_err = None
            skip_session = False
            fatal = False

            for attempt in range(1, 6):
                try:
                    try:
                        fname = getattr(session, "filename", None) or str(session)
                        session_repair.unlock_session(fname, force=True)
                    except Exception:
                        pass

                    client = CustomTelegramClient(
                        session,
                        self.api_token.ID,
                        self.api_token.HASH,
                        connection=self.conn,
                        proxy=self.proxy,
                        connection_retries=None,
                        device_model=get_app_name(),
                        system_version=generate_random_system_version(),
                        app_version=".".join(map(str, __version__)) + " x64",
                        lang_code="en",
                        system_lang_code="en-US",
                    )
                    if getattr(session, "server_address", None) == "0.0.0.0":
                        patcher.patch(client, session)

                    await client.connect()
                    client.phone = "None"
                    self.clients += [client]
                    connected = True
                    break
                except sqlite3.OperationalError as e:
                    last_err = e
                    logging.warning(
                        "Session lock on %s (try %s/5): %s",
                        getattr(session, "filename", session),
                        attempt,
                        e,
                    )
                    await asyncio.sleep(0.6 * attempt)
                    try:
                        fname = getattr(session, "filename", None) or str(session)
                        session_repair.unlock_session(fname, force=True)
                        from hikkaritl.sessions import SQLiteSession as _SQ
                        stem = str(fname).rsplit(".session", maxsplit=1)[0]
                        session = _SQ(stem)
                    except Exception:
                        logging.exception("session re-open after unlock failed")
                except (TypeError, AuthKeyDuplicatedError):
                    with contextlib.suppress(Exception):
                        Path(session.filename).unlink(missing_ok=True)
                    with contextlib.suppress(Exception):
                        self.sessions.remove(session)
                    skip_session = True
                    break
                except (ValueError, ApiIdInvalidError):
                    run_config()
                    fatal = True
                    break
                except PhoneNumberInvalidError:
                    logging.error(
                        "Phone number is incorrect. Use international format (+XX...) "
                        "and don't put spaces in it."
                    )
                    with contextlib.suppress(Exception):
                        self.sessions.remove(session)
                    skip_session = True
                    break
                except (AuthKeyUnregisteredError, InteractiveAuthRequired):
                    logging.error(
                        "Session %s was terminated and re-auth is required",
                        getattr(session, "filename", session),
                    )
                    with contextlib.suppress(Exception):
                        self.sessions.remove(session)
                    skip_session = True
                    break

            if fatal:
                return False
            if skip_session:
                continue
            if not connected:
                logging.error(
                    "Could not open session %s (locked?). "
                    "Stop other Hikkari processes, then retry. Last error: %s",
                    getattr(session, "filename", session),
                    last_err,
                )

        return bool(self.clients) or bool(self.sessions)

    async def amain_wrapper(self, client: CustomTelegramClient, a_i: list):
        """Wrapper around amain"""
        async with client:
            first = True
            me = await client.get_me()
            client._tg_id = me.id
            client.tg_id = me.id
            client.hikka_me = me
            client.hikkari_me = me

            #await version.check_branch(me.id, a_i, self)

            while await self.amain(first, client):
                first = False

    async def _badge(self, client: CustomTelegramClient):
        """Call the badge in shell"""
        try:
            if os.environ.get("HIKKARI_NO_GIT") == "1" or os.environ.get("HEROKU_NO_GIT") == "1":
                build = "unknown"
                upd = "Git disabled"
            else:
                import git

                with git.Repo() as repo:
                    build = repo.head.commit.hexsha
                    diff = repo.git.log([f"HEAD..origin/{version.branch}", "--oneline"])
                upd = "Update required" if diff else "Up-to-date"
            pref = client.hikkari_db.get("hikkari.main", "command_prefix", None)

            logo = (
                "  _   _ _ _    _              _\n"
                " | | | (_) | _| | ____ _ _ __(_)\n"
                " | |_| | | |/ / |/ / _` | '__| |\n"
                " |  _  | |   <|   < (_| | |  | |\n"
                " |_| |_|_|_|\\_\\_|\\_\\__,_|_|  |_|\n"
                "\n"
                f"• Build: {build[:7]}\n"
                f"• Version: {'.'.join(list(map(str, list(__version__))))}\n"
                f"• {upd}\n"
            )
            if not self.omit_log:
                print(logo)
                logging.debug(
                    "\n✨ Hikkari %s #%s (%s) started",
                    ".".join(list(map(str, list(__version__)))),
                    build[:7],
                    upd,
                )
                self.omit_log = True

            try:
                handler = logging.getLogger().handlers[0]
                log_chat_id = None
                message_thread_id = None
                with contextlib.suppress(Exception):
                    log_chat_id = handler.get_logid_by_client(client.tg_id)
                with contextlib.suppress(Exception):
                    message_thread_id = await handler.get_logs_topic_id_by_client(
                        client.tg_id
                    )
                # Fallback: forums content channel from DB (Heroku-compatible path)
                if not log_chat_id:
                    with contextlib.suppress(Exception):
                        ch = client.hikkari_db.get("hikkari.forums", "channel_id", None)
                        if ch:
                            ch = int(ch)
                            log_chat_id = int(f"-100{ch}") if ch > 0 else ch
                    with contextlib.suppress(Exception):
                        from . import utils as _u
                        if not message_thread_id:
                            message_thread_id = _u.get_topic_id(
                                client.hikkari_db, "Logs"
                            )
                if not log_chat_id:
                    logging.warning("badge skipped: no logchat / content channel yet")
                    raise RuntimeError("skip_badge_no_logchat")

                caption = (
                    "{} <b>{} started!</b>\n\n"
                    "<tg-emoji emoji-id=5231065262228250587>⚙</tg-emoji> "
                    '<b>GitHub commit SHA: <a href="https://github.com/Wers1xx/Hikkari/commit/{}">{}</a></b>\n'
                    "<tg-emoji emoji-id=5873225338984599714>🔎</tg-emoji> "
                    "<b>Update status: {}</b>\n"
                    "<tg-emoji emoji-id=5870903672937911120>🕶</tg-emoji> "
                    "<b>Prefix:</b> <code>{}</code>"
                ).format(
                    (
                        utils.get_platform_emoji(premium=True)
                        if getattr(client.hikkari_me, "premium", False) is True
                        else "✨ Hikkari"
                    ),
                    ".".join(list(map(str, list(__version__)))),
                    build,
                    build[:7],
                    upd,
                    "." if pref is None else pref,
                )
                bot = client.hikkari_inline.bot
                # Prefer local asset, then URL (Heroku-style), then text-only
                sent = False
                with contextlib.suppress(Exception):
                    from .utils.other import ensure_builtin_asset as _eba
                    started_banner = _eba("hikkari-started.jpg")
                    if started_banner and Path(started_banner).is_file():
                        await bot.send_photo(
                            log_chat_id,
                            str(started_banner),
                            caption=caption,
                            message_thread_id=message_thread_id,
                        )
                        sent = True
                if not sent:
                    with contextlib.suppress(Exception):
                        await bot.send_photo(
                            log_chat_id,
                            "https://raw.githubusercontent.com/Wers1xx/Hikkari/master/assets/hikkari-started.jpg",
                            caption=caption,
                            message_thread_id=message_thread_id,
                        )
                        sent = True
                if not sent:
                    await bot.send_message(
                        log_chat_id,
                        caption,
                        message_thread_id=message_thread_id,
                        disable_web_page_preview=True,
                    )
            except Exception as badge_error:
                if "skip_badge" not in str(badge_error):
                    logging.warning("Failed to send started badge: %s", badge_error, exc_info=True)
            logging.debug(
                "· Started for %s · Prefix: «%s» ·",
                client.tg_id,
                client.hikkari_db.get(__name__, "command_prefix", False) or ".",
            )
        except Exception:
            logging.exception("Badge error")

    async def _add_dispatcher(
        self,
        client: CustomTelegramClient,
        modules: loader.Modules,
        db: database.Database,
    ):
        """Inits and adds dispatcher instance to client"""
        dispatcher = CommandDispatcher(modules, client, db)
        client.dispatcher = dispatcher
        modules.check_security = dispatcher.check_security

        client.add_event_handler(
            dispatcher.handle_incoming,
            events.NewMessage,
        )

        client.add_event_handler(
            dispatcher.handle_incoming,
            events.ChatAction,
        )

        client.add_event_handler(
            dispatcher.handle_command,
            events.NewMessage(forwards=False),
        )

        client.add_event_handler(
            dispatcher.handle_command,
            events.MessageEdited(),
        )

        client.add_event_handler(
            dispatcher.handle_raw,
            events.Raw(),
        )

    async def amain(self, first: bool, client: CustomTelegramClient):
        """Entrypoint for async init, run once for each user"""
        client.parse_mode = "HTML"
        await client.start()

        db = database.Database(client)
        client.hikkari_db = db
        await db.init()
        logging.debug("Got DB")

        # Project blacklist (GitHub) — hard 2.5s cap so net lag never blocks boot
        try:
            from .blacklist import enforce_blacklist, is_locally_blocked, notify_blocked
            me = getattr(client, "hikkari_me", None)
            uid = int(getattr(me, "id", 0) or getattr(client, "tg_id", 0) or 0)
            if not uid:
                with contextlib.suppress(Exception):
                    me = await client.get_me()
                    uid = int(me.id)
            blocked = bool(uid and is_locally_blocked(db))
            if uid and not blocked:
                try:
                    blocked = await asyncio.wait_for(
                        enforce_blacklist(client, db, user_id=uid),
                        timeout=2.5,
                    )
                except asyncio.TimeoutError:
                    logging.warning("blacklist check timed out (2.5s) — continue boot")
                    blocked = False
            if blocked:
                logging.critical("Hikkari blacklist: account %s blocked — exit", uid)
                with contextlib.suppress(Exception):
                    await notify_blocked(client, uid)
                await asyncio.sleep(0.2)
                raise SystemExit(1)
        except SystemExit:
            raise
        except Exception:
            logging.exception("blacklist pre-check failed (non-fatal continue)")
        logging.debug("Loading logging config...")

        translator = Translator(client, db)

        await translator.init()
        modules = loader.Modules(client, db, self.clients, translator)
        client.loader = modules

        await self._add_dispatcher(client, modules, db)

        await modules.register_all(None)
        modules.send_config()
        # Inline bot must be up before ready handlers that use forms
        await modules.inline.register_manager()
        # Content channel in parallel with client_ready — don't block startup
        async def _ensure_channel():
            try:
                await db.ensure_content_channel()
            except Exception:
                logging.exception(
                    "ensure_content_channel failed (non-fatal; often spam ban)"
                )

        channel_task = asyncio.ensure_future(_ensure_channel())
        # Restart status ASAP (before other modules' client_ready work)
        async def _early_restart_status():
            try:
                upd = modules.lookup("Updater")
                if upd is not None and upd.get("selfupdatemsg") is not None:
                    with contextlib.suppress(Exception):
                        await upd.update_complete()
            except Exception:
                logging.debug("early restart status skipped", exc_info=True)

        await _early_restart_status()
        await modules.send_ready()
        # Channel is background-only — never block ready/restart path
        channel_task.add_done_callback(
            lambda t: t.exception() if not t.cancelled() and t.exception() else None
        )

        # Heroku-style: send the started badge into Logs topic on every start
        # (also after .restart, where HIKKARI_FAST_START is set)
        async def _delayed_badge(_client=client):
            # Wait until logchat/topic exist (test.client_ready + channel)
            for attempt in range(60):
                log_id = None
                with contextlib.suppress(Exception):
                    h = logging.getLogger().handlers[0]
                    log_id = h.get_logid_by_client(_client.tg_id)
                if not log_id:
                    with contextlib.suppress(Exception):
                        ch = _client.hikkari_db.get(
                            "hikkari.forums", "channel_id", None
                        )
                        if ch:
                            ch = int(ch)
                            log_id = int(f"-100{ch}") if ch > 0 else ch
                inline_ok = bool(
                    getattr(getattr(_client, "hikkari_inline", None), "init_complete", False)
                )
                if log_id and inline_ok:
                    break
                await asyncio.sleep(0.5)
            try:
                await self._badge(_client)
            except Exception:
                logging.exception("started badge failed")

        asyncio.ensure_future(_delayed_badge())

        # Stay alive across MTProto drops with backoff (no tight reconnect spin).
        _backoff = 5
        while True:
            try:
                if not client.is_connected():
                    logging.warning("Client offline, connecting…")
                    await client.connect()
                await client.run_until_disconnected()
                _backoff = 5
            except asyncio.CancelledError:
                raise
            except Exception:
                logging.exception("Client session error")
            logging.warning(
                "Disconnected — reconnect in %ss (process stays up)", _backoff
            )
            await asyncio.sleep(_backoff)
            _backoff = min(_backoff * 2, 60)

    async def _main(self):
        """Main entrypoint"""
        await self._get_token()

        if (
            not self.clients and not self.sessions or not await self._init_clients()
        ) and not await self._initial_setup():
            return

        self.loop.set_exception_handler(
            lambda _, x: logging.error(
                "Exception on event loop! %s",
                x["message"],
                exc_info=x.get("exception", None),
            )
        )

        # Beta access is handled by the Updater module (assets/beta_users.txt),
        # so no blocking network request is needed before the userbot starts.
        await asyncio.gather(
            *[self.amain_wrapper(client, []) for client in self.clients]
        )

    async def _shutdown_handler(self):
        for client in self.clients:
            inline = getattr(client.loader, "inline", None)
            if inline:
                for t in (inline._task, inline._cleaner_task):
                    if t:
                        t.cancel()
                try:
                    await inline._dp.stop_polling()
                    await inline.bot.session.close()
                except Exception:
                    pass
        for c in self.clients:
            await c.disconnect()
        for task in asyncio.all_tasks():
            if task is not asyncio.current_task():
                task.cancel()
        self.loop.stop()

    def main(self):
        """Main entrypoint"""
        # Drop fast-start marker after process is up (one-shot per restart)
        if os.environ.get("HIKKARI_FAST_START"):
            # Keep during init; remove near end of boot via amain if needed
            pass
        if sys.platform != "win32":
            try:
                self.loop.add_signal_handler(
                    signal.SIGINT, lambda: asyncio.create_task(self._shutdown_handler())
                )
            except NotImplementedError:
                logging.warning("Signal handlers not supported on this platform.")
        else:
            logging.info("Running on Windows — skipping signal handler.")

        try:
            self.loop.run_until_complete(self._main())
        except KeyboardInterrupt:
            logging.info("KeyboardInterrupt received.")
            self.loop.run_until_complete(self._shutdown_handler())
        except Exception as e:
            logging.exception("Unexpected exception in main loop: %s", e)
        finally:
            logging.info("Bye!")
            try:
                self.loop.run_until_complete(self._shutdown_handler())
            except Exception:
                pass


hikkari = Hikkari()
