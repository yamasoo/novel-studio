"""本地書籍匯入：支援 TXT、EPUB 與 novel-studio 書籍目錄（v3）。

純 Python 標準函式庫實作，不依賴外部工具。
"""
import json
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from html.parser import HTMLParser
from pathlib import Path

from . import glossary, workspace

_CHAPTER_HEAD_RE = re.compile(
    r"^(?:"
    r"(?:第\s*[0-9０-９一二三四五六七八九十百千萬零〇]+\s*[章話回節卷部幕集篇](?:[\s　：:．.\-].*)?)"
    r"|(?:(?:序章|終章|尾聲|番外|後記|楔子|間章|幕間|プロローグ|エピローグ|あとがき|序幕)(?:[\s　：:．.\-].*)?)"
    r"|(?:(?:Chapter|CHAPTER|Episode|EPISODE|Part|PART|Prologue|Epilogue)\s*[0-9IVXLC]*(?:[\s：:.\-].*)?)"
    r"|(?:[【\[「](?:第?[0-9０-９一二三四五六七八九十]+[章話回節]?|Prologue|Epilogue)[^】\]」]{0,40}[】\]」].*)"
    r"|(?:#{1,3}\s+\S.*)"
    r"|(?:[■◆●★☆◎◇□▲▼]\s*\S.*)"
    r"|(?:[一二三四五六七八九十百]+[、．.]\s*\S.*)"
    r"|(?:[0-9]{1,4}[．.、]\s*\S.*)"
    r")$"
)

_DIVIDER_RE = re.compile(r"^[#=\-*─━═~～_・●◆■★☆\s]{5,}$")

_FALLBACK_CHUNK_CHARS = 3500


_PUA_CHAR_MAP = {
    "\uf6f2": "〇",  # 舊版 Big5/Adobe/日文外字區（PUA）的「〇」，轉回標準 U+3007 避免缺字框與模型誤判
}


def normalize_source_text(text):
    out = str(text or "")
    for bad, good in _PUA_CHAR_MAP.items():
        if bad in out:
            out = out.replace(bad, good)
    return out


def decode_text_bytes(raw_bytes):
    """自動嘗試常見中文／日文／英文純文字編碼，並修正已知 PUA 外字區亂碼。"""
    if not raw_bytes:
        return ""
    if raw_bytes.startswith(b"\xef\xbb\xbf"):
        return normalize_source_text(raw_bytes.decode("utf-8-sig"))
    if raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
        return normalize_source_text(raw_bytes.decode("utf-16"))
    for enc in ("utf-8", "cp932", "shift_jis", "gb18030", "big5", "cp1252"):
        try:
            return normalize_source_text(raw_bytes.decode(enc))
        except UnicodeDecodeError:
            continue
    return normalize_source_text(raw_bytes.decode("utf-8", errors="replace"))


def detect_source_lang(text):
    """簡易偵測文本主要語言（ja / zh / en）。"""
    sample = (text or "")[:6000]
    kana = len(re.findall(r"[\u3040-\u30ff]", sample))
    cjk = len(re.findall(r"[\u4e00-\u9fff]", sample))
    latin = len(re.findall(r"[A-Za-z]", sample))
    if kana >= 15 and kana * 3 >= cjk:
        return "ja"
    if cjk >= 30 and cjk >= latin // 2:
        return "zh"
    if latin >= 50:
        return "en"
    if kana > 0:
        return "ja"
    return "zh" if cjk > 0 else "en"


def default_direction_for_lang(src_lang, default_targets=None):
    prefs = default_targets if isinstance(default_targets, dict) else {}
    if src_lang == "ja":
        tgt = str(prefs.get("ja") or "zh-TW")
        cand = "ja->%s" % tgt
        return cand if cand in workspace.VALID_DIRECTIONS else "ja->zh-TW"
    if src_lang == "en":
        tgt = str(prefs.get("en") or "zh-TW")
        cand = "en->%s" % tgt
        return cand if cand in workspace.VALID_DIRECTIONS else "en->zh-TW"
    tgt = str(prefs.get("zh") or "en")
    cand = "zh->%s" % tgt
    return cand if cand in workspace.VALID_DIRECTIONS else "zh->en"


