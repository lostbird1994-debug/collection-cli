#!/usr/bin/env python3
"""朝花夕拾命令行工具（zhs）。

只通过 App 后端已经开放的 HTTPS API 操作资料库，不直接读写数据库。
默认连接内测版（internal，端口 48180）；可用 --edition / --port / --identity-dir 切换。

用法示例：
    zhs status
    zhs search 关键词
    zhs list --tag 读书 --limit 20
    zhs show <id>
    zhs add "https://www.xiaohongshu.com/..."
    zhs memo add "今天的想法" --tag 复盘
    zhs tag add <id> 读书 值得反复看
    zhs post ./1.jpg ./2.png --title "标题" --content "正文" --tag 旅行
    zhs trash <id>
    zhs api GET /api/health
"""
from __future__ import annotations

import argparse
import json
import os
import re
import ssl
import subprocess
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Optional

__version__ = "0.1.2"

EDITION_PORTS = {
    "internal": 48180,
    "preview": 48182,
    "test": 48183,
    "user": 48184,
}
EDITION_DIRS = {
    "internal": "Collection",
    "preview": "CollectionPreview",
    "test": "CollectionTest",
    "user": "CollectionUser",
}
PROVIDER_PATTERNS = [
    ("xhs", ("xiaohongshu.com", "xhslink.com")),
    ("bilibili", ("bilibili.com", "b23.tv", "bili2233.cn")),
    ("douyin", ("douyin.com", "iesdouyin.com")),
    ("wechat", ("mp.weixin.qq.com",)),
    ("youtube", ("youtube.com", "youtu.be")),
    ("x", ("x.com", "twitter.com")),
    ("tiktok", ("tiktok.com",)),
    ("instagram", ("instagram.com",)),
    ("weibo", ("weibo.com", "weibo.cn")),
]
URL_RE = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+")
POST_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".heic", ".heif"}
POST_VIDEO_SUFFIXES = {".mp4", ".mov", ".m4v", ".webm", ".avi", ".mkv"}
POST_MIME_TYPES = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif",
    ".webp": "image/webp", ".bmp": "image/bmp", ".heic": "image/heic", ".heif": "image/heif",
    ".mp4": "video/mp4", ".mov": "video/quicktime", ".m4v": "video/x-m4v", ".webm": "video/webm",
    ".avi": "video/x-msvideo", ".mkv": "video/x-matroska",
}


class ApiError(RuntimeError):
    def __init__(self, status: int, detail: Any, payload: Any = None) -> None:
        self.status = status
        self.detail = detail
        self.payload = payload
        if isinstance(detail, str):
            message = detail
        else:
            message = json.dumps(detail, ensure_ascii=False)
        super().__init__(message)


class ConfirmationRequired(RuntimeError):
    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = payload
        super().__init__(str(payload.get("message") or "该操作需要确认。"))


# ---------------------------------------------------------------------------
# 纯工具函数（可单测）
# ---------------------------------------------------------------------------

def infer_provider(url: str) -> Optional[str]:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    for provider, suffixes in PROVIDER_PATTERNS:
        for suffix in suffixes:
            if host == suffix or host.endswith("." + suffix):
                return provider
    return None


def extract_urls(text: str) -> list[str]:
    """从分享文案里抠出所有链接，保持出现顺序，去掉尾部中文标点。"""
    found = []
    for raw in URL_RE.findall(text or ""):
        url = raw.rstrip("，。！？；：、）】》」』,.;:!?)]}>\"'")
        if url and url not in found:
            found.append(url)
    return found


