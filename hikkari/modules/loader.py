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

"""Loads and registers modules"""

import ast
import asyncio
import contextlib
import difflib
import functools
import importlib
import inspect
import io
import logging
import os
import re
import shutil
import sys
import time
import typing
import uuid
from pathlib import Path
from collections import ChainMap
from importlib.machinery import ModuleSpec
from urllib.parse import urlparse

import requests
from hikkaritl.tl.custom import Message
from hikkaritl.errors.common import ScamDetectionError
from hikkaritl.errors.rpcerrorlist import MediaCaptionTooLongError
from hikkaritl.tl.functions.channels import JoinChannelRequest
from hikkaritl.tl.types import Channel, InputMediaWebPage

from .. import loader, main, utils
from .._local_storage import RemoteStorage, http_session
from ..inline.types import InlineCall
from ..types import CoreOverwriteError, CoreUnloadError

logger = logging.getLogger(__name__)


class FakeOne:
    def __eq__(self, other):
        return other == -1 or isinstance(other, FakeOne)

    def __bool__(self):
        return False


MODULE_LOADING_FORBIDDEN = FakeOne()
MODULE_LOADING_FAILED = 0
MODULE_LOADING_SUCCESS = 1


class ModuleInstallError(RuntimeError):
    """Raised when an external module install fails after download."""


