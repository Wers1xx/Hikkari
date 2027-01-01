# ©️ Wers1xx, 2025-2026
# Bot API 10.1+ sendRichMessage bridge for Hikkari
# Official: https://core.telegram.org/bots/api#sendrichmessage
# Rich Messages work ONLY via Bot API (bot token), not user MTProto edit.

from __future__ import annotations

import logging
import re
from typing import Any

import aiohttp

logger = logging.getLogger(__name__)

API = "https://api.telegram.org/bot{token}/{method}"

def pick_banner_url(banner) -> str | None:
    """RandomLinkList / list / str → one http(s) URL (random from list).

    Supports:
      - https://… URLs
      - local:filename.jpg  (mapped to GitHub raw / ensure_builtin)
      - bare builtin asset names
    Always returns a public http(s) URL suitable for Rich <figure> / thumbnail.
    """
    if banner is None:
        return None

    # Random choice for lists / RandomLinkList
    if isinstance(banner, (list, tuple)) and banner:
        import random
        # Prefer items that can resolve; try a few random picks
        items = list(banner)
        random.shuffle(items)
        for item in items:
            u = pick_banner_url(item)
            if u:
                return u
        return None

    s = str(banner).strip()
    if not s:
        return None
    if s.startswith("[") and s.endswith("]"):
        s = s[1:-1].strip()

    # Builtin asset map (same names as utils.other._ASSET_URLS)
    _ASSET = {
        "hikkari-info.jpg": "https://raw.githubusercontent.com/Wers1xx/Hikkari/master/assets/hikkari-info.jpg",
        "hikkari-started.jpg": "https://raw.githubusercontent.com/Wers1xx/Hikkari/master/assets/hikkari-started.jpg",
        "hikkari-config.jpg": "https://raw.githubusercontent.com/Wers1xx/Hikkari/master/assets/hikkari-config.jpg",
        "hikkari-cmd.jpg": "https://raw.githubusercontent.com/Wers1xx/Hikkari/master/assets/hikkari-cmd.jpg",
        "hikkari-ava.png": "https://raw.githubusercontent.com/Wers1xx/Hikkari/master/assets/hikkari-ava.png",
        "bot_avatar.png": "https://raw.githubusercontent.com/Wers1xx/Hikkari/master/assets/hikkari-ava.png",
    }

    if s.startswith("local:"):
        name = s[6:].strip().lstrip("/")
        if name in _ASSET:
            return _ASSET[name]
        # unknown local — try github raw path by name
        return f"https://raw.githubusercontent.com/Wers1xx/Hikkari/master/assets/{name}"

    if s.startswith(("http://", "https://")):
        return s.split()[0].strip("[],")

    # bare filename
    if ("/" not in s) and ("." in s) and s in _ASSET:
        return _ASSET[s]
    if ("/" not in s) and ("." in s):
        return f"https://raw.githubusercontent.com/Wers1xx/Hikkari/master/assets/{s}"

    return None


def inject_banner_html(
    html: str,
    banner_url: str | None,
    *,
    force: bool = True,
    quote: bool = False,
) -> str:
    """Ensure Rich HTML starts with <figure><img> banner from config.

    quote=True wraps the banner figure in a closed <blockquote> so the media
    appears as a quoted media block (Rich quote-media style).
    """
    if not banner_url or not str(banner_url).startswith(("http://", "https://")):
        return html or ""
    html = html or ""
    low = html.lower()
    if (
        "<tg-slideshow" in low
        or "<audio" in low
        or "<video" in low
        or low.count("<figure") >= 2
    ):
        return html
    if not force and "<figure" in low:
        return html
        # Drop leading quoted banner so we can re-inject cleanly
    if force:
        html = re.sub(
            r"^\s*<blockquote>\s*<figure\b[^>]*>.*?</figure>\s*</blockquote>\s*",
            "",
            html,
            count=1,
            flags=re.I | re.S,
        )
    if force and "<figure" in low:
        def _strip_img_fig(m: re.Match) -> str:
            body = m.group(0).lower()
            if "<audio" in body or "<video" in body:
                return m.group(0)
            if "<img" in body:
                return ""
            return m.group(0)

        html = re.sub(
            r"<figure\b[^>]*>.*?</figure>",
            _strip_img_fig,
            html,
            count=1,
            flags=re.I | re.S,
        ).lstrip()
    _bu = str(banner_url).split("?", 1)[0].lower()
    if _bu.endswith((".mp4", ".webm", ".mov")):
        fig = f'<figure><video src="{banner_url}"/></figure>'
    else:
        fig = f'<figure><img src="{banner_url}"/></figure>'
    if quote:
        fig = f"<blockquote>\n{fig}\n</blockquote>"
    return fig + "\n" + html