def encode_multipart(fields: list[tuple[str, str]], files: list[tuple[str, Path]]) -> tuple[bytes, str]:
    """把普通字段和文件拼成 multipart/form-data 请求体（不引第三方库）。"""
    boundary = "----zhs" + uuid.uuid4().hex
    parts: list[bytes] = []
    for name, value in fields:
        parts.append(f"--{boundary}\r\n".encode("ascii"))
        parts.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        parts.append(str(value).encode("utf-8") + b"\r\n")
    for name, path in files:
        mime = POST_MIME_TYPES.get(path.suffix.lower(), "application/octet-stream")
        filename = path.name.replace('"', "%22")
        parts.append(f"--{boundary}\r\n".encode("ascii"))
        parts.append(
            f'Content-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'.encode("utf-8")
        )
        parts.append(f"Content-Type: {mime}\r\n\r\n".encode("ascii"))
        parts.append(path.read_bytes() + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode("ascii"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def dwidth(text: str) -> int:
    total = 0
    for char in text:
        total += 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
    return total


def truncate(text: str, width: int) -> str:
    text = str(text or "").replace("\n", " ")
    if width <= 0:
        return ""
    if dwidth(text) <= width:
        return text
    target = max(1, width - 1)
    out = []
    used = 0
    for char in text:
        step = 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
        if used + step > target:
            break
        out.append(char)
        used += step
    return "".join(out) + "…"


def pad(text: str, width: int) -> str:
    return text + " " * max(0, width - dwidth(text))


def render_table(headers: list[str], rows: list[list[str]], limits: Optional[list[int]] = None) -> str:
    if not rows:
        return "（没有结果）"
    limits = limits or [60] * len(headers)
    cells = [[truncate(str(cell if cell is not None else ""), limits[index] if index < len(limits) else 60) for index, cell in enumerate(row)] for row in rows]
    widths = []
    for index, header in enumerate(headers):
        widths.append(max([dwidth(header)] + [dwidth(row[index]) for row in cells]))
    lines = ["  ".join(pad(header, widths[index]) for index, header in enumerate(headers)).rstrip()]
    lines.append("  ".join("-" * widths[index] for index in range(len(headers))))
    for row in cells:
        lines.append("  ".join(pad(cell, widths[index]) for index, cell in enumerate(row)).rstrip())
    return "\n".join(lines)


def short_date(value: Any) -> str:
    text = str(value or "")
    return text[:10] if len(text) >= 10 else text


def tags_text(card: dict[str, Any]) -> str:
    tags = list(card.get("manual_tags") or []) + [t for t in (card.get("tags") or []) if t not in (card.get("manual_tags") or [])]
    return "、".join(str(tag) for tag in tags if str(tag).strip())


def entry_card_row(card: dict[str, Any]) -> list[str]:
    return [
        str(card.get("id") or ""),
        str(card.get("title") or "（无标题）"),
        str(card.get("author") or ""),
        tags_text(card),
        short_date(card.get("collected_at") or card.get("updated_at")),
    ]


ENTRY_HEADERS = ["ID", "标题", "作者", "标签", "时间"]
ENTRY_LIMITS = [40, 42, 14, 24, 10]


# ---------------------------------------------------------------------------
# 连接与请求
# ---------------------------------------------------------------------------

def resolve_ca_file(identity_dir: Path) -> Path:
    root = identity_dir.expanduser()
    manifest_path = root / "identity.json"
    if not manifest_path.is_file():
        raise RuntimeError(f"找不到 HTTPS 身份文件：{manifest_path}（App 是否运行过？）")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise RuntimeError(f"读取 HTTPS 身份文件失败：{manifest_path}（{error}）") from error
    generation = manifest.get("ca_dir")
    if not isinstance(generation, str) or not re.fullmatch(r"ca-[0-9a-f]{32}", generation):
        raise RuntimeError(f"HTTPS 身份文件格式无效：{manifest_path}")
    ca_file = root / generation / "ca.pem"
    if not ca_file.is_file():
        raise RuntimeError(f"找不到本机 CA 证书：{ca_file}")
    return ca_file


def resolve_connection(args: argparse.Namespace) -> tuple[int, Path]:
    """返回 (端口, CA 文件路径)。优先级：显式参数 > 环境变量 > 按版本推导。"""
    port_arg = getattr(args, "port", None) or os.getenv("ZHS_PORT")
    edition_arg = getattr(args, "edition", None) or os.getenv("ZHS_EDITION")
    ca_arg = getattr(args, "ca", None) or os.getenv("ZHS_CA")
    identity_arg = getattr(args, "identity_dir", None) or os.getenv("ZHS_IDENTITY_DIR")

    edition = str(edition_arg or "").strip().lower()
    if port_arg:
        port = int(port_arg)
        if not edition:
            edition = next((name for name, value in EDITION_PORTS.items() if value == port), "internal")
    else:
        edition = edition or "internal"
        if edition not in EDITION_PORTS:
            raise RuntimeError(f"未知版本：{edition}（可选：internal / preview / test / user）")
        port = EDITION_PORTS[edition]

    if ca_arg:
        return port, Path(ca_arg).expanduser()
    if identity_arg:
        return port, resolve_ca_file(Path(identity_arg).expanduser())
    directory_name = EDITION_DIRS.get(edition, "Collection")
    identity_dir = Path.home() / "Library" / "Application Support" / directory_name / "https"
    return port, resolve_ca_file(identity_dir)


class Client:
    def __init__(self, port: int, ca_file: Path, timeout: float = 60.0) -> None:
        self.base = f"https://127.0.0.1:{port}"
        self.port = port
        self.ca_file = ca_file
        self.timeout = timeout
        context = ssl.create_default_context(cafile=str(ca_file))
        # 本机直连，绕开系统/环境代理，避免 127.0.0.1 被代理劫持
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPSHandler(context=context),
        )
        self._entries: Optional[list[dict[str, Any]]] = None

    def _send(
        self,
        method: str,
        url: str,
        *,
        body: Optional[bytes],
        content_type: Optional[str],
        timeout: Optional[float],
    ) -> Any:
        headers = {"Accept": "application/json"}
        if body is not None and content_type:
            headers["Content-Type"] = content_type
        request = urllib.request.Request(url, data=body, headers=headers, method=method.upper())
        try:
            with self.opener.open(request, timeout=timeout or self.timeout) as response:
                raw = response.read()
                response_type = response.headers.get("Content-Type", "")
                if not raw:
                    return None
                if "json" in response_type or raw[:1] in (b"{", b"[") or raw[:1] in (b'"',):
                    try:
                        return json.loads(raw.decode("utf-8"))
                    except ValueError:
                        pass
                return raw.decode("utf-8", errors="replace")
        except urllib.error.HTTPError as error:
            raw = error.read()
            payload: Any = None
            detail: Any = raw.decode("utf-8", errors="replace") or str(error)
            try:
                payload = json.loads(raw.decode("utf-8"))
                if isinstance(payload, dict) and "detail" in payload:
                    detail = payload["detail"]
            except ValueError:
                pass
            raise ApiError(error.code, detail, payload) from error
        except urllib.error.URLError as error:
            raise RuntimeError(
                f"连接后端失败（{self.base}）：{error.reason}。请确认朝花夕拾 App 正在运行（zhs status 可检查）。"
            ) from error

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[dict[str, Any]] = None,
        data: Any = None,
        timeout: Optional[float] = None,
    ) -> Any:
        url = self.base + (path if path.startswith("/") else "/" + path)
        if params:
            cleaned = {key: value for key, value in params.items() if value not in (None, "")}
            if cleaned:
                url += ("&" if "?" in url else "?") + urllib.parse.urlencode(cleaned, doseq=True)
        body = None
        content_type = None
        if data is not None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            content_type = "application/json"
        return self._send(method, url, body=body, content_type=content_type, timeout=timeout)

    def post_multipart(
        self,
        path: str,
        fields: dict[str, Any],
        files: list[tuple[str, Path]],
        timeout: float = 300.0,
    ) -> Any:
        url = self.base + (path if path.startswith("/") else "/" + path)
        body, content_type = encode_multipart([(key, str(value)) for key, value in fields.items()], files)
        return self._send("POST", url, body=body, content_type=content_type, timeout=timeout)

    def get(self, path: str, **params: Any) -> Any:
        return self.request("GET", path, params=params)

    def post(self, path: str, payload: Any = None, **kwargs: Any) -> Any:
        return self.request("POST", path, data=payload if payload is not None else {}, **kwargs)

    def patch(self, path: str, payload: Any) -> Any:
        return self.request("PATCH", path, data=payload)

    def delete(self, path: str, payload: Any = None) -> Any:
        return self.request("DELETE", path, data=payload)

    # ---- 便捷查询 ----
    def entries(self, include_deleted: bool = False) -> list[dict[str, Any]]:
        if self._entries is None:
            data = self.request("GET", "/api/entries", params={"include_deleted": "true"})
            self._entries = data if isinstance(data, list) else []
        if include_deleted:
            return self._entries
        return [item for item in self._entries if not item.get("is_deleted")]

    def resolve_entry(self, value: str) -> str:
        raw = str(value or "").strip()
        if not raw:
            raise RuntimeError("缺少收藏 ID。")
        cards = self.entries(include_deleted=True)
        ids = [str(card.get("id") or "") for card in cards]
        if raw in ids:
            return raw
        matches = [entry_id for entry_id in ids if entry_id.startswith(raw)]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise RuntimeError(f"ID 前缀 {raw} 匹配到多条收藏，请写全一点：\n" + "\n".join(matches[:10]))
        raise RuntimeError(f"未找到收藏：{raw}（用 zhs list 或 zhs search 查 ID）")


