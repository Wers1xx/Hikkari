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
import datetime
import io
import logging
logger = logging.getLogger(__name__)
import os
import shutil
import re
import time
import zipfile
import orjson

from pathlib import Path

from hikkaritl.tl.types import Message

from .. import loader, main, utils
from .._internal import restart
from ..inline.types import BotInlineCall, InlineCall

logger = logging.getLogger(__name__)

_REQUIRES_RE = re.compile(
    r"(?im)^(?:\s*#\s*(?:meta\s+)?requires\s*:\s*|\s*#\s*requires\s*:\s*)(.+)$"
)


_FOREIGN_PREFIXES = (
    "hikka.",
    "heroku.",
    "legacy.",
    "geektg.",
    "friendly-telegram.",
    "friendly_telegram.",
)

_MOD_ID_RE = re.compile(r"^(?P<base>.+?)_(?P<id>\d{5,})\.py$")


def _retarget_module_name(name: str, tg_id) -> str:
    """Hikka/Heroku/Legacy store externals as `Class_<account id>.py`.

    Re-bind such a file to *this* account, otherwise the loader skips it as
    "bound to another account" after a restore on a different account.
    """
    m = _MOD_ID_RE.match(name)
    if not m:
        return name
    return f"{m.group('base')}_{tg_id}.py"



def _collect_requires_from_text(text: str) -> set:
    found = set()
    for m in _REQUIRES_RE.finditer(text or ""):
        for part in re.split(r"[,;\s]+", m.group(1).strip()):
            part = part.strip().strip("'\"")
            if part and not part.startswith("http") and "/" not in part:
                found.add(part)
    return found


def _collect_requires_from_paths(paths) -> list:
    found = set()
    for p in paths:
        try:
            text = Path(p).read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        found |= _collect_requires_from_text(text)
    return sorted(found)


async def _pip_install_requirements(req_text: str) -> str:
    req_text = (req_text or "").strip()
    if not req_text:
        return ""
    import sys
    import tempfile

    lines = [
        ln.strip()
        for ln in req_text.splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    if not lines:
        return ""
    with tempfile.NamedTemporaryFile(
        "w", suffix=".txt", delete=False, encoding="utf-8"
    ) as tf:
        tf.write(chr(10).join(lines) + chr(10))
        req_path = tf.name
    try:
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "-q",
            "-r",
            req_path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=180)
        text = (out or b"").decode(errors="replace")[-800:]
        return "pip exit=%s\n%s" % (proc.returncode, text)
    except Exception as e:
        return "pip failed: %s" % e
    finally:
        with contextlib.suppress(Exception):
            Path(req_path).unlink()


def _write_requirements_into_zip(zipf, tg_id: int) -> None:
    try:
        mod_paths = []
        for root, _, files in os.walk(loader.LOADED_MODULES_DIR):
            for file in files:
                if file.endswith("%s.py" % tg_id):
                    mod_paths.append(os.path.join(root, file))
        reqs = _collect_requires_from_paths(mod_paths)
        if reqs:
            body = "# auto-collected from loaded modules" + chr(10) + chr(10).join(reqs) + chr(10)
            zipf.writestr("requirements.txt", body)
    except Exception:
        logger.debug("requirements collect failed", exc_info=True)


