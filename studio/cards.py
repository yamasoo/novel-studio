# -*- coding: utf-8 -*-
"""章綱狀態機（draft → approved → written）與孤兒章綱（Block 1）。

- 程式產生／修訂章綱時一律強制 status: draft（不採信 AI 輸出）
- 作者按「核可章綱」→ 程式寫 approved（可批次）
- 正文寫入（回寫追蹤）後 → 程式把該章章綱改 written
- 孤兒章綱：有正式卷綱時，章號不在任何卷綱 chapter_range 裡的章綱（可移到備份）
"""
import os

from . import layout, project, tracking, upstream

CARD_DIR = layout.CHAPTER_CARDS
STATUSES = ("draft", "approved", "written")


def is_card(rel):
    rel = (rel or "").replace("\\", "/")
    return (rel.startswith(CARD_DIR + "/") and not rel.startswith(layout.REVERSE_CARDS + "/")
            and rel.endswith(".md"))


def status_of(text):
    fm, _ = project.split_frontmatter(text)
    return str(fm.get("status") or "").strip()


def force_status(text, status="draft"):
    """把 frontmatter 的 status 改成指定值（程式用）；其他內容不動。"""
    if status not in STATUSES:
        raise project.ProjectError("章綱 status 只能是 draft／approved／written")
    if status_of(text) == status:
        return text
    return project.set_frontmatter_field(text, "status", status)


def card_rel(book_dir, no):
    f = project._scan_dir(layout.path(book_dir, CARD_DIR)).get(int(no))
    return (CARD_DIR + "/" + f) if f else None


def set_status(book_dir, no, status, stamp=True, backup=False):
    """改一張章綱的 status；沒有這張章綱回 None。"""
    rel = card_rel(book_dir, no)
    if not rel:
        return None
    p = layout.path(book_dir, rel)
    text = project.read_text(p)
    new = force_status(text, status)
    if stamp:
        new = upstream.stamp_text(book_dir, rel, new)
    if new != text:
        if backup:
            tracking.backup(book_dir, p, "改狀態前")
        project.write_atomic(p, new)
    return rel


def approve(book_dir, nos=None):
    """作者核可章綱：status → approved，並把目前上游雜湊記為基準。nos=None 表示目前所有章綱。"""
    if nos is None:
        nos = sorted(project._scan_dir(layout.path(book_dir, CARD_DIR)))
    done, missing = [], []
    for raw in nos:
        try:
            no = int(raw)
        except (TypeError, ValueError):
            missing.append(raw)
            continue
        if not set_status(book_dir, no, "approved"):
            missing.append(no)
            continue
        done.append(no)
    return {"approved": done, "missing": missing}


def mark_written(book_dir, no):
    """正文寫入（回寫追蹤）後，把該章章綱標為 written（沒有章綱就略過）。"""
    rel = card_rel(book_dir, no)
    if not rel:
        return None
    p = layout.path(book_dir, rel)
    text = project.read_text(p)
    if status_of(text) == "written":
        return rel
    project.write_atomic(p, force_status(text, "written"))
    return rel


def orphans(book_dir):
    return upstream.orphans(book_dir)


def move_to_backup(book_dir, no):
    """孤兒章綱一鍵移到備份：先備份再移除正式檔。"""
    rel = card_rel(book_dir, no)
    if not rel:
        raise project.ProjectError("第%d章沒有章綱" % int(no))
    p = layout.path(book_dir, rel)
    bak = tracking.backup(book_dir, p, "孤兒章綱")
    if not bak:
        raise project.ProjectError("備份失敗，章綱沒有移除")
    os.remove(p)
    return {"rel": rel, "backup": os.path.relpath(bak, book_dir).replace("\\", "/")}
