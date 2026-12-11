import re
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

import asyncio
import difflib
import inspect
import contextlib
import logging
import re

from hikkaritl.tl.types import Message
from hikkaritl.types import InputMediaWebPage


from .. import loader, utils

logger = logging.getLogger(__name__)


@loader.tds
class Help(loader.Module):
    """Shows help for modules and commands"""

    strings = {"name": "Help"}

    def __init__(self):
        self.config = loader.ModuleConfig(
            loader.ConfigValue(
                "core_emoji",
                "<tg-emoji emoji-id=5778423822940114949>🛡</tg-emoji>",
                lambda: "Core module bullet",
            ),
            loader.ConfigValue(
                "plain_emoji",
                "<tg-emoji emoji-id=5931409969613116639>🛡</tg-emoji>",
                lambda: "Plain module bullet",
            ),
            loader.ConfigValue(
                "empty_emoji",
                "<tg-emoji emoji-id=5100652175172830068>🟠</tg-emoji>",
                lambda: "Empty modules bullet",
            ),
            loader.ConfigValue(
                "desc_icon",
                "<tg-emoji emoji-id=5438496463044752972>⭐️</tg-emoji>",
                lambda: "Desc emoji",
            ),
            loader.ConfigValue(
                "command_emoji",
                "<tg-emoji emoji-id=5197195523794157505>▫️</tg-emoji>",
                lambda: "Emoji for command",
            ),
            loader.ConfigValue(
                "banner_url",
                None,
                lambda: "Banner for .help",
                validator=loader.validators.Union(
                    loader.validators.String(),
                    loader.validators.NoneType(),
                ),
            ),
            loader.ConfigValue(
                "media_quote",
                "False",
                lambda: "quote a banner in help (classic)",
                validator=loader.validators.Boolean(),
            ),
            loader.ConfigValue(
                "rich_quote_media",
                False,
                lambda: "Wrap Rich banner in blockquote (quote-media style)",
                validator=loader.validators.Boolean(),
            ),
            loader.ConfigValue(
                "invert_media",
                "False",
                lambda: "invert banner",
                validator=loader.validators.Boolean(),
            ),
            loader.ConfigValue(
                "show_preview_in_help",
                True,
                lambda: self.strings["show_preview_in_help"],
                validator=loader.validators.Boolean(),
            ),
            loader.ConfigValue(
                "rich_mode",
                True,
                lambda: "Rich .help via Premium or inline Bot API",
                validator=loader.validators.Boolean(),
                on_change=lambda: self._sync_rich_flag(),
            ),
        )

    def _sync_rich_flag(self):
        try:
            on = bool(self.config.get("rich_mode"))
            self._db.set("hikkari.rich", "enabled", on)
            self._db.set("Help", "rich_mode", on)
            conf = self._db.get(self.__class__.__name__, "config", {}) or {}
            if isinstance(conf, dict):
                conf["rich_mode"] = on
                self._db.set(self.__class__.__name__, "config", conf)
        except Exception:
            pass

    async def client_ready(self):
        # Overwrite stale Help config from old installs (▪️ / 🪐)
        with contextlib.suppress(Exception):
            self.config["core_emoji"] = "<tg-emoji emoji-id=5778423822940114949>🛡</tg-emoji>"
            self.config["plain_emoji"] = "<tg-emoji emoji-id=5931409969613116639>🛡</tg-emoji>"
            self.config["desc_icon"] = "<tg-emoji emoji-id=5438496463044752972>⭐️</tg-emoji>"

    def _get_banner_url(self, doc: str):
        if not doc:
            return None
        match = re.search(r"# ?meta banner: ?(.+)", doc)
        return match.group(1).strip() if match else None


    @staticmethod
    def _linkify_dev(dev: str) -> str:
        import html as html_mod
        import re as _re
        s = (dev or "").strip()
        m = _re.fullmatch(r"@([A-Za-z0-9_]{4,})", s)
        if m:
            u = m.group(1)
            return f'<a href="https://t.me/{u}">@{html_mod.escape(u)}</a>'
        m = _re.fullmatch(r"(?:https?://)?t\.me/([A-Za-z0-9_]{4,})/?", s, flags=_re.I)
        if m:
            u = m.group(1)
            return f'<a href="https://t.me/{u}">@{html_mod.escape(u)}</a>'
        def repl(mm):
            u = mm.group(1)
            return f'<a href="https://t.me/{u}">@{html_mod.escape(u)}</a>'
        linked = _re.sub(r"@([A-Za-z0-9_]{4,})", repl, s)
        return linked if linked != s else html_mod.escape(s)

    def _get_module_developer(self, module) -> str | None:
        """Extract developer/author from module source meta comments."""
        source = getattr(module, "__source__", None) or ""
        if not source:
            with contextlib.suppress(Exception):
                source = inspect.getsource(module.__class__)
        if not source:
            return None
        for pattern in (
            r"# ?meta developer: ?(.+)",
            r"# ?Author: ?(.+)",
            r"# ?author: ?(.+)",
        ):
            m = re.search(pattern, source, flags=re.I)
            if m:
                dev = m.group(1).strip().strip('"').strip("'")
                # drop trailing year ranges like 2025-2026 for ©️ lines
                if pattern.startswith(r"# ?©️"):
                    dev = re.sub(r",?\s*\d{4}.*$", "", dev).strip()
                if dev:
                    return dev
        return None

    @staticmethod
    def _plain_doc(text: str | None, fallback: str = "") -> str:
        """Strip HTML/emoji tags for Rich table cells; keep readable text."""
        import html as html_mod

        if not text:
            return fallback or ""
        s = str(text)
        # <tg-emoji …>X</tg-emoji> / <emoji …>X</emoji> → X
        s = re.sub(
            r"<tg-emoji\b[^>]*>(.*?)</tg-emoji>",
            r"\1",
            s,
            flags=re.I | re.S,
        )
        s = re.sub(
            r"<emoji\b[^>]*>(.*?)</emoji>",
            r"\1",
            s,
            flags=re.I | re.S,
        )
        # drop remaining tags
        s = re.sub(r"<[^>]+>", "", s)
        s = html_mod.unescape(s)
        # collapse whitespace
        s = re.sub(r"[ \t]+", " ", s).strip()
        return s or (fallback or "")

    @loader.command(
        ru_doc="[args] | Спрячет ваши модули",
        ua_doc="[args] | Сховає ваші модулі",
        de_doc="[args] | Versteckt Ihre Module",
    )
    async def helphide(self, message: Message):
        """[args] | hide your modules"""
        if not (modules := utils.get_args(message)):
            await utils.answer(message, self.strings["no_mod"])
            return

        currently_hidden = self.get("hide", [])
        hidden, shown = [], []
        for module in filter(lambda module: self.lookup(module), modules):
            module = self.lookup(module)
            module = module.__class__.__name__
            if module in currently_hidden:
                currently_hidden.remove(module)
                shown += [module]
            else:
                currently_hidden += [module]
                hidden += [module]

        self.set("hide", currently_hidden)

        await utils.answer(
            message,
            self.strings["hidden_shown"].format(
                len(hidden),
                len(shown),
                "\n".join([f"👁‍🗨 <i>{m}</i>" for m in hidden]),
                "\n".join([f"👁 <i>{m}</i>" for m in shown]),
            ),
        )

    def find_aliases(self, command: str) -> list:
        """Find aliases for command (decorator + user .addalias)."""
        aliases: list[str] = []
        cmd = (command or "").lower().strip()
        if not cmd:
            return []

        func = self.allmodules.commands.get(cmd) or self.allmodules.commands.get(
            command
        )
        if func is not None:
            if getattr(func, "aliases", None):
                aliases.extend(list(func.aliases))
            elif getattr(func, "alias", None):
                aliases.append(func.alias)

        for alias, target in (getattr(self.allmodules, "aliases", None) or {}).items():
            if not alias or not target:
                continue
            target_cmd = str(target).split()[0].lower().strip()
            if target_cmd == cmd and alias.lower() != cmd:
                aliases.append(alias)

        seen: set[str] = set()
        out: list[str] = []
        for a in aliases:
            a = str(a).strip()
            if not a or a.lower() in seen or a.lower() == cmd:
                continue
            seen.add(a.lower())
            out.append(a)
        return out

    def _cmd_label(self, name: str, *, with_prefix: bool = True) -> str:
        """Heroku-style: backupall (backup)."""
        prefix = self.get_prefix() if with_prefix else ""
        al = self.find_aliases(name)
        base = f"{prefix}{name}"
        if not al:
            return base
        return f"{base} ({', '.join(al)})"

    async def modhelp(self, message: Message, args: str):
        exact = True
        if not (module := self.lookup(args)):
            if method := self.allmodules.dispatch(
                args.lower().strip(self.get_prefix())
            )[1]:
                module = method.__self__
            else:
                module = self.lookup(
                    next(
                        (
                            reversed(
                                sorted(
                                    [
                                        module.strings["name"]
                                        for module in self.allmodules.modules
                                    ],
                                    key=lambda x: difflib.SequenceMatcher(
                                        None,
                                        args.lower(),
                                        x,
                                    ).ratio(),
                                )
                            )
                        ),
                        None,
                    )
                )

                exact = False

        try:
            name = module.strings("name")
        except (KeyError, AttributeError):
            name = getattr(module, "name", "ERROR")

        _name = (
            "{} (v{})".format(
                utils.escape_html(name), ".".join(map(str, module.__version__))
            )
            if hasattr(module, "__version__")
            else utils.escape_html(name)
        )

        reply = "{} <b>{}</b>:".format(
            "<tg-emoji emoji-id=5283176512747507510>✨</tg-emoji>",
            _name,
        )
        inline_cmd = ""
        cmds = ""
        if module.__doc__:
            reply += (
                "\n<i><tg-emoji emoji-id=5879813604068298387>ℹ️</tg-emoji> "
                + utils.escape_html(inspect.getdoc(module))
                + "\n</i>"
            )

        if isinstance(self.lookup(args), loader.Library):
            return await utils.answer(message, self.strings["help_lib"].format(name))

        commands = {
            name: func
            for name, func in module.commands.items()
            if await self.allmodules.check_security(message, func)
        }

        if hasattr(module, "inline_handlers"):
            for name, fun in module.inline_handlers.items():
                inline_cmd += (
                    "\n<tg-emoji emoji-id=5372981976804366741>🤖</tg-emoji>"
                    " <code>{}</code> {}".format(
                        f"@{self.inline.bot_username} {name}",
                        (
                            utils.escape_html(inspect.getdoc(fun))
                            if fun.__doc__
                            else self.strings["undoc"]
                        ),
                    )
                )

        lines = []
        for name, fun in commands.items():
            lines.append(
                f'{self.config["command_emoji"]}'
                " <code>{}{}</code>{} {}".format(
                    utils.escape_html(self.get_prefix()),
                    name,
                    (
                        " ({})".format(
                            ", ".join(
                                "<code>{}{}</code>".format(
                                    utils.escape_html(self.get_prefix()),
                                    alias,
                                )
                                for alias in self.find_aliases(name)
                            )
                        )
                        if self.find_aliases(name)
                        else ""
                    ),
                    (
                        utils.escape_html(inspect.getdoc(fun))
                        if fun.__doc__
                        else self.strings["undoc"]
                    ),
                )
            )
        cmds = "\n".join(lines)
        developer = re.search(
            r"# ?meta developer: ?(.+)", getattr(module, "__source__", None) or ""
        )
        dev_text = developer.group(1).strip() if developer else None
        if not dev_text:
            dev_text = self._get_module_developer(module)
        # never show author from license on built-in modules
        if str(getattr(module, "__origin__", "") or "").startswith("<core"):
            dev_text = None
        placeholders = "\n".join(
            utils.help_placeholders(module.__class__.__name__, self)
        )

        banner_kwargs = {}
        if self.config["show_preview_in_help"]:
            try:
                source = getattr(module, "__source__", None) or ""
                if not source or "# meta banner" not in source.lower():
                    with contextlib.suppress(Exception):
                        from pathlib import Path as _P
                        for attr in ("__file__", "_file"):
                            fp = getattr(module, attr, None)
                            if fp and _P(str(fp)).is_file():
                                source = _P(str(fp)).read_text(
                                    encoding="utf-8", errors="ignore"
                                )
                                break
                banner_url = self._get_banner_url(source) if source else None
                if not banner_url:
                    banner_url = str(self.config.get("banner_url") or "").strip() or None
                if banner_url and str(banner_url).startswith(("http://", "https://")):
                    banner_kwargs = {
                        "file": InputMediaWebPage(banner_url, optional=True),
                        "invert_media": True,
                    }
            except Exception:
                pass


        # Prefer meta developer if regex missed
        if not dev_text:
            dev_text = self._get_module_developer(module)

        # Built-in modules never show developer/author from license headers
        if getattr(module, "__origin__", "").startswith("<core"):
            dev_text = None

        # Rich single-module help (same card as loader)
        try:
            from ..utils.rich import can_use_rich_any as can_use_rich
            from ..utils.rich_api import (
                html_table,
                pick_banner_url,
                inject_banner_html,
                to_rich_compatible,
                try_send_rich,
                markup_to_tg_rows,
            )
            import html as html_mod

            if can_use_rich(self._client, self._db, self.config):
                undoc = self._plain_doc(self.strings.get("undoc"), "—")
                rows = []
                for name, fun in list(commands.items())[:50]:
                    try:
                        doc = self._plain_doc(inspect.getdoc(fun), undoc)[:120]
                        rows.append(
                            (
                                html_mod.escape(
                                    self._cmd_label(name, with_prefix=True)
                                ),
                                html_mod.escape(doc),
                            )
                        )
                    except Exception:
                        continue
                if hasattr(module, "inline_handlers"):
                    for name, fun in list(module.inline_handlers.items())[:20]:
                        try:
                            doc = self._plain_doc(inspect.getdoc(fun), undoc)[:120]
                            rows.append(
                                (
                                    html_mod.escape(
                                        f"@{self.inline.bot_username} {name}"
                                    ),
                                    html_mod.escape(doc),
                                )
                            )
                        except Exception:
                            continue
                parts = [f"<h2>{html_mod.escape(str(_name))}</h2>"]
                if module.__doc__:
                    mdoc = self._plain_doc(inspect.getdoc(module), "")[:400]
                    if mdoc:
                        parts.append(f"<p><i>{html_mod.escape(mdoc)}</i></p>")
                if rows:
                    table = html_table(rows, header=("Command", "Description"))
                    parts.append(
                        "<details>"
                        f"<summary><b>Commands</b> ({len(rows)})</summary>\n"
                        f"{table}\n"
                        "</details>"
                    )
                if placeholders:
                    ph = self._plain_doc(placeholders, "")
                    if ph:
                        parts.append(
                            f"<details><summary>Placeholders</summary>"
                            f"<p>{html_mod.escape(ph[:500])}</p></details>"
                        )
                if dev_text:
                    parts.append(
                        f"<p><tg-emoji emoji-id=\"5400300524312483961\">❤️</tg-emoji> Developer: "
                        f"{self._linkify_dev(str(dev_text))}</p>"
                    )
                html = "\n".join(parts)
                with contextlib.suppress(Exception):
                    html = to_rich_compatible(html)

                meta_b = None
                with contextlib.suppress(Exception):
                    src = ""
                    origin = getattr(module, "__origin__", "") or ""
                    if origin and not str(origin).startswith("<"):
                        from pathlib import Path as _P
                        if _P(str(origin)).is_file():
                            src = ""  # skip slow full-file read
                    if hasattr(self, "_get_banner_url"):
                        meta_b = self._get_banner_url(src) if src else None
                    elif hasattr(module, "strings"):
                        pass
                # meta from module file via loader helper if present
                with contextlib.suppress(Exception):
                    loader_mod = self.lookup("Loader") or self.lookup("LoaderMod")
                    if loader_mod and hasattr(loader_mod, "_get_banner_url"):
                        origin = getattr(module, "__origin__", "") or ""
                        if origin and not str(origin).startswith("<core"):
                            from pathlib import Path as _P
                            pth = _P(str(origin))
                            if pth.is_file():
                                meta_b = loader_mod._get_banner_url(
                                    ""  # skip slow full-file read
                                )
                burl = meta_b or pick_banner_url(self.config.get("banner_url"))
                if burl:
                    html = inject_banner_html(html, burl, force=True, quote=bool(self.config.get("rich_quote_media")))

                close_mk = [[{"text": "🔻 Закрыть", "action": "close", "style": "danger"}]]
                with contextlib.suppress(Exception):
                    btn = markup_to_tg_rows(close_mk, "")
                    if btn:
                        html = f"{html}\n{btn}"

                if getattr(self.inline, "init_complete", False):
                    try:
                        m = await self.inline.rich(
                            message,
                            html,
                            title=str(_name)[:64],
                            description=self._plain_doc(
                                inspect.getdoc(module), "Module help"
                            )[:80],
                            thumbnail_url=None,
                            reply_markup=close_mk,
                            silent=True,
                        )
                        if m:
                            return
                    except Exception as e:
                        logger.debug("help inline.rich failed: %s", e)
                    try:
                        m = await self.inline.form(
                            text=str(_name)[:120] or "Help",
                            message=message,
                            rich_message=html,
                            reply_markup=close_mk,
                            silent=True,
                        )
                        if m:
                            return
                    except Exception as e:
                        logger.debug("help form rich failed: %s", e)
        except Exception:
            logger.debug("module help rich failed", exc_info=True)

        await utils.answer(
            message,
            f"{reply}<blockquote>{cmds}{inline_cmd}</blockquote>"
            + (
                f"<blockquote>\n{placeholders}</blockquote>"
                if placeholders
                else ""
            )
            + (f"\n\n{self.strings['developer']}".format(self._linkify_dev(str(dev_text))) if (dev_text and not getattr(module, "__origin__", "").startswith("<core")) else "")
            + (f"\n\n{self.strings['not_exact']}" if not exact else "")
            + (
                f"\n{self.strings['core_notice']}"
                if module.__origin__.startswith("<core")
                else ""
            ),
            skip_rich=True,
            **banner_kwargs,
        )

    @loader.command(
        ru_doc="[args] | Помощь с вашими модулями!",
        ua_doc="[args] | допоможіть з вашими модулями!",
        de_doc="[args] | Hilfe mit deinen Modulen!",
    )
    async def help(self, message: Message):
        """[args] | help with your modules!"""

        args = utils.get_args_raw(message)

        raw_banner = str(self.config["banner_url"] or "").strip()
        # Reject garbage saved from broken inline input (transfer msg, etc.)
        def _valid_banner(u: str) -> bool:
            if not u:
                return False
            if "Transferring value" in u or "will be deleted automatically" in u:
                return False
            if u.startswith(("http://", "https://")):
                return True
            try:
                from pathlib import Path as _P
                return _P(u).is_file()
            except Exception:
                return False

        if raw_banner and not _valid_banner(raw_banner):
            # Auto-heal corrupted config
            with contextlib.suppress(Exception):
                self.config["banner_url"] = None
            raw_banner = ""

        banner_url_str = raw_banner or None
        banner = None
        if banner_url_str:
            # Local path / file → send as file (supports large video >20MB)
            local_path = None
            try:
                from pathlib import Path as _P
                p = _P(banner_url_str)
                if p.is_file():
                    local_path = str(p)
            except Exception:
                pass
            if local_path:
                banner = local_path
                banner_url_str = local_path
            elif banner_url_str.startswith(("http://", "https://")):
                if self.config["media_quote"] is True or (
                    getattr(self.client, "hikkari_me", None)
                    and self.client.hikkari_me.premium is False
                ):
                    banner = InputMediaWebPage(banner_url_str)
                else:
                    banner = banner_url_str
            else:
                banner = banner_url_str

        force = False
        if "-f" in args:
            args = args.replace(" -f", "").replace("-f", "")
            force = True

        only_core = False
        if "-c" in args:
            args = args.replace(" -c", "").replace("-c", "")
            only_core = True
            force = True

        only_loaded = False
        if "-l" in args:
            args = args.replace(" -l", "").replace("-l", "")
            only_loaded = True
            force = True

        if args:
            await self.modhelp(message, args)
            return

        hidden = self.get("hide", [])
        shown_warn = False

        plain_ = []
        core_ = []
        no_commands_ = []

        # Deduplicate by class name — prevents phantom double modules in help
        seen_cls: set[str] = set()
        mods_iter = []
        for mod in self.allmodules.modules:
            cls = mod.__class__.__name__
            if cls in seen_cls:
                continue
            seen_cls.add(cls)
            mods_iter.append(mod)

        for mod in mods_iter:
            if not hasattr(mod, "commands"):
                logger.debug("Module %s is not inited yet", mod.__class__.__name__)
                continue

            if mod.__class__.__name__ in self.get("hide", []) and not force:
                continue

            tmp = ""

            try:
                name = mod.strings["name"]
            except KeyError:
                name = getattr(mod, "name", "ERROR")

            placeholders = utils.module_placeholders(mod.__class__.__name__)

            if (
                not getattr(mod, "commands", None)
                and not getattr(mod, "inline_handlers", None)
                and not getattr(mod, "callback_handlers", None)
                and not placeholders
            ):
                no_commands_ += [
                    "\n{} <code>{}</code>".format(self.config["empty_emoji"], name)
                ]
                continue

            core = mod.__origin__.startswith("<core")

            tmp += "\n{} <code>{}</code>".format(
                ("<tg-emoji emoji-id=5778423822940114949>🛡</tg-emoji>" if core else "<tg-emoji emoji-id=5931409969613116639>🛡</tg-emoji>"), name
            )
            first = True

            commands = [
                name
                for name, func in mod.commands.items()
                if await self.allmodules.check_security(message, func) or force
            ]

            for cmd in commands:
                if first:
                    tmp += f": ( {cmd}"
                    first = False
                else:
                    tmp += f" | {cmd}"

            icommands = []

            if force:
                icommands.extend([*mod.inline_handlers.keys()])
            else:
                results = await asyncio.gather(
                    *(
                        self.inline.check_inline_security(
                            func=func,
                            user=(
                                message.sender_id
                                if not message.out
                                else self._client.tg_id
                            ),
                        )
                        for func in mod.inline_handlers.values()
                    )
                )

                icommands = [
                    name
                    for name, passed in zip(mod.inline_handlers.keys(), results)
                    if passed is True
                ]

            for cmd in icommands:
                if first:
                    tmp += f": ( 🤖 {cmd}"
                    first = False
                else:
                    tmp += f" | 🤖 {cmd}"

            for placeholder in placeholders:
                if first:
                    tmp += f": ( {{{placeholder}}}"
                    first = False
                else:
                    tmp += f" | {{{placeholder}}}"

            if commands or icommands or placeholders:
                tmp += " )"
                if core:
                    core_ += [tmp]
                else:
                    plain_ += [tmp]
            elif not shown_warn and (mod.commands or mod.inline_handlers):
                reply = (
                    "<i>You have permissions to execute only these"
                    f" commands</i>\n{reply}"
                )
                shown_warn = True

        plain_.sort(key=str.lower)
        core_.sort(key=str.lower)
        no_commands_.sort(key=str.lower)

        shown_count = len(core_) + len(plain_) + (len(no_commands_) if force else 0)
        hidden_count = 0 if force else sum(
            1 for m in mods_iter if m.__class__.__name__ in hidden
        )
        reply = self.strings["all_header"].format(shown_count, hidden_count)

        # === Heroku 2.2 native Rich help (details sections) ===

        # Rich path is handled below via _send_help_pages / _send_help_rich
        # (early rich_mode block removed — wrong layout)

        async def _send_help_rich(text_header: str, sections: list[tuple[str, str]]) -> bool:
            """
            One Rich message: Core block + Loaded block (details closed).
            Pagination ONLY if total HTML exceeds Telegram Rich limit (~28k).
            Nav buttons only on multi-page; they edit the same message.
            """
            try:
                from ..utils.rich import can_use_rich
                from ..utils.rich_api import pick_banner_url, inject_banner_html, html_table
                if not bool(self.config.get("rich_mode", True)):
                    logger.info("help rich skipped: Help rich_mode off")
                    return False
                if not getattr(self.inline, "init_complete", False):
                    logger.info("help rich skipped: inline bot not ready")
                    return False
                # Native Premium rich preferred; without Premium still use inline Bot API form

                banner_url = pick_banner_url(self.config.get("banner_url"))
                RICH_LIMIT = 28000  # under Bot API rich max 32768

                def _rows_from_joined(joined: str) -> list[tuple[str, str]]:
                    rows: list[tuple[str, str]] = []
                    if not joined or not str(joined).strip():
                        return rows
                    for raw in str(joined).split("\n"):
                        raw = raw.strip()
                        if not raw:
                            continue
                        m = re.search(r"<code>([^<]+)</code>", raw)
                        name = m.group(1) if m else re.sub(r"<[^>]+>", "", raw)[:48]
                        cmds = "—"
                        if ":" in raw:
                            after = raw.split(":", 1)[1]
                            after = re.sub(r"<[^>]+>", "", after).strip().strip(" ()")
                            if after:
                                cmds = after
                        rows.append((f"<code>{name}</code>", cmds))
                    return rows

                def _details_block(title: str, rows: list[tuple[str, str]]) -> str:
                    if not rows:
                        return ""
                    table = html_table(rows, header=("Module", "Commands"))
                    tl = (title or "").lower()
                    if "core" in tl or "встроен" in tl:
                        em = '<tg-emoji emoji-id="5778423822940114949">🛡</tg-emoji>'
                    else:
                        em = '<tg-emoji emoji-id="5931409969613116639">📦</tg-emoji>'
                    return (
                        f"<details>"
                        f"<summary>{em} <b>{title}</b> ({len(rows)})</summary>\n"
                        f"{table}\n"
                        f"</details>"
                    )

                def _build_html(
                    chunks: list[tuple[str, list[tuple[str, str]]]],
                    *,
                    page: int | None = None,
                    pages_total: int | None = None,
                    with_banner: bool = True,
                ) -> str:
                    parts: list[str] = []
                    if with_banner and banner_url:
                        _bu = str(banner_url).split("?", 1)[0].lower()
                        if _bu.endswith((".mp4", ".webm", ".mov")):
                            _fig = f'<figure><video src="{banner_url}"/></figure>'
                        else:
                            _fig = f'<figure><img src="{banner_url}"/></figure>'
                        # Rich help: always quote banner (desired look)
                        _fig = "<blockquote>\n" + _fig + "\n</blockquote>"
                        parts.append(_fig)
                    head = f'<h2><tg-emoji emoji-id="5438496463044752972">⭐</tg-emoji> {text_header}</h2>'
                    # Header already has module count — only show page when multi-page
                    if pages_total and pages_total > 1 and page is not None:
                        head += f"<p><i>{page + 1}/{pages_total}</i></p>"
                    parts.append(head)
                    for title, rows in chunks:
                        blk = _details_block(title, rows)
                        if blk:
                            parts.append(blk)
                    return "\n".join(parts)


                section_rows: list[tuple[str, list[tuple[str, str]]]] = []
                for sec_title, joined in sections:
                    rows = _rows_from_joined(joined)
                    if rows:
                        section_rows.append((sec_title, rows))
                if not section_rows:
                    return False

                full_html = _build_html(section_rows, with_banner=True)

                # Under limit → ONE message, no nav buttons at all
                if len(full_html) <= RICH_LIMIT:
                    m = await self.inline.rich(
                        message,
                        full_html,
                        title="Hikkari Help",
                        description=text_header[:80],
                        thumbnail_url=None,
                        reply_markup=[[{"text": "🔻 Закрыть", "action": "close", "style": "danger"}]],
                        silent=True,
                        pages=None,
                    )
                    return bool(m)


                # Over limit → split into pages that each stay under RICH_LIMIT
                flat: list[tuple[str, str, str]] = []
                for title, rows in section_rows:
                    for name, cmds in rows:
                        flat.append((title, name, cmds))

                pages: list[str] = []
                idx = 0
                n = len(flat)
                while idx < n:
                    lo, hi = 1, n - idx
                    best = 1
                    while lo <= hi:
                        mid = (lo + hi) // 2
                        by: dict[str, list] = {}
                        for title, name, cmds in flat[idx : idx + mid]:
                            by.setdefault(title, []).append((name, cmds))
                        trial = _build_html(
                            list(by.items()),
                            page=len(pages),
                            pages_total=99,
                            with_banner=(len(pages) == 0),
                        )
                        if len(trial) <= RICH_LIMIT:
                            best = mid
                            lo = mid + 1
                        else:
                            hi = mid - 1
                    by = {}
                    for title, name, cmds in flat[idx : idx + best]:
                        by.setdefault(title, []).append((name, cmds))
                    pages.append(
                        _build_html(
                            list(by.items()),
                            page=len(pages),
                            pages_total=99,
                            with_banner=(len(pages) == 0),
                        )
                    )
                    idx += best

                real_total = max(1, len(pages))
                if real_total > 1:
                    pages = [
                        re.sub(r"\d+/99", f"{pi + 1}/{real_total}", html, count=1)
                        for pi, html in enumerate(pages)
                    ]

                # Always put config banner into first page (random local/http works)
                if banner_url:
                    pages[0] = inject_banner_html(pages[0], banner_url, force=True, quote=bool(self.config.get("rich_quote_media")))
                    if real_total > 1:
                        pages = list(pages)
                        pages[0] = inject_banner_html(pages[0], banner_url, force=True, quote=bool(self.config.get("rich_quote_media")))
                # Same path as HikkariFind: form + rich_message (quote works here)
                _rm = pages[0]
                try:
                    from ..utils.rich_api import to_rich_compatible
                    _rm = to_rich_compatible(_rm)
                except Exception:
                    pass
                m = await self.inline.form(
                    text=text_header[:80] or "Hikkari Help",
                    message=message,
                    reply_markup=None,
                    silent=True,
                    rich_message=_rm,
                )
                # Large video banner can break Rich → retry without media
                if not m and banner_url:
                    plain_html = pages[0]
                    if plain_html.lower().startswith("<figure"):
                        import re as _re
                        plain_html = _re.sub(
                            r"<figure\b[^>]*>.*?</figure>\s*",
                            "",
                            plain_html,
                            count=1,
                            flags=_re.I | _re.S,
                        )
                    m = await self.inline.rich(
                        message,
                        plain_html,
                        title="Hikkari Help",
                        description=text_header[:80],
                        thumbnail_url=None,
                        reply_markup=[[{"text": "🔻 Закрыть", "action": "close", "style": "danger"}]],
                        silent=True,
                        pages=None,
                        page=0,
                    )
                return bool(m)
            except Exception:
                logger.debug("help rich failed", exc_info=True)
                return False


        async def _send_help_pages(text_header: str, sections: list[tuple[str, list[str]]]) -> bool:
            """
            Rich (if on) or classic message.
            Inline pagination ONLY when classic text would exceed Telegram ~4096 limit.
            """
            try:
                entries = []
                for sec, lines in sections:
                    for ln in lines:
                        if ln.strip():
                            entries.append((sec, ln.strip()))
                if not entries:
                    return False

                # Prefer Rich when enabled (own limit ~28k; nav only if multi-page inside rich)
                if await _send_help_rich(
                    text_header,
                    [(s, "\n".join(ls)) for s, ls in sections],
                ):
                    return True

                # Build full classic body (same structure as utils.answer fallback)
                bodies = []
                for sec, lines in sections:
                    joined = "".join(lines)
                    if joined.strip():
                        bodies.append(joined)
                # Approximate plain length (strip tags for limit check)
                raw_html = text_header + "\n" + "\n".join(bodies)
                plain_approx = re.sub(r"<[^>]+>", "", raw_html)
                TG_LIMIT = 4000  # leave margin under 4096

                # Under limit → let caller send normal message (no inline, no fake pages)
                if len(plain_approx) <= TG_LIMIT:
                    return False

                # Over limit → pack by ~3900 chars, keep Core/Loaded blockquotes
                LIMIT = 3900

                def build_pages():
                    pages = []
                    cur_parts = [text_header]
                    cur_len = len(re.sub(r"<[^>]+>", "", text_header))
                    cur_sec = None
                    sec_buf = []

                    def flush_sec():
                        nonlocal cur_parts, cur_len, sec_buf, cur_sec
                        if not sec_buf:
                            return
                        body = "\n".join(sec_buf)
                        chunk = f"<blockquote><b>{cur_sec or ''}</b>\n{body}</blockquote>"
                        plain = len(re.sub(r"<[^>]+>", "", chunk))
                        if cur_len + plain > LIMIT and len(cur_parts) > 1:
                            pages.append("\n".join(cur_parts))
                            cur_parts = [f"{text_header}\n<i>…</i>", chunk]
                            cur_len = len(re.sub(r"<[^>]+>", "", "\n".join(cur_parts)))
                        else:
                            cur_parts.append(chunk)
                            cur_len += plain
                        sec_buf = []

                    for sec, ln in entries:
                        if cur_sec is None:
                            cur_sec = sec
                        if sec != cur_sec:
                            flush_sec()
                            cur_sec = sec
                        # line alone might exceed — still append
                        trial = sec_buf + [ln]
                        trial_body = "\n".join(trial)
                        trial_chunk = f"<blockquote><b>{sec}</b>\n{trial_body}</blockquote>"
                        trial_plain = len(re.sub(r"<[^>]+>", "", trial_chunk))
                        if sec_buf and cur_len + trial_plain > LIMIT:
                            flush_sec()
                            cur_sec = sec
                            if cur_len > len(re.sub(r"<[^>]+>", "", text_header)) + 10:
                                pages.append("\n".join(cur_parts))
                                cur_parts = [f"{text_header}\n<i>…</i>"]
                                cur_len = len(re.sub(r"<[^>]+>", "", cur_parts[0]))
                        sec_buf.append(ln)
                    flush_sec()
                    if len(cur_parts) > 1 or (cur_parts and cur_parts[0] != text_header):
                        pages.append("\n".join(cur_parts))
                    if not pages:
                        pages = [text_header]
                    return pages

                pages = build_pages()
                total_pages = len(pages)

                def page_text(page: int) -> str:
                    page = max(0, min(page, total_pages - 1))
                    return pages[page]

                async def goto(call, page: int):
                    page = max(0, min(page, total_pages - 1))
                    btns = []
                    row = []
                    for i in range(total_pages):
                        label = f"·{i+1}·" if i == page else str(i + 1)
                        row.append({"text": label, "callback": goto, "args": (i,)})
                        if len(row) >= 8:
                            btns.append(row)
                            row = []
                    if row:
                        btns.append(row)
                    btns.append([{"text": "❌", "action": "close", "style": "danger"}])
                    await call.edit(page_text(page), reply_markup=btns)

                first_btns = []
                row = []
                for i in range(total_pages):
                    label = f"·{i+1}·" if i == 0 else str(i + 1)
                    row.append({"text": label, "callback": goto, "args": (i,)})
                    if len(row) >= 8:
                        first_btns.append(row)
                        row = []
                if row:
                    first_btns.append(row)
                first_btns.append([{"text": "❌", "action": "close", "style": "danger"}])

                await self.inline.form(
                    page_text(0),
                    message,
                    reply_markup=first_btns,
                    silent=True,
                )
                return True
            except Exception:
                logger.debug("help pages failed", exc_info=True)
                return False





        async def _send_classic_help(text_header: str, sections: list[tuple[str, list[str]]]) -> bool:
            """Classic help: separate blockquotes for Core/Loaded; paginate only at limit."""
            try:
                icon = self.config.get("desc_icon") or ""
                # Preserve section identity (Core vs Loaded) as separate blocks
                blocks: list[tuple[str, list[str]]] = []
                for sec, lines in sections:
                    cleaned = [ln for ln in lines if str(ln).strip()]
                    if cleaned:
                        blocks.append((sec, cleaned))
                if not blocks:
                    return False

                LIMIT = 3900

                def render_page(page_blocks: list[tuple[str, list[str]]], *, with_header: bool) -> str:
                    parts: list[str] = []
                    if with_header:
                        parts.append(f"{icon} {text_header}")
                    for _sec, lines in page_blocks:
                        body = "".join(lines)
                        if body.strip():
                            parts.append(f"<blockquote expandable>{body}</blockquote>")
                    return "\n".join(parts)

                # Greedy pack lines into pages without breaking section identity:
                # walk lines in order; when adding next line would exceed LIMIT, start new page.
                pages: list[list[tuple[str, list[str]]]] = []
                # current page: list of (sec, lines_on_this_page)
                cur: list[tuple[str, list[str]]] = []
                cur_sec = None
                cur_lines: list[str] = []

                def flush_sec():
                    nonlocal cur_sec, cur_lines
                    if cur_sec is not None and cur_lines:
                        cur.append((cur_sec, list(cur_lines)))
                    cur_sec = None
                    cur_lines = []

                def flush_page():
                    nonlocal cur
                    flush_sec()
                    if cur:
                        pages.append(cur)
                        cur = []

                def page_len_if_add(sec: str, line: str) -> int:
                    # simulate adding line to current page
                    trial = []
                    for s, ls in cur:
                        trial.append((s, list(ls)))
                    if cur_sec is not None:
                        if trial and trial[-1][0] == cur_sec:
                            trial[-1] = (cur_sec, trial[-1][1] + cur_lines + [line])
                        else:
                            trial.append((cur_sec, list(cur_lines) + [line]))
                    else:
                        # new sec on this page
                        if trial and trial[-1][0] == sec:
                            trial[-1] = (sec, trial[-1][1] + [line])
                        else:
                            trial.append((sec, [line]))
                    return len(render_page(trial, with_header=(len(pages) == 0)))

                for sec, lines in blocks:
                    for line in lines:
                        # If current page empty, always take the line
                        empty = not cur and not cur_lines
                        if empty:
                            cur_sec = sec
                            cur_lines = [line]
                            continue
                        # same section continues
                        if cur_sec is None:
                            cur_sec = sec
                        if sec != cur_sec:
                            # section boundary — try keep on same page first
                            trial_len = page_len_if_add(sec, line)
                            if trial_len <= LIMIT:
                                flush_sec()
                                cur_sec = sec
                                cur_lines = [line]
                            else:
                                flush_page()
                                cur_sec = sec
                                cur_lines = [line]
                            continue
                        # same section: try add line
                        trial_len = page_len_if_add(sec, line)
                        if trial_len <= LIMIT:
                            cur_lines.append(line)
                        else:
                            flush_page()
                            cur_sec = sec
                            cur_lines = [line]
                flush_page()

                if not pages:
                    return False

                def page_html(i: int) -> str:
                    return render_page(pages[i], with_header=(i == 0))

                total = len(pages)

                # Single page — plain message, no inline form
                if total == 1:
                    await utils.answer(
                        message,
                        page_html(0),
                        file=banner,
                        invert_media=self.config["invert_media"],
                        photo=banner_url_str,
                        skip_rich=True,
                    )
                    return True

                if not getattr(self.inline, "init_complete", False):
                    await utils.answer(
                        message,
                        page_html(0)[:LIMIT],
                        file=banner,
                        invert_media=self.config["invert_media"],
                        photo=banner_url_str,
                        skip_rich=True,
                    )
                    return True

                def page_buttons(cur_page: int) -> list:
                    """Numbered page buttons (jump), max ~8 per row."""
                    rows = []
                    row = []
                    for i in range(total):
                        label = f"· {i + 1} ·" if i == cur_page else str(i + 1)
                        row.append({"text": label, "callback": goto, "args": (i,)})
                        if len(row) >= 8:
                            rows.append(row)
                            row = []
                    if row:
                        rows.append(row)
                    rows.append([{"text": "🔻 Close", "action": "close", "style": "danger"}])
                    return rows

                async def goto(call, page: int):
                    page = max(0, min(int(page), total - 1))
                    await call.edit(page_html(page), reply_markup=page_buttons(page))

                await self.inline.form(
                    page_html(0),
                    message=message if getattr(message, "out", False) else utils.get_chat_id(message),
                    reply_markup=page_buttons(0),
                    silent=True,
                )
                return True
            except Exception:
                logger.debug("classic help failed", exc_info=True)
                return False

        match True:
            case _ if only_core:
                if bool(self.config.get("rich_mode", True)) and await _send_help_pages(reply, [("Core", core_)]):
                    return
                if await _send_classic_help(reply, [("Core", core_)]):
                    return
            case _ if only_loaded:
                if bool(self.config.get("rich_mode", True)) and await _send_help_pages(reply, [("Loaded", plain_ + (no_commands_ if force else []))]):
                    return
                if await _send_classic_help(reply, [("Loaded", plain_ + (no_commands_ if force else []))]):
                    return
            case _:
                if bool(self.config.get("rich_mode", True)) and await _send_help_pages(reply, [("Core", core_), ("Loaded", plain_ + (no_commands_ if force else []))]):
                    return
                if await _send_classic_help(reply, [("Core", core_), ("Loaded", plain_ + (no_commands_ if force else []))]):
                    return


    @loader.command(
        ru_doc="| Ссылка на чат помощи",
        ua_doc="| посилання для чату служби підтримки",
        de_doc="| Link zum Support-Chat",
    )
    async def support(self, message):
        """| link for support chat"""

        await utils.answer(
            message,
            self.strings["offchats"],
        )
