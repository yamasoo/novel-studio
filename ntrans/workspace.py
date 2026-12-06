"""書架與書籍目錄管理：純文字 JSON + 原子寫檔 + 安全路徑校驗。

每本書存放在 library/<book_id>/：
  book.json              書籍元資料與章節索引
  chapters/ch-0001.json  單章原文段落與譯文段落（1:1 對齊）
  glossary.tsv           本書專屬術語表
  cover.<ext>            選用封面圖（由 EPUB 匯入時保留）
"""
import json
import os
import re
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

VALID_DIRECTIONS = {
    "ja->zh-TW": ("ja", "zh-TW", "日 → 繁中"),
    "ja->zh-CN": ("ja", "zh-CN", "日 → 簡中"),
    "zh->ja": ("zh", "ja", "中 → 日"),
    "en->zh-TW": ("en", "zh-TW", "英 → 繁中"),
    "en->zh-CN": ("en", "zh-CN", "英 → 簡中"),
    "zh->en": ("zh", "en", "中 → 英"),
}

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def write_atomic(path, text):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, p)


def write_json_atomic(path, data):
    write_atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def slugify_id(title, existing_ids=None):
    existing = set(existing_ids or ())
    cleaned = re.sub(r"[^A-Za-z0-9]+", "-", str(title or "").strip()).strip("-").lower()
    base = (cleaned[:36] or "book") + "-" + time.strftime("%Y%m%d-%H%M%S")
    cand = base
    n = 2
    while cand in existing:
        cand = "%s-%d" % (base, n)
        n += 1
    return cand


def safe_book_dir(library_root, book_id):
    bid = str(book_id or "").strip()
    if not bid or not _SAFE_ID_RE.match(bid) or bid in (".", ".."):
        raise ValueError("無效的書籍 ID：%s" % bid)
    root = Path(library_root).resolve()
    target = (root / bid).resolve()
    if target.parent != root:
        raise ValueError("書籍路徑越界：%s" % bid)
    return target


def safe_chapter_path(book_dir, chapter_id):
    cid = str(chapter_id or "").strip()
    if not cid or not _SAFE_ID_RE.match(cid) or cid in (".", ".."):
        raise ValueError("無效的章節 ID：%s" % cid)
    ch_dir = (Path(book_dir) / "chapters").resolve()
    target = (ch_dir / (cid + ".json")).resolve()
    if target.parent != ch_dir:
        raise ValueError("章節路徑越界：%s" % cid)
    return target


def list_books(library_root):
    root = Path(library_root)
    if not root.is_dir():
        return []
    out = []
    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        meta_file = entry / "book.json"
        if not entry.is_dir() or not meta_file.is_file():
            continue
        try:
            meta = read_json(meta_file)
        except Exception:
            continue
        chapters = meta.get("chapters") or []
        total = len(chapters)
        done = sum(1 for c in chapters if c.get("translated"))
        out.append({
            "id": meta.get("id") or entry.name,
            "title": meta.get("title") or entry.name,
            "title_trans": meta.get("title_trans") or "",
            "author": meta.get("author") or "",
            "direction": meta.get("direction") or "ja->zh-TW",
            "source_lang": meta.get("source_lang") or "ja",
            "target_lang": meta.get("target_lang") or "zh-TW",
            "source_type": meta.get("source_type") or "txt",
            "ns_book_id": meta.get("ns_book_id") or "",
            "cover_file": meta.get("cover_file") or "",
            "total_chapters": total,
            "translated_chapters": done,
            "read_progress": meta.get("read_progress") or {},
            "created_at": meta.get("created_at") or "",
            "updated_at": meta.get("updated_at") or "",
        })
    out.sort(key=lambda b: b.get("updated_at") or b.get("created_at") or "", reverse=True)
    return out


def create_book(
    library_root,
    *,
    title,
    author="",
    direction="ja->zh-TW",
    source_type="txt",
    chapters=None,
    cover_bytes=None,
    cover_ext=".jpg",
):
    if direction not in VALID_DIRECTIONS:
        raise ValueError("不支援的翻譯方向：%s" % direction)
    src_lang, tgt_lang, _ = VALID_DIRECTIONS[direction]
    root = Path(library_root)
    root.mkdir(parents=True, exist_ok=True)
    existing = [p.name for p in root.iterdir() if p.is_dir()]
    book_id = slugify_id(title, existing)
    bdir = safe_book_dir(root, book_id)
    (bdir / "chapters").mkdir(parents=True, exist_ok=True)

    cover_file = ""
    if cover_bytes:
        ext = str(cover_ext or ".jpg").lower()
        if not ext.startswith("."):
            ext = "." + ext
        if ext not in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
            ext = ".jpg"
        cover_file = "cover" + ext
        (bdir / cover_file).write_bytes(cover_bytes)

    now = now_iso()
    ch_index = []
    for idx, ch in enumerate(chapters or [], start=1):
        cid = "ch-%04d" % idx
        raw_paras = ch.get("paragraphs") or []
        paras = []
        for p_idx, text in enumerate(raw_paras, start=1):
            t = str(text or "").strip()
            if not t:
                continue
            paras.append({"id": p_idx, "src": t, "dst": "", "edited": False})
        ch_title = str(ch.get("title") or ("第 %d 章" % idx)).strip()
        ch_data = {
            "id": cid,
            "index": idx,
            "title": ch_title,
            "title_trans": "",
            "paragraphs": paras,
            "meta": {"provider_id": "", "model": "", "updated_at": ""},
        }
        write_json_atomic(safe_chapter_path(bdir, cid), ch_data)
        ch_index.append({
            "id": cid,
            "index": idx,
            "title": ch_title,
            "title_trans": "",
            "para_count": len(paras),
            "char_count": sum(len(p["src"]) for p in paras),
            "translated": False,
            "provider_id": "",
            "updated_at": "",
        })

    meta = {
        "format_version": 1,
        "id": book_id,
        "title": str(title or "未命名小說").strip(),
        "title_trans": "",
        "author": str(author or "").strip(),
        "direction": direction,
        "source_lang": src_lang,
        "target_lang": tgt_lang,
        "source_type": source_type,
        "cover_file": cover_file,
        "chapters": ch_index,
        "read_progress": {"chapter_id": ch_index[0]["id"] if ch_index else "", "scroll_ratio": 0.0},
        "created_at": now,
        "updated_at": now,
    }
    write_json_atomic(bdir / "book.json", meta)
    return meta


