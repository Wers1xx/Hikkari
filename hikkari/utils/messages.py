from .emoji_prem import prem_btn_text

def _sanitize_markup_emojis(markup):
    """Button text must be plain unicode — premium HTML is for message body only."""
    if markup is None:
        return markup
    try:
        if isinstance(markup, dict):
            out = dict(markup)
            if isinstance(out.get("text"), str):
                out["text"] = prem_btn_text(out["text"])
            for k, v in list(out.items()):
                if isinstance(v, (dict, list)):
                    out[k] = _sanitize_markup_emojis(v)
            return out
        if isinstance(markup, list):
            return [_sanitize_markup_emojis(x) for x in markup]
    except Exception:
        return markup
    return markup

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

import contextlib
import io
import json
import logging
import re
import typing

import grapheme
import hikkaritl
from hikkaritl.errors.rpcerrorlist import UserRestrictedError, ChatWriteForbiddenError, PeerFloodError
from hikkaritl.tl.types import (
    Channel,
    Chat,
    InputDocument,
    Message,
    MessageMediaPhoto,
    MessageMediaDocument,
    MessageMediaWebPage,
)

from .other import _copy_tl
from .entity import get_chat_id, FormattingEntity

from ..inline.types import BotInlineCall, InlineCall, InlineMessage
from ..types import HikkariReplyMarkup, ListLike

emoji_pattern = re.compile(
    "["
    "\U0001f600-\U0001f64f"  # emoticons
    "\U0001f300-\U0001f5ff"  # symbols & pictographs
    "\U0001f680-\U0001f6ff"  # transport & map symbols
    "\U0001f1e0-\U0001f1ff"  # flags (iOS)
    "]+",
    flags=re.UNICODE,
)

parser = hikkaritl.utils.sanitize_parse_mode("html")
logger = logging.getLogger(__name__)
try:
    from .rich import apply_rich, is_rich_enabled, can_use_rich, to_rich_html, STAR as RICH_STAR
except Exception:  # pragma: no cover
    def apply_rich(t, db=None):
        return t
    def is_rich_enabled(db=None):
        return False
    def can_use_rich(client=None, db=None):
        return False
    def to_rich_html(t, db=None):
        return t
    RICH_STAR = '<emoji document_id=5283176512747507510>✨</emoji>'


def get_topic(message: Message) -> int | None:
    """
    Get topic id of message
    :param message: Message to get topic of
    :return: int or None if not present
    """
    return (
        (getattr(message.reply_to, "reply_to_top_id", None) or getattr(message.reply_to, "reply_to_msg_id", None))
        if (
            isinstance(message, Message)
            and message.reply_to
            and getattr(message.reply_to, "forum_topic", False)
        )
        else (
            message.form["top_msg_id"]
            if isinstance(message, (InlineCall, InlineMessage))
            else None
        )
    )


def mime_type(message: Message) -> str:
    """
    Get mime type of document in message
    :param message: Message with document
    :return: Mime type or empty string if not present
    """
    return (
        ""
        if not isinstance(message, Message) or not getattr(message, "media", False)
        else getattr(getattr(message, "media", False), "mime_type", False) or ""
    )


async def get_message_link(
    message: Message,
    chat: Chat | Channel | None = None,
) -> str:
    """
    Get link to message
    :param message: Message to get link of
    :param chat: Chat, where message was sent
    :return: Link to message
    """
    if message.is_private:
        return (
            f"tg://openmessage?user_id={get_chat_id(message)}&message_id={message.id}"
        )

    if not chat and not (chat := message.chat):
        chat = await message.get_chat()

    topic_affix = (
        f"?topic={message.reply_to.reply_to_msg_id}"
        if getattr(message.reply_to, "forum_topic", False)
        else ""
    )

    return (
        f"https://t.me/{chat.username}/{message.id}{topic_affix}"
        if getattr(chat, "username", False)
        else f"https://t.me/c/{chat.id}/{message.id}{topic_affix}"
    )


