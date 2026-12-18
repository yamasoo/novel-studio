# -*- coding: utf-8 -*-
"""宣傳頁的資料與提案簡報。

- source()：從故事核心、角色、大綱、正文整理出圖卡與簡報要用的文字。只讀檔，不呼叫 AI。
- quotes()：列出一章正文裡適合做金句卡的句子（照出現順序，不評分）。
- build_deck()：把勾選的投影片寫成一個 HTML 檔（圖片內嵌，離線可開、可列印成 PDF），放在書的 export/。
圖卡本身在瀏覽器畫（static/page_promo.js），這裡只提供文字、圖片位置與配色。

會劇透的內容（結局、衝突根源、卷末變化）預設不放，要 spoilers=True 才帶。
"""
import base64
import datetime
import html
import json
import os
import re

from . import export, fmkeys, illust, lang as lang_mod, layout, project, sections

ENTRY_LIMIT = 6          # 角色、世界觀各放幾個
SAMPLE_CHARS = 170       # 試讀頁的字數上限
QUOTE_MIN, QUOTE_MAX, QUOTE_LIMIT = 8, 70, 120
SLIDE_LIMIT, TEXT_LIMIT = 30, 4000

# 圖卡與簡報共用的配色：bg 底、ink 字、sub 次要字、spine 書背、on 書背上的字、accent 重點
THEMES = {
    "vermilion": {"label": "朱印", "bg": "#f4f1ea", "ink": "#26211d", "sub": "#73695f", "spine": "#9c2f24", "on": "#fbf3ea", "accent": "#9c2f24"},
    "ink": {"label": "夜墨", "bg": "#171a20", "ink": "#e9e6df", "sub": "#9aa0aa", "spine": "#0d0f13", "on": "#d8b978", "accent": "#d8b978"},
    "celadon": {"label": "青瓷", "bg": "#e6ece6", "ink": "#1e2b27", "sub": "#5b6d66", "spine": "#2f5d52", "on": "#eef4ee", "accent": "#2f5d52"},
    "indigo": {"label": "藍染", "bg": "#eceff4", "ink": "#1d2536", "sub": "#5f6a80", "spine": "#26407a", "on": "#f0f3fa", "accent": "#b4552d"},
}
DEFAULT_THEME = "vermilion"

# 簡報裡程式自己加的字，依書的語言
STR = {
    "zh-TW": {"cast": "主要角色", "structure": "分卷", "sample": "試讀", "status": "目前進度", "contact": "聯絡方式",
              "written": "已完成", "chapters": "%d 章", "length": "字數", "chars": "%s 字", "sep": "："},
    "en": {"cast": "Characters", "structure": "Structure", "sample": "Sample", "status": "Progress", "contact": "Contact",
           "written": "Written", "chapters": "%d chapters", "length": "Length", "chars": "%s words", "sep": ": "},
    "ja": {"cast": "主な登場人物", "structure": "巻構成", "sample": "試し読み", "status": "進行状況", "contact": "連絡先",
           "written": "執筆済み", "chapters": "%d 章", "length": "文字数", "chars": "%s 字", "sep": "："},
}
_FIELD = re.compile(r"^([^：:]{1,24}|[ -9;-~]{1,40})[：:]\s*(.+)$")      # 「名稱：內容」；英文的名稱可以長一點
_ROLE_ORDER = ("protagonist", "main-supporting", "antagonist", "supporting")


class PromoError(project.ProjectError):
    pass


# ---------------------------------------------------------------------------
# 讀設定
# ---------------------------------------------------------------------------
def _read(book_dir, rel):
    p = layout.path(book_dir, rel)
    if not os.path.isfile(p):
        return {}, ""
    fm, body = project.split_frontmatter(project.read_text(p))
    return fm or {}, re.sub(r"<!--.*?-->", "", body.replace("\r\n", "\n"), flags=re.S)