def ensure_audio_figcaptions(html: str) -> str:
    """Telegram often drops <figure><audio> without figcaption — add a fallback."""
    if not html or "<audio" not in html.lower():
        return html or ""

    def _fix(m: re.Match) -> str:
        full = m.group(0)
        if re.search(r"<figcaption\b", full, flags=re.I):
            return full
        src_m = re.search(r'src=["\']([^"\']+)["\']', full, flags=re.I)
        name = "Track"
        if src_m:
            name = src_m.group(1).rstrip("/").split("/")[-1] or name
        return full.replace(
            "</figure>",
            f"<figcaption><b>{name}</b></figcaption></figure>",
            1,
        )

    return re.sub(
        r"<figure\b[^>]*>\s*<audio\b[^>]*>\s*</audio>\s*</figure>",
        _fix,
        html,
        flags=re.I | re.S,
    )

def tg_button(
    text: str,
    *,
    type: str = "callback_data",
    data: str | None = None,
    url: str | None = None,
    style: str | None = None,
    query: str | None = None,
    copy_text: str | None = None,
) -> str:
    """
    Official Rich Message button (Bot API 10.3).
    https://core.telegram.org/bots/api#richmessagebutton
    Types: url | callback_data | web_app | login_url | switch_inline_query |
           switch_inline_query_current_chat | copy_text | disabled
    Styles: danger | success | primary | link
    """
    import html as html_mod
    t = html_mod.escape(str(text)[:64])
    attrs = [f'type="{type}"']
    if style and style in ("danger", "success", "primary", "link"):
        attrs.append(f'style="{style}"')
    if type == "url" and url:
        attrs.append(f'url="{html_mod.escape(str(url), quote=True)}"')
    elif type == "callback_data" and data is not None:
        # 1-64 bytes
        d = str(data)[:64]
        attrs.append(f'data="{html_mod.escape(d, quote=True)}"')
    elif type == "web_app" and url:
        attrs.append(f'url="{html_mod.escape(str(url), quote=True)}"')
    elif type in ("switch_inline_query", "switch_inline_query_current_chat") and query is not None:
        attrs.append(f'query="{html_mod.escape(str(query), quote=True)}"')
    elif type == "copy_text" and copy_text is not None:
        attrs.append(f'text="{html_mod.escape(str(copy_text), quote=True)}"')
    return f"<tg-button {' '.join(attrs)}>{t}</tg-button>"


def tg_button_row(
    buttons: list[str],
    *,
    align: str = "center",
) -> str:
    """
    Official button row block: <tg-button-row align="...">...</tg-button-row>
    1-8 buttons per row.
    """
    if not buttons:
        return ""
    al = align if align in ("left", "center", "right") else "center"
    body = "".join(buttons[:8])
    return f'<tg-button-row align="{al}">{body}</tg-button-row>'


def nav_button_row(
    unit_id: str,
    page: int,
    total: int,
    *,
    prefix: str = "hk",
) -> str:
    """Prev / page indicator / Next as official Rich buttons."""
    if total <= 1:
        return ""
    page = max(0, min(page, total - 1))
    btns = []
    if page > 0:
        btns.append(
            tg_button(
                "<emoji document_id=5255999157994297240>◀️</emoji>",
                type="callback_data",
                data=f"{prefix}|{unit_id}|p|{page - 1}",
                style="primary",
            )
        )
    btns.append(
        tg_button(
            f"{page + 1}/{total}",
            type="callback_data",
            data=f"{prefix}|{unit_id}|p|{page}",
            style="link",
        )
    )
    if page < total - 1:
        btns.append(
            tg_button(
                "<emoji document_id=5256039517801975973>▶️</emoji>",
                type="callback_data",
                data=f"{prefix}|{unit_id}|p|{page + 1}",
                style="primary",
            )
        )
    return tg_button_row(btns, align="center")