def _compile_head_regex(custom_regex=None):
    if custom_regex and str(custom_regex).strip():
        try:
            return re.compile(str(custom_regex).strip())
        except re.error as err:
            raise ValueError("自訂切章正則語法錯誤：%s" % err)
    return _CHAPTER_HEAD_RE


def _clean_heading(line):
    return re.sub(r"^#{1,3}\s+", "", str(line or "").strip()).strip()


def split_txt_chapters(text, fallback_title="第 1 章", *, custom_regex=None, chunk_chars=_FALLBACK_CHUNK_CHARS):
    """將純文字依章節標題切分；支援預設中日英網文／Markdown／符號標題與自訂正則，找不到標題時依字數自動切章。"""
    head_re = _compile_head_regex(custom_regex)
    norm = normalize_source_text(text).replace("\r\n", "\n").replace("\r", "\n")
    lines = norm.split("\n")
    chapters = []
    cur_title = None
    cur_paras = []

    def _flush():
        nonlocal cur_title, cur_paras
        cleaned = [p.strip() for p in cur_paras if p.strip()]
        if cleaned:
            chapters.append({
                "title": cur_title or (fallback_title if not chapters else ("第 %d 章" % (len(chapters) + 1))),
                "paragraphs": cleaned,
            })
        cur_paras = []

    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if _DIVIDER_RE.match(line):
            continue
        if len(line) <= 90 and head_re.match(line):
            _flush()
            cur_title = _clean_heading(line)
        else:
            cur_paras.append(line)
    _flush()

    limit = max(500, int(chunk_chars or _FALLBACK_CHUNK_CHARS))
    if len(chapters) == 1 and sum(len(p) for p in chapters[0]["paragraphs"]) > limit * 2:
        paras = chapters[0]["paragraphs"]
        out = []
        buf = []
        acc = 0
        for p in paras:
            if buf and acc + len(p) > limit:
                out.append({"title": "第 %d 節" % (len(out) + 1), "paragraphs": buf})
                buf = []
                acc = 0
            buf.append(p)
            acc += len(p)
        if buf:
            out.append({"title": "第 %d 節" % (len(out) + 1), "paragraphs": buf})
        return out

    return chapters or [{"title": fallback_title, "paragraphs": []}]


def preview_txt_split(raw_bytes, *, custom_regex=None, chunk_chars=_FALLBACK_CHUNK_CHARS, default_targets=None):
    text = decode_text_bytes(raw_bytes)
    if not text.strip():
        raise ValueError("TXT 檔案內容為空")
    src_lang = detect_source_lang(text)
    chapters = split_txt_chapters(text, custom_regex=custom_regex, chunk_chars=chunk_chars)
    return {
        "detected_lang": src_lang,
        "suggested_direction": default_direction_for_lang(src_lang, default_targets=default_targets),
        "total_chapters": len(chapters),
        "chapters": [
            {
                "index": i,
                "title": c["title"],
                "para_count": len(c["paragraphs"]),
                "char_count": sum(len(p) for p in c["paragraphs"]),
            }
            for i, c in enumerate(chapters, start=1)
        ],
    }


