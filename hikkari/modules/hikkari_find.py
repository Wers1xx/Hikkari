# ©️ Wers1xx, 2025-2026
# HikkariFind — module search + reliable install
# 🌐 https://github.com/Wers1xx/Hikkari

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time

import aiohttp
from hikkaritl.tl.types import Message

from .. import loader, utils
from ..inline.types import InlineCall

logger = logging.getLogger(__name__)

LIMOKA_INDEX = (
    "https://raw.githubusercontent.com/MuRuLOSE/limoka/main/modules.json"
)
# additional JSON catalogs (same schema or list of modules)
EXTRA_JSON = [
    "https://raw.githubusercontent.com/hikariatama/ftg-modules/master/modules.json",
]
EXTRA_FULL = [
    "https://raw.githubusercontent.com/Wersixx/Wers1xx/main/full.txt",
    "https://raw.githubusercontent.com/hikariatama/host/master/full.txt",
    "https://raw.githubusercontent.com/AmoreForever/amoremods/master/full.txt",
    "https://raw.githubusercontent.com/Fl1yd/FTG-Modules/master/full.txt",
    "https://raw.githubusercontent.com/vsecoder/hikka_modules/main/full.txt",
    "https://raw.githubusercontent.com/thomasmod/hikkamods/main/full.txt",
    "https://raw.githubusercontent.com/sqlmelody/modules/main/full.txt",
]


def _url_candidates(key: str, meta: dict | None = None) -> list[str]:
    """Build possible raw.githubusercontent URLs for a limoka key / meta."""
    meta = meta or {}
    out: list[str] = []
    for k in ("url", "link", "raw", "download"):
        v = meta.get(k)
        if isinstance(v, str) and v.startswith("http"):
            out.append(v.replace("/blob/", "/raw/").replace("github.com/", "raw.githubusercontent.com/").replace("/raw/raw/", "/raw/"))

    key = str(key).replace("\\", "/").lstrip("/")
    parts = key.split("/")
    if key.endswith(".py") and len(parts) >= 3:
        user, repo, path = parts[0], parts[1], "/".join(parts[2:])
        for branch in ("main", "master"):
            out.append(f"https://raw.githubusercontent.com/{user}/{repo}/{branch}/{path}")
    elif key.endswith(".py") and len(parts) == 2:
        user, fname = parts
        for repo in ("modules", "Hikkamods", "hikka-mods", user):
            for branch in ("main", "master"):
                out.append(
                    f"https://raw.githubusercontent.com/{user}/{repo}/{branch}/{fname}"
                )

    # dedupe preserve order
    seen = set()
    uniq = []
    for u in out:
        if u not in seen:
            seen.add(u)
            uniq.append(u)
    return uniq


