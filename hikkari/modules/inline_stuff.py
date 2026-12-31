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
import os
import sys
import re
import string
import random

from hikkaritl.tl.types import Message

from .. import loader, utils
from ..inline.types import BotInlineMessage, InlineCall


@loader.tds
class InlineStuff(loader.Module):
    """Provides support for inline stuff"""

    strings = {
        "name": "InlineStuff",
        "yesbot_doc": "Create inline bot via BotFather",
        "nobot_doc": "Skip inline bot",
        "ch_bot_token_doc": "<token> — set custom inline bot token",
        "ch_hikkari_bot_doc": "Change inline bot username",
        "set_logs_group_doc": "<id|@chat> — private logs/backups group",
    }
    strings_ru = {
        "name": "InlineStuff",
        "yesbot_doc": "Создать inline-бота через @BotFather",
        "nobot_doc": "Отключить inline-бота",
        "ch_bot_token_doc": "<token> — указать токен inline-бота",
        "ch_hikkari_bot_doc": "Изменить юзернейм inline-бота",
        "set_logs_group_doc": "<id|@chat> — группа логов и бэкапов (private)",
    }
    strings_ua = {
        "name": "InlineStuff",
        "yesbot_doc": "Створити inline-бота через @BotFather",
        "nobot_doc": "Вимкнути inline-бота",
        "ch_bot_token_doc": "<token> — вказати токен inline-бота",
        "ch_hikkari_bot_doc": "Змінити юзернейм inline-бота",
        "set_logs_group_doc": "<id|@chat> — група логів і бекапів (private)",
    }


    async def _restart_userbot(self, message: Message = None):
        with contextlib.suppress(Exception):
            if hasattr(self, "_db") and hasattr(self._db, "save"):
                self._db.save()
        upd = None
        with contextlib.suppress(Exception):
            upd = self.lookup("Updater")
        if message is not None and upd is not None:
            await upd.restart_common(message)
            return
        import asyncio
        with contextlib.suppress(Exception):
            await asyncio.sleep(0.4)
        os.execl(sys.executable, sys.executable, "-m", "hikkari", *sys.argv[1:])


    @loader.watcher(
        "out",
        "only_inline",
        contains="This message will be deleted automatically",
    )
    async def watcher(self, message: Message):
        if message.via_bot_id == self.inline.bot_id:
            await message.delete()

    @loader.watcher("out", "only_inline", contains="Opening gallery...")
    async def gallery_watcher(self, message: Message):
        if message.via_bot_id != self.inline.bot_id:
            return

        id_ = re.search(r"#id: ([a-zA-Z0-9]+)", message.raw_text)[1]

        await message.delete()

        m = await message.respond("<emoji document_id=5283176512747507510>✨</emoji>", reply_to=utils.get_topic(message))

        await self.inline.gallery(
            message=m,
            next_handler=self.inline._custom_map[id_]["handler"],
            caption=self.inline._custom_map[id_].get("caption", ""),
            force_me=self.inline._custom_map[id_].get("force_me", False),
            disable_security=self.inline._custom_map[id_].get(
                "disable_security", False
            ),
            silent=True,
        )

    async def _check_bot(self, username: str) -> bool:
        if await self.inline._check_bot(username):
            return True

        try:
            await self._client.get_entity(username)
            return False
        except Exception:
            return True

    @loader.command()
    async def ch_hikkari_bot(self, message: Message):
        """Изменить юзернейм inline-бота / change inline bot username"""
        args = utils.get_args_raw(message).strip("@")

        if not args:
            from .. import main

            uid = utils.rand(7)
            genran = "".join(random.choice(main.LATIN_MOCK))
            args = f"{genran}_{uid}_bot"

        if (
            not args.lower().endswith("bot")
            or len(args) <= 4
            or any(
                litera not in (string.ascii_letters + string.digits + "_")
                for litera in args
            )
        ):
            await utils.answer(message, self.strings["bot_username_invalid"])
            return

        try:
            await self._client.get_entity(f"@{args}")
        except ValueError:
            pass
        else:
            if not await self._check_bot(args):
                await utils.answer(message, self.strings["bot_username_occupied"])
                return

        self._db.set("hikkari.inline", "custom_bot", args)
        self._db.set("hikkari.inline", "bot_token", None)
        await utils.answer(message, self.strings["bot_updated"])

    @loader.command()
    async def ch_bot_token(self, message: Message):
        """<token> — токен inline-бота / set custom inline bot token"""
        args = utils.get_args_raw(message)
        if not args or not re.match(r"[0-9]{8,10}:[a-zA-Z0-9_-]{35,}", args):
            await utils.answer(message, self.strings["token_invalid"])
            return
        from ..inline.token_obtainment import _persist_bot_token, _dead_bots

        args = args.strip()
        _persist_bot_token(self._db, args, tg_id=self.tg_id)
        with contextlib.suppress(Exception):
            dead = _dead_bots(self._db)
            if dead.pop(args.split(":", 1)[0], None) is not None:
                self._db.set("hikkari.inline", "dead_bots", dead)
        self._db.set("hikkari.inline", "skip_inline", False)
        self._db.set("hikkari.inline", "allow_auto_create", False)
        self._db.set("hikkari.inline", "setup_prompted", True)
        self._db.set("hikkari.inline", "owner_id", int(self.tg_id))
        self._db.save()
        await self._restart_userbot(message)

    @loader.command()
    async def yesbot(self, message: Message):
        """Создать inline-бота через @BotFather / create inline bot via BotFather"""
        self._db.set("hikkari.inline", "skip_inline", False)
        self._db.set("hikkari.inline", "allow_auto_create", True)
        self._db.set("hikkari.inline", "setup_prompted", True)
        self._db.set("hikkari.inline", "bot_token", None)
        with contextlib.suppress(Exception):
            from ..inline.token_obtainment import _token_backup_path
            _token_backup_path().unlink(missing_ok=True)
        with contextlib.suppress(Exception):
            self._db.save()

        await utils.answer(message, self.strings["yesbot_ok"])

        try:
            im = self.inline
            prev_token = im._token or im._db.get("hikkari.inline", "bot_token", None)
            ok = await im._create_bot()
            if ok and im._db.get("hikkari.inline", "bot_token"):
                im._token = im._db.get("hikkari.inline", "bot_token")
                await utils.answer(message, self.strings["yesbot_created"])
                await self._restart_userbot(message)
                return

            ok = await im._assert_token(create_new_if_needed=True)
            if ok and im._db.get("hikkari.inline", "bot_token"):
                await utils.answer(message, self.strings["yesbot_ready"])
                await self._restart_userbot(message)
                return

            prefix = self.get_prefix()
            await utils.answer(message, self.strings["yesbot_fail"].format(prefix))
        except Exception as e:
            import logging
            logging.getLogger(__name__).exception("yesbot create failed")
            prefix = self.get_prefix()
            await utils.answer(
                message,
                self.strings["yesbot_error"].format(
                    utils.escape_html(str(e)[:200]), prefix
                ),
            )


    @loader.command()
    async def nobot(self, message: Message):
        """Отключить inline-бота / skip inline bot"""
        self._db.set("hikkari.inline", "skip_inline", True)
        self._db.set("hikkari.inline", "allow_auto_create", False)
        self._db.set("hikkari.inline", "setup_prompted", True)
        # Keep bot_token in DB/files for restore without BotFather
        await utils.answer(
            message,
            self.strings["nobot_ok"].format(self.get_prefix(), self.get_prefix()),
        )
        await self._restart_userbot(message)



    @loader.command()
    async def set_logs_group(self, message: Message):
        """<id|@chat> — группа логов/бэкапов (private, owner/full admin) / logs group"""
        import logging
        from hikkaritl.tl.functions.channels import EditTitleRequest, ToggleForumRequest, GetParticipantRequest
        from hikkaritl.tl.types import Channel, ChannelParticipantCreator, ChannelParticipantAdmin
        from hikkaritl.errors.rpcerrorlist import UserNotParticipantError

        logger = logging.getLogger(__name__)
        args = utils.get_args_raw(message).strip()
        if not args:
            await utils.answer(
                message,
                "<emoji document_id=5436113877181941026>❓</emoji> "
                + self.strings.get(
                    "logs_usage",
                    "<code>{}set_logs_group &lt;id|@chat&gt;</code> — private logs group",
                ).format(self.get_prefix()),
            )
            return

        try:
            peer = int(args) if args.lstrip("-").isdigit() else args
            entity = await self._client.get_entity(peer)
        except Exception as e:
            await utils.answer(
                message,
                self.strings.get("logs_not_found", "<emoji document_id=5447644880824181073>⚠️</emoji> Not found: <code>{}</code>").format(utils.escape_html(str(e)[:120])),
            )
            return

        if not isinstance(entity, Channel) or not entity.megagroup:
            await utils.answer(
                message,
                self.strings.get("logs_need_supergroup", "<emoji document_id=5447644880824181073>⚠️</emoji> Need a private <b>supergroup</b>"),
            )
            return

        if getattr(entity, "username", None):
            await utils.answer(
                message,
                self.strings.get("logs_need_private", "<emoji document_id=5447644880824181073>⚠️</emoji> Group must be <b>private</b>"),
            )
            return

        try:
            part = await self._client(GetParticipantRequest(entity, "me"))
            p = part.participant
        except UserNotParticipantError:
            await utils.answer(
                message,
                self.strings.get("logs_join_first", "<emoji document_id=5447644880824181073>⚠️</emoji> Join the group first"),
            )
            return
        except Exception as e:
            await utils.answer(
                message,
                self.strings["logs_rights_check"].format(utils.escape_html(str(e)[:100])),
            )
            return

        ok_rights = False
        if isinstance(p, ChannelParticipantCreator):
            ok_rights = True
        elif isinstance(p, ChannelParticipantAdmin) and p.admin_rights:
            r = p.admin_rights
            ok_rights = bool(
                r.change_info and r.delete_messages and r.ban_users
                and r.invite_users and r.pin_messages and r.add_admins
                and (r.manage_topics is None or r.manage_topics)
            )

        if not ok_rights:
            await utils.answer(
                message,
                self.strings.get("logs_need_admin", "<emoji document_id=5447644880824181073>⚠️</emoji> Need owner or full admin"),
            )
            return

        try:
            if not getattr(entity, "forum", False):
                await self._client(ToggleForumRequest(channel=entity, enabled=True))
                entity = await self._client.get_entity(entity)
        except Exception as e:
            logger.warning("ToggleForum failed: %s", e)

        try:
            await self._client(EditTitleRequest(channel=entity, title="Hikkari"))
        except Exception as e:
            logger.warning("EditTitle: %s", e)

        try:
            from pathlib import Path
            from ..utils.other import ensure_builtin_asset
            from ..utils.entity import set_avatar
            av = ensure_builtin_asset("bot_avatar.png") or ensure_builtin_asset("11168.png")
            if av and Path(av).is_file():
                await set_avatar(self._client, entity, str(av))
        except Exception as e:
            logger.warning("set_avatar logs group: %s", e)

        chat_id = utils.get_entity_id(entity)
        self._db.set("hikkari.main", "logchat", chat_id)
        self._db.set("hikkari.main", "content_channel", chat_id)
        self._db.set("hikkari.inline", "logs_group", chat_id)
        with contextlib.suppress(Exception):
            self._db.save()

        await utils.answer(
            message,
            self.strings.get("logs_ok", "<emoji document_id=5256182535917940722>⤵️</emoji> <b>Group linked</b>\nID: <code>{}</code>").format(chat_id),
        )


    async def bot_watcher(self, message: BotInlineMessage):
        match message.text:
            case "/start":
                await message.answer(self.strings["this_is_hikkari"].format(
                        (
                            "<tg-emoji emoji-id=5463379725441341739>✨</tg-emoji>"
                            if self._client.hikkari_me.premium is True
                            else "<emoji document_id=5283176512747507510>✨</emoji>"
                        ),
                        utils.get_platform_emoji(premium=True) if getattr(self._client.hikkari_me, "premium", False) else "✨ Hikkari",
                    ),
                    reply_markup=self.inline.generate_markup(
                        markup_obj=[
                            [
                                {
                                    "text": "GitHub",
                                    "url": "https://github.com/Wers1xx/Hikkari",
                                    "emoji_id": "5231065262228250587",
                                }
                            ],
                            [
                                {
                                    "text": self.strings["support_chat_caption"],
                                    "url": "https://t.me/Hikkari_talks",
                                    "emoji_id": "5363805650327450240",
                                }
                            ],
                        ]
                    ),
                )
            case "/profile":
                if message.from_user.id != self.client.tg_id:
                    pass
                else:
                    await message.answer(self.strings["profile_cmd"].format(
                            prefix=self.get_prefix(),
                            ram_usage=utils.get_ram_usage(),
                            cpu_usage=utils.get_cpu_usage(),
                            host=utils.get_named_platform(),
                        ),
                        reply_markup=self.inline.generate_markup(
                            markup_obj=[
                                [
                                    {
                                        "text": "Restart",
                                        "callback": self.restart,
                                        "style": "primary",
                                        "args": (message,),
                                        "emoji_id": "5873204392429096339",
                                    }
                                ],
                                [
                                    {
                                        "text": "Reset prefix",
                                        "callback": self.reset_prefix,
                                        "style": "primary",
                                        "args": (message,),
                                        "emoji_id": "5870903672937911120",
                                    }
                                ],
                            ]
                        ),
                    )
            case _:
                return

    async def restart(self, call: InlineCall, message):
        await call.edit(self.strings["restart"])
        await self.invoke("restart", "-f", message=message, peer=self.inline.bot_id)

    async def reset_prefix(self, call: InlineCall, message):
        await message.answer(self.strings["prefix_reset"])
        self.db.set("hikkari.main", "command_prefix", ".")
