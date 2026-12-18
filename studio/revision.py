# -*- coding: utf-8 -*-
"""
審查意見與逐段對照修訂。
- 審查：模型逐條列出意見（附正文原句），存在 .studio/review/ch-NNNN.json
- 修訂：模型依勾選的意見產生修訂稿，不直接覆蓋；存在 .studio/revisions/ch-NNNN.json，
  由作者逐段選擇保留原文或採用修訂，再套用成候選稿。
"""
import difflib
import json
import os
import re
import time

from . import enums, goals, project, prompts, tracking
from . import layout

SEVERITIES = ["必須修", "建議修", "提醒"]

REVIEW_SCHEMA = (
    "只輸出一個 JSON 物件：\n"
    '{"summary": "一句話整體結論", "items": [{"severity": "必須修|建議修|提醒", '
    '"category": "劇情邏輯|人物|情緒關係|身體資訊|轉場|章末|設定|資訊邊界|文字", '
    '"quote": "問題所在的正文原句（逐字複製，10～60 字）", "issue": "問題是什麼，依據是哪個設定或前文", '
    '"suggestion": "具體怎麼改"}]}\n'
    "規則：每條意見都要有依據；沒有問題就給空陣列，不要湊數；作者文風允許的寫法不算問題；"
    "quote 必須從正文原封不動複製，工作台會逐字比對；最多 15 條，依嚴重度排序。")


def review_schema():
    return prompts.cur()["review_schema"]


def change_table_rule():
    return prompts.cur()["change_table_rule"]


def _dir(book_dir, rel):
    """rel 是 layout 的 .studio 常數（例如 layout.STUDIO_REVIEW）；資料夾不存在就建。"""
    d = layout.path(book_dir, rel)
    os.makedirs(d, exist_ok=True)
    return d


# ---------------------------------------------------------------------------
# 審查意見
# ---------------------------------------------------------------------------
def normalize_review(data, chapter_text):
    tn = re.sub(r"[\s　]", "", project.split_frontmatter(chapter_text)[1])
    items = []
    for i, it in enumerate((data or {}).get("items") or []):
        if not isinstance(it, dict) or not str(it.get("issue", "")).strip():
            continue
        sev, cat = it.get("severity"), str(it.get("category") or "").strip()
        if prompts.cur_lang() != "zh-TW":      # 英文、日文書寫的是 must fix、plot logic 這類，換回中文固定詞
            sev = enums.norm("severity", sev) or sev
            cat = enums.norm("review_cat", cat) or cat
        sev = sev if sev in SEVERITIES else "建議修"
        q = str(it.get("quote") or "").strip()
        items.append({"id": "R%d" % (len(items) + 1), "severity": sev,
                      "category": cat[:10],
                      "quote": q, "located": goals.quote_found(q, tn) if q else False,
                      "issue": str(it["issue"]).strip(), "suggestion": str(it.get("suggestion") or "").strip()})
    items.sort(key=lambda x: SEVERITIES.index(x["severity"]))
    for i, it in enumerate(items):
        it["id"] = "R%d" % (i + 1)
    return {"summary": str((data or {}).get("summary") or "").strip(), "items": items}


# 本機檢查（check_text.py）中逐行、可定位的發現併進審查意見，讓自動勾選與修訂也會處理。
# 標點由程式自動修、AI 味統計交給審查本身判斷，所以不併入。
LOCAL_KINDS = ("簡體字", "疑似誤字", "禁用詞", "大陸用語", "工程詞", "章尾昇華")
LOCAL_CATEGORY = "本機檢查"
LOCAL_MAX = 20