class _XHTMLParagraphExtractor(HTMLParser):
    """將 EPUB 章節 XHTML 解析為標題與純文字段落，自動去除 <rt>/<rp> 振假名與腳本樣式。"""

    _BLOCK_TAGS = {"p", "div", "li", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6"}
    _HEAD_TAGS = {"h1", "h2", "h3", "h4"}
    _SKIP_TAGS = {"script", "style", "rt", "rp", "head"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.paragraphs = []
        self._skip_depth = 0
        self._in_title_tag = False
        self._in_head_tag = False
        self._buf = []
        self._head_buf = []
        self._doc_title_buf = []

    def _flush_buf(self):
        text = re.sub(r"[ \t\f\v]+", " ", "".join(self._buf)).strip()
        if text:
            self.paragraphs.append(text)
        self._buf = []

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t == "title":
            self._in_title_tag = True
            return
        if t in self._SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if t == "br":
            self._flush_buf()
            return
        if t in self._BLOCK_TAGS:
            self._flush_buf()
        if t in self._HEAD_TAGS:
            self._in_head_tag = True
            self._head_buf = []

    def handle_endtag(self, tag):
        t = tag.lower()
        if t == "title":
            self._in_title_tag = False
            if not self.title:
                self.title = "".join(self._doc_title_buf).strip()
            return
        if t in self._SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth > 0:
            return
        if t in self._HEAD_TAGS:
            self._in_head_tag = False
            h = re.sub(r"\s+", " ", "".join(self._head_buf)).strip()
            if h and not self.title:
                self.title = h
            self._flush_buf()
            return
        if t in self._BLOCK_TAGS:
            self._flush_buf()

    def handle_data(self, data):
        if self._in_title_tag:
            self._doc_title_buf.append(data)
            return
        if self._skip_depth > 0:
            return
        if self._in_head_tag:
            self._head_buf.append(data)
        self._buf.append(data)

    def close(self):
        super().close()
        self._flush_buf()


def _strip_ns(tag):
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _parse_toc_titles(zf, opf_dir, manifest, opf_root):
    """嘗試從 EPUB 3 NAV 或 EPUB 2 NCX 取得各檔案對應的章節名稱。"""
    titles = {}

    # 1. EPUB 3 nav
    nav_href = ""
    for item in manifest.values():
        if "nav" in (item.get("properties") or "").split():
            nav_href = item.get("href") or ""
            break
    if nav_href:
        nav_path = posixpath.normpath(posixpath.join(opf_dir, nav_href))
        if nav_path in zf.namelist():
            try:
                nav_dir = posixpath.dirname(nav_path)
                raw = zf.read(nav_path).decode("utf-8", errors="replace")
                root = ET.fromstring(raw)
                for a in root.iter():
                    if _strip_ns(a.tag).lower() == "a":
                        href = (a.attrib.get("href") or "").split("#", 1)[0]
                        label = "".join(a.itertext()).strip()
                        if href and label:
                            full = posixpath.normpath(posixpath.join(nav_dir, href))
                            titles.setdefault(full, label)
            except Exception:
                pass

    # 2. EPUB 2 ncx
    ncx_href = ""
    for item in manifest.values():
        if item.get("media-type") == "application/x-dtbncx+xml":
            ncx_href = item.get("href") or ""
            break
    if ncx_href:
        ncx_path = posixpath.normpath(posixpath.join(opf_dir, ncx_href))
        if ncx_path in zf.namelist():
            try:
                ncx_dir = posixpath.dirname(ncx_path)
                root = ET.fromstring(zf.read(ncx_path))
                for np in root.iter():
                    if _strip_ns(np.tag) != "navPoint":
                        continue
                    label = ""
                    src = ""
                    for child in np.iter():
                        ct = _strip_ns(child.tag)
                        if ct == "text" and not label:
                            label = (child.text or "").strip()
                        elif ct == "content" and not src:
                            src = (child.attrib.get("src") or "").split("#", 1)[0]
                    if src and label:
                        full = posixpath.normpath(posixpath.join(ncx_dir, src))
                        titles.setdefault(full, label)
            except Exception:
                pass
    return titles


def parse_epub_bytes(raw_bytes, fallback_title="未命名 EPUB"):
    """解析 EPUB 二進位內容，回傳 {title, author, language, chapters, cover_bytes, cover_ext}。"""
    import io

    with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
        names = set(zf.namelist())
        if "META-INF/container.xml" not in names:
            raise ValueError("無效的 EPUB 檔案（缺少 META-INF/container.xml）")
        container = ET.fromstring(zf.read("META-INF/container.xml"))
        opf_path = ""
        for elem in container.iter():
            if _strip_ns(elem.tag) == "rootfile":
                opf_path = elem.attrib.get("full-path") or ""
                if opf_path:
                    break
        if not opf_path or opf_path not in names:
            raise ValueError("無效的 EPUB 檔案（找不到 OPF 檔）")

        opf_dir = posixpath.dirname(opf_path)
        opf_root = ET.fromstring(zf.read(opf_path))

        title = ""
        author = ""
        language = ""
        cover_id = ""
        manifest = {}
        spine_ids = []

        for elem in opf_root.iter():
            tag = _strip_ns(elem.tag)
            if tag == "title" and not title and (elem.text or "").strip():
                title = elem.text.strip()
            elif tag == "creator" and not author and (elem.text or "").strip():
                author = elem.text.strip()
            elif tag == "language" and not language and (elem.text or "").strip():
                language = elem.text.strip()
            elif tag == "meta" and elem.attrib.get("name") == "cover" and elem.attrib.get("content"):
                cover_id = elem.attrib["content"]
            elif tag == "item" and elem.attrib.get("id"):
                manifest[elem.attrib["id"]] = {
                    "href": elem.attrib.get("href") or "",
                    "media-type": elem.attrib.get("media-type") or "",
                    "properties": elem.attrib.get("properties") or "",
                }
            elif tag == "itemref" and elem.attrib.get("idref"):
                spine_ids.append(elem.attrib["idref"])

        # 嘗試提取封面圖
        cover_bytes = None
        cover_ext = ".jpg"
        cover_item = manifest.get(cover_id) if cover_id else None
        if not cover_item:
            for item in manifest.values():
                if "cover-image" in (item.get("properties") or "").split():
                    cover_item = item
                    break
        if cover_item and cover_item.get("href"):
            cpath = posixpath.normpath(posixpath.join(opf_dir, cover_item["href"]))
            if cpath in names:
                cover_bytes = zf.read(cpath)
                cover_ext = Path(cpath).suffix or ".jpg"

        toc_titles = _parse_toc_titles(zf, opf_dir, manifest, opf_root)

        chapters = []
        for idref in spine_ids:
            item = manifest.get(idref)
            if not item:
                continue
            mtype = item.get("media-type") or ""
            if "html" not in mtype and not item.get("href", "").lower().endswith((".xhtml", ".html", ".htm")):
                continue
            if "nav" in (item.get("properties") or "").split():
                continue
            fpath = posixpath.normpath(posixpath.join(opf_dir, item["href"]))
            if fpath not in names:
                continue
            raw_html = decode_text_bytes(zf.read(fpath))
            parser = _XHTMLParagraphExtractor()
            parser.feed(raw_html)
            parser.close()
            paras = [p for p in parser.paragraphs if p.strip()]
            if not paras:
                continue
            ch_title = toc_titles.get(fpath) or parser.title or ("第 %d 章" % (len(chapters) + 1))
            # 若第一段與章節標題完全相同，避免重複出現
            if paras and paras[0].strip() == ch_title.strip() and len(paras) > 1:
                paras = paras[1:]
            chapters.append({"title": ch_title, "paragraphs": paras})

        return {
            "title": title or fallback_title,
            "author": author,
            "language": language,
            "chapters": chapters,
            "cover_bytes": cover_bytes,
            "cover_ext": cover_ext,
        }


def import_txt_bytes(
    library_root,
    filename,
    raw_bytes,
    *,
    title=None,
    author="",
    direction=None,
    default_targets=None,
    custom_regex=None,
    chunk_chars=_FALLBACK_CHUNK_CHARS,
):
    text = decode_text_bytes(raw_bytes)
    if not text.strip():
        raise ValueError("TXT 檔案內容為空")
    stem = Path(filename or "untitled.txt").stem
    book_title = (title or "").strip() or stem
    chapters = split_txt_chapters(text, custom_regex=custom_regex, chunk_chars=chunk_chars)
    if not direction:
        src_lang = detect_source_lang(text)
        direction = default_direction_for_lang(src_lang, default_targets=default_targets)
    return workspace.create_book(
        library_root,
        title=book_title,
        author=author,
        direction=direction,
        source_type="txt",
        chapters=chapters,
    )


def resplit_book(library_root, book_id, *, custom_regex=None, chunk_chars=_FALLBACK_CHUNK_CHARS):
    """對已匯入的書籍重新切章，並以原文比對保留已完成的段落譯文。"""
    meta = workspace.load_book(library_root, book_id)
    bdir = workspace.safe_book_dir(library_root, book_id)
    lines = []
    trans_cache = {}
    title_cache = {}

    for item in meta.get("chapters") or []:
        ch = workspace.load_chapter(library_root, book_id, item["id"])
        t = str(ch.get("title") or "").strip()
        if t and not re.fullmatch(r"第\s*\d+\s*[章節]", t):
            lines.append(t)
            if ch.get("title_trans"):
                title_cache[t] = ch["title_trans"]
        for p in ch.get("paragraphs") or []:
            src = str(p.get("src") or "").strip()
            if src:
                lines.append(src)
                if str(p.get("dst") or "").strip():
                    trans_cache[src] = (p["dst"], bool(p.get("edited")))

    new_chapters = split_txt_chapters("\n".join(lines), custom_regex=custom_regex, chunk_chars=chunk_chars)
    if not new_chapters:
        raise ValueError("重新切章結果為空")

    ch_dir = bdir / "chapters"
    for old_file in ch_dir.glob("*.json"):
        old_file.unlink()

    now = workspace.now_iso()
    ch_index = []
    for idx, ch in enumerate(new_chapters, start=1):
        cid = "ch-%04d" % idx
        paras = []
        for p_idx, src in enumerate(ch["paragraphs"], start=1):
            dst, edited = trans_cache.get(src, ("", False))
            paras.append({"id": p_idx, "src": src, "dst": dst, "edited": edited})
        ch_title = str(ch["title"]).strip()
        title_trans = title_cache.get(ch_title, "")
        translated = bool(paras) and all(str(p["dst"]).strip() for p in paras)
        ch_data = {
            "id": cid,
            "index": idx,
            "title": ch_title,
            "title_trans": title_trans,
            "paragraphs": paras,
            "meta": {"provider_id": "", "model": "", "updated_at": now if translated else ""},
        }
        workspace.write_json_atomic(workspace.safe_chapter_path(bdir, cid), ch_data)
        ch_index.append({
            "id": cid,
            "index": idx,
            "title": ch_title,
            "title_trans": title_trans,
            "para_count": len(paras),
            "char_count": sum(len(p["src"]) for p in paras),
            "translated": translated,
            "provider_id": "",
            "updated_at": now if translated else "",
        })

    meta["chapters"] = ch_index
    meta["read_progress"] = {"chapter_id": ch_index[0]["id"] if ch_index else "", "scroll_ratio": 0.0}
    return workspace.save_book(library_root, book_id, meta)


def import_epub_bytes(library_root, filename, raw_bytes, *, title=None, author="", direction=None, default_targets=None):
    stem = Path(filename or "untitled.epub").stem
    parsed = parse_epub_bytes(raw_bytes, fallback_title=stem)
    if not parsed["chapters"]:
        raise ValueError("EPUB 檔案中找不到可讀取的文字章節")
    book_title = (title or "").strip() or parsed["title"]
    book_author = (author or "").strip() or parsed["author"]
    if not direction:
        lang_hint = (parsed.get("language") or "").lower()
        if lang_hint.startswith("ja"):
            src_lang = "ja"
        elif lang_hint.startswith("en"):
            src_lang = "en"
        elif lang_hint.startswith("zh"):
            src_lang = "zh"
        else:
            sample = "\n".join(parsed["chapters"][0]["paragraphs"][:20])
            src_lang = detect_source_lang(sample)
        direction = default_direction_for_lang(src_lang, default_targets=default_targets)
    return workspace.create_book(
        library_root,
        title=book_title,
        author=book_author,
        direction=direction,
        source_type="epub",
        chapters=parsed["chapters"],
        cover_bytes=parsed["cover_bytes"],
        cover_ext=parsed["cover_ext"],
    )


def import_novel_studio_dir(library_root, book_path, *, direction=None, default_targets=None):
    """直接匯入 novel-studio（v3）書籍目錄，並自動帶入 bible/glossary.md。"""
    src_dir = Path(book_path).resolve()
    if not src_dir.is_dir():
        raise FileNotFoundError("找不到目錄：%s" % book_path)
    meta_file = src_dir / "book.json"
    ms_dir = src_dir / "manuscript"
    if not ms_dir.is_dir():
        raise ValueError("此目錄不是標準 novel-studio 書籍（缺少 manuscript/）")

    ns_meta = {}
    if meta_file.is_file():
        ns_meta = json.loads(meta_file.read_text(encoding="utf-8"))
    book_title = str(ns_meta.get("title") or src_dir.name).strip()
    ns_lang = str(ns_meta.get("lang") or "").lower()

    md_files = sorted(ms_dir.glob("*.md"))
    if not md_files:
        raise ValueError("manuscript/ 目錄下沒有任何 .md 章節檔")

    chapters = []
    sample_texts = []
    for idx, f in enumerate(md_files, start=1):
        raw = f.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
        lines = raw.split("\n")
        ch_title = ""
        paras = []
        for line in lines:
            s = line.strip()
            if not s:
                continue
            if not ch_title and s.startswith("#"):
                ch_title = s.lstrip("#").strip()
                continue
            paras.append(s)
        if not paras:
            continue
        chapters.append({"title": ch_title or f.stem or ("第 %d 章" % idx), "paragraphs": paras})
        if len(sample_texts) < 10:
            sample_texts.extend(paras[:5])

    if not chapters:
        raise ValueError("manuscript/ 章節皆為空")

    if not direction:
        if ns_lang.startswith("ja"):
            src_lang = "ja"
        elif ns_lang.startswith("en"):
            src_lang = "en"
        elif ns_lang.startswith("zh"):
            src_lang = "zh"
        else:
            src_lang = detect_source_lang("\n".join(sample_texts))
        direction = default_direction_for_lang(src_lang, default_targets=default_targets)

    # 自動偵測 novel-studio 書籍目錄內的既有封面圖
    cover_bytes = None
    cover_ext = ".jpg"
    cover_candidates = []
    if ns_meta.get("cover"):
        cover_candidates.append(src_dir / str(ns_meta["cover"]))
    for rel in (
        "cover.jpg", "cover.jpeg", "cover.png", "cover.webp",
        "illustrations/cover.jpg", "illustrations/cover.png", "illustrations/cover.webp",
        "images/cover.jpg", "images/cover.png", "images/cover.webp",
    ):
        cover_candidates.append(src_dir / rel)
    for cand in cover_candidates:
        if cand.is_file():
            cover_bytes = cand.read_bytes()
            cover_ext = cand.suffix.lower() or ".jpg"
            break

    meta = workspace.create_book(
        library_root,
        title=book_title,
        author=str(ns_meta.get("author") or ""),
        direction=direction,
        source_type="novel-studio",
        chapters=chapters,
        cover_bytes=cover_bytes,
        cover_ext=cover_ext,
    )

    # 若存在 bible/glossary.md，自動轉換為本書初始術語表
    gloss_md = src_dir / "bible" / "glossary.md"
    if gloss_md.is_file():
        entries = glossary.parse_novel_studio_glossary(gloss_md.read_text(encoding="utf-8-sig"))
        if entries:
            bdir = workspace.safe_book_dir(library_root, meta["id"])
            glossary.save(bdir, entries)

    return meta
