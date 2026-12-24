# ©️ Wers1xx, 2025-2026
from __future__ import annotations

import logging
import re

import aiohttp

logger = logging.getLogger(__name__)

_UA = {"User-Agent": "Hikkari/1.0 (+https://github.com/Wers1xx/Hikkari)"}

PROVIDERS = ("catbox", "litterbox", "0x0", "uguu", "tmpfiles", "x0", "envs")


def _form(data: bytes, filename: str, field: str, extra: dict | None = None):
    f = aiohttp.FormData()
    for k, v in (extra or {}).items():
        f.add_field(k, v)
    f.add_field(field, data, filename=filename)
    return f


async def _post(session, url, form, **kw) -> str:
    async with session.post(
        url, data=form, headers=_UA, timeout=aiohttp.ClientTimeout(total=120), **kw
    ) as r:
        text = (await r.text()).strip()
        if r.status >= 400:
            raise RuntimeError(f"HTTP {r.status}: {text[:120]}")
        return text


async def _one(session, provider: str, data: bytes, name: str) -> str:
    if provider == "catbox":
        return await _post(
            session,
            "https://catbox.moe/user/api.php",
            _form(data, name, "fileToUpload", {"reqtype": "fileupload"}),
        )
    if provider == "litterbox":
        return await _post(
            session,
            "https://litterbox.catbox.moe/resources/internals/api.php",
            _form(data, name, "fileToUpload", {"reqtype": "fileupload", "time": "72h"}),
        )
    if provider == "0x0":
        return await _post(session, "https://0x0.st", _form(data, name, "file"))
    if provider == "uguu":
        return await _post(
            session, "https://uguu.se/upload?output=text", _form(data, name, "files[]")
        )
    if provider == "x0":
        return await _post(session, "https://x0.at/", _form(data, name, "file"))
    if provider == "envs":
        return await _post(session, "https://envs.sh", _form(data, name, "file"))
    if provider == "tmpfiles":
        async with session.post(
            "https://tmpfiles.org/api/v1/upload",
            data=_form(data, name, "file"),
            headers=_UA,
            timeout=aiohttp.ClientTimeout(total=120),
        ) as r:
            js = await r.json(content_type=None)
        url = ((js or {}).get("data") or {}).get("url") or ""
        return re.sub(r"^http://", "https://", url).replace(
            "tmpfiles.org/", "tmpfiles.org/dl/", 1
        )
    raise ValueError(provider)


async def upload_media(
    data: bytes, filename: str, provider: str = "catbox"
) -> tuple[str | None, str, list[str]]:
    order = [provider] if provider in PROVIDERS else []
    order += [p for p in PROVIDERS if p not in order]
    errors: list[str] = []
    async with aiohttp.ClientSession() as session:
        for p in order:
            try:
                url = (await _one(session, p, data, filename)).split()[0]
                if url.startswith("http"):
                    return url, p, errors
                errors.append(f"{p}: bad answer")
            except Exception as e:
                logger.debug("upload via %s failed: %s", p, e)
                errors.append(f"{p}: {str(e)[:80]}")
    return None, "", errors
