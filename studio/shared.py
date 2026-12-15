# -*- coding: utf-8 -*-
"""
共用庫：放在書庫資料夾的 _shared/ 底下，所有書都能用，不在工作台程式資料夾裡（不會進 git）。

_shared/
├── styles/<名稱>.md      可重複使用的文風（套用時複製到書的 bible/style.md）
├── structures/<名稱>.md  章節結構（套用時複製到書的 bible/structure/）
└── author-prefs.md       跨書的長期偏好、常犯的毛病、禁用詞（直接生效，不複製）

文風分析、結構套用、禁用詞比對都在本機完成，不呼叫 AI。
"""
import os
import re
import shutil
import time
from collections import Counter

from . import lang as lang_mod, project
from . import fmkeys, layout, sections
from . import tables

SHARED = layout.SHARED
HERE = os.path.dirname(os.path.abspath(__file__))
PRESET_DIR = os.path.join(HERE, "presets", "structures")    # repo 內建的預設結構：檔名是英文 ID，顯示名稱在 frontmatter 的 name
STYLE_TEMPLATE = os.path.join(os.path.dirname(HERE), "plugin", "skills", *layout.parts(layout.TEMPLATES_IN_SKILLS), layout.TPL_STYLE)
METRICS_HEAD = "## 文字指標（程式統計）"
METRICS_RX = r"## " + sections.head_rx("style", "metrics")       # 三語都認
SAMPLE_RX = r"## " + sections.head_rx("style", "sample")

PREFS_TEMPLATE = """---
type: shared-author-prefs
---

# 共用作者偏好

> 所有書都會套用。寫作、改稿、審查時 AI 會讀這份檔案；「禁用詞」一節由程式在「檢查用語與 AI 味」時逐字比對，不用呼叫 AI。
> 某本書要例外，寫在那本書的 bible/author-prefs.md，以那本書為準。

## 長期偏好
<!-- 一條一行。例：對白後面少用「他說」「她說」，看得出是誰說的就省略 -->
-

## 常犯的毛病
<!-- 你知道自己（或 AI）常犯、希望寫作時避開、審查時特別抓出來的。例：同一段連續三句都用「她」開頭 -->
-

## 禁用詞
<!-- 一行一個，程式會逐字比對。「→」後面寫建議（選填）。用 /.../ 包起來代表正規表示式。
例：
- 不由得 → 直接寫動作
- 嘴角勾起一抹
- /眼[中底]閃過一[絲抹道]/ → 改成具體的表情或動作
-->
-
"""


class SharedError(project.ProjectError):
    pass


# ---------------------------------------------------------------------------
# 路徑
# ---------------------------------------------------------------------------
def shared_dir(library, create=False):
    if not library:
        raise SharedError("還沒有設定書庫資料夾")
    d = os.path.join(library, SHARED)
    if create:
        for sub in (layout.SHARED_STYLES, layout.SHARED_STRUCTURES):
            os.makedirs(os.path.join(d, sub), exist_ok=True)
        p = os.path.join(d, layout.SHARED_PREFS)
        if not os.path.isfile(p):
            with open(p, "w", encoding="utf-8", newline="\n") as f:
                f.write(PREFS_TEMPLATE)
    return d


def shared_of_book(book_dir):
    return os.path.join(os.path.dirname(os.path.normpath(book_dir)), SHARED)


def _name_ok(name):
    name = (name or "").strip()
    if not name or re.search(r'[\\/:*?"<>|]', name) or name.startswith("."):
        raise SharedError("名稱不能空白，也不能有 \\ / : * ? \" < > | 這些符號")
    return name


def safe_shared_path(library, rel):
    d = os.path.normpath(shared_dir(library))
    p = os.path.normpath(os.path.join(d, rel or ""))
    if not (p == d or p.startswith(d + os.sep)):
        raise SharedError("路徑不合法")
    return p