# ---------------------------------------------------------------------------
# 输出
# ---------------------------------------------------------------------------

def emit_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def log(message: str) -> None:
    print(message)


# ---------------------------------------------------------------------------
# 命令实现
# ---------------------------------------------------------------------------

def cmd_status(client: Client, args: argparse.Namespace) -> int:
    health = client.get("/api/health")
    if args.json:
        emit_json(health)
        return 0
    edition = health.get("edition") or ""
    log(f"朝花夕拾后端：{health.get('status')}（版本 {health.get('build_version') or '?'}，{edition}）")
    log(f"地址：https://127.0.0.1:{client.port}  PID {health.get('pid')}")
    log(f"收藏：{health.get('entry_count')} 条    收件箱/导入队列：{health.get('inbox_count')} 条")
    log(f"数据目录：{health.get('data_dir')}")
    return 0


def cmd_search(client: Client, args: argparse.Namespace) -> int:
    data = client.get("/api/agent/search", scope=args.scope, q=args.query, limit=args.limit)
    if args.json:
        emit_json(data)
        return 0
    entries = data.get("entries") or []
    memos = data.get("memos") or []
    themes = data.get("themes") or []
    log(f"关键词：{data.get('query') or args.query}")
    if entries:
        log(f"\n收藏（{len(entries)} 条）：")
        log(render_table(ENTRY_HEADERS, [entry_card_row(item) for item in entries], ENTRY_LIMITS))
    if memos:
        log(f"\n笔记（{len(memos)} 条）：")
        log(render_table(["ID", "标题", "时间"], [[str(m.get("id") or ""), str(m.get("title") or ""), short_date(m.get("updated_at") or m.get("collected_at"))] for m in memos], [40, 42, 10]))
    if themes:
        log(f"\n主题（{len(themes)} 个）：" + "、".join(str(item.get("name") or "") for item in themes))
    if not (entries or memos or themes):
        log("（没有找到匹配内容）")
    return 0


def _resolve_theme_id(client: Client, value: str) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    data = client.get("/api/tag-categories")
    categories = data.get("categories") if isinstance(data, dict) else []
    for category in categories or []:
        if str(category.get("id") or "") == raw:
            return raw
    for category in categories or []:
        if str(category.get("name") or "").strip() == raw:
            return str(category.get("id") or "")
    raise RuntimeError(f"未找到主题：{raw}（用 zhs themes 查看主题列表）")


def cmd_list(client: Client, args: argparse.Namespace) -> int:
    cards = client.entries(include_deleted=bool(args.deleted))
    if args.deleted:
        cards = [card for card in cards if card.get("is_deleted")]
    if args.theme:
        theme_id = _resolve_theme_id(client, args.theme)
        cards = [card for card in cards if theme_id in [str(item) for item in (card.get("theme_ids") or [])] or theme_id in [str(item) for item in (card.get("category_ids") or [])]]
    for tag in args.tag or []:
        wanted = str(tag).strip()
        if not wanted:
            continue
        cards = [card for card in cards if wanted.casefold() in {str(item).strip().casefold() for item in (card.get("manual_tags") or [])}]
    if args.query:
        keyword = args.query.casefold()
        cards = [
            card
            for card in cards
            if keyword in " ".join([str(card.get("title") or ""), str(card.get("summary") or ""), str(card.get("author") or "")]).casefold()
        ]
    total = len(cards)
    limit = len(cards) if args.limit <= 0 else min(total, args.limit)
    cards = cards[:limit]
    if args.json:
        emit_json(cards)
        return 0
    log(render_table(ENTRY_HEADERS, [entry_card_row(card) for card in cards], ENTRY_LIMITS))
    log(f"\n共 {total} 条" + (f"，显示前 {limit} 条" if total > limit else ""))
    return 0


