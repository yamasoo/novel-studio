# -*- coding: utf-8 -*-
"""場景沙盒與 picwrite 產出工具整合模組。

重用：
- picwrite.export.safe_export_name / _md_to_xhtml_paragraphs（EPUB 3 匯出）
- picwrite.meta_parser.clean_prompt_for_story（提示詞清理與去重）
"""
import html
import io
import json
import re
import time
import uuid
import zipfile

from picwrite import export as pw_export, meta_parser as pw_meta

from . import simulator, workspace


def _extract_json_block(raw: str) -> dict:
    txt = str(raw or "").strip()
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", txt, re.IGNORECASE)
    if m:
        txt = m.group(1).strip()
    try:
        data = json.loads(txt)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        m2 = re.search(r"\{[\s\S]*\}", txt)
        if m2:
            try:
                data = json.loads(m2.group(0))
                return data if isinstance(data, dict) else {}
            except json.JSONDecodeError:
                pass
    return {}


def _run_story_text(run: dict, *, only_assistant: bool = True) -> str:
    turns = run.get("turns") or []
    parts = []
    for t in turns:
        role = str(t.get("role") or "")
        if only_assistant and role != "assistant":
            continue
        content = str(t.get("content") or "").strip()
        if content:
            parts.append(content)
    if not parts and only_assistant:
        for t in turns:
            content = str(t.get("content") or "").strip()
            if content:
                parts.append(content)
    return "\n\n".join(parts).strip()


def generate_pixiv_meta(
    library_dir: str,
    world_id: str,
    run_id: str,
    *,
    providers_list: list[dict] | None = None,
    get_api_key=None,
    provider_id: str = "",
    home: str = "",
    llm_caller=None,
) -> dict:
    """根據沙盒推演內容產生 Pixiv 發文欄位（標題、簡介、日文標籤、封面 Danbooru 標籤）。"""
    world = workspace.load_world(library_dir, world_id)
    run = workspace.load_run(library_dir, world_id, run_id)
    story = _run_story_text(run, only_assistant=True)
    if not story:
        raise workspace.SandboxError("此場次尚無可分析的推演內容。")

    excerpt = story[:6000]
    messages = [
        {
            "role": "system",
            "content": (
                "你是擅長 Pixiv 小說發表與 AI 插畫封面規劃的編輯助手。"
                "請根據提供的故事內容，嚴格只回傳合法 JSON 物件，欄位如下：\n"
                '{"title":"繁體中文吸引人標題","caption":"2-4句作品簡介（繁體中文）",'
                '"jp_tags":["日文標籤1","日文標籤2"],'
                '"cover_danbooru_tags":["english_danbooru_tag_1","english_danbooru_tag_2"]}\n'
                "jp_tags 請提供 8-12 個精準的日文標籤；cover_danbooru_tags 請提供 30-40 個適合封面圖的英文 Danbooru 視覺標籤。"
            ),
        },
        {
            "role": "user",
            "content": "世界：%s\n場次：%s\n\n故事內容：\n%s" % (
                (world.get("meta") or {}).get("title") or world_id,
                run.get("title") or run_id,
                excerpt,
            ),
        },
    ]

    if callable(llm_caller):
        raw = llm_caller(messages, None)
    else:
        prov = simulator._resolve_provider(providers_list or [], provider_id)
        api_key = get_api_key(prov) if callable(get_api_key) else ""
        raw = simulator._call_llm(prov, messages, api_key, temperature=0.4, max_tokens=1600, stage="structured", home=home)

    data = _extract_json_block(raw)
    title = str(data.get("title") or run.get("title") or "未命名沙盒作品").strip()
    caption = str(data.get("caption") or "").strip()
    jp_tags = [str(x).strip() for x in (data.get("jp_tags") or []) if str(x).strip()]
    raw_booru = data.get("cover_danbooru_tags") or []
    if isinstance(raw_booru, list):
        booru_joined = ", ".join(str(x).strip() for x in raw_booru if str(x).strip())
    else:
        booru_joined = str(raw_booru or "")
    cleaned = pw_meta.clean_prompt_for_story(booru_joined)
    cover_tags = [t.strip() for t in cleaned.split(",") if t.strip()]

    return {
        "title": title,
        "caption": caption,
        "jp_tags": jp_tags,
        "cover_danbooru_tags": cover_tags,
        "cover_prompt": ", ".join(cover_tags),
    }


def export_run_epub(library_dir: str, world_id: str, run_id: str) -> tuple[str, bytes]:
    """重用 picwrite.export 工具將沙盒場次匯出為標準 EPUB 3 電子書。"""
    world = workspace.load_world(library_dir, world_id)
    run = workspace.load_run(library_dir, world_id, run_id)
    story = _run_story_text(run, only_assistant=True)
    if not story:
        raise workspace.SandboxError("此場次尚無可匯出的推演內容。")

    title = str(run.get("title") or "未命名沙盒場次").strip()
    world_title = str((world.get("meta") or {}).get("title") or world_id)
    book_uuid = "urn:uuid:%s" % uuid.uuid4()
    modified = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    story_html = pw_export._md_to_xhtml_paragraphs(story)
    chap_xhtml = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<!DOCTYPE html>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="zh-TW">\n'
        '<head><meta charset="utf-8"/><title>%s</title>'
        '<link rel="stylesheet" type="text/css" href="style.css"/></head>\n'
        '<body>\n<article class="pw-story">\n<h1>%s</h1>\n<p class="sb-meta">%s</p>\n%s\n</article>\n</body>\n</html>\n'
        % (html.escape(title), html.escape(title), html.escape("場景沙盒｜" + world_title), story_html)
    )
    nav_xhtml = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<!DOCTYPE html>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="zh-TW">\n'
        '<head><meta charset="utf-8"/><title>目錄</title></head>\n'
        '<body><nav epub:type="toc"><h1>目錄</h1><ol><li><a href="story.xhtml">%s</a></li></ol></nav></body>\n'
        '</html>\n'
        % html.escape(title)
    )
    css = (
        "body { font-family: serif; line-height: 1.85; margin: 1.2em; }\n"
        "h1, h2, h3 { line-height: 1.4; margin-top: 1.2em; }\n"
        "p { text-indent: 2em; margin: 0.6em 0; }\n"
        ".sb-meta { text-indent: 0; color: #666; font-size: 0.9em; }\n"
    )
    opf = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid">\n'
        '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        '    <dc:identifier id="bookid">%s</dc:identifier>\n'
        '    <dc:title>%s</dc:title>\n'
        '    <dc:language>zh-TW</dc:language>\n'
        '    <meta property="dcterms:modified">%s</meta>\n'
        '  </metadata>\n'
        '  <manifest>\n'
        '    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>\n'
        '    <item id="css" href="style.css" media-type="text/css"/>\n'
        '    <item id="story" href="story.xhtml" media-type="application/xhtml+xml"/>\n'
        '  </manifest>\n'
        '  <spine><itemref idref="story"/></spine>\n'
        '</package>\n'
        % (book_uuid, html.escape(title), modified)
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

    return pw_export.safe_export_name(title, "sandbox-run") + ".epub", buf.getvalue()
