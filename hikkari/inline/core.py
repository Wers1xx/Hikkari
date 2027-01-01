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

"""Inline buttons, galleries and other Telethon bot stuff"""

import asyncio
import contextlib
import contextlib
import contextlib
import logging
import os
import time
import typing

from hikkaritl import TelegramClient, events
from hikkaritl.errors.rpcerrorlist import (
    AccessTokenExpiredError,
    AccessTokenInvalidError,
    AuthKeyUnregisteredError,
    FloodWaitError,
    InputUserDeactivatedError,
    UserDeactivatedBanError,
    UserDeactivatedError,
    UserIsBlockedError,
    YouBlockedUserError,
)
from hikkaritl.sessions import SQLiteSession
from hikkaritl.tl.functions.contacts import UnblockRequest
from hikkaritl.tl.functions.messages import (
    GetDialogFiltersRequest,
    SetTypingRequest,
    UpdateDialogFilterRequest,
)
from hikkaritl.tl.types import (
    DialogFilter,
    InputPeerUser,
    Message,
    SendMessageTypingAction,
    UpdateBotChatBoost,
    UpdateBotChatInviteRequester,
    UpdateBotInlineSend,
    UpdateBotCallbackQuery,
    UpdateInlineBotCallbackQuery,
    UpdateBotMessageReaction,
    UpdateBotMessageReactions,
    UpdateBotPrecheckoutQuery,
    UpdateBotShippingQuery,
    UpdateChannelParticipant,
    UpdateChatParticipant,
    UpdateMessagePoll,
    UpdateMessagePollVote,
)
from hikkaritl.utils import get_display_name

from .. import main, utils
from ..database import Database
from ..tl_cache import CustomTelegramClient
from ..translations import Translator
from .bot_pm import BotPM
from .events import Events
from .form import Form
from .gallery import Gallery
from .list import List
from .query_gallery import QueryGallery
from .tl import TelethonBot, web_document
from .token_obtainment import TokenObtainment
from .utils import Utils

logger = logging.getLogger(__name__)

if typing.TYPE_CHECKING:
    from ..loader import Modules

BotUpdateType = typing.Literal[
    "message",
    "edited_message",
    "channel_post",
    "edited_channel_post",
    "inline_query",
    "callback_query",
    "chosen_inline_result",
    "shipping_query",
    "pre_checkout_query",
    "poll",
    "poll_answer",
    "my_chat_member",
    "chat_member",
    "chat_join_request",
    "message_reaction",
    "message_reaction_count",
    "chat_boost",
    "removed_chat_boost",
]

_BOT_UPDATE_EVENTS: dict[BotUpdateType, typing.Callable[[], object]] = {
    # Default updates
    "message": lambda: events.NewMessage(),
    "edited_message": lambda: events.MessageEdited(),
    "channel_post": lambda: events.NewMessage(),
    "edited_channel_post": lambda: events.MessageEdited(),
    "inline_query": lambda: events.InlineQuery(),
    "callback_query": lambda: events.CallbackQuery(),
    # Raw-based
    "chosen_inline_result": lambda: events.Raw(types=UpdateBotInlineSend),
    "shipping_query": lambda: events.Raw(types=UpdateBotShippingQuery),
    "pre_checkout_query": lambda: events.Raw(types=UpdateBotPrecheckoutQuery),
    "poll": lambda: events.Raw(types=UpdateMessagePoll),
    "poll_answer": lambda: events.Raw(types=UpdateMessagePollVote),
    "my_chat_member": lambda: events.Raw(
        types=(UpdateChatParticipant, UpdateChannelParticipant)
    ),
    "chat_member": lambda: events.Raw(
        types=(UpdateChatParticipant, UpdateChannelParticipant)
    ),
    "chat_join_request": lambda: events.Raw(types=UpdateBotChatInviteRequester),
    "message_reaction": lambda: events.Raw(types=UpdateBotMessageReaction),
    "message_reaction_count": lambda: events.Raw(types=UpdateBotMessageReactions),
    "chat_boost": lambda: events.Raw(types=UpdateBotChatBoost),
    "removed_chat_boost": lambda: events.Raw(types=UpdateBotChatBoost),
}