def markup_to_tg_rows(markup: list, unit_id: str = "") -> str:
    """
    Convert Hikkari reply_markup to official <tg-button-row> HTML.
    Supports url / web_app / callback / input (switch_inline) / action close.
    """
    if not markup:
        return ""
    rows_out = []
    for row in markup:
        if not isinstance(row, (list, tuple)):
            row = [row]
        btns = []
        for btn in row:
            if not isinstance(btn, dict):
                continue
            text = str(btn.get("text") or "•")[:64]
            style = btn.get("style")
            if not style and btn.get("action") == "close":
                style = "danger"
            if not style:
                style = "primary"

            if btn.get("url"):
                btns.append(
                    tg_button(text, type="url", url=str(btn["url"]), style=style)
                )
            elif btn.get("web_app"):
                btns.append(
                    tg_button(
                        text,
                        type="web_app",
                        url=str(btn["web_app"]),
                        style=style or "primary",
                    )
                )
            elif btn.get("input") or (
                btn.get("handler")
                and not btn.get("callback")
                and not btn.get("data")
                and not btn.get("url")
                and btn.get("action") != "close"
            ):
                q = str(btn.get("_switch_query") or btn.get("data") or "cfg ")[:60]
                if not q.endswith(" "):
                    q = q + " "
                btns.append(
                    tg_button(
                        text,
                        type="switch_inline_query_current_chat",
                        query=q,
                        style=style,
                    )
                )
            else:
                # callback / close / action
                data = btn.get("_callback_data") or btn.get("data") or "noop"
                btns.append(
                    tg_button(
                        text,
                        type="callback_data",
                        data=str(data)[:64],
                        style=style,
                    )
                )
        if btns:
            rows_out.append(tg_button_row(btns, align="center"))
    return "\n".join(rows_out)



_TG_ROW_RE = re.compile(r"<tg-button-row\b[^>]*>.*?</tg-button-row>", re.I | re.S)
_TG_BTN_TEXT_RE = re.compile(r"<tg-button\b[^>]*>(.*?)</tg-button>", re.I | re.S)


def _row_texts(row_html: str) -> tuple:
    import html as _h

    out = []
    for m in _TG_BTN_TEXT_RE.finditer(row_html):
        s = re.sub(r"<[^>]+>", "", m.group(1))
        out.append(re.sub(r"\s+", " ", _h.unescape(s)).strip())
    return tuple(out)


def merge_button_rows(html: str, markup: list, unit_id: str = "") -> str:
    """
    Put real (registered) markup buttons into Rich HTML without duplicates.

    - a row already in `html` with the same button labels is REPLACED by the
      generated one (so it gets a working callback instead of `noop`);
    - module-authored rows with other labels are kept as is;
    - rows missing from `html` are appended.
    Call after `generate_markup()` so `_callback_data` exists.
    """
    if not isinstance(html, str) or not markup:
        return html
    gen_rows = []
    for row in markup:
        r = markup_to_tg_rows([row if isinstance(row, (list, tuple)) else [row]], unit_id)
        if r:
            gen_rows.append(r)
    if not gen_rows:
        return html
    append_missing = "<tg-button" not in html.lower()
    for g in gen_rows:
        key = _row_texts(g)
        replaced = False

        def _sub(m: re.Match) -> str:
            nonlocal replaced
            if not replaced and _row_texts(m.group(0)) == key:
                replaced = True
                return g
            return m.group(0)

        html = _TG_ROW_RE.sub(_sub, html)
        if not replaced and append_missing:
            html = html.rstrip() + "\n" + g
    return html


