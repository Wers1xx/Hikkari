from .._internal import register_secret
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
import contextlib
import logging
import os
import random
import re
import typing

from hikkaritl.errors.rpcerrorlist import YouBlockedUserError
from hikkaritl.tl.functions.contacts import UnblockRequest

from .. import utils
from .._internal import fw_protect
from .types import InlineUnit

if typing.TYPE_CHECKING:
    from ..inline.core import InlineManager

logger = logging.getLogger(__name__)
BOT_BASE_PATTERN = re.compile(r"(\w*)_[0-9a-zA-Z]{6}_bot")

def _token_backup_paths(tg_id: int | None = None) -> list:
    """Token file paths. With tg_id — only that account's files (no shared steal)."""
    from pathlib import Path
    from .. import main as _main
    base = Path(_main.BASE_PATH)
    if tg_id:
        paths = [
            base / f"inline_bot-{tg_id}.token",
            base / "sessions" / f"inline_bot-{tg_id}.token",
            base / "data" / f"inline_bot-{tg_id}.token",
        ]
    else:
        # legacy fallback only when account id unknown
        paths = [
            base / "inline_bot.token",
            base / "data" / "inline_bot.token",
        ]
    seen = set()
    out = []
    for p in paths:
        s = str(p)
        if s not in seen:
            seen.add(s)
            out.append(p)
    return out


def _token_backup_path() -> "Path":
    return _token_backup_paths()[0]


def _persist_bot_token(db, token: str, username: str | None = None, tg_id: int | None = None) -> None:
    try:
        from .._internal import register_secret as _rs
        for _v in list(locals().values()):
            if isinstance(_v, str) and len(_v) > 20 and ':' in _v:
                _rs(_v)
    except Exception:
        pass
    """Save token to DB + multiple durable files. Never drop credentials on error."""
    if not token or not isinstance(token, str):
        return
    token = token.strip()
    if ":" not in token or len(token) < 20:
        logger.warning("Refuse to persist invalid-looking bot token")
        return
    try:
        db.set("hikkari.inline", "bot_token", token)
        db.set("hikkari.inline", "skip_inline", False)
        if username:
            db.set("hikkari.inline", "bot_username", str(username).lstrip("@"))
        try:
            db.save()
        except Exception:
            logger.exception("db.save after token persist failed")
    except Exception:
        logger.exception("DB token persist failed")

    if tg_id is None:
        try:
            tg_id = int(db.get("hikkari.inline", "owner_id", 0) or 0) or None
        except Exception:
            tg_id = None
    if tg_id:
        with contextlib.suppress(Exception):
            db.set("hikkari.inline", "owner_id", int(tg_id))

    for path in _token_backup_paths(tg_id):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(token + "\n", encoding="utf-8")
            with contextlib.suppress(Exception):
                path.chmod(0o600)
        except Exception:
            logger.debug("token backup write failed: %s", path, exc_info=True)

    logger.debug("Inline bot token persisted (DB + %s backup file(s))", len(_token_backup_paths(tg_id)))


