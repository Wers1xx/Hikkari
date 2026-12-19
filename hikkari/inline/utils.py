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
import contextvars
import functools
import io
import itertools
import logging
import os
import re
import time
import traceback
import typing
from collections.abc import Callable
from copy import deepcopy
from urllib.parse import urlparse

from hikkaritl.errors.rpcbaseerrors import RPCError
from hikkaritl.errors.rpcerrorlist import (
    FloodWaitError,
    MediaPrevInvalidError,
    MessageNotModifiedError,
)

from .. import utils
from ..types import HikkariReplyMarkup
from .tl import make_button
from .types import InlineCall, InlineUnit

if typing.TYPE_CHECKING:
    from ..inline.core import InlineManager

logger = logging.getLogger(__name__)

VALID_BUTTON_STYLES = {"danger", "primary", "success"}
TG_EMOJI_RE = re.compile(
    r"<tg-emoji\b[^>]*\bemoji-id\s*=\s*['\"]?\d+['\"]?[^>]*>(.*?)</tg-emoji>",
    flags=re.IGNORECASE | re.DOTALL,
)


_EDIT_HELD: contextvars.ContextVar = contextvars.ContextVar("hikkari_edit_held", default=frozenset())


class Utils(InlineUnit):
    def _has_premium_emoji(self, text: typing.Any) -> bool:
        return isinstance(text, str) and bool(TG_EMOJI_RE.search(text))

    def _needs_premium_emoji_pre_edit(self, text: typing.Any) -> bool:
        return self._has_premium_emoji(text) and bool(
            getattr(getattr(self._client, "hikkari_me", None), "premium", False)
        )

    def _get_button_style(self, button: dict) -> str | None:
        """Extract and validate button style from button dict"""
        style = button.get("style")
        if style and style in VALID_BUTTON_STYLES:
            return style
        return None

    def _get_button_emoji_id(self, button: dict) -> str | None:
        """Extract button custom emoji ID (explicit or from <emoji document_id=…> in text)."""
        emoji_id = button.get("emoji_id") or button.get("icon") or button.get("icon_custom_emoji_id")
        if emoji_id:
            return str(emoji_id).strip()
        text = str(button.get("text") or "")
        m = re.search(
            r'(?:document_id|emoji-id|emoji_id)\s*=\s*["\']?(\d{5,})',
            text,
            flags=re.I,
        )
        if m:
            return m.group(1)
        return None


    def _generate_markup(
        self: "InlineManager",
        markup_obj: HikkariReplyMarkup | str | None,
    ) -> list[list[typing.Any]] | None:
        """Generate markup for form or list of `dict`s"""
        if not markup_obj:
            return None

        if hasattr(markup_obj, "SUBCLASS_OF_ID"):
            return markup_obj

        markup = []

        map_ = (
            self._units[markup_obj]["buttons"]
            if isinstance(markup_obj, str)
            else markup_obj
        )

        map_ = self._normalize_markup(map_)

        setup_callbacks = False

        for row in map_:
            for button in row:
                if not isinstance(button, dict):
                    # try convert objects with to_dict
                    try:
                        if hasattr(button, "to_dict"):
                            button = self._normalize_button_dict(button.to_dict())
                        elif hasattr(button, "to_python"):
                            button = self._normalize_button_dict(button.to_python())
                    except Exception:
                        button = None
                    if not isinstance(button, dict):
                        logger.error(
                            "Button %s is not a `dict`, but `%s` — skip",
                            button,
                            type(button),
                        )
                        continue

                if "callback" not in button:
                    if button.get("action") == "close":
                        # Heroku-style: only owner/co-owners can close (no disable_security)
                        button["callback"] = self._close_unit_handler
                        button["force_me"] = True
                        button.pop("disable_security", None)
                        button.pop("allow_public", None)
                        button.setdefault("args", ())
                        if not button.get("_callback_data"):
                            button["_callback_data"] = f"close/{utils.rand(20)}"
                        self._custom_map[button["_callback_data"]] = {
                            "handler": self._close_unit_handler,
                            "always_allow": [],
                            "args": (),
                            "kwargs": {},
                            "force_me": True,
                            "disable_security": False,
                            "message": True,
                        }

                    if button.get("action") == "unload":
                        button["callback"] = self._unload_unit_handler
                        button["disable_security"] = True

                    if button.get("action") == "answer":
                        if not button.get("message"):
                            logger.error(
                                "Button %s has no `message` to answer with", button
                            )
                            return None

                        button["callback"] = functools.partial(
                            self._answer_unit_handler,
                            show_alert=button.get("show_alert", False),
                            text=button["message"],
                        )

                if "callback" in button:
                    if "_callback_data" not in button:
                        button["_callback_data"] = utils.rand(30)
                    # Always register handler, even when _callback_data was pre-set
                    setup_callbacks = True

                if "input" in button and "_switch_query" not in button:
                    button["_switch_query"] = utils.rand(10)

        for row in map_:
            line = []
            for button in row:
                try:
                    # Heroku-compatible: plain text + optional style + icon (document_id)
                    _raw_txt = str(button.get("text") or "•")
                    try:
                        from ..utils.emoji_prem import prem_btn_text

                        _raw_txt = prem_btn_text(_raw_txt) or _raw_txt
                    except Exception:
                        _raw_txt = re.sub(r"<[^>]+>", "", _raw_txt)
                    btn_kwargs = {"text": _raw_txt.strip() or "•"}
                    _st = self._get_button_style(button)
                    if _st:
                        btn_kwargs["style"] = _st
                    _ic = self._get_button_emoji_id(button)
                    if _ic:
                        btn_kwargs["icon"] = _ic
                    # style/icon passed via make_button (hikkaritl 1.1.7+)

                    match True:
                        case _ if "url" in button:
                            if not utils.check_url(button["url"]):
                                logger.warning(
                                    "Button have not been added to form, "
                                    "because its url is invalid"
                                )
                                continue
                            btn_kwargs["url"] = button["url"]

                        case _ if "input" in button:
                            if not button.get("_switch_query"):
                                button["_switch_query"] = utils.rand(10)
                            btn_kwargs["switch_inline_query_current_chat"] = (
                                str(button["_switch_query"]) + " "
                            )

                        case _ if "callback" in button:
                            btn_kwargs["data"] = button["_callback_data"]

                            if setup_callbacks:
                                args = button.get("args", ())
                                if isinstance(args, dict):
                                    args = ()
                                self._custom_map[button["_callback_data"]] = {
                                    "handler": button["callback"],
                                    "always_allow": button.get("always_allow", [])
                                    or [],
                                    "args": args if args is not None else (),
                                    "kwargs": button.get("kwargs", {}) or {},
                                    "force_me": button.get("force_me", False),
                                    "disable_security": button.get(
                                        "disable_security", False
                                    ),
                                    # so security checks don't hard-fail
                                    "message": button.get("message", True),
                                    "perms_map": button.get(
                                        "perms_map",
                                        lambda: self._client.dispatcher.security._default,
                                    ),
                                }

                        case _ if "data" in button or "callback_data" in button:
                            raw = button.get("data", button.get("callback_data"))
                            if isinstance(raw, bytes):
                                btn_kwargs["data"] = raw
                            else:
                                btn_kwargs["data"] = str(raw) if raw is not None else "0"

                        case _ if "web_app" in button:
                            btn_kwargs["web_app"] = button["web_app"]

                        case _ if "copy" in button:
                            btn_kwargs["copy_text"] = button["copy"]

                        case _ if "switch_inline_query_current_chat" in button:
                            btn_kwargs["switch_inline_query_current_chat"] = button[
                                "switch_inline_query_current_chat"
                            ]

                        case _ if "switch_inline_query" in button:
                            btn_kwargs["switch_inline_query"] = button[
                                "switch_inline_query"
                            ]

                        case _:
                            logger.warning(
                                (
                                    "Button have not been added to "
                                    "form, because it is not structured "
                                    "properly. %s"
                                ),
                                button,
                            )
                            continue

                    line.append(make_button(**btn_kwargs))

                except KeyError:
                    logger.exception(
                        "Error while forming markup! Skipping broken button. %s",
                        button,
                    )
                    continue
                except Exception as e:
                    logger.exception("Unexpected error creating button (skip): %s", e)
                    continue

            markup.append(line)

        # Persist mutated buttons (with _callback_data) so Bot API keyboard path
        # can see them. _normalize_markup may return new dict copies.
        if isinstance(markup_obj, str) and markup_obj in getattr(self, "_units", {}):
            try:
                self._units[markup_obj]["buttons"] = map_
            except Exception:
                pass

        return markup

    generate_markup = _generate_markup

    def buttons_to_bot_api_keyboard(self, markup_obj) -> list[list[dict]] | None:
        """
        Convert unit/list markup to Bot API inline_keyboard with icon_custom_emoji_id.
        Official Bot API field for premium emoji on buttons.
        """
        if not markup_obj:
            return None
        # Make sure callback buttons got `_callback_data` and handlers are registered,
        # otherwise they are silently dropped below (buttons "disappear").
        with contextlib.suppress(Exception):
            self._generate_markup(markup_obj)
        if isinstance(markup_obj, str):
            unit = self._units.get(markup_obj) or {}
            map_ = unit.get("buttons") or []
        else:
            map_ = markup_obj
        map_ = self._normalize_markup(map_)
        keyboard = []
        for row in map_:
            krow = []
            for button in row:
                if not isinstance(button, dict):
                    continue
                raw = str(button.get("text") or "•")
                try:
                    from ..utils.emoji_prem import prem_btn_text
                    text = prem_btn_text(raw)
                except Exception:
                    text = re.sub(
                        r"<[^>]+>",
                        "",
                        raw,
                    )
                item: dict = {"text": text or "•"}
                eid = self._get_button_emoji_id(button)
                if eid:
                    item["icon_custom_emoji_id"] = str(eid).strip()
                style = self._get_button_style(button)
                if style:
                    # Bot API 9.x button style (optional)
                    item["style"] = style
                if "url" in button:
                    item["url"] = button["url"]
                elif button.get("_callback_data"):
                    item["callback_data"] = str(button["_callback_data"])
                elif "data" in button:
                    item["callback_data"] = str(button["data"])
                elif "web_app" in button:
                    app = button["web_app"]
                    item["web_app"] = {"url": app if isinstance(app, str) else app.get("url")}
                elif "switch_inline_query_current_chat" in button or "_switch_query" in button:
                    q = button.get("switch_inline_query_current_chat") or (
                        button.get("_switch_query", "") + " "
                    )
                    item["switch_inline_query_current_chat"] = q
                elif "switch_inline_query" in button:
                    item["switch_inline_query"] = button["switch_inline_query"]
                elif "copy" in button:
                    item["copy_text"] = {"text": button["copy"]}
                elif button.get("action") == "close":
                    # close without prior generate_markup — use stable token
                    cd = button.get("_callback_data") or f"close/{utils.rand(12)}"
                    button["_callback_data"] = cd
                    item["callback_data"] = str(cd)
                else:
                    if button.get("_callback_data"):
                        item["callback_data"] = str(button["_callback_data"])
                    elif "callback" in button:
                        # last resort: should not happen after generate_markup
                        continue
                    else:
                        continue
                krow.append(item)
            if krow:
                keyboard.append(krow)
        return keyboard or None

    async def answer_inline_bot_api(
        self,
        inline_query_id: str | int,
        *,
        title: str = "Hikkari",
        message_text: str,
        parse_mode: str = "HTML",
        markup_obj=None,
        cache_time: int = 0,
        disable_web_page_preview: bool = True,
    ) -> bool:
        """answerInlineQuery via HTTP Bot API (supports icon_custom_emoji_id)."""
        token = getattr(self, "_token", None) or getattr(self, "token", None)
        if not token:
            return False
        # ensure callbacks assigned
        if markup_obj is not None:
            self.generate_markup(markup_obj)
        keyboard = self.buttons_to_bot_api_keyboard(markup_obj) if markup_obj is not None else None
        result = {
            "type": "article",
            "id": utils.rand(16),
            "title": title[:64] or "Hikkari",
            "input_message_content": {
                "message_text": message_text[:4096],
                "parse_mode": parse_mode,
                "disable_web_page_preview": disable_web_page_preview,
            },
        }
        if keyboard:
            result["reply_markup"] = {"inline_keyboard": keyboard}
        payload = {
            "inline_query_id": str(inline_query_id),
            "results": [result],
            "cache_time": int(cache_time),
        }
        import aiohttp
        url = f"https://api.telegram.org/bot{token}/answerInlineQuery"
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(url, json=payload, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                    data = await resp.json(content_type=None)
                    if not data.get("ok"):
                        logger.warning("answerInlineQuery BotAPI failed: %s", data)
                        return False
                    return True
        except Exception:
            logger.exception("answerInlineQuery BotAPI error")
            return False



    async def _close_unit_handler(
        self: "InlineManager", call: InlineCall, unit_id: str | None = None
    ):
        """Close form by deleting the message in chat (via forms included)."""
        with contextlib.suppress(Exception):
            await call.answer()

        if not unit_id:
            unit_id = getattr(call, "unit_id", None)

        imid = getattr(call, "inline_message_id", None)
        units = getattr(self, "_units", None) or {}
        unit = units.get(unit_id) if unit_id else None

        if unit is None and imid is not None:
            imid_s = str(imid)
            for uid, u_ent in list(units.items()):
                if not isinstance(u_ent, dict):
                    continue
                stored = u_ent.get("inline_message_id")
                if stored is not None and (stored == imid or str(stored) == imid_s):
                    unit_id = uid
                    unit = u_ent
                    break

        chat = getattr(call, "chat_id", None)
        msg_id = getattr(call, "message_id", None)
        if isinstance(unit, dict):
            chat = chat or unit.get("chat")
            msg_id = msg_id or unit.get("message_id")
            imid = imid or unit.get("inline_message_id")
        with contextlib.suppress(Exception):
            msg = getattr(call, "message", None)
            if msg is not None:
                chat = chat or utils.get_chat_id(msg)
                msg_id = msg_id or getattr(msg, "id", None) or getattr(msg, "message_id", None)

        token = getattr(self, "_token", None)
        done = False

        try:
            chat_i = int(chat) if chat is not None else None
            mid_i = int(msg_id) if msg_id is not None else None
        except Exception:
            chat_i, mid_i = None, None

        async def _user_delete() -> bool:
            if chat_i is None or mid_i is None:
                return False
            try:
                res = await self._client.delete_messages(chat_i, [mid_i], revoke=True)
                return bool(res)
            except Exception:
                with contextlib.suppress(Exception):
                    await self._client.delete_messages(chat_i, [mid_i])
                    return True
                return False

        # 1) Prefer real delete via user client (via@ messages live in the chat)
        done = await _user_delete()

        # 2) InlineCall.delete / unit helper
        if not done:
            with contextlib.suppress(Exception):
                if hasattr(call, "delete") and await call.delete():
                    done = True
        if not done and unit_id:
            with contextlib.suppress(Exception):
                if await self._delete_unit_message(
                    call, unit_id=unit_id, chat_id=chat_i, message_id=mid_i
                ):
                    done = True

        # 3) Bot API deleteMessage
        if not done and token and chat_i is not None and mid_i is not None:
            with contextlib.suppress(Exception):
                import aiohttp
                async with aiohttp.ClientSession() as session:
                    async with session.post(
                        f"https://api.telegram.org/bot{token}/deleteMessage",
                        json={"chat_id": chat_i, "message_id": mid_i},
                        timeout=aiohttp.ClientTimeout(total=8),
                    ) as resp:
                        data = await resp.json(content_type=None)
                        if data.get("ok"):
                            done = True

        # 4) Still there: strip keyboard, then delete again (no permanent emoji)
        if not done:
            with contextlib.suppress(Exception):
                if hasattr(call, "edit"):
                    await call.edit("​", reply_markup=None)
            if not done and token and imid is not None:
                with contextlib.suppress(Exception):
                    import aiohttp
                    async with aiohttp.ClientSession() as session:
                        await session.post(
                            f"https://api.telegram.org/bot{token}/editMessageText",
                            json={
                                "inline_message_id": str(imid),
                                "text": "​",
                                "reply_markup": {"inline_keyboard": []},
                            },
                            timeout=aiohttp.ClientTimeout(total=8),
                        )
            done = await _user_delete() or done

        if unit_id and isinstance(units, dict):
            with contextlib.suppress(Exception):
                units.pop(unit_id, None)
        return done


    async def _unload_unit_handler(self: "InlineManager", call: InlineCall):
        await call.unload()

    async def _answer_unit_handler(
        self: "InlineManager", call: InlineCall, text: str, show_alert: bool
    ):
        await call.answer(text, show_alert=show_alert)

    def _reverse_method_lookup(
        self: "InlineManager", needle: Callable, /
    ) -> str | None:
        return next(
            (
                name
                for name, method in itertools.chain(
                    self._allmodules.inline_handlers.items(),
                    self._allmodules.callback_handlers.items(),
                )
                if method == needle
            ),
            None,
        )

    async def check_inline_security(
        self: "InlineManager", *, func: typing.Callable, user: int
    ) -> bool:
        """Checks if user with id `user` is allowed to run function `func`"""
        return await self._client.dispatcher.security.check(
            message=None,
            func=func,
            user_id=user,
            inline_cmd=self._reverse_method_lookup(func),
        )

    def _find_caller_sec_map(
        self: "InlineManager",
    ) -> typing.Callable[[], int] | None:
        try:
            caller = utils.find_caller()
            if not caller:
                return None

            logger.debug("Found caller: %s", caller)

            return lambda: self._client.dispatcher.security.get_flags(
                getattr(caller, "__self__", caller),
            )
        except Exception:
            logger.debug("Can't parse security mask in form", exc_info=True)

        return None

    @staticmethod
    def _tl_button_to_dict(btn) -> dict | None:
        """Convert Telethon-style buttons (Button.inline/url/switch_inline, raw
        KeyboardButton*/KeyboardInlineButton) into a Hikka button dict."""
        if isinstance(btn, dict):
            return btn
        # telethon.tl.custom.Button wraps the real button in `.button`
        inner = getattr(btn, "button", None)
        if inner is not None and not isinstance(inner, (str, bytes)):
            btn = inner
        text = getattr(btn, "text", None)
        if text is None:
            return None
        out: dict[str, typing.Any] = {"text": str(text)}
        style = getattr(btn, "style", None)
        if style is not None:
            for _k in ("bg_primary", "bg_danger", "bg_success"):
                if getattr(style, _k, False):
                    out["style"] = {
                        "bg_primary": "primary",
                        "bg_danger": "danger",
                        "bg_success": "success",
                    }[_k]
                    break
        # layer >= 230: KeyboardInlineButton(text, type=InlineButtonType*)
        bt = getattr(btn, "type", None)
        src = bt if bt is not None else btn
        cname = type(src).__name__
        data = getattr(src, "data", None)
        url = getattr(src, "url", None)
        if "Callback" in cname or (data is not None and url is None and "Url" not in cname):
            if isinstance(data, (bytes, bytearray)):
                data = bytes(data).decode("utf-8", errors="ignore")
            out["data"] = data if data is not None else ""
        elif "SwitchInline" in cname or "SwitchInline" in type(btn).__name__:
            q = getattr(src, "query", None) or getattr(btn, "query", "") or ""
            out["switch_inline_query_current_chat" if getattr(src, "same_peer", False) else "switch_inline_query"] = q
            out["input"] = q
        elif url:
            out["url"] = url
        elif "Copy" in cname:
            out["copy"] = getattr(src, "copy_text", "") or ""
        else:
            # request_phone / geo / plain KeyboardButton etc. cannot work inline
            out["data"] = text
        return out

    def _flatten_tl_markup(self, markup):
        """Telethon ReplyInlineMarkup / InlineKeyboardMarkup / Button lists -> rows of dicts."""
        rows = getattr(markup, "rows", None)
        if rows is None:
            return markup
        out = []
        for row in rows:
            items = getattr(row, "buttons", row)
            conv = [self._tl_button_to_dict(b) for b in items]
            conv = [c for c in conv if c]
            if conv:
                out.append(conv)
        return out

    def _normalize_markup(
        self: "InlineManager", reply_markup: HikkariReplyMarkup
    ) -> list[list[dict[str, typing.Any]]]:
        """Normalize any common markup shape into list[list[dict]].

        Supports:
        - Hikka: [[{text, callback}, ...], ...]
        - Hikka flat: [{text, callback}, ...]
        - Bot API: {"inline_keyboard": [[{text, callback_data}, ...]]}
        - single button dict
        """
        if reply_markup is None:
            return []

        # Telethon-style objects (ReplyInlineMarkup, Button.inline, ...)
        if not isinstance(reply_markup, (list, tuple, dict)):
            reply_markup = self._flatten_tl_markup(reply_markup)
        if isinstance(reply_markup, (list, tuple)):
            _conv = []
            for _row in reply_markup:
                if isinstance(_row, (list, tuple)):
                    _r = [self._tl_button_to_dict(b) if not isinstance(b, dict) else b for b in _row]
                    _conv.append([b for b in _r if b])
                elif isinstance(_row, dict):
                    _conv.append(_row)
                else:
                    _b = self._tl_button_to_dict(_row)
                    if _b:
                        _conv.append([_b])
            reply_markup = _conv

        # Bot API / aiogram keyboard object
        if not isinstance(reply_markup, (list, dict)):
            for attr in ("inline_keyboard", "keyboard", "to_python", "to_dict"):
                if hasattr(reply_markup, attr):
                    try:
                        val = getattr(reply_markup, attr)
                        reply_markup = val() if callable(val) else val
                        break
                    except Exception:
                        pass

        if isinstance(reply_markup, dict):
            if "inline_keyboard" in reply_markup:
                reply_markup = reply_markup.get("inline_keyboard") or []
            elif "keyboard" in reply_markup and not (
                "text" in reply_markup
                or "callback" in reply_markup
                or "data" in reply_markup
                or "callback_data" in reply_markup
                or "url" in reply_markup
                or "action" in reply_markup
            ):
                reply_markup = reply_markup.get("keyboard") or []
            else:
                # single button — keep same object
                self._normalize_button_dict(reply_markup, inplace=True)
                return [[reply_markup]]

        if not isinstance(reply_markup, list):
            return []

        # flat list of buttons -> one row
        if reply_markup and any(isinstance(i, dict) for i in reply_markup) and not any(
            isinstance(i, (list, tuple)) for i in reply_markup
        ):
            for b in reply_markup:
                if isinstance(b, dict):
                    self._normalize_button_dict(b, inplace=True)
            return [list(reply_markup)]

        rows = []
        for row in reply_markup:
            if isinstance(row, dict):
                # mutate aliases in place, keep same object
                self._normalize_button_dict(row, inplace=True)
                rows.append([row])
            elif isinstance(row, (list, tuple)):
                new_row = []
                for b in row:
                    if isinstance(b, dict):
                        self._normalize_button_dict(b, inplace=True)
                        new_row.append(b)
                    else:
                        new_row.append(b)
                rows.append(new_row)
            else:
                continue
        return rows

    def _normalize_button_dict(self, button: dict, inplace: bool = False) -> dict:
        """Map Bot API / mixed keys onto Hikka button dict."""
        if not isinstance(button, dict):
            return button
        b = button if inplace else dict(button)
        # callback_data -> data (Bot API)
        if "callback_data" in b and "data" not in b and "callback" not in b:
            b["data"] = b.pop("callback_data")
        elif "callback_data" in b and "data" not in b:
            b["data"] = b.get("callback_data")
        if "icon_custom_emoji_id" in b and "emoji_id" not in b:
            b["emoji_id"] = b["icon_custom_emoji_id"]
        if "open_url" in b and "url" not in b:
            b["url"] = b["open_url"]
        return b


    def _clip_inline_text(
        self: "InlineManager",
        text: str | None,
        *,
        has_media: bool = False,
        hard_limit: int | None = None,
    ) -> str | None:
        """Telegram limits: 1024 caption with media, 4096 plain text.

        TG counts UTF-16 code units of the *parsed* caption; HTML tags inflate
        the raw string, so we clip conservatively on both raw and plain length.
        """
        if text is None:
            return None
        if not isinstance(text, str):
            text = str(text)
        limit = hard_limit if hard_limit is not None else (1024 if has_media else 4096)
        # Soft margin so markup + entities stay under the hard API cap
        soft = max(64, limit - 32)

        def _plain(s: str) -> str:
            import re as _re
            s = _re.sub(r"<tg-emoji\b[^>]*>.*?</tg-emoji>", "X", s, flags=_re.I | _re.S)
            s = _re.sub(r"<[^>]+>", "", s)
            return s

        if len(text) <= soft and len(_plain(text)) <= soft:
            return text

        # Prefer smart_split if available (entity-safe)
        try:
            from .. import utils as _u
            from hikkaritl.extensions import html as _html

            plain, ents = _html.parse(text)
            pages = list(_u.smart_split(plain, ents, soft))
            if pages:
                return pages[0]
        except Exception:
            pass

        cut = text[:soft]
        if "<" in cut and cut.rfind("<") > cut.rfind(">"):
            cut = cut[: cut.rfind("<")]
        # Keep closing a few common tags if we broke them
        for tag in ("blockquote", "b", "i", "code", "pre", "a"):
            if f"<{tag}" in cut.lower() and f"</{tag}>" not in cut.lower():
                cut += f"</{tag}>"
        return cut + "…"

    def sanitise_text(self: "InlineManager", text: str) -> str:
        """Prepare text for inline bot (Bot API HTML).

        Always convert <emoji document_id> → <tg-emoji emoji-id> so answerInlineQuery
        renders custom emoji when the bot is allowed (owner Premium / Fragment).
        Non-premium viewers still see the fallback unicode inside the tag.
        """
        if not isinstance(text, str):
            return text
        try:
            from ..utils.emoji_prem import emoji_for_bot_api
            text = emoji_for_bot_api(text)
        except Exception:
            text = re.sub(
                r'<emoji\s+document_id\s*=\s*["\']?(\d+)["\']?\s*>(.*?)</emoji>',
                r'<tg-emoji emoji-id="\1">\2</tg-emoji>',
                text,
                flags=re.I | re.S,
            )
        return text

    async def _edit_unit(self: "InlineManager", *args, **kwargs) -> bool:
        """Serialise edits of one unit and drop immediate exact duplicates.

        Several code paths may edit the same inline message at nearly the same
        time (open pre-edit, module's own edit, pagination, ttl). Concurrent
        edits could land in any order (premium emoji appearing/disappearing),
        so they are applied strictly one after another.
        """
        unit_id = kwargs.get("unit_id")
        held = _EDIT_HELD.get()
        if not unit_id or unit_id in held:
            return await self._edit_unit_impl(*args, **kwargs)

        locks = self.__dict__.setdefault("_edit_locks", {})
        lock = locks.get(unit_id)
        if lock is None:
            lock = locks[unit_id] = asyncio.Lock()

        sig = None
        with contextlib.suppress(Exception):
            sig = hash(
                repr(
                    (
                        args[:2],
                        {
                            k: v
                            for k, v in kwargs.items()
                            if k in ("rich_message", "photo", "gif", "file", "video", "audio")
                        },
                    )
                )
            )
        async with lock:
            last = self.__dict__.setdefault("_edit_last", {}).get(unit_id)
            now = time.monotonic()
            if sig is not None and last and last[0] == sig and now - last[1] < 1.0 and last[2]:
                logger.debug("edit_unit %s: identical edit skipped", unit_id)
                return True
            token = _EDIT_HELD.set(held | {unit_id})
            try:
                if logger.isEnabledFor(logging.DEBUG):
                    caller = "/".join(
                        f"{os.path.basename(f.filename)}:{f.lineno}"
                        for f in traceback.extract_stack(limit=6)[:-1]
                    )
                    logger.debug("edit_unit %s via %s", unit_id, caller)
                ok = await self._edit_unit_impl(*args, **kwargs)
            finally:
                _EDIT_HELD.reset(token)
            self._edit_last[unit_id] = (sig, time.monotonic(), bool(ok))
            return ok

    async def _edit_unit_impl(
        self: "InlineManager",
        text: str | None = None,
        reply_markup: HikkariReplyMarkup | None = None,
        *,
        photo: str | None = None,
        file: str | None = None,
        video: str | None = None,
        audio: dict | str | None = None,
        gif: str | None = None,
        mime_type: str | None = None,
        force_me: bool | None = None,
        disable_security: bool | None = None,
        always_allow: list[int] | None = None,
        disable_web_page_preview: bool = True,
        query: typing.Any | None = None,
        unit_id: str | None = None,
        inline_message_id: str | None = None,
        chat_id: int | None = None,
        message_id: int | None = None,
        rich_message: typing.Any = None,
    ) -> bool:
        """
        Edits unit message
        :param text: Text of message
        :param reply_markup: Inline keyboard
        :param photo: Url to a valid photo to attach to message
        :param file: Url to a valid file to attach to message
        :param video: Url to a valid video to attach to message
        :param audio: Url to a valid audio to attach to message
        :param gif: Url to a valid gif to attach to message
        :param mime_type: Mime type of file
        :param force_me: Allow only userbot owner to interact with buttons
        :param disable_security: Disable security check for buttons
        :param always_allow: List of user ids, which will always be allowed
        :param disable_web_page_preview: Disable web page preview
        :param query: Callback query
        :return: Status of edit
        """

        reply_markup = self._validate_markup(reply_markup) or []

        # Persist rich payload on unit for subsequent edits
        if unit_id and unit_id in self._units and rich_message is not None:
            self._units[unit_id]["rich_message"] = rich_message

        # Rich edit only when explicitly passed, or markup-only on existing rich unit.
        # If `text` is provided without rich_message — do NOT reuse stale rich HTML
        # (that left config pages stuck on "choose category" with new buttons).
        rm = None
        _u_rich = self._units.get(unit_id) if unit_id and unit_id in self._units else None
        _is_rich_unit = bool(
            _u_rich
            and (
                _u_rich.get("type") == "rich"
                or _u_rich.get("rich_message") is not None
                or _u_rich.get("rich_html") is not None
            )
        )
        if rich_message is not None:
            rm = rich_message
        elif _is_rich_unit and text is None and photo is None and gif is None \
                and file is None and video is None and audio is None:
            # markup-only / empty edit on a Rich unit (button click, Close, pagination):
            # re-render the stored Rich payload instead of failing.
            if _u_rich.get("type") == "rich":
                rm = _u_rich.get("rich_html") or _u_rich.get("rich_message")
            else:
                rm = _u_rich.get("rich_message") or _u_rich.get("rich_html")
        elif _is_rich_unit and _u_rich.get("type") == "rich" and isinstance(text, str):
            # Plain text pushed into a Rich-only unit: keep it Rich (classic edit of
            # an inline Rich message is rejected by Telegram and drops the keyboard).
            try:
                from ..utils.rich_api import to_rich_compatible
                rm = to_rich_compatible(
                    text if "<p" in text.lower() or "<table" in text.lower()
                    else f"<p>{text}</p>"
                )
            except Exception:
                rm = None

        if rm is not None:
            try:
                mid = inline_message_id
                if mid is None and unit_id and unit_id in self._units:
                    mid = self._units[unit_id].get("inline_message_id")
                    if mid is None and self._units[unit_id].get("type") in ("form", "rich"):
                        # chosen_inline_result may still be in flight: wait a bit
                        for _ in range(40):
                            await asyncio.sleep(0.1)
                            if unit_id not in self._units:
                                break
                            mid = self._units[unit_id].get("inline_message_id")
                            if mid is not None:
                                break

                # Always keep unit state in sync (buttons + rich payload)
                if unit_id and unit_id in self._units:
                    if reply_markup:
                        self._units[unit_id]["buttons"] = reply_markup
                    if text is not None:
                        self._units[unit_id]["text"] = text
                    self._units[unit_id]["rich_message"] = rm
                    with contextlib.suppress(Exception):
                        if reply_markup:
                            self.generate_markup(unit_id)

                kb = None
                with contextlib.suppress(Exception):
                    kb = self.generate_markup(unit_id) if unit_id else None

                # Rich HTML that already embeds <tg-button> rows: swap placeholder
                # rows (`noop` data) for the registered ones, drop duplicates.
                if isinstance(rm, str) and "<tg-button" in rm.lower():
                    with contextlib.suppress(Exception):
                        from ..utils.rich_api import merge_button_rows
                        _mk = (
                            self._units[unit_id].get("buttons")
                            if unit_id and unit_id in self._units
                            else reply_markup
                        ) or reply_markup
                        if _mk:
                            rm = merge_button_rows(rm, _mk, unit_id or "")
                            if unit_id and unit_id in self._units:
                                self._units[unit_id]["rich_message"] = rm

                with contextlib.suppress(Exception):
                    await self.ensure_inline_ready()
                if mid and isinstance(rm, str):
                    # Prefer HTTP Bot API so button style (danger/primary) is kept
                    try:
                        from ..utils.rich_api import (
                            edit_rich_message as _erm_http,
                            _find_bot_token,
                        )
                        token = _find_bot_token(
                            getattr(self, "_client", None)
                            or getattr(self, "client", None)
                        ) or getattr(self, "_token", None) or getattr(self, "token", None)
                        kb_api = None
                        with contextlib.suppress(Exception):
                            kb_api = self.buttons_to_bot_api_keyboard(
                                unit_id if unit_id else reply_markup
                            )
                        pure = "<tg-button" in rm
                        if token and not pure:
                            ok = await _erm_http(
                                token,
                                rm,
                                inline_message_id=mid,
                                reply_markup={"inline_keyboard": kb_api}
                                if kb_api
                                else None,
                            )
                            if ok:
                                return True
                    except Exception as e:
                        logger.debug("HTTP rich edit failed: %s", e)

                if mid and hasattr(self.bot, "edit_rich_message"):
                    try:
                        pure = isinstance(rm, str) and "<tg-button" in rm
                        await self.bot.edit_rich_message(
                            html=rm if isinstance(rm, str) else None,
                            rich_message=None if isinstance(rm, str) else rm,
                            inline_message_id=mid,
                            reply_markup=None if pure else kb,
                        )
                        return True
                    except Exception as e:
                        logger.warning(
                            "edit_rich_message failed, classic path: %s",
                            e,
                            exc_info=True,
                        )

                if mid:
                    pure = isinstance(rm, str) and "<tg-button" in rm
                    if pure:
                        # Try Bot API pack path before giving up
                        try:
                            from ..utils.rich_api import (
                                edit_rich_message as _erm,
                                _find_bot_token,
                                pack_inline_message_id,
                            )
                            token = _find_bot_token(getattr(self, "_client", None))
                            packed = pack_inline_message_id(mid)
                            if token and packed and isinstance(rm, str):
                                ok = await _erm(str(token), rm, inline_message_id=packed)
                                if ok:
                                    return True
                        except Exception as e:
                            logger.warning("pure rich bot-api fallback failed: %s", e)
                        logger.warning("pure rich edit failed; skip classic fallback mid=%r", type(mid).__name__)
                        return False

                    try:
                        body = text
                        if body is None and unit_id in self._units:
                            body = self._units[unit_id].get("text")
                        body = body or "·"
                        await self.bot.edit_message_text(
                            text=body,
                            inline_message_id=mid,
                            reply_markup=kb,
                            parse_mode="HTML",
                            disable_web_page_preview=disable_web_page_preview,
                        )
                        return True
                    except Exception:
                        logger.debug("classic inline edit failed", exc_info=True)
            except Exception:
                logger.debug("rich edit_unit failed, classic path", exc_info=True)



        if text is not None and not isinstance(text, str):
            logger.error(
                "Invalid type for `text`. Expected `str`, got `%s`", type(text)
            )
            return False

        if file and not mime_type:
            logger.error(
                "You must pass `mime_type` along with `file` field\n"
                "It may be either 'application/zip' or 'application/pdf'"
            )
            return False

        if isinstance(audio, str):
            audio = {"url": audio}

        if isinstance(text, str):
            text = self.sanitise_text(text)
            # Existing unit may already be a photo/gif form → caption limit 1024
            _unit_media = False
            if unit_id is not None and unit_id in self._units:
                u = self._units[unit_id]
                _unit_media = any(
                    u.get(k) for k in ("photo", "gif", "video", "file", "audio")
                )
            _has_media = bool(photo or file or video or audio or gif) or _unit_media
            text = self._clip_inline_text(text, has_media=_has_media)

        media_params = [
            photo is None,
            gif is None,
            file is None,
            video is None,
            audio is None,
        ]

        if media_params.count(False) > 1:
            logger.error("You passed two or more exclusive parameters simultaneously")
            return False

        pending_unit_update = {}

        if unit_id is not None and unit_id in self._units:
            unit = self._units[unit_id]

            pending_unit_update["buttons"] = reply_markup
            if text is not None:
                pending_unit_update["text"] = text

            if isinstance(force_me, bool):
                pending_unit_update["force_me"] = force_me

            if isinstance(disable_security, bool):
                pending_unit_update["disable_security"] = disable_security

            if isinstance(always_allow, list):
                pending_unit_update["always_allow"] = always_allow
        else:
            unit = {}

        def commit_unit_update():
            if unit_id is not None and unit_id in self._units:
                self._units[unit_id].update(pending_unit_update)

        if unit:
            chat_id = chat_id or unit.get("chat")
            message_id = message_id or unit.get("message_id")

        inline_message_id = (
            inline_message_id
            or unit.get("inline_message_id", False)
            or getattr(query, "inline_message_id", None)
        )

        if not chat_id and not message_id and not inline_message_id:
            logger.warning(
                "Attempted to edit message with no `inline_message_id`. "
                "Possible reasons:\n"
                "- Form was sent without buttons and due to "
                "the limits of Telegram API can't be edited\n"
                "- There is an in-userbot error, which you should report"
            )
            return False

        try:
            path = urlparse(photo).path
            ext = os.path.splitext(path)[1]
        except Exception:
            ext = None

        if photo is not None and ext in {".gif", ".mp4"}:
            gif = deepcopy(photo)
            photo = None

        media = next(
            (media for media in [photo, file, video, audio, gif] if media), None
        )
        if isinstance(media, dict):
            media = media["url"]

        if isinstance(media, bytes):
            media = io.BytesIO(media)
            media.name = "upload.mp4"

        if isinstance(media, io.BytesIO):
            media.name = getattr(media, "name", "upload.mp4")

        def _media_ok_for_inline(m) -> bool:
            """Telegram inline edit accepts only HTTP(S) URLs or already-uploaded file ids."""
            if m is None:
                return True
            if isinstance(m, (bytes, io.BytesIO)):
                return False
            if not isinstance(m, str):
                return False
            low = m.strip().lower()
            if low.startswith(("http://", "https://")):
                return True
            # local path / file:// — not valid for EditInlineBotMessage
            return False

        inline_media_unsupported = bool(
            media is not None and inline_message_id and not _media_ok_for_inline(media)
        )

        kind = (
            "file"
            if file
            else (
                "photo"
                if photo
                else "audio" if audio else "video" if video else "gif" if gif else None
            )
        )

        if media is None and text is None and reply_markup:
            try:
                await self._bot_client.edit_message(
                    inline_message_id or chat_id,
                    (unit.get("text") or "") if inline_message_id else message_id,
                    buttons=self.generate_markup(reply_markup),
                )
            except Exception:
                return False

            commit_unit_update()
            return True

        if media is None and text is None:
            # Nothing new to push (e.g. Close / pagination click with no payload):
            # re-apply the unit's stored text so the keyboard is refreshed, never error.
            stored = unit.get("text") if unit else None
            if isinstance(stored, str) and stored.strip():
                text = stored
            else:
                logger.debug(
                    "Edit skipped: no `text`, `media` or `reply_markup` (unit=%s)",
                    unit_id,
                )
                if query is not None:
                    with contextlib.suppress(Exception):
                        await query.answer()
                return False

        if media is None:
            try:
                await self._bot_client.edit_message(
                    inline_message_id or chat_id,
                    None if inline_message_id else message_id,
                    text,
                    parse_mode="HTML",
                    link_preview=not disable_web_page_preview,
                    buttons=self.generate_markup(
                        reply_markup
                        if isinstance(reply_markup, list)
                        else unit.get("buttons", [])
                    ),
                )
            except MessageNotModifiedError:
                commit_unit_update()
                return True
            except FloodWaitError as e:
                logger.info("Sleeping %ss on Telethon FloodWait...", e.seconds)
                await asyncio.sleep(e.seconds)
                return await self._edit_unit(**utils.get_kwargs())
            except RPCError as e:
                err_s = str(e)
                # Caption too long on media form → hard-clip and retry once
                if "CAPTION_TOO_LONG" in err_s or "MediaCaptionTooLong" in type(e).__name__:
                    try:
                        text2 = self._clip_inline_text(
                            text, has_media=True, hard_limit=900
                        )
                        await self._bot_client.edit_message(
                            inline_message_id or chat_id,
                            None if inline_message_id else message_id,
                            text2,
                            parse_mode="HTML",
                            link_preview=not disable_web_page_preview,
                            buttons=self.generate_markup(
                                reply_markup
                                if isinstance(reply_markup, list)
                                else unit.get("buttons", [])
                            ),
                        )
                        if text2 is not None:
                            pending_unit_update["text"] = text2
                        commit_unit_update()
                        return True
                    except Exception:
                        logger.debug("caption hard-clip retry failed", exc_info=True)
                if "document file was invalid" in err_s.lower() or "MEDIA_EMPTY" in err_s:
                    logger.debug(
                        "Inline edit media rejected (%s); fallback via chat_id + message_id",
                        e,
                    )
                else:
                    logger.debug(
                        "RPCError while editing inline message via inline_message_id: %s. "
                        "Attempting fallback via chat_id + message_id...",
                        e,
                    )
                if inline_message_id and chat_id and message_id:
                    with contextlib.suppress(Exception):
                        await self._bot_client.edit_message(
                            chat_id,
                            message_id,
                            text,
                            parse_mode="HTML",
                            link_preview=not disable_web_page_preview,
                            buttons=self.generate_markup(
                                reply_markup
                                if isinstance(reply_markup, list)
                                else unit.get("buttons", [])
                            ),
                        )
                        commit_unit_update()
                        return True
                if query:
                    with contextlib.suppress(Exception):
                        await query.answer()
                return False
            else:
                commit_unit_update()
                return True

        # Local files / non-URL media cannot be attached via EditInlineBotMessageRequest
        edit_file = None if inline_media_unsupported else media
        try:
            await self._bot_client.edit_message(
                inline_message_id or chat_id,
                None if inline_message_id else message_id,
                text,
                parse_mode="HTML",
                **(
                    {
                        "file": edit_file,
                        "force_document": kind == "file",
                    }
                    if edit_file is not None
                    else {}
                ),
                buttons=self.generate_markup(
                    reply_markup
                    if isinstance(reply_markup, list)
                    else unit.get("buttons", [])
                ),
            )
        except FloodWaitError as e:
            logger.info("Sleeping %ss on Telethon FloodWait...", e.seconds)
            await asyncio.sleep(e.seconds)
            return await self._edit_unit(**utils.get_kwargs())
        except (RPCError, MediaPrevInvalidError) as e:
            err = str(e)
            # Expected when media is invalid for inline — try chat_id+message_id
            if chat_id and message_id:
                logger.debug(
                    "Inline media edit failed (%s); fallback chat_id=%s msg_id=%s",
                    err,
                    chat_id,
                    message_id,
                )
                with contextlib.suppress(Exception):
                    await self._bot_client.edit_message(
                        chat_id,
                        message_id,
                        text,
                        parse_mode="HTML",
                        file=media,
                        force_document=kind == "file",
                        buttons=self.generate_markup(
                            reply_markup
                            if isinstance(reply_markup, list)
                            else unit.get("buttons", [])
                        ),
                    )
                    commit_unit_update()
                    return True
            with contextlib.suppress(Exception):
                if query:
                    await query.answer(
                        "I should have edited some message, but it is deleted :("
                    )
            return False
        else:
            commit_unit_update()
            return True

    async def _delete_unit_message(
        self: "InlineManager",
        call: typing.Any | None = None,
        unit_id: str | None = None,
        chat_id: int | None = None,
        message_id: int | None = None,
    ) -> bool:
        """Delete inline unit message via bot first, then user client."""
        if not unit_id and hasattr(call, "unit_id") and call.unit_id:
            unit_id = call.unit_id

        # Collect chat / msg from every known source
        if chat_id is None:
            chat_id = getattr(call, "chat_id", None)
        if message_id is None:
            message_id = getattr(call, "message_id", None)

        msg_obj = getattr(call, "message", None)
        if msg_obj is not None:
            if chat_id is None:
                chat_id = getattr(msg_obj, "chat_id", None) or getattr(
                    getattr(msg_obj, "chat", None), "id", None
                )
            if message_id is None:
                message_id = getattr(msg_obj, "message_id", None) or getattr(msg_obj, "id", None)

        unit = None
        if unit_id and isinstance(getattr(self, "_units", None), dict):
            unit = self._units.get(unit_id)
        if isinstance(unit, dict):
            if chat_id is None:
                chat_id = unit.get("chat")
            if message_id is None:
                message_id = unit.get("message_id")

        if chat_id is None or message_id is None:
            logger.debug("delete_unit: no chat/msg for unit %s", unit_id)
            return False

        try:
            chat_id = int(chat_id)
            message_id = int(message_id)
        except Exception:
            return False

        # Bot delete
        bot = getattr(self, "bot", None)
        if bot is not None:
            with contextlib.suppress(Exception):
                await bot.delete_message(chat_id, message_id)
                return True
            bot_client = getattr(self, "_bot_client", None) or getattr(bot, "client", None)
            if bot_client is not None:
                with contextlib.suppress(Exception):
                    await bot_client.delete_messages(chat_id, [message_id])
                    return True

        # User client
        with contextlib.suppress(Exception):
            await self._client.delete_messages(chat_id, [message_id])
            return True

        logger.debug("Failed to delete unit message %s", unit_id, exc_info=True)
        return False

    async def _unload_unit(self: "InlineManager", unit_id: str) -> bool:
        """Params `self`, `unit_id` are for internal use only, do not try to pass them"""
        try:
            if "on_unload" in self._units[unit_id] and callable(
                self._units[unit_id]["on_unload"]
            ):
                self._units[unit_id]["on_unload"]()

            if unit_id in self._units:
                del self._units[unit_id]
            else:
                return False
        except Exception:
            return False

        return True

    def build_pagination(
        self: "InlineManager",
        callback: typing.Callable[[int], typing.Awaitable[typing.Any]],
        total_pages: int,
        unit_id: str | None = None,
        current_page: int | None = None,
    ) -> list[list[dict[str, typing.Any]]]:
        # Based on https://github.com/pystorage/pykeyboard/blob/master/pykeyboard/inline_pagination_keyboard.py#L4
        if current_page is None:
            current_page = self._units[unit_id]["current_index"] + 1

        if total_pages <= 5:
            return [
                [
                    (
                        {"text": number, "args": (number - 1,), "callback": callback}
                        if number != current_page
                        else {
                            "text": f"· {number} ·",
                            "args": (number - 1,),
                            "callback": callback,
                        }
                    )
                    for number in range(1, total_pages + 1)
                ]
            ]

        if current_page <= 3:
            return [
                [
                    (
                        {
                            "text": f"· {number} ·",
                            "args": (number - 1,),
                            "callback": callback,
                        }
                        if number == current_page
                        else (
                            {
                                "text": f"{number} ›",
                                "args": (number - 1,),
                                "callback": callback,
                            }
                            if number == 4
                            else (
                                {
                                    "text": f"{total_pages} »",
                                    "args": (total_pages - 1,),
                                    "callback": callback,
                                }
                                if number == 5
                                else {
                                    "text": number,
                                    "args": (number - 1,),
                                    "callback": callback,
                                }
                            )
                        )
                    )
                    for number in range(1, 6)
                ]
            ]

        if current_page > total_pages - 3:
            return [
                [
                    {"text": "« 1", "args": (0,), "callback": callback},
                    {
                        "text": f"‹ {total_pages - 3}",
                        "args": (total_pages - 4,),
                        "callback": callback,
                    },
                ]
                + [
                    (
                        {
                            "text": f"· {number} ·",
                            "args": (number - 1,),
                            "callback": callback,
                        }
                        if number == current_page
                        else {
                            "text": number,
                            "args": (number - 1,),
                            "callback": callback,
                        }
                    )
                    for number in range(total_pages - 2, total_pages + 1)
                ]
            ]

        return [
            [
                {"text": "« 1", "args": (0,), "callback": callback},
                {
                    "text": f"‹ {current_page - 1}",
                    "args": (current_page - 2,),
                    "callback": callback,
                },
                {
                    "text": f"· {current_page} ·",
                    "args": (current_page - 1,),
                    "callback": callback,
                },
                {
                    "text": f"{current_page + 1} ›",
                    "args": (current_page,),
                    "callback": callback,
                },
                {
                    "text": f"{total_pages} »",
                    "args": (total_pages - 1,),
                    "callback": callback,
                },
            ]
        ]

    def _validate_markup(
        self: "InlineManager",
        buttons: HikkariReplyMarkup | None,
    ) -> list[list[dict[str, typing.Any]]]:
        if buttons is None:
            buttons = []

        if not isinstance(buttons, (list, tuple, dict)) and not (
            hasattr(buttons, "rows")
            or hasattr(buttons, "inline_keyboard")
            or hasattr(buttons, "button")
            or hasattr(buttons, "to_dict")
        ):
            logger.error(
                "Reply markup ommited because passed type is not valid (%s)",
                type(buttons),
            )
            return None

        buttons = self._normalize_markup(buttons)

        if not all(all(isinstance(button, dict) for button in row) for row in buttons):
            logger.error(
                "Reply markup ommited because passed invalid type for one of the"
                " buttons"
            )
            return None

        if not all(
            all(
                "url" in button
                or "callback" in button
                or "input" in button
                or "data" in button
                or "callback_data" in button
                or "action" in button
                or "copy" in button
                or "web_app" in button
                or "switch_inline_query_current_chat" in button
                or "switch_inline_query" in button
                for button in row
            )
            for row in buttons
        ):
            logger.error(
                "Invalid button specified. "
                "Button must contain one of the following fields:\n"
                "  - `url`\n"
                "  - `callback`\n"
                "  - `input`\n"
                "  - `data`\n"
                "  - `action`\n"
                "  - `copy`\n"
                "  - `web_app`\n"
                "  - `switch_inline_query_current_chat`\n"
                "  - `switch_inline_query`"
            )
            return None

        return buttons
