"""前文全文搜尋：純本機，直接讀檔，不用模型、不建索引。

- 多個詞用空白分開＝要同時出現在同一份檔案；引號包起來＝完整片語。
- 不分繁簡、不分英文大小寫：比對前把文字逐字轉成同一種寫法（一字對一字，位置不變，前後文仍取原文）。
"""
import os
import re

from . import project
from . import layout
from . import ids

SCOPES = {
    # 鍵是搜尋範圍 ID（ids.SEARCH_SCOPES）；值：(資料夾, 是否逐章)
    "manuscript": (layout.MANUSCRIPT, True),
    "candidates": (layout.CANDIDATES, True),
    "outline": (layout.OUTLINE, False),
    "bible": (layout.BIBLE, False),
    "tracking": (layout.TRACKING, False),
}
DEFAULT_SCOPES = ("manuscript",)
CONTEXT = 40          # 前後文各取幾個字
MAX_SNIPPETS = 30     # 每份檔案最多回傳幾處
MAX_FILES = 400

_TABLE = None


def _table():
    """繁→簡逐字對照表（只取一字對一字的）。沒有 OpenCC 時只做英文大小寫。"""
    global _TABLE
    if _TABLE is not None:
        return _TABLE
    tbl = {ord(c): ord(c.lower()) for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺ"}
    try:
        import opencc
        d = os.path.join(os.path.dirname(opencc.__file__), "dictionary")
        for name in ("TSCharacters.txt",):
            p = os.path.join(d, name)
            if not os.path.isfile(p):
                continue
            with open(p, encoding="utf-8") as f:
                for line in f:
                    parts = line.rstrip("\n").split("\t")
                    if len(parts) < 2:
                        continue
                    src, dst = parts[0], parts[1].split(" ")[0]
                    if len(src) == 1 and len(dst) == 1 and src != dst:
                        tbl.setdefault(ord(src), ord(dst))
    except Exception:
        pass
    _TABLE = tbl
    return tbl


def norm(s):
    return (s or "").translate(_table())


def parse_query(q):
    terms = [a or b for a, b in re.findall(r'"([^"]+)"|「([^」]+)」', q or "")]
    rest = re.sub(r'"[^"]*"|「[^」]*」', " ", q or "")
    terms += [t for t in rest.split() if t]
    out = []
    for t in terms:
        t = t.strip()
        if t and t not in out:
            out.append(t)
    return out


def _files(book_dir, scope):
    sub, chapters = SCOPES[scope]
    root = os.path.join(book_dir, sub)
    if not os.path.isdir(root):
        return
    if chapters:
        for no, f in sorted(project._scan_dir(root).items()):
            yield {"kind": "chapter", "no": no, "path": sub + "/" + f,
                   "title": project.chapter_title(f, project.read_text(os.path.join(root, f)))}
        return
    for dp, dns, fns in os.walk(root):
        dns[:] = sorted(d for d in dns if not d.startswith("."))
        for f in sorted(fns):
            if not f.endswith(".md"):
                continue
            rel = os.path.relpath(os.path.join(dp, f), book_dir).replace("\\", "/")
            no = project.chapter_no(f) if rel.startswith((layout.CHAPTER_CARDS + "/", layout.SUMMARIES + "/")) else None
            yield {"kind": "file", "no": no, "title": os.path.splitext(f)[0], "path": rel}


def _segments(text, start, end, spans):
    """把 [start, end) 這段切成一般文字與標亮文字。"""
    segs, pos = [], start
    for a, b in spans:
        a, b = max(a, start), min(b, end)
        if a >= b or a < pos:
            continue
        if a > pos:
            segs.append({"t": text[pos:a]})
        segs.append({"t": text[a:b], "hl": True})
        pos = b
    if pos < end:
        segs.append({"t": text[pos:end]})
    return segs


def search(book_dir, q, scopes=None):
    terms = parse_query(q)
    if not terms:
        return {"query": q, "terms": [], "results": [], "files": 0, "hits": 0}
    # 舊的中文範圍 ID（正文、候選…）照樣接受；重複的只算一次
    scopes = [s for s in dict.fromkeys(ids.norm("search_scope", x) for x in (scopes or DEFAULT_SCOPES)) if s in SCOPES] \
        or list(DEFAULT_SCOPES)
    nterms = [norm(t) for t in terms]
    results, hits, truncated = [], 0, False
    for scope in scopes:
        for info in _files(book_dir, scope):
            try:
                text = project.read_text(os.path.join(book_dir, info["path"]))
            except OSError:
                continue
            nt = norm(text)
            if not all(t in nt for t in nterms):
                continue
            spans = []
            for t in nterms:
                i = nt.find(t)
                while i >= 0:
                    spans.append((i, i + len(t)))
                    i = nt.find(t, i + len(t))
            spans.sort()
            count = len(spans)
            hits += count
            # 前後文：相鄰的命中併成同一段
            snips, cur = [], None
            for a, b in spans:
                s, e = max(0, a - CONTEXT), min(len(text), b + CONTEXT)
                if cur and s <= cur[1]:
                    cur[1] = max(cur[1], e)
                else:
                    if cur:
                        snips.append(cur)
                    cur = [s, e]
            if cur:
                snips.append(cur)
            out = []
            for s, e in snips[:MAX_SNIPPETS]:
                segs = _segments(text, s, e, spans)
                for sg in segs:
                    sg["t"] = re.sub(r"\s+", " ", sg["t"])
                out.append({"pre": s > 0, "post": e < len(text), "segs": segs})
            results.append(dict(info, scope=scope, count=count, snippets=out, more=max(0, len(snips) - MAX_SNIPPETS)))
            if len(results) >= MAX_FILES:
                truncated = True
                break
        if truncated:
            break
    chap = [r for r in results if r["scope"] == "manuscript"]
    first = min((r["no"] for r in chap if r.get("no")), default=None)
    return {"query": q, "terms": terms, "scopes": scopes, "results": results, "files": len(results), "hits": hits,
            "chapters": len(chap), "first": first, "truncated": truncated}


# ---------------------------------------------------------------------------------------- 進階：搜尋與取代
# 流程：預覽（列出每一處會變成什麼，附檔案內容的雜湊）→ 勾選要換的 → 套用（檔案在預覽後被改過就跳過）
# → 每次套用都把原檔存一份到 .studio/replace/<id>/，可以「復原這一次」（只還原取代後沒再被改過的檔案）。
import hashlib
import json
import time
import uuid

from . import tracking

REPLACE_DIR = (".studio", "replace")
MAX_MATCHES = 3000
KEEP_UNDO = 30


class ReplaceError(project.ProjectError):
    pass


def _sha(text):
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _finder(find, regex=False, loose=False, case=True):
    """回傳 fn(text) → [(start, end, 取代後文字的產生器)]。

    loose：不分繁簡、不分英文大小寫（逐字對照，位置和原文一樣）；regex 模式只支援「不分大小寫」。"""
    if not find:
        raise ReplaceError("請輸入要找的文字")
    if regex:
        try:
            rx = re.compile(find, 0 if case else re.IGNORECASE)
        except re.error as e:
            raise ReplaceError("正規表示式有誤：%s" % e)

        def run(text):
            out = []
            for m in rx.finditer(text):
                if m.end() == m.start():
                    continue                      # 空字串比對不取代
                out.append((m.start(), m.end(), m))
            return out
        return run
    key = norm(find) if loose else (find if case else find.lower())

    def run(text):
        hay = norm(text) if loose else (text if case else text.lower())
        out, i = [], hay.find(key)
        while i >= 0:
            out.append((i, i + len(find), None))
            i = hay.find(key, i + len(find))
        return out
    return run


def _expand(m, repl, regex):
    if regex and m is not None:
        try:
            return m.expand(repl)
        except (re.error, IndexError) as e:
            raise ReplaceError("取代文字裡的群組參照有誤（例如 \\1）：%s" % e)
    return repl


def _norm_scopes(scopes):
    return [s for s in dict.fromkeys(ids.norm("search_scope", x) for x in (scopes or DEFAULT_SCOPES)) if s in SCOPES] \
        or list(DEFAULT_SCOPES)


def replace_preview(book_dir, find, repl, scopes=None, regex=False, loose=False, case=True):
    run = _finder(find, regex, loose, case)
    scopes = _norm_scopes(scopes)
    files, total, truncated = [], 0, False
    seen = set()
    for scope in scopes:
        for info in _files(book_dir, scope):
            if info["path"] in seen:
                continue
            seen.add(info["path"])
            try:
                text = project.read_text(os.path.join(book_dir, info["path"]))
            except OSError:
                continue
            hits = run(text)
            if not hits:
                continue
            items = []
            for k, (a, b, m) in enumerate(hits):
                new = _expand(m, repl, regex)
                s, e = max(0, a - CONTEXT), min(len(text), b + CONTEXT)
                items.append({"i": k, "before": re.sub(r"\s+", " ", text[s:a]), "old": text[a:b], "new": new,
                              "after": re.sub(r"\s+", " ", text[b:e]), "pre": s > 0, "post": e < len(text)})
            total += len(items)
            files.append(dict(info, scope=scope, count=len(items), sha=_sha(text), matches=items))
            if total >= MAX_MATCHES:
                truncated = True
                break
        if truncated:
            break
    return {"find": find, "replace": repl, "scopes": scopes, "files": files, "total": total, "truncated": truncated}


def _replace_root(book_dir):
    return os.path.join(book_dir, *REPLACE_DIR)


def replace_apply(book_dir, find, repl, scopes=None, regex=False, loose=False, case=True, selected=None, hashes=None):
    """selected：{檔案路徑: [要換的第幾處（預覽時的 i）]}；hashes：{檔案路徑: 預覽時的雜湊}（不符就跳過）。"""
    run = _finder(find, regex, loose, case)
    allowed = {info["path"] for scope in _norm_scopes(scopes) for info in _files(book_dir, scope)}
    selected = selected or {}
    hashes = hashes or {}
    op_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    op_dir = os.path.join(_replace_root(book_dir), op_id)
    changed, skipped, count = [], [], 0
    for rel, picks in selected.items():
        if rel not in allowed:
            skipped.append({"path": rel, "reason": "不在搜尋範圍內"})
            continue
        picks = {int(x) for x in (picks or [])}
        if not picks:
            continue
        path = project.safe_path(book_dir, rel)
        try:
            text = project.read_text(path)
        except OSError as e:
            skipped.append({"path": rel, "reason": "讀不到：%s" % e})
            continue
        if hashes.get(rel) and hashes[rel] != _sha(text):
            skipped.append({"path": rel, "reason": "預覽之後檔案被改過，請重新預覽"})
            continue
        hits = run(text)
        parts, pos, n = [], 0, 0
        for k, (a, b, m) in enumerate(hits):
            if k not in picks:
                continue
            parts.append(text[pos:a])
            parts.append(_expand(m, repl, regex))
            pos = b
            n += 1
        if not n:
            continue
        parts.append(text[pos:])
        new_text = "".join(parts)
        os.makedirs(op_dir, exist_ok=True)
        snap = os.path.join(op_dir, "%03d.orig" % len(changed))
        with open(snap, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        tracking.backup(book_dir, path, "取代")
        project.write_atomic(path, new_text)
        changed.append({"path": rel, "count": n, "orig": os.path.basename(snap), "before_sha": _sha(text),
                        "after_sha": _sha(project.read_text(path))})
        count += n
    if changed:
        meta = {"id": op_id, "time": time.time(), "find": find, "replace": repl, "regex": bool(regex),
                "loose": bool(loose), "case": bool(case), "files": changed, "count": count, "undone": False}
        with open(os.path.join(op_dir, "op.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=1)
        _prune_ops(book_dir)
    return {"id": op_id if changed else None, "files": len(changed), "count": count, "changed": changed, "skipped": skipped}


def _prune_ops(book_dir):
    import shutil
    root = _replace_root(book_dir)
    ops = sorted(d for d in os.listdir(root) if os.path.isdir(os.path.join(root, d)))
    for d in ops[:-KEEP_UNDO]:
        shutil.rmtree(os.path.join(root, d), ignore_errors=True)


def replace_history(book_dir):
    root = _replace_root(book_dir)
    if not os.path.isdir(root):
        return []
    out = []
    for d in sorted(os.listdir(root), reverse=True):
        p = os.path.join(root, d, "op.json")
        try:
            with open(p, encoding="utf-8") as f:
                m = json.load(f)
        except (OSError, ValueError):
            continue
        out.append({k: m.get(k) for k in ("id", "time", "find", "replace", "regex", "loose", "count", "undone")}
                   | {"files": len(m.get("files") or [])})
    return out


def replace_undo(book_dir, op_id):
    if not re.fullmatch(r"[0-9A-Za-z-]+", op_id or ""):
        raise ReplaceError("復原代號不對")
    op_dir = os.path.join(_replace_root(book_dir), op_id)
    try:
        with open(os.path.join(op_dir, "op.json"), encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, ValueError):
        raise ReplaceError("找不到這次取代的紀錄")
    if meta.get("undone"):
        raise ReplaceError("這次取代已經復原過了")
    restored, skipped = [], []
    for item in meta.get("files") or []:
        path = project.safe_path(book_dir, item["path"])
        try:
            cur = project.read_text(path)
        except OSError:
            skipped.append({"path": item["path"], "reason": "檔案不見了"})
            continue
        if _sha(cur) != item["after_sha"]:
            skipped.append({"path": item["path"], "reason": "取代之後又被改過，為了不蓋掉新的修改沒有還原"})
            continue
        with open(os.path.join(op_dir, item["orig"]), encoding="utf-8", newline="") as f:
            orig = f.read()
        tracking.backup(book_dir, path, "取代復原")
        project.write_atomic(path, orig)
        restored.append(item["path"])
    meta["undone"] = True
    with open(os.path.join(op_dir, "op.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)
    return {"restored": restored, "skipped": skipped}
