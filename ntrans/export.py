"""匯出模組：支援純譯文 / 雙語對照的 TXT 與 EPUB 3（純 Python 標準函式庫）。"""
import html
import io
import re
import uuid
import zipfile
from pathlib import Path

from . import workspace


def _safe_filename(name, suffix):
    cleaned = re.sub(r'[\\/:*?"<>|\r\n]+', "_", str(name or "novel")).strip(" ._")
    return (cleaned[:80] or "novel") + suffix


def _display_title(meta):
    return str(meta.get("title_trans") or meta.get("title") or "未命名小說").strip()


def export_txt(library_root, book_id, *, mode="bilingual"):
    """匯出 TXT，mode='bilingual'（雙語上下對照）或 'mono'（純譯文，未翻段落退回原文）。"""
    if mode not in ("bilingual", "mono"):
        raise ValueError("無效的匯出模式：%s" % mode)
    meta = workspace.load_book(library_root, book_id)
    title = _display_title(meta)
    lines = [title]
    if meta.get("title_trans") and meta.get("title") and mode == "bilingual":
        lines.append(meta["title"])
    if meta.get("author"):
        lines.append("作者：%s" % meta["author"])
    lines.append("=" * 40)
    lines.append("")

    for item in meta.get("chapters") or []:
        ch = workspace.load_chapter(library_root, book_id, item["id"])
        ch_src_title = str(ch.get("title") or "").strip()
        ch_dst_title = str(ch.get("title_trans") or "").strip()
        if mode == "bilingual":
            lines.append(ch_dst_title or ch_src_title)
            if ch_dst_title and ch_src_title and ch_dst_title != ch_src_title:
                lines.append(ch_src_title)
        else:
            lines.append(ch_dst_title or ch_src_title)
        lines.append("")

        for p in ch.get("paragraphs") or []:
            src = str(p.get("src") or "").strip()
            dst = str(p.get("dst") or "").strip()
            if mode == "bilingual":
                if src:
                    lines.append(src)
                if dst:
                    lines.append(dst)
                lines.append("")
            else:
                lines.append(dst or src)
                lines.append("")
        lines.append("")

    suffix = "_雙語.txt" if mode == "bilingual" else "_譯文.txt"
    filename = _safe_filename(title, suffix)
    return filename, ("\n".join(lines).rstrip() + "\n").encode("utf-8")


_EPUB_CSS = """body {
  font-family: "Noto Serif TC", "Source Han Serif TC", "Hiragino Mincho ProN", Georgia, serif;
  line-height: 1.85;
  margin: 1.2em;
  color: #222;
}
h1.ch-title {
  font-size: 1.35em;
  margin: 0.4em 0 0.25em;
  line-height: 1.4;
}
p.ch-subtitle {
  font-size: 0.92em;
  color: #666;
  margin: 0 0 1.4em;
}
p.para-dst {
  margin: 0.35em 0 1em;
  text-indent: 2em;
}
p.para-src {
  margin: 0.85em 0 0.2em;
  font-size: 0.88em;
  color: #666;
  line-height: 1.6;
}
div.pair {
  margin-bottom: 0.9em;
}
"""


def _epub_lang_code(meta):
    t = str(meta.get("target_lang") or "zh-TW")
    if t == "zh-TW":
        return "zh-Hant"
    if t == "zh-CN":
        return "zh-Hans"
    return t


def _image_mime(ext):
    e = str(ext or "").lower()
    if e in (".jpg", ".jpeg"):
        return "image/jpeg"
    if e == ".png":
        return "image/png"
    if e == ".webp":
        return "image/webp"
    if e == ".gif":
        return "image/gif"
    return "image/jpeg"


