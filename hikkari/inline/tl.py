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

import io
import typing

from hikkaritl import Button
from hikkaritl import utils as tl_utils
from hikkaritl.tl import types
from hikkaritl.tl.functions.messages import (
    EditInlineBotMessageRequest,
    SetInlineBotResultsRequest,
)
from hikkaritl.tl.types import DocumentAttributeAudio
from hikkaritl.tl import TLObject


class TelethonBot:
    def __init__(self, client):
        self.client = client

    async def __call__(self, value):
        if isinstance(value, TLObject):
            return await self.client(value)
        if hasattr(value, "__await__"):
            return await value
        return value

    def __getattr__(self, item: str):
        return getattr(self.client, item)

    @staticmethod
    def _normalise_file(file):
        if isinstance(file, bytes):
            media = io.BytesIO(file)
            media.name = "file"
            return media

        if hasattr(file, "data"):
            media = io.BytesIO(file.data)
            media.name = getattr(file, "filename", "file")
            return media

        if hasattr(file, "seek"):
            try:
                file.seek(0)
            except Exception:
                pass

        return file

    @staticmethod

    @staticmethod
    async def _coerce_reply_target(value):
        """Normalize reply_to / message_thread_id: await coroutines, int ids only."""
        import inspect
        if value is None or value is False:
            return None
        if inspect.isawaitable(value):
            try:
                value = await value
            except Exception:
                return None
        if value is None or value is False:
            return None
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            return value if value != 0 else None
        mid = getattr(value, "id", None) or getattr(value, "message_id", None)
        if isinstance(mid, int) and mid != 0:
            return mid
        try:
            iv = int(value)
            return iv if iv != 0 else None
        except Exception:
            return None

    def _thread_kwargs(self, message_thread_id: int | None) -> dict:
        return {"reply_to": message_thread_id} if message_thread_id else {}

    @staticmethod
    def _with_message_id_alias(message):
        if (
            message is not None
            and not hasattr(message, "message_id")
            and hasattr(message, "id")
        ):
            try:
                message.message_id = message.id
            except Exception:
                pass

        return message

    def _build_reply_markup(self, reply_markup):
        """Convert Hikka-style dict buttons / Button objects to TL ReplyMarkup.

        Dict format is still the public API for modules:
          {"text": "...", "callback": fn} / {"text": "...", "data": "..."} / url / input
        Telethon/hikkaritl only accepts Button / KeyboardButton* / Reply*Markup.
        """
        if reply_markup is None:
            return None
        if isinstance(
            reply_markup,
            (
                types.ReplyInlineMarkup,
                types.ReplyKeyboardMarkup,
                types.ReplyKeyboardHide,
                types.ReplyKeyboardForceReply,
            ),
        ):
            return reply_markup

        # Bot API shape from modules: {"inline_keyboard": [[{text, callback_data}, ...]]}
        if isinstance(reply_markup, dict) and "inline_keyboard" in reply_markup:
            rows_api = reply_markup.get("inline_keyboard") or []
            converted = []
            for row in rows_api:
                if not isinstance(row, (list, tuple)):
                    continue
                crow = []
                for b in row:
                    if not isinstance(b, dict):
                        continue
                    crow.append(
                        {
                            "text": b.get("text") or "·",
                            "data": b.get("callback_data") or b.get("data"),
                            "url": b.get("url"),
                            "emoji_id": b.get("icon_custom_emoji_id") or b.get("emoji_id"),
                            "style": b.get("style"),
                            **(
                                {"web_app": b["web_app"]}
                                if "web_app" in b
                                else {}
                            ),
                            **(
                                {"copy": b["copy_text"]["text"]}
                                if isinstance(b.get("copy_text"), dict)
                                and b["copy_text"].get("text")
                                else {}
                            ),
                        }
                    )
                # drop empty data+url buttons after strip
                crow = [
                    x
                    for x in crow
                    if x.get("url") or x.get("data") or x.get("web_app") or x.get("copy")
                ]
                if crow:
                    converted.append(crow)
            reply_markup = converted or None
            if reply_markup is None:
                return None

        # Already a list of Button / KeyboardButton objects (or nested rows)
        def _is_tl_button(obj) -> bool:
            if obj is None:
                return False
            # Telethon Button helpers and raw KeyboardButton*
            if hasattr(obj, "SUBCLASS_OF_ID"):
                return True
            # Button from hikkaritl.Button is often a custom object until built
            name = type(obj).__name__
            if name.startswith("KeyboardButton") or name in {
                "Button",
                "InlineButton",
            }:
                return True
            return False

        def _convert_button(btn):
            if btn is None:
                return None
            if _is_tl_button(btn) and not isinstance(btn, dict):
                return btn
            if not isinstance(btn, dict):
                # unknown object — try as-is
                return btn

            # Hikka/Hikkari dict button
            text = btn.get("text") or "·"
            style = btn.get("style")
            icon = btn.get("emoji_id") or btn.get("icon") or btn.get("icon_custom_emoji_id")
            if icon is not None:
                try:
                    icon = int(str(icon).strip())
                except Exception:
                    icon = None

            if "url" in btn and btn["url"]:
                return make_button(text=text, url=btn["url"], style=style, icon=icon)
            if "callback_data" in btn and btn["callback_data"] is not None:
                return make_button(
                    text=text, data=btn["callback_data"], style=style, icon=icon
                )
            if "data" in btn and btn["data"] is not None:
                return make_button(text=text, data=btn["data"], style=style, icon=icon)
            if "_callback_data" in btn:
                return make_button(
                    text=text, data=btn["_callback_data"], style=style, icon=icon
                )
            if "callback" in btn:
                # callback without pre-assigned data — use text as data fallback
                data = btn.get("_callback_data") or text
                return make_button(text=text, data=data, style=style, icon=icon)
            if "input" in btn or "switch_inline_query_current_chat" in btn:
                q = btn.get("switch_inline_query_current_chat") or btn.get(
                    "_switch_query", ""
                )
                if q and not str(q).endswith(" "):
                    q = f"{q} "
                return make_button(
                    text=text,
                    switch_inline_query_current_chat=str(q),
                    style=style,
                    icon=icon,
                )
            if "switch_inline_query" in btn:
                return make_button(
                    text=text,
                    switch_inline_query=btn["switch_inline_query"],
                    style=style,
                    icon=icon,
                )
            if "web_app" in btn:
                return make_button(text=text, web_app=btn["web_app"], style=style, icon=icon)
            if "copy" in btn:
                return make_button(text=text, copy_text=btn["copy"], style=style, icon=icon)
            if "action" in btn and btn["action"] == "close":
                data = btn.get("_callback_data") or btn.get("data") or "close"
                return make_button(text=text, data=data, style=style, icon=icon)
            return make_button(text=text, data=text, style=style, icon=icon)

        def _normalize_rows(markup):
            # single dict → one button row
            if isinstance(markup, dict):
                return [[_convert_button(markup)]]
            if not isinstance(markup, (list, tuple)):
                return markup
            if not markup:
                return []
            # flat list of buttons
            if markup and not isinstance(markup[0], (list, tuple)):
                return [[_convert_button(b) for b in markup]]
            # list of rows
            rows = []
            for row in markup:
                if isinstance(row, dict):
                    rows.append([_convert_button(row)])
                elif isinstance(row, (list, tuple)):
                    rows.append([_convert_button(b) for b in row])
                else:
                    rows.append([_convert_button(row)])
            return rows

        try:
            rows = _normalize_rows(reply_markup)
            if rows is None:
                return None
            # Drop Nones
            cleaned = []
            for row in rows:
                if not isinstance(row, list):
                    continue
                r = [b for b in row if b is not None]
                if r:
                    cleaned.append(r)
            if not cleaned:
                return None
            return self.client.build_reply_markup(cleaned)
        except Exception:
            # Last resort: if already Button-like rows
            try:
                return self.client.build_reply_markup(reply_markup)
            except Exception:
                return None

    @staticmethod
    def _peer_owner_id(peer) -> int:
        if isinstance(peer, types.PeerUser):
            return peer.user_id
        if isinstance(peer, types.PeerChannel):
            return peer.channel_id
        if isinstance(peer, types.PeerChat):
            return peer.chat_id
        raise TypeError(f"Unsupported inline peer type: {type(peer)!r}")

    @classmethod
    def _coerce_inline_message_id(cls, inline_message_id):
        if inline_message_id is None:
            return None

        if isinstance(
            inline_message_id,
            (types.InputBotInlineMessageID, types.InputBotInlineMessageID64),
        ):
            return inline_message_id

        if not isinstance(inline_message_id, str):
            raise TypeError(
                "inline_message_id must be str or InputBotInlineMessageID/64, "
                f"got {type(inline_message_id)!r}"
            )

        message_id, peer, dc_id, access_hash = tl_utils.resolve_inline_message_id(
            inline_message_id
        )

        if peer is None:
            raise ValueError(f"Invalid inline_message_id: {inline_message_id!r}")

        return types.InputBotInlineMessageID64(
            dc_id=dc_id,
            owner_id=cls._peer_owner_id(peer),
            id=message_id,
            access_hash=access_hash,
        )

    @staticmethod
    def _coerce_input_media(media):
        if media is None:
            return None

        if isinstance(
            media,
            (
                types.InputMediaDocument,
                types.InputMediaPhoto,
                types.InputMediaUploadedDocument,
                types.InputMediaUploadedPhoto,
                types.InputMediaWebPage,
                types.InputMediaEmpty,
            ),
        ):
            return media

        try:
            return tl_utils.get_input_media(media)
        except TypeError as e:
            raise TypeError(
                "For inline media edits pass a TL InputMedia object "
                "(InputMediaDocument, InputMediaPhoto, etc.), not raw bytes/path."
            ) from e

    async def get_me(self):
        return await self.client.get_me()


    def _rich_input(self, html=None, markdown=None, rich_message=None):
        from hikkaritl.tl import types
        from .._internal import normalize_rich_html
        if rich_message is not None:
            return rich_message
        if html is not None:
            return types.InputRichMessageHTML(html=normalize_rich_html(html))
        if markdown is not None:
            return types.InputRichMessageMarkdown(markdown=markdown)
        raise ValueError("One of html, markdown or rich_message is required")

    def _rich_fallback_text(self, html=None, markdown=None, rich_message=None):
        from hikkaritl.extensions import html as html_parser
        if html is not None:
            text, _ = html_parser.parse(html)
            return text
        if markdown is not None:
            return markdown
        if rich_message is not None:
            h = getattr(rich_message, "html", None)
            if h:
                text, _ = html_parser.parse(h)
                return text
            return getattr(rich_message, "markdown", None) or ""
        return ""

    def _rich_fallback_entities(self, html=None, rich_message=None):
        """Entities (incl. custom emoji) of the fallback text, so the server keeps
        premium emoji on edits made by the bot."""
        try:
            from hikkaritl.extensions import html as html_parser

            src = html
            if src is None and rich_message is not None:
                src = getattr(rich_message, "html", None)
            if not src:
                return None
            _, ents = html_parser.parse(src)
            return ents or None
        except Exception:
            return None

    async def send_rich_message(
        self,
        chat_id,
        html: str | None = None,
        *,
        markdown: str | None = None,
        rich_message=None,
        reply_markup=None,
        message_thread_id: int | None = None,
        disable_notification: bool | None = None,
    ):
        from hikkaritl.tl.functions.messages import SendMessageRequest
        from hikkaritl.tl.types import InputReplyToMessage

        entity = await self.client.get_input_entity(chat_id)
        rich_input = self._rich_input(html, markdown, rich_message)
        markup = self._build_reply_markup(reply_markup)
        request = SendMessageRequest(
            peer=entity,
            message=self._rich_fallback_text(html, markdown, rich_message),
            entities=self._rich_fallback_entities(html, rich_message),
            no_webpage=True,
            silent=disable_notification,
            reply_to=(
                InputReplyToMessage(message_thread_id)
                if message_thread_id is not None
                else None
            ),
            reply_markup=markup,
            rich_message=rich_input,
        )
        result = await self.client(request)
        return self._with_message_id_alias(
            self.client._get_response_message(request, result, entity)
        )

    async def _call_inline(self, request, inline_id):
        dc_id = getattr(inline_id, "dc_id", None)
        own_dc = getattr(getattr(self.client, "session", None), "dc_id", None)
        if (
            dc_id
            and own_dc
            and int(dc_id) != int(own_dc)
            and hasattr(self.client, "_borrow_exported_sender")
        ):
            sender = await self.client._borrow_exported_sender(int(dc_id))
            try:
                return await self.client._call(sender, request)
            finally:
                await self.client._return_exported_sender(sender)
        return await self.client(request)

    async def edit_rich_message(
        self,
        html: str | None = None,
        *,
        markdown: str | None = None,
        rich_message=None,
        inline_message_id=None,
        chat_id=None,
        message_id=None,
        reply_markup=None,
    ):
        from hikkaritl.tl.functions.messages import (
            EditInlineBotMessageRequest,
            EditMessageRequest,
        )

        # ensure bot MTProto session is alive
        try:
            if hasattr(self.client, "is_connected") and not self.client.is_connected():
                await self.client.connect()
        except Exception:
            pass

        markup = self._build_reply_markup(reply_markup)
        rich_input = self._rich_input(html, markdown, rich_message)
        fallback_text = self._rich_fallback_text(html, markdown, rich_message)
        if inline_message_id is not None:
            _inline_id = self._coerce_inline_message_id(inline_message_id)
            request = EditInlineBotMessageRequest(
                id=_inline_id,
                message=fallback_text,
                entities=self._rich_fallback_entities(html, rich_message),
                no_webpage=True,
                rich_message=rich_input,
                reply_markup=markup,
            )
            try:
                return await self._call_inline(request, _inline_id)
            except ConnectionError:
                try:
                    await self.client.connect()
                    return await self._call_inline(request, _inline_id)
                except Exception:
                    raise

        entity = await self.client.get_input_entity(chat_id)
        request = EditMessageRequest(
            peer=entity,
            id=message_id,
            message=fallback_text,
            entities=self._rich_fallback_entities(html, rich_message),
            no_webpage=True,
            rich_message=rich_input,
            reply_markup=markup,
        )
        return await self.client(request)

    async def send_message(
        self,
        chat_id,
        text: str = "",
        *,
        reply_markup=None,
        message_thread_id: int | None = None,
        disable_notification: bool | None = None,
        **kwargs,
    ):
        """Send bot PM message. On ReplyMarkupInvalidError — retry without buttons."""
        import logging as _logging
        _log = _logging.getLogger(__name__)
        if reply_markup is None and kwargs.get("buttons") is not None:
            reply_markup = kwargs.get("buttons")
        buttons = self._build_reply_markup(reply_markup) if reply_markup is not None else None
        message_thread_id = await self._coerce_reply_target(message_thread_id)
        if "reply_to" in kwargs:
            kwargs["reply_to"] = await self._coerce_reply_target(kwargs.get("reply_to"))
            if kwargs["reply_to"] is None:
                kwargs.pop("reply_to", None)
        import inspect as _inspect
        for _k in list(kwargs.keys()):
            if _inspect.isawaitable(kwargs[_k]):
                kwargs.pop(_k, None)
        # Default: no link preview. Honor explicit link_preview / disable_web_page_preview.
        if "link_preview" in kwargs:
            _lp = bool(kwargs.get("link_preview"))
        elif "disable_web_page_preview" in kwargs:
            _lp = not bool(kwargs.get("disable_web_page_preview"))
        else:
            _lp = False
        send_kw = dict(
            parse_mode="HTML",
            silent=(
                disable_notification
                if disable_notification is not None
                else kwargs.get("disable_notification")
            ),
            link_preview=_lp,
            **self._thread_kwargs(message_thread_id),
        )
        # strip kwargs already handled
        for k in (
            "disable_notification",
            "disable_web_page_preview",
            "link_preview",
            "parse_mode",
            "buttons",
            "reply_markup",
            "message_thread_id",
        ):
            kwargs.pop(k, None)
        try:
            return self._with_message_id_alias(
                await self.client.send_message(
                    chat_id, text, buttons=buttons, **send_kw, **kwargs
                )
            )
        except Exception as e:
            en = type(e).__name__
            if "ReplyMarkupInvalid" in en or "REPLY_MARKUP" in str(e).upper():
                _log.warning("bot send_message invalid markup, retry plain: %s", e)
                return self._with_message_id_alias(
                    await self.client.send_message(
                        chat_id, text, buttons=None, **send_kw, **kwargs
                    )
                )
            raise


    async def send_document(
        self,
        chat_id,
        document,
        *,
        caption: str | None = None,
        reply_markup=None,
        message_thread_id: int | None = None,
        **kwargs,
    ):
        message_thread_id = await self._coerce_reply_target(message_thread_id)
        return self._with_message_id_alias(
            await self.client.send_file(
                chat_id,
                self._normalise_file(document),
                caption=caption,
                parse_mode="HTML",
                force_document=True,
                buttons=self._build_reply_markup(reply_markup),
                silent=kwargs.get("disable_notification"),
                **self._thread_kwargs(message_thread_id),
            )
        )

    async def send_photo(
        self,
        chat_id,
        photo,
        *,
        caption: str | None = None,
        reply_markup=None,
        message_thread_id: int | None = None,
        **kwargs,
    ):
        message_thread_id = await self._coerce_reply_target(message_thread_id)
        return self._with_message_id_alias(
            await self.client.send_file(
                chat_id,
                self._normalise_file(photo),
                caption=caption,
                parse_mode="HTML",
                buttons=self._build_reply_markup(reply_markup),
                silent=kwargs.get("disable_notification"),
                **self._thread_kwargs(message_thread_id),
            )
        )

    async def send_audio(
        self,
        chat_id,
        audio,
        *,
        title: str | None = None,
        performer: str | None = None,
        duration: int | None = None,
        thumbnail=None,
        reply_markup=None,
        message_thread_id: int | None = None,
        **kwargs,
    ):
        attributes = [
            DocumentAttributeAudio(
                duration=duration or 0,
                title=title,
                performer=performer,
            )
        ]
        return self._with_message_id_alias(
            await self.client.send_file(
                chat_id,
                self._normalise_file(audio),
                attributes=attributes,
                thumb=(
                    self._normalise_file(thumbnail) if thumbnail is not None else None
                ),
                buttons=self._build_reply_markup(reply_markup),
                silent=kwargs.get("disable_notification"),
                **self._thread_kwargs(message_thread_id),
            )
        )

    async def delete_message(self, chat_id, message_id):
        return await self.client.delete_messages(chat_id, message_id)

    async def answer_inline_query(
        self,
        inline_query_id: int,
        results: list,
        *,
        cache_time: int = 0,
        is_personal: bool = False,
        next_offset: str | None = None,
        **kwargs,
    ):
        prepared = []
        for item in results:
            if hasattr(item, "__await__"):
                item = await item
            prepared.append(item)

        return await self.client(
            SetInlineBotResultsRequest(
                query_id=inline_query_id,
                results=prepared,
                cache_time=cache_time,
                private=is_personal,
                next_offset=next_offset or "",
                gallery=kwargs.get("gallery", False),
            )
        )

    async def edit_message_media(
        self,
        *,
        inline_message_id: typing.Any = None,
        chat_id: typing.Any = None,
        message_id: typing.Any = None,
        media=None,
        reply_markup: typing.Any = None,
        **kwargs,
    ):
        if inline_message_id is not None:
            inline_id = self._coerce_inline_message_id(inline_message_id)
            input_media = self._coerce_input_media(media)
            markup = self._build_reply_markup(reply_markup)
            return await self._call_inline(
                EditInlineBotMessageRequest(
                    id=inline_id,
                    media=input_media,
                    reply_markup=markup,
                ),
                inline_id,
            )

        return await self.client.edit_message(
            chat_id,
            message_id,
            file=media,
            buttons=self._build_reply_markup(reply_markup),
        )

    async def edit_message_text(
        self,
        *,
        text: str,
        inline_message_id: typing.Any = None,
        chat_id: typing.Any = None,
        message_id: typing.Any = None,
        reply_markup: typing.Any = None,
        disable_web_page_preview: bool = True,
        **kwargs: typing.Any,
    ) -> typing.Any:
        markup = self._build_reply_markup(reply_markup)

        if inline_message_id is not None:
            inline_id = self._coerce_inline_message_id(inline_message_id)
            return await self.client.edit_message(
                inline_id,
                text,
                parse_mode="HTML",
                link_preview=not disable_web_page_preview,
                buttons=markup,
            )

        return await self.client.edit_message(
            chat_id,
            message_id,
            text,
            parse_mode="HTML",
            link_preview=not disable_web_page_preview,
            buttons=markup,
        )

    async def edit_message_reply_markup(
        self,
        *,
        inline_message_id: typing.Any = None,
        chat_id: typing.Any = None,
        message_id: typing.Any = None,
        reply_markup: typing.Any = None,
    ):
        markup = self._build_reply_markup(reply_markup)

        if inline_message_id is not None:
            inline_id = self._coerce_inline_message_id(inline_message_id)
            return await self._call_inline(
                EditInlineBotMessageRequest(
                    id=inline_id,
                    reply_markup=markup,
                ),
                inline_id,
            )

        return await self.client.edit_message(
            chat_id,
            message_id,
            buttons=markup,
        )


