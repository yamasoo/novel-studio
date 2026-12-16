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

    def test_approve_written_matches_done_with_textguard_suffix(self):
        from studio import native_files
        with tempfile.TemporaryDirectory() as book:
            _write(book, "CLAUDE.md", "# 測試\n")
            _write(book, layout.STORY_CORE, "---\ntype: story-core\nstatus: draft\n---\n核心故事內容足夠長。")
            native_files._approve_written(book, ["更新 bible/story-core.md（標點 1 處）"], layout.STORY_CORE, "concept")
            fm, _ = project.split_frontmatter(project.read_text(layout.path(book, layout.STORY_CORE)))
            self.assertEqual(fm.get("status"), "approved")
            self.assertIn("concept", setup_flow._progress_done(book))

    def test_legacy_book_with_draft_core_does_not_regress_next_step(self):
        with tempfile.TemporaryDirectory() as book:
            _write(book, "CLAUDE.md", "# 舊書\n")
            _write(book, layout.STORY_CORE, "---\ntype: story-core\nstatus: draft\n---\n" + ("故事核心內容" * 40))
            _write(book, layout.BOOK_OUTLINE, "---\ntype: book-outline\nstatus: draft\n---\n" + ("全書大綱內容" * 120))
            _write(book, "outline/volumes/vol-01.md", "---\ntype: volume-outline\ntitle: 第一卷\nchapter_range: [1, 10]\nstatus: approved\n---\n" + ("卷綱" * 80))
            for n in range(1, 11):
                _write(book, "outline/chapters/ch-%04d.md" % n, "---\nstatus: approved\n---\n章綱")
            for n in range(1, 4):
                _write(book, "manuscript/ch-%04d.md" % n, "# 第%d章\n正文" % n)
            _write(book, "candidates/ch-0004.md", "# 第4章\n候選稿")
            # 舊書已有正文、無 setup-progress.json：不可退回 concept，應優先審閱第 4 章候選稿
            self.assertTrue(setup_flow.steps(book)[1]["done"])
            self.assertTrue(setup_flow.steps(book)[2]["done"])
            nxt = setup_flow.next_step(book)
            self.assertEqual(nxt["id"], "review_candidate")
            self.assertEqual(nxt["prefill"]["chapter"], 4)
            # P1-2：即使之後觸發 record_done("volume") 寫出 progress 檔，舊書的 draft 核心與大綱仍不可倒退
            setup_flow.record_done(book, "volume")
            self.assertTrue(setup_flow.steps(book)[1]["done"])
            self.assertTrue(setup_flow.steps(book)[2]["done"])
            self.assertEqual(setup_flow.next_step(book)["id"], "review_candidate")

    def test_apply_revision_preserves_volume_checked_and_en_ja_drift_heads(self):
        with tempfile.TemporaryDirectory() as book:
            _write(book, "CLAUDE.md", "# 測試\n")
            _write(book, "outline/volumes/vol-01.md", (
                "---\ntype: volume-outline\ntitle: 第一卷\nchapter_range: [1, 10]\nstatus: approved\nvolume_checked: true\n---\n# 舊卷綱\n"
            ))
            _write(book, "outline/drafts/vol-01.revision.md", (
                "---\ntype: volume-outline\ntitle: 第一卷\nchapter_range: [1, 10]\nstatus: draft\n---\n# 新卷綱\n"
            ))
            volume.apply_revision(book, 1)
            fm, _ = project.split_frontmatter(project.read_text(layout.path(book, "outline/volumes/vol-01.md")))
            self.assertEqual(str(fm.get("volume_checked")).lower(), "true")

            # en / ja 舊體檢標題也能識別
            _write(book, "outline/volumes/vol-02.md", "---\nchapter_range: [11, 20]\n---\n## Volume outline update (check of chapters 11–20)\n")
            self.assertTrue(setup_flow._volume_checked(book, {"rel": "outline/volumes/vol-02.md", "lo": 11, "hi": 20}))
            _write(book, "outline/volumes/vol-03.md", "---\nchapter_range: [21, 30]\n---\n## 巻プロットの更新（第21–30章のチェック）\n")
            self.assertTrue(setup_flow._volume_checked(book, {"rel": "outline/volumes/vol-03.md", "lo": 21, "hi": 30}))

    def test_outline_sync_dedups_en_ja_template_keys(self):
        with tempfile.TemporaryDirectory() as book:
            _write(book, "CLAUDE.md", "# Test\n")
            _write(book, "book.json", '{"format_version": 3, "title": "Test", "lang": "en"}')
            _write(book, layout.BOOK_OUTLINE, (
                "---\ntype: book-outline\nstatus: approved\n---\n\n"
                "# Book outline\n\n## Volumes\n\n### Volume 1: Start\n\n"
                "- Length: chapters 1-10\n"
                "- Volume goal: Survive\n"
                "- Main opponent: Guild\n"
                "- Change by the end of the volume: Lost badge\n"
            ))
            _write(book, "outline/drafts/vol-01.md", (
                "---\ntype: volume-outline\ntitle: Start\nchapter_range: [1, 10]\nstatus: draft\n---\n"
                "## Volume contract\n"
                "- The lead's goal this volume: Survive\n"
                "- Opponent this volume: Guild\n"
                "- Irreversible shift at volume end: Lost badge\n"
            ))
            volume.adopt(book, 1)
            outline = project.read_text(layout.path(book, layout.BOOK_OUTLINE))
            self.assertEqual(outline.count("Survive"), 1)
            self.assertEqual(outline.count("Guild"), 1)
            self.assertEqual(outline.count("Lost badge"), 1)

    def test_chapter_cards_gate_skip_does_not_autofill(self):
        from studio import native_files, prompts
        with tempfile.TemporaryDirectory() as book:
            _write(book, "CLAUDE.md", "# 測試\n")
            _write(book, "outline/chapters/ch-0001.md", "---\nstatus: approved\n---\n既有第一章")

            class _Job:
                def __init__(self):
                    self.status = "running"
                    self.result = ""
                def ask(self, *a, **k):
                    return prompts.pack("zh-TW")["gate_option_skip"]
                def emit(self, *a, **k):
                    pass
                def save(self):
                    pass

            class _Ctx:
                def __init__(self):
                    self.job = _Job()
                    self.book = book
                    self.prov = {"type": "openai", "max_output": 4096}
                    self.truncated = False
                    self.calls = 0
                    self.plugin_dir = ""
                    self.home = "."
                    self.opts = {}
                def budget(self, n):
                    return 8000
                def call(self, msgs, **kw):
                    self.calls += 1
                    return "提案總覽：第1–3章"
                def save_messages(self, *a, **k):
                    pass

            ctx = _Ctx()
            native_files.run_chapter_cards(ctx, {"from": 1, "to": 3}, "sys")
            self.assertEqual(ctx.calls, 1)
            self.assertFalse(os.path.isfile(layout.path(book, "outline/chapters/ch-0002.md")))
            self.assertFalse(os.path.isfile(layout.path(book, "outline/chapters/ch-0003.md")))

    def test_contract_ensure_detects_character_state_change(self):
        with tempfile.TemporaryDirectory() as book:
            _write(book, "CLAUDE.md", "# 測試\n")
            _write(book, "tracking/characters/主角.md", "---\nname: 主角\nlast_appearance: 第001章\n---\n狀態一\n")
            self.assertEqual(contract.ensure(book), layout.CONTRACT)
            self.assertIsNone(contract.ensure(book))
            _write(book, "tracking/characters/主角.md", "---\nname: 主角\nlast_appearance: 第001章\n---\n受傷\n")
            self.assertEqual(contract.ensure(book), layout.CONTRACT)

    def test_act_write_rebuilds_contract_before_first_llm_call(self):
        """P1-1 鑑別力測試：用 spy 驗證 native.act_write 在第一次 c.call 之前實際執行 contract.ensure 並更新磁碟合約。"""
        from unittest import mock
        from studio import native
        with tempfile.TemporaryDirectory() as book:
            _write(book, "CLAUDE.md", "# 測試\n")
            _write(book, "outline/chapters/ch-0001.md", "---\nstatus: approved\n---\n# 第1章 停電\n## 情節點\n- 電梯停電\n")
            _write(book, "tracking/foreshadowing.md", (
                "---\ntype: foreshadowing\n---\n"
                "| 編號 | 內容 | 埋設章 | 預計回收 | 最後提及 | 狀態 | 重要度 |\n"
                "|---|---|---|---|---|---|---|\n"
                "| F001 | 舊伏筆 | 第001章 | 第010章 | 第001章 | 已埋 | 高 |\n"
            ))
            contract.ensure(book)
            # 改寫伏筆表新增 F009，但不手動呼叫 contract.ensure
            _write(book, "tracking/foreshadowing.md", (
                "---\ntype: foreshadowing\n---\n"
                "| 編號 | 內容 | 埋設章 | 預計回收 | 最後提及 | 狀態 | 重要度 |\n"
                "|---|---|---|---|---|---|---|\n"
                "| F001 | 舊伏筆 | 第001章 | 第010章 | 第001章 | 已埋 | 高 |\n"
                "| F009 | 神祕通行證 | 第001章 | 第010章 | 第001章 | 已埋 | 高 |\n"
            ))
            order = []
            real_ensure = contract.ensure

            def spy_ensure(b, *a, **kw):
                order.append("ensure")
                return real_ensure(b, *a, **kw)

            class _Job:
                def __init__(self):
                    self.status = "running"
                    self.result = ""
                def emit(self, *a, **k):
                    pass

            class _Ctx:
                def __init__(self):
                    self.job = _Job()
                    self.book = book
                    self.plugin_dir = ""
                    self.home = "."
                    self.prov = {"type": "openai", "max_output": 4096}
                    self.opts = {"reconcile_before_write": False, "goal_check_after_write": False, "recall": False, "style_retry": False}
                    self.truncated = False
                    self.checker = type("_Chk", (), {
                        "fix_punct": staticmethod(lambda t: (t, 0)),
                        "load_whitelist": staticmethod(lambda b: set()),
                        "check_file": staticmethod(lambda p, w: {"問題": [], "總數": 0, "中文字數": 10}),
                    })()
                def sys(self):
                    return "sys"
                def budget(self, n):
                    return 8000
                def call(self, msgs, **kw):
                    order.append("call")
                    return "# 第1章 停電\n正文內容。\n<<<匯報>>>\n完成。"
                def save_messages(self, *a, **k):
                    pass

            with mock.patch.object(contract, "ensure", side_effect=spy_ensure):
                native.act_write(_Ctx(), {"from": 1, "to": 1})
            self.assertEqual(order[:2], ["ensure", "call"])
            self.assertIn("F009", project.read_text(layout.path(book, layout.CONTRACT)))

    def test_three_lang_climax_payoff_dedup_and_corrupt_progress_and_antagonist(self):
        # 1. 反派納入 KEEP_ROLES（第 3 期文學）
        self.assertIn("反派", drift.KEEP_ROLES)

        # 2. 三語 climax/payoff 去重（zh-TW / en / ja 均不重複插入）
        cases = [
            ("zh-TW", "### 第一卷：起點\n- 篇幅：第1～10章\n- 卷末大高潮：逃出電梯\n",
             "## 卷契約\n- 卷末兌現：逃出電梯\n", "卷末兌現"),
            ("en", "### Volume 1: Start\n- Length: chapters 1-10\n- Big climax at the end: Escape\n",
             "## Volume contract\n- Payoff at the end: Escape\n", "Payoff at the end"),
            ("ja", "### 第一巻：始まり\n- 分量：第1～10章\n- 巻末の大きな山場：脱出\n",
             "## 巻の約束\n- 巻末のカタルシス：脱出\n", "巻末のカタルシス"),
        ]
        for lang, vol_sec, draft_body, dup_key in cases:
            with tempfile.TemporaryDirectory() as book:
                _write(book, "CLAUDE.md", "# T\n")
                _write(book, "book.json", '{"format_version": 3, "title": "T", "lang": "%s"}' % lang)
                head = {"zh-TW": "## 分卷", "en": "## Volumes", "ja": "## 巻構成"}[lang]
                _write(book, layout.BOOK_OUTLINE, "---\ntype: book-outline\nstatus: approved\n---\n\n%s\n\n%s" % (head, vol_sec))
                _write(book, "outline/drafts/vol-01.md",
                       "---\ntype: volume-outline\ntitle: V1\nchapter_range: [1, 10]\nstatus: draft\n---\n%s" % draft_body)
                volume.adopt(book, 1)
                out = project.read_text(layout.path(book, layout.BOOK_OUTLINE))
                self.assertNotIn(dup_key, out, msg=lang)

        # 3. 損壞進度檔（壞 JSON 與非 dict JSON）不拋錯、自動備份且舊書不倒退
        with tempfile.TemporaryDirectory() as book:
            _write(book, "CLAUDE.md", "# 舊書\n")
            _write(book, layout.STORY_CORE, "---\ntype: story-core\nstatus: draft\n---\n" + ("故事核心內容" * 40))
            _write(book, "manuscript/ch-0001.md", "# 第1章\n正文")
            _write(book, setup_flow.PROGRESS_FILE, "[1, 2, 3]")
            self.assertTrue(setup_flow.steps(book)[1]["done"])
            self.assertTrue(os.path.isfile(layout.path(book, setup_flow.PROGRESS_FILE + ".corrupt")))

        # 4. volume.next_start 忽略「幕」
        with tempfile.TemporaryDirectory() as book:
            _write(book, "CLAUDE.md", "# T\n")
            _write(book, "outline/volumes/vol-01.md", "---\ntype: volume-outline\nchapter_range: [1, 10]\nstatus: approved\n---\n卷")
            _write(book, "outline/volumes/act-01.md", "---\ntype: volume-outline\nchapter_range: [1, 30]\nstatus: approved\n---\n幕")
            self.assertEqual(volume.next_start(book), 11)

    def test_backup_same_second_no_collision_and_corrupt_json_guards(self):
        from studio import goals, revision, tracking
        with tempfile.TemporaryDirectory() as book:
            src = _write(book, "outline/book.md", "第一行\n第二行\n")
            b1 = tracking.backup(book, src, "測試")
            b2 = tracking.backup(book, src, "測試")
            self.assertNotEqual(b1, b2)
            self.assertTrue(os.path.isfile(b1) and os.path.isfile(b2))
            with open(b1, "rb") as f:
                self.assertNotIn(b"\r\n", f.read())

            # 壞 JSON 與非物件 JSON 均安全回 None 不炸
            _write(book, layout.STUDIO_CHECK + "/ch-0001.json", "{broken")
            self.assertIsNone(goals.load(book, 1))
            _write(book, layout.STUDIO_REVIEW + "/ch-0001.json", "[1, 2]")
            self.assertIsNone(revision.load_review(book, 1))
            _write(book, layout.STUDIO_REVISIONS + "/ch-0001.json", '{"partial": true}')
            self.assertIsNone(revision.load_revision(book, 1))


    def test_apply_revision_respects_explicit_false_and_volume_checked_heading_only(self):
        with tempfile.TemporaryDirectory() as book:
            _write(book, "CLAUDE.md", "# 測試\n")
            _write(book, "outline/volumes/vol-01.md", (
                "---\ntype: volume-outline\ntitle: 第一卷\nchapter_range: [1, 10]\nstatus: approved\nvolume_checked: true\n---\n# 舊卷綱\n"
            ))
            _write(book, "outline/drafts/vol-01.revision.md", (
                "---\ntype: volume-outline\ntitle: 第一卷\nchapter_range: [1, 10]\nstatus: draft\nvolume_checked: false\n---\n# 新卷綱\n"
            ))
            volume.apply_revision(book, 1)
            fm, _ = project.split_frontmatter(project.read_text(layout.path(book, "outline/volumes/vol-01.md")))
            self.assertEqual(str(fm.get("volume_checked")).lower(), "false")

            # 正文註記提到關鍵字（非標題行）不可誤判為已體檢
            _write(book, "outline/volumes/vol-02.md", "---\nchapter_range: [11, 20]\n---\n# 第二卷\n註記：之後要記得做卷綱更新（第11–20章）。\n")
            self.assertFalse(setup_flow._volume_checked(book, {"rel": "outline/volumes/vol-02.md", "lo": 11, "hi": 20}))




if __name__ == "__main__":
    unittest.main()