@loader.tds
class HikkariFindMod(loader.Module):
    """Search modules across Limoka catalog + Hikkari repos"""

    strings = {
        "name": "HikkariFind",
        "usage": "<emoji document_id=5348282577662778261>🔍</emoji> <b>Usage:</b> <code>{prefix}find &lt;query&gt;</code>",
        "searching": "<emoji document_id=5348282577662778261>🔍</emoji> <b>Searching</b> <code>{q}</code>…",
        "nothing": "<emoji document_id=5240241223632954241>🚫</emoji> <b>Nothing found for</b> <code>{q}</code>",
        "header": "<emoji document_id=5283176512747507510>✨</emoji> <b>HikkariFind</b> — {n} result(s) for <code>{q}</code>:\n\n{body}",
        "item": "<emoji document_id=5256058608931580017>📦</emoji> <b>{name}</b>\n<emoji document_id=5956561916573782596>📄</emoji> {desc}\n<emoji document_id=5253577054137362120>🔗</emoji> <code>{url}</code>\n",
        "install_btn": "⬇️ {name}",
        "close_btn": "🔻 Close",
        "installing": "<emoji document_id=5386367538735104399>⌛</emoji> Installing <code>{name}</code>…",
        "installed": "<emoji document_id=5256182535917940722>⤵️</emoji> Installed <code>{name}</code>",
        "failed": "<emoji document_id=5240241223632954241>🚫</emoji> Failed to install <code>{name}</code>\n<code>{err}</code>",
        "timeout": "<emoji document_id=5382194935057372936>⏱</emoji> Timeout while installing <code>{name}</code>",
        "no_url": "<emoji document_id=5240241223632954241>🚫</emoji> No working download URL for <code>{name}</code>",
    }

    strings_ru = {
        "usage": "<emoji document_id=5348282577662778261>🔍</emoji> <b>Использование:</b> <code>{prefix}find &lt;запрос&gt;</code>",
        "searching": "<emoji document_id=5348282577662778261>🔍</emoji> <b>Ищу</b> <code>{q}</code>…",
        "nothing": "<emoji document_id=5240241223632954241>🚫</emoji> <b>Ничего не найдено по</b> <code>{q}</code>",
        "header": "<emoji document_id=5283176512747507510>✨</emoji> <b>HikkariFind</b> — {n} результат(ов) по <code>{q}</code>:\n\n{body}",
        "item": "<emoji document_id=5256058608931580017>📦</emoji> <b>{name}</b>\n<emoji document_id=5956561916573782596>📄</emoji> {desc}\n<emoji document_id=5253577054137362120>🔗</emoji> <code>{url}</code>\n",
        "install_btn": "⬇️ {name}",
        "close_btn": "🔻 Закрыть",
        "installing": "<emoji document_id=5386367538735104399>⌛</emoji> Устанавливаю <code>{name}</code>…",
        "installed": "<emoji document_id=5256182535917940722>⤵️</emoji> Установлен <code>{name}</code>",
        "failed": "<emoji document_id=5240241223632954241>🚫</emoji> Не удалось установить <code>{name}</code>\n<code>{err}</code>",
        "timeout": "<emoji document_id=5382194935057372936>⏱</emoji> Таймаут при установке <code>{name}</code>",
        "no_url": "<emoji document_id=5240241223632954241>🚫</emoji> Нет рабочей ссылки для <code>{name}</code>",
    }

    def __init__(self):
        self.config = loader.ModuleConfig(
            loader.ConfigValue(
                "rich_mode",
                True,
                lambda: "Rich forms for search results (Premium or inline)",
                validator=loader.validators.Boolean(),
                on_change=lambda: self._sync_rich_flag(),
            ),
            loader.ConfigValue(
                "banner_url",
                "https://raw.githubusercontent.com/Wers1xx/Hikkari/master/assets/banner.png",
                lambda: "Banner URL for find result form (Rich/classic)",
                validator=loader.validators.String(),
            ),
            loader.ConfigValue(
                "rich_quote_media",
                False,
                lambda: "Wrap Rich banner in blockquote (quote-media style)",
                validator=loader.validators.Boolean(),
            ),
            loader.ConfigValue(
                "max_results",
                50,
                lambda: "Max search results to page through",
                validator=loader.validators.Integer(minimum=5, maximum=150),
            ),
        )
        self._index: list[dict] = []
        self._index_ts: float = 0.0
        self._install_lock = asyncio.Lock()

    def _sync_rich_flag(self):
        try:
            on = bool(self.config.get("rich_mode"))
            self._db.set("hikkari.rich", "enabled", on)
            conf = self._db.get(self.__class__.__name__, "config", {}) or {}
            if isinstance(conf, dict):
                conf["rich_mode"] = on
                self._db.set(self.__class__.__name__, "config", conf)
        except Exception:
            pass


    async def _load_index(self, force: bool = False) -> list[dict]:
        if self._index and not force and time.time() - self._index_ts < 300:
            return self._index

        entries: list[dict] = []
        seen: set[str] = set()

        async with aiohttp.ClientSession() as session:
            try:
                async with session.get(
                    LIMOKA_INDEX, timeout=aiohttp.ClientTimeout(total=25)
                ) as r:
                    if r.status == 200:
                        data = await r.json(content_type=None)
                        mods = data.get("modules", data) if isinstance(data, dict) else {}
                        if isinstance(mods, dict):
                            for key, meta in mods.items():
                                if not isinstance(meta, dict):
                                    meta = {"name": str(key)}
                                name = str(
                                    meta.get("name")
                                    or str(key).split("/")[-1].replace(".py", "")
                                )
                                desc = meta.get("description") or meta.get("cls_doc") or ""
                                if isinstance(desc, dict):
                                    desc = (
                                        desc.get("ru")
                                        or desc.get("en")
                                        or next(iter(desc.values()), "")
                                    )
                                cmds = meta.get("commands") or []
                                cmd_blob = (
                                    " ".join(str(c) for c in cmds)
                                    if isinstance(cmds, list)
                                    else str(cmds)
                                )
                                cands = _url_candidates(str(key), meta)
                                url = cands[0] if cands else str(key)
                                # unique by name+first path segment
                                uid = f"{name}|{url}"
                                if uid in seen:
                                    continue
                                seen.add(uid)
                                entries.append(
                                    {
                                        "name": name,
                                        "desc": str(desc)[:160],
                                        "url": url,
                                        "urls": cands,
                                        "blob": f"{name} {desc} {cmd_blob} {key}".lower(),
                                    }
                                )
            except Exception:
                logger.exception("limoka index")

            repos = list(EXTRA_FULL)
            loader_mod = self.lookup("Loader")
            if loader_mod:
                try:
                    main_repo = str(
                        loader_mod.config.get("MODULES_REPO")
                        or "https://raw.githubusercontent.com/Wersixx/Wers1xx/main"
                    ).rstrip("/")
                    repos.insert(0, f"{main_repo}/full.txt")
                    for extra in loader_mod.config.get("ADDITIONAL_REPOS") or []:
                        repos.append(f"{str(extra).rstrip('/')}/full.txt")
                except Exception:
                    pass

            for full_url in repos:
                try:
                    base = full_url.rsplit("/", 1)[0]
                    async with session.get(
                        full_url, timeout=aiohttp.ClientTimeout(total=15)
                    ) as r:
                        if r.status != 200:
                            continue
                        text = await r.text()
                    for raw in text.splitlines():
                        name = raw.strip().lstrip("\ufeff")
                        if not name or name.startswith("#"):
                            continue
                        if name.endswith(".py"):
                            name = name[:-3]
                        if "/" in name or "\\" in name:
                            continue
                        url = f"{base}/{name}.py"
                        if url in seen:
                            continue
                        seen.add(url)
                        entries.append(
                            {
                                "name": name,
                                "desc": "",
                                "url": url,
                                "urls": [url],
                                "blob": name.lower(),
                            }
                        )
                except Exception:
                    logger.debug("full.txt fail %s", full_url, exc_info=True)

            if loader_mod:
                try:
                    for _repo, mapping in (await loader_mod.get_repo_list()).items():
                        for _k, url in mapping.items():
                            name = url.rsplit("/", 1)[-1].replace(".py", "")
                            if url in seen:
                                continue
                            seen.add(url)
                            entries.append(
                                {
                                    "name": name,
                                    "desc": "",
                                    "url": url,
                                    "urls": [url],
                                    "blob": name.lower(),
                                }
                            )
                except Exception:
                    logger.exception("loader repo list")

        self._index = entries
        self._index_ts = time.time()
        logger.info("HikkariFind index: %s modules", len(entries))
        return entries

    def _score(self, entry: dict, q: str) -> int:
        blob = entry.get("blob") or ""
        name = (entry.get("name") or "").lower()
        desc = (entry.get("desc") or "").lower()
        ql = q.lower().strip()
        if not ql:
            return 0
        score = 0
        if name == ql or name == ql.replace(" ", ""):
            score += 120
        if name.startswith(ql):
            score += 70
        if ql in name:
            score += 55
        compact_name = re.sub(r"[^a-z0-9]", "", name)
        compact_q = re.sub(r"[^a-z0-9]", "", ql)
        if compact_q and compact_q == compact_name:
            score += 100
        elif compact_q and compact_q in compact_name:
            score += 45
        for tok in re.split(r"\s+", ql):
            if not tok:
                continue
            if tok in name:
                score += 20
            elif tok in desc:
                score += 12
            elif tok in blob:
                score += 8
        if ql in blob:
            score += 18
        if ql in desc:
            score += 15
        return score

    async def _resolve_working_url(self, urls: list[str]) -> str | None:
        if not urls:
            return None
        timeout = aiohttp.ClientTimeout(total=12)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            for url in urls[:8]:
                try:
                    async with session.get(url) as r:
                        if r.status == 200:
                            text = await r.text()
                            # must look like python module
                            if "class " in text or "loader.Module" in text or "@loader" in text:
                                return url
                except Exception:
                    continue
        return None

    @loader.command(alias="fmod")
    async def find(self, message: Message):
        """<query> — search modules (catalog + repos)"""
        q = (utils.get_args_raw(message) or "").strip()
        if not q:
            await utils.answer(
                message, self.strings["usage"].format(prefix=self.get_prefix())
            )
            return

        status = await utils.answer(
            message, self.strings["searching"].format(q=utils.escape_html(q))
        )

        try:
            index = await asyncio.wait_for(self._load_index(), timeout=45)
        except asyncio.TimeoutError:
            await utils.answer(
                status, self.strings["nothing"].format(q=utils.escape_html(q))
            )
            return

        scored = [(self._score(e, q), e) for e in index]
        scored = [(s, e) for s, e in scored if s > 0]
        scored.sort(key=lambda x: (-x[0], x[1]["name"].lower()))
        matched = [e for _, e in scored[:20]]

        if not matched:
            await utils.answer(
                status, self.strings["nothing"].format(q=utils.escape_html(q))
            )
            return

        # Pagination: 1 module per page
        limit = int(self.config.get("max_results") or 50)
        self._find_cache = {
            "q": q,
            "items": matched[:limit],
        }
        await self._render_find_page(status, page=0, edit=False)

    def _banner(self) -> str | None:
        b = self.config.get("banner_url") if hasattr(self, "config") else None
        if isinstance(b, str) and b.startswith(("http://", "https://")):
            return b.strip()
        if isinstance(b, (list, tuple)):
            for x in b:
                if isinstance(x, str) and x.startswith(("http://", "https://")):
                    return x.strip()
        return None

    async def _render_find_page(self, message_or_call, page: int = 0, edit: bool = True):
        cache = getattr(self, "_find_cache", None) or {}
        items = cache.get("items") or []
        q = cache.get("q") or ""
        if not items:
            return
        page = max(0, min(int(page), len(items) - 1))
        e = items[page]
        body = self.strings["item"].format(
            name=utils.escape_html(e["name"]),
            desc=utils.escape_html(e["desc"] or "—"),
            url=utils.escape_html(e["url"]),
        )
        text = (
            self.strings["header"].format(
                n=len(items), q=utils.escape_html(q), body=body
            )
            + f"\n\n📄 <b>{page + 1}/{len(items)}</b>"
        )
        nav = []
        if page > 0:
            nav.append(
                {
                    "text": "⬅️",
                    "callback": self._find_page,
                    "args": (page - 1,),
                    "style": "primary",
                }
            )
        nav.append(
            {
                "text": self.strings["install_btn"].format(name=e["name"][:18]),
                "callback": self._install,
                "args": (e.get("urls") or [e["url"]], e["name"]),
                "style": "success",
            }
        )
        if page < len(items) - 1:
            nav.append(
                {
                    "text": "➡️",
                    "callback": self._find_page,
                    "args": (page + 1,),
                    "style": "primary",
                }
            )
        rows = [
            nav,
            [{"text": self.strings["close_btn"], "action": "close", "style": "danger"}],
        ]

        use_rich = False
        with contextlib.suppress(Exception):
            from ..utils.rich import can_use_rich
            use_rich = bool(can_use_rich(self._client, self._db))

        banner = self._banner()

        def _build_rich(uid: str | None) -> str | None:
            if not use_rich:
                return None
            try:
                from ..utils.rich_api import to_rich_compatible, markup_to_tg_rows
                if uid and hasattr(self.inline, "_units") and uid in self.inline._units:
                    self.inline._units[uid]["buttons"] = rows
                    with contextlib.suppress(Exception):
                        self.inline.generate_markup(uid)
                    # refresh rows from unit (with _callback_data)
                    unit_rows = self.inline._units[uid].get("buttons") or rows
                else:
                    unit_rows = rows
                parts = [
                    f"<h2>{utils.escape_html(e['name'])}</h2>",
                    f"<p><i>{utils.escape_html(e.get('desc') or '—')}</i></p>",
                    f"<p><code>{utils.escape_html(e.get('url') or '')}</code></p>",
                    f"<p>📄 {page + 1}/{len(items)} · <b>{utils.escape_html(q)}</b></p>",
                ]
                if banner:
                    _fig = f'<figure><img src="{banner}"/></figure>'
                    if self.config.get("rich_quote_media"):
                        _fig = "<blockquote>\n" + _fig + "\n</blockquote>"
                    parts.insert(0, _fig)
                # styles live inside Rich HTML — survive every edit
                btn_html = markup_to_tg_rows(unit_rows, uid or "")
                if btn_html:
                    parts.append(btn_html)
                return to_rich_compatible("\n".join(parts))
            except Exception:
                logger.debug("find build rich failed", exc_info=True)
                return None

        if edit and hasattr(message_or_call, "edit"):
            try:
                uid = getattr(message_or_call, "unit_id", None)
                rich_html = _build_rich(uid)
                if rich_html:
                    # pure rich buttons — do not pass classic reply_markup
                    # (MTProto classic kb strips styles on rich messages)
                    await message_or_call.edit(
                        text,
                        reply_markup=None,
                        rich_message=rich_html,
                    )
                    return
                await message_or_call.edit(text, reply_markup=rows)
                return
            except Exception:
                logger.debug("find page edit failed", exc_info=True)

        # First open: form registers unit + callbacks; rich embeds tg-buttons
        try:
            kw = {
                "text": text,
                "message": message_or_call,
                "reply_markup": rows,
                "silent": True,
            }
            if use_rich:
                # placeholder rich; form assigns unit_id then we may not rebuild —
                # put structure without callbacks first, form generate_markup fills
                from ..utils.rich_api import to_rich_compatible
                parts = [
                    f"<h2>{utils.escape_html(e['name'])}</h2>",
                    f"<p><i>{utils.escape_html(e.get('desc') or '—')}</i></p>",
                    f"<p><code>{utils.escape_html(e.get('url') or '')}</code></p>",
                    f"<p>📄 {page + 1}/{len(items)} · <b>{utils.escape_html(q)}</b></p>",
                ]
                if banner:
                    _fig = f'<figure><img src="{banner}"/></figure>'
                    if self.config.get("rich_quote_media"):
                        _fig = "<blockquote>\n" + _fig + "\n</blockquote>"
                    parts.insert(0, _fig)
                kw["rich_message"] = to_rich_compatible("\n".join(parts))
            elif banner:
                kw["photo"] = banner
            await self.inline.form(**kw)
            return
        except Exception:
            logger.debug("find form failed", exc_info=True)
            with contextlib.suppress(Exception):
                await self.inline.form(
                    text, message=message_or_call, reply_markup=rows, silent=True
                )


    async def _find_page(self, call: InlineCall, page: int):
        with contextlib.suppress(Exception):
            await call.answer()
        await self._render_find_page(call, page=page, edit=True)

    async def _install(self, call: InlineCall, urls, name: str):
        """Reliable install: answer → resolve URL → timeout-bounded load."""
        with contextlib.suppress(Exception):
            await call.answer()

        try:
            await call.edit(
                self.strings["installing"].format(name=utils.escape_html(name))
            )
        except Exception:
            logger.debug("install edit failed", exc_info=True)

        if isinstance(urls, str):
            urls = [urls]

        loader_mod = self.lookup("Loader") or self.lookup("LoaderMod")
        if not loader_mod:
            with contextlib.suppress(Exception):
                await call.edit(
                    self.strings["failed"].format(
                        name=utils.escape_html(name), err="Loader missing"
                    )
                )
            return

        async with self._install_lock:
            try:
                url = await asyncio.wait_for(
                    self._resolve_working_url(list(urls)), timeout=20
                )
            except asyncio.TimeoutError:
                url = None

            if not url:
                with contextlib.suppress(Exception):
                    await call.edit(
                        self.strings["no_url"].format(name=utils.escape_html(name))
                    )
                return

            try:
                result = await asyncio.wait_for(
                    loader_mod.download_and_install(url, None),
                    timeout=90,
                )
                ok = result == 1 or result is True
                err = "" if ok else f"install failed (code={result})"
                if not ok:
                    logger.error(
                        "HikkariFind: download_and_install(%s) → %s url=%s",
                        name,
                        result,
                        url,
                    )
            except asyncio.TimeoutError:
                with contextlib.suppress(Exception):
                    await call.edit(
                        self.strings["timeout"].format(name=utils.escape_html(name))
                    )
                return
            except Exception as e:
                logger.exception("HikkariFind install %s url=%s", name, url)
                ok = False
                err = f"{type(e).__name__}: {e}"

        if ok:
            info = getattr(loader_mod, "_last_loaded", None) or {}
            modname = (info.get("name") if isinstance(info, dict) else None) or name
            rows = (info.get("rows") if isinstance(info, dict) else None) or []
            mod_doc = (info.get("doc") if isinstance(info, dict) else None) or ""
            # Fallback: module is already in memory — pull commands directly
            if not rows:
                try:
                    inst = self.lookup(str(modname)) or self.lookup(name)
                    if inst is None:
                        for m in list(getattr(self.allmodules, "modules", []) or []):
                            if m.__class__.__name__.lower() in {
                                str(modname).lower(),
                                str(name).lower(),
                            }:
                                inst = m
                                break
                    if inst is not None and hasattr(loader_mod, "_module_cmds_rows"):
                        rows = loader_mod._module_cmds_rows(inst) or []
                        if not mod_doc and inst.__doc__:
                            import inspect as _ins
                            mod_doc = (_ins.getdoc(inst) or "")[:300]
                except Exception:
                    pass
            rich_ok = False
            try:
                from ..utils.rich import can_use_rich
                from ..utils.rich_api import (
                    html_table,
                    to_rich_compatible,
                    markup_to_tg_rows,
                )
                if can_use_rich(self._client, self._db):
                    name_p = utils.escape_html(str(modname)[:64])
                    parts = [f"<h2>{name_p}</h2>"]
                    if mod_doc:
                        parts.append(
                            f"<p><i>{utils.escape_html(str(mod_doc)[:300])}</i></p>"
                        )
                    clean = []
                    for item in rows or []:
                        if isinstance(item, (list, tuple)) and item:
                            clean.append(
                                (
                                    utils.escape_html(str(item[0])[:64]),
                                    utils.escape_html(
                                        str(item[1] if len(item) > 1 else "")[:100]
                                    ),
                                )
                            )
                    if clean:
                        table = html_table(clean, header=("Command", "Description"))
                        parts.append(
                            f"<details><summary><b>Commands</b> ({len(clean)})</summary>\n"
                            f"{table}\n</details>"
                        )
                    html = to_rich_compatible("\n".join(parts))
                    close_mk = [[{"text": "🔻 Закрыть", "action": "close", "style": "danger"}]]
                    uid = getattr(call, "unit_id", None) or ""
                    if uid and hasattr(self.inline, "_units") and uid in self.inline._units:
                        self.inline._units[uid]["buttons"] = close_mk
                        with contextlib.suppress(Exception):
                            self.inline.generate_markup(uid)
                        close_mk = self.inline._units[uid].get("buttons") or close_mk
                    else:
                        with contextlib.suppress(Exception):
                            self.inline._generate_markup(close_mk)
                    btn = markup_to_tg_rows(close_mk, uid) or ""
                    if btn:
                        html = f"{html}\n{btn}"
                    await call.edit(
                        f"✅ {modname} loaded",
                        reply_markup=close_mk,
                        rich_message=html,
                    )
                    rich_ok = True
            except Exception:
                logger.debug("find in-place rich failed", exc_info=True)
            if not rich_ok:
                with contextlib.suppress(Exception):
                    await call.edit(
                        self.strings["installed"].format(
                            name=utils.escape_html(str(modname))
                        )
                    )
        else:
            with contextlib.suppress(Exception):
                await call.edit(
                    self.strings["failed"].format(
                        name=utils.escape_html(name),
                        err=utils.escape_html(err or "unknown"),
                    )
                )