def _backup(book_dir, path, tag):
    if os.path.isfile(path):
        from . import tracking      # 只有備份上限要用；放在函式裡免得模組層互相 import
        bak = layout.path(book_dir, layout.STUDIO_BACKUP)
        os.makedirs(bak, exist_ok=True)
        name = "%s_%s.%d.md" % (tag, os.path.splitext(os.path.basename(path))[0], int(time.time()))
        shutil.copy2(path, os.path.join(bak, name))
        tracking.prune_backups(bak, name)


def set_fm(text, key, value):
    """在 frontmatter 設定（value=None 時刪除）一個鍵；沒有 frontmatter 就新增。只處理單行值。
    key 是英文鍵；檔案裡中文、英文寫法都會被換掉，新的一行由 fmkeys 決定寫法。"""
    key = fmkeys.en(key)
    line = None if value is None else "%s: %s" % (fmkeys.write_key(key), fmkeys.write_value(key, value))
    if text.startswith("---"):
        lines = text.split("\n")
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                fm = lines[1:i]
                pat = "|".join(re.escape(k) for k in fmkeys.file_keys(key))
                fm = [x for x in fm if not re.match(r"(?:%s)\s*:" % pat, x)]
                if line:
                    fm.append(line)
                return "\n".join(["---"] + fm + lines[i:])
    return ("---\n%s\n---\n\n" % line + text) if line else text


def clean_body(text):
    """去掉 frontmatter、HTML 註解、空的項目符號，判斷檔案是否還只是空範本。"""
    body = project.split_frontmatter(text or "")[1]
    body = re.sub(r"<!--.*?-->", "", body, flags=re.S)
    body = re.sub(r"(?m)^\s*-\s*$\n?", "", body)
    body = re.sub(r"(?m)^>.*$\n?", "", body)
    return body.strip()


def _meaningful(text):
    body = clean_body(text)
    return bool(re.sub(r"(?m)^#.*$", "", body).strip())


# ---------------------------------------------------------------------------
# 共用作者偏好（直接生效）
# ---------------------------------------------------------------------------
def prefs_for_context(book_dir):
    p = os.path.join(shared_of_book(book_dir), layout.SHARED_PREFS)
    if not os.path.isfile(p):
        return ""
    text = project.read_text(p)
    return clean_body(text) if _meaningful(text) else ""


# ---------------------------------------------------------------------------
# 文風庫
# ---------------------------------------------------------------------------
def list_styles(library):
    d = os.path.join(shared_dir(library), layout.SHARED_STYLES)
    out = []
    if os.path.isdir(d):
        for f in sorted(os.listdir(d)):
            if f.endswith(".md"):
                p = os.path.join(d, f)
                text = project.read_text(p)
                m = parse_metrics(text)
                core = _core_line(text)
                uz = lang_mod.unit_zh(text_lang(text))
                summ = core or ("平均句長 %s %s・對白 %s・段長 %s %s" % (m.get("平均句長"), uz, m.get("對白比例"), m.get("平均段長"), uz)
                                if m else _first_line(text))
                out.append({"name": f[:-3], "file": layout.SHARED_STYLES + "/" + f, "mtime": os.path.getmtime(p),
                            "summary": summ, "has_metrics": bool(m),
                            "sample": m.get("樣本字數") if m else None, "lang": text_lang(text)})
    return out


def text_lang(text):
    """共用文風、結構檔 frontmatter 的「語言」；舊檔沒標＝繁體中文。"""
    fm, _ = project.split_frontmatter(text or "")
    return lang_mod.normalize(fm.get("lang"))


def _core_line(text):
    """文風的「核心一句話」（沒有就回傳空字串）。"""
    raw = re.sub(r"<!--.*?-->", "", project.split_frontmatter(text or "")[1], flags=re.S)
    core = re.search(r"核心一句話[：:][ \t]*\**(.+?)\**[ \t]*$", raw, re.M)
    return core.group(1).strip()[:60] if core and core.group(1).strip() else ""


def _first_line(text):
    core = _core_line(text)
    if core:
        return core
    for ln in clean_body(text).split("\n"):
        s = ln.strip().lstrip("-").strip()
        if s and not s.startswith(("#", "|", "語言地區", "標點")) and "：" in s and not s.endswith("："):
            return s[:60]
    return ""