def _load_bot_token(db, tg_id: int | None = None) -> str | None:
    """Load token for THIS account only (DB + per-tg_id files)."""
    candidates = []
    if not tg_id:
        with contextlib.suppress(Exception):
            tg_id = int(db.get("hikkari.inline", "owner_id", 0) or 0) or None

    # DB token only if owner_id matches (or owner unknown)
    owner = None
    with contextlib.suppress(Exception):
        owner = int(db.get("hikkari.inline", "owner_id", 0) or 0) or None
    for key_mod, key_name in (
        ("hikkari.inline", "bot_token"),
        ("heroku.inline", "bot_token"),
        ("hikka.inline", "bot_token"),
    ):
        with contextlib.suppress(Exception):
            val = db.get(key_mod, key_name, None)
            if val and isinstance(val, str) and ":" in val.strip():
                if tg_id and owner and int(owner) != int(tg_id):
                    # Token in this DB belongs to another account — ignore
                    continue
                candidates.append(val.strip())

    for path in _token_backup_paths(tg_id):
        try:
            if path.is_file():
                raw = path.read_text(encoding="utf-8").strip().splitlines()[0].strip()
                if raw and ":" in raw and len(raw) > 20:
                    candidates.append(raw)
        except Exception:
            logger.debug("read backup failed: %s", path, exc_info=True)

    # dedupe keep first
    seen = set()
    ordered = []
    for c in candidates:
        if c not in seen:
            seen.add(c)
            ordered.append(c)

    if not ordered:
        return None

    token = ordered[0]
    # Always re-sync into canonical storage so next restart finds it
    try:
        current = db.get("hikkari.inline", "bot_token", None)
        if current != token:
            logger.warning("Restored inline bot token from backup/source")
            _persist_bot_token(db, token, tg_id=tg_id)
        else:
            # still refresh files
            _persist_bot_token(db, token, tg_id=tg_id)
    except Exception:
        logger.exception("re-persist after load failed")
    return token


_TOKEN_PATTERN = re.compile(r"[0-9]{6,12}:[A-Za-z0-9_-]{30,}")


async def _bot_get_me(token: str) -> dict | None:
    try:
        import aiohttp

        timeout = aiohttp.ClientTimeout(total=12)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(
                f"https://api.telegram.org/bot{token}/getMe"
            ) as resp:
                if resp.status in (401, 403, 404):
                    return {"ok": False}
                data = await resp.json(content_type=None)
                return data if isinstance(data, dict) else None
    except Exception:
        logger.debug("getMe check failed", exc_info=True)
        return None


def _mark_dead_bot(db, uid: str, username: str = "") -> None:
    dead = _dead_bots(db)
    dead[str(uid)] = username or dead.get(str(uid), "")
    with contextlib.suppress(Exception):
        db.set("hikkari.inline", "dead_bots", dead)
        db.save()


def _dead_bots(db) -> dict:
    try:
        val = db.get("hikkari.inline", "dead_bots", {})
        return dict(val) if isinstance(val, dict) else {}
    except Exception:
        return {}


def _forget_dead_bot(db, token: str | None, tg_id: int | None = None) -> None:
    dead = _dead_bots(db)
    uid = str(token).split(":", 1)[0] if token else ""
    name = None
    with contextlib.suppress(Exception):
        name = db.get("hikkari.inline", "bot_username", None)
    if uid:
        dead[uid] = name or ""
    with contextlib.suppress(Exception):
        db.set("hikkari.inline", "dead_bots", dead)
        for mod in ("hikkari.inline", "heroku.inline", "hikka.inline"):
            db.set(mod, "bot_token", None)
        db.set("hikkari.inline", "bot_username", None)
        db.set("hikkari.inline", "inline_mode_ok", False)
        db.save()
    for path in _token_backup_paths(tg_id) + _token_backup_paths():
        with contextlib.suppress(Exception):
            path.unlink(missing_ok=True)