def to_rich_compatible(html: str) -> str:
    """Normalize classic / Heroku-style HTML to official Rich HTML tags."""
    if not html or not isinstance(html, str):
        return html or ""
    # Strip HTML comments (break some parsers)
    html = re.sub(r"<!--.*?-->", "", html, flags=re.S)
    # <emoji document_id=ID>X</emoji> → <tg-emoji emoji-id="ID">X</tg-emoji>
    html = re.sub(
        r'<emoji\s+document_id=["\']?(\d+)["\']?\s*>\s*([^<]*)</emoji>',
        r'<tg-emoji emoji-id="\1">\2</tg-emoji>',
        html,
        flags=re.I,
    )
    html = re.sub(
        r'<tg-emoji\s+emoji-id=(\d+)\s*>',
        r'<tg-emoji emoji-id="\1">',
        html,
        flags=re.I,
    )
    # Normalize <table ...> → bordered striped compact (drop unknown attrs like padding)
    html = re.sub(
        r"<table\b[^>]*>",
        '<table bordered striped compact>',
        html,
        flags=re.I,
    )
    # <button url="URL">text</button>
    def _btn_url(m: re.Match) -> str:
        url = m.group(1)
        text = (m.group(2) or "•").strip()
        return f'<tg-button type="url" style="primary" url="{url}">{text}</tg-button>'
    html = re.sub(
        r'<button\s+url=["\']([^"\']+)["\']\s*>(.*?)</button>',
        _btn_url,
        html,
        flags=re.I | re.S,
    )
    # <button switch="query">text</button>
    def _btn_sw(m: re.Match) -> str:
        q = m.group(1) or ""
        text = (m.group(2) or "•").strip()
        return (
            f'<tg-button type="switch_inline_query_current_chat" '
            f'style="primary" query="{q}">{text}</tg-button>'
        )
    html = re.sub(
        r'<button\s+switch=["\']([^"\']*)["\']\s*>(.*?)</button>',
        _btn_sw,
        html,
        flags=re.I | re.S,
    )
    # Wrap loose tg-buttons into a row
    if "<tg-button" in html and "tg-button-row" not in html.lower():
        def _wrap_row(m: re.Match) -> str:
            return f'<tg-button-row align="center">{m.group(0)}</tg-button-row>'
        html = re.sub(
            r'(?:<tg-button\b[^>]*>.*?</tg-button>\s*){1,8}',
            _wrap_row,
            count=1,
            string=html,
            flags=re.I | re.S,
        )
    return html



def parse_rich_url_buttons(spec: str) -> str:
    """
    Config string "Text|https://..., Text2|url2" → official <tg-button-row> HTML.
    """
    if not spec or not str(spec).strip():
        return ""
    btns = []
    for part in str(spec).split(","):
        part = part.strip()
        if "|" not in part:
            continue
        t, u = part.split("|", 1)
        t, u = t.strip(), u.strip()
        if t and u.startswith(("http://", "https://", "tg://")):
            btns.append(tg_button(t, type="url", url=u, style="primary"))
    if not btns:
        return ""
    # split into rows of max 3
    rows = []
    for i in range(0, len(btns), 3):
        rows.append(tg_button_row(btns[i : i + 3], align="center"))
    return "\n".join(rows)



def pack_inline_message_id(mid) -> str | None:
    """TL InputBotInlineMessageID/64 → Bot API inline_message_id string."""
    if mid is None:
        return None
    if isinstance(mid, str):
        s = mid.strip()
        # Reject useless str(TL object) representations
        if not s or s.startswith("<") or "InputBotInlineMessage" in s:
            return None
        return s
    try:
        import struct
        from hikkaritl.tl import types as tl_types
        try:
            from hikkaritl.utils import _encode_telegram_base64
        except Exception:
            import base64
            def _encode_telegram_base64(b: bytes):
                return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")

        if isinstance(mid, tl_types.InputBotInlineMessageID):
            return _encode_telegram_base64(
                struct.pack("<iiiq", int(mid.dc_id), int(mid.id), 0, int(mid.access_hash))
            )
        if isinstance(mid, tl_types.InputBotInlineMessageID64):
            owner = int(mid.owner_id)
            # Old Bot API format only fits owner in i32. Modern user ids (e.g. 8e9+)
            # do NOT fit — packing produces invalid imid. Return None so caller
            # uses MTProto EditInlineBotMessageRequest with the TL object instead.
            if owner > 0x7FFFFFFF or owner < -0x80000000:
                logger.debug(
                    "pack_inline_message_id: owner_id=%s does not fit i32, skip Bot API pack",
                    owner,
                )
                return None
            return _encode_telegram_base64(
                struct.pack(
                    "<iiiq",
                    int(mid.dc_id),
                    int(mid.id),
                    int(owner),
                    int(mid.access_hash),
                )
            )
    except Exception as e:
        logger.debug("pack_inline_message_id failed: %s", e)
    return None