def create_style(library, name, source=None, sample_text=None, exclude=(), lang=None):
    """source: None（空白範本）或 ("book", 書目錄)。sample_text 有值時附上文字指標與範例段落。
    語言：從書複製就用那本書的語言；否則用 lang，再不然用目前任務的語言。寫進 frontmatter 的「語言」。"""
    name = _name_ok(name)
    d = os.path.join(shared_dir(library, create=True), layout.SHARED_STYLES)
    p = os.path.join(d, name + ".md")
    if os.path.exists(p):
        raise SharedError("已經有叫「%s」的文風了" % name)
    if source and source[0] == "book":
        src = layout.path(source[1], layout.STYLE)
        if not os.path.isfile(src):
            raise SharedError("這本書還沒有 bible/style.md")
        text = project.read_text(src)
        lang = lang_mod.book_lang(source[1])
    else:
        from . import context, prompts
        lang = lang_mod.normalize(lang) if lang else prompts.cur_lang()
        st = os.path.join(context.lang_plugin(os.path.dirname(STYLE_TEMPLATE).rsplit("skills", 1)[0].rstrip("/\\"), lang),
                          "skills", *layout.parts(layout.TEMPLATES_IN_SKILLS), layout.TPL_STYLE)
        st = st if os.path.isfile(st) else STYLE_TEMPLATE
        text = project.read_text(st) if os.path.isfile(st) else "---\ntype: style\n---\n\n# 文風\n"
    text = set_fm(set_fm(set_fm(text, "name", name), "type", "文風"), "lang", lang)  # literal-ok: frontmatter 類型值，第四批後半換
    text = re.sub(r"(?m)^# 本書文風\s*$", "# 文風：%s" % name, text, count=1)
    if sample_text:
        text = put_metrics(text, analyze(sample_text, exclude))
        text = put_samples(text, sample_text)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return {"name": name, "file": layout.SHARED_STYLES + "/" + name + ".md"}


def restat_style(library, name, sample_text):
    p = os.path.join(shared_dir(library), layout.SHARED_STYLES, _name_ok(name) + ".md")
    if not os.path.isfile(p):
        raise SharedError("找不到這個文風")
    text = put_metrics(project.read_text(p), analyze(sample_text))
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return parse_metrics(text)


def apply_style(library, name, book_dir):
    src = os.path.join(shared_dir(library), layout.SHARED_STYLES, _name_ok(name) + ".md")
    if not os.path.isfile(src):
        raise SharedError("找不到這個文風")
    dst = layout.path(book_dir, layout.STYLE)
    _backup(book_dir, dst, layout.SHARED_STYLES)
    text = project.read_text(src)
    text = set_fm(set_fm(set_fm(set_fm(text, "type", "文風"), "source", "共用文風「%s」" % name), "name", None), "lang", None)  # literal-ok: frontmatter 類型值，第四批後半換
    project.write_atomic(dst, text)
    return layout.STYLE