def _lines(text):
    """一段設定 → 乾淨的文字行；空欄位（只有「想要：」）與表格拿掉。"""
    out = []
    for ln in (text or "").split("\n"):
        s = re.sub(r"^\s*(?:[-*+]|\d+[.)、])\s+", "", ln).strip()
        s = export._inline_plain(s).strip()
        if not s or s.startswith(("|", "#")) or re.search(r"^[^：:]{1,24}[：:]\s*$", s) or s in sections.NONE.values():
            continue
        out.append(s)
    return out


def _field_key(doc, line):
    """「主要對手：沈仲廉」→ 該欄位的繁中標準名稱；不是範本欄位回 None。"""
    m = _FIELD.match(line)
    return sections._field_label(doc, m.group(1).strip(), "zh-TW") if m else None


def _tidy(line, sep):
    """欄位名稱後面的補充說明拿掉：「想要什麼（外在目標）：…」→「想要什麼：…」。"""
    m = _FIELD.match(line)
    if not m:
        return line
    lab = re.sub(r"\s*[（(][^（）()]*[）)]\s*$", "", m.group(1)).strip() or m.group(1).strip()
    return lab + sep + m.group(2).strip()


def _entries(book_dir, rel_dir, doc):
    """[{name, line, role, target}]；沒寫「一句話」的不放。target 是插圖位置，有主圖才給。"""
    out = []
    for rel in export._md_files(book_dir, rel_dir):
        fm, body = _read(book_dir, rel)
        line = " ".join(_lines(sections.find(body, doc, "one_line")))
        if not line:
            continue
        target = "entity:" + rel
        out.append({"name": str(fm.get("name") or os.path.splitext(os.path.basename(rel))[0]), "line": line,
                    "role": str(fmkeys.value_en("role", fm.get("role")) or ""),
                    "target": target if illust.main_image(book_dir, target) else ""})
    if doc == "character":
        out.sort(key=lambda e: _ROLE_ORDER.index(e["role"]) if e["role"] in _ROLE_ORDER else len(_ROLE_ORDER))
    return out


def _volumes(book_dir, sep, spoilers, join="；"):
    _, body = _read(book_dir, layout.BOOK_OUTLINE)
    keep = {"本卷目標"} | ({"卷末變化", "卷末大高潮"} if spoilers else set())  # literal-ok: sections.FIELDS 的標準欄位名
    out = []
    for m in re.finditer(r"(?ms)^###[ \t]+(.+?)[ \t]*$\n?(.*?)(?=^#{1,3}[ \t]|\Z)", sections.find(body, "book-outline", "volumes")):
        got = [_FIELD.match(x).group(2).strip() for x in _lines(m.group(2)) if _field_key("book-outline", x) in keep]
        head = re.sub(r"[：:]\s*", " ", m.group(1).strip(), count=1)
        out.append(head + (sep + join.join(got) if got else ""))
    return out


def _chapters(book_dir):
    return [r for r in project.scan_chapters(book_dir) if r["text_file"]]


def _paras(book_dir, row):
    return export._split_chapter(project.read_text(os.path.join(book_dir, row["text_file"])), row["no"])[2]


def _sample(paras, unit_words):
    out, n = [], 0
    for p in paras:
        size = len(p.split()) * 5 if unit_words else len(p)
        if out and n + size > SAMPLE_CHARS * (2 if unit_words else 1):
            break
        out.append(p)
        n += size
    return out