class InlineManager(
    Utils,
    Events,
    TokenObtainment,
    Form,
    Gallery,
    QueryGallery,
    List,
    BotPM,
):
    """
    Inline buttons, galleries and other Telethon bot stuff
    :param client: Telegram client
    :param db: Database instance
    :param allmodules: All modules
    :type client: hikkari.tl_cache.CustomTelegramClient
    :type db: hikkari.database.Database
    :type allmodules: hikkari.loader.Modules
    """

    def __init__(
        self,
        client: CustomTelegramClient,
        db: Database,
        allmodules: "Modules",  # type: ignore  # noqa: F821
    ):
        """Initialize InlineManager to create forms"""
        self._client = client
        self._db = db
        self._allmodules = allmodules
        self.translator: Translator = allmodules.translator

        self._units: dict[str, dict] = {}
        self._custom_map: dict[str, callable] = {}
        self.fsm: dict[str, str] = {}
        self._error_events: dict[str, asyncio.Event] = {}

        self._markup_ttl = 60 * 60 * 24
        self.init_complete = False

        try:
            from .token_obtainment import _load_bot_token
            try:
                tg = int(getattr(client, "tg_id", 0) or 0) or None
            except Exception:
                tg = None
            self._token = _load_bot_token(db, tg_id=tg) or False
            if self._token:
                with contextlib.suppress(Exception):
                    db.set("hikkari.inline", "owner_id", int(getattr(client, "tg_id", 0) or 0))
        except Exception:
            self._token = db.get("hikkari.inline", "bot_token", False)

        self._me: int = None
        self._name: str = None
        self._bot_client: TelegramClient = None
        self._task: asyncio.Future = None
        self._cleaner_task: asyncio.Future = None
        self.bot: TelethonBot = None
        self.bot_id: int = None
        self.bot_username: str = None

        self._bot_update_handlers: dict[str, tuple[str, typing.Callable]] = {}
        self._bot_handler_refs: dict[str, tuple[typing.Callable, object]] = {}

    async def _cleaner(self):
        """Cleans outdated inline units"""
        while True:
            for unit_id, unit in self._units.copy().items():
                if (unit.get("ttl") or (time.time() + self._markup_ttl)) < time.time():
                    del self._units[unit_id]

            await asyncio.sleep(5)

    @staticmethod
    def _web_document(url: str | None, **kwargs):
        return web_document(url, **kwargs)


    async def ensure_inline_ready(self, *, force: bool = False) -> bool:
        """Re-bind inline bot if token exists but client dropped. Never wipes token."""
        if self.init_complete and self._bot_client and self.bot_username and not force:
            try:
                # cheap health: is connected
                if getattr(self._bot_client, "is_connected", lambda: True)():
                    return True
            except Exception:
                pass
        try:
            await self.register_manager(ignore_token_checks=True)
            return bool(self.init_complete and self.bot_username)
        except Exception:
            logger.exception("ensure_inline_ready failed")
            return False

    def _register_bot_handler(
        self,
        handler: typing.Callable,
        event_builder,
        *,
        handler_id: str | None = None,
    ):
        self._bot_client.add_event_handler(handler, event_builder)
        if handler_id:
            self._bot_handler_refs[handler_id] = (handler, event_builder)

    async def _raw_callback_probe(self, update):
        """Diagnostics: log raw button-press updates so lost callbacks are visible."""
        try:
            name = type(update).__name__
            if "allback" in name or "ButtonPress" in name or "Button" in name:
                logger.warning(
                    "raw callback update %s data=%r", name, getattr(update, "data", None)
                )
        except Exception:
            pass

    def _register_builtin_handlers(self):
        self._register_bot_handler(self._inline_handler, events.InlineQuery())
        self._register_bot_handler(self._callback_query_handler, events.CallbackQuery())
        self._register_bot_handler(
            self._raw_callback_probe,
            events.Raw(),
        )
        self._register_bot_handler(
            self._chosen_inline_handler, events.Raw(types=UpdateBotInlineSend)
        )
        self._register_bot_handler(self._message_handler, events.NewMessage())

        for handler_id, (update_type, handler) in self._bot_update_handlers.items():
            self._attach_custom_handler(handler_id, update_type, handler)

    def _cleanup_stale_bot_sessions(self, bot_uid: str):
        prefix = f"hikkari-{self._me}-bot-"
        keep_stem = f"{prefix}{bot_uid}"

        try:
            entries = list(os.scandir(main.SESSIONS_DIR))
        except FileNotFoundError:
            return

        for entry in entries:
            if not entry.is_file() or not entry.name.startswith(prefix):
                continue

            if entry.name.split(".session", 1)[0] == keep_stem:
                continue

            try:
                os.remove(entry.path)
            except OSError:
                logger.exception(
                    "Failed to remove stale bot session file %s", entry.path
                )

    async def register_manager(
        self,
        after_break: bool = False,
        ignore_token_checks: bool = False,
    ):
        """
        Register manager
        :param after_break: Loop marker
        :param ignore_token_checks: If `True`, will not check for token
        :type after_break: bool
        :type ignore_token_checks: bool
        :return: None
        :rtype: None
        """
        self._me = self._client.tg_id
        self._name = get_display_name(self._client.hikkari_me)

        if not self._token:
            try:
                from .token_obtainment import _load_bot_token
                self._token = _load_bot_token(self._db, tg_id=self._me) or False
            except Exception:
                pass

        if not ignore_token_checks:
            is_token_asserted = await self._assert_token()
            if not is_token_asserted:
                self.init_complete = False
                return

        if not self._token or not isinstance(self._token, str):
            logger.error("Inline bot token is missing, inline manager not started")
            self.init_complete = False
            return False

        self.init_complete = True

        # Keep BotFather inline mode on (some accounts lose it silently)
        with contextlib.suppress(Exception):
            asyncio.ensure_future(self.ensure_bot_inline_enabled())
        with contextlib.suppress(Exception):
            asyncio.ensure_future(self.ensure_bot_avatar())

        try:
            import asyncio
            am = getattr(self, "_allmodules", None)
            if am and hasattr(am, "send_inline_ready"):
                asyncio.ensure_future(am.send_inline_ready())
        except Exception:
            pass

        bot_uid = self._token.split(":", 1)[0]
        self._cleanup_stale_bot_sessions(bot_uid)
        self._bot_client = TelegramClient(
            SQLiteSession(
                os.path.join(main.SESSIONS_DIR, f"hikkari-{self._me}-bot-{bot_uid}")
            ),
            self._client.api_id,
            self._client.api_hash,
            receive_updates=True,
        )

        try:
            await self._bot_client.start(bot_token=self._token)
            self.bot = TelethonBot(self._bot_client)
            self._bot = self.bot
            self._register_builtin_handlers()
            bot_me = await self._bot_client.get_me()
            telegram_id = bot_me.id
            self._bot_client._tg_id = telegram_id
            self._bot_client.tg_id = telegram_id
            self._bot_client.hikka_me = bot_me
            self._bot_client.hikkari_me = bot_me
            self.bot_username = bot_me.username
            self.bot_id = bot_me.id
            # Remember username + reinforce token backup
            try:
                from .token_obtainment import _persist_bot_token
                if self._token:
                    _persist_bot_token(
                        self._db, self._token, bot_me.username, tg_id=self._me
                    )
                    with contextlib.suppress(Exception):
                        self._db.set("hikkari.inline", "owner_id", int(self._me))
            except Exception:
                pass
        except (
            AccessTokenExpiredError,
            AccessTokenInvalidError,
            AuthKeyUnregisteredError,
        ):
            # Keep token in DB. Clean session & retry once — never wipe credentials.
            logger.critical(
                "Bot token auth failed (expired/invalid/session). "
                "Keeping token, clearing bot session and retrying…"
            )
            if getattr(self, "_token_retry_done", False):
                self.init_complete = False
                logger.critical(
                    "Bot token still invalid after session cleanup. "
                    "Token is KEPT in DB/backup — fix via .ch_bot_token if needed."
                )
                return False
            self._token_retry_done = True
            return await self._dp_revoke_token(False)
        except (UserDeactivatedError, UserDeactivatedBanError):
            from .token_obtainment import _forget_dead_bot

            logger.error("Inline bot is deleted/deactivated, dropping its token")
            _forget_dead_bot(self._db, self._token, tg_id=self._me)
            self._token = False
            self._bot_client = None
            self.init_complete = False
            if getattr(self, "_dead_bot_retry", False):
                return False
            self._dead_bot_retry = True
            if await self._assert_token():
                if not self._token:
                    from .token_obtainment import _load_bot_token

                    self._token = _load_bot_token(self._db, tg_id=self._me) or False
                if self._token:
                    return await self.register_manager(ignore_token_checks=True)
            self.init_complete = False
            return False
        except FloodWaitError as e:
            logger.error(
                "Inline bot authorization flood wait: %ss. "
                "Inline manager initialization skipped for this run.",
                e.seconds,
            )
            self.init_complete = False
            return False

        result = await self._ping_bot(after_break)
        if result is not True:
            return result

        _folders = await self._client(GetDialogFiltersRequest())
        for folder in _folders.filters:
            if getattr(folder, "title", None) == "Hikkari":
                if any(
                    [
                        isinstance(peer, InputPeerUser) and peer.user_id == self.bot_id
                        for peer in folder.include_peer
                    ]
                ):
                    break

                pinned = [await self._client.get_input_entity(self.bot_id)]
                include = folder.include_peers
                exclude = folder.exclude_peers
                emoticon = folder.emoticon
                color = folder.color

                await self._client(
                    UpdateDialogFilterRequest(
                        folder.id,
                        DialogFilter(
                            folder.id,
                            pinned_peers=pinned,
                            include_peers=include,
                            exclude_peers=exclude,
                            emoticon=emoticon,
                            color=color,
                        ),
                    )
                )
                break

        self._cleaner_task = asyncio.ensure_future(self._cleaner())

    async def _ping_bot(
        self,
        after_break: bool = False,
    ) -> bool:
        try:
            await self.bot(
                SetTypingRequest(self._client.tg_id, SendMessageTypingAction())
            )
            return True
        except UserIsBlockedError:
            await self._client(UnblockRequest(id=self.bot_id))
            return True
        except Exception:
            pass

        try:
            m = await self._client.send_message(self.bot_username, "/start hikkari init")
        except (InputUserDeactivatedError, ValueError):
            # Bot may be temporarily unavailable — NEVER delete the token
            logger.error(
                "Inline bot unreachable (deactivated/username). "
                "Token kept; will retry next start."
            )
            self.init_complete = False
            if not after_break:
                return await self.register_manager(True, ignore_token_checks=True)
            return False
        except YouBlockedUserError:
            await self._client(UnblockRequest(id=self.bot_username))
            try:
                m = await self._client.send_message(
                    self.bot_username, "/start hikkari init"
                )
            except Exception:
                logger.critical("Can't unblock users bot", exc_info=True)
                return False
        except Exception:
            self.init_complete = False
            logger.critical("Initialization of inline manager failed!", exc_info=True)
            return False

        await self._client.delete_messages(self.bot_username, m)
        return True

    async def _stop(self):
        """Stop the bot"""
        if self._task:
            self._task.cancel()
        if self._bot_client:
            await self._bot_client.disconnect()
        if self._cleaner_task:
            self._cleaner_task.cancel()

    async def _restart_polling(self):
        """Kept for API compatibility; Telethon handlers are updated in-place."""
        return

    def _attach_custom_handler(
        self,
        handler_id: str,
        update_type: str,
        handler: typing.Callable,
    ):
        builder_factory = _BOT_UPDATE_EVENTS.get(update_type)
        if not builder_factory or not self._bot_client:
            return

        event_builder = builder_factory()
        self._register_bot_handler(handler, event_builder, handler_id=handler_id)

    def register_bot_update_handler(
        self,
        handler_id: str,
        update_type: str,
        handler: typing.Callable,
    ):
        """
        Register a bot update handler from a module
        :param handler_id: Unique handler ID (use uuid4)
        :param update_type: One of the supported Telegram update types
        :param handler: Async callable to handle the update
        """
        if update_type not in _BOT_UPDATE_EVENTS:
            logger.warning(
                "Unsupported bot update type: %s (handler_id=%s)",
                update_type,
                handler_id,
            )
            return

        self._bot_update_handlers[handler_id] = (update_type, handler)
        logger.debug(
            "Registered bot update handler %s for update type %s",
            handler_id,
            update_type,
        )

        if self.init_complete and self._bot_client:
            self._attach_custom_handler(handler_id, update_type, handler)

    def unregister_bot_update_handler(self, handler_id: str):
        """
        Unregister a bot update handler and rebuild dispatcher
        :param handler_id: Handler ID to remove
        """
        if handler_id not in self._bot_update_handlers:
            return

        del self._bot_update_handlers[handler_id]
        self._bot_handler_refs.pop(handler_id, None)
        logger.debug("Unregistered bot update handler %s", handler_id)

        if not self._bot_client:
            return

        for handler, event_builder in list(self._bot_handler_refs.values()):
            self._bot_client.remove_event_handler(handler, event_builder)
        self._bot_handler_refs.clear()

        for hid, (update_type, handler) in self._bot_update_handlers.items():
            builder_factory = _BOT_UPDATE_EVENTS.get(update_type)
            if not builder_factory:
                continue
            event_builder = builder_factory()
            self._bot_client.add_event_handler(handler, event_builder)
            self._bot_handler_refs[hid] = (handler, event_builder)
        logger.debug("Rebuilt custom handlers after unregistering %s", handler_id)

    async def _invoke_unit(self, unit_id: str, message: Message) -> Message:
        event = asyncio.Event()
        self._error_events[unit_id] = event

        q: "InlineResults" = None  # type: ignore  # noqa: F821
        exception: Exception = None

        bot_un = self.bot_username
        if not bot_un:
            raise Exception("Inline bot username is not set")
        if not str(bot_un).startswith("@"):
            bot_un = f"@{bot_un}"

        # Ensure bot client is alive and handlers registered
        if not self.init_complete or not self._bot_client:
            logger.warning("Inline manager not ready, re-registering…")
            with contextlib.suppress(Exception):
                await self.register_manager(ignore_token_checks=True)

        async def result_getter():
            nonlocal unit_id, q
            last_err = None
            # Fast path: no artificial delay — unit is registered before invoke
            for attempt in range(3):
                try:
                    if unit_id not in self._units and attempt:
                        await asyncio.sleep(0.05 * attempt)
                    q = await self._client.inline_query(bot_un, unit_id)
                    if q:
                        return
                    await asyncio.sleep(0.05 * (attempt + 1))
                except Exception as e:
                    last_err = e
                    logger.debug("inline_query attempt %s failed: %s", attempt, e)
                    await asyncio.sleep(0.05 * (attempt + 1))
            if last_err:
                logger.warning("inline_query failed: %s", last_err)

        async def event_poller():
            nonlocal exception
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(event.wait(), timeout=4)
            if self._error_events.get(unit_id):
                exception = self._error_events[unit_id]

        result_getter_task = asyncio.ensure_future(result_getter())
        event_poller_task = asyncio.ensure_future(event_poller())

        _, pending = await asyncio.wait(
            [result_getter_task, event_poller_task],
            return_when=asyncio.FIRST_COMPLETED,
        )

        for task in pending:
            task.cancel()

        self._error_events.pop(unit_id, None)

        if exception:
            raise exception  # skipcq: PYL-E0702

        if not q:
            logger.warning(
                "No query results for unit=%s bot=%s init=%s units=%s",
                unit_id,
                bot_un,
                self.init_complete,
                unit_id in self._units,
            )
            # Only touch BotFather if we have never confirmed inline mode for this bot.
            # A single empty unit result is NOT proof that inline is disabled.
            with contextlib.suppress(Exception):
                flag_key = f"inline_mode_ok_{str(bot_un).lstrip('@')}"
                already_ok = bool(self._db.get("hikkari.inline", flag_key, False))
                if not already_ok:
                    await self.ensure_bot_inline_enabled(force=False)
                    await asyncio.sleep(0.3)
                    q = await self._client.inline_query(bot_un, unit_id)
            if not q:
                raise Exception("No query results")

        return await q[0].click(
            utils.get_chat_id(message) if isinstance(message, Message) else message,
            reply_to=(
                message.reply_to_msg_id if isinstance(message, Message) else None
            ),
        )
