# -*- coding: utf-8 -*-
"""本書外部參考知識庫（特別適合開同人小說、考據、跨部共享設定）。

每個知識庫存在 `<book_dir>/.studio/kb/<kb_id>/`（不污染正文與正式設定集）：
  - kb.json       元資料（name, description, enabled, mode: local|cs_mount, cs_kb_dir, sources, chunk_chars, stats）
  - files/        上傳檔或從線上 Wiki 抓下來的乾淨 Markdown
  - index.sqlite  SQLite FTS5 雙欄索引（title 5x 加權＋CJK bigram＋停用詞＋增量更新）

支援：
  - 本機資料夾唯讀掛載、檔案上傳（.md .txt .json .jsonl .csv .tsv .xlsx + 選配 .pdf/.docx）
  - 線上 Wiki 抓取（Wikipedia／Fandom／萌娘百科／自架 MediaWiki 單頁或分類頁）
  - 直接「掛載（唯讀連結）」或「Clone（複製快照）」Chat Studio 的知識庫
  - 在開書六步（訪談／大綱／長設定草稿）與寫章節／審查時自動檢索注入，並強制「本書設定優先於原著庫」
"""
from __future__ import annotations

import csv
import fnmatch
import io
import json
import os
import re
import shutil
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from html.parser import HTMLParser
from pathlib import Path

from . import netsafe, project

CJK_RE = re.compile(r"[぀-ヿ㐀-䶿一-鿿豈-﫿가-힯]+")
WORD_RE = re.compile(r"[A-Za-z0-9_]+")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
FENCE_RE = re.compile(r"^\s*(```|~~~)")
MD_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$")

TEXT_EXT = {".md", ".markdown", ".txt", ".log", ".rst"}
JSON_EXT = {".json", ".jsonl", ".ndjson"}
TABLE_EXT = {".csv", ".tsv"}
EXCEL_EXT = {".xlsx", ".xlsm"}
PDF_EXT = {".pdf"}
DOCX_EXT = {".docx"}
SUPPORTED = TEXT_EXT | JSON_EXT | TABLE_EXT | EXCEL_EXT | PDF_EXT | DOCX_EXT

MAX_FILE_MB = 50
DEFAULT_CHUNK_CHARS = 800
OVERLAP_CHARS = 120
ROWS_TARGET_CHARS = 900

STOPWORDS = frozenset({
    "請問", "什麼", "甚麼", "這個", "那個", "哪些", "哪裡", "哪個", "可以", "怎麼", "如何", "為何", "為什",
    "一下", "的是", "就是", "不是", "一個", "沒有", "如果", "因為", "所以", "我們", "你們", "他們", "她們",
    "關於", "是否", "能否", "幫我", "告訴", "說明", "介紹", "相關", "資料", "內容", "問題", "知道",
    "章節", "大綱", "設定", "故事", "主角", "需要", "應該", "不要", "以下", "以上",
    "です", "ます", "こと", "これ", "それ", "あれ", "につ", "つい", "いて", "して", "から", "まで",
    "the", "and", "for", "are", "but", "not", "you", "all", "can", "had", "her", "was", "one", "our",
    "with", "this", "that", "from", "have", "what", "when", "where", "which", "who", "why", "how",
    "about", "into", "than", "then", "them", "they", "were", "will", "would", "could", "should",
    "is", "in", "to", "of", "on", "at", "by", "an", "as", "be", "or", "it", "if",
})

# 三語系標題與護欄（供 prompt_lang_audit 通過，不讓英／日文書混入中文）
KB_BLOCK_META = {
    "zh-TW": {
        "title": "外部參考知識庫（原著／考據參考；若與本書設定衝突，一律以本書設定為準）",
        "lead": "以下是從本書啟用的外部參考知識庫檢索到的相關條目。撰寫同人或二創時，若本書設定集（bible/）已有改動，一律以本書設定為準，不可強行改回原著。",
    },
    "en": {
        "title": "External Reference Knowledge Base (canon/research reference; book bible takes precedence on conflicts)",
        "lead": "The following excerpts were retrieved from this book's enabled reference knowledge bases. If anything conflicts with this book's own bible or outline, always follow this book's canon.",
    },
    "ja": {
        "title": "外部リファレンス知識ベース（原作・考証資料。本書のbible設定と矛盾する場合は本書設定を優先）",
        "lead": "以下は本書で有効な外部知識ベースから検索された抜粋です。本書独自の設定（bible/）と異なる場合は、必ず本書の設定を優先してください。",
    },
}

_META_LOCK = threading.RLock()


class KBError(Exception):
    pass


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    project.write_atomic(str(path), json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def tokenize(text: str) -> list[str]:
    tokens = []
    for m in CJK_RE.finditer(text or ""):
        run = m.group(0)
        if len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[i:i + 2] for i in range(len(run) - 1))
    tokens.extend(w.lower() for w in WORD_RE.findall(text or "") if len(w) > 1 or w.isdigit())
    return tokens


def tokenize_query(text: str) -> list[str]:
    raw = list(dict.fromkeys(tokenize(text)))
    filtered = [t for t in raw if t not in STOPWORDS]
    return filtered or raw


# ---------------------------------------------------------------------------------------- 轉換與切段