def _print_entry_detail(detail: dict[str, Any]) -> None:
    log(f"标题：{detail.get('title') or '（无标题）'}")
    log(f"ID：{detail.get('id')}")
    if detail.get("author"):
        log(f"作者：{detail.get('author')}")
    if detail.get("source"):
        log(f"来源：{detail.get('source')}")
    if detail.get("source_url"):
        log(f"链接：{detail.get('source_url')}")
    tags = detail.get("tags") or []
    if tags:
        log(f"标签：{'、'.join(str(tag) for tag in tags)}")
    themes = detail.get("themes") or []
    if themes:
        names = [str(item.get("name") if isinstance(item, dict) else item) for item in themes]
        log(f"主题：{'、'.join(names)}")
    for key, label in (("summary", "摘要"), ("key_points", "要点"), ("content", "正文"), ("notes", "笔记")):
        value = detail.get(key)
        if isinstance(value, list):
            if value:
                log(f"{label}：\n" + "\n".join(f"  - {item}" for item in value))
        elif str(value or "").strip():
            log(f"{label}：\n{value}")


def cmd_show(client: Client, args: argparse.Namespace) -> int:
    entry_id = client.resolve_entry(args.entry_id)
    detail = client.get(f"/api/organization/entries/{entry_id}/detail")
    if args.json:
        emit_json(detail)
        return 0
    _print_entry_detail(detail if isinstance(detail, dict) else {"content": detail})
    return 0


def cmd_open(client: Client, args: argparse.Namespace) -> int:
    entry_id = client.resolve_entry(args.entry_id)
    if sys.platform != "darwin":
        raise RuntimeError("open 只在 macOS 上可用。")
    subprocess.run(["open", f"collection://entry/{entry_id}"], check=False)
    log(f"已在朝花夕拾中打开：{entry_id}")
    return 0


def _read_text_argument(value: Optional[str], *, empty_hint: str) -> str:
    if value:
        return value
    if not sys.stdin.isatty():
        text = sys.stdin.read()
        return text.strip("\n")
    raise RuntimeError(empty_hint)


def cmd_add(client: Client, args: argparse.Namespace) -> int:
    raw_items = list(args.urls)
    if not raw_items:
        if sys.stdin.isatty():
            raise RuntimeError("请提供链接，例如：zhs add \"https://www.xiaohongshu.com/explore/...\"")
        raw_items = [sys.stdin.read()]
    urls: list[str] = []
    for item in raw_items:
        found = extract_urls(item)
        urls.extend(found if found else [item.strip()])
    urls = [url for url in dict.fromkeys(urls) if url]
    if not urls:
        raise RuntimeError("没有识别到链接。")
    results = []
    for url in urls:
        provider = args.provider or infer_provider(url)
        if not provider:
            raise RuntimeError(f"无法识别来源：{url}（可用 --provider 手动指定，如 xhs / bilibili / wechat / douyin）")
        item = client.post(
            "/api/imports",
            {"url": url, "provider": provider, "mode": "standard", "source": "CLI"},
        )
        results.append(item)
    if args.json:
        emit_json(results if len(results) > 1 else results[0])
        return 0
    for item in results:
        if isinstance(item, dict):
            log(f"已加入导入队列：{item.get('id')}  阶段={item.get('stage')}  {item.get('title') or ''}  [{item.get('provider') or ''}]")
        else:
            log(str(item))
    log("查看进度：zhs inbox")
    return 0


def cmd_import_local(client: Client, args: argparse.Namespace) -> int:
    files = []
    for raw in args.paths:
        path = Path(raw).expanduser().resolve()
        if not path.exists():
            raise RuntimeError(f"找不到文件：{raw}")
        files.append({"path": str(path)})
    result = client.post("/api/agent/imports/local", {"files": files, "idempotency_key": uuid.uuid4().hex})
    if args.json:
        emit_json(result)
        return 0
    emit_json(result)
    return 0


def _validate_post_file(raw: str) -> Path:
    path = Path(raw).expanduser().resolve()
    if not path.exists():
        raise RuntimeError(f"找不到文件：{raw}")
    if not path.is_file():
        raise RuntimeError(f"不是文件：{raw}")
    suffix = path.suffix.lower()
    if suffix not in POST_IMAGE_SUFFIXES and suffix not in POST_VIDEO_SUFFIXES:
        raise RuntimeError(
            f"不支持的文件类型：{path.name}（只能放图片 jpg/png/webp/heic 等，或视频 mp4/mov/m4v/webm 等）"
        )
    if path.stat().st_size <= 0:
        raise RuntimeError(f"文件是空的：{raw}")
    return path


