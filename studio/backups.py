# -*- coding: utf-8 -*-
""".studio/backup 的索引、列表、diff 與還原（Block 1）。

- tracking.backup() 寫新備份時，在 .studio/backup/index.json 記下原始檔的相對路徑。
- 舊備份（沒有索引）用檔名比對書內同名檔：只對到一個就用它；多個或找不到 → 要作者指定目標檔。
- 還原前先把目前的目標檔再備份一次，再原子寫回備份內容。
"""
import json
import os
import re
import time

from . import layout, project

INDEX_NAME = "index.json"
_NAME_RE = re.compile(r"^(.*)\.(\d{9,})(?:_(\d+))?\.(md|json|txt)$")
_SKIP_DIRS = (".studio", ".git", "_shared", "node_modules", "__pycache__")


def backup_dir(book_dir):
    return layout.path(book_dir, layout.STUDIO_BACKUP)


def index_path(book_dir):
    return os.path.join(backup_dir(book_dir), INDEX_NAME)


def load_index(book_dir):
    p = index_path(book_dir)
    if not os.path.isfile(p):
        return {}
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("files"), dict):
            return data["files"]
    except (OSError, ValueError):
        pass
    return {}


def record(book_dir, name, src, tag):
    """tracking.backup() 寫完新備份後呼叫：記下這份備份原本來自哪個檔案。"""
    src = (src or "").replace("\\", "/").lstrip("/")
    if not src or name == INDEX_NAME:
        return
    idx = load_index(book_dir)
    idx[name] = {"src": src, "tag": tag, "at": int(time.time())}
    try:
        os.makedirs(backup_dir(book_dir), exist_ok=True)
        project.write_atomic(index_path(book_dir), json.dumps({"files": idx}, ensure_ascii=False, indent=1))
    except OSError:
        pass


def parse_name(name):
    m = _NAME_RE.match(name)
    if not m:
        return {"tag": "", "stem": os.path.splitext(name)[0], "at": 0, "ext": os.path.splitext(name)[1].lstrip(".")}
    stem = m.group(1)
    tag, _, base = stem.partition("_")
    if not _:
        tag, base = "", stem
    return {"tag": tag, "stem": base, "at": int(m.group(2)), "ext": m.group(4)}


def _book_stems(book_dir):
    """書內檔名（去副檔名）→ 相對路徑清單（給舊備份猜目標用；略過 .studio/.git 等）。"""
    out = {}
    root = os.path.normpath(book_dir)
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in _SKIP_DIRS]
        for f in fns:
            if not f.endswith((".md", ".json")):
                continue
            rel = os.path.relpath(os.path.join(dp, f), root).replace("\\", "/")
            out.setdefault(os.path.splitext(f)[0], []).append(rel)
    return out


def list_backups(book_dir):
    """回傳 {"items": [...檔案備份，新→舊...], "folders": [...子資料夾名稱...]}。"""
    d = backup_dir(book_dir)
    if not os.path.isdir(d):
        return {"items": [], "folders": []}
    idx = load_index(book_dir)
    stems = _book_stems(book_dir)
    items, folders = [], []
    for name in sorted(os.listdir(d)):
        p = os.path.join(d, name)
        if os.path.isdir(p):
            folders.append(name)
            continue
        if name == INDEX_NAME or name.startswith("."):
            continue
        st = None
        try:
            st = os.stat(p)
        except OSError:
            continue
        meta = parse_name(name)
        entry = idx.get(name) or {}
        src = str(entry.get("src") or "")
        cands = [src] if src else (stems.get(meta["stem"], []) if meta["stem"] else [])
        items.append({"name": name, "tag": entry.get("tag") or meta["tag"], "stem": meta["stem"],
                      "at": meta["at"], "size": int(st.st_size or 0), "mtime": int(st.st_mtime),
                      "kind": meta["ext"], "src": src, "candidates": cands,
                      "guess": cands[0] if len(cands) == 1 else "",
                      "restorable": bool(src or len(cands) == 1)})
    items.sort(key=lambda x: (x["at"] or x["mtime"], x["name"]), reverse=True)
    return {"items": items, "folders": sorted(folders)}


def _resolve_target(book_dir, name, target=""):
    idx = load_index(book_dir)
    src = str((idx.get(name) or {}).get("src") or "")
    if target:
        return target.replace("\\", "/").lstrip("/")
    if src:
        return src
    meta = parse_name(name)
    cands = _book_stems(book_dir).get(meta["stem"], []) if meta["stem"] else []
    if len(cands) == 1:
        return cands[0]
    return ""


def detail(book_dir, name):
    """一份備份的內容與（對目前目標檔的）逐段差異。"""
    if "/" in name or "\\" in name or name in ("", ".", ".."):
        raise project.ProjectError("備份檔名不合法")
    p = os.path.join(backup_dir(book_dir), name)
    if not os.path.isfile(p):
        raise project.ProjectError("找不到備份：%s" % name)
    text = project.read_text(p)
    target = _resolve_target(book_dir, name)
    current = ""
    if target:
        tp = project.safe_path(book_dir, target)
        if os.path.isfile(tp):
            current = project.read_text(tp)
    from . import revision
    blocks = revision.diff_blocks_full(current, text) if text or current else []
    meta = parse_name(name)
    entry = load_index(book_dir).get(name) or {}
    return {"name": name, "kind": meta["ext"], "text": text, "target": target,
            "target_exists": bool(target and os.path.isfile(project.safe_path(book_dir, target))),
            "candidates": ([entry["src"]] if entry.get("src") else _book_stems(book_dir).get(meta["stem"], [])),
            "blocks": blocks}


def restore(book_dir, name, target=""):
    """還原一份備份到目標檔：先備份目前的目標檔，再原子寫回。"""
    if "/" in name or "\\" in name or name in ("", ".", ".."):
        raise project.ProjectError("備份檔名不合法")
    src_p = os.path.join(backup_dir(book_dir), name)
    if not os.path.isfile(src_p):
        raise project.ProjectError("找不到備份：%s" % name)
    rel = _resolve_target(book_dir, name, target)
    if not rel:
        raise project.ProjectError("這份備份對不到書內的目標檔，請指定要還原到哪個檔案")
    dst = project.safe_path(book_dir, rel)
    bak_root = os.path.normpath(backup_dir(book_dir))
    if os.path.normpath(dst) == bak_root or os.path.normpath(dst).startswith(bak_root + os.sep):
        raise project.ProjectError("不能還原到備份資料夾裡面")
    if os.path.isdir(dst):
        raise project.ProjectError("目標是資料夾，不能還原成檔案：%s" % rel)
    from . import tracking
    prev = tracking.backup(book_dir, dst, "還原前") if os.path.isfile(dst) else None
    project.write_atomic(dst, project.read_text(src_p))
    return {"ok": True, "name": name, "target": rel,
            "backup": os.path.relpath(prev, book_dir).replace("\\", "/") if prev else ""}