def export_epub(library_root, book_id, *, mode="bilingual"):
    """匯出標準 EPUB 3 電子書，支援雙語對照（bilingual）或純譯文（mono）。"""
    if mode not in ("bilingual", "mono"):
        raise ValueError("無效的匯出模式：%s" % mode)
    meta = workspace.load_book(library_root, book_id)
    bdir = workspace.safe_book_dir(library_root, book_id)
    title = _display_title(meta)
    author = str(meta.get("author") or "Unknown").strip()
    lang = _epub_lang_code(meta)
    book_uid = "urn:uuid:%s" % uuid.uuid4()
    modified = (meta.get("updated_at") or "2026-01-01T00:00:00Z")[:19].rstrip("Z") + "Z"

    cover_file = meta.get("cover_file") or ""
    cover_path = (bdir / cover_file) if cover_file else None
    has_cover = bool(cover_path and cover_path.is_file())

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        # 1. mimetype 必須為第一個檔案且不壓縮（EPUB 規範）
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)

        # 2. META-INF/container.xml
        container_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
            '  <rootfiles>\n'
            '    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>\n'
            '  </rootfiles>\n'
            '</container>\n'
        )
        zf.writestr("META-INF/container.xml", container_xml, compress_type=zipfile.ZIP_DEFLATED)

        # 3. CSS
        zf.writestr("OEBPS/style.css", _EPUB_CSS, compress_type=zipfile.ZIP_DEFLATED)

        manifest_items = [
            '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
            '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
            '<item id="css" href="style.css" media-type="text/css"/>',
        ]
        spine_items = []
        nav_links = []
        ncx_points = []

        if has_cover:
            c_ext = cover_path.suffix.lower() or ".jpg"
            c_href = "cover" + c_ext
            zf.writestr("OEBPS/" + c_href, cover_path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
            manifest_items.append(
                '<item id="cover-image" href="%s" media-type="%s" properties="cover-image"/>'
                % (html.escape(c_href), _image_mime(c_ext))
            )

        # 4. 各章 XHTML
        for idx, item in enumerate(meta.get("chapters") or [], start=1):
            ch = workspace.load_chapter(library_root, book_id, item["id"])
            ch_src_title = str(ch.get("title") or ("第 %d 章" % idx)).strip()
            ch_dst_title = str(ch.get("title_trans") or "").strip()
            heading = ch_dst_title or ch_src_title

            body_parts = ['<h1 class="ch-title">%s</h1>' % html.escape(heading)]
            if mode == "bilingual" and ch_dst_title and ch_src_title and ch_dst_title != ch_src_title:
                body_parts.append('<p class="ch-subtitle">%s</p>' % html.escape(ch_src_title))

            for p in ch.get("paragraphs") or []:
                src = str(p.get("src") or "").strip()
                dst = str(p.get("dst") or "").strip()
                if mode == "bilingual":
                    pair_html = ['<div class="pair">']
                    if src:
                        pair_html.append('  <p class="para-src">%s</p>' % html.escape(src))
                    if dst:
                        pair_html.append('  <p class="para-dst">%s</p>' % html.escape(dst))
                    pair_html.append("</div>")
                    body_parts.append("\n".join(pair_html))
                else:
                    body_parts.append('<p class="para-dst">%s</p>' % html.escape(dst or src))

            fname = "ch-%04d.xhtml" % idx
            xhtml = (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<!DOCTYPE html>\n'
                '<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="%s" lang="%s">\n'
                '<head>\n'
                '  <meta charset="utf-8"/>\n'
                '  <title>%s</title>\n'
                '  <link rel="stylesheet" type="text/css" href="style.css"/>\n'
                '</head>\n'
                '<body>\n%s\n</body>\n'
                '</html>\n'
            ) % (lang, lang, html.escape(heading), "\n".join(body_parts))

            zf.writestr("OEBPS/" + fname, xhtml, compress_type=zipfile.ZIP_DEFLATED)
            item_id = "ch-%04d" % idx
            manifest_items.append('<item id="%s" href="%s" media-type="application/xhtml+xml"/>' % (item_id, fname))
            spine_items.append('<itemref idref="%s"/>' % item_id)
            nav_links.append('      <li><a href="%s">%s</a></li>' % (fname, html.escape(heading)))
            ncx_points.append(
                '    <navPoint id="navPoint-%d" playOrder="%d">\n'
                '      <navLabel><text>%s</text></navLabel>\n'
                '      <content src="%s"/>\n'
                '    </navPoint>' % (idx, idx, html.escape(heading), fname)
            )

        # 5. EPUB 3 nav.xhtml
        nav_xhtml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE html>\n'
            '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="%s">\n'
            '<head><meta charset="utf-8"/><title>%s</title></head>\n'
            '<body>\n'
            '  <nav epub:type="toc" id="toc">\n'
            '    <h1>目錄</h1>\n'
            '    <ol>\n%s\n    </ol>\n'
            '  </nav>\n'
            '</body>\n'
            '</html>\n'
        ) % (lang, html.escape(title), "\n".join(nav_links))
        zf.writestr("OEBPS/nav.xhtml", nav_xhtml, compress_type=zipfile.ZIP_DEFLATED)

        # 6. EPUB 2 toc.ncx（相容舊款電子書閱讀器）
        toc_ncx = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">\n'
            '  <head><meta name="dtb:uid" content="%s"/></head>\n'
            '  <docTitle><text>%s</text></docTitle>\n'
            '  <navMap>\n%s\n  </navMap>\n'
            '</ncx>\n'
        ) % (book_uid, html.escape(title), "\n".join(ncx_points))
        zf.writestr("OEBPS/toc.ncx", toc_ncx, compress_type=zipfile.ZIP_DEFLATED)

        # 7. content.opf
        cover_meta = '    <meta name="cover" content="cover-image"/>\n' if has_cover else ""
        opf = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid">\n'
            '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
            '    <dc:identifier id="bookid">%s</dc:identifier>\n'
            '    <dc:title>%s</dc:title>\n'
            '    <dc:creator>%s</dc:creator>\n'
            '    <dc:language>%s</dc:language>\n'
            '    <meta property="dcterms:modified">%s</meta>\n'
            '%s'
            '  </metadata>\n'
            '  <manifest>\n    %s\n  </manifest>\n'
            '  <spine toc="ncx">\n    %s\n  </spine>\n'
            '</package>\n'
        ) % (
            book_uid,
            html.escape(title),
            html.escape(author),
            lang,
            modified,
            cover_meta,
            "\n    ".join(manifest_items),
            "\n    ".join(spine_items),
        )
        zf.writestr("OEBPS/content.opf", opf, compress_type=zipfile.ZIP_DEFLATED)

    suffix = "_雙語.epub" if mode == "bilingual" else "_譯文.epub"
    filename = _safe_filename(title, suffix)
    return filename, buf.getvalue()