def cmd_post(client: Client, args: argparse.Namespace) -> int:
    title = (args.title or "").strip()
    if not title:
        raise RuntimeError("请用 --title 指定帖子标题（不会替你自动起标题）。")
    if args.content and args.content_file:
        raise RuntimeError("--content 和 --content-file 只能选一个。")
    content = args.content or ""
    if args.content_file:
        content_path = Path(args.content_file).expanduser()
        if not content_path.is_file():
            raise RuntimeError(f"找不到正文文件：{args.content_file}")
        content = content_path.read_text(encoding="utf-8")
    paths = [_validate_post_file(raw) for raw in args.paths]
    tags = [str(tag).strip() for tag in (args.tag or []) if str(tag).strip()]
    fields = {
        "title": title,
        "author": (args.author or "").strip(),
        "content": content,
        "manual_kind": "post",
        "content_format": "plain",
        "content_blocks": "[]",
        "paper_style": "ruled",
    }
    created = client.post_multipart("/api/entries/manual", fields, [("files", path) for path in paths])
    if not isinstance(created, dict) or not created.get("id"):
        raise RuntimeError("后端没有返回新帖 ID，无法确认创建结果。")
    entry_id = str(created["id"])
    if tags:
        client.patch(f"/api/entries/{entry_id}/tags", {"manual_tags": tags})
        detail = client.get(f"/api/entries/{entry_id}")
        if isinstance(detail, dict):
            created = detail
    media = created.get("preview_media") if isinstance(created.get("preview_media"), list) else []
    visible = [item for item in media if isinstance(item, dict) and not item.get("is_deleted")]
    if len(visible) != len(paths):
        raise RuntimeError(
            f"创建后核对不通过：上传了 {len(paths)} 个文件，帖子里只认到 {len(visible)} 个媒体（{entry_id}）。"
        )
    if args.json:
        emit_json(created)
        return 0
    log(f"已创建原创帖：{entry_id}（1 条帖子，媒体 {len(visible)} 个，与上传的 {len(paths)} 个文件一致）")
    log(f"标题：{created.get('title') or title}")
    if tags:
        shown = created.get("manual_tags") or tags
        log(f"标签：{'、'.join(str(tag) for tag in shown)}")
    return 0


def _memo_row(memo: dict[str, Any]) -> list[str]:
    return [
        str(memo.get("id") or ""),
        str(memo.get("title") or "（无标题）"),
        short_date(memo.get("updated_at") or memo.get("collected_at")),
    ]


def cmd_memo_list(client: Client, args: argparse.Namespace) -> int:
    data = client.get("/api/agent/memos", q=args.query or "", limit=args.limit)
    items = data.get("items") if isinstance(data, dict) else data
    items = items or []
    if args.json:
        emit_json(items)
        return 0
    log(render_table(["ID", "标题", "时间"], [_memo_row(item) for item in items], [40, 46, 10]))
    log(f"\n共 {len(items)} 条")
    return 0


def cmd_memo_show(client: Client, args: argparse.Namespace) -> int:
    memo = client.get(f"/api/agent/memos/{urllib.parse.quote(args.memo_id)}")
    if args.json:
        emit_json(memo)
        return 0
    if not isinstance(memo, dict):
        log(str(memo))
        return 0
    log(f"标题：{memo.get('title') or '（无标题）'}")
    log(f"ID：{memo.get('id')}")
    tags = memo.get("manual_tags") or memo.get("tags") or []
    if tags:
        log(f"标签：{'、'.join(str(tag) for tag in tags)}")
    if memo.get("memo_url"):
        log(f"链接：{memo.get('memo_url')}")
    content = memo.get("content") or memo.get("summary") or ""
    if content:
        log(f"正文：\n{content}")
    return 0


def cmd_memo_add(client: Client, args: argparse.Namespace) -> int:
    if args.content_file:
        content = Path(args.content_file).expanduser().read_text(encoding="utf-8")
    else:
        content = _read_text_argument(args.content, empty_hint="请提供笔记内容，例如：zhs memo add \"今天想到…\"")
    payload: dict[str, Any] = {
        "title": args.title or "",
        "content": content,
        "tags": list(args.tag or []),
        "idempotency_key": uuid.uuid4().hex,
    }
    if args.ref:
        payload["references"] = [{"entry_id": client.resolve_entry(ref), "position": "append"} for ref in args.ref]
    result = client.post("/api/agent/memos", payload)
    if args.json:
        emit_json(result)
        return 0
    if isinstance(result, dict):
        log(f"已创建笔记：{result.get('id') or result.get('entry_id') or ''}  {result.get('title') or ''}")
        if result.get("memo_url"):
            log(f"打开：{result.get('memo_url')}")
    else:
        log(str(result))
    return 0


def cmd_memo_edit(client: Client, args: argparse.Namespace) -> int:
    payload: dict[str, Any] = {"idempotency_key": uuid.uuid4().hex}
    if args.title is not None:
        payload["title"] = args.title
    if args.content is not None:
        payload["content"] = args.content
    if args.content_file:
        payload["content"] = Path(args.content_file).expanduser().read_text(encoding="utf-8")
    if args.tag is not None:
        payload["tags"] = list(args.tag)
    if args.add_ref or args.remove_ref:
        references: dict[str, Any] = {}
        if args.add_ref:
            references["append"] = [{"entry_id": client.resolve_entry(ref)} for ref in args.add_ref]
        if args.remove_ref:
            references["remove"] = [client.resolve_entry(ref) for ref in args.remove_ref]
        payload["references"] = references
    if len(payload) == 1:
        raise RuntimeError("没有要修改的内容（可用 --title / --content / --tag / --add-ref / --remove-ref）。")
    result = client.patch(f"/api/agent/memos/{urllib.parse.quote(args.memo_id)}", payload)
    if args.json:
        emit_json(result)
        return 0
    if isinstance(result, dict):
        log(f"已更新笔记：{result.get('id') or args.memo_id}  {result.get('title') or ''}")
    else:
        log(str(result))
    return 0


def _action_ids(client: Client, values: list[str]) -> list[str]:
    ids: list[str] = []
    for value in values:
        for piece in str(value).split(","):
            if piece.strip():
                ids.append(client.resolve_entry(piece.strip()))
    return list(dict.fromkeys(ids))


