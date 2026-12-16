# -*- coding: utf-8 -*-
"""測試開書訪談題庫（setup_rounds）三語結構與選項 ID 對齊。"""
import unittest

from studio.prompts import en, ja, zh_TW


class TestSetupRoundsParity(unittest.TestCase):
    def test_setup_rounds_three_language_parity(self):
        langs = [zh_TW.T["setup_rounds"], en.T["setup_rounds"], ja.T["setup_rounds"]]
        shapes = []
        for rounds in langs:
            shapes.append([
                (r["round"], r["optional"], [(q["key"], [o["id"] for o in q["options"]]) for q in r["questions"]])
                for r in rounds
            ])
        self.assertEqual(shapes[0], shapes[1])
        self.assertEqual(shapes[0], shapes[2])
        # 確認擴充後總題數為 17 題（6 + 4 + 7，第一輪含故事 DNA 與終局改觀兩題）
        self.assertEqual(sum(len(r["questions"]) for r in langs[0]), 17)


if __name__ == "__main__":
    unittest.main()


class TestRunSpecGateRegression(unittest.TestCase):
    def test_run_spec_confirm_edit_then_ok_no_nameerror(self):
        import tempfile
        from types import SimpleNamespace
        from studio import context, native_files

        answers = iter(["偵探推理風", "確認，寫進檔案"])
        calls = []

        class FakeJob:
            book_id = "test_book"
            result = ""

            def emit(self, *a, **kw):
                pass

            def ask(self, prompt, options=None, allow_text=True):
                return next(answers)

        class FakeCtx:
            def __init__(self, book):
                self.book = book
                self.plugin_dir = ""
                self.prov = {"type": "openai"}
                self.opts = {}
                self.job = FakeJob()
                self.truncated = False
                self.after_files = None
                self.saved_msgs = None

            def budget(self, reserve):
                return 8000

            def call(self, msgs, max_tokens=4000, label="", stage="plan"):
                calls.append((label, msgs[-1]["content"]))
                if len(calls) == 1:
                    return "這是第一版提案。"
                return "<<<檔案 outline/volumes/vol-02.md>>>\n---\ntype: volume-outline\n---\n第2卷內容\n<<<結束>>>\n\n已依要求改為偵探推理風。"

            def save_messages(self, msgs, extra):
                self.saved_msgs = msgs

        with tempfile.TemporaryDirectory() as td:
            c = FakeCtx(td)

            def fake_spec(ctx, params):
                return ("第2卷卷綱草稿", "寫第2卷", context.Pack(4000), True)

            native_files.run_spec(c, {}, fake_spec, "sys")
            self.assertEqual(len(calls), 2)
            self.assertIn("偵探推理風", calls[1][1])
            self.assertIn("outline/volumes/vol-02.md", c.job.result)


class TestSetupFlowFilled(unittest.TestCase):
    def test_filled_strips_leftover_html_comments(self):
        from studio import setup_flow
        # 只有範本註解、沒有實質內容 → False
        tpl_only = "---\ntype: story-core\n---\n# 故事核心\n<!-- 請填寫主角目標 -->\n"
        self.assertFalse(setup_flow._filled(tpl_only, 120))
        # 已有足夠實質內容，即使殘留一行未刪的範本註解 → True
        rich = "---\ntype: story-core\n---\n# 故事核心\n" + ("主角要在蒸汽與修仙交會的世界裡揭開舊秩序的真相並建立新文明。" * 6) + "\n<!-- 待補充細節 -->\n"
        self.assertTrue(setup_flow._filled(rich, 120))


class TestWorkflowFeedbackGuards(unittest.TestCase):
    def test_apply_blocks_rejects_single_file_collection_paths(self):
        import os
        import tempfile
        from studio import native_files

        with tempfile.TemporaryDirectory() as td:
            done, skipped = native_files.apply_blocks(
                td,
                [
                    ("bible/characters.md", "# 角色總表\n- 主角"),
                    ("bible/factions.md", "# 勢力總表"),
                    ("bible/world.md", "# 世界觀總表"),
                    ("bible/characters/林默.md", "---\ntype: character\n---\n# 林默\n"),
                ],
                [],
            )
            self.assertEqual(len(done), 1)
            self.assertIn("bible/characters/林默.md", done[0])
            self.assertEqual(len(skipped), 3)
            self.assertFalse(os.path.exists(os.path.join(td, "bible", "characters.md")))
            self.assertTrue(os.path.isfile(os.path.join(td, "bible", "characters", "林默.md")))

    def test_run_spec_gate_allows_more_than_two_edit_rounds(self):
        import tempfile
        from studio import context, native_files

        answers = iter(["調整一", "調整二", "調整三", "確認，寫進檔案"])
        calls = []

        class FakeJob:
            book_id = "test_book"
            result = ""

            def emit(self, *a, **kw):
                pass

            def ask(self, prompt, options=None, allow_text=True):
                return next(answers)

        class FakeCtx:
            def __init__(self, book):
                self.book = book
                self.plugin_dir = ""
                self.prov = {"type": "openai"}
                self.opts = {}
                self.job = FakeJob()
                self.truncated = False
                self.after_files = None

            def budget(self, reserve):
                return 8000

            def call(self, msgs, max_tokens=4000, label="", stage="plan"):
                calls.append(label)
                if len(calls) < 4:
                    return "第 %d 版提案。" % len(calls)
                return "<<<檔案 outline/book-outline.md>>>\n---\ntype: book-outline\n---\n最終全書大綱\n<<<結束>>>\n\n已更新。"

            def save_messages(self, msgs, extra):
                pass

        with tempfile.TemporaryDirectory() as td:
            c = FakeCtx(td)
            native_files.run_spec(c, {}, lambda ctx, p: ("全書大綱", "寫大綱", context.Pack(4000), True), "sys")
            self.assertEqual(len(calls), 4)
            self.assertIn("outline/book-outline.md", c.job.result)

    def test_reply_files_notes_when_no_files_modified(self):
        import tempfile
        from types import SimpleNamespace
        from studio import native_files, prompts

        prompts.set_lang("zh-TW")
        with tempfile.TemporaryDirectory() as td:
            c = SimpleNamespace(book=td)
            res = native_files.reply_files(c, "這個方向不錯，我們可以把第二卷改成海戰。")
            self.assertIn("沒有修改任何檔案", res)

    def test_chapter_cards_injects_no_bible_guard_when_characters_empty(self):
        import tempfile
        from types import SimpleNamespace
        from studio import native_files, prompts

        prompts.set_lang("zh-TW")
        with tempfile.TemporaryDirectory() as td:
            c = SimpleNamespace(
                book=td,
                plugin_dir="",
                prov={"type": "openai", "max_output": 8192, "context_tokens": 32768},
                opts={},
                budget=lambda reserve: 16000,
            )
            _, task, _, _ = native_files.spec_chapter_cards(c, {"from": 1, "to": 10})
            self.assertIn("嚴格沿用卷綱", task)