def smart_split(
    text: str,
    entities: list[FormattingEntity],
    length: int = 4096,
    split_on: ListLike = ("\n", " "),
    min_length: int = 1,
) -> typing.Iterator[str]:
    """
    Split the message into smaller messages.
    A grapheme will never be broken. Entities will be displaced to match the right location. No inputs will be mutated.
    The end of each message except the last one is stripped of characters from [split_on]
    :param text: the plain text input
    :param entities: the entities
    :param length: the maximum length of a single message
    :param split_on: characters (or strings) which are preferred for a message break
    :param min_length: ignore any matches on [split_on] strings before this number of characters into each message
    :return: iterator, which returns strings

    :example:
        >>> utils.smart_split(
            *hikkaritl.extensions.html.parse(
                "<b>Hello, world!</b>"
            )
        )
        <<< ["<b>Hello, world!</b>"]
    """

    # Authored by @bsolute

    encoded = text.encode("utf-16le")
    pending_entities = entities
    text_offset = 0
    bytes_offset = 0
    text_length = len(text)
    bytes_length = len(encoded)

    while text_offset < text_length:
        if bytes_offset + length * 2 >= bytes_length:
            yield parser.unparse(
                text[text_offset:],
                list(sorted(pending_entities, key=lambda x: (x.offset, -x.length))),
            )
            break

        codepoint_count = len(
            encoded[bytes_offset : bytes_offset + length * 2].decode(
                "utf-16le",
                errors="ignore",
            )
        )

        for search in split_on:
            search_index = text.rfind(
                search,
                text_offset + min_length,
                text_offset + codepoint_count,
            )
            if search_index != -1:
                break
        else:
            search_index = text_offset + codepoint_count

        split_index = grapheme.safe_split_index(text, search_index)

        split_offset_utf16 = (
            len(text[text_offset:split_index].encode("utf-16le"))
        ) // 2
        exclude = 0

        while (
            split_index + exclude < text_length
            and text[split_index + exclude] in split_on
        ):
            exclude += 1

        current_entities = []
        entities = pending_entities.copy()
        pending_entities = []

        for entity in entities:
            match True:
                case _ if (
                    entity.offset < split_offset_utf16
                    and entity.offset + entity.length > split_offset_utf16 + exclude
                ):
                    current_entities.append(
                        _copy_tl(
                            entity,
                            length=split_offset_utf16 - entity.offset,
                        )
                    )
                    pending_entities.append(
                        _copy_tl(
                            entity,
                            offset=0,
                            length=entity.offset
                            + entity.length
                            - split_offset_utf16
                            - exclude,
                        )
                    )
                case _ if (
                    entity.offset < split_offset_utf16 < entity.offset + entity.length
                ):
                    current_entities.append(
                        _copy_tl(
                            entity,
                            length=split_offset_utf16 - entity.offset,
                        )
                    )
                case _ if entity.offset < split_offset_utf16:
                    current_entities.append(entity)
                case _ if (
                    entity.offset + entity.length
                    > split_offset_utf16 + exclude
                    > entity.offset
                ):
                    pending_entities.append(
                        _copy_tl(
                            entity,
                            offset=0,
                            length=entity.offset
                            + entity.length
                            - split_offset_utf16
                            - exclude,
                        )
                    )
                case _ if entity.offset + entity.length > split_offset_utf16 + exclude:
                    pending_entities.append(
                        _copy_tl(
                            entity,
                            offset=entity.offset - split_offset_utf16 - exclude,
                        )
                    )

        current_text = text[text_offset:split_index]
        yield parser.unparse(
            current_text,
            list(sorted(current_entities, key=lambda x: (x.offset, -x.length))),
        )

        text_offset = split_index + exclude
        bytes_offset += len(current_text.encode("utf-16le"))


def array_sum(array: list[list[typing.Any]], /) -> list[typing.Any]:
    """
    Performs basic sum operation on array
    :param array: Array to sum
    :return: Sum of array
    """
    result = []
    for item in array:
        result += item

    return result



async def _answer_restricted_fallback(message: Message, response: str, **kwargs):
    """If edit/reply fails due to account limits, notify owner via bot/owner id (not Saved Messages)."""
    client = message.client
    try:
        # Prefer bot PM / owner id — never Saved Messages "me" alias spam
        peer = getattr(client, "tg_id", None)
        bot = getattr(getattr(client, "inline", None), "bot", None)
        kw = {k: v for k, v in kwargs.items() if k in ("parse_mode", "link_preview", "file")}
        if bot is not None and peer:
            return await bot.send_message(int(peer), response, **kw)
        if peer:
            return await client.send_message(int(peer), response, **kw)
        return await client.send_message(int(peer or 0), response, **kw)
    except Exception:
        logger.exception("answer fallback to Saved Messages failed")
        return None



_RICH_TAG_HINT = re.compile(
    r"<(?:table|details|h[1-6]|tg-button-row|rich)\b",
    re.I,
)