async def edit_rich_message(
    token: str,
    html: str,
    *,
    inline_message_id: str | None = None,
    chat_id: int | str | None = None,
    message_id: int | None = None,
    reply_markup: dict | list | None = None,
) -> bool:
    """
    Edit an existing message to a Rich Message (Bot API editMessageText + rich_message).
    """
    if not token or not html:
        return False
    payload: dict[str, Any] = {
        "rich_message": {
            "html": html,
            "skip_entity_detection": True,
        },
    }
    if reply_markup is not None:
        if isinstance(reply_markup, dict) and "inline_keyboard" in reply_markup:
            payload["reply_markup"] = reply_markup
        elif isinstance(reply_markup, list):
            payload["reply_markup"] = {"inline_keyboard": reply_markup}
    if inline_message_id is not None:
        packed = pack_inline_message_id(inline_message_id)
        if packed:
            payload["inline_message_id"] = packed
        elif chat_id is None or message_id is None:
            logger.warning(
                "editMessageText(rich): cannot pack imid type=%s",
                type(inline_message_id).__name__,
            )
            return False
    elif chat_id is not None and message_id is not None:
        payload["chat_id"] = chat_id
        payload["message_id"] = int(message_id)
    else:
        return False
    url = API.format(token=token, method="editMessageText")
    try:
        timeout = aiohttp.ClientTimeout(total=20)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(url, json=payload) as resp:
                data = await resp.json(content_type=None)
                if not data.get("ok"):
                    logger.warning(
                        "editMessageText(rich) failed: %s",
                        data.get("description") or data,
                    )
                    return False
                return True
    except Exception as e:
        logger.warning("editMessageText(rich) error: %s", e)
        return False


def html_table(
    rows: list[tuple[str, str]],
    *,
    header: tuple[str, str] = ("Component", "Current release"),
) -> str:
    import html as html_mod
    h0, h1 = header
    body = [
        f"<tr><th>{html_mod.escape(str(h0))}</th>"
        f"<th>{html_mod.escape(str(h1))}</th></tr>"
    ]

    def _cell(s: str) -> str:
        s = str(s)
        # keep intentional rich tags (tg-emoji, a, b, code, emoji)
        if "<" in s and ">" in s:
            return s
        return html_mod.escape(s)

    for k, v in rows:
        body.append(f"<tr><td>{_cell(k)}</td><td>{_cell(v)}</td></tr>")
    return f"<table bordered striped>{''.join(body)}</table>"


def build_info_html(
    *,
    title: str,
    rows: list[tuple[str, str]],
    footer: str = "",
    header: tuple[str, str] = ("Component", "Current release"),
    banner_url: str | None = None,
    quote: bool = False,
) -> str:
    """Official Rich HTML (html field) for answerInlineQuery / sendRichMessage."""
    parts: list[str] = []
    if banner_url and str(banner_url).startswith(("http://", "https://")):
        fig = (
            f'<figure><img src="{banner_url}"/>'
            f"<figcaption>{title}</figcaption></figure>"
        )
        if quote:
            fig = "<blockquote>\n" + fig + "\n</blockquote>"
        parts.append(fig)
    parts.append(f"<h2>{title}</h2>")
    parts.append(html_table(rows, header=header))
    if footer:
        parts.append(f"<p><i>{footer}</i></p>")
    return "\n".join(parts)




def _resolve_chat_id(chat_id) -> int | str | None:
    if chat_id is None:
        return None
    if isinstance(chat_id, bool):
        return None
    if isinstance(chat_id, int):
        return chat_id
    if isinstance(chat_id, str):
        s = chat_id.strip()
        if s.startswith("@"):
            return s
        try:
            return int(s)
        except ValueError:
            return s
    for attr in ("user_id", "channel_id", "chat_id"):
        v = getattr(chat_id, attr, None)
        if isinstance(v, int) and v:
            if attr == "channel_id":
                return int(f"-100{v}")
            if attr == "chat_id":
                return -abs(v)
            return v
    return None


