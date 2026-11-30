"""純標準函式庫圖文 EPUB 3 與文字匯出器（零外部依賴）。"""
import html
import io
import mimetypes
import re
import time
import uuid
import zipfile
from pathlib import Path

from . import workspace


def safe_export_name(name, default="story"):
    s = re.sub(r'[\\/:*?"<>|\r\n]+', "_", str(name or "").strip()).strip(" .")
    return s[:80] or default


def _md_to_xhtml_paragraphs(md_text):
    lines = str(md_text or "").replace("\r\n", "\n").split("\n")
    out = []
    for raw in lines:
        s = raw.strip()
        if not s:
            continue
        if s.startswith("### "):
            out.append("<h3>%s</h3>" % html.escape(s[4:].strip()))
        elif s.startswith("## "):
            out.append("<h2>%s</h2>" % html.escape(s[3:].strip()))
        elif s.startswith("# "):
            out.append("<h1>%s</h1>" % html.escape(s[2:].strip()))
        elif s in ("---", "***", "___"):
            out.append("<hr/>")
        else:
            out.append("<p>%s</p>" % html.escape(s))
    return "\n".join(out)


def export_epub(workspace_root, pid, *, with_images=True):
    """將看圖說故事專案匯出為標準 EPUB 3（可選擇將組圖嵌入為插畫）。"""
    proj = workspace.load_project(workspace_root, pid)
    title = str(proj.get("title") or "未命名看圖故事").strip()
    draft = str(proj.get("story_draft") or "").strip()
    if not draft:
        raise ValueError("此專案尚未生成任何故事內容")

    lang = str((proj.get("options") or {}).get("lang") or "zh-TW")
    book_uuid = "urn:uuid:%s" % uuid.uuid4()
    modified = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    img_items = []
    if with_images:
        for idx, img in enumerate(proj.get("images") or [], start=1):
            try:
                p = workspace.get_image_path(workspace_root, pid, img["id"])
            except FileNotFoundError:
                continue
            ext = p.suffix.lower() or ".png"
            mime = mimetypes.guess_type(str(p))[0] or ("image/jpeg" if ext in (".jpg", ".jpeg") else "image/png")
            href = "images/img_%02d%s" % (idx, ext)
            img_items.append({
                "id": "img%02d" % idx,
                "href": href,
                "mime": mime,
                "data": p.read_bytes(),
                "caption": str(img.get("note") or ("畫面 %d" % idx)),
            })

    gallery_html = ""
    if img_items:
        figs = []
        for it in img_items:
            figs.append(
                '<figure class="pw-fig"><img src="%s" alt="%s"/><figcaption>%s</figcaption></figure>'
                % (html.escape(it["href"]), html.escape(it["caption"]), html.escape(it["caption"]))
            )
        gallery_html = '<section class="pw-gallery">%s</section>' % "\n".join(figs)

    story_html = _md_to_xhtml_paragraphs(draft)
    chap_xhtml = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<!DOCTYPE html>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="%s">\n'
        '<head><meta charset="utf-8"/><title>%s</title>'
        '<link rel="stylesheet" type="text/css" href="style.css"/></head>\n'
        '<body>\n%s\n<article class="pw-story">\n%s\n</article>\n</body>\n</html>\n'
        % (html.escape(lang), html.escape(title), gallery_html, story_html)
    )

    nav_xhtml = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<!DOCTYPE html>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="%s">\n'
        '<head><meta charset="utf-8"/><title>目錄</title></head>\n'
        '<body><nav epub:type="toc"><h1>目錄</h1><ol><li><a href="story.xhtml">%s</a></li></ol></nav></body>\n'
        '</html>\n'
        % (html.escape(lang), html.escape(title))
    )

    css = (
        "body { font-family: serif; line-height: 1.85; margin: 1.2em; }\n"
        "h1, h2, h3 { line-height: 1.4; margin-top: 1.2em; }\n"
        "p { text-indent: 2em; margin: 0.6em 0; }\n"
        ".pw-fig { text-align: center; margin: 1em 0; page-break-inside: avoid; }\n"
        ".pw-fig img { max-width: 100%; height: auto; }\n"
        ".pw-fig figcaption { font-size: 0.85em; color: #666; margin-top: 0.3em; }\n"
    )

    manifest_rows = [
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '<item id="css" href="style.css" media-type="text/css"/>',
        '<item id="story" href="story.xhtml" media-type="application/xhtml+xml"/>',
    ]
    for idx, it in enumerate(img_items):
        prop = ' properties="cover-image"' if idx == 0 else ""
        manifest_rows.append(
            '<item id="%s" href="%s" media-type="%s"%s/>'
            % (it["id"], html.escape(it["href"]), html.escape(it["mime"]), prop)
        )

    opf = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid">\n'
        '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        '    <dc:identifier id="bookid">%s</dc:identifier>\n'
        '    <dc:title>%s</dc:title>\n'
        '    <dc:language>%s</dc:language>\n'
        '    <meta property="dcterms:modified">%s</meta>\n'
        '  </metadata>\n'
        '  <manifest>\n    %s\n  </manifest>\n'
        '  <spine>\n    <itemref idref="story"/>\n  </spine>\n'
        '</package>\n'
        % (book_uuid, html.escape(title), html.escape(lang), modified, "\n    ".join(manifest_rows))
    )

    container_xml = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
        '  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>\n'
        '</container>\n'
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", container_xml, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/content.opf", opf, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/nav.xhtml", nav_xhtml, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/style.css", css, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/story.xhtml", chap_xhtml, compress_type=zipfile.ZIP_DEFLATED)
        for it in img_items:
            zf.writestr("OEBPS/" + it["href"], it["data"], compress_type=zipfile.ZIP_STORED)

    fname = safe_export_name(title) + ".epub"
    return fname, buf.getvalue()