def looks_like_rich_html(text: str) -> bool:
    """True if text already contains native Rich Message HTML tags."""
    if not text or not isinstance(text, str):
        return False
    return bool(_RICH_TAG_HINT.search(text))




async def _send_rich_message(
    message: Message,
    html,
    *,
    reply_to: int | None = None,
    reply_markup=None,
    silent: bool | None = None,
):
    import logging
    _log = logging.getLogger(__name__)
    try:
        return await message.client.send_rich_message(
            message.peer_id,
            html,
            reply_to=reply_to,
            buttons=reply_markup if reply_markup not in (None, [], [[]]) else None,
            silent=silent,
        )
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
        if "RICH_MESSAGE_UNSUPPORTED" in err or "RICH_MESSAGE" in err:
            # Premium gone / chat cannot receive native rich — silent fallback
            me = getattr(message.client, "hikkari_me", None)
            if me is not None:
                try:
                    me.premium = False
                except Exception:
                    pass
            _log.debug("rich unsupported, fallback: %s", err)
            return None
        _log.debug("send_rich_message failed: %s", err)
        return None


async def _edit_rich_message(
    message: Message,
    html,
    *,
    reply_markup=None,
):
    return await message.client.edit_rich_message(
        message.peer_id,
        message,
        html,
        buttons=reply_markup,
    )


async def _edit_inline_rich_message(message, rich_message: str, reply_markup=None):
    unit = getattr(message, "form", None) or {}
    caller = unit.get("caller") or unit.get("chat") or getattr(message, "chat_id", None)
    if caller is not None and hasattr(message, "inline_manager"):
        with contextlib.suppress(Exception):
            await message.delete()
        return await message.inline_manager.form(
            "",
            caller,
            reply_markup=reply_markup or [],
            rich_message=rich_message,
            reply_to=unit.get("top_msg_id"),
            silent=True,
            ttl=600,
        )
    rich_markup = (
        message.inline_manager.generate_markup(reply_markup)
        if reply_markup is not None
        else None
    )
    if isinstance(message, (InlineMessage, InlineCall)):
        await message.inline_manager.bot.edit_rich_message(
            html=rich_message if isinstance(rich_message, str) else None,
            rich_message=None if isinstance(rich_message, str) else rich_message,
            inline_message_id=message.inline_message_id,
            reply_markup=rich_markup,
        )
    else:
        await message.inline_manager.bot.edit_rich_message(
            html=rich_message if isinstance(rich_message, str) else None,
            chat_id=message.chat_id,
            message_id=message.message_id,
            reply_markup=rich_markup,
        )
    return message


async def answer_with_media_fallback(message, *args, **kwargs):
    """Heroku-compatible: try answer (incl. rich_message), strip images on media errors."""
    try:
        return await answer(message, *args, **kwargs)
    except Exception as error:
        name = type(error).__name__
        msg = getattr(error, "message", None) or str(error)
        if name not in {"WebpageMediaEmptyError", "RPCError"} and "RICH_MESSAGE" not in str(msg):
            # also catch generic if message mentions external media
            if "EXTERNAL_MEDIA" not in str(msg) and "PHOTO_NO_MEDIA" not in str(msg):
                raise
        rich_message = kwargs.get("rich_message")
        if rich_message and isinstance(rich_message, str):
            without = re.sub(
                r"<img\b(?:[^>\"']|\"[^\"]*\"|'[^']*')*>",
                "",
                rich_message,
                flags=re.IGNORECASE,
            )
            without = re.sub(r"<figure>.*?</figure>", "", without, flags=re.I | re.S)
            if without == rich_message:
                raise
            kwargs["rich_message"] = without
        elif not kwargs.get("file"):
            raise
        kwargs.pop("file", None)
        kwargs.pop("invert_media", None)
        kwargs["link_preview"] = False
        return await answer(message, *args, **kwargs)



