# -*- coding: utf-8 -*-
"""通用文件修訂管線（Block 1）：修訂草稿 → diff blocks → 逐段選 → 套用。"""
import json
import os
import unittest

try:
    import pytest
except ImportError:
    raise unittest.SkipTest("這一組測試需要 pytest（tmp_path fixture）")

from studio import cards, goals, layout, project, revision, upstream


def _w(d, rel, text):
    p = layout.path(d, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)


REL = layout.STORY_CORE
BASE = "---\ntype: story-core\nstatus: approved\n---\n\n# 故事核心\n\n## 一句話\n\n- 舊的一句話\n\n## 主角\n\n- 舊的主角\n"
NEW = "---\ntype: story-core\nstatus: approved\n---\n\n# 故事核心\n\n## 一句話\n\n- 新的一句話\n\n## 主角\n\n- 舊的主角\n"


def _book(tmp_path):
    d = str(tmp_path)
    _w(d, REL, BASE)
    _w(d, layout.BOOK_OUTLINE, "---\ntype: book-outline\n---\n\n# 全書大綱\n")
    _w(d, layout.OUTLINE_VOLUME_ONE, "---\ntype: volume-outline\nchapter_range: [1, 10]\n---\n\n# 卷綱\n")
    _w(d, layout.CHAPTER_CARDS + "/ch-0001.md", "---\ntype: chapter-card\nchapter: 1\nstatus: approved\n---\n\n# 第1章\n\n## 情節點\n1. 舊\n")
    _w(d, layout.GLOSSARY, "---\ntype: glossary\n---\n\n# 名詞表\n\n| 名稱 | 說明 |\n|---|---|\n| 電梯 | 壞了 |\n")
    return d


def test_doc_revisable_scope(tmp_path):
    assert revision.doc_revisable(REL)
    assert revision.doc_revisable(layout.BOOK_OUTLINE)
    assert revision.doc_revisable(layout.OUTLINE_VOLUME_ONE)
    assert revision.doc_revisable(layout.CHAPTER_CARDS + "/ch-0001.md")
    assert not revision.doc_revisable(layout.GLOSSARY)
    assert not revision.doc_revisable(layout.TIMELINE)
    assert not revision.doc_revisable(layout.REVERSE_CARDS + "/ch-0001.md")


def test_save_load_diff_apply_stamps_and_forces_draft(tmp_path):
    d = _book(tmp_path)
    rel = layout.CHAPTER_CARDS + "/ch-0001.md"
    base = project.read_text(layout.path(d, rel))
    new = base.replace("1. 舊", "1. 新")
    rev = revision.save_doc_revision(d, rel, base, new, "請改情節點", "已修訂", "test")
    assert rev["rel"] == rel
    rec = revision.load_doc_revision(d, rel)
    assert rec["stale"] is False and rec["changes"] == 1
    assert [b for b in rec["blocks"] if b["type"] == "change"][0]["new"] == ["## 情節點\n1. 新"]
    out = revision.apply_doc_revision(d, rel, {})
    assert out["used_new"] == 1 and out["kept_old"] == 0
    text = project.read_text(layout.path(d, rel))
    assert "1. 新" in text and "1. 舊" not in text
    fm, _ = project.split_frontmatter(text)
    assert fm.get("status") == "draft"          # 修訂套用 → 程式強制 draft
    assert fm.get("upstream_hash")                # 套用時更新上游雜湊
    assert revision.load_doc_revision(d, rel) is None
    bak = layout.path(d, layout.STUDIO_BACKUP)
    assert any(x.startswith("修訂套用前_") for x in os.listdir(bak))
    assert any(x.startswith("revision_doc_") for x in os.listdir(bak))


def test_keep_old_choice_and_frontmatter_kept_when_model_omits_it(tmp_path):
    d = _book(tmp_path)
    base = project.read_text(layout.path(d, REL))
    new_body = "# 故事核心\n\n## 一句話\n\n- 新的一句話\n\n## 主角\n\n- 新的主角\n"
    revision.save_doc_revision(d, REL, base, new_body, "", "", "test")
    rec = revision.load_doc_revision(d, REL)
    assert rec["new_text"].startswith("---\ntype: story-core")   # 模型漏寫 frontmatter → 沿用原文
    ch = [b for b in rec["blocks"] if b["type"] == "change"]
    keep_idx = ch[0]["index"]
    out = revision.apply_doc_revision(d, REL, {str(keep_idx): "old"})
    assert out["kept_old"] == 1 and out["used_new"] == 1
    text = project.read_text(layout.path(d, REL))
    assert "- 舊的一句話" in text and "- 新的主角" in text
    fm, _ = project.split_frontmatter(text)
    assert fm.get("status") == "approved"          # 非章綱：不改 status


def test_stale_revision_refuses_apply(tmp_path):
    d = _book(tmp_path)
    base = project.read_text(layout.path(d, REL))
    revision.save_doc_revision(d, REL, base, base.replace("舊的主角", "新的主角"), "", "", "test")
    _w(d, REL, base.replace("舊的一句話", "作者自己先改了"))
    rec = revision.load_doc_revision(d, REL)
    assert rec["stale"] is True
    with pytest.raises(project.ProjectError):
        revision.apply_doc_revision(d, REL, {})