def load_book(library_root, book_id):
    bdir = safe_book_dir(library_root, book_id)
    meta_file = bdir / "book.json"
    if not meta_file.is_file():
        raise FileNotFoundError("找不到書籍：%s" % book_id)
    return read_json(meta_file)


def save_book(library_root, book_id, meta):
    bdir = safe_book_dir(library_root, book_id)
    meta["updated_at"] = now_iso()
    write_json_atomic(bdir / "book.json", meta)
    return meta


def update_book_meta(library_root, book_id, *, title=None, title_trans=None, author=None, direction=None):
    meta = load_book(library_root, book_id)
    if title is not None and str(title).strip():
        meta["title"] = str(title).strip()
    if title_trans is not None:
        meta["title_trans"] = str(title_trans).strip()
    if author is not None:
        meta["author"] = str(author).strip()
    if direction is not None:
        if direction not in VALID_DIRECTIONS:
            raise ValueError("不支援的翻譯方向：%s" % direction)
        src_lang, tgt_lang, _ = VALID_DIRECTIONS[direction]
        meta["direction"] = direction
        meta["source_lang"] = src_lang
        meta["target_lang"] = tgt_lang
    return save_book(library_root, book_id, meta)


def update_read_progress(library_root, book_id, chapter_id, scroll_ratio=0.0):
    meta = load_book(library_root, book_id)
    meta["read_progress"] = {
        "chapter_id": str(chapter_id or ""),
        "scroll_ratio": max(0.0, min(1.0, float(scroll_ratio or 0.0))),
    }
    return save_book(library_root, book_id, meta)


def set_book_cover(library_root, book_id, raw_bytes, filename="cover.jpg"):
    """上傳或更換書籍封面圖（支援 jpg/jpeg/png/webp/gif），自動清除舊封面並更新 book.json。"""
    if not raw_bytes:
        raise ValueError("封面圖片內容為空")
    ext = Path(str(filename or "cover.jpg")).suffix.lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
        raise ValueError("封面僅支援 JPG、PNG、WEBP 或 GIF 圖片")
    meta = load_book(library_root, book_id)
    bdir = safe_book_dir(library_root, book_id)
    for old in bdir.glob("cover.*"):
        try:
            old.unlink()
        except OSError:
            pass
    cover_file = "cover" + ext
    tmp = bdir / (cover_file + ".tmp")
    tmp.write_bytes(raw_bytes)
    os.replace(tmp, bdir / cover_file)
    meta["cover_file"] = cover_file
    return save_book(library_root, book_id, meta)


def delete_book(library_root, book_id):
    bdir = safe_book_dir(library_root, book_id)
    if not bdir.is_dir():
        raise FileNotFoundError("找不到書籍：%s" % book_id)
    shutil.rmtree(bdir)
    return True


def load_chapter(library_root, book_id, chapter_id):
    bdir = safe_book_dir(library_root, book_id)
    path = safe_chapter_path(bdir, chapter_id)
    if not path.is_file():
        raise FileNotFoundError("找不到章節：%s" % chapter_id)
    return read_json(path)


def save_chapter(library_root, book_id, chapter_id, chapter_data, *, sync_book=True):
    bdir = safe_book_dir(library_root, book_id)
    path = safe_chapter_path(bdir, chapter_id)
    now = now_iso()
    chapter_data.setdefault("meta", {})
    chapter_data["meta"]["updated_at"] = now
    write_json_atomic(path, chapter_data)

    if sync_book:
        meta = load_book(library_root, book_id)
        paras = chapter_data.get("paragraphs") or []
        translated = bool(paras) and all(str(p.get("dst") or "").strip() for p in paras)
        if not paras and str(chapter_data.get("title_trans") or "").strip():
            translated = True
        for item in meta.get("chapters") or []:
            if item.get("id") == chapter_id:
                item["title"] = chapter_data.get("title") or item.get("title") or ""
                item["title_trans"] = chapter_data.get("title_trans") or ""
                item["para_count"] = len(paras)
                item["char_count"] = sum(len(str(p.get("src") or "")) for p in paras)
                item["translated"] = translated
                item["provider_id"] = chapter_data.get("meta", {}).get("provider_id") or item.get("provider_id") or ""
                item["updated_at"] = now
                break
        save_book(library_root, book_id, meta)
    return chapter_data


def edit_paragraph(library_root, book_id, chapter_id, para_id, dst_text):
    ch = load_chapter(library_root, book_id, chapter_id)
    found = False
    for p in ch.get("paragraphs") or []:
        if int(p.get("id") or 0) == int(para_id):
            p["dst"] = str(dst_text or "").strip()
            p["edited"] = True
            found = True
            break
    if not found:
        raise KeyError("找不到段落 #%s" % para_id)
    return save_chapter(library_root, book_id, chapter_id, ch, sync_book=True)