def save_style_from_book(library, name, book_dir, overwrite=False):
    name = _name_ok(name)
    src = layout.path(book_dir, layout.STYLE)
    if not os.path.isfile(src):
        raise SharedError("這本書還沒有 bible/style.md")
    d = os.path.join(shared_dir(library, create=True), layout.SHARED_STYLES)
    dst = os.path.join(d, name + ".md")
    if os.path.exists(dst) and not overwrite:
        raise SharedError("已經有叫「%s」的文風了" % name)
    text = set_fm(set_fm(set_fm(project.read_text(src), "名稱", name), "來源", None), "語言", lang_mod.book_lang(book_dir))
    with open(dst, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return {"name": name}


def delete_item(library, kind, name):
    sub = {"style": layout.SHARED_STYLES, "structure": layout.SHARED_STRUCTURES}[kind]
    p = os.path.join(shared_dir(library), sub, _name_ok(name) + ".md")
    if not os.path.isfile(p):
        raise SharedError("找不到這個檔案")
    trash = os.path.join(shared_dir(library), layout.SHARED_TRASH)
    os.makedirs(trash, exist_ok=True)
    os.replace(p, os.path.join(trash, "%s_%s_%d.md" % (sub, name, int(time.time()))))


# ---------------------------------------------------------------------------
# 文字指標（本機統計）
# ---------------------------------------------------------------------------
# 統計程式放在 novel-style skill 裡（Claude Code 也能直接執行），這裡載入同一份
_MM = {}


def _metrics_mod():
    """統計程式；非中文的書用 plugin-<語言>/ 裡自己的那支（有的話），否則用中文版。"""
    from . import context, prompts
    base = os.path.join(os.path.dirname(HERE), "plugin")
    d = context.lang_plugin(base, prompts.cur_lang())
    if d not in _MM:
        import importlib.util
        p = os.path.join(d, "skills", "novel-style", "scripts", "style_metrics.py")
        if not os.path.isfile(p):
            p = os.path.join(base, "skills", "novel-style", "scripts", "style_metrics.py")
        spec = importlib.util.spec_from_file_location("style_metrics_" + os.path.basename(d), p)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _MM[d] = mod
    return _MM[d]


CJK = re.compile(r"[㐀-鿿豈-﫿]")


def _prose(text):
    return _metrics_mod()._prose(text)


def _paragraphs(body):
    return _metrics_mod()._paragraphs(body)


def analyze(text, exclude=()):
    """回傳有順序的指標 dict。exclude：不列入高頻詞組的詞（例如本書的人名、地名）。"""
    mm = _metrics_mod()
    try:
        return mm.analyze(text, exclude)
    except mm.SampleTooShort as e:
        raise SharedError(str(e))


def frequent_phrases(*a, **k):
    return _metrics_mod().frequent_phrases(*a, **k)


def _cur_lang():
    from . import prompts
    return prompts.cur_lang()


def metrics_md(m):
    return _metrics_mod().metrics_md(m)


def put_metrics(text, m):
    sec = metrics_md(m)
    pat = re.compile(r"(?msi)^" + METRICS_RX + r".*?(?=^## |\Z)")
    if pat.search(text):
        return pat.sub(lambda _m: sec + "\n", text, count=1).rstrip() + "\n"
    anchor = re.search(r"(?mi)^" + SAMPLE_RX, text)
    if anchor:
        return text[:anchor.start()] + sec + "\n" + text[anchor.start():]
    return text.rstrip() + "\n\n" + sec


def put_samples(text, sample, limit=400, most=6):
    """把樣本開頭幾段放進「範例段落」（已經有內容就不動）。"""
    paras = [p for p in _paragraphs(_prose(sample)) if project.count_chars(p) >= 10]   # 中日文 ≥ 10 字、英文 ≥ 10 詞
    pick, n = [], 0
    for p in paras:
        pick.append(p)
        n += len(p)
        if n >= limit or len(pick) >= most:
            break
    if not pick:
        return text
    block = "\n\n".join(pick)
    m = re.search(r"(?msi)^" + SAMPLE_RX + r"\s*\n(.*?)(?=^## |\Z)", text)
    if m:
        existing = re.sub(r"<!--.*?-->", "", m.group(1), flags=re.S).strip()
        if existing:
            return text
        return text[:m.start(1)] + "<!-- 從分析樣本擷取的開頭幾段，可以換成你最滿意的段落。 -->\n" + block + "\n\n" + text[m.end(1):]
    return text.rstrip() + "\n\n## %s\n" % sections.label("style", "sample", _cur_lang()) + block + "\n"


def parse_metrics(text):
    m = re.search(r"(?msi)^" + METRICS_RX + r"(.*?)(?=^## |\Z)", text or "")
    if not m:
        return {}
    out = {}
    _, rows = project.parse_md_table(m.group(1))
    for r in rows:
        if r.get("指標"):
            out[r["指標"]] = r.get("數值", "")
    return out


def _num(v):
    try:
        return float(str(v).rstrip("%"))
    except (TypeError, ValueError):
        return None


COMPARE_KEYS = ["平均句長", "短句比例", "長句比例", "平均段長", "單句成段", "對白比例", "每千字逗號",
                "每千字刪節號", "每千字破折號", "每千字驚嘆號", "每千字的", "每千字地", "每千字AI味信號"]


def compare(target, actual):
    """target、actual 都是指標 dict。回傳每列 {指標, 目標, 實際, 差距, 偏離, 偏離值}。

    偏離值＝|差距| ÷ 基準（1.0＝偏了一個「明顯」門檻的兩倍），給「要不要重寫」這種判斷用——
    只看「幾項偏離」會被雜訊騙，看幅度才分得出「作者自己的起伏」與「整組跑掉」。
    """
    rows = []
    for k in COMPARE_KEYS:
        t, a = _num(target.get(k)), _num(actual.get(k))
        if t is None or a is None:
            continue
        diff = a - t
        # 小數值時用較大的基準，避免 6% → 10% 這種小差距被當成「差很多」
        pct = str(target.get(k, "")).endswith("%")
        base = max(abs(t), 15.0 if pct else 5.0 if k.startswith("每千字") else 8.0)
        rel = abs(diff) / base
        rows.append({"指標": k, "目標": target.get(k), "實際": actual.get(k),
                     "差距": ("+" if diff > 0 else "") + ("%.1f" % diff).rstrip("0").rstrip("."),
                     "偏離": "明顯" if rel >= 0.6 else "稍有" if rel >= 0.3 else "",
                     "偏離值": round(rel, 2)})
    return rows


def book_names(book_dir):
    """本書的人名、地名、勢力名與別名（分析高頻詞組時排除）。"""
    names = []
    for sub in (layout.CHARACTERS, layout.FACTIONS, layout.WORLD):
        for e in project.list_entries(book_dir, sub):
            names.append(e["name"])
            names += [str(a) for a in (e.get("aliases") or [])]
    _, rows = project.parse_md_table(project.read_text(layout.path(book_dir, layout.GLOSSARY))) \
        if os.path.isfile(layout.path(book_dir, layout.GLOSSARY)) else ([], [])
    for r in tables.rows_to_keys("glossary", rows):
        v = r.get("term") or r.get("名稱") or ""   # 名稱：作者自己取的表頭
        if v:
            names.append(v)
    return names


def book_sample(book_dir, a=None, b=None, folder=layout.MANUSCRIPT):
    rows = project.scan_chapters(book_dir)
    key = "text_file" if folder == layout.MANUSCRIPT else "candidate_file"
    texts = []
    for r in rows:
        if r[key] and (a is None or r["no"] >= a) and (b is None or r["no"] <= b):
            texts.append(project.read_text(os.path.join(book_dir, r[key])))
    return "\n\n".join(texts)


def style_deviation_findings(book_dir, text):
    """給「檢查用語與 AI 味」用：本章和本書文風指標差很多時提醒。"""
    sp = layout.path(book_dir, layout.STYLE)
    if not os.path.isfile(sp):
        return []
    target = parse_metrics(project.read_text(sp))
    if not target:
        return []
    try:
        actual = analyze(text, exclude=book_names(book_dir))
    except SharedError:
        return []
    out = []
    for r in compare(target, actual):
        if r["偏離"] == "明顯" and r["指標"] != "每千字AI味信號":
            out.append({"等級": "提醒", "類型": "文風偏差", "行": 0,
                        "片段": "%s：本章 %s，文風設定 %s" % (r["指標"], r["實際"], r["目標"]),
                        "建議": "和 bible/style.md 的文字指標差很多；如果是刻意的（例如動作戲句子變短）可以忽略"})
    return out


# ---------------------------------------------------------------------------
# 章節結構
# ---------------------------------------------------------------------------
def _structure_info(path, origin):
    text = project.read_text(path)
    fm, _ = project.split_frontmatter(text)
    stem = os.path.splitext(os.path.basename(path))[0]
    name = str(fm.get("name") or stem) if origin == "preset" else stem       # 內建結構：檔名是 ID，名稱看 frontmatter
    return {"name": name, "id": stem, "origin": origin, "scope": str(fm.get("scope") or ""),
            "length_range": str(fm.get("length_range") or ""), "summary": _summary(text),
            "default": fmkeys.value_en("default", fm.get("default")) in ("true", "True", "yes"), "lang": text_lang(text)}


def _summary(text):
    m = re.search(r"(?m)^>\s*(.+)$", project.split_frontmatter(text)[1])
    return m.group(1).strip()[:80] if m else ""


def list_structures(library):
    out = []
    if os.path.isdir(PRESET_DIR):
        presets = [dict(_structure_info(os.path.join(PRESET_DIR, f), "preset"), file="preset:" + f)
                   for f in os.listdir(PRESET_DIR) if f.endswith(".md")]
        out += sorted(presets, key=lambda x: x["name"])         # 依顯示名稱排（檔名是英文 ID）
    d = os.path.join(shared_dir(library), layout.SHARED_STRUCTURES)
    if os.path.isdir(d):
        for f in sorted(os.listdir(d)):
            if f.endswith(".md"):
                out.append(dict(_structure_info(os.path.join(d, f), "mine"), file=layout.SHARED_STRUCTURES + "/" + f))
    return out


def structure_path(library, name, origin):
    name = _name_ok(name)
    if origin == "preset":
        p = os.path.join(PRESET_DIR, name + ".md")
        if not os.path.isfile(p) and os.path.isdir(PRESET_DIR):          # 用顯示名稱（三幕式）找
            for f in sorted(os.listdir(PRESET_DIR)):
                q = os.path.join(PRESET_DIR, f)
                if f.endswith(".md") and str(project.split_frontmatter(project.read_text(q))[0].get("name") or "") == name:
                    p = q
                    break
    else:
        p = os.path.join(shared_dir(library), layout.SHARED_STRUCTURES, name + ".md")
    if not os.path.isfile(p):
        raise SharedError("找不到章節結構「%s」" % name)
    return p


def copy_preset(library, name, new_name=None):
    src = structure_path(library, name, "preset")
    new_name = _name_ok(new_name or name)
    d = os.path.join(shared_dir(library, create=True), layout.SHARED_STRUCTURES)
    dst = os.path.join(d, new_name + ".md")
    if os.path.exists(dst):
        raise SharedError("「我的結構」裡已經有「%s」了" % new_name)
    text = set_fm(project.read_text(src), "名稱", new_name)      # 語言沿用來源（內建結構沒標＝繁體中文）
    with open(dst, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return {"name": new_name}


def new_structure(library, name, lang=None):
    name = _name_ok(name)
    d = os.path.join(shared_dir(library, create=True), layout.SHARED_STRUCTURES)
    p = os.path.join(d, name + ".md")
    if os.path.exists(p):
        raise SharedError("已經有叫「%s」的結構了" % name)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(set_fm(STRUCTURE_TEMPLATE.replace("{name}", name), "語言", lang_mod.normalize(lang)))
    return {"name": name}


STRUCTURE_TEMPLATE = """---
type: chapter-structure
name: {name}
scope: 單章
---

# {name}

> 一句話說明這個結構適合什麼樣的章節。

## 節拍
| 節拍 | 篇幅 | 這一段要做到的事 |
|---|---|---|
| 開場 | 15% | |
| 推進 | 35% | |
| 轉折 | 30% | |
| 收尾 | 20% | 章末停在哪裡 |

## 適合
-

## 注意
-
"""


# 書裡的結構：bible/structure/<名稱>.md，frontmatter「預設: 是」的是全書預設；章綱 frontmatter「結構: 名稱」可單章指定
BOOK_STRUCT_DIR = os.path.join(*layout.parts(layout.BIBLE_STRUCTURE))


def book_structures(book_dir):
    d = os.path.join(book_dir, BOOK_STRUCT_DIR)
    out = []
    if os.path.isdir(d):
        for f in sorted(os.listdir(d)):
            if f.endswith(".md"):
                info = _structure_info(os.path.join(d, f), "book")
                info["file"] = layout.BIBLE_STRUCTURE + "/" + f
                out.append(info)
    return out


def apply_structure(library, name, origin, book_dir, make_default=False, overwrite=False):
    src = structure_path(library, name, origin)
    d = os.path.join(book_dir, BOOK_STRUCT_DIR)
    os.makedirs(d, exist_ok=True)
    dst = os.path.join(d, name + ".md")
    text = set_fm(set_fm(set_fm(project.read_text(src), "default", None), "name", None), "lang", None)
    if os.path.isfile(dst) and not overwrite:
        cur = project.read_text(dst)
        if set_fm(cur, "default", None) != set_fm(text, "default", None):
            raise SharedError("這本書已經有「%s」這個結構，而且內容不同（%s）；要覆蓋請明確確認（overwrite=true）。"
                              % (name, layout.BIBLE_STRUCTURE + "/" + name + ".md"))
    _backup(book_dir, dst, "章節結構")
    project.write_atomic(dst, text)
    if make_default or not any(s["default"] for s in book_structures(book_dir)):
        set_book_default(book_dir, name)
    return layout.entry(layout.BIBLE_STRUCTURE, name)


def set_book_default(book_dir, name):
    found = False
    for s in book_structures(book_dir):
        p = os.path.join(book_dir, s["file"])
        text = project.read_text(p)
        new = set_fm(text, "default", "是" if s["name"] == name else None)
        found = found or s["name"] == name
        if new != text:
            _backup(book_dir, p, "改預設結構前")
            project.write_atomic(p, new)
    if name and not found:
        raise SharedError("這本書沒有「%s」這個結構" % name)


def set_chapter_structure(book_dir, no, name):
    from . import context
    card_path, card = context.card_text(book_dir, no)
    if not card_path:
        raise SharedError("第%d章還沒有章綱" % no)
    if name and not os.path.isfile(os.path.join(book_dir, BOOK_STRUCT_DIR, _name_ok(name) + ".md")):
        raise SharedError("這本書沒有「%s」這個結構，請先從共用庫套用" % name)
    p = os.path.join(book_dir, card_path)
    from . import tracking
    text = set_fm(project.read_text(p), "structure", name or None)
    tracking.backup(book_dir, p, "章綱結構前")
    project.write_atomic(p, text)


_LEN_RANGE = re.compile(r"(\d[\d,]*)\s*[～~\-－–—到至]\s*(\d[\d,]*)")
_PCT_CELL = re.compile(r"(\|\s*)(\d{1,3})\s*%(\s*\|)")


def _parse_length_range(spec):
    """解析 length_range（如 '1000-2200'、'<=2000'、'>=3500'），回傳 (lo, hi) 或 None。"""
    s = str(spec or "").strip().replace("，", ",")
    if not s:
        return None
    m = _LEN_RANGE.search(s)
    if m:
        lo, hi = int(m.group(1).replace(",", "")), int(m.group(2).replace(",", ""))
        return (min(lo, hi), max(lo, hi))
    m = re.match(r"^(<=|≤)\s*(\d[\d,]*)$", s)
    if m:
        return (0, int(m.group(2).replace(",", "")))
    m = re.match(r"^(>=|≥)\s*(\d[\d,]*)$", s)
    if m:
        return (int(m.group(2).replace(",", "")), 10**9)
    return None


def annotate_structure_chars(text, target_length, lang="zh-TW"):
    """把節拍表裡的百分比欄位補上對應字數估算（如 35% → 35%（約 1050 字））。"""
    if not text or not target_length or target_length <= 0:
        return text

    def _repl(m):
        pct = int(m.group(2))
        approx = max(50, int(round(target_length * pct / 100.0 / 50.0) * 50))
        if lang == "en":
            note = " (approx. %d words)" % approx
        elif lang == "ja":
            note = "（約 %d 文字）" % approx
        else:
            note = "（約 %d 字）" % approx
        return "%s%d%%%s%s" % (m.group(1), pct, note, m.group(3))

    return _PCT_CELL.sub(_repl, text)


def apply_all_presets(library, book_dir, default_name="起承轉合"):
    """把內建的單章預設結構全部套用到這本書（已存在的略過；若原本沒有預設結構則將 default_name 設為預設）。"""
    existing = {s["name"] for s in book_structures(book_dir)}
    has_def = any(s["default"] for s in book_structures(book_dir))
    added, skipped = [], []
    if os.path.isdir(PRESET_DIR):
        for f in sorted(os.listdir(PRESET_DIR)):
            if not f.endswith(".md"):
                continue
            info = _structure_info(os.path.join(PRESET_DIR, f), "preset")
            if "卷" in info["scope"] or "單元" in info["scope"]:
                continue
            name = info["name"]
            if name in existing:
                skipped.append(name)
                continue
            apply_structure(library, name, "preset", book_dir, make_default=False)
            added.append(name)
    if not has_def:
        names = {s["name"] for s in book_structures(book_dir)}
        if default_name in names:
            set_book_default(book_dir, default_name)
    return {"added": added, "skipped": skipped}


def book_structure_catalog(book_dir):
    """回傳本書可用章節結構的簡明清單（排章綱時給 AI 依章節性質與字數挑選 structure 欄位）。"""
    items = [s for s in book_structures(book_dir) if "卷" not in s["scope"] and "單元" not in s["scope"]]
    if not items:
        return ""
    lines = []
    for s in items:
        tags = []
        if s["default"]:
            tags.append("default")
        if s.get("length_range"):
            tags.append(s["length_range"])
        meta = (" [" + ", ".join(tags) + "]") if tags else ""
        lines.append("- `%s`%s: %s" % (s["name"], meta, s["summary"] or ""))
    return "\n".join(lines)


def structure_for(book_dir, no=None, target_length=None):
    """回傳 (名稱, 內容, 來源說明)。優先序：章綱指定 → 依本章目標字數自動匹配 → 全書預設。"""
    from . import context, lang as lang_mod
    book_lang = lang_mod.book_lang(book_dir)

    def _finish(name, raw_text, src):
        body = clean_body(raw_text)
        if target_length:
            body = annotate_structure_chars(body, target_length, lang=book_lang)
        return name, body, src

    name = None
    if no:
        card_path, card = context.card_text(book_dir, no)
        if card:
            fm, _ = project.split_frontmatter(card)
            name = str(fm.get("structure") or "").strip() or None
    if name:
        p = os.path.join(book_dir, BOOK_STRUCT_DIR, name + ".md")
        if os.path.isfile(p):
            return _finish(name, project.read_text(p), "章綱指定")

    all_s = book_structures(book_dir)
    default_s = next((s for s in all_s if s["default"]), None)

    if target_length and target_length > 0:
        # 若全書預設有標字數區間且已涵蓋本章目標字數，優先維持全書預設；否則找最貼合目標字數的結構。
        def_rng = _parse_length_range(default_s.get("length_range")) if default_s else None
        if default_s and def_rng and def_rng[0] <= target_length <= def_rng[1]:
            return _finish(default_s["name"], project.read_text(os.path.join(book_dir, default_s["file"])), "全書預設")
        matches = []
        for s in all_s:
            if "卷" in s["scope"] or "單元" in s["scope"]:
                continue
            rng = _parse_length_range(s.get("length_range"))
            if rng and rng[0] <= target_length <= rng[1]:
                matches.append((rng[1] - rng[0], s))
        if matches:
            matches.sort(key=lambda x: x[0])
            best = matches[0][1]
            src = "依字數自動匹配" if book_lang == "zh-TW" else ("auto-matched by length" if book_lang == "en" else "文字数で自動選択")
            return _finish(best["name"], project.read_text(os.path.join(book_dir, best["file"])), src)

    if default_s:
        return _finish(default_s["name"], project.read_text(os.path.join(book_dir, default_s["file"])), "全書預設")
    return None, "", ""


def claude_note(book_dir):
    from . import lang, prompts
    P = prompts.pack(lang.book_lang(book_dir))
    note = P["claude_note"]
    sd = shared_of_book(book_dir)
    p = os.path.join(sd, layout.SHARED_PREFS)
    if os.path.isfile(p) and _meaningful(project.read_text(p)):
        note += P["claude_note_shared"].format(path=p)
    return note
