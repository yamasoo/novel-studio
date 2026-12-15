# -*- coding: utf-8 -*-
"""上游內容雜湊 / stale / 孤兒章綱 / 章綱狀態機（Block 1）。"""
import os

import unittest

try:
    import pytest
except ImportError:
    raise unittest.SkipTest("這一組測試需要 pytest（tmp_path fixture）")

from studio import cards, layout, project, upstream


def _w(d, rel, text):
    p = layout.path(d, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)


def _book(tmp_path):
    d = str(tmp_path)
    _w(d, layout.STORY_CORE, "---\ntype: story-core\n---\n\n# 故事核心\n\n- 主角想要活著下樓\n")
    _w(d, layout.BOOK_OUTLINE, "---\ntype: book-outline\n---\n\n# 全書大綱\n\n## 總覽\n\n- 三卷\n")
    _w(d, layout.OUTLINE_VOLUME_ONE, "---\ntype: volume-outline\nchapter_range: [1, 10]\nstatus: approved\n---\n\n# 卷綱：第一卷\n\n## 卷契約\n\n- 目標\n")
    _w(d, layout.GLOSSARY, "---\ntype: glossary\n---\n\n# 名詞表\n")
    _w(d, layout.CHARACTERS + "/林晚.md", "---\ntype: character\nname: 林晚\nstatus: canon\n---\n\n# 林晚\n\n## 一句話\n\n- 維修工\n")
    _w(d, layout.CHAPTER_CARDS + "/ch-0001.md", "---\ntype: chapter-card\nchapter: 1\ntitle: 停電\nstatus: draft\n---\n\n# 第1章 停電\n\n## 情節點\n1. 開場\n")
    return d


def test_legacy_without_hash_not_stale(tmp_path):
    d = _book(tmp_path)
    r = upstream.check(d, layout.STORY_CORE)
    assert r["stale"] is False and r["recorded"] == ""
    r = upstream.check(d, layout.CHAPTER_CARDS + "/ch-0001.md")
    assert r["stale"] is False       # 沒有 upstream_hash：不算 stale
    assert r["current"]


def test_story_core_edit_makes_outline_stale_but_not_itself(tmp_path):
    d = _book(tmp_path)
    assert upstream.stamp(d, layout.BOOK_OUTLINE) is True
    assert upstream.check(d, layout.BOOK_OUTLINE)["stale"] is False
    _w(d, layout.STORY_CORE, "---\ntype: story-core\n---\n\n# 故事核心\n\n- 主角想要救出所有人\n")
    r = upstream.check(d, layout.BOOK_OUTLINE)
    assert r["stale"] is True
    assert upstream.check(d, layout.STORY_CORE)["stale"] is False


def test_volume_settings_card_chain(tmp_path):
    d = _book(tmp_path)
    for rel in (layout.OUTLINE_VOLUME_ONE, layout.CHARACTERS + "/林晚.md", layout.CHAPTER_CARDS + "/ch-0001.md"):
        assert upstream.stamp(d, rel) is True
        assert upstream.check(d, rel)["stale"] is False
    # 改故事核心 → 卷綱、設定、章綱全部 stale
    _w(d, layout.STORY_CORE, "---\ntype: story-core\n---\n\n# 故事核心\n\n- 改了\n")
    for rel in (layout.OUTLINE_VOLUME_ONE, layout.CHARACTERS + "/林晚.md", layout.CHAPTER_CARDS + "/ch-0001.md"):
        assert upstream.check(d, rel)["stale"] is True, rel


def test_settings_edit_makes_card_stale_but_not_volume(tmp_path):
    d = _book(tmp_path)
    for rel in (layout.OUTLINE_VOLUME_ONE, layout.CHARACTERS + "/林晚.md", layout.CHAPTER_CARDS + "/ch-0001.md"):
        upstream.stamp(d, rel)
    _w(d, layout.CHARACTERS + "/林晚.md", "---\ntype: character\nname: 林晚\nstatus: canon\n---\n\n# 林晚\n\n## 一句話\n\n- 換了職業\n")
    assert upstream.check(d, layout.CHAPTER_CARDS + "/ch-0001.md")["stale"] is True
    assert upstream.check(d, layout.OUTLINE_VOLUME_ONE)["stale"] is False


def test_ack_clears_stale_and_backs_up(tmp_path):
    d = _book(tmp_path)
    rel = layout.BOOK_OUTLINE
    upstream.stamp(d, rel)
    _w(d, layout.STORY_CORE, "---\ntype: story-core\n---\n\n# 故事核心\n\n- 改了\n")
    assert upstream.check(d, rel)["stale"] is True
    res = upstream.ack(d, rel)
    assert res["stale"] is False
    bak = layout.path(d, layout.STUDIO_BACKUP)
    assert os.path.isdir(bak) and os.listdir(bak)


def test_orphan_cards_only_when_volumes_exist(tmp_path):
    d = _book(tmp_path)
    _w(d, layout.CHAPTER_CARDS + "/ch-0002.md", "---\ntype: chapter-card\nchapter: 2\nstatus: draft\n---\n\n# 第2章\n")
    assert upstream.orphans(d) == []      # 第2章在卷綱 1–10 內
    _w(d, layout.CHAPTER_CARDS + "/ch-0012.md", "---\ntype: chapter-card\nchapter: 12\nstatus: draft\n---\n\n# 第12章\n")
    o = upstream.orphans(d)
    assert [x["no"] for x in o] == [12]
    # 沒有卷綱就不算孤兒
    os.remove(layout.path(d, layout.OUTLINE_VOLUME_ONE))
    assert upstream.orphans(d) == []


def test_card_status_machine_and_backup_remove(tmp_path):
    d = _book(tmp_path)
    rel = layout.CHAPTER_CARDS + "/ch-0001.md"
    assert cards.is_card(rel) and not cards.is_card(layout.REVERSE_CARDS + "/ch-0001.md")
    r = cards.approve(d, [1])
    assert r["approved"] == [1] and r["missing"] == []
    fm, _ = project.split_frontmatter(project.read_text(layout.path(d, rel)))
    assert fm.get("status") == "approved"
    assert fm.get("upstream_hash")
    assert cards.mark_written(d, 1) == rel
    fm, _ = project.split_frontmatter(project.read_text(layout.path(d, rel)))
    assert fm.get("status") == "written"
    # 孤兒移除：先備份再刪
    _w(d, layout.CHAPTER_CARDS + "/ch-0012.md", "---\ntype: chapter-card\nchapter: 12\nstatus: draft\n---\n\n# 第12章\n")
    out = cards.move_to_backup(d, 12)
    assert not os.path.exists(layout.path(d, layout.CHAPTER_CARDS + "/ch-0012.md"))
    assert os.path.isfile(layout.path(d, out["backup"]))


def test_stamp_text_keeps_other_frontmatter(tmp_path):
    d = _book(tmp_path)
    text = project.read_text(layout.path(d, layout.CHAPTER_CARDS + "/ch-0001.md"))
    new = upstream.stamp_text(d, layout.CHAPTER_CARDS + "/ch-0001.md", text)
    assert new != text and "upstream_hash:" in new
    fm, body = project.split_frontmatter(new)
    assert fm.get("status") == "draft" and "第1章" in body