def _find_bot_token(client) -> str | None:
    token = None
    try:
        inline = getattr(client, "hikkari_inline", None) or getattr(
            getattr(client, "loader", None), "inline", None
        )
        if inline is not None:
            token = (
                getattr(inline, "_token", None)
                or getattr(inline, "token", None)
                or getattr(inline, "bot_token", None)
            )
        if not token:
            db = getattr(client, "hikkari_db", None) or getattr(
                getattr(client, "loader", None), "_db", None
            )
            if db is not None:
                for ns, key in (
                    ("hikkari.inline", "bot_token"),
                    ("hikka.inline", "bot_token"),
                    ("heroku.inline", "bot_token"),
                ):
                    token = db.get(ns, key, None)
                    if token:
                        break
    except Exception:
        logger.debug("token lookup error", exc_info=True)
    if token:
        return str(token).strip()
    return None


async def send_rich_message(
    token: str,
    chat_id: int | str,
    html: str,
    *,
    message_thread_id: int | None = None,
    reply_to_message_id: int | None = None,
    reply_markup: dict | None = None,
) -> dict | None:
    """
    Official Bot API sendRichMessage.
    Payload uses rich_message.html (NOT fake rich_text blocks).
    """
    if not token or not html:
        return None
    payload: dict[str, Any] = {
        "chat_id": chat_id,
        "rich_message": {
            "html": html,
            "skip_entity_detection": True,
        },
    }
    if message_thread_id is not None:
        payload["message_thread_id"] = int(message_thread_id)
    if reply_to_message_id is not None:
        payload["reply_parameters"] = {"message_id": int(reply_to_message_id)}
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup

    url = API.format(token=token, method="sendRichMessage")
    try:
        timeout = aiohttp.ClientTimeout(total=25)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(url, json=payload) as resp:
                data = await resp.json(content_type=None)
                if not data.get("ok"):
                    logger.warning(
                        "sendRichMessage failed chat=%s desc=%s",
                        chat_id,
                        data.get("description") or data,
                    )
                    return None
                logger.info("sendRichMessage OK chat=%s", chat_id)
                return data.get("result")
    except Exception as e:
        logger.warning("sendRichMessage request error: %s", e)
        return None


async def try_send_rich(
    client,
    chat_id,
    html: str,
    **kwargs,
) -> bool:
    """
    Send Rich Message via inline bot token.
    Tries current chat, then falls back to owner's user id (bot DM).
    """
    token = _find_bot_token(client)
    if not token:
        logger.warning(
            "sendRichMessage skipped: no bot token "
            "(create inline bot / .yesbot / .ch_bot_token)"
        )
        return False

    candidates: list[int | str] = []
    cid = _resolve_chat_id(chat_id)
    if cid is not None:
        candidates.append(cid)

    # Do NOT fall back to bot DM — that spamms owner PM when Rich fails in chat.

    last_ok = False
    for target in candidates:
        result = await send_rich_message(token, target, html, **kwargs)
        if result is not None:
            last_ok = True
            break
    return last_ok