def _read_text(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    for enc in ("utf-8", "cp950", "gb18030", "shift_jis"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _parse_md_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def _split_tables(body: str) -> list[tuple[str, object]]:
    lines = body.split("\n")
    blocks: list[tuple[str, object]] = []
    buf: list[str] = []
    i = 0
    in_fence = False
    while i < len(lines):
        line = lines[i]
        if FENCE_RE.match(line):
            in_fence = not in_fence
            buf.append(line)
            i += 1
            continue
        if not in_fence and i + 1 < len(lines) and "|" in line and MD_TABLE_SEP_RE.match(lines[i + 1]):
            if "\n".join(buf).strip():
                blocks.append(("text", "\n".join(buf).strip()))
                buf = []
            rows = [_parse_md_row(line)]
            i += 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                rows.append(_parse_md_row(lines[i]))
                i += 1
            if len(rows) >= 2:
                blocks.append(("table", rows))
            continue
        buf.append(line)
        i += 1
    if "\n".join(buf).strip():
        blocks.append(("text", "\n".join(buf).strip()))
    return blocks


def rows_to_chunks(rows, title: str, target_chars: int = ROWS_TARGET_CHARS) -> list[dict]:
    rows = [[_cell(c) for c in r] for r in rows]
    rows = [r for r in rows if any(r)]
    if not rows:
        return []
    header = rows[0]
    if not any(header) or len(rows) == 1:
        header = ["col%d" % (i + 1) for i in range(max(len(r) for r in rows))]
        body, start = rows, 1
    else:
        header = [h or "col%d" % (i + 1) for i, h in enumerate(header)]
        body, start = rows[1:], 2
    out, buf, first = [], [], start
    for i, r in enumerate(body):
        line = "；".join("%s：%s" % (header[j] if j < len(header) else "col%d" % (j + 1), v)
                        for j, v in enumerate(r) if v)
        buf.append(line)
        if sum(len(x) for x in buf) >= target_chars:
            out.append({"title": "%s (%d-%d)" % (title, first, start + i), "text": "\n".join(buf)})
            buf, first = [], start + i + 1
    if buf:
        out.append({"title": "%s (%d-%d)" % (title, first, start + len(body) - 1), "text": "\n".join(buf)})
    return out


def chunk_text(text: str, base_title: str = "", chunk_chars: int = DEFAULT_CHUNK_CHARS) -> list[dict]:
    sections, stack, buf = [], [], []
    in_fence = False

    def cur_title() -> str:
        return " › ".join(([base_title] if base_title else []) + [t for _, t in stack])

    for line in text.replace("\r\n", "\n").split("\n"):
        if FENCE_RE.match(line):
            in_fence = not in_fence
            buf.append(line)
            continue
        m = None if in_fence else HEADING_RE.match(line)
        if m:
            if "".join(buf).strip():
                sections.append((cur_title(), "\n".join(buf).strip()))
            lvl, heading = len(m.group(1)), m.group(2).strip()
            while stack and stack[-1][0] >= lvl:
                stack.pop()
            stack.append((lvl, heading))
            buf = [line]
        else:
            buf.append(line)
    if "".join(buf).strip():
        sections.append((cur_title(), "\n".join(buf).strip()))
    out = []
    ov = min(OVERLAP_CHARS, max(0, chunk_chars // 2))
    for title, body in sections:
        blocks = _split_tables(body)
        has_table = any(k == "table" for k, _ in blocks)
        for kind, payload in blocks:
            if kind == "table":
                out.extend(rows_to_chunks(payload, title, target_chars=max(chunk_chars, ROWS_TARGET_CHARS)))
            else:
                if has_table and "\n" not in payload.strip() and HEADING_RE.match(payload.strip()):
                    continue
                paras = [p.strip() for p in re.split(r"\n\s*\n", payload) if p.strip()]
                cur = ""
                for p in paras:
                    while len(p) > chunk_chars * 1.5:
                        head, p = p[:chunk_chars], p[chunk_chars - ov:]
                        if cur:
                            out.append({"title": title, "text": cur})
                            cur = ""
                        out.append({"title": title, "text": head})
                    if cur and len(cur) + len(p) + 2 > chunk_chars:
                        out.append({"title": title, "text": cur})
                        cur = cur[-ov:] + "\n\n" + p if ov else p
                    else:
                        cur = (cur + "\n\n" + p) if cur else p
                if cur:
                    out.append({"title": title, "text": cur})
    return out


def convert_file(path: Path, chunk_chars: int = DEFAULT_CHUNK_CHARS) -> list[dict]:
    ext = path.suffix.lower()
    name = path.name
    if ext in TEXT_EXT:
        return chunk_text(_read_text(path), name, chunk_chars=chunk_chars)
    if ext in JSON_EXT:
        txt = _read_text(path)
        data = [json.loads(l) for l in txt.splitlines() if l.strip()] if ext != ".json" else json.loads(txt)
        if isinstance(data, list) and data and all(isinstance(x, dict) for x in data):
            keys = list(dict.fromkeys(k for x in data for k in x))
            rows = [keys] + [[json.dumps(x.get(k), ensure_ascii=False) if isinstance(x.get(k), (dict, list))
                              else x.get(k) for k in keys] for x in data]
            return rows_to_chunks(rows, name, target_chars=max(chunk_chars, ROWS_TARGET_CHARS))
        return chunk_text(json.dumps(data, ensure_ascii=False, indent=2), name, chunk_chars=chunk_chars)
    if ext in TABLE_EXT:
        txt = _read_text(path)
        delim = "\t" if ext == ".tsv" else (csv.Sniffer().sniff(txt[:4096], ",;\t|").delimiter if txt.strip() else ",")
        return rows_to_chunks(csv.reader(io.StringIO(txt), delimiter=delim), name,
                              target_chars=max(chunk_chars, ROWS_TARGET_CHARS))
    if ext in EXCEL_EXT:
        try:
            import openpyxl
        except ImportError:
            raise KBError("讀取 Excel 需要 openpyxl（pip install openpyxl）")
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            out = []
            for ws in wb.worksheets:
                out += rows_to_chunks(ws.iter_rows(values_only=True), "%s › %s" % (name, ws.title),
                                      target_chars=max(chunk_chars, ROWS_TARGET_CHARS))
            return out
        finally:
            wb.close()
    if ext in PDF_EXT:
        try:
            from pypdf import PdfReader
        except ImportError:
            raise KBError("讀取 PDF 需要 pypdf（pip install pypdf）")
        reader = PdfReader(str(path))
        out = []
        for idx, pg in enumerate(reader.pages, 1):
            t = (pg.extract_text() or "").strip()
            if t:
                out += chunk_text(t, "%s › p.%d" % (name, idx), chunk_chars=chunk_chars)
        return out
    if ext in DOCX_EXT:
        try:
            import docx
        except ImportError:
            raise KBError("讀取 Word (.docx) 需要 python-docx（pip install python-docx）")
        doc = docx.Document(str(path))
        paras = [p.text.strip() for p in doc.paragraphs if p.text and p.text.strip()]
        out = chunk_text("\n\n".join(paras), name, chunk_chars=chunk_chars) if paras else []
        for ti, tbl in enumerate(doc.tables, 1):
            out += rows_to_chunks([[c.text.strip() for c in r.cells] for r in tbl.rows],
                                  "%s › table %d" % (name, ti), target_chars=max(chunk_chars, ROWS_TARGET_CHARS))
        return out
    raise KBError("不支援的檔案類型：%s" % ext)


# ---------------------------------------------------------------------------------------- 書籍知識庫管理

def kb_root(book_dir: str) -> Path:
    p = Path(book_dir) / ".studio" / "kb"
    p.mkdir(parents=True, exist_ok=True)
    return p


def kb_dir(book_dir: str, kb_id: str) -> Path:
    if not ID_RE.match(kb_id or ""):
        raise KBError("知識庫 ID 不合法：%r" % kb_id)
    return kb_root(book_dir) / kb_id


def _clamp_chunk(val) -> int:
    try:
        return min(max(int(val), 200), 4000)
    except (TypeError, ValueError):
        return DEFAULT_CHUNK_CHARS


def _norm_exclude(raw) -> list[str]:
    items = re.split(r"[,;\n]+", raw) if isinstance(raw, str) else (raw if isinstance(raw, list) else [])
    return list(dict.fromkeys(str(x or "").strip() for x in items if str(x or "").strip()))


def _target_sqlite(book_dir: str, meta: dict) -> Path:
    """若為掛載 Chat Studio 知識庫，直接唯讀指向對方的 index.sqlite；否則用本書自己的。"""
    if meta.get("mode") == "cs_mount" and meta.get("cs_kb_dir"):
        return Path(meta["cs_kb_dir"]) / "index.sqlite"
    return kb_dir(book_dir, meta["id"]) / "index.sqlite"


def get(book_dir: str, kb_id: str) -> dict:
    d = kb_dir(book_dir, kb_id)
    meta = _read_json(d / "kb.json")
    if not isinstance(meta, dict):
        raise KBError("沒有這個知識庫：%s" % kb_id)
    meta.setdefault("sources", [])
    meta.setdefault("enabled", True)
    meta.setdefault("mode", "local")
    meta["chunk_chars"] = _clamp_chunk(meta.get("chunk_chars", DEFAULT_CHUNK_CHARS))
    if meta["mode"] == "cs_mount" and meta.get("cs_kb_dir"):
        cs_meta = _read_json(Path(meta["cs_kb_dir"]) / "kb.json") or {}
        meta["cs_exists"] = (Path(meta["cs_kb_dir"]) / "index.sqlite").is_file()
        meta["stats"] = cs_meta.get("stats") or meta.get("stats") or {}
        meta["files"] = []
    else:
        fdir = d / "files"
        meta["files"] = sorted(p.name for p in fdir.glob("*") if p.is_file()) if fdir.is_dir() else []
    return meta


def list_all(book_dir: str) -> list[dict]:
    root = kb_root(book_dir)
    out = []
    for d in sorted(root.iterdir()):
        if (d / "kb.json").is_file():
            try:
                out.append(get(book_dir, d.name))
            except KBError:
                pass
    return out


def create(book_dir: str, name: str, description: str = "") -> dict:
    name = (name or "").strip()
    if not name:
        raise KBError("請填知識庫名稱")
    kid = "kb-" + uuid.uuid4().hex[:8]
    (kb_dir(book_dir, kid) / "files").mkdir(parents=True, exist_ok=True)
    _write_json(kb_dir(book_dir, kid) / "kb.json", {
        "id": kid, "name": name, "description": (description or "").strip(),
        "enabled": True, "mode": "local", "sources": [],
        "chunk_chars": DEFAULT_CHUNK_CHARS, "created_at": int(time.time()), "stats": {},
    })
    return get(book_dir, kid)


def update(book_dir: str, kb_id: str, changes: dict) -> dict:
    with _META_LOCK:
        meta = get(book_dir, kb_id)
        meta.pop("files", None)
        meta.pop("cs_exists", None)
        for k in ("name", "description"):
            if k in changes:
                meta[k] = str(changes[k] or "").strip()
        if "enabled" in changes:
            meta["enabled"] = bool(changes["enabled"])
        if "chunk_chars" in changes:
            meta["chunk_chars"] = _clamp_chunk(changes["chunk_chars"])
        if "sources" in changes and meta.get("mode") != "cs_mount":
            srcs = []
            for s in changes["sources"] or []:
                p = str((s or {}).get("path") or "").strip()
                if p:
                    item = {"path": p, "recursive": bool(s.get("recursive", True))}
                    excl = _norm_exclude(s.get("exclude"))
                    if excl:
                        item["exclude"] = excl
                    srcs.append(item)
            meta["sources"] = srcs
        _write_json(kb_dir(book_dir, kb_id) / "kb.json", meta)
    return get(book_dir, kb_id)


def delete(book_dir: str, kb_id: str) -> None:
    d = kb_dir(book_dir, kb_id)
    if d.is_dir():
        shutil.rmtree(d)


def add_upload(book_dir: str, kb_id: str, filename: str, data: bytes) -> str:
    meta = get(book_dir, kb_id)
    if meta.get("mode") == "cs_mount":
        raise KBError("掛載自 Chat Studio 的知識庫為唯讀；如需在本書新增檔案請改用 Clone")
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(filename or "").name).strip(" .") or "upload.txt"
    if Path(name).suffix.lower() not in SUPPORTED:
        raise KBError("不支援的檔案類型：%s" % Path(name).suffix)
    if len(data) > MAX_FILE_MB * 1024 * 1024:
        raise KBError("檔案超過 %d MB" % MAX_FILE_MB)
    dst = kb_dir(book_dir, kb_id) / "files" / name
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, dst)
    return name


def remove_upload(book_dir: str, kb_id: str, filename: str) -> None:
    p = kb_dir(book_dir, kb_id) / "files" / Path(filename).name
    if p.is_file():
        p.unlink()


# ---------------------------------------------------------------------------------------- Chat Studio 知識庫整合（掛載 / Clone）

def find_cs_kb_root(custom_dir: str = "") -> Path | None:
    candidates = []
    if custom_dir:
        candidates.append(Path(custom_dir))
    env_dir = os.environ.get("CHAT_STUDIO_KB_DIR", "").strip()
    if env_dir:
        candidates.append(Path(env_dir))
    # 自動尋找同磁碟或相鄰目錄的 chat-studio/data/kb
    ns_parent = Path(__file__).resolve().parent.parent.parent
    candidates.append(ns_parent / "chat-studio" / "data" / "kb")
    candidates.append(Path("E:/chat-studio/data/kb"))
    for p in candidates:
        if p.is_dir():
            return p
    return None


def list_cs_kbs(cs_kb_root: str = "") -> list[dict]:
    root = find_cs_kb_root(cs_kb_root)
    if not root:
        return []
    out = []
    for d in sorted(root.iterdir()):
        meta = _read_json(d / "kb.json")
        if isinstance(meta, dict) and meta.get("id"):
            st = meta.get("stats") or {}
            out.append({
                "id": meta["id"],
                "name": meta.get("name", meta["id"]),
                "description": meta.get("description", ""),
                "chunks": int(st.get("chunks") or 0),
                "files": int(st.get("files") or 0),
                "indexed": (d / "index.sqlite").is_file(),
                "path": str(d),
            })
    return out


def mount_cs_kb(book_dir: str, cs_kb_id: str, cs_kb_root: str = "") -> dict:
    """以唯讀方式掛載 Chat Studio 的知識庫（不複製檔案，即時共用對方索引）。"""
    root = find_cs_kb_root(cs_kb_root)
    if not root:
        raise KBError("找不到 Chat Studio 的知識庫資料夾（data/kb）")
    if not ID_RE.match(cs_kb_id or ""):
        raise KBError("Chat Studio 知識庫 ID 不合法")
    src = root / cs_kb_id
    cs_meta = _read_json(src / "kb.json")
    if not isinstance(cs_meta, dict):
        raise KBError("找不到 Chat Studio 知識庫：%s" % cs_kb_id)
    kid = "cs-" + uuid.uuid4().hex[:8]
    _write_json(kb_dir(book_dir, kid) / "kb.json", {
        "id": kid,
        "name": cs_meta.get("name", cs_kb_id) + "（CS 掛載）",
        "description": cs_meta.get("description", ""),
        "enabled": True,
        "mode": "cs_mount",
        "cs_kb_id": cs_kb_id,
        "cs_kb_dir": str(src),
        "sources": [],
        "chunk_chars": DEFAULT_CHUNK_CHARS,
        "created_at": int(time.time()),
        "stats": cs_meta.get("stats") or {},
    })
    return get(book_dir, kid)


def clone_cs_kb(book_dir: str, cs_kb_id: str, cs_kb_root: str = "") -> dict:
    """完整複製一份 Chat Studio 知識庫（files、sources、index.sqlite）進本書，獨立演化互不影響。"""
    root = find_cs_kb_root(cs_kb_root)
    if not root:
        raise KBError("找不到 Chat Studio 的知識庫資料夾（data/kb）")
    if not ID_RE.match(cs_kb_id or ""):
        raise KBError("Chat Studio 知識庫 ID 不合法")
    src = root / cs_kb_id
    cs_meta = _read_json(src / "kb.json")
    if not isinstance(cs_meta, dict):
        raise KBError("找不到 Chat Studio 知識庫：%s" % cs_kb_id)
    kid = "kb-" + uuid.uuid4().hex[:8]
    dst = kb_dir(book_dir, kid)
    (dst / "files").mkdir(parents=True, exist_ok=True)
    if (src / "files").is_dir():
        for f in (src / "files").iterdir():
            if f.is_file():
                shutil.copy2(f, dst / "files" / f.name)
    if (src / "index.sqlite").is_file():
        shutil.copy2(src / "index.sqlite", dst / "index.sqlite")
    _write_json(dst / "kb.json", {
        "id": kid,
        "name": cs_meta.get("name", cs_kb_id),
        "description": cs_meta.get("description", ""),
        "enabled": True,
        "mode": "local",
        "cloned_from": cs_kb_id,
        "sources": cs_meta.get("sources") or [],
        "chunk_chars": _clamp_chunk(cs_meta.get("chunk_chars", DEFAULT_CHUNK_CHARS)),
        "created_at": int(time.time()),
        "stats": cs_meta.get("stats") or {},
    })
    return get(book_dir, kid)


# ---------------------------------------------------------------------------------------- 索引與檢索

def _iter_files(book_dir: str, kb_id: str):
    meta = get(book_dir, kb_id)
    fdir = kb_dir(book_dir, kb_id) / "files"
    for p in sorted(fdir.glob("*")) if fdir.is_dir() else []:
        if p.is_file() and p.suffix.lower() in SUPPORTED:
            yield p, "上傳：" + p.name
    for s in meta.get("sources") or []:
        base = Path(s["path"])
        excl = _norm_exclude(s.get("exclude"))
        if base.is_file() and base.suffix.lower() in SUPPORTED:
            yield base, str(base)
            continue
        if not base.is_dir():
            continue
        it = base.rglob("*") if s.get("recursive", True) else base.glob("*")
        for p in sorted(it):
            rel = p.relative_to(base)
            if any(part.startswith((".", "~$")) for part in rel.parts):
                continue
            if any(any(fnmatch.fnmatch(part, pat) for part in rel.parts) or fnmatch.fnmatch(rel.as_posix(), pat) for pat in excl):
                continue
            if p.is_file() and p.suffix.lower() in SUPPORTED:
                yield p, str(p)


def _init_schema(db: sqlite3.Connection) -> None:
    db.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5("
        "title_tokens, body_tokens, title UNINDEXED, text UNINDEXED, source UNINDEXED, file_path UNINDEXED)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS files ("
        "path TEXT PRIMARY KEY, label TEXT NOT NULL, mtime REAL NOT NULL, size INTEGER NOT NULL)"
    )


def _is_v2(db: sqlite3.Connection) -> bool:
    cols = {r[1] for r in db.execute("PRAGMA table_info(chunks)").fetchall()}
    return "title_tokens" in cols and "file_path" in cols


def build_index(book_dir: str, kb_id: str, full: bool = False) -> dict:
    meta = get(book_dir, kb_id)
    if meta.get("mode") == "cs_mount":
        return meta.get("stats") or {"files": 0, "chunks": 0, "note": "CS 掛載庫由 Chat Studio 維護索引"}
    t0 = time.time()
    chunk_chars = _clamp_chunk(meta.get("chunk_chars", DEFAULT_CHUNK_CHARS))
    files = list(_iter_files(book_dir, kb_id))
    path = kb_dir(book_dir, kb_id) / "index.sqlite"
    prev_cc = (meta.get("stats") or {}).get("chunk_chars")
    can_inc = (not full) and path.is_file() and prev_cc in (None, chunk_chars)
    if can_inc:
        try:
            chk = sqlite3.connect(str(path), timeout=5.0)
            has_files = bool(chk.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='files'").fetchone())
            can_inc = _is_v2(chk) and has_files
            chk.close()
        except sqlite3.Error:
            can_inc = False

    errors, updated, unchanged, removed = [], 0, 0, 0
    if can_inc:
        db = sqlite3.connect(str(path), timeout=10.0)
        try:
            existing = {r[0]: (round(float(r[1]), 3), int(r[2]), r[3])
                        for r in db.execute("SELECT path, mtime, size, label FROM files").fetchall()}
            cur_keys = {str(fp) for fp, _ in files}
            for old in list(existing):
                if old not in cur_keys:
                    db.execute("DELETE FROM chunks WHERE file_path = ?", (old,))
                    db.execute("DELETE FROM files WHERE path = ?", (old,))
                    removed += 1
            for fp, label in files:
                fp_key = str(fp)
                try:
                    st = fp.stat()
                    sig = (round(st.st_mtime, 3), st.st_size, label)
                except OSError as e:
                    errors.append({"file": fp_key, "error": str(e)})
                    continue
                if existing.get(fp_key) == sig:
                    unchanged += 1
                    continue
                try:
                    pieces = convert_file(fp, chunk_chars=chunk_chars)
                except Exception as e:                      # noqa: BLE001
                    errors.append({"file": fp_key, "error": str(e)})
                    continue
                db.execute("DELETE FROM chunks WHERE file_path = ?", (fp_key,))
                rows = [(" ".join(tokenize(p["title"])), " ".join(tokenize(p["text"])), p["title"], p["text"], label, fp_key)
                        for p in pieces if p["text"].strip()]
                if rows:
                    db.executemany(
                        "INSERT INTO chunks(title_tokens, body_tokens, title, text, source, file_path) VALUES (?,?,?,?,?,?)", rows
                    )
                db.execute("INSERT OR REPLACE INTO files(path, label, mtime, size) VALUES (?,?,?,?)",
                           (fp_key, label, sig[0], sig[1]))
                updated += 1
            db.commit()
            total = db.execute("SELECT count(*) FROM chunks").fetchone()[0]
        finally:
            db.close()
    else:
        tmp = path.with_name("index.building.sqlite")
        if tmp.exists():
            tmp.unlink()
        db = sqlite3.connect(str(tmp))
        _init_schema(db)
        total = 0
        try:
            for fp, label in files:
                fp_key = str(fp)
                try:
                    st = fp.stat()
                    pieces = convert_file(fp, chunk_chars=chunk_chars)
                except Exception as e:                      # noqa: BLE001
                    errors.append({"file": fp_key, "error": str(e)})
                    continue
                rows = [(" ".join(tokenize(p["title"])), " ".join(tokenize(p["text"])), p["title"], p["text"], label, fp_key)
                        for p in pieces if p["text"].strip()]
                if rows:
                    db.executemany(
                        "INSERT INTO chunks(title_tokens, body_tokens, title, text, source, file_path) VALUES (?,?,?,?,?,?)", rows
                    )
                    total += len(rows)
                db.execute("INSERT OR REPLACE INTO files(path, label, mtime, size) VALUES (?,?,?,?)",
                           (fp_key, label, round(st.st_mtime, 3), st.st_size))
                updated += 1
            db.commit()
        finally:
            db.close()
        for _ in range(10):
            try:
                tmp.replace(path)
                break
            except PermissionError:
                time.sleep(0.15)

    stats = {
        "files": len(files), "chunks": total, "updated": updated, "unchanged": unchanged,
        "removed": removed, "incremental": bool(can_inc), "chunk_chars": chunk_chars,
        "errors": errors[:30], "error_count": len(errors),
        "seconds": round(time.time() - t0, 1), "indexed_at": int(time.time()),
    }
    with _META_LOCK:
        m = get(book_dir, kb_id)
        m.pop("files", None)
        m["stats"] = stats
        _write_json(kb_dir(book_dir, kb_id) / "kb.json", m)
    return stats


def search(book_dir: str, query: str, top_k: int = 5, kb_ids: list[str] | None = None,
           only_enabled: bool = True) -> list[dict]:
    """在書籍知識庫中檢索（支援本地庫與 CS 掛載庫），多庫以 RRF 融合排序。"""
    terms = tokenize_query(query)
    if not terms:
        return []
    match = " OR ".join('"%s"' % t.replace('"', '""') for t in terms[:64])
    all_kbs = list_all(book_dir)
    if kb_ids:
        want = set(kb_ids)
        targets = [m for m in all_kbs if m["id"] in want]
    else:
        targets = [m for m in all_kbs if (m.get("enabled", True) if only_enabled else True)]
    if not targets:
        return []

    per_kb: list[list[dict]] = []
    limit = max(int(top_k) * 2, 10)
    for meta in targets:
        db_path = _target_sqlite(book_dir, meta)
        if not db_path.is_file():
            continue
        db = sqlite3.connect(str(db_path), timeout=5.0)
        try:
            sql = ("SELECT title, text, source, bm25(chunks, 5.0, 1.0) AS s FROM chunks WHERE chunks MATCH ? ORDER BY s LIMIT ?"
                   if _is_v2(db) else
                   "SELECT title, text, source, bm25(chunks) AS s FROM chunks WHERE chunks MATCH ? ORDER BY s LIMIT ?")
            rows = db.execute(sql, (match, limit)).fetchall()
        except sqlite3.OperationalError:
            rows = []
        finally:
            db.close()
        items = []
        for rank, (title, text, source, score) in enumerate(rows, 1):
            items.append({
                "kb": meta["id"], "kb_name": meta.get("name", meta["id"]),
                "title": title, "text": text, "source": source,
                "score": round(float(score), 3), "_rrf": 1.0 / (60.0 + rank),
            })
        if items:
            per_kb.append(items)

    if not per_kb:
        return []
    if len(per_kb) == 1:
        hits = sorted(per_kb[0], key=lambda h: h["score"])
    else:
        hits = sorted([h for g in per_kb for h in g], key=lambda h: (-h["_rrf"], h["score"]))
    out = []
    for h in hits[:int(top_k)]:
        h.pop("_rrf", None)
        out.append(h)
    return out


def context_block(book_dir: str, query: str, top_k: int = 5, max_chars: int = 4000,
                  lang: str = "zh-TW") -> tuple[str, str]:
    """回傳 (區塊標題, 格式化文字)；沒有啟用的知識庫或查無結果時回傳 ("", "")。"""
    if not book_dir or not (query or "").strip():
        return "", ""
    hits = search(book_dir, query, top_k=top_k, only_enabled=True)
    if not hits:
        return "", ""
    meta = KB_BLOCK_META.get(lang) or KB_BLOCK_META["zh-TW"]
    parts, used = [meta["lead"]], 0
    for i, h in enumerate(hits, 1):
        txt = (h.get("text") or "").strip()
        if not txt:
            continue
        if used + len(txt) > max_chars and len(parts) > 1:
            break
        parts.append("[%d] %s (%s)\n%s" % (i, h["title"], h["kb_name"], txt))
        used += len(txt)
    return (meta["title"], "\n\n".join(parts)) if len(parts) > 1 else ("", "")


# ---------------------------------------------------------------------------------------- 線上 Wiki 抓取（同人考據利器）

CAT_PREFIXES = ("category:", "分類:", "分类:", "カテゴリ:")
SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "footer", "button", "input", "form"}
SKIP_CLASSES = {"mw-editsection", "navbox", "vertical-navbox", "toc", "catlinks", "reference", "reflist", "references", "noprint"}


class _HTML2MD(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self._skip, self._hl, self._hbuf = [], 0, 0, []
        self._in_tbl, self._rows, self._row, self._cell = False, [], None, None

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if self._skip > 0:
            self._skip += 1
            return
        cls = set((dict(attrs).get("class") or "").split())
        if t in SKIP_TAGS or (cls & SKIP_CLASSES):
            self._skip = 1
            return
        if t in ("h1", "h2", "h3", "h4", "h5", "h6") and not self._in_tbl:
            self._hl, self._hbuf = int(t[1]), []
        elif t == "table" and not self._in_tbl:
            self._in_tbl, self._rows = True, []
        elif self._in_tbl and t == "tr":
            self._row = []
        elif self._in_tbl and t in ("th", "td") and self._row is not None:
            self._cell = []
        elif t == "li" and not self._in_tbl:
            self.out.append("\n- ")
        elif t in ("p", "div", "blockquote") and not self._in_tbl and not self._hl:
            self.out.append("\n\n")

    def handle_endtag(self, tag):
        t = tag.lower()
        if self._skip > 0:
            self._skip -= 1
            return
        if t in ("h1", "h2", "h3", "h4", "h5", "h6") and self._hl:
            txt = re.sub(r"\s+", " ", "".join(self._hbuf)).strip()
            if txt:
                self.out.append("\n\n%s %s\n\n" % ("#" * min(max(self._hl, 2), 6), txt))
            self._hl, self._hbuf = 0, []
        elif self._in_tbl and t in ("th", "td") and self._cell is not None and self._row is not None:
            self._row.append(re.sub(r"\s+", " ", "".join(self._cell)).strip().replace("|", "｜"))
            self._cell = None
        elif self._in_tbl and t == "tr" and self._row is not None:
            if any(self._row):
                self._rows.append(self._row)
            self._row = None
        elif self._in_tbl and t == "table":
            if len(self._rows) >= 2:
                cols = max(len(r) for r in self._rows)
                if 2 <= cols <= 16:
                    norm = [r + [""] * (cols - len(r)) for r in self._rows]
                    lines = ["| " + " | ".join(norm[0]) + " |", "| " + " | ".join(["---"] * cols) + " |"]
                    lines += ["| " + " | ".join(r) + " |" for r in norm[1:]]
                    self.out.append("\n\n" + "\n".join(lines) + "\n\n")
            self._in_tbl, self._rows, self._row, self._cell = False, [], None, None

    def handle_data(self, data):
        if self._skip > 0:
            return
        if self._hl:
            self._hbuf.append(data)
        elif self._cell is not None:
            self._cell.append(data)
        elif not self._in_tbl:
            self.out.append(data)

    def markdown(self) -> str:
        raw = re.sub(r"[ \t]+\n", "\n", "".join(self.out))
        return re.sub(r"\n{3,}", "\n\n", raw).strip()


def _wiki_api(api_url: str, params: dict) -> dict:
    req = urllib.request.Request(
        "%s?%s" % (api_url, urllib.parse.urlencode({**params, "format": "json"})),
        headers={"User-Agent": "NovelStudio/3.0 (+local; Wiki KB Importer)"},
    )
    try:
        with netsafe.urlopen(req, timeout=25) as r:
            data = json.loads(r.read().decode("utf-8", errors="replace"))
    except (urllib.error.HTTPError, OSError, ValueError) as e:
        raise KBError("Wiki API 請求失敗：%s" % e)
    if isinstance(data, dict) and data.get("error"):
        raise KBError(str(data["error"].get("info") or data["error"]))
    return data if isinstance(data, dict) else {}


def import_wiki(book_dir: str, kb_id: str, urls: list[str], max_pages: int = 20, reindex: bool = True) -> dict:
    """從 Wikipedia / Fandom / 自架 MediaWiki 抓條目或分類頁轉成 Markdown 存進本書知識庫。"""
    meta = get(book_dir, kb_id)
    if meta.get("mode") == "cs_mount":
        raise KBError("CS 掛載庫為唯讀，請先 Clone 成獨立知識庫或新建一個本地知識庫再抓 Wiki")
    clean_urls = [str(u).strip() for u in (urls or []) if str(u or "").strip()]
    if not clean_urls:
        raise KBError("請輸入至少一個 Wiki 網址")
    max_pages = min(max(int(max_pages or 20), 1), 100)
    saved, errors = [], []
    api_cache: dict[str, str | None] = {}
    tasks: list[tuple[str | None, str, str]] = []

    for u in clean_urls:
        p = urllib.parse.urlsplit(u)
        if p.scheme not in ("http", "https"):
            raise KBError("網址必須以 http:// 或 https:// 開頭：%s" % u)
        try:
            netsafe.validate_url(u)
        except netsafe.UnsafeURLError as e:
            raise KBError("不允許抓取此 Wiki 網址：%s" % e)
        origin = "%s://%s" % (p.scheme, p.netloc)
        qs = urllib.parse.parse_qs(p.query)
        title, apis = "", []
        if "title" in qs and qs["title"]:
            title = urllib.parse.unquote(qs["title"][0]).replace("_", " ").strip()
            pref = re.sub(r"/index\.php$", "", p.path or "", flags=re.I).rstrip("/")
            apis = [origin + pref + "/api.php", origin + "/w/api.php", origin + "/api.php"]
        elif "/wiki/" in (p.path or ""):
            before, _, after = p.path.partition("/wiki/")
            title = urllib.parse.unquote(after).replace("_", " ").strip()
            before = before.rstrip("/")
            if before:
                apis += [origin + before + "/api.php", origin + before + "/w/api.php"]
            apis += [origin + "/w/api.php", origin + "/api.php"]
        else:
            apis = [origin + "/w/api.php", origin + "/api.php"]
        apis = list(dict.fromkeys(apis))
        ck = apis[0]
        if ck not in api_cache:
            found = None
            if title:
                for cand in apis:
                    try:
                        if _wiki_api(cand, {"action": "query", "meta": "siteinfo", "siprop": "general"}).get("query"):
                            found = cand
                            break
                    except KBError:
                        continue
            api_cache[ck] = found
        api_url = api_cache[ck]
        if api_url and title:
            if any(title.lower().startswith(pref) for pref in CAT_PREFIXES):
                data = _wiki_api(api_url, {"action": "query", "list": "categorymembers",
                                           "cmtitle": title, "cmnamespace": "0", "cmlimit": str(min(50, max_pages))})
                for m in (data.get("query") or {}).get("categorymembers") or []:
                    t = str(m.get("title") or "").strip()
                    if t:
                        tasks.append((api_url, t, "%s/wiki/%s" % (origin, urllib.parse.quote(t.replace(" ", "_")))))
            else:
                tasks.append((api_url, title, u))
        else:
            tasks.append((None, u, u))

    for i, (api_url, target, src_url) in enumerate(tasks[:max_pages]):
        try:
            if api_url:
                data = _wiki_api(api_url, {"action": "parse", "page": target, "prop": "text", "redirects": "1", "disableeditsection": "1"})
                parsed = data.get("parse") or {}
                html_body = (parsed.get("text") or {}).get("*") or ""
                real_title = parsed.get("title") or target
            else:
                req = urllib.request.Request(target, headers={"User-Agent": "NovelStudio/3.0 (+local)"})
                with netsafe.urlopen(req, timeout=25) as r:
                    html_body = r.read().decode("utf-8", errors="replace")
                tm = re.search(r"<title[^>]*>([\s\S]*?)</title>", html_body, re.I)
                real_title = re.sub(r"\s+", " ", tm.group(1)).strip() if tm else target
            parser = _HTML2MD()
            parser.feed(html_body)
            parser.close()
            md = parser.markdown()
            if not md:
                raise KBError("沒有可擷取的文字內容")
            fname = "wiki_%s.md" % (re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", real_title).strip(" .")[:80] or "page")
            doc = "# %s\n\n> Source: %s\n\n%s\n" % (real_title, src_url, md)
            add_upload(book_dir, kb_id, fname, doc.encode("utf-8"))
            saved.append({"title": real_title, "file": fname, "chars": len(doc)})
        except Exception as e:                              # noqa: BLE001
            errors.append({"target": target, "error": str(e)})
        if i + 1 < len(tasks):
            time.sleep(0.25)

    idx_stats = build_index(book_dir, kb_id) if (reindex and saved) else None
    return {"saved": saved, "errors": errors, "count": len(saved), "error_count": len(errors), "index": idx_stats}
