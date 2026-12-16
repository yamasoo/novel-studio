# -*- coding: utf-8 -*-
"""草稿轉正式（程式化搬移；Block 1 / T9）。

勾選的草稿 → 依 type 搬到正式資料夾、程式寫 status: canon，不呼叫 AI。
目標同名 → 不搬，列在 conflicts（作者可再帶 overwrite=True 用草稿覆蓋，覆蓋前先備份）。
名詞表草稿不在這個流程（表格另有流程）；type 不是角色／勢力／世界觀的草稿也不搬。
"""
import os

from . import fmkeys, layout, project, tracking, upstream

TYPE_FOLDER = {
    "character": layout.CHARACTERS,
    "faction": layout.FACTIONS,
    "world": layout.WORLD,
}


def plan(book_dir):
    """列出 bible/drafts 的每份草稿：會搬到哪個正式檔、目標是否已存在（衝突）。"""
    d = layout.path(book_dir, layout.BIBLE_DRAFTS)
    rows = []
    if not os.path.isdir(d):
        return rows
    for f in sorted(os.listdir(d)):
        if not f.endswith(".md"):
            continue
        p = os.path.join(d, f)
        try:
            text = project.read_text(p)
        except OSError:
            continue
        fm, _ = project.split_frontmatter(text)
        typ = str(fmkeys.value_en("type", fm.get("type")) or "")
        folder = TYPE_FOLDER.get(typ, "")
        target = (folder + "/" + f) if folder else ""
        rows.append({
            "file": layout.BIBLE_DRAFTS + "/" + f,
            "name": str(fm.get("name") or os.path.splitext(f)[0]),
            "type": str(fmkeys.disp("type", fm.get("type")) or ""),
            "type_id": typ,
            "target": target,
            "supported": bool(folder),
            "conflict": bool(target and os.path.isfile(layout.path(book_dir, target))),
        })
    return rows


def promote(book_dir, files=None, overwrite=False):
    """把選中的草稿搬到正式資料夾。files 可給 rel 路徑、檔名或檔名去副檔名；None＝全部支援的草稿。"""
    rows = plan(book_dir)
    if files is not None:
        if isinstance(files, str):
            files = [x for x in files.replace("、", ",").split(",") if x.strip()]
        wanted = set()
        for x in files or []:
            s = str(x).strip().replace("\\", "/")
            if not s:
                continue
            wanted.add(s)
            wanted.add(os.path.basename(s))
            wanted.add(os.path.splitext(os.path.basename(s))[0])
        rows = [r for r in rows if r["file"] in wanted or r["name"] in wanted or os.path.basename(r["file"]) in wanted]
    promoted, conflicts, skipped = [], [], []
    for r in rows:
        if not r["supported"]:
            skipped.append("%s（類型「%s」不在程式搬移範圍：只支援角色／勢力／世界觀）" % (r["file"], r["type"]))
            continue
        if r["conflict"] and not overwrite:
            conflicts.append({"file": r["file"], "name": r["name"], "target": r["target"]})
            continue
        src = layout.path(book_dir, r["file"])
        dst = layout.path(book_dir, r["target"])
        text = project.read_text(src)
        text = project.set_frontmatter_field(text, "status", "canon")
        if r["conflict"]:
            tracking.backup(book_dir, dst, "覆蓋前")
        project.write_atomic(dst, text)
        upstream.stamp(book_dir, r["target"])
        try:
            os.remove(src)
        except OSError:
            pass
        promoted.append({"file": r["file"], "name": r["name"], "target": r["target"]})
    return {"promoted": promoted, "conflicts": conflicts, "skipped": skipped, "remaining": len(plan(book_dir))}
