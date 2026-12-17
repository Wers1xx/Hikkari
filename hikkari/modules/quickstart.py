import asyncio
import contextlib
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

import logging
from pathlib import Path

from .. import loader, translations, utils
from ..inline.types import BotInlineCall

logger = logging.getLogger(__name__)


@loader.tds
class Quickstart(loader.Module):
    """Notifies user about userbot installation"""

    strings = {"name": "Quickstart"}

    async def _ask_join(self):
        for attempt in range(3):
            try:
                await self.request_join(
                    "hikkari_talks",
                    "Hikkari news and updates. By joining you agree to community rules.",
                )
                return
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning(
                    "request_join failed (attempt %s)", attempt + 1, exc_info=True
                )
                await asyncio.sleep(10)

    async def client_ready(self):
        # Build welcome text/mark even if inline bot is not ready yet
        # (inline_ready will send the message when bot is up — like Heroku)
        self.text = lambda: self.strings["base"].format(
            utils.get_platform_emoji()
            if getattr(getattr(self.client, "hikkari_me", None), "premium", False) is True
            else "Hikkari"
        )

        try:
            content_channel = None
            existing_channel_id = self.db.get("hikkari.forums", "channel_id", None)

            if existing_channel_id:
                try:
                    content_channel = await self.client.get_entity(existing_channel_id)
                    logger.debug(
                        "Found existing content channel with ID %s",
                        existing_channel_id,
                    )
                except Exception as e:
                    logger.warning(
                        "Saved channel ID %s not found or inaccessible: %s",
                        existing_channel_id,
                        e,
                    )
                    content_channel = None
                    self.db.set(
                        "hikkari.forums", "forums_cache", {}
                    )

            if not content_channel:
                async for dialog in self.client.iter_dialogs():
                    _tg = int(getattr(self.client, "tg_id", 0) or 0)
                    _titles = {f"hikkari-{_tg}" if _tg else "", "hikkari-userbot"}
                    if dialog.title and (
                        dialog.title.lower() in {t.lower() for t in _titles if t}
                        or "hikkari-userbot" in dialog.title.lower()
                        or ( _tg and f"hikkari-{_tg}" in dialog.title.lower())
                    ):
                        content_channel = dialog.entity
                        logger.debug(
                            "Found existing channel '%s' with ID %s",
                            dialog.title,
                            dialog.entity.id,
                        )
                        self.db.set(
                            "hikkari.forums", "channel_id", int(dialog.entity.id)
                        )
                        break

            if not content_channel:
                content_channel = await self.db.ensure_content_channel()

            if not content_channel:
                logger.warning(
                    "Content channel unavailable (spam ban / restricted). "
                    "Assets/logs/backups channel features limited. "
                    "Use .ch_bot_token for inline if needed."
                )
            else:
                forum_entity = None
                existing_forum_id = self.db.get("hikkari.forums", "forum_id", None)

                if existing_forum_id:
                    try:
                        forum_entity = await self.client.get_entity(existing_forum_id)
                    except Exception:
                        forum_entity = None

                if not forum_entity:
                    try:
                        if not (
                            hasattr(content_channel, "forum")
                            or not content_channel.forum
                        ):
                            from hikkaritl.tl.functions.channels import ToggleForumRequest

                            try:
                                await self.client(
                                    ToggleForumRequest(
                                        channel=content_channel,
                                        enabled=True,
                                    )
                                )
                            except Exception as e:
                                logger.debug(
                                    "Channel might already be a forum or conversion failed: %s",
                                    e,
                                )

                        forum_entity = content_channel
                        self.db.set(
                            "hikkari.forums", "forum_id", int(content_channel.id)
                        )
                    except Exception:
                        forum_entity = content_channel

                required_topics = [
                    (
                        "Logs",
                        "📊 Inline logs and error reports will be stored here",
                        5877307202888273539,
                    ),
                    (
                        "Assets",
                        "🌆 Your Hikkari assets will be stored here",
                        5877307202888273539,
                    ),
                    (
                        "Backups",
                        "💾 Your Hikkari backups will be stored here",
                        5877307202888273539,
                    ),
                ]

                for topic_title, topic_desc, emoji_id in required_topics:
                    try:
                        await utils.asset_forum_topic(
                            client=self.client,
                            db=self.db,
                            peer=forum_entity.id
                            if forum_entity
                            else content_channel.id,
                            title=topic_title,
                            description=topic_desc,
                            icon_emoji_id=emoji_id,
                        )
                        logger.debug("Created or verified topic '%s'", topic_title)
                    except Exception:
                        logger.exception(
                            "Failed to create/verify topic '%s'", topic_title
                        )

                try:
                    await utils.invite_inline_bot(self.client, content_channel)
                except Exception:
                    logger.warning(
                        "invite_inline_bot failed (non-fatal)", exc_info=True
                    )

        except Exception:
            logger.exception(
                "Can't find and/or create content channel "
                "(spam ban / restricted). Userbot continues; "
                "use .ch_bot_token for inline bot."
            )

        # Do not block module loading: the bot asks in PM once it is ready
        self._join_task = asyncio.ensure_future(self._ask_join())

        self.mark = lambda: [
            [
                {
                    "text": self.strings["btn_support"],
                    "url": "https://t.me/Hikkari_talks",
                }
            ],
        ] + utils.chunks(
            [
                {
                    "text": title,
                    "data": f"hikkari/lang/{code}",
                }
                for code, title in translations.SUPPORTED_LANGUAGES.items()
            ],
            3,
        )

    async def inline_ready(self):
        """Heroku-style: welcome + language buttons when inline bot is ready."""
        if self.get("no_msg"):
            return
        if not getattr(self, "inline", None) or not getattr(self.inline, "bot", None):
            return
        if not callable(getattr(self, "text", None)):
            self.text = lambda: self.strings["base"].format(
                utils.get_platform_emoji()
                if getattr(getattr(self.client, "hikkari_me", None), "premium", False) is True
                else "Hikkari"
            )
        if not callable(getattr(self, "mark", None)):
            self.mark = lambda: [
                [
                    {
                        "text": self.strings.get("btn_support", "Support"),
                        "url": "https://t.me/Hikkari_talks",
                    }
                ],
            ] + utils.chunks(
                [
                    {
                        "text": title,
                        "data": f"hikkari/lang/{code}",
                    }
                    for code, title in translations.SUPPORTED_LANGUAGES.items()
                ],
                3,
            )

        body = (
            self.text()
            if callable(getattr(self, "text", None))
            else self.strings.get("base", "Hikkari installed")
        )

        rows = []
        try:
            for row in self.mark():
                line = []
                for btn in row:
                    if "url" in btn:
                        line.append({"text": str(btn["text"]), "url": btn["url"]})
                    elif "data" in btn:
                        line.append(
                            {
                                "text": str(btn["text"]),
                                "callback_data": str(btn["data"])[:64],
                            }
                        )
                if line:
                    rows.append(line)
        except Exception:
            logger.exception("quickstart mark build failed")
            rows = [
                [
                    {"text": "🇬🇧 English", "callback_data": "hikkari/lang/en"},
                    {"text": "🇷🇺 Русский", "callback_data": "hikkari/lang/ru"},
                ],
                [{"text": "Support", "url": "https://t.me/Hikkari_talks"}],
            ]

        banner_paths = [
            Path("/opt/Hikkari/assets/unit_alpha_banner.jpg"),
            Path("/root/Hikkari/assets/unit_alpha_banner.jpg"),
            Path("/data/unit_alpha_banner.jpg"),
            Path.cwd() / "assets" / "unit_alpha_banner.jpg",
        ]
        # Core modules may have no __file__; only fixed paths
        try:
            import hikkari as _hikkari_pkg
            _root = Path(getattr(_hikkari_pkg, "__file__", "") or "").resolve().parent.parent
            if _root.name:
                banner_paths.insert(0, _root / "assets" / "unit_alpha_banner.jpg")
        except Exception:
            pass
        banner = next((p for p in banner_paths if p.is_file()), None)

        bot = self.inline.bot
        sent = False
        try:
            markup = None
            with contextlib.suppress(Exception):
                markup = self.inline.generate_markup(self.mark()) if rows else None

            if banner is not None:
                try:
                    with open(banner, "rb") as f:
                        data = f.read()
                    if len(body) <= 1000:
                        await bot.send_photo(
                            self._client.tg_id,
                            data,
                            caption=body,
                            reply_markup=self.mark() if rows else None,
                        )
                    else:
                        await bot.send_photo(self._client.tg_id, data)
                        await bot.send_message(
                            self._client.tg_id,
                            body,
                            reply_markup=self.mark() if rows else None,
                            link_preview=False,
                        )
                    sent = True
                except Exception as e:
                    logger.warning("quickstart banner send failed: %s", e)

            if not sent:
                try:
                    await bot.send_message(
                        self._client.tg_id,
                        body,
                        reply_markup=self.mark() if rows else None,
                        link_preview=False,
                    )
                    sent = True
                except Exception as e:
                    logger.warning("quickstart send with markup failed: %s", e)
                    try:
                        from hikkaritl.tl.types import (
                            ReplyInlineMarkup,
                            KeyboardButtonUrl,
                            KeyboardButtonCallback,
                            KeyboardButtonRow,
                        )

                        tl_rows = []
                        for row in self.mark():
                            btns = []
                            for btn in row:
                                if "url" in btn:
                                    btns.append(
                                        KeyboardButtonUrl(
                                            text=str(btn["text"]), url=btn["url"]
                                        )
                                    )
                                elif "data" in btn:
                                    btns.append(
                                        KeyboardButtonCallback(
                                            text=str(btn["text"]),
                                            data=str(btn["data"]).encode(),
                                        )
                                    )
                            if btns:
                                tl_rows.append(KeyboardButtonRow(btns))
                        await bot.send_message(
                            self._client.tg_id,
                            body,
                            reply_markup=ReplyInlineMarkup(tl_rows) if tl_rows else None,
                            link_preview=False,
                        )
                        sent = True
                    except Exception as e2:
                        logger.warning("quickstart TL markup failed: %s", e2)
                        with contextlib.suppress(Exception):
                            await bot.send_message(
                                self._client.tg_id,
                                body,
                                link_preview=False,
                            )
        except Exception:
            logger.exception("quickstart inline_ready failed")

        self.set("no_msg", True)


    @loader.callback_handler()
    async def lang(self, call: BotInlineCall):
        if not call.data.startswith("hikkari/lang/"):
            return

        lang = call.data.split("/")[2]

        self._db.set(translations.__name__, "lang", lang)
        await self.allmodules.reload_translations()

        await self.inline.bot(call.answer(self.strings["language_saved"]))
        mk = self.mark() if callable(getattr(self, "mark", None)) else None
        with contextlib.suppress(Exception):
            mk = self.inline.generate_markup(mk) if mk else None
        await call.edit(text=self.text(), reply_markup=mk)