async def answer_rich(
    message,
    html: str,
    *,
    title: str = "Hikkari",
    description: str = "Rich message",
    reply_markup=None,
    thumbnail_url: str | None = None,
    silent: bool = True,
    pages: list | None = None,
    page: int = 0,
    force: bool = False,
):
    """
    Send a native Telegram Rich Message (via @inline bot).

    Public API for **external** and built-in modules.

    :param message: Command message (or chat id)
    :param html: Official Rich HTML — <h2>, <table>, <details>, <p>, <tg-emoji>, …
    :param title: Inline result title
    :param description: Inline result description
    :param reply_markup: Optional inline buttons (same format as form)
    :param thumbnail_url: Optional banner URL
    :param silent: Do not show «Opening rich…»
    :param force: Send even if rich_mode is off (still needs Premium + inline bot)
    :returns: Message / True on success, False on failure (caller may fall back)

    Example (external module)::

        from .. import loader, utils

        class MyMod(loader.Module):
            async def demo_cmd(self, message):
                html = (
                    "<h2>Hello</h2>"
                    + utils.html_table([("Status", "OK"), ("Ping", "12ms")])
                )
                ok = await utils.answer_rich(message, html, title="Demo")
                if not ok:
                    await utils.answer(message, "Hello — plain fallback")
    """
    if not isinstance(html, str) or not html.strip():
        return False

    client = getattr(message, "client", None)
    if client is None and hasattr(message, "_client"):
        client = message._client
    if client is None:
        return False

    db = getattr(client, "hikkari_db", None) or getattr(
        getattr(client, "loader", None), "_db", None
    )

    if not force:
        try:
            if not can_use_rich(client, db):
                return False
        except Exception:
            return False

    inline = getattr(getattr(client, "loader", None), "inline", None)
    if inline is None:
        return False

    # Prefer via @bot path
    try:
        if not getattr(inline, "init_complete", False):
            with contextlib.suppress(Exception):
                await inline.register_manager(ignore_token_checks=True)
        # Heroku 2.2-style: native MTProto Rich when Premium + no need for inline unit
        try:
            me = getattr(client, "hikkari_me", None) or getattr(client, "heroku_me", None)
            premium = bool(getattr(me, "premium", False))
            if premium and not pages and hasattr(client, "send_rich_message"):
                chat = utils.get_chat_id(message) if not getattr(message, "out", False) else message.peer_id
                sent = await client.send_rich_message(
                    chat,
                    html,
                    reply_to=getattr(message, "id", None) if not getattr(message, "out", False) else None,
                    silent=silent,
                )
                if sent:
                    return sent
        except Exception:
            pass  # fall through to via@ / Bot API rich

        m = await inline.rich(

            message,
            html,
            title=title[:64],
            description=(description or "")[:120],
            silent=silent,
            reply_markup=reply_markup,
            thumbnail_url=thumbnail_url,
            pages=pages,
            page=page,
        )
        if m:
            return m
    except Exception:
        pass

    # Bot API fallback
    try:
        from .rich_api import try_send_rich, to_rich_compatible

        chat = get_chat_id(message) if not isinstance(message, int) else message
        ok = await try_send_rich(client, chat, to_rich_compatible(html) if html else html)
        if ok:
            if hasattr(message, "out") and message.out:
                with contextlib.suppress(Exception):
                    await message.delete()
            return True
    except Exception:
        pass
    return False