def _quote_around(line, needle, width=60):
    line = line.strip()
    if len(line) <= width:
        return line
    i = line.find(needle) if needle else -1
    if i < 0:
        return line[:width]
    a = max(0, min(i - (width - len(needle)) // 2, len(line) - width))
    return line[a:a + width]


def merge_local_checks(review, book_dir, path, checker):
    """把本機檢查的發現加進審查結果（不呼叫 AI）。同一個詞出現多次合併成一條。失敗時原樣回傳。"""
    if not checker or not path:
        return review
    from . import lang as lang_mod
    if lang_mod.book_lang(book_dir) != "zh-TW":
        # 內建檢查是繁中規則（簡繁、兩岸用語）：拿去檢查日文會把新字體當成簡體字，英文也沒有意義
        return review
    full = os.path.join(book_dir, path)
    try:
        res = checker.check_file(full, checker.load_whitelist(book_dir), checker.load_banned(book_dir))
        lines = project.read_text(full).split("\n")
    except Exception:
        return review
    items = list(review.get("items") or [])
    ai_quotes = [x.get("quote") or "" for x in items if x.get("quote")]

    def covered(src, needle):
        # AI 審查的引文和這個發現在同一行、位置重疊，就當作已經指出
        i = src.find(needle)
        for q in ai_quotes:
            if needle in q or q in needle:
                return True
            j = src.find(q)
            if i >= 0 and j >= 0 and i < j + len(q) and j < i + len(needle):
                return True
        return False

    groups = {}
    for f in res.get("問題") or []:
        if f["類型"] not in LOCAL_KINDS or f["等級"] not in ("必須修", "建議修") or not f.get("行"):
            continue
        snip = str(f["片段"])
        needle = snip[:1] if f["類型"] == "簡體字" else snip.split("（")[0]
        src = lines[f["行"] - 1] if 0 < f["行"] <= len(lines) else ""
        if f["類型"] != "章尾昇華" and needle and covered(src, needle):
            continue
        key = (f["類型"], snip if f["類型"] == "簡體字" else needle)
        g = groups.setdefault(key, {"f": f, "needle": needle, "lines": []})
        g["lines"].append(f["行"])
    tn = re.sub(r"[\s　]", "", project.split_frontmatter(project.read_text(full))[1])
    added = 0
    for (kind, snip), g in groups.items():
        if added >= LOCAL_MAX:
            break
        f, ln = g["f"], g["lines"]
        src = lines[ln[0] - 1] if 0 < ln[0] <= len(lines) else ""
        q = _quote_around(src, g["needle"]) if kind != "章尾昇華" else src.strip()[:60]
        if kind == "簡體字":
            issue = "簡體字：%s" % snip
        elif kind == "章尾昇華":
            issue = "章尾昇華：最後一段在寫感悟或預告"
        else:
            issue = "%s「%s」" % (kind, g["needle"])
        if len(ln) > 1:
            issue += "（本章共 %d 處，全部都要處理）" % len(ln)
        items.append({"id": "", "severity": f["等級"], "category": LOCAL_CATEGORY, "quote": q,
                      "located": goals.quote_found(q, tn) if q else False,
                      "issue": issue, "suggestion": f["建議"]})
        added += 1
    # 去 AI 味的保真檢查（只提醒，自動流程不會勾）
    m = re.search(r"第0*(\d+)章", os.path.basename(path))
    if m:
        from . import fidelity
        for x in fidelity.load(book_dir, int(m.group(1)), project.read_text(full)):
            items.append({"id": "", "severity": "提醒", "category": LOCAL_CATEGORY, "quote": "", "located": False,
                          "issue": "去 AI 味後%s：%s" % (x["kind"], x["text"]),
                          "suggestion": "確認是不是刻意的改動；名字、數字、對白原話被改掉的話改回原稿"})
            added += 1
    items.sort(key=lambda x: SEVERITIES.index(x["severity"]))
    for i, it in enumerate(items):
        it["id"] = "R%d" % (i + 1)
    return dict(review, items=items, local=added)


def _renumber(items):
    items = sorted(items, key=lambda x: SEVERITIES.index(x["severity"]))
    return [dict(x, id="R%d" % (i + 1)) for i, x in enumerate(items)]


def _same_draft(rec, path, text):
    return bool(rec) and rec.get("path") == path and rec.get("hash") == goals.text_hash(text)


def save_review(book_dir, no, path, text, review, provider):
    old = load_review(book_dir, no)
    if _same_draft(old, path, text) and old.get("cold"):      # 同一份稿子重新審查：先前的冷讀結果留著
        kept = [x for x in old.get("items") or [] if x.get("cold")]
        review = dict(review, cold=old["cold"], items=_renumber(list(review.get("items") or []) + kept))
    return _write_review(book_dir, no, path, text, review, provider)


def save_cold(book_dir, no, path, text, review, report, provider):
    """冷讀結果併進審查紀錄：同一份稿子已有審查就只換掉舊的冷讀意見；沒有就另建一份並標 cold_only。"""
    old = load_review(book_dir, no)
    same = _same_draft(old, path, text)
    items = [x for x in (old.get("items") or []) if not x.get("cold")] if same else []
    items += [dict(x, cold=True) for x in review["items"]]
    cold = {"report": report, "summary": review.get("summary") or "", "checked_at": time.time(), "provider": provider}
    if same and not old.get("cold_only"):
        rec = dict(old, items=_renumber(items), cold=cold)
        rec.pop("stale", None)
        return _write_review(book_dir, no, path, text, rec, old.get("provider"), old.get("checked_at"))
    return _write_review(book_dir, no, path, text,
                         {"summary": cold["summary"], "items": _renumber(items), "cold": cold, "cold_only": True}, provider)


def drop_cold(book_dir, no):
    """拿掉冷讀的意見與報告，一般審查意見不動；只有冷讀的紀錄整份刪掉。"""
    old = load_review(book_dir, no)
    if not old or not old.get("cold"):
        return
    path = layout.path(book_dir, layout.STUDIO_REVIEW, layout.chapter_json(no))
    if old.get("cold_only"):
        os.remove(path)
        return
    rec = {k: v for k, v in old.items() if k not in ("cold", "stale")}
    rec["items"] = _renumber([x for x in old.get("items") or [] if not x.get("cold")])
    project.write_atomic(path, json.dumps(rec, ensure_ascii=False, indent=1))


def _write_review(book_dir, no, path, text, review, provider, checked_at=None):
    rec = dict(review, chapter=no, path=path, hash=goals.text_hash(text), checked_at=checked_at or time.time(),
               provider=provider)
    project.write_atomic(os.path.join(_dir(book_dir, layout.STUDIO_REVIEW), layout.chapter_json(no)),
                         json.dumps(rec, ensure_ascii=False, indent=1))
    return rec


def load_review(book_dir, no):
    p = layout.path(book_dir, layout.STUDIO_REVIEW, layout.chapter_json(no))
    if not os.path.isfile(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            rec = json.load(f)
        if not isinstance(rec, dict):
            return None
    except (OSError, ValueError):
        return None
    full = os.path.join(book_dir, rec.get("path") or "")
    rec["stale"] = not os.path.isfile(full) or goals.text_hash(project.read_text(full)) != rec.get("hash")
    return rec


def review_md(no, rec):
    items = rec["items"]
    cnt = {s: sum(1 for x in items if x["severity"] == s) for s in SEVERITIES}
    head = "**第%d章審查**：%s（必須修 %d、建議修 %d、提醒 %d）" % (
        no, rec.get("summary") or "", cnt["必須修"], cnt["建議修"], cnt["提醒"])
    lines = ["- 【%s】%s%s → %s" % (x["severity"], x["issue"], "" if x["located"] or not x["quote"] else "（引文對不上）",
                                     x["suggestion"]) for x in items]
    if rec.get("local"):
        head += "\n其中 %d 條來自本機檢查（禁用詞、簡體字、大陸用語等，不經 AI）。" % rec["local"]
    return head + ("\n" + "\n".join(lines) if lines else "\n沒有發現問題。") + "\n\n可以在章節頁勾選要處理的意見，按「依勾選意見修訂」。"


def notes_text(rec, ids, extra):
    chosen = [x for x in (rec or {}).get("items", []) if x["id"] in (ids or [])]
    P = prompts.cur()
    lines = []
    for x in chosen:
        lang = prompts.cur_lang()
        lines.append(P["rv_note_line"].format(sev=enums.show("severity", x["severity"], lang), cat=enums.show("review_cat", x["category"], lang),
                                              issue=x["issue"],
                                              where=P["rv_note_where"].format(quote=x["quote"]) if x["quote"] else "",
                                              fix=x["suggestion"]))
    if (extra or "").strip():
        lines.append(P["rv_note_author"].format(text=extra.strip()))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 逐段對照
# ---------------------------------------------------------------------------
def paragraphs(text):
    body = project.split_frontmatter(text)[1].replace("\r\n", "\n")
    return [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]


def _inline(a, b):
    """單段的字元層級差異：[[op, text], ...]，op 為 eq／del／ins。"""
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    out = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            out.append(["eq", a[i1:i2]])
        else:
            if i2 > i1:
                out.append(["del", a[i1:i2]])
            if j2 > j1:
                out.append(["ins", b[j1:j2]])
    return out


def diff_blocks(old_text, new_text):
    old, new = paragraphs(old_text), paragraphs(new_text)
    sm = difflib.SequenceMatcher(None, old, new, autojunk=False)
    blocks = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            blocks.append({"type": "same", "old": old[i1:i2]})
            continue
        b = {"type": "change", "op": tag, "old": old[i1:i2], "new": new[j1:j2], "index": len([x for x in blocks if x["type"] == "change"])}
        if tag == "replace" and (i2 - i1) == (j2 - j1):
            b["inline"] = [_inline(o, n) for o, n in zip(old[i1:i2], new[j1:j2])]
        blocks.append(b)
    return blocks


CHANGE_TABLE_RULE = ("匯報裡用表格逐處列出改動，格式固定為：\n| 原句 | 為什麼改 | 改成什麼 |\n|---|---|---|\n"
                     "「原句」照原稿抄（太長就抄前 30 字，要能在原稿找到）；「為什麼改」寫類別，例如：罐頭反應、替讀者點題、"
                     "敘述者解釋、章尾昇華、萬用表情、萬用比喻、說明書式對白、短句轟炸、破折號太多、大陸用語、簡體字、標點；"
                     "「改成什麼」寫改後的句子，刪掉就寫「（刪除）」。最多 40 列，同類太多時最後一列寫「其他 N 處同類」。"
                     "表格之後再用一兩句說明刻意保留了什麼。")


def parse_change_table(report):
    """從匯報抓出「原句｜為什麼改｜改成什麼」表格。"""
    items = []
    for line in (report or "").split("\n"):
        s = line.strip()
        if not s.startswith("|") or re.match(r"^\|[\s:\-|]+\|$", s):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) < 3 or cells[0] in ("原句", "原文", "Original", "original", "Original sentence", "元の文") or not cells[0]:
            continue
        items.append({"old": cells[0], "why": cells[1], "new": "｜".join(cells[2:])})
    return items


def _norm(s):
    return re.sub(r"[\s「」『』，。、！？：；…—\-*_]", "", s or "")


def save_revision(book_dir, no, base_path, base_text, new_title, new_text, notes, report, provider, kind="revise", items=None):
    rec = {"chapter": no, "base_path": base_path, "base_hash": goals.text_hash(base_text), "base_text": base_text,
           "new_title": new_title, "new_text": new_text, "notes": notes, "report": report,
           "created": time.time(), "provider": provider, "kind": kind,
           "items": items if items is not None else (parse_change_table(report) if kind == "deslop" else [])}
    project.write_atomic(os.path.join(_dir(book_dir, layout.STUDIO_REVISIONS), layout.chapter_json(no)),
                         json.dumps(rec, ensure_ascii=False, indent=1))
    return rec


def load_revision(book_dir, no):
    p = layout.path(book_dir, layout.STUDIO_REVISIONS, layout.chapter_json(no))
    if not os.path.isfile(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            rec = json.load(f)
        if not isinstance(rec, dict) or "base_path" not in rec or "base_text" not in rec or "new_text" not in rec:
            return None
    except (OSError, ValueError):
        return None
    full = os.path.join(book_dir, rec["base_path"])
    rec["stale"] = not os.path.isfile(full) or goals.text_hash(project.read_text(full)) != rec.get("base_hash")
    rec["blocks"] = diff_blocks(rec["base_text"], rec["new_text"])
    rec["changes"] = sum(1 for b in rec["blocks"] if b["type"] == "change")
    # 去 AI 味：把逐處清單對到段落上（用原句在原文段落裡找），對照畫面每段旁邊顯示修改原因
    items = rec.get("items") or []
    if items:
        used = set()
        for b in rec["blocks"]:
            if b["type"] != "change":
                continue
            olds = _norm("".join(b["old"]))
            news = _norm("".join(b["new"]))
            rs = []
            for i, it in enumerate(items):
                k = _norm(it["old"])[:30]
                if i not in used and k and (k in olds or (not olds and _norm(it["new"])[:20] in news)):
                    rs.append(it)
                    used.add(i)
            b["reasons"] = rs
        rec["unmatched"] = [it for i, it in enumerate(items) if i not in used]
    return rec


def discard_revision(book_dir, no):
    p = layout.path(book_dir, layout.STUDIO_REVISIONS, layout.chapter_json(no))
    if os.path.isfile(p):
        os.replace(p, os.path.join(_dir(book_dir, layout.STUDIO_BACKUP), layout.revision_backup_file(no, time.time())))


def apply_revision(book_dir, no, choices, checker):
    """choices: {變更編號(字串): "new"|"old"}，沒列到的採用修訂。結果寫成候選稿。"""
    rec = load_revision(book_dir, no)
    if not rec:
        raise project.ProjectError("第%d章沒有待確認的修訂" % no)
    if rec["stale"]:
        raise project.ProjectError("原稿在修訂之後被改過了，這份修訂已經對不上。請捨棄後重新修訂。")
    out, used_new, kept_old = [], 0, 0
    for b in rec["blocks"]:
        if b["type"] == "same":
            out += b["old"]
        elif choices.get(str(b["index"]), "new") == "old":
            out += b["old"]
            kept_old += 1
        else:
            out += b["new"]
            used_new += 1
    text = "\n\n".join(out).strip() + "\n"
    if checker:
        text, _ = checker.fix_punct(text)
    if rec.get("kind") == "deslop":
        # 去 AI 味不改劇情事實：寫回原本那份（正文或候選稿），原檔先備份；正文不用重跑回寫追蹤
        full = os.path.join(book_dir, rec["base_path"])
        bak = tracking.backup(book_dir, full, "去AI味前")
        project.write_atomic(full, text)
        discard_revision(book_dir, no)
        from . import fidelity
        fid = fidelity.run(book_dir, no, rec["base_path"], rec["base_text"], text)
        return {"path": rec["base_path"], "used_new": used_new, "kept_old": kept_old, "from_text": rec["base_path"].startswith(layout.MANUSCRIPT),
                "kind": "deslop", "backup": os.path.relpath(bak, book_dir).replace("\\", "/"), "fidelity": fid.strip()}
    # 寫成候選稿（原本是候選稿就覆蓋，原本是正文就另存候選，採用時再回寫追蹤）
    cand_dir = layout.path(book_dir, layout.CANDIDATES)
    os.makedirs(cand_dir, exist_ok=True)
    old = project._scan_dir(cand_dir).get(no)
    if old:
        tracking.backup(book_dir, os.path.join(cand_dir, old), layout.CANDIDATES)
        os.remove(os.path.join(cand_dir, old))
    name = layout.chapter_md(no)            # 章名在修訂稿的一級標題裡
    project.write_atomic(os.path.join(cand_dir, name), text)
    discard_revision(book_dir, no)
    return {"path": layout.CANDIDATES + "/" + name, "used_new": used_new, "kept_old": kept_old,
            "from_text": rec["base_path"].startswith(layout.MANUSCRIPT)}


# ---------------------------------------------------------------------------
# 通用文件修訂（Block 1）：章綱、卷綱、故事核心、全書大綱、設定集文件
#   .studio/revisions/docs/<sha1(rel)[:16]>.json
#   與章節修訂相同：模型只產修訂稿（不覆蓋正式檔）→ 逐段選 old/new → 套用時備份＋原子寫。
#   差別：frontmatter 原樣保留（當成第一個 diff 段落一起比對）。
# ---------------------------------------------------------------------------
def _doc_key(rel):
    import hashlib
    return hashlib.sha1(rel.encode("utf-8")).hexdigest()[:16]


def doc_revision_path(book_dir, rel):
    return layout.path(book_dir, layout.STUDIO_REVISIONS, "docs", _doc_key(rel) + ".json")


def doc_revisable(rel):
    """這份文件能不能走通用修訂（開書鏈文件；名詞表是表格另有流程）。"""
    from . import upstream
    rel = (rel or "").replace("\\", "/").lstrip("/")
    k = upstream.kind_of(rel)
    if not k or rel == layout.GLOSSARY:
        return False
    return True


def _fm_raw(text):
    t = (text or "").replace("\r\n", "\n")
    if t.startswith("---"):
        lines = t.split("\n")
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                return "\n".join(lines[:i + 1]), "\n".join(lines[i + 1:])
    return "", t


# ---------------------------------------------------------------------------
# 檔案區塊（native_files.parse_blocks 與文件修訂共用同一套解析，避免兩套 regex）
# ---------------------------------------------------------------------------
_RESERVED_BLOCK_WORDS = r"(?:追加|刪除|删除|結束|结束)"
_FILE_BLOCK_OPEN_RE = re.compile(
    r"^[ \t]*<<<[ \t]*(?:"
    r"(?:檔案|档案|文件|file)[ \t]+([^\r\n>]+?)"
    r"|(?!" + _RESERVED_BLOCK_WORDS + r"(?:[ \t]|>>>|\r?$))([^\r\n>]*?\.md[\x60\x27\x22」]?)"
    r")[ \t]*>>>[ \t]*\r?$",
    re.M | re.I,
)
_FILE_BLOCK_CLOSE_RE = re.compile(r"^[ \t]*<<<[ \t]*(?:結束|结束)[ \t]*>>>", re.M | re.I)   # closer 後可接同一行的匯報文字
_FILE_BLOCK_MARKER_RE = re.compile(
    r"^[ \t]*<<<[ \t]*(?:"
    r"(?:檔案|档案|文件|file|結束|结束|追加|刪除|删除)(?=[ \t>]|\r?$)"
    r"|(?!" + _RESERVED_BLOCK_WORDS + r"(?:[ \t]|>>>|\r?$))[^\r\n>]*?\.md"
    r")",
    re.M | re.I,
)


def normalize_block_path(path):
    return (path or "").strip().strip("\x60\x27\x22「」").replace("\\", "/").lstrip("./").lstrip("/")


def _strip_one_newline(s):
    if s.endswith("\n"):
        s = s[:-1]
        if s.endswith("\r"):
            s = s[:-1]
    return s


def scan_file_blocks(text):
    """掃描檔案區塊，回傳 [(正規化路徑, body, start, end)]。

    每個區塊的 body 到「下一個 opener」或 closer 中較早者為止；先遇下一個 opener 視為
    隱式結束（不吞下一檔），先遇 closer 則正常結束。最後一個沒等到 closer 的區塊沿用
    舊行為不收（讓呼叫端重試）。"""
    t = text or ""
    opens = list(_FILE_BLOCK_OPEN_RE.finditer(t))
    blocks = []
    for i, m in enumerate(opens):
        body_start = m.end()
        if body_start < len(t) and t[body_start] == "\n":
            body_start += 1
        nxt = opens[i + 1].start() if i + 1 < len(opens) else len(t)
        close = _FILE_BLOCK_CLOSE_RE.search(t, body_start, nxt)
        rel = normalize_block_path(m.group(1) or m.group(2))
        if close:
            body = _strip_one_newline(t[body_start:close.start()])
            blocks.append((rel, body, m.start(), close.end()))
        elif i + 1 < len(opens):
            body = _strip_one_newline(t[body_start:nxt])
            blocks.append((rel, body, m.start(), nxt))
    return blocks


def has_block_markers(text):
    """文字是否仍含檔案區塊標記行（opener／closer／裸 .md 行／追加、刪除指令）。"""
    return bool(_FILE_BLOCK_MARKER_RE.search(text or ""))


def _strip_code_fence(text):
    t = (text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```[A-Za-z]*[ \t]*\n", "", t)
        t = re.sub(r"\n```[ \t]*$", "", t)
    return t.strip()


def sanitize_doc_text(rel, text):
    """抽出這份文件修訂後的本體並驗證；包膜不合法或抽不到乾淨內容就丟 ProjectError。"""
    if not isinstance(text, str):
        raise project.ProjectError("修訂內容格式不正確，無法儲存；請重新修訂。")
    rel = normalize_block_path(rel)
    t = _strip_code_fence(text.replace("\r\n", "\n"))
    from . import native
    if native.DELIM in t:
        t = t.split(native.DELIM, 1)[0].strip()
    blocks = scan_file_blocks(t)
    if blocks:
        exact = [b for b in blocks if b[0] == rel]
        if exact:
            chosen = exact[-1]
        elif len(blocks) == 1 and blocks[0][0].rsplit("/", 1)[-1] == rel.rsplit("/", 1)[-1]:
            chosen = blocks[0]
        else:
            raise project.ProjectError("模型輸出的檔案區塊與要修訂的文件（%s）不符，請重新修訂。" % rel)
        body = _strip_code_fence(chosen[1].strip())
        if not body or has_block_markers(body):
            raise project.ProjectError("模型輸出的修訂內容仍夾帶檔案區塊標記，無法儲存；請重新修訂。")
        return body + "\n"
    if has_block_markers(t):
        raise project.ProjectError("模型輸出的修訂內容夾帶檔案區塊標記，無法儲存；請重新修訂。")
    if not t:
        raise project.ProjectError("模型沒有輸出修訂後的內容，無法儲存；請重新修訂。")
    return t + "\n"


def _prepare_doc_text(rel, base_text, text):
    """先淨化模型輸出，再沿用原文的 frontmatter（模型漏寫時）。"""
    text = sanitize_doc_text(rel, text)
    fm_old, _ = _fm_raw(base_text if isinstance(base_text, str) else "")
    fm_new, _ = _fm_raw(text)
    if fm_old and not fm_new:
        text = fm_old + "\n\n" + text.lstrip("\n")
    return text


def paragraphs_doc(text):
    """frontmatter（若存在）當成第一個段落，其餘同 paragraphs()。"""
    fm, body = _fm_raw(text)
    ps = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
    if fm.strip():
        ps = [fm.strip()] + ps
    return ps


def diff_blocks_full(old_text, new_text):
    """含 frontmatter 的逐段差異（段落形狀與 diff_blocks 相同）。"""
    old, new = paragraphs_doc(old_text), paragraphs_doc(new_text)
    sm = difflib.SequenceMatcher(None, old, new, autojunk=False)
    blocks = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            blocks.append({"type": "same", "old": old[i1:i2]})
            continue
        b = {"type": "change", "op": tag, "old": old[i1:i2], "new": new[j1:j2],
             "index": len([x for x in blocks if x["type"] == "change"])}
        blocks.append(b)
    return blocks


def apply_blocks_text(old_text, new_text, choices=None, full=True):
    """依 choices（{變更編號字串: "old"|"new"}，未指定＝new）把 old/new 合成一份文字。"""
    blocks = diff_blocks_full(old_text, new_text) if full else diff_blocks(old_text, new_text)
    out, used_new, kept_old = [], 0, 0
    for b in blocks:
        if b["type"] == "same":
            out += b["old"]
        elif (choices or {}).get(str(b["index"]), "new") == "old":
            out += b["old"]
            kept_old += 1
        else:
            out += b["new"]
            used_new += 1
    return "\n\n".join(out).strip() + "\n", used_new, kept_old


def save_doc_revision(book_dir, rel, base_text, new_text, notes, report, provider):
    rel = rel.replace("\\", "/").lstrip("/")
    new_text = _prepare_doc_text(rel, base_text, new_text)   # 先抽掉包膜，模型漏寫 frontmatter 再沿用原文
    rec = {"kind": "doc", "rel": rel, "base_hash": goals.text_hash(base_text), "base_text": base_text,
           "new_text": new_text, "notes": notes, "report": report, "created": time.time(), "provider": provider}
    p = doc_revision_path(book_dir, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    project.write_atomic(p, json.dumps(rec, ensure_ascii=False, indent=1))
    return rec


def load_doc_revision(book_dir, rel):
    rel = (rel or "").replace("\\", "/").lstrip("/")
    p = doc_revision_path(book_dir, rel)
    if not os.path.isfile(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            rec = json.load(f)
        if not isinstance(rec, dict) or not rec.get("rel") or "base_text" not in rec or "new_text" not in rec:
            return None
    except (OSError, ValueError):
        return None
    try:                           # 舊紀錄可能把模型包膜存進 new_text：讀取時順手淨化（失敗就維持原樣）
        rec["new_text"] = _prepare_doc_text(rec.get("rel") or rel, rec.get("base_text"), rec["new_text"])
    except (project.ProjectError, TypeError, ValueError, AttributeError):
        pass
    full = layout.path(book_dir, rec["rel"])
    rec["stale"] = not os.path.isfile(full) or goals.text_hash(project.read_text(full)) != rec.get("base_hash")
    rec["blocks"] = diff_blocks_full(rec["base_text"], rec["new_text"])
    rec["changes"] = sum(1 for b in rec["blocks"] if b["type"] == "change")
    return rec


def discard_doc_revision(book_dir, rel):
    p = doc_revision_path(book_dir, rel)
    if os.path.isfile(p):
        d = layout.path(book_dir, layout.STUDIO_BACKUP)
        os.makedirs(d, exist_ok=True)
        stamp = int(time.time())
        dst = os.path.join(d, layout.backup_name("revision_doc", _doc_key(rel), stamp, "json"))
        seq = 1
        while os.path.exists(dst):
            dst = os.path.join(d, layout.backup_name("revision_doc", _doc_key(rel) + "_%d" % seq, stamp, "json"))
            seq += 1
        os.replace(p, dst)
        return dst
    return None


def pending_doc_revisions(book_dir):
    d = layout.path(book_dir, layout.STUDIO_REVISIONS, "docs")
    out = []
    if os.path.isdir(d):
        for f in sorted(os.listdir(d)):
            if not f.endswith(".json"):
                continue
            try:
                with open(os.path.join(d, f), encoding="utf-8") as fh:
                    rec = json.load(fh)
            except (OSError, ValueError):
                continue
            if isinstance(rec, dict) and rec.get("rel"):
                out.append({"rel": rec["rel"], "created": rec.get("created"), "notes": rec.get("notes") or ""})
    out.sort(key=lambda x: x.get("created") or 0, reverse=True)
    return out


def apply_doc_revision(book_dir, rel, choices=None):
    """choices: {變更編號(字串): "new"|"old"}，沒列到的採用修訂。套用前備份、原子寫，更新 upstream_hash。"""
    from . import cards, upstream
    rec = load_doc_revision(book_dir, rel)
    if not rec:
        raise project.ProjectError("這份文件沒有待確認的修訂")
    if rec["stale"]:
        raise project.ProjectError("檔案在修訂之後被改過了，這份修訂已經對不上。請捨棄後重新修訂。")
    text, used_new, kept_old = apply_blocks_text(rec["base_text"], rec["new_text"], choices, full=True)
    if has_block_markers(text):    # 舊紀錄的 base_text 或模型輸出仍夾帶包膜：不備份、不寫檔、不捨棄
        raise project.ProjectError("套用後的內容仍含檔案區塊標記，無法寫入。請捨棄這份修訂後重新修訂。")
    full = layout.path(book_dir, rec["rel"])
    if os.path.isfile(full):
        tracking.backup(book_dir, full, "修訂套用前")
    text = upstream.stamp_text(book_dir, rec["rel"], text)
    if cards.is_card(rec["rel"]):
        text = cards.force_status(text, "draft")
    project.write_atomic(full, text)
    discard_doc_revision(book_dir, rec["rel"])
    return {"rel": rec["rel"], "used_new": used_new, "kept_old": kept_old}