def default_slides(book_dir, spoilers=False):
    """照設定帶出的投影片。每張 {id, title, text, spoiler}；沒有內容的不出現。"""
    lang = lang_mod.book_lang(book_dir)
    S = STR.get(lang, STR["zh-TW"])
    sep = S["sep"]
    _, core = _read(book_dir, layout.STORY_CORE)

    def sec(sid):
        return [_tidy(x, sep) for x in _lines(sections.find(core, "story-core", sid))]

    def name_of(sid):
        return re.sub(r"\s*[（(].*$", "", sections.label("story-core", sid, lang))

    conflict = [_tidy(x, sep) for x in _lines(sections.find(core, "story-core", "core_conflict"))
                if spoilers or _field_key("story-core", x) != "衝突根源"]  # literal-ok: sections.FIELDS 的標準欄位名
    cast = [e["name"] + sep + e["line"] for e in _entries(book_dir, layout.CHARACTERS, "character")[:ENTRY_LIMIT]]
    world = [e["name"] + sep + e["line"] for e in _entries(book_dir, layout.WORLD, "world")[:ENTRY_LIMIT]]
    rows = _chapters(book_dir)
    chars = sum(r["chars"] or 0 for r in rows)
    slides = [
        ("cover", "", sec("hook")),
        ("genre", name_of("genre"), sec("genre")),
        ("selling", name_of("selling_points"), sec("selling_points")),
        ("protagonist", name_of("protagonist"), sec("protagonist")),
        ("cast", S["cast"], cast),
        ("world", name_of("world"), world or sec("world")),
        ("engine", name_of("story_engine"), sec("story_engine")),
        ("conflict", name_of("core_conflict"), conflict),
        ("structure", S["structure"], _volumes(book_dir, sep, spoilers, "; " if lang == "en" else "；")),
        ("ending", name_of("endgame"), sec("endgame") if spoilers else []),
        ("sample", S["sample"], _sample(_paras(book_dir, rows[0]), lang == "en") if rows else []),
        ("status", S["status"], [S["written"] + sep + S["chapters"] % len(rows),
                                 S["length"] + sep + S["chars"] % format(chars, ",")] if rows else []),
    ]
    return [{"id": i, "title": t, "text": "\n".join(x)} for i, t, x in slides if x or i == "cover"]