async def answer(
    message: Message | InlineCall | InlineMessage,
    response: str = "",
    *,
    reply_markup: HikkariReplyMarkup | None = None,
    rich_message: str | None = None,
    rich: bool = False,
    **kwargs,
) -> InlineCall | InlineMessage | Message:
    """
    Use this to give the response to a command
    :param message: Message to answer to. Can be a tl message or hikkari inline object
    :param response: Response to send
    :param reply_markup: Reply markup to send. If specified, inline form will be used
    :return: Message or inline object

    :example:
        >>> await utils.answer(message, "Hello world!")
        >>> await utils.answer(
            message,
            "https://some-url.com/photo.jpg",
            caption="Hello, this is your photo!",
            asfile=True,
        )
        >>> await utils.answer(
            message,
            "Hello world!",
            reply_markup={"text": "Hello!", "data": "world"},
            silent=True,
            disable_security=True,
        )
    """
    # Compatibility with FTG\GeekTG

    if isinstance(message, list) and message:
        message = message[0]

    # Telethon-style `buttons=` / Button.inline objects (Hikka/Heroku/GeekTG modules)
    if reply_markup is None and kwargs.get("buttons") is not None:
        reply_markup = kwargs.pop("buttons")
    else:
        kwargs.pop("buttons", None)
    if reply_markup is not None and not isinstance(reply_markup, (list, dict)):
        try:
            reply_markup = message.client.loader.inline._normalize_markup(reply_markup)
        except Exception:
            logger.debug("reply_markup normalize failed", exc_info=True)
    elif isinstance(reply_markup, list) and reply_markup and any(
        not isinstance(b, dict)
        for row in reply_markup
        for b in (row if isinstance(row, (list, tuple)) else [row])
    ):
        try:
            reply_markup = message.client.loader.inline._normalize_markup(reply_markup)
        except Exception:
            logger.debug("reply_markup normalize failed", exc_info=True)

    # Non-Premium: never leave custom-emoji tags in classic HTML (they show empty/broken)
    try:
        _me = getattr(getattr(message, "client", None), "hikkari_me", None)
        _prem = bool(getattr(_me, "premium", False))
        if not _prem and isinstance(response, str) and (
            "<tg-emoji" in response or "<emoji" in response
        ):
            from .emoji_prem import strip_prem_emoji_html
            response = strip_prem_emoji_html(response)
        if not _prem and isinstance(rich_message, str) and rich_message:
            from .emoji_prem import strip_prem_emoji_html
            rich_message = strip_prem_emoji_html(rich_message)
    except Exception:
        pass

    if rich and rich_message is None:
        if not isinstance(response, str):
            raise TypeError("response must be a string when rich=True")
        rich_message = response

    # --- Heroku 2.2 native Rich path ---
    if rich_message is not None:
        if isinstance(
            message,
            (InlineMessage, InlineCall, BotInlineCall),
        ):
            return await _edit_inline_rich_message(
                message,
                rich_message,
                reply_markup=reply_markup,
            )

        # Buttons / non-premium → via@ form with rich_message (working callbacks)
        me = getattr(getattr(message, "client", None), "hikkari_me", None)
        premium = bool(getattr(me, "premium", False))
        _has_btns = bool(reply_markup) and reply_markup not in ([], [[]])
        if _has_btns or not premium:
            inline = message.client.loader.inline
            form_kwargs = {
                key: kwargs[key]
                for key in (
                    "force_me",
                    "always_allow",
                    "manual_security",
                    "disable_security",
                    "on_unload",
                )
                if key in kwargs
            }
            return await inline.form(
                text=response or "✨",
                message=message if getattr(message, "out", False) else get_chat_id(message),
                rich_message=rich_message,
                reply_markup=inline._normalize_markup(reply_markup)
                if reply_markup
                else [],
                reply_to=kwargs.get("reply_to")
                or getattr(message, "reply_to_msg_id", None)
                or get_topic(message),
                silent=kwargs.get("silent", True),
                ttl=kwargs.get("ttl", 600),
                **form_kwargs,
            )

        edit = (
            getattr(message, "out", False)
            and not getattr(message, "via_bot_id", None)
            and not getattr(message, "fwd_from", None)
        )
        if edit:
            try:
                return await _edit_rich_message(
                    message, rich_message, reply_markup=reply_markup
                )
            except Exception:
                pass
        sent = await _send_rich_message(
            message,
            rich_message,
            reply_to=kwargs.pop("reply_to", None)
            or getattr(message, "reply_to_msg_id", None)
            or get_topic(message),
            reply_markup=reply_markup,
            silent=kwargs.pop("silent", None),
        )
        if sent is not None:
            return sent
        # native rich unsupported (e.g. no Premium) — continue classic path
        rich_message = None

    if reply_markup is not None:
        if not isinstance(reply_markup, (list, dict)):
            raise ValueError("reply_markup must be a list or dict")

        if reply_markup:
            kwargs.pop("message", None)
            if isinstance(message, (InlineMessage, InlineCall, BotInlineCall)):
                await message.edit(response, reply_markup, **kwargs)
                return

            reply_markup = message.client.loader.inline._normalize_markup(reply_markup)
            kwargs.setdefault("silent", True)
            form_kw = dict(kwargs)
            # Heroku 2.2: if response is Rich HTML, send as native rich form with buttons
            if looks_like_rich_html(response) or form_kw.pop("rich", False):
                form_kw["rich_message"] = response
                form_kw.setdefault("silent", True)
            result = await message.client.loader.inline.form(
                response if not form_kw.get("rich_message") else "✨",
                message=message if message.out else get_chat_id(message),
                reply_markup=_sanitize_markup_emojis(reply_markup),
                **form_kw,
            )
            return result

    # External + built-in: optional native Rich Message (via @inline bot)
    #   await utils.answer(message, html, rich=True)
    #   await utils.answer_rich(message, html)
    skip_rich = bool(kwargs.pop("skip_rich", False))
    want_rich = bool(kwargs.pop("rich", False))
    if (
        not skip_rich
        and isinstance(response, str)
        and (
            want_rich
            or looks_like_rich_html(response)
        )
    ):
        try:
            client = getattr(message, "client", None)
            db = getattr(client, "hikkari_db", None) if client else None
            if client and can_use_rich(client, db):
                title = kwargs.pop("rich_title", None) or "Hikkari"
                desc = kwargs.pop("rich_description", None) or "Rich message"
                thumb = kwargs.pop("thumbnail_url", None)
                pages = kwargs.pop("rich_pages", None)
                m = await answer_rich(
                    message,
                    response,
                    title=str(title)[:64],
                    description=str(desc)[:120],
                    reply_markup=None,  # reply_markup already handled above
                    thumbnail_url=thumb,
                    silent=True,
                    pages=pages,
                )
                if m:
                    return m
        except Exception:
            pass  # fall through to classic answer

    if isinstance(message, (InlineMessage, InlineCall, BotInlineCall)):
        await message.edit(response)
        return message

    kwargs.setdefault("link_preview", False)

    edit = message.out and not message.via_bot_id and not message.fwd_from
    match True:
        case _ if not edit:
            kwargs.setdefault(
                "reply_to",
                getattr(message, "reply_to_msg_id", None),
            )
        case _ if "reply_to" in kwargs:
            kwargs.pop("reply_to")

    parse_mode = hikkaritl.utils.sanitize_parse_mode(
        kwargs.pop(
            "parse_mode",
            message.client.parse_mode,
        )
    )

    if isinstance(response, str) and not kwargs.pop("asfile", False):
        # Rich mode transform for built-in/module texts
        try:
            db = getattr(message.client, "hikkari_db", None) or getattr(
                getattr(message.client, "loader", None), "_db", None
            )
            response = apply_rich(response, db)
        except Exception:
            pass
        text, entities = parse_mode.parse(response)

        if len(text) >= 4096 and not hasattr(message, "hikkari_grepped"):
            try:
                if not message.client.loader.inline.init_complete:
                    raise

                strings = list(smart_split(text, entities, 4096))

                if len(strings) > 10:
                    raise

                list_kwargs = {}
                # Keep banner on paginated help/cfg: pass photo URL if available
                _file = kwargs.get("file")
                if isinstance(_file, str) and (
                    _file.startswith("http://") or _file.startswith("https://")
                ):
                    list_kwargs["photo"] = _file
                elif isinstance(kwargs.get("photo"), str):
                    list_kwargs["photo"] = kwargs["photo"]
                list_ = await message.client.loader.inline.list(
                    message=message,
                    strings=strings,
                    **list_kwargs,
                )

                if not list_:
                    raise

                return list_
            except Exception:
                file = io.BytesIO(text.encode("utf-8"))
                file.name = "command_result.txt"

                result = await message.client.send_file(
                    message.peer_id,
                    file,
                    caption=message.client.loader.lookup("translations").strings(
                        "too_long"
                    ),
                    reply_to=kwargs.get("reply_to") or get_topic(message),
                )

                if message.out:
                    await message.delete()

                return result
        file = kwargs.pop("file", None)
        invert_media = kwargs.pop("invert_media", False)
        kwargs.pop("photo", None)  # not a Telethon edit_message kwarg

        # InputDocument / audio_ref → never edit (slow/fail), always send_file once
        _fn = type(file).__name__ if file is not None else ""
        if _fn in ("InputDocument", "Document", "InputMediaDocument"):
            edit = False
            invert_media = False

        # Never pass garbage / non-media strings as file=
        if isinstance(file, str):
            bad = (
                "Transferring value" in file
                or "will be deleted automatically" in file
                or (not file.startswith(("http://", "https://"))
                    and not __import__("pathlib").Path(file).is_file()
                    and not file.startswith("InputMedia"))
            )
            # InputMedia* objects are not str; TL types are objects
            if bad and "InputMedia" not in type(file).__name__:
                logger.warning("answer: ignoring invalid file=%r", file[:80])
                file = None
                invert_media = False

        if file is not None and invert_media:
            # <emoji document_id=5283176512747507510>✨</emoji> bootstrap → edit(text+file, invert). On any failure restore full text+media.
            reply_to = kwargs.pop("reply_to", None)
            extra = {k: v for k, v in kwargs.items() if k != "reply_to"}
            result = None
            try:
                if edit:
                    with contextlib.suppress(Exception):
                        await message.edit("<emoji document_id=5283176512747507510>✨</emoji>", link_preview=False)
                    try:
                        result = await message.edit(
                            text,
                            file=file,
                            parse_mode=lambda t: (t, entities),
                            invert_media=True,
                            **extra,
                        )
                    except Exception as e:
                        logger.debug("invert edit with file failed: %s", e)
                        try:
                            result = await message.edit(
                                text,
                                parse_mode=lambda t: (t, entities),
                                link_preview=False,
                            )
                        except Exception:
                            result = await message.respond(
                                text,
                                parse_mode=lambda t: (t, entities),
                                link_preview=False,
                            )
                else:
                    sent = await message.respond(
                        "<emoji document_id=5283176512747507510>✨</emoji>",
                        reply_to=reply_to,
                        link_preview=False,
                    )
                    try:
                        result = await sent.edit(
                            text,
                            file=file,
                            parse_mode=lambda t: (t, entities),
                            invert_media=True,
                            **extra,
                        )
                    except Exception:
                        logger.debug("invert edit failed, resend file", exc_info=True)
                        with contextlib.suppress(Exception):
                            await sent.delete()
                        result = await message.client.send_file(
                            message.peer_id,
                            file,
                            caption=text,
                            parse_mode=lambda t: (t, entities),
                            reply_to=reply_to,
                            invert_media=True,
                            **extra,
                        )
                    if message.out:
                        with contextlib.suppress(Exception):
                            await message.delete()
            except Exception:
                logger.debug("invert path failed, plain file fallback", exc_info=True)
                try:
                    if edit:
                        result = await message.edit(
                            text,
                            file=file,
                            parse_mode=lambda t: (t, entities),
                            **extra,
                        )
                    else:
                        result = await message.client.send_file(
                            message.peer_id,
                            file,
                            caption=text,
                            parse_mode=lambda t: (t, entities),
                            reply_to=reply_to,
                            **extra,
                        )
                        if message.out:
                            with contextlib.suppress(Exception):
                                await message.delete()
                except Exception:
                    if edit:
                        result = await message.edit(
                            text, parse_mode=lambda t: (t, entities), **extra
                        )
                    else:
                        result = await message.respond(
                            text,
                            parse_mode=lambda t: (t, entities),
                            reply_to=reply_to,
                            **extra,
                        )
        elif file is not None:
            def _media_path_size(f):
                try:
                    from pathlib import Path as _P
                    if isinstance(f, (str, _P)):
                        p = _P(f)
                        if p.is_file():
                            return p.stat().st_size, str(p)
                except Exception:
                    pass
                return 0, None

            size, path = _media_path_size(file)
            # Large local video/media: Telegram edit often fails (FilePartsInvalid)
            # Prefer full send_file with streaming; skip broken InputMediaWebPage for big files
            large = size > 15 * 1024 * 1024  # ~15MB+
            send_kw = dict(kwargs)
            # Prefer streaming for video-like files
            if path and path.lower().endswith((".mp4", ".mov", ".webm", ".mkv", ".avi")):
                send_kw.setdefault("supports_streaming", True)
            if large:
                send_kw.pop("link_preview", None)

            if edit and not large:
                try:
                    result = await message.edit(
                        text,
                        file=file,
                        parse_mode=lambda t: (t, entities),
                        **kwargs,
                    )
                except Exception as e:
                    logger.debug("edit with file failed (%s), resend", e)
                    try:
                        reply_to = getattr(message, "reply_to_msg_id", None) or get_topic(message)
                        result = await message.client.send_file(
                            message.peer_id,
                            file,
                            caption=text,
                            parse_mode=lambda t: (t, entities),
                            reply_to=reply_to,
                            **send_kw,
                        )
                        if message.out:
                            with contextlib.suppress(Exception):
                                await message.delete()
                    except Exception as e2:
                        logger.debug("resend with file failed (%s), text only", e2)
                        result = await message.edit(
                            text,
                            parse_mode=lambda t: (t, entities),
                            link_preview=False,
                        )
            else:
                # New message OR large media (always fresh upload)
                try:
                    reply_to = (
                        None
                        if edit
                        else (getattr(message, "reply_to_msg_id", None) or get_topic(message))
                    )
                    result = await message.client.send_file(
                        message.peer_id,
                        file if not path else path,
                        caption=text,
                        parse_mode=lambda t: (t, entities),
                        reply_to=reply_to,
                        **send_kw,
                    )
                    # Always remove original command when we sent a new media message
                    if message.out:
                        with contextlib.suppress(Exception):
                            await message.delete()
                except Exception as e:
                    logger.debug("send_file media failed (%s)", e)
                    # last: text only
                    if edit:
                        result = await message.edit(
                            text,
                            parse_mode=lambda t: (t, entities),
                            link_preview=False,
                        )
                    else:
                        result = await message.respond(
                            text,
                            parse_mode=lambda t: (t, entities),
                            link_preview=False,
                        )

        elif edit:
            result = await message.edit(
                text,
                parse_mode=lambda t: (t, entities),
                **kwargs,
            )
        else:
            result = await message.respond(
                text,
                parse_mode=lambda t: (t, entities),
                **kwargs,
            )
    elif isinstance(response, Message):
        if message.media is None and (
            response.media is None
            or isinstance(
                response.media,
                (MessageMediaWebPage, MessageMediaPhoto, MessageMediaDocument),
            )
        ):
            result = await message.edit(
                response.message,
                file=response.media,
                parse_mode=lambda t: (t, response.entities or []),
                link_preview=isinstance(response.media, MessageMediaWebPage),
            )
        else:
            result = await message.respond(response, **kwargs)
    else:
        if isinstance(response, bytes):
            response = io.BytesIO(response)
        elif isinstance(response, str):
            response = io.BytesIO(response.encode("utf-8"))

        if name := kwargs.pop("filename", None):
            response.name = name

        if message.media is not None and edit:
            result = await message.edit(file=response, **kwargs)
        else:
            kwargs.setdefault(
                "reply_to",
                getattr(message, "reply_to_msg_id", get_topic(message)),
            )
            result = await message.client.send_file(message.peer_id, response, **kwargs)
            if message.out:
                await message.delete()

    return result