@loader.tds
class HikkariBackupMod(loader.Module):
    """Handles database and modules backups"""

    strings = {"name": "HikkariBackup"}


    def _peer_channel(self):
        """Full peer id for content channel or None."""
        cid = getattr(self, "_content_channel_id", None)
        if not cid:
            return None
        try:
            return int(f"-100{cid}")
        except (TypeError, ValueError):
            return None

    async def client_ready(self):
        if not getattr(self, "inline", None) or not getattr(self.inline, "bot", None):
            return
        if not self.get("period"):
            await self.inline.bot.send_message(self.tg_id, self.strings["period"],
                reply_markup=self.inline.generate_markup(
                    utils.chunks(
                        [
                            {
                                "text": f"🕰 {i} h",
                                "callback": self._set_backup_period,
                                "args": (i,),
                            }
                            for i in [1, 2, 4, 6, 8, 12, 24, 48, 168]
                        ],
                        3,
                    )
                    + [
                        [
                            {
                                "text": "🚫 Never",
                                "callback": self._set_backup_period,
                                "args": (0,),
                            }
                        ]
                    ]
                ),
            )

        self._content_channel_id = await utils.wait_for_content_channel(self._db)
        if not self._content_channel_id:
            logger.warning("No content channel — backup/log channel unavailable")
            return

    async def _set_backup_period(self, call: BotInlineCall, value: int):
        if not value:
            self.set("period", "disabled")
            await self.inline.bot(
                call.answer(
                    self.strings["never_bot"].format(prefix=self.get_prefix()),
                    show_alert=True,
                )
            )
            await call.delete()
            return

        self.set("period", value * 60 * 60)
        self.set("last_backup", round(time.time()))

        await self.inline.bot(
            call.answer(
                self.strings["saved_bot"].format(prefix=self.get_prefix()),
                show_alert=True,
            )
        )
        await call.delete()

    @loader.command()
    async def set_backup_period(self, message: Message):
        """[time] | set your backup bd period"""
        if (
            not (args := utils.get_args_raw(message))
            or not args.isdigit()
            or int(args) not in range(200)
        ):
            await utils.answer(message, self.strings["invalid_args"])
            return

        if not int(args):
            self.set("period", "disabled")
            await utils.answer(
                message,
                f"<b>{self.strings['never'].format(prefix=self.get_prefix())}</b>",
            )
            return

        period = int(args) * 60 * 60
        self.set("period", period)
        self.set("last_backup", round(time.time()))
        await utils.answer(
            message, f"<b>{self.strings['saved'].format(prefix=self.get_prefix())}</b>"
        )

    @loader.loop(interval=1, autostart=True)
    async def handler(self):
        try:
            if self.get("period") == "disabled":
                raise loader.StopLoop

            if not self.get("period"):
                await asyncio.sleep(3)
                return

            if not self.get("last_backup"):
                self.set("last_backup", round(time.time()))
                await asyncio.sleep(self.get("period"))
                return

            await asyncio.sleep(
                self.get("last_backup") + self.get("period") - time.time()
            )

            db = io.BytesIO(
                orjson.dumps(
                    self._db, option=orjson.OPT_INDENT_2 | orjson.OPT_NON_STR_KEYS
                )
            )
            db.name = "db.json"

            mods = io.BytesIO()
            with zipfile.ZipFile(mods, "w", zipfile.ZIP_DEFLATED) as zipf:
                for root, _, files in os.walk(loader.LOADED_MODULES_DIR):
                    for file in files:
                        if file.endswith(f"{self.tg_id}.py"):
                            with open(os.path.join(root, file), "rb") as f:
                                zipf.writestr(file, f.read())
                zipf.writestr(
                    "db_mods.json",
                    orjson.dumps(
                        self.lookup("LoaderMod").get("loaded_modules", {}),
                        option=orjson.OPT_INDENT_2 | orjson.OPT_NON_STR_KEYS,
                    ),
                )

            mods.seek(0)
            mods.name = "mods.zip"

            archive = io.BytesIO()
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("db.json", db.getvalue())
                z.writestr("mods.zip", mods.getvalue())

            archive.name = f"backup-{datetime.datetime.now():%d-%m-%Y-%H-%M}.backup"

            backup_topic_id = await utils.get_topic_id(self._db, "Backups")
            if not backup_topic_id:
                logger.error("Backups topic not found in database")
                return

            peer = self._peer_channel()
            if not peer:
                logger.warning("No content channel peer — skip bot send")
                return
            await self.inline.bot.send_document(
                peer,
                archive,
                reply_markup=self.inline.generate_markup(
                    [
                        [
                            {
                                "text": "↪️ Restore this",
                                "data": "hikkari/backupall/restore/confirm",
                            }
                        ]
                    ]
                ),
                message_thread_id=backup_topic_id,
            )

            self.set("last_backup", round(time.time()))
        except loader.StopLoop:
            raise
        except Exception:
            logger.exception("HikkariBackup failed")
            await asyncio.sleep(60)

    @loader.callback_handler()
    async def restore(self, call: BotInlineCall):
        if not call.data.startswith("hikkari/backupall/restore"):
            return

        if call.data == "hikkari/backupall/restore/confirm":
            await utils.answer(
                call,
                "<emoji document_id=5436113877181941026>❓</emoji> <b>Are you sure?</b>",
                reply_markup={
                    "text": "⤵️ Yes",
                    "data": "hikkari/backupall/restore",
                },
            )
            return

        try:
            file = await (
                await self._client.get_messages(
                    self._content_channel_id, ids=[call.message.message_id]
                )
            )[0].download_media(bytes)

            with zipfile.ZipFile(io.BytesIO(file)) as zf:
                db_data, db_mods, mod_files, req_text = self._extract_db_and_mods_from_zip(zf)
            db_data = self._protect_local_runtime(db_data)

            if not self._db.process_db_autofix(db_data):
                raise RuntimeError("Attempted to restore broken database")

            self._db.clear()
            self._db.update(**db_data)
            self._db.save()

            if isinstance(db_mods, dict):
                self.lookup("LoaderMod").set("loaded_modules", db_mods)

            for name, content in mod_files.items():
                (loader.LOADED_MODULES_PATH / _retarget_module_name(name, self.tg_id)).write_bytes(content)

            with contextlib.suppress(Exception):
                if req_text:
                    log = await _pip_install_requirements(req_text)
                    if log:
                        logger.info("backup restore pip: %s", log)

            await self.inline.bot(
                call.answer(self.strings["all_restored_bot"], show_alert=True)
            )
            await self.invoke("restart", "-f", peer=call.message.chat.id)
        except Exception:
            logger.exception("Restore from backupall failed")
            await self.inline.bot(
                call.answer(self.strings["reply_to_file"], show_alert=True)
            )

    def _convert(self, backup: str):
        """Convert foreign userbot DB dumps (Hikka / Heroku / Legacy) to Hikkari format."""
        fixed = backup
        # Order matters: more specific first
        replacements = (
            (r'"geektg\.', r'"hikkari.'),
            (r'"friendly-telegram\.', r'"hikkari.'),
            (r'"friendly_telegram\.', r'"hikkari.'),
            (r"(heroku\.)(\S+\":)", r"hikkari.\2"),
            (r"(legacy\.)(\S+\":)", r"hikkari.\2"),
            (r"(hikka\.)(\S+\":)", r"hikkari.\2"),
            # also plain package keys without trailing quote pattern variants
            (r'"heroku\.', r'"hikkari.'),
            (r'"legacy\.', r'"hikkari.'),
            (r'"hikka\.', r'"hikkari.'),
        )
        for pattern, repl in replacements:
            fixed = re.sub(pattern, repl, fixed)
        txt = io.BytesIO(fixed.encode())
        txt.name = f"db-converted-{datetime.datetime.now():%d-%m-%Y-%H-%M}.json"
        return txt

    @staticmethod
    def _is_foreign_backup(raw: str) -> bool:
        """Detect Hikka / Heroku / Legacy database dumps."""
        return bool(
            re.search(r'"(hikka|heroku|legacy|geektg|friendly[-_]telegram)\.[^"]+"\s*:', raw)
            or re.search(r'"(hikka|heroku|legacy|geektg|friendly[-_]telegram)\.', raw)
        )

    @staticmethod
    def _message_id(message) -> int:
        return getattr(message, "message_id", getattr(message, "id"))

    async def convert(self, call: BotInlineCall, ans, file):
        match ans:
            case "y":
                await utils.answer(call, self.strings["converting_db"])
                backup = self._convert(file)
                await utils.answer_file(
                    call,
                    backup,
                    caption=self.strings["backup_caption"].format(
                        prefix=utils.escape_html(self.get_prefix())
                    ),
                )
            case _:
                await utils.answer(
                    call,
                    self.strings["advice_converting"],
                    reply_markup=[[{"text": "⬇️ Close", "action": "close"}]],
                )

    @loader.command()
    async def backupdb(self, message: Message):
        txt = io.BytesIO(
            orjson.dumps(self._db, option=orjson.OPT_INDENT_2 | orjson.OPT_NON_STR_KEYS)
        )
        txt.name = f"db-backup-{datetime.datetime.now():%d-%m-%Y-%H-%M}.json"

        if not getattr(self, "_content_channel_id", None):
            self._content_channel_id = await utils.wait_for_content_channel(self._db)
        if not self._content_channel_id:
            logger.warning("No content channel — backup/log channel unavailable")
            return


        backup_topic_id = await utils.get_topic_id(self._db, "Backups")
        if not backup_topic_id:
            logger.error("Backups topic not found in database")
            await utils.answer(message, self.strings["backup_sent"])
            return

        peer = self._peer_channel()
        if not peer:
            logger.warning("No content channel peer — skip bot send")
            return
        backup_msg = await self.inline.bot.send_document(
            peer,
            txt,
            caption=self.strings["backup_caption"].format(
                prefix=utils.escape_html(self.get_prefix())
            ),
            message_thread_id=backup_topic_id,
        )

        await utils.answer(
            message,
            self.strings["backup_sent"].format(
                f"https://t.me/c/{self._content_channel_id}/{backup_topic_id}/{self._message_id(backup_msg)}"
            ),
        )

    @loader.command()
    async def restoredb(self, message: Message):
        if not (reply := await message.get_reply_message()) or not reply.media:
            await utils.answer(
                message,
                self.strings["reply_to_file"],
            )
            return

        file = await reply.download_media(bytes)
        try:

            decoded_text = orjson.loads(file.decode())

        except UnicodeDecodeError:
            await utils.answer(
                message, self.strings["probably_zip"].format(self.get_prefix())
            )
            return
        raw_text = file.decode()
        if self._is_foreign_backup(raw_text):
            # Hikka / Heroku / Legacy / GeekTG dump: convert silently, keep data
            decoded_text = orjson.loads(self._convert(raw_text).getvalue().decode())
        decoded_text = self._protect_local_runtime(self._normalize_db_dict(decoded_text))

        if not self._db.process_db_autofix(decoded_text):
            raise RuntimeError("Attempted to restore broken database")

        self._db.clear()
        self._db.update(**decoded_text)
        self._db.save()

        await utils.answer(message, self.strings["db_restored"])
        await self.invoke("restart", "-f", peer=message.peer_id)

    @loader.command()
    async def backupmods(self, message: Message):
        mods_quantity = len(self.lookup("LoaderMod").get("loaded_modules", {}))

        result = io.BytesIO()
        result.name = "mods.zip"

        db_mods = orjson.dumps(
            self.lookup("LoaderMod").get("loaded_modules", {}),
            option=orjson.OPT_INDENT_2 | orjson.OPT_NON_STR_KEYS,
        )

        with zipfile.ZipFile(result, "w", zipfile.ZIP_DEFLATED) as zipf:
            for root, _, files in os.walk(loader.LOADED_MODULES_DIR):
                for file in files:
                    if file.endswith(f"{self.tg_id}.py"):
                        with open(os.path.join(root, file), "rb") as f:
                            zipf.writestr(file, f.read())
                            mods_quantity += 1

            zipf.writestr("db_mods.json", db_mods)
            _write_requirements_into_zip(zipf, self.tg_id)

        archive = io.BytesIO(result.getvalue())
        archive.name = f"mods-{datetime.datetime.now():%d-%m-%Y-%H-%M}.zip"

        if not getattr(self, "_content_channel_id", None):
            self._content_channel_id = await utils.wait_for_content_channel(self._db)
        if not self._content_channel_id:
            logger.warning("No content channel — backup/log channel unavailable")
            return


        backup_topic_id = await utils.get_topic_id(self._db, "Backups")
        if not backup_topic_id:
            logger.error("Backups topic not found in database")
            await utils.answer_file(
                message,
                archive,
                caption=self.strings["modules_backup"].format(
                    mods_quantity,
                    utils.escape_html(self.get_prefix()),
                ),
            )
            return

        peer = self._peer_channel()
        if not peer:
            logger.warning("No content channel peer — skip bot send")
            return
        backup_msg = await self.inline.bot.send_document(
            peer,
            archive,
            caption=self.strings["modules_backup"].format(
                mods_quantity,
                utils.escape_html(self.get_prefix()),
            ),
            message_thread_id=backup_topic_id,
        )

        await utils.answer(
            message,
            self.strings["backup_sent"].format(
                f"https://t.me/c/{self._content_channel_id}/{backup_topic_id}/{self._message_id(backup_msg)}"
            ),
        )

    @loader.command()
    async def restoremods(self, message: Message):
        if not (reply := await message.get_reply_message()) or not reply.media:
            await utils.answer(message, self.strings["reply_to_file"])
            return

        file = await reply.download_media(bytes)
        try:
            decoded_text = orjson.loads(file.decode())
        except Exception:
            try:
                file = io.BytesIO(file)
                file.name = "mods.zip"

                with zipfile.ZipFile(file) as zf:
                    with zf.open("db_mods.json", "r") as modules:
                        db_mods = orjson.loads(modules.read().decode())
                        if isinstance(db_mods, dict) and all(
                            (
                                isinstance(key, str)
                                and isinstance(value, str)
                                and utils.check_url(value)
                            )
                            for key, value in db_mods.items()
                        ):
                            self.lookup("LoaderMod").set("loaded_modules", db_mods)

                    for name in zf.namelist():
                        base = Path(name).name
                        if base in {"db_mods.json", "requirements.txt"} or not base.endswith(
                            ".py"
                        ):
                            continue

                        path = loader.LOADED_MODULES_PATH / _retarget_module_name(base, self.tg_id)
                        with zf.open(name, "r") as module:
                            path.write_bytes(module.read())
                    if "requirements.txt" in zf.namelist():
                        with contextlib.suppress(Exception):
                            req_body = zf.read("requirements.txt").decode(errors="replace")
                            log = await _pip_install_requirements(req_body)
                            if log:
                                logger.info("restoremods pip: %s", log)
            except Exception:
                logger.exception("Unable to restore modules")
                await utils.answer(message, self.strings["reply_to_file"])
                return
        else:
            if not isinstance(decoded_text, dict) or not all(
                isinstance(key, str) and isinstance(value, str)
                for key, value in decoded_text.items()
            ):
                raise RuntimeError("Invalid backup")

            self.lookup("LoaderMod").set("loaded_modules", decoded_text)

        await utils.answer(message, self.strings["mods_restored"])
        await self.invoke("restart", "-f", peer=message.peer_id)

    @loader.command()
    async def backupall(self, message: Message):
        db = io.BytesIO(
            orjson.dumps(self._db, option=orjson.OPT_INDENT_2 | orjson.OPT_NON_STR_KEYS)
        )
        db.name = "db.json"

        mods = io.BytesIO()
        with zipfile.ZipFile(mods, "w", zipfile.ZIP_DEFLATED) as zipf:
            for root, _, files in os.walk(loader.LOADED_MODULES_DIR):
                for file in files:
                    if file.endswith(f"{self.tg_id}.py"):
                        with open(os.path.join(root, file), "rb") as f:
                            zipf.writestr(file, f.read())
            zipf.writestr(
                "db_mods.json",
                orjson.dumps(
                    self.lookup("LoaderMod").get("loaded_modules", {}),
                    option=orjson.OPT_INDENT_2 | orjson.OPT_NON_STR_KEYS,
                ),
            )
            _write_requirements_into_zip(zipf, self.tg_id)

        mods.seek(0)
        mods.name = "mods.zip"

        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("db.json", db.getvalue())
            z.writestr("mods.zip", mods.getvalue())

        archive.name = f"hikkari-{datetime.datetime.now():%d-%m-%Y-%H-%M}.backup"

        backup_topic_id = await utils.get_topic_id(self._db, "Backups")
        if not backup_topic_id:
            logger.error("Backups topic not found in database")
            await utils.answer(
                message,
                "<b>Backups topic not found in database. Please run quickstart to create it.</b>",
            )
            return

        peer = self._peer_channel()
        if not peer:
            logger.warning("No content channel peer — skip bot send")
            return
        backup_msg = await self.inline.bot.send_document(
            peer,
            archive,
            caption=self.strings["backupall_info"].format(
                prefix=utils.escape_html(self.get_prefix()),
            ),
            reply_markup=self.inline.generate_markup(
                [
                    [
                        {
                            "text": "↪️ Restore this",
                            "data": "hikkari/backupall/restore/confirm",
                        },
                    ],
                ],
            ),
            message_thread_id=backup_topic_id,
        )

        await utils.answer(
            message,
            self.strings["backupall_sent"].format(
                f"https://t.me/c/{self._content_channel_id}/{backup_topic_id}/{self._message_id(backup_msg)}"
            ),
        )

    def _normalize_db_dict(self, db_data: dict) -> dict:
        """Convert foreign package keys inside a loaded DB dict to hikkari.*"""
        if not isinstance(db_data, dict):
            return {}
        out = {}
        for key, value in db_data.items():
            new_key = key
            if isinstance(key, str):
                for prefix in _FOREIGN_PREFIXES:
                    if key.startswith(prefix):
                        new_key = "hikkari." + key[len(prefix) :]
                        break
            out[new_key] = self._scrub_foreign_value(value)
        return out

    def _scrub_foreign_value(self, value):
        """Recursively replace Heroku/Hikka/Legacy branding in strings."""
        if isinstance(value, dict):
            return {self._scrub_foreign_key(k): self._scrub_foreign_value(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self._scrub_foreign_value(v) for v in value]
        if isinstance(value, str):
            s = value
            repl = (
                ("heroku.", "hikkari."),
                ("hikka.", "hikkari."),
                ("legacy.", "hikkari."),
                ("Heroku userbot", "Hikkari userbot"),
                ("Heroku Userbot", "Hikkari Userbot"),
                ("Hikka userbot", "Hikkari userbot"),
                ("Hikka Userbot", "Hikkari Userbot"),
                ("Legacy userbot", "Hikkari userbot"),
                ("Legacy Userbot", "Hikkari Userbot"),
                ("heroku-userbot", "hikkari-userbot"),
                ("hikka-userbot", "hikkari-userbot"),
                ("legacy-userbot", "hikkari-userbot"),
                ("@codrago", "@Wers1xx"),
                ("@Codrago", "@Wers1xx"),
                ("@zetgo", "@Wers1xx"),
                ("@ZetGo", "@Wers1xx"),
                ("@hikariatama", "@Wers1xx"),
                ("github.com/coddrago/Heroku", "github.com/Wers1xx/Hikkari"),
                ("github.com/hikariatama/Hikka", "github.com/Wers1xx/Hikkari"),
                ("herokutl", "hikkaritl"),
                ("heroku_tl", "hikkaritl"),
            )
            for a, b in repl:
                s = s.replace(a, b)
            return s
        return value

    def _scrub_foreign_key(self, key):
        if not isinstance(key, str):
            return key
        for prefix in _FOREIGN_PREFIXES:
            if key.startswith(prefix):
                return "hikkari." + key[len(prefix) :]
        return key

    def _protect_local_runtime(self, db_data: dict) -> dict:
        """Do not overwrite local inline bot, log chat, content channel on restore."""
        if not isinstance(db_data, dict):
            return db_data

        def keep(owner: str, *keys):
            cur = self._db.get(owner, None)
            if not isinstance(cur, dict):
                # flat get API: owner+key
                section = db_data.setdefault(owner, {})
                if not isinstance(section, dict):
                    db_data[owner] = {}
                    section = db_data[owner]
                for k in keys:
                    val = self._db.get(owner, k, None)
                    if val is not None:
                        section[k] = val
                return
            section = db_data.setdefault(owner, {})
            if not isinstance(section, dict):
                db_data[owner] = {}
                section = db_data[owner]
            for k in keys:
                if k in cur and cur[k] is not None:
                    section[k] = cur[k]

        # Inline bot identity
        keep(
            "hikkari.inline",
            "bot_token",
            "bot_username",
            "custom_bot",
            "skip_inline",
            "allow_auto_create",
            "setup_prompted",
        )
        # Content / forums / assets channel
        keep("hikkari.forums", "channel_id", "forums_cache")
        keep("hikkari.main", "logchat", "log_chat", "logs_chat")
        # Logger module may store logchat
        for owner in list(db_data.keys()):
            if not isinstance(owner, str):
                continue
            if owner.endswith(".log") or "logger" in owner.lower() or owner == "hikkari.modules.logger":
                keep(owner, "logchat", "log_chat", "logs_chat")

        # Never import foreign tokens leftover keys
        for fk in ("hikka.inline", "heroku.inline", "legacy.inline"):
            db_data.pop(fk, None)

        return db_data

    def _extract_db_and_mods_from_zip(self, zf: "zipfile.ZipFile"):
        """
        Support Hikkari / Heroku / Legacy combined backups:
        - db.json + mods.zip (nested)
        - database.json
        - flat .py modules + db_mods.json
        """
        names = set(zf.namelist())
        db_data = None
        for candidate in ("db.json", "database.json", "db_backup.json", f"config-{self.tg_id}.json"):
            if candidate in names:
                raw = zf.read(candidate).decode()
                if self._is_foreign_backup(raw):
                    raw = self._convert(raw).getvalue().decode()
                db_data = orjson.loads(raw)
                break

        if db_data is None:
            # maybe only nested structure
            for name in names:
                base_ = Path(name).name
                if (
                    name.endswith("db.json")
                    or name.endswith("database.json")
                    or (base_.startswith(("db-", "db_backup", "config-")) and base_.endswith(".json"))
                ):
                    raw = zf.read(name).decode()
                    if self._is_foreign_backup(raw):
                        raw = self._convert(raw).getvalue().decode()
                    db_data = orjson.loads(raw)
                    break

        if db_data is None:
            raise RuntimeError("No database found in backup archive")

        db_data = self._normalize_db_dict(db_data)

        # Modules: nested mods.zip or flat .py in archive
        mod_files = {}  # name -> bytes
        db_mods = None

        req_text = ""
        if "mods.zip" in names:
            with zipfile.ZipFile(io.BytesIO(zf.read("mods.zip"))) as modzip:
                for name in modzip.namelist():
                    base = Path(name).name
                    if base == "db_mods.json":
                        db_mods = orjson.loads(modzip.read(name).decode())
                    elif base == "requirements.txt":
                        req_text = modzip.read(name).decode(errors="replace")
                    elif base.endswith(".py"):
                        mod_files[base] = modzip.read(name)
        else:
            for name in names:
                base = Path(name).name
                if base == "db_mods.json":
                    db_mods = orjson.loads(zf.read(name).decode())
                elif base == "requirements.txt":
                    req_text = zf.read(name).decode(errors="replace")
                elif base.endswith(".py"):
                    mod_files[base] = zf.read(name)

        return db_data, db_mods, mod_files, req_text

    @loader.command()
    async def restoreall(self, message: Message):
        """Restore full backup (DB + modules) from Hikkari / Heroku / Legacy .backup"""
        if not (reply := await message.get_reply_message()) or not reply.media:
            await utils.answer(message, self.strings["reply_to_file"])
            return

        status_message = await utils.answer(message, self.strings["restoring_backup"])
        file = await reply.download_media(bytes)
        try:
            # Plain JSON DB-only dump
            try:
                raw = file.decode()
                if raw.lstrip().startswith("{") or raw.lstrip().startswith("["):
                    if self._is_foreign_backup(raw):
                        raw = self._convert(raw).getvalue().decode()
                    db_data = self._normalize_db_dict(orjson.loads(raw))
                    db_data = self._protect_local_runtime(db_data)
                    if not self._db.process_db_autofix(db_data):
                        raise RuntimeError("Broken database")
                    self._db.clear()
                    self._db.update(**db_data)
                    self._db.save()
                    await utils.answer(status_message, self.strings["db_restored"])
                    await self.invoke("restart", "-f", peer=message.peer_id)
                    return
            except (UnicodeDecodeError, orjson.JSONDecodeError, ValueError):
                pass

            zipfile_bytes = io.BytesIO(file)
            with zipfile.ZipFile(zipfile_bytes) as zf:
                db_data, db_mods, mod_files, req_text = self._extract_db_and_mods_from_zip(zf)
            db_data = self._protect_local_runtime(db_data)

            if not self._db.process_db_autofix(db_data):
                raise RuntimeError("Attempted to restore broken database")

            self._db.clear()
            self._db.update(**db_data)
            self._db.save()

            if isinstance(db_mods, dict):
                self.lookup("LoaderMod").set("loaded_modules", db_mods)

            for name, content in mod_files.items():
                (loader.LOADED_MODULES_PATH / _retarget_module_name(name, self.tg_id)).write_bytes(content)

            with contextlib.suppress(Exception):
                if req_text:
                    log = await _pip_install_requirements(req_text)
                    if log:
                        logger.info("backup restore pip: %s", log)

            await self.inline.bot(
                call.answer(self.strings["all_restored_bot"], show_alert=True)
            )
            await self.invoke("restart", "-f", peer=call.message.chat.id)
        except Exception:
            logger.exception("Restore from backupall failed")
            await self.inline.bot(
                call.answer(self.strings["reply_to_file"], show_alert=True)
            )

    def _convert(self, backup: str):
        """Convert foreign userbot DB dumps (Hikka / Heroku / Legacy) to Hikkari format."""
        fixed = backup
        # Order matters: more specific first
        replacements = (
            (r'"geektg\.', r'"hikkari.'),
            (r'"friendly-telegram\.', r'"hikkari.'),
            (r'"friendly_telegram\.', r'"hikkari.'),
            (r"(heroku\.)(\S+\":)", r"hikkari.\2"),
            (r"(legacy\.)(\S+\":)", r"hikkari.\2"),
            (r"(hikka\.)(\S+\":)", r"hikkari.\2"),
            # also plain package keys without trailing quote pattern variants
            (r'"heroku\.', r'"hikkari.'),
            (r'"legacy\.', r'"hikkari.'),
            (r'"hikka\.', r'"hikkari.'),
        )
        for pattern, repl in replacements:
            fixed = re.sub(pattern, repl, fixed)
        txt = io.BytesIO(fixed.encode())
        txt.name = f"db-converted-{datetime.datetime.now():%d-%m-%Y-%H-%M}.json"
        return txt

    @staticmethod
    def _is_foreign_backup(raw: str) -> bool:
        """Detect Hikka / Heroku / Legacy database dumps."""
        return bool(
            re.search(r'"(hikka|heroku|legacy|geektg|friendly[-_]telegram)\.[^"]+"\s*:', raw)
            or re.search(r'"(hikka|heroku|legacy|geektg|friendly[-_]telegram)\.', raw)
        )

    @staticmethod
    def _message_id(message) -> int:
        return getattr(message, "message_id", getattr(message, "id"))

    async def convert(self, call: BotInlineCall, ans, file):
        match ans:
            case "y":
                await utils.answer(call, self.strings["converting_db"])
                backup = self._convert(file)
                await utils.answer_file(
                    call,
                    backup,
                    caption=self.strings["backup_caption"].format(
                        prefix=utils.escape_html(self.get_prefix())
                    ),
                )
            case _:
                await utils.answer(
                    call,
                    self.strings["advice_converting"],
                    reply_markup=[[{"text": "⬇️ Close", "action": "close"}]],
                )

    @loader.command()
    async def backupdb(self, message: Message):
        txt = io.BytesIO(
            orjson.dumps(self._db, option=orjson.OPT_INDENT_2 | orjson.OPT_NON_STR_KEYS)
        )
        txt.name = f"db-backup-{datetime.datetime.now():%d-%m-%Y-%H-%M}.json"

        if not getattr(self, "_content_channel_id", None):
            self._content_channel_id = await utils.wait_for_content_channel(self._db)
        if not self._content_channel_id:
            logger.warning("No content channel — backup/log channel unavailable")
            return


        backup_topic_id = await utils.get_topic_id(self._db, "Backups")
        if not backup_topic_id:
            logger.error("Backups topic not found in database")
            await utils.answer(message, self.strings["backup_sent"])
            return

        peer = self._peer_channel()
        if not peer:
            logger.warning("No content channel peer — skip bot send")
            return
        backup_msg = await self.inline.bot.send_document(
            peer,
            txt,
            caption=self.strings["backup_caption"].format(
                prefix=utils.escape_html(self.get_prefix())
            ),
            message_thread_id=backup_topic_id,
        )

        await utils.answer(
            message,
            self.strings["backup_sent"].format(
                f"https://t.me/c/{self._content_channel_id}/{backup_topic_id}/{self._message_id(backup_msg)}"
            ),
        )

    @loader.command()
    async def restoredb(self, message: Message):
        if not (reply := await message.get_reply_message()) or not reply.media:
            await utils.answer(
                message,
                self.strings["reply_to_file"],
            )
            return

        file = await reply.download_media(bytes)
        try:

            decoded_text = orjson.loads(file.decode())

        except UnicodeDecodeError:
            await utils.answer(
                message, self.strings["probably_zip"].format(self.get_prefix())
            )
            return
        raw_text = file.decode()
        if self._is_foreign_backup(raw_text):
            await utils.answer(
                message,
                self.strings["db_warning"],
                reply_markup=[
                    {
                        "text": "👎",
                        "callback": self.convert,
                        "args": (
                            "n",
                            raw_text,
                        ),
                    },
                    {
                        "text": "⤵️",
                        "callback": self.convert,
                        "args": (
                            "y",
                            raw_text,
                        ),
                    },
                ],
            )
            return

        decoded_text = self._protect_local_runtime(self._normalize_db_dict(decoded_text))

        if not self._db.process_db_autofix(decoded_text):
            raise RuntimeError("Attempted to restore broken database")

        self._db.clear()
        self._db.update(**decoded_text)
        self._db.save()

        await utils.answer(message, self.strings["db_restored"])
        await self.invoke("restart", "-f", peer=message.peer_id)

    @loader.command()
    async def backupmods(self, message: Message):
        mods_quantity = len(self.lookup("LoaderMod").get("loaded_modules", {}))

        result = io.BytesIO()
        result.name = "mods.zip"

        db_mods = orjson.dumps(
            self.lookup("LoaderMod").get("loaded_modules", {}),
            option=orjson.OPT_INDENT_2 | orjson.OPT_NON_STR_KEYS,
        )

        with zipfile.ZipFile(result, "w", zipfile.ZIP_DEFLATED) as zipf:
            for root, _, files in os.walk(loader.LOADED_MODULES_DIR):
                for file in files:
                    if file.endswith(f"{self.tg_id}.py"):
                        with open(os.path.join(root, file), "rb") as f:
                            zipf.writestr(file, f.read())
                            mods_quantity += 1

            zipf.writestr("db_mods.json", db_mods)
            _write_requirements_into_zip(zipf, self.tg_id)

        archive = io.BytesIO(result.getvalue())
        archive.name = f"mods-{datetime.datetime.now():%d-%m-%Y-%H-%M}.zip"

        if not getattr(self, "_content_channel_id", None):
            self._content_channel_id = await utils.wait_for_content_channel(self._db)
        if not self._content_channel_id:
            logger.warning("No content channel — backup/log channel unavailable")
            return


        backup_topic_id = await utils.get_topic_id(self._db, "Backups")
        if not backup_topic_id:
            logger.error("Backups topic not found in database")
            await utils.answer_file(
                message,
                archive,
                caption=self.strings["modules_backup"].format(
                    mods_quantity,
                    utils.escape_html(self.get_prefix()),
                ),
            )
            return

        peer = self._peer_channel()
        if not peer:
            logger.warning("No content channel peer — skip bot send")
            return
        backup_msg = await self.inline.bot.send_document(
            peer,
            archive,
            caption=self.strings["modules_backup"].format(
                mods_quantity,
                utils.escape_html(self.get_prefix()),
            ),
            message_thread_id=backup_topic_id,
        )

        await utils.answer(
            message,
            self.strings["backup_sent"].format(
                f"https://t.me/c/{self._content_channel_id}/{backup_topic_id}/{self._message_id(backup_msg)}"
            ),
        )

    @loader.command()
    async def restoremods(self, message: Message):
        if not (reply := await message.get_reply_message()) or not reply.media:
            await utils.answer(message, self.strings["reply_to_file"])
            return

        file = await reply.download_media(bytes)
        try:
            decoded_text = orjson.loads(file.decode())
        except Exception:
            try:
                file = io.BytesIO(file)
                file.name = "mods.zip"

                with zipfile.ZipFile(file) as zf:
                    with zf.open("db_mods.json", "r") as modules:
                        db_mods = orjson.loads(modules.read().decode())
                        if isinstance(db_mods, dict) and all(
                            (
                                isinstance(key, str)
                                and isinstance(value, str)
                                and utils.check_url(value)
                            )
                            for key, value in db_mods.items()
                        ):
                            self.lookup("LoaderMod").set("loaded_modules", db_mods)

                    for name in zf.namelist():
                        base = Path(name).name
                        if base in {"db_mods.json", "requirements.txt"} or not base.endswith(
                            ".py"
                        ):
                            continue

                        path = loader.LOADED_MODULES_PATH / _retarget_module_name(base, self.tg_id)
                        with zf.open(name, "r") as module:
                            path.write_bytes(module.read())
                    if "requirements.txt" in zf.namelist():
                        with contextlib.suppress(Exception):
                            req_body = zf.read("requirements.txt").decode(errors="replace")
                            log = await _pip_install_requirements(req_body)
                            if log:
                                logger.info("restoremods pip: %s", log)
            except Exception:
                logger.exception("Unable to restore modules")
                await utils.answer(message, self.strings["reply_to_file"])
                return
        else:
            if not isinstance(decoded_text, dict) or not all(
                isinstance(key, str) and isinstance(value, str)
                for key, value in decoded_text.items()
            ):
                raise RuntimeError("Invalid backup")

            self.lookup("LoaderMod").set("loaded_modules", decoded_text)

        await utils.answer(message, self.strings["mods_restored"])
        await self.invoke("restart", "-f", peer=message.peer_id)

    @loader.command()
    async def backupall(self, message: Message):
        db = io.BytesIO(
            orjson.dumps(self._db, option=orjson.OPT_INDENT_2 | orjson.OPT_NON_STR_KEYS)
        )
        db.name = "db.json"

        mods = io.BytesIO()
        with zipfile.ZipFile(mods, "w", zipfile.ZIP_DEFLATED) as zipf:
            for root, _, files in os.walk(loader.LOADED_MODULES_DIR):
                for file in files:
                    if file.endswith(f"{self.tg_id}.py"):
                        with open(os.path.join(root, file), "rb") as f:
                            zipf.writestr(file, f.read())
            zipf.writestr(
                "db_mods.json",
                orjson.dumps(
                    self.lookup("LoaderMod").get("loaded_modules", {}),
                    option=orjson.OPT_INDENT_2 | orjson.OPT_NON_STR_KEYS,
                ),
            )
            _write_requirements_into_zip(zipf, self.tg_id)

        mods.seek(0)
        mods.name = "mods.zip"

        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("db.json", db.getvalue())
            z.writestr("mods.zip", mods.getvalue())

        archive.name = f"hikkari-{datetime.datetime.now():%d-%m-%Y-%H-%M}.backup"

        backup_topic_id = await utils.get_topic_id(self._db, "Backups")
        if not backup_topic_id:
            logger.error("Backups topic not found in database")
            await utils.answer(
                message,
                "<b>Backups topic not found in database. Please run quickstart to create it.</b>",
            )
            return

        peer = self._peer_channel()
        if not peer:
            logger.warning("No content channel peer — skip bot send")
            return
        backup_msg = await self.inline.bot.send_document(
            peer,
            archive,
            caption=self.strings["backupall_info"].format(
                prefix=utils.escape_html(self.get_prefix()),
            ),
            reply_markup=self.inline.generate_markup(
                [
                    [
                        {
                            "text": "↪️ Restore this",
                            "data": "hikkari/backupall/restore/confirm",
                        },
                    ],
                ],
            ),
            message_thread_id=backup_topic_id,
        )

        await utils.answer(
            message,
            self.strings["backupall_sent"].format(
                f"https://t.me/c/{self._content_channel_id}/{backup_topic_id}/{self._message_id(backup_msg)}"
            ),
        )

    def _normalize_db_dict(self, db_data: dict) -> dict:
        """Convert foreign package keys inside a loaded DB dict to hikkari.*"""
        if not isinstance(db_data, dict):
            return {}
        out = {}
        for key, value in db_data.items():
            new_key = key
            if isinstance(key, str):
                for prefix in _FOREIGN_PREFIXES:
                    if key.startswith(prefix):
                        new_key = "hikkari." + key[len(prefix) :]
                        break
            out[new_key] = self._scrub_foreign_value(value)
        return out

    def _scrub_foreign_value(self, value):
        """Recursively replace Heroku/Hikka/Legacy branding in strings."""
        if isinstance(value, dict):
            return {self._scrub_foreign_key(k): self._scrub_foreign_value(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self._scrub_foreign_value(v) for v in value]
        if isinstance(value, str):
            s = value
            repl = (
                ("heroku.", "hikkari."),
                ("hikka.", "hikkari."),
                ("legacy.", "hikkari."),
                ("Heroku userbot", "Hikkari userbot"),
                ("Heroku Userbot", "Hikkari Userbot"),
                ("Hikka userbot", "Hikkari userbot"),
                ("Hikka Userbot", "Hikkari Userbot"),
                ("Legacy userbot", "Hikkari userbot"),
                ("Legacy Userbot", "Hikkari Userbot"),
                ("heroku-userbot", "hikkari-userbot"),
                ("hikka-userbot", "hikkari-userbot"),
                ("legacy-userbot", "hikkari-userbot"),
                ("@codrago", "@Wers1xx"),
                ("@Codrago", "@Wers1xx"),
                ("@zetgo", "@Wers1xx"),
                ("@ZetGo", "@Wers1xx"),
                ("@hikariatama", "@Wers1xx"),
                ("github.com/coddrago/Heroku", "github.com/Wers1xx/Hikkari"),
                ("github.com/hikariatama/Hikka", "github.com/Wers1xx/Hikkari"),
                ("herokutl", "hikkaritl"),
                ("heroku_tl", "hikkaritl"),
            )
            for a, b in repl:
                s = s.replace(a, b)
            return s
        return value

    def _scrub_foreign_key(self, key):
        if not isinstance(key, str):
            return key
        for prefix in _FOREIGN_PREFIXES:
            if key.startswith(prefix):
                return "hikkari." + key[len(prefix) :]
        return key

    def _protect_local_runtime(self, db_data: dict) -> dict:
        """Do not overwrite local inline bot, log chat, content channel on restore."""
        if not isinstance(db_data, dict):
            return db_data

        def keep(owner: str, *keys):
            cur = self._db.get(owner, None)
            if not isinstance(cur, dict):
                # flat get API: owner+key
                section = db_data.setdefault(owner, {})
                if not isinstance(section, dict):
                    db_data[owner] = {}
                    section = db_data[owner]
                for k in keys:
                    val = self._db.get(owner, k, None)
                    if val is not None:
                        section[k] = val
                return
            section = db_data.setdefault(owner, {})
            if not isinstance(section, dict):
                db_data[owner] = {}
                section = db_data[owner]
            for k in keys:
                if k in cur and cur[k] is not None:
                    section[k] = cur[k]

        # Inline bot identity
        keep(
            "hikkari.inline",
            "bot_token",
            "bot_username",
            "custom_bot",
            "skip_inline",
            "allow_auto_create",
            "setup_prompted",
        )
        # Content / forums / assets channel
        keep("hikkari.forums", "channel_id", "forums_cache")
        keep("hikkari.main", "logchat", "log_chat", "logs_chat")
        # Logger module may store logchat
        for owner in list(db_data.keys()):
            if not isinstance(owner, str):
                continue
            if owner.endswith(".log") or "logger" in owner.lower() or owner == "hikkari.modules.logger":
                keep(owner, "logchat", "log_chat", "logs_chat")

        # Never import foreign tokens leftover keys
        for fk in ("hikka.inline", "heroku.inline", "legacy.inline"):
            db_data.pop(fk, None)

        return db_data

    def _extract_db_and_mods_from_zip(self, zf: "zipfile.ZipFile"):
        """
        Support Hikkari / Heroku / Legacy combined backups:
        - db.json + mods.zip (nested)
        - database.json
        - flat .py modules + db_mods.json
        """
        names = set(zf.namelist())
        db_data = None
        for candidate in ("db.json", "database.json", "db_backup.json", f"config-{self.tg_id}.json"):
            if candidate in names:
                raw = zf.read(candidate).decode()
                if self._is_foreign_backup(raw):
                    raw = self._convert(raw).getvalue().decode()
                db_data = orjson.loads(raw)
                break

        if db_data is None:
            # maybe only nested structure
            for name in names:
                base_ = Path(name).name
                if (
                    name.endswith("db.json")
                    or name.endswith("database.json")
                    or (base_.startswith(("db-", "db_backup", "config-")) and base_.endswith(".json"))
                ):
                    raw = zf.read(name).decode()
                    if self._is_foreign_backup(raw):
                        raw = self._convert(raw).getvalue().decode()
                    db_data = orjson.loads(raw)
                    break

        if db_data is None:
            raise RuntimeError("No database found in backup archive")

        db_data = self._normalize_db_dict(db_data)

        # Modules: nested mods.zip or flat .py in archive
        mod_files = {}  # name -> bytes
        db_mods = None

        req_text = ""
        if "mods.zip" in names:
            with zipfile.ZipFile(io.BytesIO(zf.read("mods.zip"))) as modzip:
                for name in modzip.namelist():
                    base = Path(name).name
                    if base == "db_mods.json":
                        db_mods = orjson.loads(modzip.read(name).decode())
                    elif base == "requirements.txt":
                        req_text = modzip.read(name).decode(errors="replace")
                    elif base.endswith(".py"):
                        mod_files[base] = modzip.read(name)
        else:
            for name in names:
                base = Path(name).name
                if base == "db_mods.json":
                    db_mods = orjson.loads(zf.read(name).decode())
                elif base == "requirements.txt":
                    req_text = zf.read(name).decode(errors="replace")
                elif base.endswith(".py"):
                    mod_files[base] = zf.read(name)

        return db_data, db_mods, mod_files, req_text

    @loader.command()
    async def restoreall(self, message: Message):
        """Restore full backup (DB + modules) from Hikkari / Heroku / Legacy .backup"""
        if not (reply := await message.get_reply_message()) or not reply.media:
            await utils.answer(message, self.strings["reply_to_file"])
            return

        status_message = await utils.answer(message, self.strings["restoring_backup"])
        file = await reply.download_media(bytes)
        try:
            # Plain JSON DB-only dump
            try:
                raw = file.decode()
                if raw.lstrip().startswith("{") or raw.lstrip().startswith("["):
                    if self._is_foreign_backup(raw):
                        raw = self._convert(raw).getvalue().decode()
                    db_data = self._normalize_db_dict(orjson.loads(raw))
                    db_data = self._protect_local_runtime(db_data)
                    if not self._db.process_db_autofix(db_data):
                        raise RuntimeError("Broken database")
                    self._db.clear()
                    self._db.update(**db_data)
                    self._db.save()
                    await utils.answer(status_message, self.strings["db_restored"])
                    await self.invoke("restart", "-f", peer=message.peer_id)
                    return
            except (UnicodeDecodeError, orjson.JSONDecodeError, ValueError):
                pass

            zipfile_bytes = io.BytesIO(file)
            with zipfile.ZipFile(zipfile_bytes) as zf:
                db_data, db_mods, mod_files, req_text = self._extract_db_and_mods_from_zip(zf)
                db_data = self._protect_local_runtime(db_data)
            for foreign_key in (
                "hikka.inline",
                "heroku.inline",
                "legacy.inline",
            ):
                with contextlib.suppress(KeyError):
                    db_data.get(foreign_key, {}).pop("bot_token", None)

            db_data = self._protect_local_runtime(db_data)

            if not self._db.process_db_autofix(db_data):
                raise RuntimeError("Attempted to restore broken database")

            self._db.clear()
            self._db.update(**db_data)
            self._db.save()

            if isinstance(db_mods, dict):
                self.lookup("LoaderMod").set("loaded_modules", db_mods)

            for name, content in mod_files.items():
                path = loader.LOADED_MODULES_PATH / _retarget_module_name(name, self.tg_id)
                path.write_bytes(content)

        except Exception:
            logger.exception("Restore all failed")
            await utils.answer(status_message, self.strings["reply_to_file"])
            return

        await utils.answer(status_message, self.strings["all_restored"])
        await self.invoke("restart", "-f", peer=message.peer_id)


    @loader.command()
    async def resetting(self, message: Message):
        """Factory reset — wipe DB and modules; Telegram session is kept"""
        args = (utils.get_args_raw(message) or "").strip().lower()
        if args in {"yes", "confirm", "force", "-f", "--force"}:
            await utils.answer(message, self.strings["resetting_running"])
            await self._resetting_execute()
            return

        # Inline form (force_me + disable_security so owner button always works)
        try:
            await self.inline.form(
                message=message,
                text=self.strings["resetting_warn"],
                force_me=True,
                disable_security=True,
                reply_markup=[
                    {
                        "text": self.strings["resetting_yes"],
                        "callback": self._resetting_confirm,
                    },
                    {
                        "text": self.strings["resetting_no"],
                        "action": "close",
                    },
                ],
            )
        except Exception:
            logger.exception("resetting form failed")
            await utils.answer(
                message,
                self.strings["resetting_warn"]
                + "\n\n<code>.resetting yes</code>",
            )

    async def _resetting_confirm(self, call: InlineCall):
        with contextlib.suppress(Exception):
            await call.answer()

        # New form instead of edit — more reliable for callback rebinding
        try:
            chat = getattr(call, "chat_id", None) or self.tg_id
            await self.inline.form(
                message=chat,
                text=self.strings["resetting_warn2"],
                force_me=True,
                disable_security=True,
                silent=True,
                reply_markup=[
                    {
                        "text": self.strings["resetting_yes_final"],
                        "callback": self._resetting_run,
                    },
                    {
                        "text": self.strings["resetting_no"],
                        "action": "close",
                    },
                ],
            )
            # Try to close/edit the first form
            with contextlib.suppress(Exception):
                await call.edit(self.strings["resetting_warn2"])
        except Exception:
            logger.exception("resetting confirm form failed")
            with contextlib.suppress(Exception):
                await call.edit(
                    self.strings["resetting_warn2"]
                    + "\n\n<code>.resetting yes</code>"
                )

    async def _resetting_run(self, call: InlineCall):
        with contextlib.suppress(Exception):
            await call.answer()
        with contextlib.suppress(Exception):
            await call.edit(self.strings["resetting_running"])

        await self._resetting_execute(call)

    async def _resetting_execute(self, call: InlineCall | None = None):
        removed = await utils.run_sync(self._factory_reset_files)

        with contextlib.suppress(Exception):
            self._db.clear()
            if hasattr(self._db, "_saving_task") and self._db._saving_task:
                with contextlib.suppress(Exception):
                    self._db._saving_task.cancel()
            db_file = getattr(self._db, "_db_file", None)
            if db_file is not None:
                Path(db_file).unlink(missing_ok=True)
            if getattr(self._db, "_redis", None):
                with contextlib.suppress(Exception):
                    self._db._redis.delete(str(self._client.tg_id))

        logger.warning("Factory reset done, removed=%s — restarting", removed)

        msg = self.strings["resetting_done"].format(removed)
        if call is not None:
            with contextlib.suppress(Exception):
                await call.edit(msg)
        else:
            with contextlib.suppress(Exception):
                await self.inline.bot.send_message(self.tg_id, msg)

        await asyncio.sleep(1)
        restart()


    def _factory_reset_files(self) -> int:
        """Wipe DB/settings/modules. Keep Telegram sessions (no re-login)."""
        root = Path(main.BASE_DIR)
        removed = 0

        # NOTE: do NOT delete *.session / sessions/ — account stays authorized
        file_patterns = (
            "config-*.json",  # per-account database
            ".requirements_hash",
            "db.json",
            "hikkari.db.json",
        )
        for pattern in file_patterns:
            for path in root.glob(pattern):
                if path.is_file():
                    with contextlib.suppress(Exception):
                        path.unlink()
                        removed += 1

        # DB files nested anywhere except under .git
        for path in root.rglob("config-*.json"):
            if path.is_file() and ".git" not in path.parts:
                with contextlib.suppress(Exception):
                    path.unlink()
                    removed += 1

        dir_names = (
            "loaded_modules",
            "hosted_bots",
            "bots_data",
            "timebot_files",
            "downloads",
        )
        for name in dir_names:
            path = root / name
            if path.is_dir():
                with contextlib.suppress(Exception):
                    shutil.rmtree(path, ignore_errors=True)
                    removed += 1

        try:
            base = Path(main.BASE_PATH)
            if base != root and base.is_dir():
                for pattern in file_patterns:
                    for path in base.glob(pattern):
                        if path.is_file():
                            with contextlib.suppress(Exception):
                                path.unlink()
                                removed += 1
                for name in ("loaded_modules",):
                    path = base / name
                    if path.is_dir():
                        with contextlib.suppress(Exception):
                            shutil.rmtree(path, ignore_errors=True)
                            removed += 1
        except Exception:
            logger.exception("factory reset BASE_PATH wipe failed")

        return removed