def _run_entry_action(client: Client, args: argparse.Namespace, operation: str, **extra: Any) -> int:
    payload = {"operation": operation, "entry_ids": extra.pop("entry_ids", []), **extra, "idempotency_key": uuid.uuid4().hex}
    result = client.post("/api/agent/entries/actions", payload)
    if args.json:
        emit_json(result)
        return 0
    if isinstance(result, dict) and result.get("status") == "confirmation_required":
        raise ConfirmationRequired(result)
    if isinstance(result, dict):
        affected = result.get("affected_items") or []
        action = result.get("action") or {}
        log(f"已完成：{operation}，影响 {len(affected)} 条" + (f"，撤销 ID：{action.get('id')}" if action.get("id") else ""))
        for item in affected[:20]:
            log(f"  - {item.get('entry_id')}  {item.get('title') or ''}  {item.get('action') or ''}")
        if len(affected) > 20:
            log(f"  … 其余 {len(affected) - 20} 条略")
    else:
        emit_json(result)
    return 0


def cmd_tag(client: Client, args: argparse.Namespace) -> int:
    ids = _action_ids(client, (getattr(args, "ids", None) or [args.entry_id]))
    tags = [tag for tag in (args.tags or []) if str(tag).strip()]
    if not ids:
        raise RuntimeError("请指定收藏 ID。")
    if not tags:
        raise RuntimeError("请指定至少一个标签。")
    operation = "add_tags" if args.tag_command == "add" else "remove_tags"
    return _run_entry_action(client, args, operation, entry_ids=ids, tags=tags)


def cmd_pin(client: Client, args: argparse.Namespace) -> int:
    ids = _action_ids(client, args.ids)
    return _run_entry_action(client, args, "set_pinned", entry_ids=ids, enabled=not args.off)


def cmd_gallery(client: Client, args: argparse.Namespace) -> int:
    ids = _action_ids(client, args.ids)
    return _run_entry_action(client, args, "set_gallery", entry_ids=ids, enabled=args.state == "on")


def cmd_trash(client: Client, args: argparse.Namespace) -> int:
    ids = _action_ids(client, args.ids)
    return _run_entry_action(client, args, "trash", entry_ids=ids)


def cmd_restore(client: Client, args: argparse.Namespace) -> int:
    ids = _action_ids(client, args.ids)
    return _run_entry_action(client, args, "restore", entry_ids=ids)


def _confirm_destructive(client: Client, args: argparse.Namespace, operation: str, entry_ids: list[str]) -> int:
    if not args.yes:
        preview = client.post("/api/agent/entries/actions", {"operation": operation, "entry_ids": entry_ids})
        if isinstance(preview, dict) and preview.get("status") == "confirmation_required":
            raise ConfirmationRequired(preview)
    return _run_entry_action(client, args, operation, entry_ids=entry_ids, confirm=True)


def cmd_delete(client: Client, args: argparse.Namespace) -> int:
    ids = _action_ids(client, args.ids)
    return _confirm_destructive(client, args, "permanent_delete", ids)


def cmd_empty_trash(client: Client, args: argparse.Namespace) -> int:
    return _confirm_destructive(client, args, "empty_trash", [])


def cmd_undo(client: Client, args: argparse.Namespace) -> int:
    result = client.post(f"/api/agent/actions/{urllib.parse.quote(args.action_id)}/undo", {})
    if args.json:
        emit_json(result)
        return 0
    if isinstance(result, dict):
        log(f"撤销结果：{result.get('status')}")
        conflicts = result.get("conflicts") or []
        for conflict in conflicts:
            log(f"  冲突：{conflict.get('entry_id') or ''} {conflict.get('reason') or ''}")
    else:
        log(str(result))
    return 0


def cmd_inbox(client: Client, args: argparse.Namespace) -> int:
    if args.inbox_command == "retry":
        if not args.item_id:
            raise RuntimeError("请指定导入任务 ID。")
        result = client.post(f"/api/inbox/{urllib.parse.quote(args.item_id)}/retry", {})
        if args.json:
            emit_json(result)
        else:
            log(f"已重试：{args.item_id}  阶段={result.get('stage') if isinstance(result, dict) else result}")
        return 0
    items = client.get("/api/inbox")
    items = items if isinstance(items, list) else []
    total = len(items)
    if args.limit and args.limit > 0:
        items = items[: args.limit]
    if args.json:
        emit_json(items)
        return 0
    rows = [
        [
            str(item.get("id") or ""),
            str(item.get("stage") or ""),
            str(item.get("provider") or ""),
            str(item.get("title") or ""),
            str(item.get("error_message") or ""),
            str(item.get("published_entry_id") or ""),
        ]
        for item in items
    ]
    log(render_table(["任务ID", "阶段", "来源", "标题", "错误", "入库ID"], rows, [40, 12, 10, 34, 30, 40]))
    log(f"\n共 {total} 条" + (f"，显示前 {len(items)} 条" if total > len(items) else ""))
    return 0


def cmd_themes(client: Client, args: argparse.Namespace) -> int:
    data = client.get("/api/tag-categories")
    if args.json:
        emit_json(data)
        return 0
    categories = (data or {}).get("categories") or []
    if categories:
        rows = []
        for category in categories:
            tags = category.get("tags") or category.get("tag_names") or []
            rows.append(
                [
                    str(category.get("id") or ""),
                    str(category.get("name") or ""),
                    str(category.get("entry_count") if category.get("entry_count") is not None else ""),
                    "、".join(str(tag) for tag in tags) if isinstance(tags, list) else str(tags),
                ]
            )
        log(render_table(["主题ID", "名称", "条目数", "标签"], rows, [40, 20, 8, 50]))
    else:
        log("（还没有主题）")
    unclassified = (data or {}).get("unclassified_tags") or []
    if unclassified:
        log(f"\n未归类标签（{len(unclassified)} 个）：{'、'.join(str(tag) for tag in unclassified)}")
    return 0