async def answer_file(
    message: Message | InlineCall | InlineMessage,
    file: str | bytes | io.IOBase | InputDocument,
    caption: str | None = None,
    **kwargs,
):
    """
    Use this to answer a message with a document
    :param message: Message to answer
    :param file: File to send - url, path or bytes
    :param caption: Caption to send
    :param kwargs: Extra kwargs to pass to `send_file`
    :return: Sent message

    :example:
        >>> await utils.answer_file(message, "test.txt")
        >>> await utils.answer_file(
            message,
            "https://mods.hikariatama.ru/badges/artai.jpg",
            "This is the cool module, check it out!",
        )
    """
    if isinstance(message, (InlineCall, InlineMessage)):
        message = message.form["caller"]

    if topic := get_topic(message):
        kwargs.setdefault("reply_to", topic)

    try:
        response = await message.client.send_file(
            message.peer_id,
            file,
            caption=caption,
            **kwargs,
        )
    except Exception:
        if caption:
            logger.warning(
                "Failed to send file, sending plain text instead", exc_info=True
            )
            return await answer(message, caption, **kwargs)

        raise

    with contextlib.suppress(Exception):
        await message.delete()

    return response


def censor(
    obj: typing.Any,
    to_censor: typing.Iterable[str] | None = None,
    replace_with: str = "redacted_{count}_chars",
):
    """
    May modify the original object, but don't rely on it
    :param obj: Object to censor, preferrably telethon
    :param to_censor: Iterable of strings to censor
    :param replace_with: String to replace with, {count} will be replaced with the number of characters
    :return: Censored object
    """
    if to_censor is None:
        to_censor = ["phone"]

    for k, v in vars(obj).items():
        if k in to_censor:
            setattr(obj, k, replace_with.format(count=len(v)))
        elif k[0] != "_" and hasattr(v, "__dict__"):
            setattr(obj, k, censor(v, to_censor, replace_with))

    return obj


def is_serializable(x: typing.Any, /) -> bool:
    """
    Checks if object is JSON-serializable
    :param x: Object to check
    :return: True if object is JSON-serializable, False otherwise
    """
    try:
        json.dumps(x)
        return True
    except Exception:
        return False


def extract_urls(text: str) -> list[str]:
    """
    Extract all URLs from text
    :param text: Text to extract URLs from
    :return: List of URLs
    """
    url_regex = re.compile(r"https?://[^\s]+")
    return url_regex.findall(text)


def has_media(message: Message) -> bool:
    """
    Check if message contains media
    :param message: Message to check
    :return: True if message has media, False otherwise
    """
    return isinstance(
        message.media, (MessageMediaPhoto, MessageMediaDocument, MessageMediaWebPage)
    )