def web_document(
    url: str | None,
    *,
    mime_type: str = "image/jpeg",
    width: int = 128,
    height: int = 128,
) -> types.InputWebDocument | None:
    if not url:
        return None

    return types.InputWebDocument(
        url=url,
        size=0,
        mime_type=mime_type,
        attributes=[
            types.DocumentAttributeImageSize(
                w=width,
                h=height,
            )
        ],
    )


def make_button(
    *,
    text: str,
    style: str | None = None,
    icon: str | int | None = None,
    url: str | None = None,
    data: str | bytes | None = None,
    switch_inline_query_current_chat: str | None = None,
    switch_inline_query: str | None = None,
    web_app: str | dict | None = None,
    copy_text: str | None = None,
):
    sk = {}
    if style in ("danger", "primary", "success", "link"):
        sk["style"] = style
    if icon is not None:
        try:
            sk["icon"] = int(str(icon).strip())
        except Exception:
            pass
    try:
        if url is not None:
            return Button.url(text, url, **sk)
        if data is not None:
            return Button.inline(text, data, **sk)
        if switch_inline_query_current_chat is not None:
            return Button.switch_inline(
                text, switch_inline_query_current_chat, same_peer=True, **sk
            )
        if switch_inline_query is not None:
            return Button.switch_inline(text, switch_inline_query, **sk)
        if web_app is not None:
            try:
                return Button.web_view(
                    text, web_app if isinstance(web_app, str) else web_app, **sk
                )
            except Exception:
                return Button.inline(text, b"webapp", **sk)
        if copy_text is not None:
            try:
                return Button.copy(text, copy_text, **sk)
            except Exception:
                return Button.inline(text, b"copy", **sk)
        return Button.inline(text, b"noop", **sk)
    except Exception:
        if url is not None:
            return Button.url(text, url)
        if data is not None:
            return Button.inline(text, data)
        return Button.inline(text, b"noop")