def cmd_capabilities(client: Client, args: argparse.Namespace) -> int:
    data = client.get("/api/agent/capabilities")
    if args.json:
        emit_json(data)
        return 0
    items = (data or {}).get("capabilities") or []
    rows = [
        [str(item.get("name") or ""), str(item.get("method") or ""), str(item.get("path") or ""), str(item.get("risk") or ""), str(item.get("purpose") or "")]
        for item in items
    ]
    log(render_table(["能力", "方法", "路径", "风险", "用途"], rows, [30, 16, 46, 8, 56]))
    log(f"\n共 {len(items)} 项")
    return 0


def cmd_api(client: Client, args: argparse.Namespace) -> int:
    method = args.method.upper()
    data: Any = None
    if args.data is not None:
        raw = args.data
        if raw.startswith("@"):
            raw = Path(raw[1:]).expanduser().read_text(encoding="utf-8")
        try:
            data = json.loads(raw)
        except ValueError as error:
            raise RuntimeError(f"--data 需要合法 JSON：{error}") from error
    result = client.request(method, args.path, data=data, params=args.param or None)
    emit_json(result)
    return 0


# ---------------------------------------------------------------------------
# 参数解析
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="输出原始 JSON（适合脚本 / Agent 调用）")
    common.add_argument("-y", "--yes", action="store_true", default=argparse.SUPPRESS, help="跳过危险操作确认（永久删除 / 清空回收站）")
    common.add_argument("--edition", default=argparse.SUPPRESS, help="目标版本：internal(48180) / preview(48182) / test(48183) / user(48184)")
    common.add_argument("--port", type=int, default=argparse.SUPPRESS, help="后端端口（默认 48180）")
    common.add_argument("--ca", default=argparse.SUPPRESS, help="本机 CA 证书路径（默认按版本自动查找）")
    common.add_argument("--identity-dir", default=argparse.SUPPRESS, help="HTTPS 身份目录（默认按版本自动查找）")

    parser = argparse.ArgumentParser(
        prog="zhs",
        description="朝花夕拾命令行工具：通过本地 HTTPS API 搜索、查看、导入和整理收藏与笔记。",
        epilog="环境变量：ZHS_PORT、ZHS_EDITION、ZHS_CA、ZHS_IDENTITY_DIR。所有命令都支持 --json。",
    )
    parser.add_argument("--version", action="version", version=f"zhs {__version__}")
    parser.add_argument("--json", action="store_true", default=False, help=argparse.SUPPRESS)
    parser.add_argument("-y", "--yes", action="store_true", default=False, help=argparse.SUPPRESS)
    parser.add_argument("--edition", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--port", type=int, default=None, help=argparse.SUPPRESS)
    parser.add_argument("--ca", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--identity-dir", default=None, help=argparse.SUPPRESS)

    sub = parser.add_subparsers(dest="command", metavar="<命令>")

    sub.add_parser("status", parents=[common], help="查看后端状态与统计").set_defaults(func=cmd_status)

    p = sub.add_parser("search", parents=[common], help="统一搜索收藏、笔记、主题")
    p.add_argument("query", help="关键词")
    p.add_argument("--scope", default="all", choices=["all", "entries", "memos", "themes"], help="搜索范围")
    p.add_argument("--limit", type=int, default=20, help="返回数量")
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("list", parents=[common], help="列出收藏")
    p.add_argument("--tag", action="append", default=[], help="按标签过滤（可重复）")
    p.add_argument("--theme", default="", help="按主题过滤（名称或 ID）")
    p.add_argument("--query", default="", help="按标题 / 摘要 / 作者过滤")
    p.add_argument("--deleted", action="store_true", help="只列回收站里的")
    p.add_argument("--limit", type=int, default=30, help="返回数量，0 表示全部")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("show", parents=[common], help="查看一条收藏详情")
    p.add_argument("entry_id")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("open", parents=[common], help="在朝花夕拾 App 中打开一条收藏")
    p.add_argument("entry_id")
    p.set_defaults(func=cmd_open)

    p = sub.add_parser("add", parents=[common], help="导入链接（小红书 / B站 / 公众号 / 抖音等）")
    p.add_argument("urls", nargs="*", help="链接或整段分享文案；省略则从标准输入读取")
    p.add_argument("--provider", default="", help="手动指定来源（xhs / bilibili / wechat / douyin / youtube / x ...）")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("import", parents=[common], help="导入本地文件到资料库")
    p.add_argument("paths", nargs="+")
    p.set_defaults(func=cmd_import_local)

    p = sub.add_parser("post", parents=[common], help="把多个本地图片/视频合并发布成一条原创帖")
    p.add_argument("paths", nargs="+", metavar="文件", help="本地图片或视频（顺序就是帖子里的媒体顺序）")
    p.add_argument("--title", default="", help="标题（必填）")
    p.add_argument("--content", default="", help="正文（可选）")
    p.add_argument("--content-file", default="", help="从文件读取正文（与 --content 二选一）")
    p.add_argument("--tag", action="append", default=[], help="标签（可重复）")
    p.add_argument("--author", default="", help="作者（默认由后端记为「我」）")
    p.set_defaults(func=cmd_post)

    p = sub.add_parser("memo", parents=[common], help="笔记（随记）管理")
    memo_sub = p.add_subparsers(dest="memo_command", metavar="<子命令>")
    mp = memo_sub.add_parser("list", parents=[common], help="列出笔记")
    mp.add_argument("query", nargs="?", default="")
    mp.add_argument("--limit", type=int, default=20)
    mp.set_defaults(func=cmd_memo_list)
    mp = memo_sub.add_parser("show", parents=[common], help="查看笔记")
    mp.add_argument("memo_id")
    mp.set_defaults(func=cmd_memo_show)
    mp = memo_sub.add_parser("add", parents=[common], help="新建笔记")
    mp.add_argument("content", nargs="?", help="正文（Markdown）；省略则读标准输入")
    mp.add_argument("--title", default="", help="标题")
    mp.add_argument("--tag", action="append", default=[], help="标签（可重复）")
    mp.add_argument("--ref", action="append", default=[], help="引用收藏 ID（可重复）")
    mp.add_argument("--content-file", default="", help="从文件读取正文")
    mp.set_defaults(func=cmd_memo_add)
    mp = memo_sub.add_parser("edit", parents=[common], help="修改笔记")
    mp.add_argument("memo_id")
    mp.add_argument("--title", default=None)
    mp.add_argument("--content", default=None)
    mp.add_argument("--content-file", default="")
    mp.add_argument("--tag", action="append", default=None, help="替换全部标签（可重复）")
    mp.add_argument("--add-ref", action="append", default=[], help="追加引用收藏")
    mp.add_argument("--remove-ref", action="append", default=[], help="移除引用收藏")
    mp.set_defaults(func=cmd_memo_edit)

    p = sub.add_parser("tag", parents=[common], help="给收藏加 / 去标签")
    tag_sub = p.add_subparsers(dest="tag_command", metavar="<add|remove>")
    tp = tag_sub.add_parser("add", parents=[common], help="加标签：zhs tag add <id[,id]> 标签1 [标签2...]")
    tp.add_argument("entry_id", help="收藏 ID，多个用逗号分隔")
    tp.add_argument("tags", nargs="+")
    tp.set_defaults(func=cmd_tag)
    tp = tag_sub.add_parser("remove", parents=[common], help="移除标签")
    tp.add_argument("entry_id", help="收藏 ID，多个用逗号分隔")
    tp.add_argument("tags", nargs="+")
    tp.set_defaults(func=cmd_tag)

    p = sub.add_parser("pin", parents=[common], help="置顶 / 取消置顶")
    p.add_argument("ids", nargs="+", help="收藏 ID，多个可用空格或逗号分隔")
    p.add_argument("--off", action="store_true", help="取消置顶")
    p.set_defaults(func=cmd_pin)

    p = sub.add_parser("gallery", parents=[common], help="加入 / 移出图库")
    p.add_argument("state", choices=["on", "off"])
    p.add_argument("ids", nargs="+")
    p.set_defaults(func=cmd_gallery)

    p = sub.add_parser("trash", parents=[common], help="移入回收站（可撤销）")
    p.add_argument("ids", nargs="+")
    p.set_defaults(func=cmd_trash)

    p = sub.add_parser("restore", parents=[common], help="从回收站恢复")
    p.add_argument("ids", nargs="+")
    p.set_defaults(func=cmd_restore)

    p = sub.add_parser("delete", parents=[common], help="永久删除（需 -y 或交互确认）")
    p.add_argument("ids", nargs="+")
    p.set_defaults(func=cmd_delete)

    p = sub.add_parser("empty-trash", parents=[common], help="清空回收站（需 -y 或交互确认）")
    p.set_defaults(func=cmd_empty_trash)

    p = sub.add_parser("undo", parents=[common], help="撤销最近一次可撤销的写入操作")
    p.add_argument("action_id")
    p.set_defaults(func=cmd_undo)

    p = sub.add_parser("inbox", parents=[common], help="查看导入 / 下载队列")
    inbox_sub = p.add_subparsers(dest="inbox_command", metavar="<子命令>")
    ip = inbox_sub.add_parser("retry", parents=[common], help="重试一条失败的导入任务")
    ip.add_argument("item_id")
    ip.set_defaults(func=cmd_inbox)
    p.add_argument("--limit", type=int, default=30)
    p.set_defaults(func=cmd_inbox)

    sub.add_parser("themes", parents=[common], help="查看主题和标签").set_defaults(func=cmd_themes)
    sub.add_parser("tags", parents=[common], help="查看主题和标签（同 themes）").set_defaults(func=cmd_themes)
    sub.add_parser("capabilities", parents=[common], help="列出后端给 Agent 的能力清单").set_defaults(func=cmd_capabilities)

    p = sub.add_parser("api", parents=[common], help="直接调用任意后端接口（如 zhs api GET /api/health）")
    p.add_argument("method")
    p.add_argument("path")
    p.add_argument("--data", default=None, help="JSON 请求体，或 @文件路径")
    p.add_argument("--param", action="append", default=[], help="查询参数 key=value（可重复）")
    p.set_defaults(func=cmd_api)

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    if not hasattr(args, "func"):
        parser.parse_args([args.command, "--help"])
        return 2
    try:
        port, ca_file = resolve_connection(args)
        client = Client(port, ca_file)
        return int(getattr(args, "func")(client, args) or 0)
    except ConfirmationRequired as error:
        payload = error.payload
        print("⚠️ 该操作会永久删除，无法撤销。", file=sys.stderr)
        items = payload.get("affected_items") or []
        for item in items:
            print(f"  - {item.get('entry_id') or ''}  {item.get('title') or ''}", file=sys.stderr)
        if len(items) > 50:
            print(f"  … 共 {len(items)} 条", file=sys.stderr)
        print(f"{payload.get('message') or '请确认'}\n确认后请在命令末尾加 -y 重试。", file=sys.stderr)
        return 2
    except ApiError as error:
        print(f"接口错误（HTTP {error.status}）：{error}", file=sys.stderr)
        return 1
    except RuntimeError as error:
        print(f"错误：{error}", file=sys.stderr)
        return 1
    except BrokenPipeError:
        return 0
    except KeyboardInterrupt:
        print("\n已取消。", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