def strip_external_media_for_inline(html: str) -> str:
    """
    Soften external media for answerInlineQuery.

    Keep the FIRST banner <figure> (img or video) so config/help banners
    still show via @bot. Drop slideshow / audio and extra figures that
    often trigger EXTERNAL_MEDIA_NOT_SUPPORTED.
    """
    if not html:
        return html
    text = str(html)
    text = re.sub(
        r"<tg-slideshow\b[^>]*>.*?</tg-slideshow>",
        "",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    text = re.sub(
        r"<audio\b[^>]*>.*?</audio>",
        "",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )

    figures = list(
        re.finditer(r"<figure\b[^>]*>.*?</figure>", text, flags=re.I | re.S)
    )
    if not figures:
        return text.strip() or str(html)

    kept = False
    out = []
    last = 0
    for m in figures:
        out.append(text[last : m.start()])
        body = m.group(0)
        low = body.lower()
        is_banner = ("<img" in low or "<video" in low) and "src=" in low
        is_audio = "<audio" in low
        if is_audio:
            last = m.end()
            continue
        if is_banner and not kept:
            out.append(body)
            kept = True
        else:
            cap = re.search(
                r"<figcaption\b[^>]*>(.*?)</figcaption>",
                body,
                flags=re.I | re.S,
            )
            if cap:
                out.append(f"<p>{cap.group(1)}</p>")
        last = m.end()
    out.append(text[last:])
    cleaned = "".join(out).strip()
    return cleaned if cleaned else str(html)



def strip_all_media(html: str) -> str:
    if not html:
        return html
    text = str(html)
    for tag in ("tg-slideshow", "audio", "video"):
        text = re.sub(
            rf"<{tag}\b[^>]*>.*?</{tag}>", "", text, flags=re.I | re.S
        )

    def _figure(m):
        cap = re.search(
            r"<figcaption\b[^>]*>(.*?)</figcaption>", m.group(0), flags=re.I | re.S
        )
        return f"<p>{cap.group(1)}</p>" if cap else ""

    text = re.sub(r"<figure\b[^>]*>.*?</figure>", _figure, text, flags=re.I | re.S)
    text = re.sub(r"<img\b[^>]*>", "", text, flags=re.I)
    return text.strip() or str(html)


async def answer_inline_rich(
    token: str,
    inline_query_id: str | int,
    html: str,
    *,
    title: str = "Hikkari",
    description: str = "Rich message",
    result_id: str | None = None,
    reply_markup: dict | None = None,
    thumbnail_url: str | None = None,
) -> bool:
    """
    Answer an inline query with a native Rich Message (via @bot).
    On EXTERNAL_MEDIA_NOT_SUPPORTED automatically retries without external
    media (audio/img/slideshow) so text/tables still deliver as Rich.
    """
    if not token or not inline_query_id or not html:
        return False

    async def _post(html_body: str, thumb: str | None, rid_suffix: str = "") -> tuple[bool, str]:
        rid = (result_id or "rich_" + str(abs(hash(html_body)))[:12]) + rid_suffix
        rid = rid[:64]
        article: dict[str, Any] = {
            "type": "article",
            "id": rid,
            "title": (title or "Hikkari")[:64],
            "description": (description or "")[:120],
            "input_message_content": {
                "rich_message": {
                    "html": html_body,
                    "skip_entity_detection": True,
                }
            },
        }
        if thumb and str(thumb).startswith(("http://", "https://")):
            article["thumbnail_url"] = str(thumb)
        if reply_markup is not None:
            article["reply_markup"] = reply_markup
        payload = {
            "inline_query_id": str(inline_query_id),
            "results": [article],
            "cache_time": 0,
            "is_personal": True,
        }
        url = API.format(token=token, method="answerInlineQuery")
        try:
            timeout = aiohttp.ClientTimeout(total=20)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(url, json=payload) as resp:
                    data = await resp.json(content_type=None)
                    if data.get("ok"):
                        return True, ""
                    desc = str(data.get("description") or data)
                    return False, desc
        except Exception as e:
            return False, str(e)

    # 1) full HTML (no external thumbnail — often triggers EXTERNAL_MEDIA)
    ok, err = await _post(html, None)
    if ok:
        logger.info("answerInlineQuery(rich) OK id=%s", inline_query_id)
        return True
    logger.warning("answerInlineQuery(rich) failed: %s", err)

    # 2) EXTERNAL_MEDIA → drop video/audio only, keep <img> banner
    if "EXTERNAL_MEDIA" in err.upper() or "MEDIA" in err.upper():
        import re as _re
        stripped = _re.sub(
            r"<figure\b[^>]*>\s*<video\b[^>]*>.*?</figure>",
            "",
            html,
            flags=_re.I | _re.S,
        )
        stripped = _re.sub(
            r"<audio\b[^>]*>.*?</audio>",
            "",
            stripped,
            flags=_re.I | _re.S,
        )
        stripped = strip_external_media_for_inline(stripped)
        if stripped and stripped != html:
            ok2, err2 = await _post(stripped, None, rid_suffix="_nm")
            if ok2:
                logger.info(
                    "answerInlineQuery(rich) OK without external media id=%s",
                    inline_query_id,
                )
                return True
            err = err2 or err
        bare = strip_all_media(html)
        if bare and bare != stripped:
            ok3, err3 = await _post(bare, None, rid_suffix="_nm2")
            if ok3:
                logger.info(
                    "answerInlineQuery(rich) OK without any media id=%s",
                    inline_query_id,
                )
                return True
            err = err3 or err
        if reply_markup is not None:
            reply_markup = None
            ok4, err4 = await _post(bare or html, None, rid_suffix="_nm3")
            if ok4:
                logger.info(
                    "answerInlineQuery(rich) OK without media and keyboard id=%s",
                    inline_query_id,
                )
                return True
            err = err4 or err

    # single warning (avoid log spam from callers retrying)
    logger.warning("answerInlineQuery(rich) failed: %s", err)
    return False
