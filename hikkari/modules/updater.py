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

import ast
import asyncio
import html as html_mod
import re
from pathlib import Path
import contextlib
import errno
import json
import contextlib
import logging
import os
import os
import subprocess
import sys
import threading
import time
import typing

import aiohttp
import git
from git import GitCommandError, Repo
from hikkaritl.tl.functions.messages import (
    GetDialogFiltersRequest,
    UpdateDialogFilterRequest,
)
from hikkaritl.tl.types import (
    DialogFilter,
    InputBotInlineMessageID,
    InputBotInlineMessageID64,
    Message,
    TextWithEntities,
)

from .. import loader, utils, version
from .._internal import restart
from ..inline.types import BotInlineCall, InlineCall

logger = logging.getLogger(__name__)
_UPDATE_PROC_LOCK = threading.Lock()
_UPDATE_IN_PROGRESS = False
NO_GIT = os.environ.get("HEROKU_NO_GIT") == "1"

os.environ["GIT_TERMINAL_PROMPT"] = "0"
os.environ["GIT_ASKPASS"] = "echo"


@loader.tds
class UpdaterMod(loader.Module):
    """Updates itself, tracks latest Hikkari releases, and notifies you, if update is required"""

    strings = {"name": "Updater"}
    # `git fetch` over the network; poller() itself still runs every 60s locally
    _GIT_FETCH_INTERVAL = 120
    _EMFILE_FETCH_BACKOFF = 900

    def __init__(self):
        # git calls run in worker threads → serialize them (no parallel fetches)
        self._git_lock = threading.Lock()
        self._notified = None
        self._notify_busy = False
        self._last_emfile_warning = 0.0
        self._last_git_fetch = 0.0
        self._git_fetch_backoff_until = 0.0
        self.config = loader.ModuleConfig(
            loader.ConfigValue(
                "GIT_ORIGIN_URL",
                "https://github.com/Wers1xx/Hikkari",
                lambda: self.strings["origin_cfg_doc"],
                validator=loader.validators.Link(),
            ),
            loader.ConfigValue(
                "beta_users",
                [],
                "Optional LOCAL extra beta IDs. Main list is on GitHub: "
                "assets/beta_users.txt (raw.githubusercontent.com/Wers1xx/Hikkari/master/...). "
                "Does NOT grant .branch beta. Access is ONLY via GitHub assets/beta_users.txt",
                validator=loader.validators.Series(validator=loader.validators.Integer()),
            ),
            loader.ConfigValue(
                "disable_notifications",
                False,
                doc=lambda: self.strings["_cfg_doc_disable_notifications"],
                validator=loader.validators.Boolean(),
            ),
            loader.ConfigValue(
                "autoupdate",
                False,
                doc=lambda: self.strings["_cfg_doc_autoupdate"],
                validator=loader.validators.Boolean(),
            ),
        )


    def _repo_dir(self) -> str:
        return os.path.dirname(utils.get_base_dir())

    def _current_branch(self) -> str:
        """Live branch: git HEAD → preferred_branch in DB → version.branch → master."""
        try:
            from .._internal import get_branch_name
            b = get_branch_name(self._repo_dir())
            if b and b not in ("HEAD", "detached"):
                return b
        except Exception:
            pass
        pref = None
        with contextlib.suppress(Exception):
            pref = self.get("preferred_branch")
        if not pref:
            with contextlib.suppress(Exception):
                pref = self._db.get("Updater", "preferred_branch", None)
        if isinstance(pref, str) and pref.strip():
            return pref.strip()
        return getattr(version, "branch", None) or "master"

    def _persist_branch(self, name: str) -> None:
        name = (name or "master").strip()
        with contextlib.suppress(Exception):
            self.set("preferred_branch", name)
        with contextlib.suppress(Exception):
            self._db.set("Updater", "preferred_branch", name)
        with contextlib.suppress(Exception):
            version.branch = name
        with contextlib.suppress(Exception):
            marker = os.path.join(self._repo_dir(), ".hikkari_branch")
            with open(marker, "w", encoding="utf-8") as f:
                f.write(name)

    def _fetch_branch(self, branch: str | None = None) -> None:
        """Fetch origin/<branch> explicitly (works with single-branch clones)."""
        branch = branch or self._current_branch()
        repo_dir = self._repo_dir()
        try:
            subprocess.run(
                [
                    "git",
                    "fetch",
                    "--quiet",
                    "origin",
                    f"+refs/heads/{branch}:refs/remotes/origin/{branch}",
                ],
                cwd=repo_dir,
                timeout=30,
                capture_output=True,
                check=False,
            )
        except Exception as e:
            logger.debug("fetch branch %s failed: %s", branch, e)
            try:
                subprocess.run(
                    ["git", "fetch", "--quiet", "origin"],
                    cwd=repo_dir,
                    timeout=30,
                    capture_output=True,
                    check=False,
                )
            except Exception as e2:
                logger.debug("fetch origin failed: %s", e2)

    async def _ensure_preferred_branch(self) -> None:
        """If DB says beta but git is on master — re-checkout and keep it."""
        if NO_GIT:
            return
        pref = None
        with contextlib.suppress(Exception):
            pref = self.get("preferred_branch") or self._db.get(
                "Updater", "preferred_branch", None
            )
        if not isinstance(pref, str) or not pref.strip():
            cur = self._current_branch()
            self._persist_branch(cur)
            return
        pref = pref.strip()
        cur = self._current_branch()
        if cur == pref:
            self._persist_branch(pref)
            return
        logger.warning(
            "Branch drift: git=%s preferred=%s — restoring preferred", cur, pref
        )
        try:
            await utils.run_sync(self._fetch_branch, pref)
            with git.Repo(self._repo_dir()) as repo:
                try:
                    repo.git.checkout("-B", pref, f"origin/{pref}")
                except Exception:
                    if pref in repo.heads:
                        repo.heads[pref].checkout(force=True)
                    else:
                        raise
                with contextlib.suppress(Exception):
                    repo.heads[pref].set_tracking_branch(
                        repo.remotes.origin.refs[pref]
                    )
            self._persist_branch(pref)
            logger.info("Restored branch %s", pref)
        except Exception:
            logger.exception("Failed to restore preferred branch %s", pref)


    async def _set_autoupdate_state(self, call: BotInlineCall, state: bool):
        self.set("autoupdate_answered", True)
        self.config["autoupdate"] = state

        text = (
            self.strings["autoupdate_on"]
            if state
            else self.strings["autoupdate_off"].format(prefix=self.get_prefix())
        )

        await self.inline.bot(call.answer(text, show_alert=True))
        await call.delete()

    @staticmethod
    def _is_emfile_error(error: BaseException) -> bool:
        current: BaseException | None = error
        while current is not None:
            if isinstance(current, OSError) and current.errno in (errno.EMFILE, errno.EAGAIN):
                return True

            current = current.__cause__ or current.__context__

        return False

    def _log_git_poll_error(self, error: Exception):
        if self._is_emfile_error(error):
            now = time.monotonic()
            self._git_fetch_backoff_until = max(
                self._git_fetch_backoff_until,
                now + self._EMFILE_FETCH_BACKOFF,
            )
            if now - self._last_emfile_warning >= 300:
                logger.warning(
                    "Failed to build changelog: too many open files; "
                    "pausing remote fetch attempts"
                )
                self._last_emfile_warning = now
        else:
            logger.exception("Failed to build changelog")

    def _format_changelog(self, commits: list[typing.Any]) -> str:
        entries = []
        for commit in commits[:10]:
            message = commit.message
            if isinstance(message, bytes):
                message = message.decode(errors="replace")

            title = message.splitlines()[0] if message.splitlines() else commit.hexsha
            entries.append(
                f"<b>{commit.hexsha[:7]}</b>:" f" <i>{utils.escape_html(title)}</i>"
            )

        res = "\n".join(entries)

        if len(commits) > 10:
            res += "\n" + self.strings["more"].format(len(commits) - 10).lstrip("\n")

        return res

    def _get_update_state(self) -> tuple[str, str, str | typing.Literal[False]]:
        with self._git_lock:
            return self._get_update_state_locked()

    def _get_update_state_locked(
        self,
    ) -> tuple[str, str, str | typing.Literal[False]]:
        with git.Repo() as repo:
            origin = repo.remote("origin")
            now = time.monotonic()
            if now >= self._git_fetch_backoff_until:
                # First poll always fetches; then every _GIT_FETCH_INTERVAL seconds
                if (
                    self._last_git_fetch == 0.0
                    or now - self._last_git_fetch >= self._GIT_FETCH_INTERVAL
                ):
                    br = self._current_branch()
                    logger.debug("Fetching changelog from %s branch=%s", origin.url, br)
                    try:
                        self._fetch_branch(br)
                    except Exception as e:
                        logger.debug("git fetch skipped: %s", e)
                    self._last_git_fetch = now
            else:
                logger.debug(
                    "Skipping changelog fetch for %.0f more seconds after EMFILE",
                    self._git_fetch_backoff_until - now,
                )

            current = repo.head.commit.hexsha
            branch = self._current_branch()
            # If no local commits ahead of origin tracking, force one fetch (stale origin common on hosts)
            try:
                commits = [*repo.iter_commits(f"HEAD..origin/{branch}")]
            except Exception:
                commits = []
            if not commits:
                with contextlib.suppress(Exception):
                    origin.fetch(
                        refspec=f"+refs/heads/{branch}:refs/remotes/origin/{branch}"
                    )
                    self._last_git_fetch = time.monotonic()
                with contextlib.suppress(Exception):
                    commits = [*repo.iter_commits(f"HEAD..origin/{branch}")]
            try:
                latest = next(
                    repo.iter_commits(f"origin/{branch}", max_count=1)
                ).hexsha
            except Exception:
                latest = current

            return (
                current,
                latest,
                self._format_changelog(commits) if commits else False,
            )

    def get_changelog(self) -> str | typing.Literal[False]:
        if NO_GIT:
            return False
        try:
            return self._get_update_state()[2]
        except Exception as e:
            self._log_git_poll_error(e)
            return False

    def get_latest(self) -> str:
        if NO_GIT:
            return ""
        try:
            with git.Repo() as repo:
                return next(
                    repo.iter_commits(f"origin/{self._current_branch()}", max_count=1)
                ).hexsha
        except Exception:
            return ""

    @loader.loop(interval=60, autostart=True)
    async def poller_announcement(self):
        async with aiohttp.ClientSession() as session:
            try:
                url = "https://api.github.com/repos/Wers1xx/assets/contents/hikkari/announcment.txt"
                r = await session.get(
                    url,
                    timeout=aiohttp.ClientTimeout(total=10),
                    headers={"Accept": "application/vnd.github.v3.raw"},
                )

                match r.status:
                    case 200:
                        announcement = (await r.text()).strip()
                        previous = self.get("announcement", "")
                        if announcement and announcement != previous:
                            await self.inline.bot.send_message(
                                self.tg_id,
                                self.strings["announcement"].format(announcement),
                            )
                            self.set("announcement", announcement)
                    case _:
                        pass
            except Exception:
                pass

    def _markup(self):
        """Update / Diff buttons."""
        buttons = [
            [
                {
                    "text": self._ui("update"),
                    "data": "hikkari/update",
                    "style": "primary",
                }
            ],
            [
                {"text": self._ui("diff"), "data": "hikkari/upd_diff"},
                {"text": self._ui("ignore"), "data": "hikkari/ignore_upd"},
            ],
        ]
        try:
            return self.inline.generate_markup(buttons)
        except Exception:
            return buttons

    def _markup_rows(self) -> list:
        """Raw rows for Bot API inline_keyboard."""
        return [
            [{"text": self._ui("update"), "callback_data": "hikkari/update"}],
            [
                {"text": self._ui("diff"), "callback_data": "hikkari/upd_diff"},
                {"text": self._ui("ignore"), "callback_data": "hikkari/ignore_upd"},
            ],
        ]

    _UI_BASE = {
        "title": "Hikkari update available",
        "update": "🔄 Update",
        "diff": "📄 Diff",
        "ignore": "🚫 Ignore",
        "more": "…and {} more commits",
        "diff_title": "What changed in this update",
        "files": "files",
        "no_diff": "Could not load the diff.",
        "diff_file": "Full diff",
    }
    _UI_RU = {
        "title": "Доступно обновление Hikkari",
        "update": "🔄 Обновить",
        "diff": "📄 Diff",
        "ignore": "🚫 Игнорировать",
        "more": "…и ещё {} коммитов",
        "diff_title": "Что изменилось в этом обновлении",
        "files": "файлов",
        "no_diff": "Не удалось получить diff.",
        "diff_file": "Полный diff",
    }
    _LANG_ALIASES = {
        "ua": "uk", "jp": "ja", "kr": "ko", "cn": "zh-CN", "zh": "zh-CN",
        "kz": "kk", "br": "pt", "tr_TR": "tr", "ge": "ka", "kg": "ky",
        "tj": "tg", "uz_UZ": "uz", "ar": "ar", "it": "it", "de": "de",
        "es": "es", "fr": "fr", "tt": "tt", "neofit": "ru", "leet": "en",
        "otaku": "ja", "owo": "en", "tiktok": "ru", "ru": "ru", "en": "en",
    }

    def _user_lang(self) -> str:
        raw = (
            self._db.get("hikkari.translations", "lang", None)
            or self._db.get("Settings", "lang", None)
            or "en"
        )
        raw = str(raw).split()[0].strip()
        if raw in self._LANG_ALIASES:
            return self._LANG_ALIASES[raw]
        low = raw.lower().replace("_", "-")
        return self._LANG_ALIASES.get(low.split("-")[0], low.split("-")[0] or "en")

    def _ui(self, key: str) -> str:
        """UI text in userbot language (sync: cached translation or English)."""
        lang = self._user_lang()
        if lang == "ru":
            return self._UI_RU[key]
        base = self._UI_BASE[key]
        if lang == "en":
            return base
        return (self.get("tr_cache", {}) or {}).get(self._tr_key(base, lang), base)

    @staticmethod
    def _tr_key(text: str, lang: str) -> str:
        import hashlib

        return hashlib.sha1(f"{lang}\0{text}".encode()).hexdigest()[:20]

    def _translate_sync(self, text: str, lang: str) -> str | None:
        import requests as _rq

        r = _rq.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": "auto", "tl": lang, "dt": "t", "q": text},
            timeout=6,
        )
        r.raise_for_status()
        data = r.json()
        out = "".join(seg[0] for seg in data[0] if seg and seg[0])
        if len(data) > 2 and isinstance(data[2], str) and data[2].split("-")[0] == lang.split("-")[0]:
            return text  # already in target language
        return out or None

    async def _tr(self, text: str, lang: str | None = None) -> str:
        """Translate text into the userbot language (cached, falls back to source)."""
        lang = lang or self._user_lang()
        if not text or lang in ("en", "") and text.isascii() and lang == "en":
            return text
        key = self._tr_key(text, lang)
        cache = self.get("tr_cache", {}) or {}
        if key in cache:
            return cache[key]
        try:
            res = await utils.run_sync(self._translate_sync, text, lang)
        except Exception:
            logger.debug("translate failed", exc_info=True)
            return text
        if not res:
            return text
        cache[key] = res
        if len(cache) > 400:
            for k in list(cache)[:100]:
                cache.pop(k, None)
        with contextlib.suppress(Exception):
            self.set("tr_cache", cache)
        return res

    async def _warm_ui(self):
        lang = self._user_lang()
        if lang in ("en", "ru"):
            return
        await asyncio.gather(
            *(self._tr(v, lang) for v in self._UI_BASE.values()),
            return_exceptions=True,
        )

    @staticmethod
    def _commit_msg(commit) -> tuple[str, str]:
        msg = commit.message
        if isinstance(msg, bytes):
            msg = msg.decode(errors="replace")
        msg = (msg or "").strip()
        title, _, body = msg.partition("\n")
        return title.strip() or commit.hexsha[:7], body.strip()

    async def _build_update_notice(self, current: str, pending: str, commits: list) -> str:
        await self._warm_ui()
        lang = self._user_lang()
        shown = commits[:3]
        titles = await asyncio.gather(
            *(self._tr(self._commit_msg(c)[0], lang) for c in shown),
            return_exceptions=True,
        )
        lines = []
        for c, t in zip(shown, titles):
            if isinstance(t, Exception):
                t = self._commit_msg(c)[0]
            t = str(t)
            if len(t) > 90:
                t = t[:89] + "…"
            lines.append(f"• <code>{c.hexsha[:7]}</code> {utils.escape_html(t)}")
        extra = len(commits) - len(shown)
        if extra > 0:
            lines.append(f"<i>{utils.escape_html(self._ui('more').format(extra))}</i>")
        title = self._ui("title")
        return (
            f"<tg-emoji emoji-id=5280488503170335617>⚜️</tg-emoji> <b>{utils.escape_html(title)}</b>\n"
            f"<code>{current[:7]}</code> → <code>{pending[:7]}</code>\n\n"
            f"<blockquote>" + "\n".join(lines) + "</blockquote>"
        )

    def _collect_diff(self, current: str, pending: str):
        """(commit list, per-commit file stats, full unified diff) for HEAD..origin."""
        with git.Repo() as repo:
            br = self._current_branch()
            commits = [*repo.iter_commits(f"HEAD..origin/{br}")]
            stats = []
            for c in commits[:15]:
                try:
                    files = c.stats.files
                except Exception:
                    files = {}
                stats.append(files)
            try:
                full = repo.git.diff(f"HEAD..origin/{br}", "--no-color")
            except Exception:
                full = ""
        return commits, stats, full

    async def _send_diff(self, call):
        try:
            commits, stats, full = await utils.run_sync(self._collect_diff, "", "")
        except Exception:
            logger.exception("diff collect failed")
            commits, stats, full = [], [], ""
        if not commits:
            await call.answer(self._ui("no_diff"), show_alert=True)
            return
        with contextlib.suppress(Exception):
            await call.answer()
        await self._warm_ui()
        lang = self._user_lang()
        shown = commits[:15]
        titles = await asyncio.gather(
            *(self._tr(self._commit_msg(c)[0], lang) for c in shown),
            return_exceptions=True,
        )
        bodies = await asyncio.gather(
            *(self._tr(self._commit_msg(c)[1][:700], lang) if self._commit_msg(c)[1] else asyncio.sleep(0, "") for c in shown),
            return_exceptions=True,
        )
        blocks = []
        for c, t, b, files in zip(shown, titles, bodies, stats):
            t = self._commit_msg(c)[0] if isinstance(t, Exception) else t
            b = "" if isinstance(b, Exception) else b
            ins = sum(f.get("insertions", 0) for f in files.values())
            dele = sum(f.get("deletions", 0) for f in files.values())
            block = [f"<b><code>{c.hexsha[:7]}</code> {utils.escape_html(str(t))}</b>"]
            if b:
                block.append(f"<blockquote expandable>{utils.escape_html(str(b))}</blockquote>")
            if files:
                flist = "\n".join(
                    f"<code>{utils.escape_html(path)}</code> +{v.get('insertions', 0)} −{v.get('deletions', 0)}"
                    for path, v in list(files.items())[:8]
                )
                more = len(files) - 8
                if more > 0:
                    flist += f"\n<i>+{more}</i>"
                block.append(
                    f"<i>{len(files)} {utils.escape_html(self._ui('files'))}, +{ins} −{dele}</i>\n{flist}"
                )
            blocks.append("\n".join(block))

        import io

        plain = []
        short = [f"<tg-emoji emoji-id=5956561916573782596>📄</tg-emoji> <b>{utils.escape_html(self._ui('diff_title'))}</b>"]
        for c, t, files in zip(shown, titles, stats):
            t = self._commit_msg(c)[0] if isinstance(t, Exception) else t
            ins = sum(f.get("insertions", 0) for f in files.values())
            dele = sum(f.get("deletions", 0) for f in files.values())
            short.append(
                f"<code>{c.hexsha[:7]}</code> {utils.escape_html(str(t))[:90]} "
                f"<i>(+{ins} −{dele})</i>"
            )
        caption = short[0]
        for line in short[1:]:
            if len(caption) + len(line) + 1 > 980:
                caption += f"\n<i>+{len(short) - 1 - caption.count(chr(10))}…</i>"
                break
            caption += "\n" + line

        for blk in blocks:
            plain.append(re.sub(r"<[^>]+>", "", blk.replace("</blockquote>", "\n")))
        header = f"{self._ui('diff_title')}\n\n" + "\n\n".join(html_mod.unescape(x) for x in plain)
        payload = (header + "\n\n" + "=" * 60 + "\n\n" + (full or "")).encode(
            "utf-8", errors="replace"
        )
        f = io.BytesIO(payload)
        f.name = f"hikkari-{commits[-1].hexsha[:7]}-{commits[0].hexsha[:7]}.diff"

        rows = [
            {"text": self._ui("update"), "data": "hikkari/update", "style": "primary"},
            {"text": self._ui("ignore"), "data": "hikkari/ignore_upd"},
        ]
        try:
            markup = self.inline.generate_markup(rows)
        except Exception:
            markup = None
        bot = self.inline.bot
        chat = int(self.tg_id)
        sent = None
        try:
            sent = await bot.send_document(
                chat, f, caption=caption, reply_markup=markup
            )
        except Exception:
            logger.exception("diff document send failed")
        if sent is not None:
            with contextlib.suppress(Exception):
                await call.delete()

    async def _send_update_widget(
        self,
        current: str,
        pending: str,
        commits_raw: list | None = None,
        changelog_text: str = "",
    ) -> object | None:
        """Bot API 10.4 HTML widget changelog in bot PM. Falls back to None."""
        token = None
        with contextlib.suppress(Exception):
            token = getattr(self.inline, "_token", None) or getattr(
                self.inline, "token", None
            )
        if not token:
            with contextlib.suppress(Exception):
                token = self._db.get("hikkari.inline", "bot_token", None) or self._db.get(
                    "hikka.inline", "bot_token", None
                )
        if not token:
            return None

        try:
            from ..utils.widgets import (
                build_changelog_widget_html,
                send_widget,
                split_commits,
            )
        except Exception:
            logger.debug("widgets util missing", exc_info=True)
            return None

        buckets = {"added": [], "fixed": [], "changed": [], "removed": [], "docs": [], "other": []}
        if commits_raw:
            with contextlib.suppress(Exception):
                buckets = split_commits(commits_raw, limit=20)
        elif changelog_text:
            # Parse plain changelog lines into other
            for line in str(changelog_text).splitlines():
                line = line.strip().lstrip("-•* ").strip()
                if line:
                    buckets["other"].append(line[:90])

        html = build_changelog_widget_html(
            current=current or "",
            pending=pending or "",
            commits=buckets,
            branch=self._current_branch() if hasattr(self, "_current_branch") else "master",
            lang=str(
                (
                    self._db.get("hikkari.translations", "lang", None)
                    or self._db.get("Settings", "lang", None)
                    or "ru"
                )
                if getattr(self, "_db", None)
                else "ru"
            ),
        )
        lang_code = str(
            (
                self._db.get("hikkari.translations", "lang", None)
                or self._db.get("Settings", "lang", None)
                or "ru"
            )
            if getattr(self, "_db", None)
            else "ru"
        ).lower()[:2]
        _cap = {
            "ru": (
                "<tg-emoji emoji-id=5280488503170335617>⚜️</tg-emoji> <b>Доступно обновление Hikkari</b>\n"
                "<code>{c}</code> → <code>{p}</code>\n"
                "Нажми виджет ниже, чтобы увидеть список изменений."
            ),
            "en": (
                "<tg-emoji emoji-id=5280488503170335617>⚜️</tg-emoji> <b>Hikkari update available</b>\n"
                "<code>{c}</code> → <code>{p}</code>\n"
                "Tap the widget below to see the changelog."
            ),
            "uk": (
                "<tg-emoji emoji-id=5280488503170335617>⚜️</tg-emoji> <b>Доступне оновлення Hikkari</b>\n"
                "<code>{c}</code> → <code>{p}</code>\n"
                "Натисни віджет нижче, щоб побачити список змін."
            ),
            "uz": (
                "<tg-emoji emoji-id=5280488503170335617>⚜️</tg-emoji> <b>Hikkari yangilanishi mavjud</b>\n"
                "<code>{c}</code> → <code>{p}</code>\n"
                "O'zgarishlar ro'yxatini ko'rish uchun vidjetni bosing."
            ),
        }
        cap_tpl = _cap.get(lang_code) or _cap["en"]
        caption = cap_tpl.format(c=(current or "")[:7], p=(pending or "")[:7])
        ikb = {"inline_keyboard": self._markup_rows()}
        result = await send_widget(
            token,
            int(self.tg_id),
            html,
            caption=caption,
            width=0,
            height=0,
            reply_markup=ikb,
            parse_mode="HTML",
        )
        if result is None:
            return None
        # Normalize to object with message_id for upd_msg storage
        class _W:
            pass
        w = _W()
        w.message_id = result.get("message_id")
        w.id = result.get("message_id")
        w.raw = result
        return w


    async def _send_owner_notice_http(self, text: str, chat_id: int):
        token = None
        with contextlib.suppress(Exception):
            token = getattr(self.inline, "_token", None) or getattr(
                self.inline, "token", None
            )
        if not token:
            with contextlib.suppress(Exception):
                token = self._db.get("hikkari.inline", "bot_token", None) or self._db.get(
                    "hikka.inline", "bot_token", None
                )
        if not token:
            return None
        payload = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
            "reply_markup": {"inline_keyboard": self._markup_rows()},
        }
        try:
            timeout = aiohttp.ClientTimeout(total=20)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(
                    f"https://api.telegram.org/bot{token}/sendMessage", json=payload
                ) as resp:
                    data = await resp.json(content_type=None)
            if data.get("ok"):
                class _Msg:
                    pass
                m = _Msg()
                m.message_id = (data.get("result") or {}).get("message_id")
                m.id = m.message_id
                return m
            logger.warning("Bot API update notify failed: %s", data)
        except Exception:
            logger.warning("Bot API update notify request failed", exc_info=True)
        return None

    async def _send_owner_notice(self, text: str, reply_markup=None) -> object | None:
        """Notify owner in bot PM with buttons (Heroku-style)."""
        import re as _re

        def _to_bot_html(s: str) -> str:
            s = str(s or "")
            # <emoji document_id=ID>X</emoji> → <tg-emoji emoji-id="ID">X</tg-emoji>
            s = _re.sub(
                r'<emoji\s+document_id=["\']?(\d+)["\']?\s*>(.*?)</emoji>',
                r'<tg-emoji emoji-id="\1">\2</tg-emoji>',
                s,
                flags=_re.I | _re.S,
            )
            # already tg-emoji — keep
            return s[:4090]

        text = _to_bot_html(text)
        chat_id = int(self.tg_id)

        if "tg-emoji" not in text and (
            reply_markup is None or reply_markup == getattr(self, "_last_markup", None)
        ):
            m = await self._send_owner_notice_http(text, chat_id)
            if m is not None:
                return m

        bot = getattr(self.inline, "bot", None)
        if bot is not None:
            kwargs = {
                "parse_mode": "HTML",
                "link_preview": False,
                "disable_web_page_preview": True,
            }
            mk = reply_markup
            if mk is None:
                with contextlib.suppress(Exception):
                    mk = self._markup()
            if mk is not None:
                kwargs["reply_markup"] = mk
            with contextlib.suppress(Exception):
                return await bot.send_message(chat_id, text, **kwargs)

        # Bot API HTTP fallback with explicit inline_keyboard
        token = None
        with contextlib.suppress(Exception):
            token = getattr(self.inline, "_token", None) or getattr(
                self.inline, "token", None
            )
        if not token:
            with contextlib.suppress(Exception):
                token = self._db.get("hikkari.inline", "bot_token", None) or self._db.get(
                    "hikka.inline", "bot_token", None
                )
        if not token:
            logger.warning("update notify skipped: no bot token/client")
            return None

        ikb = {"inline_keyboard": self._markup_rows()}
        payload = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
            "reply_markup": ikb,
        }
        try:
            timeout = aiohttp.ClientTimeout(total=20)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(
                    f"https://api.telegram.org/bot{token}/sendMessage",
                    json=payload,
                ) as resp:
                    data = await resp.json(content_type=None)
            if data.get("ok"):
                class _Msg:
                    pass
                m = _Msg()
                res = data.get("result") or {}
                m.message_id = res.get("message_id")
                m.id = m.message_id
                return m
            logger.warning("Bot API update notify failed: %s", data)
        except Exception:
            logger.warning("Bot API update notify request failed", exc_info=True)
        return None

    @loader.loop(interval=60, autostart=True)
    async def poller(self):
        """Check origin for new commits and notify owner in bot PM (every 60s)."""
        if NO_GIT:
            return
        # git/GitPython calls block → run them in a worker thread, otherwise the
        # whole userbot freezes while `git fetch` is running
        try:
            current, self._pending, changelog = await utils.run_sync(
                self._get_update_state
            )
        except Exception as e:
            # origin/<branch> may be missing on single-branch clones — fetch and retry
            with contextlib.suppress(Exception):
                await utils.run_sync(self._fetch_branch)
            try:
                current, self._pending, changelog = await utils.run_sync(
                    self._get_update_state
                )
            except Exception as e2:
                self._log_git_poll_error(e2)
                return

        if (
            self.config["disable_notifications"] and not self.config["autoupdate"]
        ) or not changelog:
            return

        # Ignore only exact SHA; if origin moved further, notify again
        ign = self.get("ignore_permanent", False)
        if ign and ign == self._pending:
            return
        if ign and self._pending and ign != self._pending:
            with contextlib.suppress(Exception):
                self.set("ignore_permanent", False)

        # Restore notified SHA from DB (survives restart — no spam to Saved Messages)
        if not self._notified:
            with contextlib.suppress(Exception):
                self._notified = self.get("last_notified") or None

        pending = self._pending
        if not pending or pending in {current, self._notified}:
            return
        if self.get("last_notified") == pending:
            self._notified = pending
            return
        if self._notify_busy:
            return

        self._notify_busy = True
        try:
            # Drop previous update notice before sending a new one
            with contextlib.suppress(Exception):
                await self._delete_all_upd_messages()

            m = None
            commits_raw = []
            with contextlib.suppress(Exception):
                with git.Repo() as repo:
                    br = self._current_branch()
                    commits_raw = [*repo.iter_commits(f"HEAD..origin/{br}")]
            if commits_raw:
                with contextlib.suppress(Exception):
                    text = await self._build_update_notice(current, pending, commits_raw)
                    m = await self._send_owner_notice(text)
            if m is None:
                text = self.strings["update_required"].format(
                    current[:6],
                    '<a href="https://github.com/Wers1xx/Hikkari/compare/{}...{}">{}</a>'.format(
                        current[:12],
                        pending[:12],
                        pending[:6],
                    ),
                    changelog,
                )
                m = await self._send_owner_notice(text)
            if m is None:
                logger.warning("update notice not delivered — will retry next poll")
                return
            self._notified = pending
            self.set("last_notified", pending)
            self.set("ignore_permanent", False)
            mid = None
            with contextlib.suppress(Exception):
                mid = getattr(m, "message_id", None) or getattr(m, "id", None)
            if mid is not None:
                self.set("upd_msg", mid)
            logger.info(
                "Update notification sent pending=%s", (pending or "")[:7]
            )
        finally:
            self._notify_busy = False

    async def _delete_all_upd_messages(self):
        for client in self.allclients:
            with contextlib.suppress(Exception):
                await client.loader.inline.bot.delete_message(
                    client.tg_id,
                    client.loader.db.get("Updater", "upd_msg"),
                )

    @loader.callback_handler()
    async def update_call(self, call: InlineCall):
        """Process update buttons clicks"""
        if NO_GIT:
            await call.answer("Git disabled via --no-git.", show_alert=True)
            return
        if call.data not in {"hikkari/update", "hikkari/ignore_upd", "hikkari/upd_diff"}:
            return

        if call.data == "hikkari/upd_diff":
            await self._send_diff(call)
            return

        if call.data == "hikkari/ignore_upd":
            latest = self.get_latest()
            self.set("ignore_permanent", latest)
            self.set("last_notified", latest)
            self._notified = latest
            with contextlib.suppress(Exception):
                await call.answer(self.strings["latest_disabled"])
            with contextlib.suppress(Exception):
                await call.delete()
            return

        await self._delete_all_upd_messages()

        with contextlib.suppress(Exception):
            await call.delete()

        await self.invoke("update", "-f", peer=self.inline.bot_username)

    def _recent_commits_changelog(self, limit: int = 15) -> str:
        """Build changelog text from recent git commits (latest updates/fixes)."""
        if NO_GIT:
            return ""
        try:
            with git.Repo() as repo:
                commits = list(repo.iter_commits(version.branch, max_count=limit))
        except Exception:
            try:
                with git.Repo() as repo:
                    commits = list(repo.iter_commits("HEAD", max_count=limit))
            except Exception:
                return ""

        entries = []
        for commit in commits:
            message = commit.message
            if isinstance(message, bytes):
                message = message.decode(errors="replace")
            lines = [ln.strip() for ln in message.strip().splitlines() if ln.strip()]
            if not lines:
                continue
            title = lines[0]
            body = lines[1:]
            block = f"<b>{commit.hexsha[:7]}</b> · <i>{utils.escape_html(title)}</i>"
            if body:
                details = [
                    utils.escape_html(ln.lstrip("- ").strip())
                    for ln in body
                    if not ln.lower().startswith(
                        ("co-authored", "signed-off", "made-with")
                    )
                ]
                if details:
                    block += "\n" + "\n".join(f"  • {d}" for d in details[:8])
            entries.append(block)

        return "\n\n".join(entries)

    @loader.command()
    async def changelog(self, message: Message):
        """Shows what changed in recent updates and fixes"""
        changelog = self._recent_commits_changelog(15)

        if not changelog:
            try:
                with open("CHANGELOG.md", encoding="utf-8") as f:
                    parts = f.read().split("##")
                if len(parts) > 1:
                    changelog = parts[1].strip()
            except Exception:
                changelog = ""

        if not changelog:
            await utils.answer(
                message,
                self.strings.get(
                    "changelog_empty",
                    "✨ <b>Changelog is empty</b>",
                ),
            )
            return

        try:
            ver = ".".join(map(str, version.__version__))
        except Exception:
            ver = "?"
        try:
            build = utils.get_commit_url()
        except Exception:
            build = ""

        body = self.strings["changelog"].format(changelog)
        if build or ver:
            prefix = f"✨ <b>Hikkari</b> <code>v{ver}</code>"
            if build:
                prefix += f" · {build}"
            body = prefix + "\n" + body

        await utils.answer(message, body)

    @loader.command()
    async def restart(self, message: Message):
        args = utils.get_args_raw(message)
        secure_boot = any(trigger in args for trigger in {"--secure-boot", "-sb"})
        try:
            if (
                "-f" in args
                or not self.inline.init_complete
                or not await self.inline.form(
                    message=message,
                    text=self.strings[
                        "secure_boot_confirm" if secure_boot else "restart_confirm"
                    ],
                    reply_markup=[
                        {
                            "text": self.strings["btn_restart"],
                            "callback": self.inline_restart,
                            "args": (secure_boot,),
                            "style": "primary",
                        },
                        {
                            "text": self.strings["cancel"],
                            "action": "close",
                            "style": "danger",
                        },
                    ],
                )
            ):
                raise
        except Exception:
            await self.restart_common(message, secure_boot)

    async def inline_restart(self, call: InlineCall, secure_boot: bool = False):
        await self.restart_common(call, secure_boot=secure_boot)

    @staticmethod
    def _serialize_inline_message_id(
        inline_message_id: str | InputBotInlineMessageID | InputBotInlineMessageID64,
    ) -> str:
        if isinstance(
            inline_message_id,
            (InputBotInlineMessageID, InputBotInlineMessageID64),
        ):
            return typing.cast(str, inline_message_id.to_json())

        return inline_message_id

    @staticmethod
    def _deserialize_inline_message_id(
        inline_message_id: str,
    ) -> str | InputBotInlineMessageID | InputBotInlineMessageID64:
        try:
            data = json.loads(inline_message_id)
        except (TypeError, ValueError):
            return inline_message_id

        if not isinstance(data, dict):
            return inline_message_id

        if data.get("_") == "InputBotInlineMessageID":
            return InputBotInlineMessageID(
                dc_id=data["dc_id"],
                id=data["id"],
                access_hash=data["access_hash"],
            )

        if data.get("_") == "InputBotInlineMessageID64":
            return InputBotInlineMessageID64(
                dc_id=data["dc_id"],
                owner_id=data["owner_id"],
                id=data["id"],
                access_hash=data["access_hash"],
            )

        return inline_message_id

    @staticmethod
    def _parse_legacy_update_message_ref(
        message_ref: typing.Any,
    ) -> tuple[int, int] | None:
        if not isinstance(message_ref, str):
            return None
        parts = message_ref.split(":")
        try:
            if len(parts) == 2:
                return int(parts[0]), int(parts[1])
            if len(parts) == 3 and parts[0] in ("bot", "msg", "pm"):
                return int(parts[1]), int(parts[2])
        except ValueError:
            return None
        return None

    def _store_status_delete_target(self, chat_id, message_id) -> None:
        try:
            chat_id = int(chat_id)
            message_id = int(message_id)
        except (TypeError, ValueError):
            return
        if not (-2147483648 <= message_id <= 2147483647):
            return
        self.set("selfupdate_chat", chat_id)
        self.set("selfupdate_mid", message_id)
        with contextlib.suppress(Exception):
            self.db.set("Updater", "selfupdate_chat", chat_id)
            self.db.set("Updater", "selfupdate_mid", message_id)

    def _load_status_delete_target(self) -> tuple[int | None, int | None]:
        chat_id = self.get("selfupdate_chat")
        message_id = self.get("selfupdate_mid")
        if chat_id is None or message_id is None:
            with contextlib.suppress(Exception):
                chat_id = self.db.get("Updater", "selfupdate_chat")
                message_id = self.db.get("Updater", "selfupdate_mid")
        try:
            return int(chat_id), int(message_id)
        except (TypeError, ValueError):
            return None, None

    def _clear_status_delete_target(self) -> None:
        self.set("selfupdate_chat", None)
        self.set("selfupdate_mid", None)
        with contextlib.suppress(Exception):
            self.db.set("Updater", "selfupdate_chat", None)
            self.db.set("Updater", "selfupdate_mid", None)

    async def _purge_status_later(self, msg: str, delay: int = 60) -> None:
        plain = html_mod.unescape(re.sub(r"<[^>]+>", "", str(msg or "")))
        plain = re.sub(r"^[^\w]+", "", plain.strip())
        marker = plain[:18].strip()
        if len(marker) < 6:
            return
        await asyncio.sleep(max(1, int(delay)))
        chats = []
        with contextlib.suppress(Exception):
            c, _m = self._load_status_delete_target()
            if c:
                chats.append(int(c))
        with contextlib.suppress(Exception):
            chats.append(int(self.inline.bot_id))
        with contextlib.suppress(Exception):
            chats.append(int(self._client.tg_id))
        for chat in dict.fromkeys(chats):
            ids = []
            with contextlib.suppress(Exception):
                async for m in self._client.iter_messages(chat, limit=25):
                    if getattr(m, "out", False) and marker in (m.raw_text or ""):
                        ids.append(m.id)
            if ids:
                with contextlib.suppress(Exception):
                    await self._client.delete_messages(chat, ids)

    async def _delete_status_form_later(
        self,
        chat_id: int | None = None,
        message_id: int | None = None,
        delay: int = 45,
        inline_id: str | None = None,
    ) -> None:
        await asyncio.sleep(max(1, int(delay)))
        deleted = False

        if not inline_id:
            with contextlib.suppress(Exception):
                inline_id = self.get("selfupdatemsg")
            if isinstance(inline_id, str) and ":" in inline_id:
                inline_id = None
            if not inline_id:
                with contextlib.suppress(Exception):
                    p = Path.cwd() / ".hikkari_restart_imid"
                    if p.is_file():
                        inline_id = p.read_text(encoding="utf-8").strip() or None

        if inline_id and ":" not in str(inline_id) and len(str(inline_id)) > 8:
            bot = getattr(getattr(self, "inline", None), "bot", None)
            if bot is not None:
                with contextlib.suppress(Exception):
                    await bot.edit_message_text(
                        inline_message_id=self._deserialize_inline_message_id(str(inline_id)),
                        text="·",
                    )
                with contextlib.suppress(Exception):
                    await bot.delete_message(
                        inline_message_id=self._deserialize_inline_message_id(str(inline_id)),
                    )
                    deleted = True

        if chat_id is None or message_id is None:
            c2, m2 = self._load_status_delete_target()
            if chat_id is None:
                chat_id = c2
            if message_id is None:
                message_id = m2
        if chat_id is None or message_id is None:
            with contextlib.suppress(Exception):
                marker = Path.cwd() / ".hikkari_restart_status"
                if marker.is_file():
                    parts = marker.read_text(encoding="utf-8").strip().split(":")
                    if len(parts) >= 2:
                        chat_id, message_id = int(parts[0]), int(parts[1])

        if chat_id is not None and message_id is not None:
            try:
                chat_id = int(chat_id)
                message_id = int(message_id)
            except (TypeError, ValueError):
                chat_id = message_id = None

        if chat_id is not None and message_id is not None and not deleted:
            bot = getattr(getattr(self, "inline", None), "bot", None)
            if bot is not None:
                with contextlib.suppress(Exception):
                    await bot.delete_message(chat_id, message_id)
                    deleted = True
                if not deleted:
                    bot_client = getattr(getattr(self, "inline", None), "_bot_client", None) or getattr(
                        bot, "client", None
                    )
                    if bot_client is not None:
                        with contextlib.suppress(Exception):
                            await bot_client.delete_messages(chat_id, [message_id])
                            deleted = True
            if not deleted:
                with contextlib.suppress(Exception):
                    await self._client.delete_messages(chat_id, [message_id])
                    deleted = True
            if not deleted:
                token = None
                with contextlib.suppress(Exception):
                    token = getattr(self.inline, "token", None) or getattr(self.inline, "_token", None)
                if not token:
                    with contextlib.suppress(Exception):
                        token = self._db.get("hikka.inline", "bot_token") or self._db.get(
                            "hikkari.inline", "bot_token"
                        )
                if token:
                    with contextlib.suppress(Exception):
                        import aiohttp
                        async with aiohttp.ClientSession() as session:
                            async with session.post(
                                f"https://api.telegram.org/bot{token}/deleteMessage",
                                json={"chat_id": int(chat_id), "message_id": int(message_id)},
                                timeout=aiohttp.ClientTimeout(total=10),
                            ) as resp:
                                data = await resp.json(content_type=None)
                                if data.get("ok"):
                                    deleted = True
            if not deleted:
                await asyncio.sleep(2)
                bot = getattr(getattr(self, "inline", None), "bot", None)
                if bot is not None:
                    with contextlib.suppress(Exception):
                        await bot.delete_message(int(chat_id), int(message_id))
                        deleted = True
                if not deleted:
                    with contextlib.suppress(Exception):
                        await self._client.delete_messages(int(chat_id), [int(message_id)])

        self._clear_status_delete_target()
        with contextlib.suppress(Exception):
            self.set("selfupdatemsg", None)
        with contextlib.suppress(Exception):
            (Path.cwd() / ".hikkari_restart_status").unlink(missing_ok=True)
        with contextlib.suppress(Exception):
            (Path.cwd() / ".hikkari_restart_imid").unlink(missing_ok=True)

    
    async def process_restart_message(self, msg_obj: InlineCall | Message):
        imid = getattr(msg_obj, "inline_message_id", None)
        unit_msg = None
        form = getattr(msg_obj, "form", None)
        unit = {}
        if isinstance(form, dict) and form.get("uid") and getattr(self, "inline", None):
            unit = self.inline._units.get(form["uid"]) or {}
            unit_msg = unit.get("message")
            if imid is None:
                imid = unit.get("inline_message_id")
            if imid is None and unit_msg is not None:
                imid = getattr(unit_msg, "inline_message_id", None)

        # Form unit stores chat + message_id explicitly (same as config close)
        with contextlib.suppress(Exception):
            u_chat = unit.get("chat")
            u_mid = unit.get("message_id")
            if u_chat is not None and u_mid is not None:
                self._store_status_delete_target(u_chat, u_mid)

        target = unit_msg if unit_msg is not None else msg_obj
        with contextlib.suppress(Exception):
            mid = getattr(target, "id", None) or getattr(target, "message_id", None)
            chat_id = utils.get_chat_id(target) if mid is not None else None
            if mid is not None and chat_id is not None:
                self._store_status_delete_target(chat_id, mid)

        # Also try original msg_obj ids (via@bot message in chat)
        with contextlib.suppress(Exception):
            mid2 = getattr(msg_obj, "id", None) or getattr(msg_obj, "message_id", None)
            if mid2 is not None:
                chat2 = utils.get_chat_id(msg_obj)
                if chat2 is not None:
                    self._store_status_delete_target(chat2, mid2)

        if imid is not None:
            with contextlib.suppress(Exception):
                ser = self._serialize_inline_message_id(imid)
                self.set("selfupdatemsg", ser)
                self.db.set("Updater", "selfupdatemsg", str(ser))
                (Path.cwd() / ".hikkari_restart_imid").write_text(str(ser), encoding="utf-8")
        chat_id, message_id = self._load_status_delete_target()
        if chat_id is not None and message_id is not None:
            with contextlib.suppress(Exception):
                uid = int(self._client.tg_id)
                ref = f"{uid}:{int(message_id)}"
                if not imid:
                    self.set("selfupdatemsg", ref)
                    self.db.set("Updater", "selfupdatemsg", ref)
                self._store_status_delete_target(uid, message_id)
                (Path.cwd() / ".hikkari_restart_status").write_text(
                    f"{uid}:{int(message_id)}", encoding="utf-8"
                )
        elif not imid:
            with contextlib.suppress(Exception):
                mid = getattr(target, "id", None) or getattr(target, "message_id", None)
                if mid is not None:
                    uid = int(self._client.tg_id)
                    ref = f"{uid}:{int(mid)}"
                    self.set("selfupdatemsg", ref)
                    self.db.set("Updater", "selfupdatemsg", ref)
                    self._store_status_delete_target(uid, mid)

        # Persist delete target across process restart (db + file)
        with contextlib.suppress(Exception):
            chat_id, message_id = self._load_status_delete_target()
            if chat_id is not None and message_id is not None:
                marker = Path.cwd() / ".hikkari_restart_status"
                marker.write_text(f"{chat_id}:{message_id}", encoding="utf-8")

    async def restart_common(
        self,
        msg_obj: InlineCall | Message,
        secure_boot: bool = False,
    ):
        if (
            hasattr(msg_obj, "form")
            and isinstance(msg_obj.form, dict)
            and "uid" in msg_obj.form
            and msg_obj.form["uid"] in self.inline._units
            and "message" in self.inline._units[msg_obj.form["uid"]]
        ):
            message = self.inline._units[msg_obj.form["uid"]]["message"]
        else:
            message = msg_obj

        if secure_boot:
            self._db.set(loader.__name__, "secure_boot", True)
        msg_obj = await utils.answer(
            msg_obj,
            self.strings["restarting_caption"].format(
                utils.get_platform_emoji(premium=True)
                if getattr(self._client.hikkari_me, "premium", False)
                else "✨ Hikkari"
            ),
            skip_rich=True,
        )

        await self.process_restart_message(msg_obj)
        # answer() result may carry a concrete chat message id
        with contextlib.suppress(Exception):
            mid = getattr(msg_obj, "id", None) or getattr(msg_obj, "message_id", None)
            if mid is not None and -2147483648 <= int(mid) <= 2147483647:
                self._store_status_delete_target(utils.get_chat_id(msg_obj), mid)

        self.db.set("Updater", "modules_count", len(self.allmodules.modules))

        self.set("restart_ts", time.time())

        handler = logging.getLogger().handlers[0]
        handler.setLevel(logging.CRITICAL)

        for client in self.allclients:
            # Terminate main loop of all running clients
            # Won't work if not all clients are ready
            if client is not message.client:
                await client.disconnect()

        await message.client.disconnect()
        restart()

    async def download_common(self):
        """Sync tree to origin/<branch>. Never uses merge/pull (avoids divergent-branch loop)."""
        global _UPDATE_IN_PROGRESS
        # Wait up to ~25s for another update to finish instead of hard-failing
        acquired = False
        for _ in range(50):
            if _UPDATE_PROC_LOCK.acquire(blocking=False):
                acquired = True
                break
            await asyncio.sleep(0.5)
        if not acquired:
            logger.warning("download_common: another update still running after wait")
            return False
        _UPDATE_IN_PROGRESS = True
        try:
            return await self._download_common_inner()
        finally:
            _UPDATE_IN_PROGRESS = False
            with contextlib.suppress(Exception):
                _UPDATE_PROC_LOCK.release()

    async def _download_common_inner(self):
        self._save_pre_update_sha()
        branch = self._current_branch() or "master"
        base = os.path.dirname(utils.get_base_dir())

        def _run(args, timeout=90):
            return subprocess.run(
                args,
                cwd=base,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )

        def _sync():
            # 1) ensure repo
            if not (Path(base) / ".git").exists():
                _run(["git", "init"])
                _run(
                    [
                        "git",
                        "remote",
                        "add",
                        "origin",
                        self.config.get("GIT_ORIGIN_URL")
                        or "https://github.com/Wers1xx/Hikkari",
                    ]
                )

            # 2) drop local dirt that blocks checkout
            _run(["git", "reset", "--hard", "HEAD"])
            _run(["git", "clean", "-fd", "hikkari/"])

            # 3) fetch remote branch (unshallow if needed)
            r = _run(
                [
                    "git",
                    "fetch",
                    "--prune",
                    "origin",
                    f"+refs/heads/{branch}:refs/remotes/origin/{branch}",
                ],
                timeout=120,
            )
            if r.returncode != 0:
                r2 = _run(["git", "fetch", "--prune", "origin"], timeout=120)
                if r2.returncode != 0:
                    # try deepen shallow clones
                    _run(["git", "fetch", "--depth=200", "origin", branch], timeout=120)
                    r2 = _run(["git", "fetch", "origin", branch], timeout=120)
                    if r2.returncode != 0:
                        err = (r.stderr or "") + "\n" + (r2.stderr or "")
                        raise GitCommandError(["git", "fetch"], r2.returncode or 1, stderr=err)

            # 4) resolve remote tip
            tip = _run(["git", "rev-parse", f"origin/{branch}"])
            if tip.returncode != 0 or not (tip.stdout or "").strip():
                # fallback master/beta
                for fb in ("master", "beta", "main"):
                    tip = _run(["git", "rev-parse", f"origin/{fb}"])
                    if tip.returncode == 0 and (tip.stdout or "").strip():
                        branch_use = fb
                        break
                else:
                    raise GitCommandError(
                        ["git", "rev-parse"],
                        1,
                        stderr=f"origin/{branch} missing after fetch",
                    )
            else:
                branch_use = branch

            old = (_run(["git", "rev-parse", "HEAD"]).stdout or "").strip()

            # 5) checkout branch (create from remote if needed)
            co = _run(["git", "checkout", "-B", branch_use, f"origin/{branch_use}"])
            if co.returncode != 0:
                _run(["git", "checkout", "-f", branch_use])
                _run(["git", "reset", "--hard", f"origin/{branch_use}"])

            # 6) ALWAYS hard-reset to remote — kills divergent local commits
            hard = _run(["git", "reset", "--hard", f"origin/{branch_use}"])
            if hard.returncode != 0:
                raise GitCommandError(
                    ["git", "reset", "--hard", f"origin/{branch_use}"],
                    hard.returncode,
                    stderr=hard.stderr or hard.stdout or "reset failed",
                )

            new = (_run(["git", "rev-parse", "HEAD"]).stdout or "").strip()
            logger.info(
                "git update %s: %s -> %s",
                branch_use,
                (old or "?")[:7],
                (new or "?")[:7],
            )

            # requirements changed?
            if old and new and old != new:
                diff = _run(["git", "diff", "--name-only", old, new])
                names = (diff.stdout or "").splitlines()
                if "requirements.txt" in names:
                    return True
            return False

        return await asyncio.wait_for(asyncio.to_thread(_sync), timeout=180)


    @staticmethod
    def req_common():
        # Install requirements after pull
        logger.debug("Installing new requirements...")
        is_venv = hasattr(sys, "real_prefix") or (
            hasattr(sys, "base_prefix") and sys.prefix != sys.base_prefix
        )
        # --user breaks installs inside venv (and Docker with VIRTUAL_ENV)
        use_user = (
            not is_venv
            and "VIRTUAL_ENV" not in os.environ
            and "PIP_TARGET" not in os.environ
        )
        req_path = os.path.join(
            os.path.dirname(utils.get_base_dir()),
            "requirements.txt",
        )
        cmd = [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--upgrade",
            "-q",
            "--disable-pip-version-check",
            "--no-warn-script-location",
            "--prefer-binary",
            *([] if not use_user else ["--user"]),
            "-r",
            req_path,
        ]
        try:
            r = subprocess.run(
                cmd,
                check=False,
                timeout=180,
                capture_output=True,
            )
            # Force latest hikkaritl (PyPI) every update
            with contextlib.suppress(Exception):
                subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "pip",
                        "install",
                        "--upgrade",
                        "-q",
                        "--disable-pip-version-check",
                        "--prefer-binary",
                        *([] if not use_user else ["--user"]),
                        "hikkaritl>=1.1.7",
                    ],
                    check=False,
                    timeout=120,
                    capture_output=True,
                )
            if r.returncode != 0:
                err = ((r.stderr or r.stdout) or b"").decode(errors="ignore")
                logger.error(
                    "Req install failed (rc=%s): %s",
                    r.returncode,
                    err[-1200:] if err else "<no output>",
                )
                # Soft fallback: try critical packages without full freeze
                for pkg in ("sympy", "mpmath", "meval"):
                    with contextlib.suppress(Exception):
                        subprocess.run(
                            [
                                sys.executable,
                                "-m",
                                "pip",
                                "install",
                                "-q",
                                "--prefer-binary",
                                *([] if not use_user else ["--user"]),
                                pkg,
                            ],
                            check=False,
                            timeout=180,
                            capture_output=True,
                        )
        except (subprocess.TimeoutExpired, OSError):
            logger.exception("Req install failed")

    @loader.command()
    async def update(self, message: Message):
        if NO_GIT:
            await utils.answer(
                message,
                "<b>Git disabled via --no-git.</b>",
            )
            return
        try:
            args = utils.get_args_raw(message)
            current = utils.get_git_hash() or ""
            with git.Repo() as repo:
                upcoming = next(
                    repo.iter_commits(f"origin/{self._current_branch()}", max_count=1)
                ).hexsha
            if (
                "-f" in args
                or not self.inline.init_complete
                or not await self.inline.form(
                    message=message,
                    text=(
                        self.strings["update_confirm"].format(
                            current, current[:8], upcoming, upcoming[:8]
                        )
                        if upcoming != current
                        else self.strings["no_update"]
                    ),
                    reply_markup=[
                        {
                            "text": self.strings["btn_update"],
                            "callback": self.inline_update,
                            "style": "primary",
                        },
                        {
                            "text": self.strings["cancel"],
                            "action": "close",
                            "style": "danger",
                        },
                    ],
                )
            ):
                raise
        except Exception:
            await self.inline_update(message)

    @loader.command()
    async def autoupdate(self, message: Message):
        """Autoupdate is disabled — use .update manually"""
        self.config["autoupdate"] = False
        await utils.answer(
            message,
            "\U0001f6ab <b>Autoupdate is disabled</b>\n"
            "Use <code>.update</code> manually.",
        )

    async def inline_update(
        self,
        msg_obj: InlineCall | Message,
        hard: bool = False,
    ):
        global _UPDATE_IN_PROGRESS
        if _UPDATE_IN_PROGRESS and not hard:
            with contextlib.suppress(Exception):
                await utils.answer(
                    msg_obj,
                    "⏳ <b>Update already running</b>, wait…",
                    skip_rich=True,
                )
            return
        # We don't really care about asyncio at this point, as we are shutting down
        if hard:
            try:
                base = os.path.dirname(utils.get_base_dir())
                br = self._current_branch() or "master"
                subprocess.run(
                    ["git", "fetch", "--prune", "origin",
                     f"+refs/heads/{br}:refs/remotes/origin/{br}"],
                    cwd=base, check=False, timeout=120,
                )
                subprocess.run(
                    ["git", "checkout", "-B", br, f"origin/{br}"],
                    cwd=base, check=False, timeout=60,
                )
                subprocess.run(
                    ["git", "reset", "--hard", f"origin/{br}"],
                    cwd=base, check=False, timeout=60,
                )
            except Exception as e:
                logger.error("hard git reset failed: %s", e)

        try:
            with contextlib.suppress(Exception):
                msg_obj = await utils.answer(
                    msg_obj, self.strings["downloading"], skip_rich=True
                )

            try:
                req_update = await self.download_common()
                if self._try_auto_rollback():
                    logger.error(
                        "Update rolled back due to broken boot files — "
                        "not restarting into a broken tree"
                    )
                    with contextlib.suppress(Exception):
                        await utils.answer(
                            msg_obj,
                            "🚫 <b>Update rolled back</b> (broken core). "
                            "Try again later or update via terminal.",
                            skip_rich=True,
                        )
                    return
            except TimeoutError:
                logger.exception("Timed out while fetching updates from git remote")
                with contextlib.suppress(Exception):
                    await utils.answer(
                        msg_obj,
                        "⏱ <b>Git timeout</b>. Try <code>.update -f</code> again.",
                        skip_rich=True,
                    )
                return
            except GitCommandError as ge:
                if not hard:
                    logger.warning("git update failed, retrying hard: %s", ge)
                    await self.inline_update(msg_obj, True)
                    return
                logger.error("Update failed after hard retry: %s", ge)
                with contextlib.suppress(Exception):
                    await utils.answer(
                        msg_obj,
                        "🚫 <b>Update failed</b> (git). "
                        "Use <code>.terminal</code>: "
                        "<code>cd /root/Hikkari && git fetch && "
                        "git reset --hard origin/$(git branch --show-current)</code>",
                        skip_rich=True,
                    )
                return

            with contextlib.suppress(Exception):
                msg_obj = await utils.answer(
                    msg_obj, self.strings["installing"], skip_rich=True
                )

            if req_update:
                self.req_common()

            await self.restart_common(msg_obj)
        except GitCommandError as ge:
            if not hard:
                await self.inline_update(msg_obj, True)
                return
            logger.error("Update failed after hard retry: %s", ge)
            with contextlib.suppress(Exception):
                await utils.answer(
                    msg_obj,
                    "🚫 <b>Update failed</b>. Use terminal git reset --hard.",
                    skip_rich=True,
                )

    # Official beta access list on GitHub (master branch = source of truth)
    _BETA_LIST_URLS = (
        "https://raw.githubusercontent.com/Wers1xx/Hikkari/master/assets/beta_users.txt",
        "https://cdn.jsdelivr.net/gh/Wers1xx/Hikkari@master/assets/beta_users.txt",
    )
    _BETA_CREATOR_ID = 8798148758
    _beta_list_cache: set | None = None
    _beta_list_cache_at: float = 0.0
    _BETA_LIST_TTL = 300.0  # 5 min

    async def _fetch_github_beta_ids(self) -> set[int]:
        """Load beta user IDs from GitHub assets/beta_users.txt."""
        import time as _time
        import aiohttp

        now = _time.time()
        if (
            self._beta_list_cache is not None
            and now - self._beta_list_cache_at < self._BETA_LIST_TTL
        ):
            return self._beta_list_cache

        ids: set[int] = {self._BETA_CREATOR_ID}
        timeout = aiohttp.ClientTimeout(total=12)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            for url in self._BETA_LIST_URLS:
                try:
                    async with session.get(url) as resp:
                        if resp.status != 200:
                            continue
                        text = await resp.text()
                        for line in text.splitlines():
                            line = line.strip()
                            if not line or line.startswith("#"):
                                continue
                            # allow "123456" or "123456  # comment"
                            part = line.split("#", 1)[0].strip().split()[0]
                            if part.isdigit():
                                ids.add(int(part))
                        self._beta_list_cache = ids
                        self._beta_list_cache_at = now
                        logger.info("beta_users list loaded from GitHub (%s ids)", len(ids))
                        return ids
                except Exception as e:
                    logger.warning("beta list fetch %s failed: %s", url, e)
        if len(ids) <= 1:
            try:
                import requests as _req
                for url in self._BETA_LIST_URLS:
                    try:
                        r = await utils.run_sync(_req.get, url, timeout=12)
                        if getattr(r, "status_code", 0) != 200:
                            continue
                        for line in r.text.splitlines():
                            line = line.strip()
                            if not line or line.startswith("#"):
                                continue
                            part = line.split("#", 1)[0].strip().split()[0]
                            if part.isdigit():
                                ids.add(int(part))
                        if len(ids) > 1:
                            break
                    except Exception as e:
                        logger.warning("beta list requests %s failed: %s", url, e)
            except Exception:
                logger.debug("beta list requests fallback failed", exc_info=True)
        self._beta_list_cache = ids
        self._beta_list_cache_at = now
        logger.info("beta_users final list size=%s", len(ids))
        return ids

    async def _can_use_beta(self, uid: int, *, force_refresh: bool = False) -> bool:
        """Beta only if Telegram ID is in GitHub assets/beta_users.txt (or creator)."""
        uid = int(uid)
        if uid == self._BETA_CREATOR_ID:
            return True
        # Owners / local cfg do NOT grant beta — only the GitHub list.
        try:
            if force_refresh:
                self._beta_list_cache = None
                self._beta_list_cache_at = 0.0
            gh = await self._fetch_github_beta_ids()
            if uid in gh:
                return True
            logger.info(
                "beta access denied for %s (github list has %s ids)",
                uid,
                len(gh) if gh else 0,
            )
        except Exception:
            logger.exception("github beta check failed — deny by default")
        return False


    @loader.command(
        ru_doc="<master|beta> — переключить ветку обновлений (beta только с доступом)",
        en_doc="<master|beta> — switch update branch (beta requires access)",
    )
    async def branch(self, message: Message):
        """Switch between master and beta branches"""
        args = (utils.get_args_raw(message) or "").strip().lower()
        try:
            uid = message.sender_id if not message.out else self._client.tg_id
        except Exception:
            uid = getattr(self._client, "tg_id", 0)

        if not args:
            cur = getattr(version, "branch", "master")
            await utils.answer(
                message,
                f"<b>Current branch:</b> <code>{cur}</code>\n"
                f"<i>Usage:</i> <code>{utils.escape_html(self.get_prefix())}branch master</code> "
                f"or <code>beta</code>",
            )
            return

        if args not in ("master", "beta", "main"):
            await utils.answer(message, "❌ Use <code>master</code> or <code>beta</code>")
            return
        if args == "main":
            args = "master"

        if args == "beta":
            allowed = await self._can_use_beta(uid, force_refresh=True)
            if not allowed:
                await utils.answer(
                    message,
                    "🚫 <b>Нет доступа к ветке beta</b>\n\n"
                    f"ID: <code>{uid}</code>\n"
                    "Переход на beta разрешён только ID из списка на GitHub:\n"
                    "<code>assets/beta_users.txt</code>\n"
                    '<a href="https://github.com/Wers1xx/Hikkari/blob/master/assets/beta_users.txt">'
                    "Открыть список</a>\n\n"
                    "<i>Если тебя нет в файле — beta недоступна.</i>",
                )
                return

        if NO_GIT:
            await utils.answer(message, "❌ Git disabled")
            return

        try:
            import git as gitmod
            with gitmod.Repo() as repo:
                try:
                    origin = repo.remote("origin")
                except Exception:
                    origin = repo.create_remote(
                        "origin",
                        self.config.get("GIT_ORIGIN_URL")
                        or "https://github.com/Wers1xx/Hikkari",
                    )
                for attempt in (
                    lambda: origin.fetch(
                        refspec=f"+refs/heads/{args}:refs/remotes/origin/{args}"
                    ),
                    lambda: repo.git.fetch(
                        "origin",
                        f"+refs/heads/{args}:refs/remotes/origin/{args}",
                    ),
                    lambda: repo.git.fetch("origin", args),
                    lambda: origin.fetch(),
                ):
                    try:
                        attempt()
                        break
                    except Exception as fe:
                        logger.debug("branch fetch attempt failed: %s", fe)

                remote_has = False
                try:
                    for ref in list(origin.refs):
                        name = str(
                            getattr(ref, "remote_head", None)
                            or getattr(ref, "name", "")
                            or ""
                        )
                        if name == args or name.endswith("/" + args):
                            remote_has = True
                            break
                except Exception:
                    pass
                if not remote_has:
                    try:
                        for r in repo.refs:
                            n = str(getattr(r, "name", "") or "")
                            if n.endswith("/" + args) or n == "origin/" + args:
                                remote_has = True
                                break
                    except Exception:
                        pass
                if not remote_has:
                    try:
                        out = repo.git.ls_remote("--heads", "origin", args)
                        remote_has = bool(out and args in out)
                    except Exception as e:
                        logger.warning("ls-remote failed: %s", e)
                if not remote_has:
                    await utils.answer(
                        message,
                        f"❌ Remote branch <code>{args}</code> not found on origin\n"
                        f"<i>Проверь:</i> <code>git ls-remote --heads origin</code>",
                    )
                    return

                try:
                    repo.git.checkout("-B", args, f"origin/{args}")
                except Exception:
                    if args in repo.heads:
                        repo.heads[args].checkout(force=True)
                    else:
                        target = None
                        for r in repo.refs:
                            n = str(getattr(r, "name", "") or "")
                            if n.endswith("/" + args):
                                target = r
                                break
                        if target is None:
                            raise RuntimeError(
                                f"no local ref for {args} after fetch"
                            )
                        repo.create_head(args, target).checkout()
                # Pin upstream so future pulls/polls stay on this branch
                with contextlib.suppress(Exception):
                    repo.heads[args].set_tracking_branch(
                        repo.remotes.origin.refs[args]
                    )
                try:
                    repo.git.pull("origin", args)
                except Exception as pe:
                    logger.debug("pull after branch switch: %s", pe)

            self._persist_branch(args)
            await utils.answer(
                message,
                f"✅ Switched to <code>{args}</code>\n"
                f"Restarting to apply…",
            )
            try:
                await self.invoke("restart", "-f", peer=utils.get_chat_id(message))
            except Exception:
                from .. import version as _v
                _v.restart()
        except Exception as e:
            logger.exception("branch switch failed")
            await utils.answer(
                message,
                f"❌ Branch switch failed: <code>{utils.escape_html(str(e))}</code>",
            )


    @loader.command(
        ru_doc="— показать список beta-доступа (GitHub)",
        en_doc="— show beta access list (GitHub)",
    )

    @loader.command(
        ru_doc="<id|reply> — локально добавить beta (основной список на GitHub)",
        en_doc="<id|reply> — local beta grant (main list is on GitHub)",
    )

    @loader.command(
        ru_doc="<id|reply> — убрать локальный beta-доступ",
        en_doc="<id|reply> — revoke local beta access",
    )

    async def source(self, message: Message):
        await utils.answer(
            message,
            self.strings["source"].format(self.config["GIT_ORIGIN_URL"]),
        )

    async def client_ready(self):
        try:
            with git.Repo():
                pass
        except Exception as e:
            raise loader.LoadError("Can't load due to repo init error") from e

        if not self.get("autoupdate_answered"):
            self.set("autoupdate_answered", self.get("autoupdate", False))

        # Markup always available for poller (even if bot is late)
        def _mk():
            try:
                return self.inline.generate_markup(
                    [
                        {
                            "text": self.strings["update"],
                            "data": "hikkari/update",
                            "style": "primary",
                        },
                        {
                            "text": self.strings["ignore"],
                            "data": "hikkari/ignore_upd",
                            "style": "danger",
                        },
                    ]
                )
            except Exception:
                return None

        self._markup = _mk

        if self.get("selfupdatemsg") is not None:
            try:
                await self.update_complete()
            except Exception:
                logger.exception("Failed to complete update!")

        if not self.get("do_not_create", False):
            async def _bg_folder():
                try:
                    await self._add_folder()
                    self.set("do_not_create", True)
                except Exception:
                    logger.exception("Failed to add folder!")

            asyncio.ensure_future(_bg_folder())

        # Autoupdate disabled by design — no startup prompt
        with contextlib.suppress(Exception):
            self.config["autoupdate"] = False
        self.set("autoupdate_answered", True)

        rb = Path.cwd() / ".hikkari_update_rolled_back"
        if rb.is_file():
            with contextlib.suppress(Exception):
                old = rb.read_text(encoding="utf-8").strip()
                rb.unlink(missing_ok=True)
                self._clear_pre_update()
                text = self.strings.get(
                    "update_auto_rollback",
                    "⚠️ <b>Update broke startup and was rolled back</b> to <code>{sha}</code>.",
                ).format(sha=(old or "?")[:7])
                await self._send_owner_notice(text)
        else:
            with contextlib.suppress(Exception):
                self._clear_pre_update()

        # Git branch restore can take up to 30s — never block ready
        async def _bg_branch():
            with contextlib.suppress(Exception):
                await self._ensure_preferred_branch()

        asyncio.ensure_future(_bg_branch())

        with contextlib.suppress(Exception):
            self._notified = self.get("last_notified") or None

        async def _boot_poll():
            # Wait for inline bot so Bot API notify works
            for _ in range(30):
                tok = None
                with contextlib.suppress(Exception):
                    tok = getattr(self.inline, "_token", None) or getattr(
                        self.inline, "token", None
                    )
                if tok:
                    break
                await asyncio.sleep(1)
            else:
                await asyncio.sleep(5)
            with contextlib.suppress(Exception):
                # Force a fetch on first check after boot
                self._last_git_fetch = 0.0
                await self.poller()

        asyncio.ensure_future(_boot_poll())

    async def _add_folder(self):
        folders = await self._client(GetDialogFiltersRequest())

        try:
            folder_id = (
                max(
                    (folder for folder in folders.filters if hasattr(folder, "id")),
                    key=lambda x: x.id,
                ).id
                + 1
            )
        except ValueError:
            folder_id = 2

        folders = await self._client(GetDialogFiltersRequest())
        filters = getattr(folders, "filters", folders)
        hikkari_f = False

        if filters:

            for folder in filters:
                title = getattr(folder, "title", None)

                if title:
                    raw_title = getattr(title, "text", title)

                    if str(raw_title).strip() == "Hikkari":
                        hikkari_f = True

        if hikkari_f is True:
            return
        else:
            try:
                await self._client(
                    UpdateDialogFilterRequest(
                        folder_id,
                        DialogFilter(
                            folder_id,
                            title=TextWithEntities(text="Hikkari", entities=[]),
                            pinned_peers=(
                                [
                                    await self._client.get_input_entity(
                                        self._client.loader.inline.bot_id
                                    )
                                ]
                                if self._client.loader.inline.init_complete
                                else []
                            ),
                            include_peers=[
                                await self._client.get_input_entity(dialog.entity)
                                async for dialog in self._client.iter_dialogs(
                                    None,
                                    ignore_migrated=True,
                                )
                                if "hikkari" in (dialog.name or "").lower()
                                or (
                                    self._client.loader.inline.init_complete
                                    and dialog.entity.id
                                    == self._client.loader.inline.bot_id
                                )
                            ],
                            emoticon="🐱",
                            exclude_peers=[],
                            contacts=False,
                            non_contacts=False,
                            groups=False,
                            broadcasts=False,
                            bots=False,
                            exclude_muted=False,
                            exclude_read=False,
                            exclude_archived=False,
                        ),
                    )
                )
            except Exception:
                logger.critical(
                    "Can't create Hikkari folder. Possible reasons are:\n"
                    "- User reached the limit of folders in Telegram\n"
                    "- User got floodwait\n"
                    "Ignoring error and adding folder addition to ignore list\n",
                    exc_info=True,
                )

    async def update_complete(self):
        logger.debug("Self update successful! Edit message")
        start = self.get("restart_ts")
        try:
            took = round(time.time() - start)
        except Exception:
            took = "n/a"

        msg = self.strings["success"].format(utils.ascii_face(), took)
        ms = self.get("selfupdatemsg")
        asyncio.ensure_future(self._purge_status_later(msg, 60))

        if legacy_message_ref := self._parse_legacy_update_message_ref(ms):
            chat_id, message_id = legacy_message_ref
            try:
                await self._client.edit_message(chat_id, message_id, msg)
            except Exception as e:
                err = str(e)
                if "MESSAGE_ID_INVALID" in err or "MessageIdInvalid" in err or "message ID is invalid" in err:
                    logger.debug("restart edit skipped (msg gone/invalid), trying bot: %s", e)
                else:
                    logger.warning("restart edit failed (%s), trying bot", e)
                bot = getattr(getattr(self, "inline", None), "bot", None)
                if bot is not None:
                    with contextlib.suppress(Exception):
                        await bot.edit_message_text(
                            text=self.inline.sanitise_text(msg),
                            chat_id=int(chat_id),
                            message_id=int(message_id),
                            disable_web_page_preview=True,
                        )
            return

        try:
            await self.inline.bot.edit_message_text(
                inline_message_id=self._deserialize_inline_message_id(str(ms)),
                text=self.inline.sanitise_text(msg),
            )
        except Exception:
            logger.warning("inline restart edit failed", exc_info=True)

    async def full_restart_complete(self, secure_boot: bool = False):
        start = self.get("restart_ts")

        try:
            took = round(time.time() - start)
        except Exception:
            took = "n/a"

        self.set("restart_ts", None)
        ms = self.get("selfupdatemsg")
        if not ms:
            with contextlib.suppress(Exception):
                ms = self.db.get("Updater", "selfupdatemsg")
        if not ms:
            with contextlib.suppress(Exception):
                ip = Path.cwd() / ".hikkari_restart_imid"
                if ip.is_file():
                    ms = ip.read_text(encoding="utf-8").strip() or None
        failed_names = list(
            getattr(self.allmodules, "_failed_module_names", None) or []
        )
        if failed_names:
            fails = len(failed_names)
            msg = self.strings[
                "secure_boot_fail" if secure_boot else "full_fail"
            ].format(utils.ascii_face(), took, fails)
            short = []
            for n in failed_names[:5]:
                n = str(n).replace("\\", "/").rsplit("/", 1)[-1]
                short.append(f"<code>{utils.escape_html(n)}</code>")
            msg += "\n" + ", ".join(short)
            if len(failed_names) > 5:
                msg += f" (+{len(failed_names) - 5})"
            with contextlib.suppress(Exception):
                msg += f"\n<code>{self.get_prefix()}failedmods</code>"
        else:
            msg = self.strings[
                "secure_boot_complete" if secure_boot else "full_success"
            ].format(utils.ascii_face(), took)

        asyncio.ensure_future(self._purge_status_later(msg, 60))

        if ms is None:
            return

        with contextlib.suppress(Exception):
            self.db.set("Updater", "modules_count", len(self.allmodules.modules))

        edited = False
        chat_id, message_id = None, None

        legacy = self._parse_legacy_update_message_ref(ms)
        if legacy:
            chat_id, message_id = legacy
            # Bot PM: chat must be the user id for Bot API
            with contextlib.suppress(Exception):
                uid = int(self._client.tg_id)
                if chat_id not in (uid, -uid) and message_id:
                    # if stored bot id, prefer user id
                    if abs(int(chat_id)) != uid:
                        pass
            try:
                await self._client.edit_message(chat_id, message_id, msg)
                edited = True
            except Exception as e:
                logger.debug("user client edit status failed: %s", e)
            if not edited:
                bot = getattr(getattr(self, "inline", None), "bot", None)
                if bot is not None:
                    for cid in dict.fromkeys(
                        [
                            chat_id,
                            int(getattr(self._client, "tg_id", 0) or 0) or None,
                        ]
                    ):
                        if not cid:
                            continue
                        with contextlib.suppress(Exception):
                            await bot.edit_message_text(
                                text=self.inline.sanitise_text(msg),
                                chat_id=int(cid),
                                message_id=int(message_id),
                                disable_web_page_preview=True,
                            )
                            chat_id = int(cid)
                            edited = True
                            break
            self._store_status_delete_target(chat_id, message_id)
            asyncio.ensure_future(
                self._delete_status_form_later(
                    chat_id, message_id, delay=60, inline_id=None
                )
            )
            return

        # Pure inline id
        try:
            await self.inline.bot.edit_message_text(
                inline_message_id=self._deserialize_inline_message_id(str(ms)),
                text=self.inline.sanitise_text(msg),
            )
            edited = True
        except Exception:
            logger.warning("inline full_restart edit failed", exc_info=True)

        chat_id, message_id = self._load_status_delete_target()
        if not edited and chat_id is not None and message_id is not None:
            try:
                await self._client.edit_message(chat_id, message_id, msg)
                edited = True
            except Exception:
                bot = getattr(getattr(self, "inline", None), "bot", None)
                if bot is not None:
                    for cid in dict.fromkeys(
                        [chat_id, int(getattr(self._client, "tg_id", 0) or 0) or None]
                    ):
                        if not cid:
                            continue
                        with contextlib.suppress(Exception):
                            await bot.edit_message_text(
                                text=self.inline.sanitise_text(msg),
                                chat_id=int(cid),
                                message_id=int(message_id),
                                disable_web_page_preview=True,
                            )
                            chat_id = int(cid)
                            edited = True
                            break

        asyncio.ensure_future(
            self._delete_status_form_later(
                chat_id,
                message_id,
                delay=60,
                inline_id=str(ms) if ms and ":" not in str(ms) else None,
            )
        )


    def _find_commit_for_version(self, ver: str) -> str | None:
        """Find newest commit where version.py matches X.Y.Z"""
        if NO_GIT:
            return None
        try:
            import git as _git
            with _git.Repo() as repo:
                for commit in repo.iter_commits(max_count=400):
                    try:
                        blob = commit.tree / "hikkari" / "version.py"
                        data = blob.data_stream.read().decode("utf-8", errors="ignore")
                        m = re.search(r"__version__\s*=\s*\((\d+)\s*,\s*(\d+)\s*,\s*(\d+)\)", data)
                        if not m:
                            continue
                        found = f"{m.group(1)}.{m.group(2)}.{m.group(3)}"
                        if found == ver:
                            return commit.hexsha
                    except Exception:
                        continue
        except Exception:
            logger.exception("find version commit")
        return None


    def _save_pre_update_sha(self) -> str | None:
        if NO_GIT:
            return None
        try:
            import git as _git
            with _git.Repo() as repo:
                sha = repo.head.commit.hexsha
            marker = Path.cwd() / ".hikkari_pre_update"
            marker.write_text(sha, encoding="utf-8")
            return sha
        except Exception:
            logger.exception("save pre-update sha")
            return None

    def _try_auto_rollback(self) -> bool:
        """If current tree fails import test, reset to .hikkari_pre_update."""
        marker = Path.cwd() / ".hikkari_pre_update"
        if not marker.is_file():
            return False
        try:
            old = marker.read_text(encoding="utf-8").strip()
            if not old:
                return False
            # quick syntax check of core package
            import py_compile, sys
            core = Path.cwd() / "hikkari" / "__main__.py"
            try:
                py_compile.compile(str(core), doraise=True)
                # also version + main
                py_compile.compile(str(Path.cwd() / "hikkari" / "main.py"), doraise=True)
            except Exception as e:
                logger.error("Update broke boot (%s) — rolling back to %s", e, old[:7])
                import subprocess
                subprocess.run(["git", "reset", "--hard", old], check=False)
                fail_flag = Path.cwd() / ".hikkari_update_rolled_back"
                fail_flag.write_text(old, encoding="utf-8")
                return True
        except Exception:
            logger.exception("auto-rollback")
        return False

    def _clear_pre_update(self):
        for name in (".hikkari_pre_update",):
            with contextlib.suppress(Exception):
                (Path.cwd() / name).unlink(missing_ok=True)


    @loader.command()
    async def rollback(self, message: Message):
        """[N | X.Y.Z] — откат на N коммитов назад или к версии X.Y.Z"""
        args = (utils.get_args_raw(message) or "").strip()
        if not args:
            await utils.answer(message, self.strings["invalid_args"])
            return

        target = None  # ("commits", n) or ("sha", sha, label)
        if re.fullmatch(r"\d+\.\d+\.\d+", args):
            sha = self._find_commit_for_version(args)
            if not sha:
                await utils.answer(
                    message,
                    self.strings.get(
                        "rollback_version_not_found",
                        f"🚫 <b>Version</b> <code>{args}</code> <b>not found in git history</b>",
                    ),
                )
                return
            target = ("sha", sha, args)
            confirm = self.strings.get(
                "rollback_confirm_ver",
                "⚠️ <b>Rollback to version</b> <code>{ver}</code> (<code>{sha}</code>)?",
            ).format(ver=args, sha=sha[:7])
        elif args.isdigit():
            n = int(args)
            if n < 1 or n > 50:
                await utils.answer(message, self.strings["rollback_too_far"])
                return
            target = ("commits", n, str(n))
            confirm = self.strings["rollback_confirm"].format(num=n)
        else:
            await utils.answer(message, self.strings["invalid_args"])
            return

        await self.inline.form(
            message=message,
            text=confirm,
            reply_markup=[
                [
                    {
                        "text": "✅",
                        "callback": self.rollback_confirm,
                        "args": [target[0], target[1], target[2]],
                        "style": "success",
                    }
                ],
                [{"text": "❌", "action": "close", "style": "danger"}],
            ],
        )

    async def rollback_confirm(self, call: InlineCall, mode: str, value, label: str):
        await utils.answer(
            call,
            self.strings.get("rollback_process", "⏳ Rollback…").format(num=label),
        )
        utils.ensure_child_watcher()
        if mode == "commits":
            cmd = f"git reset --hard HEAD~{int(value)}"
        else:
            cmd = f"git reset --hard {value}"
        proc = await asyncio.create_subprocess_shell(
            cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        await proc.communicate()
        await self.restart_common(call)

    async def ubstop_func(self, call: Message | InlineCall):
        await utils.answer(
            call,
            self.strings["ub_stop"].format(
                emoji=utils.get_platform_emoji(
                    premium=bool(getattr(self._client.hikkari_me, "premium", False))
                )
            ),
        )

        exit()

    @loader.command()
    async def ubstop(self, message: Message):
        """| stops your userbot"""

        args = utils.get_args(message)
        if "-f" in args or "--force" in args:
            await self.ubstop_func(message)
            return

        await self.inline.form(
            message=message,
            text=self.strings["stop_ub_confirm"].format(
                utils.get_platform_emoji(premium=True)
                if getattr(self.client.hikkari_me, "premium", False)
                else "✨ Hikkari"
            ),
            reply_markup=[
                [
                    {
                        "text": "✅",
                        "callback": self.ubstop_func,
                        "style": "primary",
                    },
                ],
                [{"text": "❌", "action": "close", "style": "primary"}],
            ],
            silent=True,
        )