class TokenObtainment(InlineUnit):

    async def _resolve_bot_avatar_path(self) -> str | None:
        """Local star avatar path (prefer package assets, then download)."""
        from pathlib import Path
        from ..utils.other import ensure_builtin_asset

        candidates = (
            "hikkari-ava.png",
            "bot_avatar.png",
            "hikkari-star.png",
        )
        for name in candidates:
            p = ensure_builtin_asset(name)
            if p is not None and Path(p).is_file() and Path(p).stat().st_size > 500:
                return str(p)
        # package-relative fallback
        here = Path(__file__).resolve().parent.parent  # hikkari/
        for rel in (
            "assets/hikkari-ava.png",
            "assets/bot_avatar.png",
            "assets/hikkari-star.png",
        ):
            p = here / rel
            if p.is_file() and p.stat().st_size > 500:
                return str(p)
        root = here.parent / "assets" / "hikkari-ava.png"
        if root.is_file():
            return str(root)
        # Last resort: fetch official avatar from GitHub assets
        try:
            import urllib.request
            url = "https://raw.githubusercontent.com/Wers1xx/Hikkari/master/assets/hikkari-ava.png"
            dest = here / "assets" / "hikkari-ava.png"
            dest.parent.mkdir(parents=True, exist_ok=True)
            urllib.request.urlretrieve(url, str(dest))
            if dest.is_file() and dest.stat().st_size > 500:
                return str(dest)
        except Exception:
            pass
        return None


    async def _apply_bot_avatar(self, conv, username: str) -> bool:
        """BotFather: /setuserpic -> @username -> photo (same flow as Heroku)."""
        path = await self._resolve_bot_avatar_path()
        if not path:
            logger.warning("Bot avatar file not found, skipping /setuserpic")
            return False

        username = f"@{str(username).lstrip('@')}"
        for step in ("/setuserpic", username):
            await fw_protect()
            await asyncio.sleep(0.5)
            m = await conv.send_message(step)
            r = await conv.get_response()
            logger.debug(">> %s", m.raw_text)
            logger.debug("<< %s", r.raw_text)
            low = (r.raw_text or "").lower()
            if step == "/setuserpic" and any(
                x in low for x in ("don't have any bots", "нет ботов", "no bots")
            ):
                with contextlib.suppress(Exception):
                    await m.delete()
                    await r.delete()
                return False
            with contextlib.suppress(Exception):
                await m.delete()
                await r.delete()

        await fw_protect()
        m = await conv.send_file(path, force_document=False)
        r = await conv.get_response()
        logger.debug(">> <Photo>")
        logger.debug("<< %s", r.raw_text)
        ok = any(
            x in (r.raw_text or "").lower()
            for x in ("success", "готово", "успеш", "updated", "обновл")
        )
        with contextlib.suppress(Exception):
            await m.delete()
            await r.delete()
        if not ok:
            with contextlib.suppress(Exception):
                c = await conv.send_message("/cancel")
                cr = await conv.get_response()
                await c.delete()
                await cr.delete()
        self._db.set("hikkari.inline", f"avatar_set_{username.lstrip('@')}", bool(ok))
        return ok

    async def ensure_bot_avatar(self) -> bool:
        """Retry the avatar once if bot creation could not set it."""
        username = str(getattr(self, "bot_username", "") or "").lstrip("@")
        if not username or not self._db.get("hikkari.inline", "avatar_pending", False):
            return False
        if self._db.get("hikkari.inline", f"avatar_set_{username}", False):
            self._db.set("hikkari.inline", "avatar_pending", False)
            return True
        try:
            async with self._client.conversation("@BotFather", exclusive=False) as conv:
                ok = await self._apply_bot_avatar(conv, username)
        except Exception:
            logger.warning("ensure_bot_avatar failed", exc_info=True)
            return False
        if ok:
            self._db.set("hikkari.inline", "avatar_pending", False)
        return ok

    async def ensure_bot_inline_enabled(self, force: bool = False) -> bool:
        """If BotFather inline mode is off, turn it on for our bot username.

        Never opens @BotFather when the bot is already known-good (flag set)
        or when the inline client is connected and answering.
        """
        bot_un = getattr(self, "bot_username", None)
        if not bot_un:
            return False
        username = str(bot_un).lstrip("@")
        flag_key = f"inline_mode_ok_{username}"
        if not force and self._db.get("hikkari.inline", flag_key, False):
            return True
        # Live bot already working — mark OK, skip BotFather
        if not force and getattr(self, "init_complete", False) and getattr(self, "_bot_client", None):
            try:
                if getattr(self._bot_client, "is_connected", lambda: False)():
                    self._db.set("hikkari.inline", flag_key, True)
                    return True
            except Exception:
                pass

        try:
            from hikkaritl.tl.functions.contacts import UnblockRequest
        except Exception:
            UnblockRequest = None

        try:
            if UnblockRequest is not None:
                with contextlib.suppress(Exception):
                    await self._client(UnblockRequest(id="@BotFather"))
            async with self._client.conversation("@BotFather", exclusive=False) as conv:
                for msg in (
                    "/setinline",
                    username,
                    "user@hikkari:~$",
                    "/setinlinefeedback",
                    username,
                    "Enabled",
                ):
                    try:
                        await asyncio.sleep(0.35)
                        m = await conv.send_message(msg)
                        r = await conv.get_response()
                        logger.debug(
                            "BotFather ensure >> %s << %s",
                            msg,
                            (getattr(r, "raw_text", None) or "")[:80],
                        )
                        with contextlib.suppress(Exception):
                            await m.delete()
                        with contextlib.suppress(Exception):
                            await r.delete()
                    except Exception:
                        logger.debug("BotFather ensure step failed: %s", msg, exc_info=True)
                with contextlib.suppress(Exception):
                    await conv.send_message("/cancel")
            self._db.set("hikkari.inline", flag_key, True)
            logger.info("Ensured BotFather inline mode for @%s", username)
            return True
        except Exception:
            logger.warning("ensure_bot_inline_enabled failed for @%s", username, exc_info=True)
            return False


    async def _create_bot(self: "InlineManager"):
        logger.info("User doesn't have bot, attempting creating new one")
        async with self._client.conversation("@BotFather", exclusive=False) as conv:
            await fw_protect()
            m = await conv.send_message("/newbot")
            r = await conv.get_response()

            logger.debug(">> %s", m.raw_text)
            logger.debug("<< %s", r.raw_text)

            raw = (r.raw_text or "").lower()
            # BotFather limits / spam ban / flood
            spam_markers = (
                "sorry",
                "too many",
                "spam",
                "limited",
                "restrict",
                "can't create",
                "cannot create",
                "не могу",
                "слишком много",
                "ограничен",
            )
            if any(m in raw for m in spam_markers) or ("too many" in raw and "bot" in raw):
                logger.warning("BotFather refused /newbot (spam/limit): %s", r.raw_text)
                await fw_protect()
                with contextlib.suppress(Exception):
                    await m.delete()
                    await r.delete()
                # Do not crash — ask user for token, keep userbot running
                self._db.set("hikkari.inline", "allow_auto_create", False)
                self._db.set("hikkari.inline", "setup_prompted", False)
                prefix = self._db.get("hikkari.main", "command_prefix", False) or "."
                try:
                    await self._client.send_message(
                        "me",
                        "⚠️ <b>Не удалось создать бота через @BotFather</b>\n"
                        "(часто из‑за SpamBan / лимита на создание ботов).\n\n"
                        "Юзербот продолжит работу <b>без инлайна</b>.\n"
                        f"Укажи токен существующего бота:\n"
                        f"<code>{prefix}ch_bot_token &lt;token&gt;</code>\n\n"
                        f"Или пропусти: <code>{prefix}nobot</code>",
                        link_preview=False,
                    )
                except Exception:
                    logger.exception("Failed to notify about BotFather refusal")
                return False

            await fw_protect()

            await m.delete()
            await r.delete()

            from .. import main

            if self._db.get("hikkari.inline", "custom_bot", False):
                username = self._db.get("hikkari.inline", "custom_bot").strip("@")
                username = f"@{username}"
                try:
                    await self._client.get_entity(username)
                except ValueError:
                    pass
                else:
                    uid = utils.rand(6)
                    genran = "".join(random.choice(main.LATIN_MOCK))
                    username = f"@{genran}_{uid}_bot"
            else:
                uid = utils.rand(6)
                genran = "".join(random.choice(main.LATIN_MOCK))
                username = f"@{genran}_{uid}_bot"

            token = None
            # 1) display name  2) username (BotFather returns token here)
            for msg in [
                "✨ Hikkari userbot"[:64],
                username,
            ]:
                await fw_protect()
                m = await conv.send_message(msg)
                r = await conv.get_response()
                logger.debug(">> %s", m.raw_text)
                logger.debug("<< %s", r.raw_text)
                # Token looks like 123456789:AAH...
                found = re.search(r"([0-9]{8,12}:[A-Za-z0-9_-]{30,})", r.raw_text or "")
                if found:
                    token = found.group(1)
                await fw_protect()
                await m.delete()
                await r.delete()

            if not token:
                logger.error("Bot created but token not found in BotFather response")
                try:
                    await self._client.send_message(
                        "me",
                        (
                            "⚠️ Бот создан, но токен не найден в ответе BotFather.\n"
                            "Открой @BotFather → /token и укажи:\n"
                            "<code>.ch_bot_token &lt;token&gt;</code>"
                        ),
                        link_preview=False,
                    )
                except Exception:
                    pass
                return False

            _persist_bot_token(self._db, token, username)
            self._token = token
            logger.debug("Inline bot created, token saved (+backup)")

            # Enable inline mode + feedback
            for msg in [
                "/setinline",
                username,
                "user@hikkari:~$",
                "/setinlinefeedback",
                username,
                "Enabled",
            ]:
                try:
                    await asyncio.sleep(0.8)
                    m = await conv.send_message(msg)
                    r = await conv.get_response()
                    logger.debug(">> %s", m.raw_text)
                    logger.debug("<< %s", r.raw_text)
                    await asyncio.sleep(0.5)
                    await m.delete()
                    await r.delete()
                except Exception:
                    logger.exception("BotFather step failed: %s", msg)

            # Avatar: BotFather /setuserpic → username → photo (must be image, not document)
            try:
                if not await self._apply_bot_avatar(conv, username):
                    self._db.set("hikkari.inline", "avatar_pending", True)
            except Exception:
                logger.exception("Failed to set bot avatar")
                self._db.set("hikkari.inline", "avatar_pending", True)
                with contextlib.suppress(Exception):
                    await asyncio.sleep(0.5)
                    m = await conv.send_message("/cancel")
                    r = await conv.get_response()
                    await m.delete()
                    await r.delete()

            self._db.set("hikkari.inline", f"inline_mode_ok_{username.lstrip('@')}", True)
            logger.info("Inline bot %s created and configured", username)
            return True

    async def _prompt_inline_setup(self: "InlineManager") -> None:
        """Ask user in Saved Messages whether to create / attach an inline bot."""
        if self._db.get("hikkari.inline", "setup_prompted", False):
            return
        prefix = self._db.get("hikkari.main", "command_prefix", False) or "."
        text = (
            "✨ <b>Hikkari — Inline bot setup</b>\n\n"
            "Нужен инлайн-бот для форм, галерей и логов.\n\n"
            f"• <code>{prefix}yesbot</code> — создать нового бота через @BotFather\n"
            f"• <code>{prefix}nobot</code> — пропустить (без инлайна)\n"
            f"• <code>{prefix}ch_bot_token &lt;token&gt;</code> — свой токен "
            f"(например <code>{prefix}ch_bot_token 123456:ABC...</code>)\n\n"
            "<i>После выбора выполни</i> <code>{}restart -f</code>"
        ).format(prefix)
        try:
            await self._client.send_message("me", text)
        except Exception:
            logger.exception("Failed to send inline setup prompt to Saved Messages")
        self._db.set("hikkari.inline", "setup_prompted", True)

    async def _assert_token(
        self: "InlineManager",
        create_new_if_needed: bool = True,
        revoke_token: bool = False,
    ) -> bool:
        # Always try hard to recover token before giving up
        if not self._token:
            try:
                tg = getattr(self._client, "tg_id", None)
                recovered = _load_bot_token(self._db, tg_id=tg)
                if recovered:
                    self._token = recovered
                    logger.debug("Inline token recovered before assert")
            except Exception:
                logger.exception("token recovery in _assert_token")

        if self._token:
            return True

        # User chose to skip inline
        if self._db.get("hikkari.inline", "skip_inline", False):
            logger.info("Inline bot skipped by user (nobot)")
            return False

        allow_create = bool(self._db.get("hikkari.inline", "allow_auto_create", False))

        async def _no_bot_found():
            if not create_new_if_needed:
                return False
            if allow_create:
                return await self._create_bot()
            logger.info("No bot token — prompting user for yesbot/nobot/ch_bot_token")
            await self._prompt_inline_setup()
            return False

        logger.info("Bot token not found in db, attempting search in BotFather")

        if not self._db.get(__name__, "no_mute", False):
            await utils.dnd(
                self._client,
                await self._client.get_entity("@BotFather"),
                True,
            )
            self._db.set(__name__, "no_mute", True)

        async with self._client.conversation("@BotFather", exclusive=False) as conv:
            try:
                await fw_protect()
                m = await conv.send_message("/token")
            except YouBlockedUserError:
                await self._client(UnblockRequest(id="@BotFather"))
                await fw_protect()
                m = await conv.send_message("/token")

            r = await conv.get_response()

            logger.debug(">> %s", m.raw_text)
            logger.debug("<< %s", r.raw_text)

            await fw_protect()

            await m.delete()
            await r.delete()

            if not hasattr(r, "reply_markup") or not hasattr(r.reply_markup, "rows"):
                await conv.cancel_all()

                return await _no_bot_found()

            from .. import main

            buttons = [b for row in r.reply_markup.rows for b in row.buttons]
            custom = self._db.get("hikkari.inline", "custom_bot", False)

            def _rank(btn):
                name = btn.text.strip("@")
                if custom:
                    return 0 if name == custom else None
                if name.lower().startswith("hikkari"):
                    return 1
                match = BOT_BASE_PATTERN.fullmatch(name)
                if match and match.group(1) in main.LATIN_MOCK:
                    return 2
                return None

            ranked = sorted(
                (
                    (rank, idx, btn)
                    for idx, btn in enumerate(buttons)
                    if (rank := _rank(btn)) is not None
                ),
                key=lambda item: (item[0], item[1]),
            )

            for rank, _, button in ranked:
                btn_text = button.text.strip("@")

                if btn_text in _dead_bots(self._db).values():
                    continue

                await fw_protect()

                m = await conv.send_message(button.text)
                r = await conv.get_response()

                logger.debug(">> %s", m.raw_text)
                logger.debug("<< %s", r.raw_text)

                if revoke_token:
                    await fw_protect()
                    await m.delete()
                    await r.delete()

                    await fw_protect()

                    m = await conv.send_message("/revoke")
                    r = await conv.get_response()

                    logger.debug(">> %s", m.raw_text)
                    logger.debug("<< %s", r.raw_text)

                    await fw_protect()

                    await m.delete()
                    await r.delete()

                    await fw_protect()

                    m = await conv.send_message(button.text)
                    r = await conv.get_response()

                    logger.debug(">> %s", m.raw_text)
                    logger.debug("<< %s", r.raw_text)

                found = _TOKEN_PATTERN.search(r.raw_text or "")
                token = found.group(0) if found else None

                if not token:
                    await fw_protect()
                    await m.delete()
                    await r.delete()
                    continue

                uid = token.split(":", 1)[0]
                info = await _bot_get_me(token)
                if uid in _dead_bots(self._db) or (info is not None and not info.get("ok")):
                    _mark_dead_bot(self._db, uid, btn_text)
                    logger.warning("Bot @%s is deleted or its token is invalid, skipping", btn_text)
                    await fw_protect()
                    await m.delete()
                    await r.delete()
                    continue

                _persist_bot_token(self._db, token, btn_text)
                self._token = token

                await fw_protect()

                await m.delete()
                await r.delete()

                _flag = f"inline_mode_ok_{btn_text}"
                supports = None
                if info is not None:
                    supports = bool(info.get("result", {}).get("supports_inline_queries"))
                if supports:
                    self._db.set("hikkari.inline", _flag, True)
                    need_inline = False
                elif supports is None:
                    need_inline = not self._db.get("hikkari.inline", _flag, False)
                else:
                    need_inline = True

                if need_inline:
                    logger.info("Enabling inline mode for @%s", btn_text)
                    for msg in [
                        "/setinline",
                        button.text,
                        "user@hikkari:~$",
                        "/setinlinefeedback",
                        button.text,
                        "Enabled",
                    ]:
                        await fw_protect()
                        m = await conv.send_message(msg)
                        r = await conv.get_response()

                        logger.debug(">> %s", m.raw_text)
                        logger.debug("<< %s", r.raw_text)

                        await fw_protect()

                        await m.delete()
                        await r.delete()

                    self._db.set("hikkari.inline", _flag, True)

                    if rank == 2:
                        try:
                            if not await self._apply_bot_avatar(conv, btn_text):
                                self._db.set("hikkari.inline", "avatar_pending", True)
                        except Exception:
                            logger.exception("Failed to set bot avatar")
                            self._db.set("hikkari.inline", "avatar_pending", True)

                with contextlib.suppress(Exception):
                    self._db.save()

                logger.info("Using inline bot @%s", btn_text)
                return True

        return await _no_bot_found()

    async def _reassert_token(self: "InlineManager"):
        """Retry inline manager with existing token. Never revoke at BotFather."""
        token = _load_bot_token(self._db)
        if token:
            self._token = token
            try:
                await self.register_manager(ignore_token_checks=True)
                return True
            except Exception:
                logger.exception("Reassert with existing token failed")
                self.init_complete = False
                return False
        # No token at all — do not revoke anything; just prompt / create path
        is_token_asserted = await self._assert_token(revoke_token=False)
        if not is_token_asserted:
            self.init_complete = False
            return False
        await self.register_manager(ignore_token_checks=True)
        return True

    async def _dp_revoke_token(self: "InlineManager", already_initialised: bool = True):
        """Handle bot auth failure WITHOUT deleting the stored token.

        Losing the token forces painful re-setup. Keep it in DB + backup file;
        only drop the in-memory client and retry with the same token / session.
        """
        logger.error(
            "Inline bot auth issue (polling/token). "
            "Token is KEPT — will retry with same credentials."
        )
        # Drop only runtime state
        self._token = self._db.get("hikkari.inline", "bot_token", None) or self._token
        self.init_complete = False

        # Corrupt bot session is a common cause of AccessTokenInvalid — remove it
        try:
            from .. import main as _main
            import pathlib
            me = getattr(self, "_me", None) or getattr(self._client, "tg_id", None)
            if self._token and me:
                bot_uid = str(self._token).split(":", 1)[0]
                sess = pathlib.Path(_main.SESSIONS_DIR) / f"hikkari-{me}-bot-{bot_uid}"
                for path in (
                    sess,
                    pathlib.Path(str(sess) + ".session"),
                    pathlib.Path(str(sess) + ".session-journal"),
                ):
                    if path.exists():
                        path.unlink(missing_ok=True)
                        logger.debug("Removed stale bot session: %s", path)
        except Exception:
            logger.exception("Failed to cleanup bot session files")

        if already_initialised:
            asyncio.ensure_future(self._reassert_token())
        else:
            return await self._reassert_token()


    async def _check_bot(self: "InlineManager", username: str):
        username = username.strip("@")
        async with self._client.conversation("@BotFather", exclusive=False) as conv:
            try:
                m = await conv.send_message("/token")
            except YouBlockedUserError:
                await self._client(UnblockRequest(id="@BotFather"))
                m = await conv.send_message("/token")

            r = await conv.get_response()

            await m.delete()
            await r.delete()

            if not hasattr(r, "reply_markup") or not hasattr(r.reply_markup, "rows"):
                return False

            for row in r.reply_markup.rows:
                for button in row.buttons:
                    if username != button.text.strip("@"):
                        continue

                    m = await conv.send_message("/cancel")
                    r = await conv.get_response()

                    await m.delete()
                    await r.delete()

                    return True