def _saved(book_dir):
    try:
        with open(layout.path(book_dir, layout.STUDIO_PROMO), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def source(book_dir, spoilers=False):
    _, core = _read(book_dir, layout.STORY_CORE)
    rows = _chapters(book_dir)
    cover = illust.main_image(book_dir, "cover")
    images = [{"target": "cover", "label": "封面"}] if cover else []
    cast = _entries(book_dir, layout.CHARACTERS, "character")
    images += [{"target": e["target"], "label": e["name"]} for e in cast if e["target"]]
    images += [{"target": "chapter:%d" % r["no"], "label": export.chapter_heading(r["no"], r["title"], "", "auto", lang_mod.book_lang(book_dir))}
               for r in rows if illust.main_image(book_dir, "chapter:%d" % r["no"])]
    for im in images:
        im["path"] = os.path.relpath(illust.main_image(book_dir, im["target"]), book_dir).replace(os.sep, "/")
    lang = lang_mod.book_lang(book_dir)
    return {"title": export.book_title(book_dir), "author": export.load_prefs(book_dir).get("author") or "", "lang": lang,
            "hook": " ".join(_lines(sections.find(core, "story-core", "hook"))),
            "selling": _lines(sections.find(core, "story-core", "selling_points")),
            "characters": [{"name": e["name"], "line": e["line"], "target": e["target"]} for e in cast],
            "chapters": [{"no": r["no"], "title": r["title"],
                          "label": export.chapter_heading(r["no"], r["title"], "", "auto", lang)} for r in rows],
            "images": images, "themes": THEMES, "slides": default_slides(book_dir, spoilers), "saved": _saved(book_dir)}


_SENT = re.compile(r"[^。！？!?…]+(?:[。！？!?…]+[」』”\"’）)]*|$)")
_SENT_EN = re.compile(r".+?(?:[.!?…]+[”\"’)]*(?=\s|$)|$)")


def quotes(book_dir, no):
    """一章正文裡可以單獨拿出來用的句子。對白保留引號，整段對白不拆。"""
    row = next((r for r in _chapters(book_dir) if r["no"] == int(no)), None)
    if not row:
        raise PromoError("第%d章還沒有正文" % int(no))
    en = lang_mod.book_lang(book_dir) == "en"
    lo, hi = (25, 200) if en else (QUOTE_MIN, QUOTE_MAX)
    out, seen = [], set()
    for p in _paras(book_dir, row):
        whole = re.match(r"^[「『“\"].*[」』”\"]$", p)
        parts = [p] if whole else (_SENT_EN if en else _SENT).findall(p)
        for s in parts:
            s = export._inline_plain(s).strip()
            # 拆在引號中間的半句不要
            if sum(s.count(a) - s.count(b) for a, b in ("「」", "『』", "“”")) or (en and s.count('"') % 2):
                continue
            if lo <= len(s) <= hi and s not in seen:
                seen.add(s)
                out.append(s)
    return out[:QUOTE_LIMIT]


# ---------------------------------------------------------------------------
# 簡報
# ---------------------------------------------------------------------------
def _data_url(path):
    data, _, mt = export._prepare_epub_image(path, compress=True, max_side=1280)
    return "data:%s;base64,%s" % (mt, base64.b64encode(data).decode("ascii"))


def _body_html(text, pics=None, lead=False):
    rows = []
    for ln in [x.strip() for x in text.split("\n") if x.strip()]:
        m = None if lead else _FIELD.match(ln)
        if m:
            pic = (pics or {}).get(m.group(1).strip())
            rows.append('<div class="row%s">%s<dt>%s</dt><dd>%s</dd></div>' % (
                " pic" if pics else "", ('<img src="%s" alt="">' % pic if pic else '<span class="no"></span>') if pics else "", html.escape(m.group(1).strip()), html.escape(m.group(2).strip())))
        else:
            rows.append('<p>%s</p>' % html.escape(ln))
    return "".join(rows)


CSS = """*{box-sizing:border-box;margin:0}
html,body{height:100%%;background:%(spine)s;color:%(ink)s;overflow:hidden}
body{font-family:"Noto Sans TC","Microsoft JhengHei","PingFang TC","Yu Gothic",system-ui,sans-serif}
#stage{position:absolute;left:50%%;top:50%%;width:1280px;height:720px;transform-origin:0 0}
.s{position:absolute;inset:0;display:none;background:%(bg)s;grid-template-columns:84px 300px 1fr;overflow:hidden}
.s.on{display:grid}
.spine{background:%(spine)s;color:%(on)s;writing-mode:vertical-rl;display:flex;justify-content:space-between;align-items:center;padding:44px 0;font:500 20px/1 "Noto Serif TC","Source Han Serif TC","PMingLiU","Yu Mincho",Georgia,serif;letter-spacing:.14em}
.spine i{font-style:normal;writing-mode:horizontal-tb;letter-spacing:0;font-size:17px}
h1,h2,blockquote,.lead{font-family:"Noto Serif TC","Source Han Serif TC","PMingLiU","Yu Mincho",Georgia,serif}
h2{font-size:40px;line-height:1.35;font-weight:600;padding:72px 24px 0 52px;color:%(accent)s}
.b{padding:78px 76px 60px 28px;height:720px;overflow:hidden;font-size:var(--fs,28px);line-height:1.65}
.b p{margin-bottom:.75em}
.row{display:grid;grid-template-columns:9.4em 1fr;column-gap:1.1em;margin-bottom:.8em;align-items:baseline}
.row.pic{grid-template-columns:3.4em 4.9em 1fr;align-items:center}
.prose{font-family:"Noto Serif TC","Source Han Serif TC","PMingLiU","Yu Mincho",Georgia,serif}
h1,h2,.lead p,.prose p,dd{text-wrap:pretty}h2{text-wrap:balance}
.row img,.row .no{width:3.4em;height:3.4em;object-fit:cover;object-position:50%% 15%%}
dt{color:%(sub)s}dd{margin:0}
.cover{grid-template-columns:84px 1fr}
.cover .c{position:relative;display:flex;flex-direction:row-reverse;justify-content:space-between;height:720px}
.cover .t{writing-mode:vertical-rl;padding:72px 84px 72px 40px;max-height:720px}
.cover h1{font-size:var(--ts,104px);line-height:1.15;font-weight:600;letter-spacing:.06em}
.cover .l{align-self:flex-end;padding:0 40px 72px 76px;max-width:640px}
.cover .lead{font-size:var(--fs,30px);line-height:1.75}
.cover .by{margin-top:28px;color:%(sub)s;font-size:22px}
.cover .art{position:absolute;inset:0 auto 0 0;width:500px;height:720px;object-fit:cover}
.cover.art-on .l{padding-left:548px;max-width:none;flex:1}
.en .cover .c{flex-direction:column;justify-content:flex-end}
.en .cover .t{writing-mode:horizontal-tb;padding:72px 84px 28px 76px}
.en .cover .l{align-self:flex-start}
.en .cover.art-on .t{padding-left:548px}
.en .cover h1{letter-spacing:-.01em}
.sample .b{font-family:"Noto Serif TC","Source Han Serif TC","PMingLiU","Yu Mincho",Georgia,serif;line-height:1.95}
@media print{@page{size:1280px 720px;margin:0}html,body{height:auto;overflow:visible;background:none}
#stage{position:static;transform:none!important;height:auto}
.s{position:relative;display:grid;width:1280px;height:720px;break-after:page;-webkit-print-color-adjust:exact;print-color-adjust:exact}
.s:last-child{break-after:auto}}"""

JS = """(function(){var S=[].slice.call(document.querySelectorAll('.s')),st=document.getElementById('stage'),i=0;
function fit(s){s.style.display='grid';var b=s.querySelector('.b'),n=b&&b.querySelector('.row')?31:41;if(b)do s.style.setProperty('--fs',(--n)+'px');while(b.scrollHeight>b.clientHeight&&n>13);
var t=s.querySelector('.t'),h=s.querySelector('h1'),z=104;if(t)while((t.scrollHeight>720||t.offsetWidth>460&&!document.body.className||t.parentNode.scrollHeight>720)&&z>34)s.style.setProperty('--ts',(z-=4)+'px');
var l=s.querySelector('.lead'),k=30;if(l)while(l.parentNode.offsetHeight>600&&k>14)s.style.setProperty('--fs',(--k)+'px');s.style.display=''}
function show(n){i=Math.max(0,Math.min(S.length-1,n));S.forEach(function(s,k){s.classList.toggle('on',k===i)});try{history.replaceState(null,'','#'+(i+1))}catch(e){}}
function size(){var k=Math.min(innerWidth/1280,innerHeight/720);st.style.transform='scale('+k+') translate(-50%,-50%)'}
S.forEach(fit);size();show((parseInt(location.hash.slice(1),10)||1)-1);addEventListener('resize',size);
addEventListener('keydown',function(e){var k=e.key;if(k==='ArrowRight'||k==='ArrowDown'||k==='PageDown'||k===' '||k==='Enter'){show(i+1);e.preventDefault()}
else if(k==='ArrowLeft'||k==='ArrowUp'||k==='PageUp'||k==='Backspace'){show(i-1);e.preventDefault()}else if(k==='Home')show(0);else if(k==='End')show(S.length-1);
else if(k==='f'&&document.documentElement.requestFullscreen)document.documentElement.requestFullscreen().catch(function(){})});
addEventListener('click',function(e){if(String(getSelection()))return;show(e.clientX<innerWidth*.3?i-1:i+1)});
var x=null;addEventListener('touchstart',function(e){x=e.touches[0].clientX});addEventListener('touchend',function(e){if(x===null)return;var d=e.changedTouches[0].clientX-x;x=null;if(Math.abs(d)>50)show(d<0?i+1:i-1)})})();"""


def render_deck(title, author, slides, theme, lang, cover="", pics=None):
    """slides：[{id,title,text}] → 完整 HTML。所有文字都轉義。"""
    t = THEMES.get(theme) or THEMES[DEFAULT_THEME]
    out = []
    for n, s in enumerate(slides, 1):
        spine = '<div class="spine"><span>%s</span><i>%d</i></div>' % (html.escape(title), n)
        text = s["text"]
        if s["id"] == "cover":
            art = '<img class="art" src="%s" alt="">' % cover if cover else ""
            out.append('<section class="s cover%s">%s<div class="c">%s<div class="t"><h1>%s</h1></div><div class="l"><div class="lead">%s</div>%s</div></div></section>' % (
                " art-on" if cover else "", spine, art, html.escape(title), _body_html(text, lead=True),
                '<div class="by">%s</div>' % html.escape(author) if author else ""))
        else:
            out.append('<section class="s %s">%s<h2>%s</h2><div class="b%s">%s</div></section>' % (
                "sample" if s["id"] == "sample" else "", spine, html.escape(s["title"]),
                "" if any(_FIELD.match(x.strip()) for x in text.split("\n")) else " prose",
                _body_html(text, pics if s["id"] == "cast" else None, lead=s["id"] == "sample")))
    return ('<!DOCTYPE html>\n<html lang="%s"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">\n'
            '<title>%s</title><style>%s</style></head>\n<body%s><div id="stage">%s</div><script>%s</script></body></html>\n') % (
        lang, html.escape(title), CSS % t, ' class="en"' if lang == "en" else "", "\n".join(out), JS)


def _clean_slides(raw):
    out = []
    for s in raw if isinstance(raw, list) else []:
        if not isinstance(s, dict):
            continue
        sid = re.sub(r"[^a-z0-9_-]", "", str(s.get("id") or "").lower())[:24] or "extra"
        out.append({"id": sid, "title": str(s.get("title") or "").strip()[:60], "text": str(s.get("text") or "").strip()[:TEXT_LIMIT],
                    "on": s.get("on") is not False})
    return out[:SLIDE_LIMIT]


def build_deck(book_dir, opts):
    opts = opts if isinstance(opts, dict) else {}
    slides = _clean_slides(opts.get("slides"))
    used = [s for s in slides if s["on"] and (s["text"] or s["id"] == "cover")]
    if not used:
        raise PromoError("請至少勾選一張有內容的投影片")
    lang = lang_mod.book_lang(book_dir)
    title = str(opts.get("title") or "").strip() or export.book_title(book_dir)
    author = str(opts.get("author") or "").strip()
    theme = opts.get("theme") if opts.get("theme") in THEMES else DEFAULT_THEME
    with_images = opts.get("images") is not False
    cover, pics = "", {}
    if with_images:
        main = illust.main_image(book_dir, "cover")
        cover = _data_url(main) if main else ""
        if any(s["id"] == "cast" for s in used):
            for e in _entries(book_dir, layout.CHARACTERS, "character"):
                if e["target"]:
                    pics[e["name"]] = _data_url(illust.main_image(book_dir, e["target"]))
    page = render_deck(title, author, used, theme, lang, cover, pics)
    out_dir = layout.path(book_dir, layout.EXPORT)
    os.makedirs(out_dir, exist_ok=True)
    stem = "%s_pitch_%s" % (export._safe_name(title), datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    name, n = stem + ".html", 2
    while os.path.exists(os.path.join(out_dir, name)):
        name, n = "%s-%d.html" % (stem, n), n + 1
    path = os.path.join(out_dir, name)
    project.write_atomic(path, page)
    os.makedirs(layout.path(book_dir, layout.STUDIO), exist_ok=True)
    project.write_atomic(layout.path(book_dir, layout.STUDIO_PROMO), json.dumps(
        {"title": title, "author": author, "theme": theme, "images": with_images, "spoilers": bool(opts.get("spoilers")), "slides": slides},
        ensure_ascii=False, indent=1) + "\n")
    return {"file": name, "path": layout.EXPORT + "/" + name, "size": os.path.getsize(path), "slides": len(used)}