def _write_legacy(d, rel, base_text, new_text):
    """直接寫一份舊版（未淨化）修訂 JSON，模擬修正前留下的 pending。"""
    p = revision.doc_revision_path(d, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    rec = {"kind": "doc", "rel": rel, "base_hash": goals.text_hash(base_text),
           "base_text": base_text, "new_text": new_text, "notes": "", "report": "",
           "created": 1, "provider": "test"}
    with open(p, "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False)


def test_save_doc_revision_unwraps_file_block_and_drops_report(tmp_path):
    d = _book(tmp_path)
    base = project.read_text(layout.path(d, REL))
    out = (
        "---\ntype: story-core\nstatus: approved\n---\n\n# 故事核心\n\n（重貼的原稿）\n\n"
        "<<<檔案 %s>>>\n%s\n<<<結束>>>\n<<<匯報>>>\n已依要求修訂。\n" % (REL, NEW)
    )
    revision.save_doc_revision(d, REL, base, out, "改一句", "", "test")
    rec = revision.load_doc_revision(d, REL)
    assert rec["new_text"] == NEW
    assert "<<<" not in rec["new_text"]


def test_save_doc_revision_ignores_other_file_blocks(tmp_path):
    d = _book(tmp_path)
    base = project.read_text(layout.path(d, REL))
    out = (
        "<<<檔案 %s>>>\n%s\n<<<結束>>>\n"
        "<<<追加 bible/glossary.md>>>\n| 新詞 | 人物 | 說明 | |\n<<<結束>>>\n"
        "<<<檔案 bible/style.md>>>\n不屬於這份文件\n<<<結束>>>\n"
        "<<<匯報>>>\n修好了。\n"
    ) % (REL, NEW)
    rec = revision.save_doc_revision(d, REL, base, out, "", "", "test")
    assert rec["new_text"] == NEW
    assert "追加" not in rec["new_text"] and "bible/style.md" not in rec["new_text"]


def test_sanitize_doc_text_uses_unique_basename_and_rejects_leaks():
    assert revision.sanitize_doc_text(REL, "<<<檔案 ./bible/story-core.md>>>\n修訂本體\n<<<結束>>>") == "修訂本體\n"
    with pytest.raises(project.ProjectError):
        revision.sanitize_doc_text(REL, "<<<檔案 bible/style.md>>>\n別的文件\n<<<結束>>>")
    leaked = ("<<<檔案 %s>>>\n修訂本體\n<<<追加 bible/glossary.md>>>\n| 新詞 | 人物 | 說明 | |\n<<<結束>>>" % REL)
    with pytest.raises(project.ProjectError):
        revision.sanitize_doc_text(REL, leaked)
    with pytest.raises(project.ProjectError):
        revision.sanitize_doc_text(REL, "修訂本體\n<<<結束>>>")


def test_sanitize_doc_text_accepts_trailing_text_after_closer():
    out = "<<<檔案 %s>>>\n修訂本體\n<<<結束>>>附帶說明" % REL
    assert revision.sanitize_doc_text(REL, out) == "修訂本體\n"


def test_load_doc_revision_cleans_legacy_envelope(tmp_path):
    d = _book(tmp_path)
    base = project.read_text(layout.path(d, REL))
    legacy = (
        "---\ntype: story-core\nstatus: approved\n---\n\n# 原稿\n\n"
        "<<<檔案 %s>>>\n%s\n<<<結束>>>" % (REL, NEW)
    )
    _write_legacy(d, REL, base, legacy)
    rec = revision.load_doc_revision(d, REL)
    assert rec is not None
    assert rec["new_text"] == NEW
    assert "<<<" not in rec["new_text"]
    changes = [b for b in rec["blocks"] if b["type"] == "change"]
    assert any("新的一句話" in p for b in changes for p in b.get("new", []))
    assert not any("<<<" in p for b in changes for p in b.get("new", []))


def test_apply_doc_revision_refuses_markers_in_base_text(tmp_path):
    d = _book(tmp_path)
    base = project.read_text(layout.path(d, REL)) + "\n<<<結束>>>\n"
    _w(d, REL, base)
    new_text = base.replace("舊的主角", "新的主角")
    _write_legacy(d, REL, base, new_text)
    before = project.read_text(layout.path(d, REL))
    with pytest.raises(project.ProjectError):
        revision.apply_doc_revision(d, REL, {})
    assert project.read_text(layout.path(d, REL)) == before
    assert revision.load_doc_revision(d, REL) is not None   # 沒被捨棄
    bak = layout.path(d, layout.STUDIO_BACKUP)
    assert not os.path.isdir(bak) or not os.listdir(bak)


def test_discard_moves_to_backup_and_pending_list(tmp_path):
    d = _book(tmp_path)
    base = project.read_text(layout.path(d, REL))
    revision.save_doc_revision(d, REL, base, base.replace("舊的主角", "新的主角"), "n", "", "test")
    pend = revision.pending_doc_revisions(d)
    assert [x["rel"] for x in pend] == [REL]
    dst = revision.discard_doc_revision(d, REL)
    assert dst and os.path.isfile(dst)
    assert revision.load_doc_revision(d, REL) is None
    assert revision.pending_doc_revisions(d) == []
