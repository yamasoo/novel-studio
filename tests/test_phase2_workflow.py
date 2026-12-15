# -*- coding: utf-8 -*-
"""第 2 期開書與修改流程（P1）回歸測試。"""
import os
import tempfile
import unittest

from studio import contract, drift, layout, project, runner, setup_flow, volume


def _write(book, rel, text):
    p = layout.path(book, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return p


class TestPhase2Workflow(unittest.TestCase):
    def test_cn_int_handles_twenty(self):
        self.assertEqual(volume._cn_int("一"), 1)
        self.assertEqual(volume._cn_int("兩"), 2)
        self.assertEqual(volume._cn_int("十"), 10)
        self.assertEqual(volume._cn_int("十二"), 12)
        self.assertEqual(volume._cn_int("二十"), 20)
        self.assertEqual(volume._cn_int("二十一"), 21)

    def test_volume_adopt_validates_range_and_overlap_and_dedups_outline(self):
        with tempfile.TemporaryDirectory() as book:
            _write(book, "CLAUDE.md", "# 測試\n")
            _write(book, layout.BOOK_OUTLINE, (
                "---\ntype: book-outline\nstatus: approved\n---\n\n"
                "# 全書大綱\n\n## 分卷\n\n### 第一卷：起點\n\n"
                "- 篇幅：第1～10章\n"
                "- 目標：活著離開\n"
                "- 對手：工會\n"
            ))
            # 1. 反向範圍 [20, 12] 必須拒絕
            _write(book, "outline/drafts/vol-01.md", (
                "---\ntype: volume-outline\ntitle: 第一卷\nchapter_range: [20, 12]\nstatus: draft\n---\n"
                "## 卷契約\n- 主角本卷目標：活著離開\n"
            ))
            with self.assertRaises(project.ProjectError):
                volume.adopt(book, 1)

            # 2. 合法範圍 [1, 10] 成功採用，同步大綱不重複插入「主角本卷目標／本卷對手」且補上卷綱連結
            _write(book, "outline/drafts/vol-01.md", (
                "---\ntype: volume-outline\ntitle: 第一卷\nchapter_range: [1, 10]\nstatus: draft\n---\n"
                "## 卷契約\n"
                "- 主角本卷目標：活著離開\n"
                "- 本卷對手：工會\n"
                "- 卷末不可逆變化：主角失去維修權限\n"
            ))
            res = volume.adopt(book, 1)
            self.assertEqual(res["rel"], "outline/volumes/vol-01.md")
            outline = project.read_text(layout.path(book, layout.BOOK_OUTLINE))
            self.assertEqual(outline.count("活著離開"), 1)
            self.assertIn("卷末不可逆變化", outline)
            self.assertIn("outline/volumes/vol-01.md", outline)

            # 3. 與既有第 1 卷重疊 [8, 15] 必須拒絕
            _write(book, "outline/drafts/vol-02.md", (
                "---\ntype: volume-outline\ntitle: 第二卷\nchapter_range: [8, 15]\nstatus: draft\n---\n"
                "## 卷契約\n- 目標：反擊\n"
            ))
            with self.assertRaises(project.ProjectError):
                volume.adopt(book, 2)

    def test_drift_apply_plan_marks_volume_checked_frontmatter(self):
        with tempfile.TemporaryDirectory() as book:
            _write(book, "CLAUDE.md", "# 測試\n")
            _write(book, "outline/volumes/vol-01.md", (
                "---\ntype: volume-outline\ntitle: 第一卷\nchapter_range: [1, 10]\nstatus: approved\n---\n\n# 卷綱\n"
            ))
            vol = {"rel": "outline/volumes/vol-01.md", "lo": 1, "hi": 10}
            self.assertFalse(setup_flow._volume_checked(book, vol))
            drift.apply_plan(book, 1, "# 標題\n- 調整第 9 章節奏", a=1, b=10)
            self.assertTrue(setup_flow._volume_checked(book, vol))
            fm, _ = project.split_frontmatter(project.read_text(layout.path(book, "outline/volumes/vol-01.md")))
            self.assertEqual(str(fm.get("volume_checked")).lower(), "true")

    def test_contract_ensure_rebuilds_when_character_changes(self):
        with tempfile.TemporaryDirectory() as book:
            _write(book, "CLAUDE.md", "# 測試\n")
            _write(book, "bible/characters/主角.md", "---\ntype: character\nrole: 主角\n---\n# 主角\n")
            first = contract.ensure(book)
            self.assertEqual(first, layout.CONTRACT)
            # 未改設定再呼叫一次 → None
            self.assertIsNone(contract.ensure(book))
            # 改寫角色設定檔後，即使章數沒變也應重建合約
            _write(book, "bible/characters/主角.md", "---\ntype: character\nrole: 主角\n---\n# 主角\n新增弱點\n")
            second = contract.ensure(book)
            self.assertEqual(second, layout.CONTRACT)

    def test_runner_blocks_concurrent_same_book_job(self):
        r = runner.Runner(get_config=lambda: {})
        existing = runner.Job("bookA", ".", "測試", "p")
        existing.status = "running"
        r.jobs[existing.id] = existing
        dup = runner.Job("bookA", ".", "測試2", "p2")
        with self.assertRaises(RuntimeError):
            r.start(dup)


if __name__ == "__main__":
    unittest.main()