@loader.tds
class LoaderMod(loader.Module):
    """Loads modules"""

    strings = {
        "name": "Loader",
    }

    def __init__(self):
        self.fully_loaded = False
        self._links_cache = {}
        self._storage: RemoteStorage = None

        self.config = loader.ModuleConfig(
            loader.ConfigValue(
                "rich_mode",
                True,
                lambda: "Rich mode for module lists, search and install cards",
                validator=loader.validators.Boolean(),
            ),
            loader.ConfigValue(
                "MODULES_REPO",
                "https://raw.githubusercontent.com/Wersixx/Wers1xx/main",
                lambda: self.strings["repo_config_doc"],
                validator=loader.validators.Link(),
            ),
            loader.ConfigValue(
                "ADDITIONAL_REPOS",
                [],
                lambda: self.strings["add_repo_config_doc"],
                validator=loader.validators.Series(validator=loader.validators.Link()),
            ),
            loader.ConfigValue(
                "share_link",
                doc=lambda: self.strings["share_link_doc"],
                validator=loader.validators.Boolean(),
            ),
            loader.ConfigValue(
                "basic_auth",
                None,
                lambda: self.strings["basic_auth_doc"],
                validator=loader.validators.Hidden(
                    loader.validators.RegExp(r"^.*:.*$")
                ),
            ),
            loader.ConfigValue(
                "command_emoji",
                "<tg-emoji emoji-id=5197195523794157505>▫️</tg-emoji>",
                lambda: "Emoji for command",
            ),
            loader.ConfigValue(
                "show_banner",
                True,
                lambda: self.strings["show_banner_doc"],
                validator=loader.validators.Boolean(),
            ),
        )

    async def _async_init(self):
        modules = list(
            filter(
                lambda x: not x.startswith(
                    "https://raw.githubusercontent.com/Wersixx/Wers1xx/main"
                ),
                utils.array_sum(
                    map(
                        lambda x: list(x.values()),
                        (await self.get_repo_list()).values(),
                    )
                ),
            )
        )
        logger.debug("Modules: %s", modules)
        asyncio.ensure_future(self._storage.preload(modules))

    async def client_ready(self):
        # Force modules repo migration (old Wers1xx/modules → Wersixx/Wers1xx)
        try:
            repo = str(self.config.get("MODULES_REPO") or "")
            if "Wers1xx/modules" in repo or not repo.strip():
                self.config["MODULES_REPO"] = "https://raw.githubusercontent.com/Wersixx/Wers1xx/main"
                self._links_cache.clear()
                logger.info("MODULES_REPO migrated to Wersixx/Wers1xx")
        except Exception:
            logger.exception("MODULES_REPO migrate")

        for _ in range(40):
            settings = self.lookup("settings")
            if settings:
                break
            await asyncio.sleep(0.05)
        else:
            settings = self.lookup("settings")

        self._storage = RemoteStorage(self._client)

        aliases = {}
        with contextlib.suppress(Exception):
            if settings is not None and not isinstance(settings, bool) and hasattr(settings, "get"):
                raw = settings.get("aliases", {})
                if isinstance(raw, dict):
                    aliases = raw
            if not aliases:
                raw = self._db.get("CoreMod", "aliases", None) or self._db.get("Settings", "aliases", None)
                if isinstance(raw, dict):
                    aliases = raw
        self.allmodules.add_aliases(aliases)

        main.hikkari.ready.set()

        asyncio.ensure_future(self._update_modules())
        asyncio.ensure_future(self._async_init())

    @loader.loop(interval=12, wait_before=True, autostart=True)
    async def _config_autosaver(self):
        for mod in self.allmodules.modules:
            if (
                not hasattr(mod, "config")
                or not mod.config
                or not isinstance(mod.config, loader.ModuleConfig)
            ):
                continue

            for option, config in mod.config._config.items():
                if not hasattr(config, "_save_marker"):
                    continue

                delattr(mod.config._config[option], "_save_marker")
                mod.pointer("__config__", {})[option] = config.value

        for lib in self.allmodules.libraries:
            if (
                not hasattr(lib, "config")
                or not lib.config
                or not isinstance(lib.config, loader.ModuleConfig)
            ):
                continue

            for option, config in lib.config._config.items():
                if not hasattr(config, "_save_marker"):
                    continue

                delattr(lib.config._config[option], "_save_marker")
                lib._lib_pointer("__config__", {})[option] = config.value

        self._db.save()

    def update_modules_in_db(self):
        if self.allmodules.secure_boot:
            return

        self.set(
            "loaded_modules",
            {
                **{
                    module.__class__.__name__: module.__origin__
                    for module in self.allmodules.modules
                    if module.__origin__.startswith("http")
                },
            },
        )

    def _get_banner_url(self, doc: str) -> str | None:
        match = re.search(r"# ?meta banner: ?(.+)", doc)
        return match.group(1).strip() if match else None

    def _repo_to_label(self, repo: str) -> str:
        parsed = urlparse(repo)
        parts = [p for p in parsed.path.strip("/").split("/") if p]
        if len(parts) >= 2:
            return f"{parts[0]}/{parts[1]}"
        return repo

    async def _check_pass(self, message: Message | InlineCall) -> bool:
        if self.lookup("LoaderRestrictor").get("passed", False):
            return False

        await utils.answer(
            message,
            self.strings["verify_required"].format(self.inline.bot_username),
        )
        return True


    async def _gather_module_files(self, message: Message) -> list[Message]:
        """Collect all module documents from message or reply (incl. albums)."""
        base = message if getattr(message, "file", None) else await message.get_reply_message()
        if base is None:
            return []
        out: list[Message] = []
        gid = getattr(base, "grouped_id", None)
        if gid:
            try:
                chat = utils.get_chat_id(base)
                # fetch nearby messages in the same album
                ids = list(range(max(1, base.id - 15), base.id + 16))
                msgs = await self._client.get_messages(chat, ids=ids)
                for m in msgs:
                    if (
                        m
                        and getattr(m, "grouped_id", None) == gid
                        and getattr(m, "file", None)
                    ):
                        out.append(m)
            except Exception:
                logger.debug("album gather failed", exc_info=True)
        if not out and getattr(base, "file", None):
            out = [base]
        # de-dupe by id, preserve order
        seen = set()
        uniq = []
        for m in out:
            if m.id not in seen:
                seen.add(m.id)
                uniq.append(m)
        return uniq

    @staticmethod

    @staticmethod
    def _linkify_developer(dev: str) -> str:
        """Turn @user / t.me/user into HTML link; keep other text escaped."""
        import html as html_mod
        import re as _re
        s = (dev or "").strip()
        if not s:
            return ""
        # Already a proper HTML link - return as-is
        if s.lower().startswith("<a ") and "</a>" in s.lower():
            return s
        # Strip accidental escaped tags then re-link
        s = html_mod.unescape(s)
        s = _re.sub(r"<[^>]+>", "", s).strip()
        # @username (Telegram allows 5+ typically; allow 4+)
        m = _re.fullmatch(r"@([A-Za-z0-9_]{4,32})", s)
        if m:
            u = m.group(1)
            return f'<a href="https://t.me/{u}">@{html_mod.escape(u)}</a>'
        # https://t.me/username or t.me/username
        m = _re.fullmatch(
            r"(?:https?://)?t\.me/([A-Za-z0-9_]{4,32})/?", s, flags=_re.I
        )
        if m:
            u = m.group(1)
            return f'<a href="https://t.me/{u}">@{html_mod.escape(u)}</a>'
        # mixed: keep @tokens as links
        def repl(mm):
            u = mm.group(1)
            return f'<a href="https://t.me/{u}">@{html_mod.escape(u)}</a>'
        linked = _re.sub(r"@([A-Za-z0-9_]{4,32})", repl, s)
        if linked != s:
            return linked
        return html_mod.escape(s[:80])

    @staticmethod
    def _plain_cmd_doc(text, fallback="—"):
        import html as html_mod
        if not text:
            return fallback
        s = str(text)
        s = re.sub(r"<tg-emoji\b[^>]*>(.*?)</tg-emoji>", r"\1", s, flags=re.I | re.S)
        s = re.sub(r"<emoji\b[^>]*>(.*?)</emoji>", r"\1", s, flags=re.I | re.S)
        s = re.sub(r"<[^>]+>", "", s)
        s = html_mod.unescape(s)
        s = re.sub(r"[ \t]+", " ", s).strip()
        return s or fallback

    def _cmd_aliases(self, name: str, fun) -> list[str]:
        """Aliases from decorator + user .addalias map."""
        aliases: list[str] = []
        if getattr(fun, "aliases", None):
            aliases.extend(list(fun.aliases))
        elif getattr(fun, "alias", None):
            aliases.append(fun.alias)
        cmd = (name or "").lower()
        for alias, target in (getattr(self.allmodules, "aliases", None) or {}).items():
            if not alias or not target:
                continue
            if str(target).split()[0].lower().strip() == cmd and alias.lower() != cmd:
                aliases.append(alias)
        seen = set()
        out = []
        for a in aliases:
            a = str(a).strip()
            if not a or a.lower() in seen or a.lower() == cmd:
                continue
            seen.add(a.lower())
            out.append(a)
        return out

    def _module_cmds_rows(self, instance) -> list[tuple[str, str]]:
        rows = []
        prefix = self.get_prefix()
        undoc = self.strings.get("undoc", "—")
        cmds = dict(getattr(instance, "commands", {}) or {})
        # If empty right after load, re-resolve from allmodules by class name
        if not cmds:
            try:
                key = instance.__class__.__name__
                for m in list(getattr(self.allmodules, "modules", []) or []):
                    if m is instance or m.__class__.__name__ == key:
                        cmds = dict(getattr(m, "commands", {}) or {})
                        if cmds:
                            instance = m
                            break
            except Exception:
                pass
        for name, fun in sorted(cmds.items(), key=lambda x: x[0]):
            doc = self._plain_cmd_doc(inspect.getdoc(fun), undoc)[:120]
            al = self._cmd_aliases(name, fun)
            label = f"{prefix}{name}"
            if al:
                label = f"{label} ({', '.join(al)})"
            rows.append((label, doc))
        ih = dict(getattr(instance, "inline_handlers", {}) or {})
        if getattr(self.inline, "init_complete", False) and ih:
            for name, fun in sorted(ih.items(), key=lambda x: x[0]):
                doc = self._plain_cmd_doc(inspect.getdoc(fun), undoc)[:120]
                rows.append((f"@{self.inline.bot_username} {name}", doc))
        return rows

    @staticmethod
    def _module_version_str(instance=None, doc: str = "") -> str:
        """Return 'x.y.z' from __version__ or # meta version:, else ''."""
        if instance is not None:
            ver = getattr(instance, "__version__", None)
            if isinstance(ver, tuple) and ver:
                return ".".join(map(str, ver))
            if isinstance(ver, (int, float)):
                return str(ver)
            if isinstance(ver, str) and ver.strip():
                return ver.strip()
        if doc:
            m = re.search(r"# ?meta version: ?(.+)", doc, flags=re.I)
            if m:
                v = m.group(1).strip().strip('"').strip("'")
                if v:
                    return v
        return ""


    async def _inline_open_mod_config(self, call, modname: str = ""):
        """Open module config from loader 'module loaded' card."""
        import contextlib
        with contextlib.suppress(Exception):
            await call.answer("Config…")
        try:
            cfg = (
                self.lookup("HikkariConfig")
                or self.lookup("HikkariConfigMod")
                or self.lookup("config")
            )
            if cfg is None:
                for m in list(getattr(self.allmodules, "modules", []) or []):
                    if hasattr(m, "inline__configure") and "config" in m.__class__.__name__.lower():
                        cfg = m
                        break
            if cfg is None or not hasattr(cfg, "inline__configure"):
                with contextlib.suppress(Exception):
                    await call.answer("Config unavailable", show_alert=True)
                return
            key = (modname or "").strip()
            mod = self.lookup(key) if key else None
            if mod is None and key:
                for m in list(getattr(self.allmodules, "modules", []) or []):
                    names = {m.__class__.__name__}
                    with contextlib.suppress(Exception):
                        names.add(str(m.strings.get("name", "")))
                    if key in names or key.lower() in {x.lower() for x in names if x}:
                        mod = m
                        break
            if mod is None or not getattr(mod, "config", None):
                with contextlib.suppress(Exception):
                    await call.answer("No config", show_alert=True)
                return
            await cfg.inline__configure(call, mod.__class__.__name__)
        except Exception as e:
            logger.exception("loader open mod config: %s", e)
            with contextlib.suppress(Exception):
                await call.answer(str(e)[:80], show_alert=True)

    async def _rich_module_loaded(
        self,
        message: Message,
        *,
        modname: str,
        mod_doc: str,
        rows: list,
        subscribe_markup=None,
        origin: str = "",
        developer: str = "",
        meta_banner: str | None = None,
        version: str = "",
    ) -> bool:
        """Same card shape as Help: banner + title + desc + Commands(details) + dev + Close."""
        try:
            from ..utils.rich import can_use_rich_any as can_use_rich
            from ..utils.rich_api import (
                html_table,
                markup_to_tg_rows,
                try_send_rich,
                to_rich_compatible,
                inject_banner_html,
                pick_banner_url,
            )
            import html as html_mod

            if not can_use_rich(self._client, self._db, self.config):
                return False

            name = self._plain_cmd_doc(modname, str(modname))[:64]
            desc = self._plain_cmd_doc(mod_doc, "")[:400]
            dev_plain = self._plain_cmd_doc(developer, "")
            dev_plain = re.sub(r"\s+", " ", dev_plain).strip()
            for junk in (
                "Developer:", "Developers:", "Разработчик:", "Разработчики:",
                "Entwickler:", "開発者:", "Dev:", "D3v:",
            ):
                if dev_plain.lower().startswith(junk.lower()):
                    dev_plain = dev_plain[len(junk) :].strip()

            clean_rows = []
            for item in rows or []:
                try:
                    if isinstance(item, (list, tuple)) and len(item) >= 1:
                        c = self._plain_cmd_doc(item[0], str(item[0]))[:64]
                        d = self._plain_cmd_doc(item[1] if len(item) > 1 else "", "")[:120]
                        clean_rows.append(
                            (html_mod.escape(c), html_mod.escape(d))
                        )
                    elif isinstance(item, str) and item.strip():
                        clean_rows.append((html_mod.escape(item.strip()[:64]), ""))
                except Exception:
                    continue

            ver = f" (v{version})" if version else ""
            parts = [
                f"<h2>{html_mod.escape(name)}{html_mod.escape(ver)}</h2>"
            ]
            if desc:
                parts.append(f"<p><i>{html_mod.escape(desc)}</i></p>")
            if clean_rows:
                table = html_table(clean_rows, header=("Command", "Description"))
                parts.append(
                    "<details>"
                    f"<summary><b>Commands</b> ({len(clean_rows)})</summary>\n"
                    f"{table}\n"
                    "</details>"
                )
            if dev_plain:
                linked = self._linkify_developer(dev_plain[:120])
                parts.append(f"<p><tg-emoji emoji-id=\"5400300524312483961\">❤️</tg-emoji> Developer: {linked}</p>")

            html = "\n".join(parts)
            with contextlib.suppress(Exception):
                html = to_rich_compatible(html)

            burl = None
            if meta_banner:
                burl = pick_banner_url(meta_banner) or (
                    str(meta_banner)
                    if str(meta_banner).startswith(("http://", "https://"))
                    else None
                )
            if not burl:
                with contextlib.suppress(Exception):
                    burl = pick_banner_url(
                        getattr(self, "config", {}).get("banner_url")
                        if hasattr(self, "config")
                        else None
                    )
            if burl:
                with contextlib.suppress(Exception):
                    html = inject_banner_html(html, burl, force=True)
            close_mk = [[
                {"text": "🔻 Закрыть", "action": "close", "style": "danger"},
            ]]
            if subscribe_markup:
                close_mk = list(subscribe_markup) + close_mk

            if message is None:
                return False

            # Interactive Close needs a registered inline unit — never try_send_rich
            # with empty unit_id (that made Close = noop and often landed in bot PM).
            if getattr(self.inline, "init_complete", False):
                try:
                    m = await self.inline.form(
                        text=f"✅ {name} loaded",
                        message=message,
                        rich_message=html,
                        reply_markup=close_mk,
                        silent=True,
                    )
                    if m:
                        return True
                except Exception as e:
                    logger.warning("loader form rich failed: %s", e)

                try:
                    m = await self.inline.rich(
                        message,
                        html,
                        title=str(name)[:64],
                        description=(desc or "Module loaded")[:80],
                        thumbnail_url=burl,
                        reply_markup=close_mk,
                        silent=True,
                    )
                    if m:
                        return True
                except Exception as e:
                    logger.warning("loader inline.rich failed: %s", e)

            try:
                text_parts = [
                    f'<b><tg-emoji emoji-id="5256182535917940722">✅</tg-emoji> '
                    f"{html_mod.escape(name)}{html_mod.escape(ver)} loaded</b>",
                ]
                if desc:
                    text_parts.append(f"<i>{html_mod.escape(desc)}</i>")
                if clean_rows:
                    cmds = "\n".join(
                        f"<code>{c}</code>" + (f" — {d}" if d else "")
                        for c, d in clean_rows[:30]
                    )
                    text_parts.append(
                        f"<blockquote expandable>{cmds}</blockquote>"
                    )
                if dev_plain:
                    text_parts.append(
                        f"<emoji document_id=\"5400300524312483961\">❤️</emoji> Developer: {self._linkify_developer(dev_plain[:120])}"
                    )
                if getattr(self.inline, "init_complete", False):
                    m = await self.inline.form(
                        "\n".join(text_parts),
                        message=message,
                        reply_markup=close_mk,
                        silent=True,
                    )
                    if m:
                        return True
                await utils.answer(
                    message,
                    "\n".join(text_parts),
                    reply_markup=close_mk,
                    skip_rich=True,
                )
                return True
            except Exception:
                logger.debug("loader classic form failed", exc_info=True)

        except Exception:
            logger.exception("loader rich single failed")
        return False


    async def _announce_module_loaded(
        self,
        message,
        text: str,
        reply_markup=None,
    ) -> None:
        """Show load result without MessageIdInvalidError on stale/inline msgs."""
        from ..inline.types import BotInlineCall, InlineCall, InlineMessage

        if isinstance(message, (InlineCall, InlineMessage, BotInlineCall)):
            with contextlib.suppress(Exception):
                await message.edit(text, reply_markup=reply_markup or [])
                return
            chat = None
            with contextlib.suppress(Exception):
                chat = getattr(message, "chat_id", None) or (
                    self.inline._units.get(getattr(message, "unit_id", ""), {}) or {}
                ).get("chat")
            with contextlib.suppress(Exception):
                await message.delete()
            if chat is not None:
                with contextlib.suppress(Exception):
                    await self._client.send_message(chat, text)
                    return
            # Last resort: user Saved Messages (not bot PM)
            with contextlib.suppress(Exception):
                await self._client.send_message("me", text)
            return

        try:
            await utils.answer(
                message,
                text,
                reply_markup=reply_markup,
                skip_rich=True,
            )
            return
        except Exception:
            pass
        # Stale message id after form/replace — send fresh
        chat = None
        with contextlib.suppress(Exception):
            chat = utils.get_chat_id(message)
        if chat is None:
            chat = self.tg_id
        with contextlib.suppress(Exception):
            await self._client.send_message(chat, text)

    async def _rich_batch_loaded(

        self,
        message: Message,
        results: list[dict],
    ) -> bool:
        """Batch install summary as Rich with details per module."""
        try:
            from ..utils.rich import can_use_rich_any as can_use_rich
            from ..utils.rich_api import html_table
            if not can_use_rich(self._client, self._db, self.config):
                return False
            if not getattr(self.inline, "init_complete", False):
                return False
            ok = [r for r in results if r.get("ok")]
            fail = [r for r in results if not r.get("ok")]
            parts = [
                f"<h2>Installed {len(ok)}/{len(results)}</h2>",
            ]
            if fail:
                parts.append(
                    "<p>Failed: "
                    + ", ".join(utils.escape_html(r.get("name", "?")) for r in fail)
                    + "</p>"
                )
            for r in ok:
                name = utils.escape_html(r.get("name", "module"))
                rows = r.get("rows") or []
                body = ""
                if rows:
                    body = html_table(rows, header=("Command", "Description"))
                doc = utils.escape_html((r.get("doc") or "")[:200])
                inner = f"<p><i>{doc}</i></p>\n{body}" if doc else body
                _dev = self._plain_cmd_doc(r.get("developer") or "", "")
                if _dev:
                    inner += f"\n<p>Developer: {self._linkify_developer(_dev[:120])}</p>"
                parts.append(
                    f"<details><summary><b>{name}</b> ({len(rows)} cmds)</summary>\n"
                    f"{inner}\n</details>"
                )
            html = "\n".join(parts)
            m = await self.inline.rich(
                message,
                html,
                title=f"Loaded {len(ok)} modules",
                description="Batch install",
                silent=True,
            )
            return bool(m)
        except Exception:
            logger.debug("loader rich batch failed", exc_info=True)
            return False


    @loader.command(alias="dlm")
    async def dlmod(self, message: Message, force_pm: bool = False):
        if await self._check_pass(message):
            return

        if args := utils.get_args(message):
            match args:
                case [single]:
                    args = single
                    await utils.answer(message, self.strings["finding_module_in_repos"])
                    if (
                        await self.download_and_install(args, message, force_pm)
                        == MODULE_LOADING_FORBIDDEN
                    ):
                        return

                    if self.fully_loaded:
                        self.update_modules_in_db()
                case _:
                    not_installed = []
                    batch: list[dict] = []
                    await utils.answer(
                        message,
                        f"<emoji document_id=5386367538735104399>⌛</emoji> Installing <b>{len(args)}</b> modules…",
                        skip_rich=True,
                    )
                    await self._prefetch_modules(args)
                    for arg in args:
                        self._last_loaded = None
                        # quiet path via temporary flag
                        self._quiet_install = True
                        try:
                            result = await self.download_and_install(arg)
                        finally:
                            self._quiet_install = False
                        info = getattr(self, "_last_loaded", None) or {}
                        if result in (MODULE_LOADING_FAILED, MODULE_LOADING_FORBIDDEN):
                            not_installed.append(arg)
                            batch.append(
                                {"name": str(arg), "ok": False, "rows": [], "doc": ""}
                            )
                        else:
                            batch.append(
                                {
                                    "name": info.get("name") or str(arg),
                                    "ok": True,
                                    "rows": info.get("rows") or [],
                                    "doc": info.get("doc") or "",
                                    "developer": info.get("developer") or "",
                                }
                            )
                    if not await self._rich_batch_loaded(message, batch):
                        text = (
                            f"<emoji document_id=5256182535917940722>⤵️</emoji> Installed <b>{len(args) - len(not_installed)}"
                            f"/{len(args)}</b>"
                        )
                        if not_installed:
                            text += (
                                "\n\n<emoji document_id=5237898864433837164>👎</emoji> <code>"
                                + "</code>, <code>".join(
                                    utils.escape_html(str(x)) for x in not_installed
                                )
                                + "</code>"
                            )
                        await utils.answer(message, text, skip_rich=True)

                    if self.fully_loaded:
                        self.update_modules_in_db()
        else:
            repo_map = await self.get_repo_list()
            pages = []
            for repo, mods in repo_map.items():
                names = sorted(
                    {
                        utils.escape_html(i.split("/")[-1].split(".")[0])
                        for i in mods.values()
                    }
                )
                body = "\n".join(
                    " | ".join(chunk) for chunk in utils.chunks(
                        [f"<code>{i}</code>" for i in names], 5
                    )
                )
                pages.append(
                    self.strings["avail_header"]
                    + f"\n☁️ {repo.strip('/')}\n\n"
                    + (body or "—")
                )
            if not pages:
                await utils.answer(message, self.strings.get("no_modules", "No modules"))
                return
            self._dlm_pages = pages
            await self._render_dlm_page(message, page=0, edit=False)

    async def _render_dlm_page(self, message_or_call, page: int = 0, edit: bool = True):
        """One repo per page with prev/next navigation."""
        pages = getattr(self, "_dlm_pages", None) or []
        if not pages:
            return
        page = max(0, min(int(page), len(pages) - 1))
        text = pages[page] + f"\n\n📄 <b>{page + 1}/{len(pages)}</b>"

        nav = []
        if page > 0:
            nav.append(
                {
                    "text": "⬅️",
                    "callback": self._dlm_page,
                    "args": (page - 1,),
                }
            )
        nav.append({"text": f"{page + 1}/{len(pages)}", "data": "noop"})
        if page < len(pages) - 1:
            nav.append(
                {
                    "text": "➡️",
                    "callback": self._dlm_page,
                    "args": (page + 1,),
                }
            )
        rows = [nav, [{"text": "🔻 Close", "action": "close", "style": "danger"}]]

        use_rich = False
        with contextlib.suppress(Exception):
            from ..utils.rich import can_use_rich_any as can_use_rich
            use_rich = bool(can_use_rich(self._client, self._db, self.config))

        if edit and hasattr(message_or_call, "edit"):
            try:
                if use_rich:
                    from ..utils.rich_api import markup_to_tg_rows, to_rich_compatible
                    body = "<p>" + text.replace("\n", "<br/>") + "</p>"
                    uid = getattr(message_or_call, "unit_id", "") or ""
                    with contextlib.suppress(Exception):
                        if uid and uid in (getattr(self.inline, "_units", None) or {}):
                            self.inline._units[uid]["buttons"] = rows
                            self.inline.generate_markup(uid)
                            rows = self.inline._units[uid].get("buttons") or rows
                    html = to_rich_compatible(
                        body + "\n" + (markup_to_tg_rows(rows, uid) or "")
                    )
                    await message_or_call.edit(
                        text=text[:200],
                        rich_message=html,
                        reply_markup=rows,
                    )
                else:
                    await message_or_call.edit(text, reply_markup=rows)
                return
            except Exception:
                logger.debug("dlm page edit failed", exc_info=True)

        if use_rich:
            try:
                from ..utils.rich_api import markup_to_tg_rows, to_rich_compatible
                body = "<p>" + text.replace("\n", "<br/>") + "</p>"
                html = to_rich_compatible(
                    body + "\n" + (markup_to_tg_rows(rows, "") or "")
                )
                await self.inline.form(
                    text=text[:200],
                    message=message_or_call,
                    rich_message=html,
                    reply_markup=rows,
                    silent=True,
                )
                return
            except Exception:
                logger.debug("dlm rich form failed", exc_info=True)

        await self.inline.form(
            text,
            message=message_or_call,
            reply_markup=rows,
            silent=True,
        )

    async def _dlm_page(self, call, page: int):
        with contextlib.suppress(Exception):
            await call.answer()
        await self._render_dlm_page(call, page=page, edit=True)


    @loader.command()
    async def dlmall(self, message: Message):
        if await self._check_pass(message):
            return

        repos = [self.config["MODULES_REPO"]] + self.config["ADDITIONAL_REPOS"]
        repos = [r for r in repos if r.startswith("http")]
        buttons = [
            [
                {
                    "text": self._repo_to_label(repo),
                    "callback": self._inline__install_all_from_repo,
                    "args": (repo,),
                }
            ]
            for repo in repos
        ]
        buttons.append(
            [
                {
                    "text": "🔻 Close",
                    "action": "close",
                }
            ]
        )
        use_rich = False
        with contextlib.suppress(Exception):
            from ..utils.rich import can_use_rich_any as can_use_rich
            use_rich = bool(can_use_rich(self._client, self._db, self.config))
        if use_rich:
            try:
                from ..utils.rich_api import markup_to_tg_rows, to_rich_compatible
                txt = self.strings["choose_repo"]
                html = to_rich_compatible(
                    f"<p>{txt}</p>\n" + (markup_to_tg_rows(buttons) or "")
                )
                await self.inline.form(
                    text=txt[:200],
                    message=message,
                    rich_message=html,
                    reply_markup=buttons,
                    silent=True,
                )
            except Exception:
                await self.inline.form(
                    self.strings["choose_repo"],
                    message,
                    reply_markup=buttons,
                    silent=True,
                )
        else:
            await self.inline.form(
                self.strings["choose_repo"],
                message,
                reply_markup=buttons,
                silent=True,
            )

    async def _inline__install_all_from_repo(
        self,
        call: InlineCall,
        repo: str,
    ):
        await call.edit(self.strings["installing_all_from_repo"])

        links = await self._get_repo(repo)

        if not links:
            await call.edit(self.strings["dlm_all_from_repo_error_nomods"])
            return

        not_installed = []

        for link in links:
            full_url = f"{repo.strip('/')}/{link}.py"
            result = await self.download_and_install(full_url)
            if result != MODULE_LOADING_SUCCESS:
                not_installed.append(link.split("/")[-1])

        installed_count = len(links) - len(not_installed)

        if installed_count == 0:
            await call.edit(self.strings["dlm_all_from_repo_error_nomods"])
        elif not_installed:
            failed_list = "\n".join(not_installed)
            await call.edit(
                self.strings["dlm_all_from_repo_error_somemods"]
                + "<blockquote expandable>"
                + failed_list
                + "</blockquote>"
            )
        else:
            await call.edit(self.strings["installed_all_from_repo"])

        if self.fully_loaded:
            self.update_modules_in_db()

    async def _get_modules_to_load(self):
        todo = self.get("loaded_modules", {})
        logger.debug("Loading modules: %s", todo)
        return todo

    async def _get_repo(self, repo: str) -> list:
        repo = (repo or "").strip().rstrip("/")
        # migrate old default repo
        if "Wers1xx/modules" in repo:
            repo = "https://raw.githubusercontent.com/Wersixx/Wers1xx/main"
            with contextlib.suppress(Exception):
                self.config["MODULES_REPO"] = repo

        if self._links_cache.get(repo, {}).get("exp", 0) >= time.time():
            return self._links_cache[repo]["data"]

        urls = [
            f"{repo}/full.txt",
            f"{repo}/full.txt?raw=1",
        ]
        res = None
        last_code = None
        for url in urls:
            res = await utils.run_sync(
                http_session().get,
                url,
                timeout=(6, 15),
                auth=(
                    tuple(self.config["basic_auth"].split(":", 1))
                    if self.config["basic_auth"]
                    else None
                ),
            )
            last_code = res.status_code
            if str(res.status_code).startswith("2") and (res.text or "").strip():
                break
        else:
            logger.warning(
                "Can't load repo %s full.txt (HTTP %s)",
                repo,
                last_code,
            )
            return []

        lines = []
        for raw in (res.text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
            link = raw.strip().lstrip("\ufeff")
            if not link or link.startswith("#"):
                continue
            # full.txt may list "Name.py" or "Name"
            if link.endswith(".py"):
                link = link[:-3]
            # skip broken names with path traversal
            if "/" in link or "\\" in link or ".." in link:
                # allow subdirs: keep as relative path without .py
                link = link.replace("\\", "/").strip("/")
                if link.endswith(".py"):
                    link = link[:-3]
            lines.append(link)

        logger.info("Repo %s: %s modules from full.txt", repo, len(lines))
        self._links_cache[repo] = {
            "exp": time.time() + 5 * 60,
            "data": lines,
        }
        return lines

    async def get_repo_list(
        self,
        only_primary: bool = False,
    ) -> dict:
        repos = [
            (repo_id, repo)
            for repo_id, repo in enumerate(
                [self.config["MODULES_REPO"]]
                + ([] if only_primary else self.config["ADDITIONAL_REPOS"])
            )
            if repo.startswith("http")
        ]
        results = await asyncio.gather(
            *(self._get_repo(repo) for _, repo in repos),
            return_exceptions=True,
        )
        out = {}
        for (repo_id, repo), links in zip(repos, results):
            if isinstance(links, BaseException):
                logger.warning("Repo %s unavailable: %s", repo, links)
                links = []
            out[repo] = {
                f"Mod/{repo_id}/{i}": f'{repo.strip("/")}/{link}.py'
                for i, link in enumerate(set(links))
            }
        return out

    async def get_links_list(self) -> list[str]:
        links = await self.get_repo_list()
        main_repo = list(links.pop(self.config["MODULES_REPO"]).values())
        return main_repo + list(dict(ChainMap(*list(links.values()))).values())

    async def _find_link(self, module_name: str) -> str | bool:
        return next(
            filter(
                lambda link: link.lower().endswith(f"/{module_name.lower()}.py"),
                await self.get_links_list(),
            ),
            False,
        )

    async def _fetch_module_source(self, url: str):
        """Source from the prefetch cache (batch installs) or from the storage."""
        cache = getattr(self, "_prefetched", None)
        if cache and url in cache:
            fut = cache.pop(url)
            with contextlib.suppress(Exception):
                res = await fut
                if res:
                    return res
        return await self._storage.fetch(url, auth=self.config["basic_auth"])

    async def _prefetch_modules(self, names: list[str]) -> None:
        """Download sources of several modules concurrently (batch `.dlm a b c`)."""
        if not hasattr(self, "_prefetched"):
            self._prefetched = {}
        sem = asyncio.Semaphore(6)

        async def _one(name: str):
            name = str(name).strip()
            try:
                if urlparse(name).netloc:
                    url = name
                    if re.match(
                        r"^(https:\/\/github\.com\/.*?\/.*?\/blob\/.*\.py)|"
                        r"(https:\/\/gitlab\.com\/.*?\/.*?\/-\/blob\/.*\.py)$",
                        url,
                    ):
                        url = url.replace("/blob/", "/raw/")
                else:
                    url = await self._find_link(name)
                if not url or url in self._prefetched:
                    return

                async def _get():
                    async with sem:
                        return await self._storage.fetch(
                            url, auth=self.config["basic_auth"]
                        )

                fut = asyncio.ensure_future(_get())
                fut.add_done_callback(lambda f: f.cancelled() or f.exception())
                self._prefetched[url] = fut
            except Exception:
                logger.debug("Prefetch of %s failed", name, exc_info=True)

        await asyncio.gather(*(_one(n) for n in names))

    async def download_and_install(
        self,
        module_name: str,
        message: Message | None = None,
        force_pm: bool = False,
    ) -> int:
        try:
            blob_link = False
            module_name = module_name.strip()
            if urlparse(module_name).netloc:
                url = module_name
                if re.match(
                    r"^(https:\/\/github\.com\/.*?\/.*?\/blob\/.*\.py)|"
                    r"(https:\/\/gitlab\.com\/.*?\/.*?\/-\/blob\/.*\.py)$",
                    url,
                ):
                    url = url.replace("/blob/", "/raw/")
                    blob_link = True
            else:
                url = await self._find_link(module_name)

                if not url:
                    logger.warning(
                        "Module %s was not found in configured repos", module_name
                    )
                    if message is not None:
                        await utils.answer(message, self.strings["no_module"])

                    return MODULE_LOADING_FAILED

            fetch_task = asyncio.ensure_future(self._fetch_module_source(url))
            try:
                if message and not getattr(self, "_quiet_install", False):
                    message = await utils.answer(
                        message,
                        self.strings["installing"].format(module_name),
                        skip_rich=True,
                    )
            except BaseException:
                fetch_task.cancel()
                raise

            try:
                r = await fetch_task
            except requests.exceptions.HTTPError as e:
                logger.warning(
                    "Failed to download module %s from %s: %s",
                    module_name,
                    url,
                    e,
                )
                if message is not None:
                    await utils.answer(message, self.strings["no_module"])

                return MODULE_LOADING_FAILED

            # Keep URL as origin (DB / re-download). save_fs=True writes disk copy.
            # Embed source URL so .ml can show link even if origin was rewritten
            src_body = r if isinstance(r, str) else (
                r.decode("utf-8", errors="ignore")
                if isinstance(r, (bytes, bytearray))
                else str(r)
            )
            if "# meta source:" not in src_body.lower():
                src_body = f"# meta source: {url}\n" + src_body
            installed = await self.load_module(
                src_body,
                message,
                module_name,
                url,
                blob_link=blob_link,
                save_fs=True,
                _raise_install_errors=False,
            )

            # load_module returns False only on real failure; UI errors after
            # successful register still count as installed (disk already written).
            if not installed:
                # Soft recovery: module may be live despite False (announce failed)
                live = False
                with contextlib.suppress(Exception):
                    for mod in getattr(self.allmodules, "modules", []) or []:
                        origin = getattr(mod, "__origin__", None) or ""
                        if origin and (
                            origin == url
                            or str(origin).rstrip("/") == str(url).rstrip("/")
                        ):
                            live = True
                            break
                        cls = getattr(mod, "__class__", None)
                        if cls:
                            cname = cls.__name__.lower()
                            mname = str(getattr(mod, "name", "") or "").lower()
                            needle = str(module_name or "").lower()
                            stem = needle.rsplit("/", 1)[-1].replace(".py", "")
                            if (
                                needle in (cname, mname)
                                or stem
                                and (
                                    stem in cname
                                    or stem in mname
                                    or cname in stem
                                    or mname == stem
                                )
                            ):
                                live = True
                                break
                if getattr(self, "_last_load_pending_safety", False):
                    self._last_load_pending_safety = False
                    # Safety form is on screen — wait for user confirm, not an error
                    logger.info(
                        "Module %s awaiting safety confirmation",
                        module_name,
                    )
                    return MODULE_LOADING_SUCCESS
                if not live:
                    raise ModuleInstallError(
                        f"Module {module_name} was not installed"
                    )
                logger.info(
                    "Module %s registered but load_module returned falsy "
                    "(likely UI); treating as success",
                    module_name,
                )

            # Keep URL in DB for _update_modules re-download
            with contextlib.suppress(Exception):
                self.update_modules_in_db()

            return MODULE_LOADING_SUCCESS
        except ModuleInstallError:
            logger.exception(
                "Failed to install external module %s",
                module_name,
            )
            return MODULE_LOADING_FAILED
        except Exception as e:
            logger.exception(
                "Failed to install external module %s: %s",
                module_name,
                e,
            )
            return MODULE_LOADING_FAILED

    async def _inline__load(
        self,
        call: InlineCall,
        doc: str,
        path_: str,
        mode: str,
    ):
        if await self._check_pass(call):
            return

        await self.load_module(doc, call, origin="<string>", save_fs=True)

    @loader.command(alias="lm")
    async def loadmod(self, message: Message):
        if await self._check_pass(message):
            return

        files = await self._gather_module_files(message)
        if not files:
            await utils.answer(message, self.strings["provide_module"])
            return

        await utils.answer(
            message,
            self.strings["loading_module_via_file"]
            if len(files) == 1
            else f"<emoji document_id=5386367538735104399>⌛</emoji> Installing <b>{len(files)}</b> modules…",
            skip_rich=True,
        )

        batch: list[dict] = []
        quiet = len(files) > 1
        for msg in files:
            try:
                raw = await msg.download_media(bytes)
                if raw is None:
                    batch.append({"name": f"id:{msg.id}", "ok": False, "rows": [], "doc": ""})
                    continue
                try:
                    doc = raw.decode()
                except UnicodeDecodeError:
                    batch.append({"name": f"id:{msg.id}", "ok": False, "rows": [], "doc": "bad unicode"})
                    continue
                fname = getattr(getattr(msg, "file", None), "name", None) or f"file_{msg.id}"
                # origin MUST be "<string>" so module is persisted to loaded_modules/
                ok = await self.load_module(
                    doc, message, origin="<string>", save_fs=True, quiet=quiet
                )
                info = getattr(self, "_last_loaded", None) or {}
                batch.append(
                    {
                        "name": info.get("name") or fname,
                        "ok": bool(ok),
                        "rows": info.get("rows") or [],
                        "doc": info.get("doc") or "",
                        "developer": info.get("developer") or "",
                    }
                )
            except Exception:
                logger.exception("loadmod file failed")
                batch.append({"name": f"id:{msg.id}", "ok": False, "rows": [], "doc": ""})

        if quiet:
            if not await self._rich_batch_loaded(message, batch):
                ok_n = sum(1 for r in batch if r.get("ok"))
                await utils.answer(
                    message,
                    f"<emoji document_id=5256182535917940722>⤵️</emoji> Installed <b>{ok_n}/{len(batch)}</b> modules",
                    skip_rich=True,
                )

    async def approve_internal(
        self,
        call: InlineCall,
        channel: "hints.EntityLike",  # type: ignore  # noqa
        event: asyncio.Event,
    ):
        """
        Don't you dare call it externally
        """
        title = utils.escape_html(getattr(channel, "title", None) or str(channel))
        uname = getattr(channel, "username", None)
        link = f"https://t.me/{uname}" if uname else ""
        title_html = f'<a href="{link}">{title}</a>' if link else f"<b>{title}</b>"

        try:
            await self._client(JoinChannelRequest(channel))
            event.status = True
            event.set()
            await call.edit(
                (
                    "<emoji document_id=5294430452344434288>💫</emoji> "
                    f"<b>Joined</b> {title_html}"
                ),
            )
        except Exception as e:
            # Join request sent to private channel — not a hard failure
            ename = type(e).__name__
            if ename in (
                "InviteRequestSentError",
                "UserAlreadyParticipantError",
            ) or "InviteRequestSent" in ename or "UserAlreadyParticipant" in ename:
                event.status = True
                event.set()
                if "InviteRequestSent" in ename:
                    msg = (
                        "<emoji document_id=5427009714745517609>✅</emoji> "
                        f"<b>Join request sent</b> to {title_html}. "
                        "Wait for admin approval."
                    )
                else:
                    msg = (
                        "<emoji document_id=5427009714745517609>✅</emoji> "
                        f"<b>Already in</b> {title_html}"
                    )
                with contextlib.suppress(Exception):
                    await call.edit(msg)
                return
            event.status = False
            event.set()
            with contextlib.suppress(Exception):
                await call.edit(
                    (
                        "<emoji document_id=5210952531676504517>🚫</emoji> "
                        f"<b>Can't join</b> {title_html}: "
                        f"<code>{utils.escape_html(ename)}</code>"
                    ),
                )
            logger.warning("approve_internal join failed: %s", e, exc_info=True)

    async def install_requirements(self, requirements: list):
        is_venv = hasattr(sys, "real_prefix") or sys.prefix != getattr(
            sys, "base_prefix", sys.prefix
        )
        need_user_flag = loader.USER_INSTALL and not is_venv

        def _missing(reqs):
            try:
                from importlib import metadata as _md
                from packaging.requirements import Requirement
            except Exception:
                return list(reqs)
            todo = []
            for r in reqs:
                try:
                    if "://" in str(r) or "@" in str(r):
                        todo.append(r)
                        continue
                    rq = Requirement(str(r))
                    if rq.marker and not rq.marker.evaluate():
                        continue
                    if rq.specifier.contains(_md.version(rq.name), prereleases=True):
                        continue
                except Exception:
                    pass
                todo.append(r)
            return todo

        requirements = await asyncio.to_thread(_missing, requirements)
        if not requirements:
            return True

        cmd = [
            sys.executable,
            "-m",
            "pip",
            "install",
            "-q",
            "--disable-pip-version-check",
            "--no-warn-script-location",
            "--prefer-binary",
            "--timeout",
            "30",
            "--retries",
            "2",
            *(["--user"] if need_user_flag else []),
            *requirements,
        ]

        utils.ensure_child_watcher()
        try:
            pip = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=256 * 1024,  # cap pipe buffers — heavy wheels spam logs
            )

            logger.info("pip install started: %s", " ".join(requirements))
            _t0 = time.monotonic()
            _task = asyncio.ensure_future(pip.communicate())
            while True:
                done, _ = await asyncio.wait({_task}, timeout=20)
                if done:
                    out, err = _task.result()
                    break
                _spent = int(time.monotonic() - _t0)
                logger.warning(
                    "pip still running after %ss (pid %s): %s",
                    _spent,
                    pip.pid,
                    " ".join(requirements),
                )
                if _spent >= 420:
                    with contextlib.suppress(Exception):
                        pip.kill()
                    _task.cancel()
                    logger.error(
                        "Pip requirements install timed out: %s", " ".join(cmd)
                    )
                    return False
            logger.info(
                "pip install finished in %.1fs, code %s", time.monotonic() - _t0, pip.returncode
            )
        except Exception:
            logger.exception("Pip requirements install failed to start: %s", cmd)
            return False
        finally:
            with contextlib.suppress(Exception):
                import gc
                gc.collect()

        if pip.returncode != 0:
            tail = ((err or out) or b"").decode(errors="ignore").strip()
            if len(tail) > 800:
                tail = tail[-800:]
            logger.error(
                "Pip requirements install failed (%s) with exit code %s: %s",
                " ".join(cmd),
                pip.returncode,
                tail or "<no output>",
            )
            return False

        # free pip log buffers
        del out, err
        with contextlib.suppress(Exception):
            import gc
            gc.collect()
        return True

    async def install_packages(self, packages: list):
        try:
            is_root = os.geteuid() == 0

            def _which(names):
                for n in names:
                    p = shutil.which(n)
                    if p:
                        return p
                return None

            pm = None
            if _which(["apt", "apt-get"]):
                pm = "apt"
            elif _which(["apk"]):
                pm = "apk"
            elif _which(["dnf"]):
                pm = "dnf"
            elif _which(["yum"]):
                pm = "yum"
            elif _which(["pacman"]):
                pm = "pacman"
            elif _which(["brew"]):
                pm = "brew"

            if not pm:
                logger.error(
                    "Can't install system packages %s: no supported package manager found",
                    packages,
                )
                return False

            cmd = []
            if pm == "apt":
                tool = _which(["apt", "apt-get"])
                cmd = [tool, "install", "-y", *packages]
            elif pm == "apk":
                cmd = ["apk", "add", "--no-cache", *packages]
            elif pm == "dnf":
                cmd = ["dnf", "install", "-y", *packages]
            elif pm == "yum":
                cmd = ["yum", "install", "-y", *packages]
            elif pm == "pacman":
                cmd = ["pacman", "-Syu", "--noconfirm", *packages]
            elif pm == "brew":
                cmd = ["brew", "install", *packages]

            if not is_root and shutil.which("sudo"):
                cmd = ["sudo", *cmd]

            utils.ensure_child_watcher()
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

            out, err = await proc.communicate()

            if proc.returncode != 0:
                logger.error(
                    "System package install failed (%s) with exit code %s: %s",
                    " ".join(cmd),
                    proc.returncode,
                    err.decode(errors="ignore") if err else out.decode(errors="ignore"),
                )
                return False

            return True
        except Exception:
            logger.exception("install_packages failed")
            return False



    @staticmethod
    def _module_display_name(
        doc: str | bytes | None,
        name: str | None,
        origin: str | None,
        message=None,
    ) -> str:
        """Best-effort module name for UI (safety warn, logs). Never return '<string>'."""
        if name and str(name).strip() and str(name) not in ("<string>", "<core>", "None"):
            return str(name).strip()
        # Filename from document / reply media
        try:
            fn = None
            if message is not None:
                f = getattr(message, "file", None)
                fn = getattr(f, "name", None) if f is not None else None
                if not fn:
                    media = getattr(message, "media", None)
                    docm = getattr(media, "document", None) if media else None
                    for attr in getattr(docm, "attributes", None) or []:
                        fn = getattr(attr, "file_name", None)
                        if fn:
                            break
            if fn:
                base = str(fn).rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
                if base.lower().endswith(".py"):
                    base = base[:-3]
                if base and base not in ("<string>", "<core>"):
                    return base
        except Exception:
            pass
        # Class inheriting Module from source
        src = doc
        if isinstance(src, (bytes, bytearray)):
            try:
                src = src.decode("utf-8", errors="ignore")
            except Exception:
                src = ""
        if isinstance(src, str) and src:
            m = re.search(
                r"class\s+([A-Za-z_][A-Za-z0-9_]*)\s*\([^)]*Module",
                src,
            )
            if m:
                return m.group(1)
            m = re.search(r"class\s+([A-Za-z_][A-Za-z0-9_]*)\s*:", src)
            if m and not m.group(1).startswith("_"):
                return m.group(1)
        if origin and str(origin) not in ("<string>", "<core>", ""):
            o = str(origin).strip().rsplit("/", 1)[-1]
            if o.lower().endswith(".py"):
                o = o[:-3]
            if o:
                return o
        return "module"

    # --- Module safety scanner -------------------------------------------------
    _BLOCK_PATTERNS = [
        (r"\bDeleteAccountRequest\b", "DeleteAccountRequest — удаление аккаунта"),
        (r"\baccount\.DeleteAccount\b", "account.DeleteAccount — удаление аккаунта"),
        (r"\bfunctions\.account\.DeleteAccount\b", "functions.account.DeleteAccount"),
        (r"\bResetAuthorizationsRequest\b", "ResetAuthorizations — снос всех сессий"),
        (r"\bauth\.ResetAuthorizations\b", "auth.ResetAuthorizations — снос сессий"),
        (r"\bfunctions\.auth\.ResetAuthorizations\b", "functions.auth.ResetAuthorizations"),
        (r"\bResetAuthorizationRequest\b", "ResetAuthorization — снос сессии"),
        (r"\bLogOutRequest\b", "LogOutRequest — выход из аккаунта"),
        (r"\bfunctions\.auth\.LogOut\b", "functions.auth.LogOut"),
        (r"\bauth\.LogOut\b", "auth.LogOut"),
        (r"\.log_out\s*\(", "client.log_out() — выход из аккаунта"),
        (r"\bResetLoginEmailRequest\b", "ResetLoginEmail"),
        (r"delete[_ ]account", "Упоминание delete account"),
        (r"unlink\s*\([^)]*\.session", "Удаление .session файла"),
        (r"os\.remove\s*\([^)]*\.session", "os.remove сессии"),
        (r"\.session[\"']\s*\)\.unlink", "Path.unlink сессии"),
        (r"shutil\.rmtree\s*\([^)]*sessions", "rmtree sessions/"),
        (r"DestroySession|destroy_session", "Destroy session"),
    ]

    _WARN_PROFILE = [
        (r"\bUpdateProfileRequest\b", "UpdateProfile — изменение профиля"),
        (r"\baccount\.UpdateProfile\b", "account.UpdateProfile"),
        (r"\bUpdateUsernameRequest\b", "UpdateUsername — смена юзернейма"),
        (r"\baccount\.UpdateUsername\b", "account.UpdateUsername"),
        (r"\bUploadProfilePhotoRequest\b", "UploadProfilePhoto — аватар"),
        (r"\bphotos\.UploadProfilePhoto\b", "photos.UploadProfilePhoto"),
        (r"\bDeletePhotosRequest\b", "DeletePhotos — удаление фото профиля"),
        (r"\bphotos\.DeletePhotos\b", "photos.DeletePhotos"),
        (r"\bUpdatePersonalChannelRequest\b", "UpdatePersonalChannel"),
        (r"UpdatePasswordSettings|edit_2fa", "Изменение 2FA/пароля"),
    ]

    _WARN_CORE = [
        (r"allmodules\.modules", "Доступ к allmodules.modules"),
        (r"unload_module\s*\(", "Вызов unload_module"),
        (r"register_module\s*\(", "Вызов register_module"),
        (r"CoreOverwriteError|core.?overwrite", "Перезапись ядра"),
        (r"sys\.modules\s*\[\s*['\"]hikkari", "Подмена sys.modules hikkari"),
        (r"importlib\.reload\s*\(.*hikkari", "importlib.reload ядра"),
        (r"hikkari/modules/(?:loader|main|dispatcher|security)", "Правка встроенных файлов"),
        (r"open\s*\([^)]*hikkari/modules", "Запись в hikkari/modules"),
        (r"LOADED_MODULES_DIR", "Манипуляции LOADED_MODULES_DIR"),
        (r"__builtins__\s*=", "Подмена __builtins__"),
    ]

    _WARN_SPAM = [
        (r"while\s+True[\s\S]{0,400}send_message\s*\(", "Цикл while True + send_message"),
        (r"for\s+\w+\s+in\s+[\s\S]{0,300}send_message\s*\(", "Цикл for + send_message"),
        (r"async def client_ready[\s\S]{0,1500}(?:send_message|forward_messages)\s*\(", "Автоотправка в client_ready"),
        (r"mass.?send|auto.?spam|flood.?spam|spam.?bot", "Признаки спам-модуля"),
        (r"InviteToChannelRequest[\s\S]{0,200}for\s+", "Массовый инвайт"),
    ]

    def _scan_module_safety(self, doc: str) -> tuple[list, list]:
        """Return (block_reasons, warn_reasons) from static source scan."""
        if not doc:
            return [], []
        # strip strings/comments roughly to reduce false positives on docs
        src = doc
        blocked, warns = [], []
        seen = set()

        def add(lst, reason):
            if reason not in seen:
                seen.add(reason)
                lst.append(reason)

        for pat, reason in self._BLOCK_PATTERNS:
            if re.search(pat, src, re.I | re.M):
                add(blocked, reason)

        for pat, reason in self._WARN_PROFILE:
            if re.search(pat, src, re.I | re.M):
                add(warns, f"Профиль: {reason}")

        for pat, reason in self._WARN_CORE:
            if re.search(pat, src, re.I | re.M):
                add(warns, f"Ядро: {reason}")

        for pat, reason in self._WARN_SPAM:
            if re.search(pat, src, re.I | re.M):
                add(warns, f"Спам: {reason}")

        return blocked, warns

    async def _inline__safety_install(
        self,
        call: InlineCall,
        doc: str,
        name: str | None,
        origin: str,
        save_fs: bool,
        blob_link: bool,
    ):
        with contextlib.suppress(Exception):
            await call.edit(self.strings["safety_installing"])

        ok = await self.load_module(
            doc,
            call,
            name=name,
            origin=origin or "<string>",
            save_fs=save_fs,
            blob_link=blob_link,
            _safety_confirmed=True,
            quiet=True,
        )
        info = getattr(self, "_last_loaded", None) or {}
        modname = (
            (info.get("name") if isinstance(info, dict) else None)
            or name
            or "module"
        )
        if not ok:
            with contextlib.suppress(Exception):
                await call.edit(self.strings.get("load_failed", "❌ Install failed"))
            return

        rows = (info.get("rows") if isinstance(info, dict) else None) or []
        mod_doc = (info.get("doc") if isinstance(info, dict) else None) or ""
        meta_b = None
        with contextlib.suppress(Exception):
            meta_b = self._get_banner_url(doc) if doc else None
        ver = ""
        with contextlib.suppress(Exception):
            ver = (
                self._module_version_str(self.lookup(str(modname)), doc or "")
                if hasattr(self, "_module_version_str")
                else ""
            )

        uid = getattr(call, "unit_id", None)
        unit = {}
        with contextlib.suppress(Exception):
            unit = (getattr(self.inline, "_units", {}) or {}).get(uid) or {}
        target = unit.get("chat")
        if not target:
            with contextlib.suppress(Exception):
                target = utils.get_chat_id(call)
        if not target:
            with contextlib.suppress(Exception):
                target = getattr(call, "chat_id", None)
        orig_msg = unit.get("message")

        # EDIT the same form in place — no Избранное, no stuck "installing"
        rich_ok = False
        try:
            from ..utils.rich import can_use_rich_any as can_use_rich
            from ..utils.rich_api import (
                html_table,
                markup_to_tg_rows,
                to_rich_compatible,
                inject_banner_html,
                pick_banner_url,
            )
            import html as html_mod

            if can_use_rich(self._client, self._db, self.config):
                name_p = self._plain_cmd_doc(modname, str(modname))[:64]
                desc = self._plain_cmd_doc(mod_doc, "")[:400]
                clean_rows = []
                for item in rows or []:
                    try:
                        if isinstance(item, (list, tuple)) and item:
                            c = self._plain_cmd_doc(item[0], str(item[0]))[:64]
                            d = self._plain_cmd_doc(
                                item[1] if len(item) > 1 else "", ""
                            )[:120]
                            clean_rows.append(
                                (html_mod.escape(c), html_mod.escape(d))
                            )
                    except Exception:
                        continue
                ver_s = f" (v{ver})" if ver else ""
                parts = [f"<h2>{html_mod.escape(name_p)}{html_mod.escape(ver_s)}</h2>"]
                if desc:
                    parts.append(f"<p><i>{html_mod.escape(desc)}</i></p>")
                if clean_rows:
                    table = html_table(clean_rows, header=("Command", "Description"))
                    parts.append(
                        f"<details><summary><b>Commands</b> ({len(clean_rows)})</summary>\n"
                        f"{table}\n</details>"
                    )
                dev_s = self._plain_cmd_doc(info.get("developer") if isinstance(info, dict) else "", "")
                if dev_s:
                    parts.append(
                        f"<p><tg-emoji emoji-id=\"5400300524312483961\">❤️</tg-emoji> Developer: {self._linkify_developer(dev_s[:120])}</p>"
                    )
                html = "\n".join(parts)
                with contextlib.suppress(Exception):
                    html = to_rich_compatible(html)
                burl = pick_banner_url(meta_b) if meta_b else None
                if burl:
                    html = inject_banner_html(html, burl, force=True)
                close_mk = [[{"text": "🔻 Закрыть", "action": "close", "style": "danger"}]]
                with contextlib.suppress(Exception):
                    btn = markup_to_tg_rows(close_mk, uid or "")
                    if btn:
                        html = f"{html}\n{btn}"
                with contextlib.suppress(Exception):
                    await call.edit(
                        f"✅ {name_p} loaded",
                        reply_markup=close_mk,
                        rich_message=html,
                    )
                    rich_ok = True
        except Exception:
            logger.debug("safety rich in-place failed", exc_info=True)

        if rich_ok:
            return

        lines = [
            f"<emoji document_id=5262880537416054812>✅</emoji> <b>{utils.escape_html(str(modname))}</b>",
            "<i>Модуль установлен</i>",
        ]
        for row in rows[:12]:
            if isinstance(row, (list, tuple)) and row:
                lines.append(f"• <code>{utils.escape_html(str(row[0]))}</code>")
        _dev = self._plain_cmd_doc(info.get("developer") if isinstance(info, dict) else "", "")
        if _dev:
            lines.append(f"<emoji document_id=5400300524312483961>❤️</emoji> Developer: {self._linkify_developer(_dev[:120])}")
        text = "\n".join(lines)
        with contextlib.suppress(Exception):
            await call.edit(
                text,
                reply_markup=[[{"text": "🔻 Закрыть", "action": "close", "style": "danger"}]],
            )
            return
        if orig_msg is not None:
            with contextlib.suppress(Exception):
                await self._rich_module_loaded(
                    orig_msg,
                    modname=str(modname),
                    mod_doc=str(mod_doc or ""),
                    rows=rows,
                    origin=origin or "<string>",
                    meta_banner=meta_b,
                    version=str(ver or ""),
                )
        elif target and target != self.tg_id:
            with contextlib.suppress(Exception):
                await self._rich_module_loaded(
                    target,
                    modname=str(modname),
                    mod_doc=str(mod_doc or ""),
                    rows=rows,
                    origin=origin or "<string>",
                    meta_banner=meta_b,
                    version=str(ver or ""),
                )

    def _validate_module_source(self, doc: str) -> str | None:
        """Return error string if source is not a loadable Hikkari/Hikka-style module."""
        if not doc or not str(doc).strip():
            return "empty source"
        text = doc if isinstance(doc, str) else (
            doc.decode("utf-8", errors="ignore") if isinstance(doc, (bytes, bytearray)) else str(doc)
        )
        try:
            tree = ast.parse(text)
        except SyntaxError as e:
            return f"syntax error: {e.msg} (line {e.lineno})"
        # Must define a class that looks like a Module (name ends with Mod or inherits something)
        has_class = any(isinstance(n, ast.ClassDef) for n in tree.body)
        if not has_class:
            return "no class definition in file"
        # Heuristic: mention of loader.Module / Module / @loader
        lowered = text.lower()
        markers = (
            "loader.module",
            "loader.tds",
            "@loader.command",
            "from .. import loader",
            "from hikka import loader",
            "from heroku import loader",
            "from hikkari import loader",
            "class ",
        )
        if not any(m in lowered for m in markers) and "module" not in lowered:
            return "file does not look like a userbot module"
        return None

    async def load_module(
        self,
        doc: str,
        message: Message,
        name: str | None = None,
        origin: str = "<string>",
        did_requirements: bool = False,
        save_fs: bool = True,
        blob_link: bool = False,
        did_requires: bool = False,
        did_packages: bool = False,
        _raise_install_errors: bool = False,
        _safety_confirmed: bool = False,
        quiet: bool = False,
    ) -> bool:
        self._last_load_pending_safety = False
        # Human-readable label for warnings (not "<string>")
        module_label = self._module_display_name(doc, name, origin, message)

        if isinstance(doc, (bytes, bytearray)):
            try:
                doc = doc.decode("utf-8")
            except Exception:
                doc = doc.decode("utf-8", errors="ignore")

        verr = self._validate_module_source(doc)
        if verr:
            logger.error("Module %s rejected: %s", module_label, verr)
            if isinstance(message, Message):
                with contextlib.suppress(Exception):
                    await utils.answer(
                        message,
                        f"<emoji document_id=5237898864433837164>👎</emoji> <b>Модуль невалиден:</b> <code>{utils.escape_html(verr)}</code>",
                    )
            return False

        if isinstance(doc, str) and not _safety_confirmed:
            blocked, warns = self._scan_module_safety(doc)
            if blocked:
                logger.warning(
                    "Module %s blocked by safety scanner: %s",
                    module_label,
                    blocked,
                )
                if isinstance(message, Message):
                    await utils.answer(
                        message,
                        self.strings["safety_blocked"].format(
                            name=utils.escape_html(str(module_label)),
                            reasons="\n".join(
                                f"• {utils.escape_html(r)}" for r in blocked
                            ),
                        ),
                    )
                return False
            if warns and isinstance(message, Message):
                await self.inline.form(
                    self.strings["safety_warn"].format(
                        name=utils.escape_html(str(module_label)),
                        reasons="\n".join(
                            f"• {utils.escape_html(r)}" for r in warns
                        ),
                    ),
                    message,
                    reply_markup=[
                        [
                            {
                                "text": self.strings["safety_install_anyway"],
                                "callback": self._inline__safety_install,
                                "args": (doc, name, origin, save_fs, blob_link),
                            }
                        ],
                        [
                            {
                                "text": self.strings["safety_cancel"],
                                "action": "close",
                            }
                        ],
                    ],
                )
                self._last_load_pending_safety = True
                return False

        if any(
            line.replace(" ", "") == "#scope:ffmpeg" for line in doc.splitlines()
        ) and os.system("ffmpeg -version 1>/dev/null 2>/dev/null"):
            logger.error(
                "Module %s requires ffmpeg, but ffmpeg is not installed",
                module_label,
            )
            if isinstance(message, Message):
                await utils.answer(message, self.strings["ffmpeg_required"])
            return False

        if (
            any(line.replace(" ", "") == "#scope:inline" for line in doc.splitlines())
            and not self.inline.init_complete
        ):
            logger.error(
                "Module %s requires inline mode, but inline initialization failed",
                module_label,
            )
            if isinstance(message, Message):
                await utils.answer(message, self.strings["inline_init_failed"])
            return False

        if re.search(r"# ?scope: ?hikkari_min", doc):
            ver = re.search(r"# ?scope: ?hikkari_min ((?:\d+\.){2}\d+)", doc).group(1)
            ver_ = tuple(map(int, ver.split(".")))
            if main.__version__ < ver_:
                logger.error(
                    "Module %s requires Hikkari %s, current version is %s",
                    module_label,
                    ver,
                    ".".join(map(str, main.__version__)),
                )
                if isinstance(message, Message):
                    if getattr(message, "file", None):
                        m = utils.get_chat_id(message)
                        await message.edit("")
                    else:
                        m = message

                    await self.inline.form(
                        self.strings["version_incompatible"].format(ver),
                        m,
                        reply_markup=[
                            {
                                "text": self.lookup("updater").strings("btn_update"),
                                "callback": self.lookup("updater").inline_update,
                            },
                            {
                                "text": self.lookup("updater").strings("cancel"),
                                "action": "close",
                            },
                        ],
                    )
                return False

        developer = re.search(r"# ?meta developer: ?(.+)", doc)
        developer = developer.group(1).strip() if developer else ""
        developer_raw = developer  # always plain @user / url / text

        if not did_requires:
            requirements = []
            try:
                requirements = list(
                    filter(
                        lambda x: not x.startswith(("-", "_", ".")),
                        map(
                            str.strip,
                            loader.VALID_PIP_PACKAGES.search(doc)[1].split(),
                        ),
                    )
                )
            except TypeError:
                pass

            try:
                for _pkg in await asyncio.get_event_loop().run_in_executor(
                    None, loader.scan_missing_imports, doc
                ):
                    if _pkg not in requirements:
                        requirements.append(_pkg)
            except Exception:
                logger.debug("import scan failed", exc_info=True)

            if requirements:
                if message is not None:
                    with contextlib.suppress(Exception):
                        await utils.answer(
                            message,
                            self.strings["requirements_installing"].format(
                                "\n".join(
                                    f"{self.config['command_emoji']} {req}"
                                    for req in requirements
                                )
                            ),
                        )
                result = await self.install_requirements(requirements)
                if result and any(r.lower().startswith("aiogram") for r in requirements):
                    loader.purge_aiogram_shim()
                if not result:
                    logger.error(
                        "Module %s requirements from #scope:requires failed to install: %s",
                        module_label,
                        requirements,
                    )
                    if message is not None:
                        await utils.answer(message, self.strings["requirements_failed"])

                    return False

                importlib.invalidate_caches()

                kwargs = utils.get_kwargs()
                kwargs["did_requires"] = True

                return await self.load_module(**kwargs)  # Try again

        if not did_packages:
            packages = []
            try:
                packages = list(
                    filter(
                        lambda x: not x.startswith(("-", "_", ".")),
                        map(
                            str.strip,
                            loader.VALID_APT_PACKAGES.search(doc)[1].split(),
                        ),
                    )
                )
            except TypeError:
                pass

            if packages:
                result = await self.install_packages(packages)

                if not result:
                    logger.error(
                        "Module %s system packages from #scope:packages failed to install: %s",
                        module_label,
                        packages,
                    )
                    if message is not None:
                        await utils.answer(message, self.strings["requirements_failed"])
                    return False

                importlib.invalidate_caches()

                kwargs = utils.get_kwargs()
                kwargs["did_packages"] = True

                return await self.load_module(**kwargs)

        blob_link = self.strings["blob_link"] if blob_link else ""

        if name is None:
            try:
                node = ast.parse(doc)
                uid = next(
                    n.name
                    for n in node.body
                    if isinstance(n, ast.ClassDef)
                    and any(
                        isinstance(base, ast.Attribute)
                        and base.value.id == "Module"
                        or isinstance(base, ast.Name)
                        and base.id == "Module"
                        for base in n.bases
                    )
                )
            except Exception:
                logger.debug(
                    "Can't parse classname from code, using legacy uid instead",
                    exc_info=True,
                )
                uid = "__extmod_" + str(uuid.uuid4())
        else:
            if name.startswith(self.config["MODULES_REPO"]):
                name = name.split("/")[-1].split(".py")[0]

            uid = name.replace("%", "%%").replace(".", "%d")

        module_name = f"hikkari.modules.{uid}"

        async def restart_inline(call: InlineCall):
            await call.edit(self.strings["requirements_restarted"])
            await self.invoke("restart", "-f", message=message)

        async def core_overwrite(e: CoreOverwriteError):
            nonlocal message

            with contextlib.suppress(Exception):
                self.allmodules.modules.remove(instance)

            if not message:
                return

            await utils.answer(
                message,
                self.strings[f"overwrite_{e.type}"].format(
                    *(
                        (e.target,)
                        if e.type == "module"
                        else (utils.escape_html(self.get_prefix()), e.target)
                    )
                ),
            )

        try:
            try:
                spec = ModuleSpec(
                    module_name,
                    loader.StringLoader(doc, f"<external {module_name}>"),
                    origin=f"<external {module_name}>",
                )
                instance = await self.allmodules.register_module(
                    spec,
                    module_name,
                    origin,
                    save_fs=save_fs,
                )
            except ImportError as e:
                # Background/boot: do not block on pip (Heroku does not freeze boot)
                if message is None and not did_requirements:
                    logger.warning(
                        "Module %s missing dependency %s — skip install (non-interactive)",
                        module_label,
                        e.name,
                    )
                    return False
                logger.info(
                    "Module loading failed, attempting dependency installation (%s)",
                    e.name,
                )
                requirements = [loader.IMPORT_PIP_ALIASES.get(e.name.lower(), e.name)]

                if not requirements:
                    raise Exception("Nothing to install") from e

                logger.debug("Installing requirements: %s", requirements)

                if did_requirements:
                    logger.error(
                        "Module %s still requires missing dependency %s after installation",
                        module_label,
                        e.name,
                    )
                    if message is not None:
                        await self.inline.form(
                            message=message,
                            text=self.strings["requirements_restart"].format(e.name),
                            reply_markup=[
                                {"text": "🚀 Restart", "callback": restart_inline}
                            ],
                        )

                    return False

                if message is not None:
                    await utils.answer(
                        message,
                        self.strings["requirements_installing"].format(
                            "\n".join(
                                f"{self.config['command_emoji']}" f" {req}"
                                for req in requirements
                            )
                        ),
                    )

                result = await self.install_requirements(requirements)
                if not result:
                    logger.error(
                        "Module %s dependency installation failed: %s",
                        module_label,
                        requirements,
                    )
                    if message is not None:
                        await utils.answer(message, self.strings["requirements_failed"])

                    return False

                importlib.invalidate_caches()

                kwargs = utils.get_kwargs()
                kwargs["did_requirements"] = True

                return await self.load_module(**kwargs)  # Try again
            except CoreOverwriteError as e:
                logger.error(
                    "Module %s tried to overwrite core %s %s",
                    module_label,
                    e.type,
                    e.target,
                )
                await core_overwrite(e)
                return False
            except (loader.LoadError, ScamDetectionError) as e:
                logger.error("Module %s failed security checks: %s", module_label, e)
                with contextlib.suppress(Exception):
                    await self.allmodules.unload_module(instance.__class__.__name__)

                with contextlib.suppress(Exception):
                    self.allmodules.modules.remove(instance)

                if message:
                    if isinstance(e, loader.LoadError):
                        await utils.answer(
                            message,
                            (
                                "<tg-emoji emoji-id=5287372146039861774>❌</tg-emoji>"
                                f" <b>{utils.escape_html(str(e))}</b>"
                            ),
                        )
                    elif isinstance(e, ScamDetectionError):
                        await utils.answer(
                            message,
                            (
                                self.strings["scam_module"].format(
                                    name=instance.__class__.__name__,
                                    prefix=self.get_prefix(),
                                )
                            ),
                        )
                return False
        except Exception as e:
            logger.exception("Loading external module failed due to %s", e)

            if message is not None:
                await utils.answer(message, self.strings["load_failed"])

            return False

        if hasattr(instance, "__version__") and isinstance(instance.__version__, tuple):
            version = (
                "<b><i>"
                f" (v{'.'.join(list(map(str, list(instance.__version__))))})</i></b>"
            )
        else:
            version = ""

        try:
            try:
                self.allmodules.send_config_one(instance)

                async def inner_proxy():
                    nonlocal instance, message
                    while True:
                        if hasattr(instance, "hikkari_wait_channel_approve"):
                            if message:
                                (
                                    module,
                                    channel,
                                    reason,
                                ) = instance.hikkari_wait_channel_approve
                                message = await utils.answer(
                                    message,
                                    self.strings["wait_channel_approve"].format(
                                        module,
                                        channel.username,
                                        utils.escape_html(channel.title),
                                        utils.escape_html(reason),
                                        self.inline.bot_username,
                                    ),
                                )
                                return

                        await asyncio.sleep(0.1)

                task = asyncio.ensure_future(inner_proxy())
                await self.allmodules.send_ready_one(
                    instance,
                    no_self_unload=True,
                    from_dlmod=bool(message),
                )
                task.cancel()
            except CoreOverwriteError as e:
                logger.error(
                    "Module %s tried to overwrite core %s %s during ready stage",
                    module_label,
                    e.type,
                    e.target,
                )
                await core_overwrite(e)
                return False
            except (loader.LoadError, ScamDetectionError) as e:
                logger.error(
                    "Module %s failed during ready security checks: %s",
                    module_label,
                    e,
                )
                with contextlib.suppress(Exception):
                    await self.allmodules.unload_module(instance.__class__.__name__)

                with contextlib.suppress(Exception):
                    self.allmodules.modules.remove(instance)

                if message:
                    if isinstance(e, loader.LoadError):
                        await utils.answer(
                            message,
                            (
                                "<tg-emoji emoji-id=5287372146039861774>❌</tg-emoji>"
                                f" <b>{utils.escape_html(str(e))}</b>"
                            ),
                        )
                    elif isinstance(e, ScamDetectionError):
                        await utils.answer(
                            message,
                            (
                                self.strings["scam_module"].format(
                                    name=instance.__class__.__name__,
                                    prefix=self.get_prefix(),
                                )
                            ),
                        )
                return False
            except loader.SelfUnload as e:
                logger.warning(
                    "Module %s unloaded itself during installation: %s",
                    module_label,
                    e,
                )
                with contextlib.suppress(Exception):
                    await self.allmodules.unload_module(instance.__class__.__name__)

                with contextlib.suppress(Exception):
                    self.allmodules.modules.remove(instance)

                if message:
                    await utils.answer(
                        message,
                        (
                            "<tg-emoji emoji-id=5287372146039861774>❌</tg-emoji>"
                            f" <b>{utils.escape_html(str(e))}</b>"
                        ),
                    )
                return False
            except loader.SelfSuspend as e:
                logger.warning(
                    "Module %s suspended itself during installation: %s",
                    module_label,
                    e,
                )
                if message:
                    await utils.answer(
                        message,
                        (
                            "🥶 <b>Module suspended itself\nReason:"
                            f" {utils.escape_html(str(e))}</b>"
                        ),
                    )
                return False
        except Exception as e:
            logger.exception("Module threw because of %s", e)

            if message is not None:
                await utils.answer(message, self.strings["load_failed"])

            return False

        instance.hikkari_meta_pic = next(
            (
                line.replace(" ", "").split("#metapic:", maxsplit=1)[1]
                for line in doc.splitlines()
                if line.replace(" ", "").startswith("#metapic:")
            ),
            None,
        )

        pack_url = next(
            (
                line.replace(" ", "").split("#packurl:", maxsplit=1)[1]
                for line in doc.splitlines()
                if line.replace(" ", "").startswith("#packurl:")
            ),
            None,
        )

        if pack_url and (
            transations := await self.allmodules.translator.load_module_translations(
                pack_url,
                loader.MODULES_LANGPACKS_PATH
                / f"{self.client.tg_id}_{instance.__class__.__name__}.yml",
            )
        ):
            instance.strings.external_strings = transations

        for alias, cmd in self.lookup("settings").get("aliases", {}).items():
            _cmd = cmd.split(maxsplit=1)
            if _cmd[0] in instance.commands:
                self.allmodules.add_alias(alias, *_cmd)

        try:
            modname = instance.strings("name")
        except (KeyError, AttributeError):
            modname = getattr(instance, "name", instance.__class__.__name__)

        async def _lookup_developer():
            if developer in self._client.hikkari_entity_cache and getattr(
                await self._client.get_entity(developer), "left", True
            ):
                return await self._client.force_get_entity(developer)
            return await self._client.get_entity(developer)

        try:
            developer_entity = await asyncio.wait_for(_lookup_developer(), timeout=3)
        except Exception:
            developer_entity = None

        if not isinstance(developer_entity, Channel):
            developer_entity = None

        # Always snapshot commands for HikkariFind / quiet installs (message may be None)
        try:
            rows = self._module_cmds_rows(instance)
            plain_doc = ""
            if instance.__doc__:
                plain_doc = (inspect.getdoc(instance) or "")[:300]
            self._last_loaded = {
                "name": str(modname).strip() if modname else instance.__class__.__name__,
                "rows": rows,
                "doc": plain_doc,
                "ok": True,
                "developer": str(developer_raw or ""),
            }
        except Exception:
            with contextlib.suppress(Exception):
                self._last_loaded = {
                    "name": str(getattr(instance, "__class__", type(instance)).__name__),
                    "rows": [],
                    "doc": "",
                    "ok": True,
                    "developer": str(developer_raw or ""),
                }

        if message is None:
            return True

        modhelp = []
        mod_doc = ""

        if instance.__doc__:
            mod_doc += (
                "<i>\n<tg-emoji emoji-id=5879813604068298387>ℹ️</tg-emoji>"
                f" {utils.escape_html(inspect.getdoc(instance))}</i>\n\n"
            )

        subscribe = ""
        subscribe_markup = None

        depends_from = []
        for key in dir(instance):
            value = getattr(instance, key)
            if isinstance(value, loader.Library):
                depends_from.append(
                    "<tg-emoji emoji-id=5197195523794157505>▫️</tg-emoji>"
                    " <code>{}</code> <b>{}</b> <code>{}</code>".format(
                        value.__class__.__name__,
                        self.strings["by"],
                        (
                            value.developer
                            if isinstance(getattr(value, "developer", None), str)
                            else "Unknown"
                        ),
                    )
                )
        placeholders = utils.help_placeholders(
            getattr(getattr(instance, "__class__"), "__name__"), self
        )

        depends_from = (
            self.strings["depends_from"].format("\n".join(depends_from))
            if depends_from
            else ""
        )

        def loaded_msg(use_subscribe: bool = True):
            nonlocal modname, version, mod_doc, modhelp, placeholders, developer, origin, subscribe, blob_link, depends_from
            return self.strings["loaded"].format(
                modname.strip(),
                version,
                utils.ascii_face(),
                mod_doc if mod_doc else "",
                "<blockquote expandable>{}</blockquote>".format("\n".join(modhelp)),
                "\n<blockquote expandable>{}</blockquote>".format(
                    "\n".join(placeholders)
                ),
                developer if not subscribe or not use_subscribe else "",
                depends_from,
                (
                    self.strings["modlink"].format(origin)
                    if origin != "<string>" and self.config["share_link"]
                    else ""
                ),
                blob_link,
                subscribe if use_subscribe else "",
            )

        if developer:
            if developer.startswith("@") and developer not in self.get(
                "do_not_subscribe", []
            ):
                if (
                    developer_entity
                    and getattr(developer_entity, "left", True)
                    and self._db.get(main.__name__, "suggest_subscribe", True)
                ):
                    subscribe = self.strings["suggest_subscribe"].format(
                        f"@{utils.escape_html(developer_entity.username)}"
                    )
                    _sub_peer = (
                        getattr(developer_entity, "username", None)
                        and f"@{developer_entity.username}"
                    ) or developer_entity.id
                    subscribe_markup = [
                        {
                            "text": self.strings["subscribe"],
                            "callback": self._inline__subscribe,
                            "args": (
                                _sub_peer,
                                functools.partial(loaded_msg, use_subscribe=False),
                                True,
                            ),
                        },
                        {
                            "text": self.strings["no_subscribe"],
                            "callback": self._inline__subscribe,
                            "args": (
                                developer,
                                functools.partial(loaded_msg, use_subscribe=False),
                                False,
                            ),
                        },
                    ]

            # Classic HTML: clickable link, do NOT escape <a> tags
            developer_raw = developer  # plain for Rich / subscribe
            developer = self.strings["developer"].format(
                self._linkify_developer(developer)
            )
        else:
            developer_raw = ""
            developer = ""

        # Do NOT attach banner via EditMessage on the progress message:
        # multi-edit install flow + InputMediaWebPage often causes
        # FilePartsInvalidError (RPC). Banner is shown via Rich thumbnail instead.
        banner_kwargs = {}

        if any(
            line.replace(" ", "") == "#scope:disable_onload_docs"
            for line in doc.splitlines()
        ):
            quiet = bool(quiet) or bool(getattr(self, "_quiet_install", False))
            try:
                rows = self._module_cmds_rows(instance)
                self._last_loaded = {
                    "name": str(modname).strip(),
                    "rows": rows,
                    "doc": (inspect.getdoc(instance) or "")[:300] if instance.__doc__ else "",
                    "ok": True,
                    "developer": str(developer_raw or ""),
                }
            except Exception:
                self._last_loaded = {"name": str(modname), "rows": [], "doc": "", "ok": True, "developer": str(developer_raw or "")}
            if quiet:
                return True
            meta_b = None
            with contextlib.suppress(Exception):
                meta_b = self._get_banner_url(doc) if doc else None
            _ver = self._module_version_str(instance, doc or "")
            if await self._rich_module_loaded(
                message,
                modname=str(modname),
                mod_doc=mod_doc or "",
                rows=self._last_loaded.get("rows") or [],
                subscribe_markup=None,  # buttons break some rich answers
                origin=origin,
                developer=str(developer_raw or developer or "") if (developer_raw or developer) else "",
                meta_banner=meta_b,
                version=_ver,
            ):
                return True
            # Classic only if rich fully failed
            with contextlib.suppress(Exception):
                await self._announce_module_loaded(
                    message,
                    loaded_msg(),
                    reply_markup=subscribe_markup,
                )
            return True

        for _name, fun in sorted(
            instance.commands.items(),
            key=lambda x: x[0],
        ):
            modhelp.append(
                "{} <code>{}{}</code> {}".format(
                    f"{self.config['command_emoji']}",
                    utils.escape_html(self.get_prefix()),
                    _name,
                    (
                        utils.escape_html(inspect.getdoc(fun))
                        if fun.__doc__
                        else self.strings["undoc"]
                    ),
                )
            )

        if self.inline.init_complete:
            for _name, fun in sorted(
                instance.inline_handlers.items(),
                key=lambda x: x[0],
            ):
                modhelp.append(
                    self.strings["ihandler"].format(
                        f"@{self.inline.bot_username} {_name}",
                        (
                            utils.escape_html(inspect.getdoc(fun))
                            if fun.__doc__
                            else self.strings["undoc"]
                        ),
                    )
                )

        # Remember for batch installs
        try:
            rows = self._module_cmds_rows(instance)
            plain_doc = ""
            if instance.__doc__:
                plain_doc = (inspect.getdoc(instance) or "")[:300]
            self._last_loaded = {
                "name": modname.strip() if isinstance(modname, str) else str(modname),
                "rows": rows,
                "doc": plain_doc,
                "ok": True,
                "developer": str(developer_raw or ""),
            }
        except Exception:
            self._last_loaded = {"name": str(modname), "rows": [], "doc": "", "ok": True, "developer": str(developer_raw or "")}

        quiet = bool(quiet) or bool(getattr(self, "_quiet_install", False))
        if quiet:
            return True

        # Rich announcement (commands in <details>)
        # Subscribe callbacks need form units → keep classic form if markup set
        try:
            meta_banner = None
            with contextlib.suppress(Exception):
                meta_banner = self._get_banner_url(doc) if doc else None
            if await self._rich_module_loaded(
                message,
                modname=str(modname),
                mod_doc=(self._last_loaded.get("doc") if self._last_loaded else None)
                or mod_doc
                or "",
                rows=self._last_loaded.get("rows") or [],
                subscribe_markup=None,  # subscribe kb after; prefer pure rich first
                origin=origin,
                developer=str(developer_raw or developer or "") if (developer_raw or developer) else "",
                meta_banner=meta_banner,
                version=self._module_version_str(instance, doc or "") if hasattr(self, "_module_version_str") else "",
            ):
                return True
        except Exception:
            logger.debug("rich announce failed", exc_info=True)

        # Classic / form fallback with Close under commands
        text = loaded_msg()
        close_mk = list(subscribe_markup) if subscribe_markup else []
        close_mk.append([{"text": "🔻 Закрыть", "action": "close", "style": "danger"}])
        sent = False
        try:
            if getattr(self.inline, "init_complete", False):
                m = await self.inline.form(
                    text,
                    message=message,
                    reply_markup=close_mk,
                    silent=True,
                )
                sent = bool(m)
            if not sent:
                await utils.answer(
                    message,
                    text,
                    reply_markup=subscribe_markup,
                    skip_rich=True,
                )
                sent = True
        except MediaCaptionTooLongError:
            with contextlib.suppress(Exception):
                await self._announce_module_loaded(message, loaded_msg(False))
            sent = True
        except Exception:
            logger.debug(
                "post-install announce failed (module still loaded)",
                exc_info=True,
            )
        if not sent:
            with contextlib.suppress(Exception):
                await self._announce_module_loaded(message, loaded_msg(False))

        return True

    async def _inline__subscribe(
        self,
        call: InlineCall,
        entity,
        msg: typing.Callable[[], str],
        subscribe: bool,
    ):
        text = msg() if callable(msg) else str(msg or "")
        if not subscribe:
            key = entity if isinstance(entity, str) else str(entity)
            lst = list(self.get("do_not_subscribe", []) or [])
            if key not in lst:
                lst.append(key)
            self.set("do_not_subscribe", lst)
            with contextlib.suppress(Exception):
                await call.edit(text, reply_markup=[])
            with contextlib.suppress(Exception):
                await call.answer(self.strings["not_subscribed"])
            return

        try:
            peer = entity
            if isinstance(entity, str):
                peer = await self._client.get_entity(entity)
            elif isinstance(entity, int):
                peer = await self._client.get_entity(entity)
            await self._client(JoinChannelRequest(peer))
            with contextlib.suppress(Exception):
                await call.edit(text, reply_markup=[])
            with contextlib.suppress(Exception):
                await call.answer(self.strings["subscribed"])
        except Exception as e:
            logger.exception("subscribe failed")
            with contextlib.suppress(Exception):
                await call.answer(str(e)[:120] or "error", show_alert=True)
            with contextlib.suppress(Exception):
                await call.edit(text, reply_markup=[])

    @loader.command(alias="ulm")
    async def unloadmod(self, message: Message):
        if not (raw_args := utils.get_args_raw(message)):
            await utils.answer(message, self.strings["no_class"])
            return

        args = raw_args
        force = False
        first_line = args.split("\n", 1)[0].strip()
        if first_line == "-f":
            force = True
            rest = args.split("\n", 1)
            args = rest[1].strip() if len(rest) > 1 else ""
        elif args.startswith("-f "):
            force = True
            args = args[3:].strip()

        if not args:
            await utils.answer(message, self.strings["no_class"])
            return

        raw_list = re.split(r"[,\n]", args)
        modules = [m.strip() for m in raw_list if m.strip()]

        if len(modules) == 1:
            if not self.lookup(modules[0]):
                suggestions = self._get_unload_suggestions(modules[0])
                if suggestions:
                    await self.inline.form(
                        self.strings["unload_suggestions"].format(
                            utils.escape_html(modules[0])
                        ),
                        message=message,
                        reply_markup=[
                            [
                                {
                                    "text": label,
                                    "callback": self._inline__unload_suggested,
                                    "args": (classname, force),
                                }
                            ]
                            for classname, label in suggestions
                        ]
                        + [
                            [
                                {
                                    "text": self.strings["cancel"].replace("🚫", "👎"),
                                    "action": "close",
                                }
                            ]
                        ],
                        silent=True,
                    )
                    return

            msg = await self.unload_module(modules[0], force=force)
        else:
            success = []
            errors = []
            msg = ""
            for module in modules:
                status = await self.unload_module(module)
                if "<emoji document_id=5237898864433837164>👎</emoji>" in status or "<emoji document_id=5240241223632954241>🚫</emoji>" in status or "😖" in status:
                    if "<emoji document_id=5422439311196834318>💡</emoji>" in status:
                        status = status.split("<code>")[0]

                    errors.append(f"<code>{module}</code> — {status}")
                else:
                    success.append(f"<code>{module}</code>")

            if success:
                msg += self.strings["modules_unloaded"].format(
                    unloaded_num=len(success), unloaded=", ".join(success)
                )
            if errors:
                msg += "\n" + self.strings["modules_not_unloaded"].format(
                    not_unloaded=len(errors),
                    errors="\n".join(errors),
                )

        await utils.answer(message, msg)

    def _get_unload_suggestions(
        self,
        query: str,
        limit: int = 3,
    ) -> list[tuple[str, str]]:
        query = query.lower()
        scored = []

        for module in self.allmodules.modules:
            if self._is_core_module(module):
                continue

            classname = module.__class__.__name__
            public_name = str(getattr(module, "name", "") or module.strings["name"])
            names = {
                classname,
                classname[:-3] if classname.endswith("Mod") else classname,
                public_name,
            }
            score = max(
                difflib.SequenceMatcher(None, query, name.lower()).ratio()
                for name in names
                if name
            )
            label = public_name
            scored.append((score, classname.lower(), classname, label))

        return [
            (classname, label)
            for _, _, classname, label in sorted(scored, reverse=True)[:limit]
        ]

    def _is_core_module(self, module) -> bool:
        module_name = getattr(module.__class__, "__module__", "")
        if not module_name.startswith("hikkari.modules."):
            return False

        module_file = module_name.rsplit(".", 1)[-1]
        return os.path.isfile(
            os.path.join(utils.get_base_dir(), "modules", f"{module_file}.py")
        )

    async def _inline__unload_suggested(
        self,
        call: InlineCall,
        module: str,
        force: bool = False,
    ):
        await call.edit(await self.unload_module(module, force=force))

    async def unload_module(self, module: str, force: bool = False) -> str:
        instance = self.lookup(module)

        if instance and self._is_core_module(instance):
            return self.strings["unload_core"].format(module)

        if instance and issubclass(instance.__class__, loader.Library):
            return self.strings["cannot_unload_lib"]

        try:
            worked = await self.allmodules.unload_module(module)
        except CoreUnloadError:
            return self.strings["unload_core"].format(module)

        if not self.allmodules.secure_boot:
            self.set(
                "loaded_modules",
                {
                    mod: link
                    for mod, link in self.get("loaded_modules", {}).items()
                    if mod not in worked
                },
            )

        msg = (
            self.strings["unloaded"].format(
                "<tg-emoji emoji-id=5784993237412351403>✅</tg-emoji>",
                ", ".join(
                    [(mod[:-3] if mod.endswith("Mod") else mod) for mod in worked]
                ),
            )
            if worked
            else self.strings["not_unloaded"]
        )
        for mod_name in worked:
            utils.unregister_placeholders(mod_name)

        if force and worked:
            try:
                for key in list(self._db.keys()):
                    if not isinstance(key, str):
                        continue
                    low = key.lower()
                    for mod_name in worked:
                        base = mod_name[:-3] if mod_name.endswith("Mod") else mod_name
                        candidates = {mod_name.lower(), base.lower()}
                        if any(
                            low == c
                            or low.startswith(c + ".")
                            or low.startswith(c + "_")
                            or c in low
                            for c in candidates
                        ):
                            try:
                                del self._db[key]
                            except Exception:
                                pass

                try:
                    self._db.save()
                except Exception:
                    logger.debug(
                        "Failed to save DB after force-unload cleanup", exc_info=True
                    )
            except Exception:
                logger.exception("Failed to cleanup DB for force unload")

        return msg

    @loader.command()
    async def clearmodules(self, message: Message):
        await self.inline.form(
            self.strings["confirm_clearmodules"],
            message,
            reply_markup=[
                {
                    "text": self.strings["clearmodules"],
                    "callback": self._inline__clearmodules,
                },
                {
                    "text": self.strings["cancel"],
                    "action": "close",
                },
            ],
        )

    @loader.command()
    async def addrepo(self, message: Message):
        if not (args := utils.get_args_raw(message)) or (
            not utils.check_url(args) and not utils.check_url(f"https://{args}")
        ):
            await utils.answer(message, self.strings["no_repo"])
            return

        if args.endswith("/"):
            args = args[:-1]

        if not args.startswith("https://") and not args.startswith("http://"):
            args = f"https://{args}"

        try:
            r = await utils.run_sync(
                requests.get,
                f"{args}/full.txt",
                auth=(
                    tuple(self.config["basic_auth"].split(":", 1))
                    if self.config["basic_auth"]
                    else None
                ),
            )
            r.raise_for_status()
            if not r.text.strip():
                raise ValueError
        except Exception:
            await utils.answer(message, self.strings["no_repo"])
            return

        if args in self.config["ADDITIONAL_REPOS"]:
            await utils.answer(message, self.strings["repo_exists"].format(args))
            return

        self.config["ADDITIONAL_REPOS"] += [args]

        await utils.answer(message, self.strings["repo_added"].format(args))

    @loader.command()
    async def delrepo(self, message: Message):
        if not (args := utils.get_args_raw(message)) or not utils.check_url(args):
            await utils.answer(message, self.strings["no_repo"])
            return

        if args.endswith("/"):
            args = args[:-1]

        if args not in self.config["ADDITIONAL_REPOS"]:
            await utils.answer(message, self.strings["repo_not_exists"])
            return

        self.config["ADDITIONAL_REPOS"].remove(args)

        await utils.answer(message, self.strings["repo_deleted"].format(args))

    async def _inline__clearmodules(self, call: InlineCall):
        self.set("loaded_modules", {})

        for file in os.scandir(loader.LOADED_MODULES_DIR):
            try:
                os.remove(file.path)
            except Exception:
                logger.debug("Failed to remove %s", file.path, exc_info=True)

        await utils.answer(call, self.strings["all_modules_deleted"])
        await self.lookup("Updater").restart_common(call)

    async def _update_modules(self):
        """Finish boot: only load missing external modules.

        register_all() already loads core + disk modules. Re-loading everything
        on every restart made boot take 1–2+ minutes.
        """
        todo = await self._get_modules_to_load()
        self._secure_boot = False

        if self._db.get(loader.__name__, "secure_boot", False):
            self._db.set(loader.__name__, "secure_boot", False)
            self._secure_boot = True
        else:
            already = {
                type(m).__name__ for m in (self.allmodules.modules or [])
            }

            async def _ensure_one(cls_name: str, origin) -> None:
                if cls_name in already:
                    return
                if any(
                    type(m).__name__ == cls_name
                    or getattr(m, "name", None) == cls_name
                    for m in (self.allmodules.modules or [])
                ):
                    return

                disk = (
                    Path(loader.LOADED_MODULES_DIR)
                    / f"{cls_name}_{self._client.tg_id}.py"
                )
                if disk.is_file() and disk.stat().st_size > 0:
                    try:
                        src = disk.read_text(encoding="utf-8")
                        use_origin = (
                            origin
                            if isinstance(origin, str)
                            and origin.startswith(("http://", "https://", "ftp://"))
                            else str(disk)
                        )
                        ok = await self.load_module(
                            src,
                            None,
                            name=cls_name,
                            origin=use_origin,
                            save_fs=False,
                            quiet=True,
                        )
                        if ok:
                            logger.debug("Loaded missing %s from disk", cls_name)
                            return
                    except Exception:
                        logger.exception("Disk load error for %s", cls_name)

                if isinstance(origin, str) and origin.startswith(
                    ("http://", "https://", "ftp://")
                ):
                    try:
                        await self.download_and_install(origin)
                    except Exception:
                        logger.exception("Download failed for %s", cls_name)
                else:
                    logger.warning(
                        "Skip %s: not loaded and origin is not a URL (%s)",
                        cls_name,
                        origin,
                    )

            missing = [(c, o) for c, o in list(todo.items()) if c not in already]
            if missing:
                sem = asyncio.Semaphore(6)

                async def _wrapped(item):
                    async with sem:
                        await _ensure_one(*item)

                await asyncio.gather(
                    *(_wrapped(x) for x in missing),
                    return_exceptions=True,
                )

            self.update_modules_in_db()

            with contextlib.suppress(Exception):
                aliases = {
                    alias: cmd
                    for alias, cmd in self.lookup("settings")
                    .get("aliases", {})
                    .items()
                    if self.allmodules.add_alias(alias, *cmd.split(maxsplit=1))
                }
                self.lookup("settings").set("aliases", aliases)

        self.fully_loaded = True

        with contextlib.suppress(AttributeError):
            await self.lookup("Updater").full_restart_complete(self._secure_boot)


    def flush_cache(self) -> int:
        """Flush the cache of links to modules"""
        count = sum(map(len, self._links_cache.values()))
        self._links_cache = {}
        return count

    def inspect_cache(self) -> int:
        """Inspect the cache of links to modules"""
        return sum(map(len, self._links_cache.values()))

    async def reload_core(self) -> int:
        """Forcefully reload all core modules"""
        self.fully_loaded = False

        if self._secure_boot:
            self._db.set(loader.__name__, "secure_boot", True)

        if not self._db.get(main.__name__, "remove_core_protection", False):
            for module in self.allmodules.modules:
                if module.__origin__.startswith("<core"):
                    module.__origin__ = "<reload-core>"

        loaded = await self.allmodules.register_all(no_external=True)
        for instance in loaded:
            self.allmodules.send_config_one(instance)
            await self.allmodules.send_ready_one(
                instance,
                no_self_unload=False,
                from_dlmod=False,
            )

        self.fully_loaded = True
        return len(loaded)

    _FM_TEXT = {
        "ru": {
            "title": "⚠️ <b>Модули, которые не загрузились при старте</b>",
            "none": "✅ <b>Все модули загружены, ошибок нет.</b>",
            "retry": "🔄 Загрузить ещё раз",
            "retry_all": "🔄 Попробовать все",
            "unload": "🗑 Выгрузить",
            "close": "✖️ Закрыть",
            "ok": "✅ Загружен: {}",
            "fail": "❌ Снова не удалось: {}",
            "removed": "🗑 Выгружен: {}",
            "hint": "Нажми кнопку, чтобы попробовать загрузить модуль заново прямо в работающем юзерботе, или выгрузи его.",
        },
        "en": {
            "title": "⚠️ <b>Modules that failed to load on start</b>",
            "none": "✅ <b>All modules loaded, no errors.</b>",
            "retry": "🔄 Retry",
            "retry_all": "🔄 Retry all",
            "unload": "🗑 Unload",
            "close": "✖️ Close",
            "ok": "✅ Loaded: {}",
            "fail": "❌ Failed again: {}",
            "removed": "🗑 Unloaded: {}",
            "hint": "Press a button to try loading the module again in the running userbot, or unload it.",
        },
    }

    def _fm_t(self, key: str) -> str:
        lang = (
            self._db.get("hikkari.translations", "lang", None)
            or self._db.get("Settings", "lang", None)
            or "en"
        )
        lang = str(lang).split()[0].split("_")[0].split("-")[0].lower()
        pack = self._FM_TEXT.get(lang) or self._FM_TEXT["en"]
        return pack.get(key) or self._FM_TEXT["en"][key]

    def _fm_failed(self) -> dict:
        d = getattr(self.allmodules, "_failed_modules", None)
        if d is None:
            d = {}
            self.allmodules._failed_modules = d
        return d

    def _fm_render(self, note: str | None = None):
        failed = self._fm_failed()
        if not failed:
            text = self._fm_t("none")
            if note:
                text = note + "\n\n" + text
            return text, [[{"text": self._fm_t("close"), "action": "close"}]]

        lines = [self._fm_t("title"), ""]
        rows = []
        for i, (fname, info) in enumerate(failed.items(), 1):
            err = utils.escape_html(str(info.get("error", ""))[:180])
            lines.append(f"<b>{i}. <code>{utils.escape_html(fname)}</code></b>\n<blockquote>{err}</blockquote>")
            rows.append(
                [
                    {
                        "text": f"{self._fm_t('retry')} · {i}",
                        "callback": self._fm_retry_cb,
                        "args": (fname,),
                    },
                    {
                        "text": f"{self._fm_t('unload')} · {i}",
                        "callback": self._fm_unload_cb,
                        "args": (fname,),
                    },
                ]
            )
        if len(failed) > 1:
            rows.append(
                [{"text": self._fm_t("retry_all"), "callback": self._fm_retry_all_cb}]
            )
        rows.append([{"text": self._fm_t("close"), "action": "close"}])
        lines += ["", f"<i>{self._fm_t('hint')}</i>"]
        text = "\n".join(lines)
        if note:
            text = note + "\n\n" + text
        return text[:3900], rows

    async def _fm_retry_one(self, fname: str) -> tuple[bool, str]:
        failed = self._fm_failed()
        info = failed.get(fname)
        if not info:
            return False, "not in list"
        path = info["path"]
        try:
            src = await asyncio.to_thread(Path(path).read_text, encoding="utf-8")
        except Exception as e:
            info["error"] = f"{type(e).__name__}: {e}"
            return False, info["error"]

        stem = os.path.basename(path).rsplit(".py", 1)[0]
        module_name = f"{loader.__package__}.{loader.MODULES_NAME}.{stem}"
        origin = info.get("origin") or "<file>"
        label = "<core {}>" if origin == "<core>" else "<file {}>"

        try:
            reqs = []
            with contextlib.suppress(TypeError, AttributeError):
                reqs += [
                    r
                    for r in loader.VALID_PIP_PACKAGES.search(src)[1].split()
                    if not r.startswith(("-", "_", "."))
                ]
            for pkg in await asyncio.to_thread(loader.scan_missing_imports, src):
                if pkg not in reqs:
                    reqs.append(pkg)
            if reqs:
                if await self.install_requirements(reqs):
                    importlib.invalidate_caches()
                    if any(r.lower().startswith("aiogram") for r in reqs):
                        loader.purge_aiogram_shim()

            with contextlib.suppress(Exception):
                prev = sys.modules.pop(module_name, None)
                if prev is not None:
                    for m in list(self.allmodules.modules):
                        if m.__class__.__module__ == module_name:
                            await self.allmodules.unload_module(m.__class__.__name__)

            spec = ModuleSpec(
                module_name,
                loader.StringLoader(src, label.format(module_name)),
                origin=label.format(module_name),
            )
            inst = await self.allmodules.register_module(spec, module_name, origin)
            self.allmodules.send_config_one(inst)
            await self.allmodules.send_ready_one(
                inst, no_self_unload=False, from_dlmod=False
            )
        except Exception as e:
            logger.exception("Retry of failed module %s failed", fname)
            info["error"] = f"{type(e).__name__}: {e}"
            return False, info["error"]

        failed.pop(fname, None)
        with contextlib.suppress(Exception):
            names = getattr(self.allmodules, "_failed_module_names", [])
            names[:] = [n for n in names if not n.startswith(fname)]
        with contextlib.suppress(Exception):
            self.update_modules_in_db()
        return True, inst.__class__.__name__

    async def _fm_refresh(self, call, note: str | None = None):
        text, rows = self._fm_render(note)
        await call.edit(text, reply_markup=rows)

    async def _fm_retry_cb(self, call, fname: str):
        ok, res = await self._fm_retry_one(fname)
        await self._fm_refresh(
            call,
            self._fm_t("ok" if ok else "fail").format(
                f"<code>{utils.escape_html(res if ok else fname)}</code>"
            ),
        )

    async def _fm_retry_all_cb(self, call):
        done, bad = [], []
        for fname in list(self._fm_failed()):
            ok, res = await self._fm_retry_one(fname)
            (done if ok else bad).append(res if ok else fname)
        note = []
        if done:
            note.append(self._fm_t("ok").format(", ".join(f"<code>{utils.escape_html(d)}</code>" for d in done)))
        if bad:
            note.append(self._fm_t("fail").format(", ".join(f"<code>{utils.escape_html(b)}</code>" for b in bad)))
        await self._fm_refresh(call, "\n".join(note) or None)

    async def _fm_unload_cb(self, call, fname: str):
        info = self._fm_failed().pop(fname, None)
        if info:
            stem = os.path.basename(info["path"]).rsplit(".py", 1)[0]
            module_name = f"{loader.__package__}.{loader.MODULES_NAME}.{stem}"
            with contextlib.suppress(Exception):
                sys.modules.pop(module_name, None)
            if os.path.abspath(info["path"]).startswith(
                os.path.abspath(loader.LOADED_MODULES_DIR)
            ):
                with contextlib.suppress(Exception):
                    os.remove(info["path"])
            with contextlib.suppress(Exception):
                names = getattr(self.allmodules, "_failed_module_names", [])
                names[:] = [n for n in names if not n.startswith(fname)]
        await self._fm_refresh(
            call, self._fm_t("removed").format(f"<code>{utils.escape_html(fname)}</code>")
        )

    @loader.command()
    async def failedmodscmd(self, message: Message):
        """| list modules that failed to load, retry or unload them"""
        text, rows = self._fm_render()
        await self.inline.form(text, message, reply_markup=rows)

    @loader.command()
    async def mlcmd(self, message: Message):
        """| send module via file"""
        if not (args := utils.get_args_raw(message)):
            await utils.answer(message, self.strings["args"])
            return

        # Fast path: exact match without blocking "loading" status first
        q = args.lower().strip()
        exact = True
        class_name = None
        best_ratio = 0.0
        best_name = None
        for module in self.allmodules.modules:
            try:
                sname = module.strings("name")
            except Exception:
                sname = module.__class__.__name__
            names = {str(sname).lower(), module.__class__.__name__.lower()}
            if q in names:
                class_name = sname
                break
            for n in names:
                r = difflib.SequenceMatcher(None, q, n).ratio()
                if r > best_ratio:
                    best_ratio = r
                    best_name = sname
        if class_name is None:
            if best_ratio < 0.45 or not best_name:
                await utils.answer(message, self.strings["404"])
                return
            class_name = best_name
            exact = False

        await utils.answer(message, self.strings["ml_load_module"])

        try:
            module = self.lookup(class_name)
            sys_module = inspect.getmodule(module)
        except Exception:
            await utils.answer(message, self.strings["404"])
            return

        # Recover source: loader.data → disk path → inspect.getsource
        module_data = b""
        with contextlib.suppress(Exception):
            raw = getattr(getattr(sys_module, "__loader__", None), "data", None)
            if isinstance(raw, str):
                module_data = raw.encode("utf-8")
            elif isinstance(raw, (bytes, bytearray)) and raw:
                module_data = bytes(raw)

        if not module_data:
            with contextlib.suppress(Exception):
                sp = getattr(module, "__source_path__", None)
                if sp and Path(sp).is_file():
                    module_data = Path(sp).read_bytes()

        if not module_data:
            with contextlib.suppress(Exception):
                from ..loader import LOADED_MODULES_DIR
                disk = Path(LOADED_MODULES_DIR) / f"{module.__class__.__name__}_{self.client.tg_id}.py"
                if disk.is_file():
                    module_data = disk.read_bytes()

        if not module_data:
            with contextlib.suppress(Exception):
                module_data = inspect.getsource(sys_module).encode("utf-8")

        if not module_data:
            with contextlib.suppress(Exception):
                module_data = inspect.getsource(module.__class__).encode("utf-8")

        if not module_data:
            await utils.answer(
                message,
                "<emoji document_id=5240241223632954241>🚫</emoji> <b>Source not available for this module</b>\n"
                "<i>Module was loaded without retained source.</i>",
            )
            return

        module_doc = module_data.decode("utf-8", errors="ignore")

        if any(
            line.replace(" ", "") == "#scope:no_ml" for line in module_doc.splitlines()
        ):
            await utils.answer(
                message,
                self.strings["no_ml"].format(utils.escape_html(class_name)),
            )
            return

        # Resolve share URL: __origin__ → DB loaded_modules → # meta source
        link = getattr(module, "__origin__", "") or ""
        if not utils.check_url(str(link)):
            db_map = self.get("loaded_modules", {}) or {}
            for key in (
                module.__class__.__name__,
                class_name,
                getattr(module, "name", None),
            ):
                if not key:
                    continue
                cand = db_map.get(key) or db_map.get(str(key))
                if utils.check_url(str(cand or "")):
                    link = str(cand).strip()
                    break
        if not utils.check_url(str(link)):
            src = getattr(module, "__source__", None) or module_doc or ""
            msrc = re.search(r"#\s*meta\s+source:\s*(\S+)", src, flags=re.I)
            if msrc and utils.check_url(msrc.group(1).strip()):
                link = msrc.group(1).strip()

        if utils.check_url(str(link)):
            text = self.strings["link"].format(
                class_name=utils.escape_html(class_name),
                url=utils.escape_html(str(link)),
                not_exact=self.strings["not_exact"] if not exact else "",
                prefix=utils.escape_html(self.get_prefix()),
            )
        else:
            text = self.strings["file"].format(
                class_name=utils.escape_html(class_name),
                not_exact=self.strings["not_exact"] if not exact else "",
                prefix=utils.escape_html(self.get_prefix()),
            )

        file = io.BytesIO(module_data)
        file.name = f"{class_name}.py"
        file.seek(0)

        # Always send as NEW message with document — EditMessage+file parts is unreliable
        try:
            await message.client.send_file(
                message.peer_id,
                file,
                caption=text,
                reply_to=getattr(message, "reply_to_msg_id", None) or message.id,
                parse_mode="HTML",
            )
            if getattr(message, "out", False):
                with contextlib.suppress(Exception):
                    await message.delete()
        except Exception:
            logger.exception("mlcmd send_file failed")
            file.seek(0)
            await utils.answer(
                message,
                text,
                file=file,
                reply_to=getattr(message, "reply_to_msg_id", None),
            )

    def _format_result(
        self,
        result: dict,
        query: str,
        no_translate: bool = False,
    ) -> str:
        commands = "\n".join(
            [
                f"▫️ <code>{utils.escape_html(self.get_prefix())}{utils.escape_html(cmd)}</code>:"
                f" <b>{utils.escape_html(cmd_doc)}</b>"
                for cmd, cmd_doc in result["module"]["commands"].items()
            ]
        )

        kwargs = {
            "name": utils.escape_html(result["module"]["name"]),
            "dev": utils.escape_html(result["module"]["dev"]),
            "commands": commands,
            "cls_doc": utils.escape_html(result["module"]["cls_doc"]),
            "mhash": result["module"]["hash"],
            "query": utils.escape_html(query),
            "prefix": utils.escape_html(self.get_prefix()),
        }

        strings = (
            self.strings.get("result", "en")
            if self.config["translate"] and not no_translate
            else self.strings["result"]
        )

        text = strings.format(**kwargs)

        if len(text) > 1980:
            kwargs["commands"] = "..."
            text = strings.format(**kwargs)

        return text
