# -*- coding: utf-8 -*-
"""連續排章綱（chapter_cards）：自動分批、捲動上下文、截斷補排測試。"""
import os
import re
import tempfile
import unittest

from studio import actions, context, layout, native_files, project, prompts


class _FakeJob:
    def __init__(self, answers=None):
        self.status = "running"
        self.logs = []
        self.result = ""
        self._answers = list(answers or [])
        self.asks = []

    def emit(self, kind, **kw):
        if kind == "log":
            self.logs.append(kw.get("text", ""))

    def ask(self, prompt, options=None, allow_text=True):
        self.asks.append(prompt)
        return self._answers.pop(0) if self._answers else None


class _FakeCtx:
    def __init__(self, book, prov=None, responder=None, answers=None, opts=None):
        self.book = book
        self.plugin_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugin")
        self.prov = prov or {"type": "openai", "max_output": 8192, "context_tokens": 32768}
        self.job = _FakeJob(answers=answers)
        self.opts = opts or {}
        self.truncated = False
        self.calls = []
        self.saved_msgs = None
        self._responder = responder

    def budget(self, reserve=4096):
        return max(4000, int(self.prov.get("context_tokens", 32768)) - reserve)

    def call(self, msgs, max_tokens=8192, label="", stage="plan"):
        self.calls.append({"label": label, "user": msgs[-1]["content"], "max_tokens": max_tokens,
                           "roles": [m["role"] for m in msgs]})
        out, trunc = self._responder(len(self.calls), label, msgs)
        self.truncated = bool(trunc)
        return out

    def save_messages(self, msgs, meta=None):
        self.saved_msgs = msgs


def _card_block(no, title=None):
    t = title or ("第%d章標題" % no)
    return (
        "<<<檔案 %s/%s>>>\n"
        "---\nstatus: approved\ntitle: %s\ntarget_length: 3000\n---\n\n"
        "## 一句話\n第%d章主線推進。\n\n## 情節點\n1. 場景一動作。\n<<<結束>>>"
        % (layout.CHAPTER_CARDS, layout.chapter_md(no), t, no)
    )


def _make_book(root):
    for sub in (layout.CHARACTERS, layout.FACTIONS, layout.WORLD, layout.BIBLE_DRAFTS,
                layout.CHAPTER_CARDS, layout.VOLUMES_SUBDIR, layout.MANUSCRIPT,
                layout.CANDIDATES, layout.TRACKING, layout.SUMMARIES):
        os.makedirs(layout.path(root, sub), exist_ok=True)
    project.write_atomic(layout.path(root, layout.STORY_CORE), "---\nlang: zh-TW\nchapter_length: 3000\n---\n\n核心故事。\n")
    project.write_atomic(layout.path(root, layout.BOOK_OUTLINE), "# 全書大綱\n\n全書主線。\n")
    project.write_atomic(layout.path(root, layout.VOLUMES_SUBDIR, "vol-01.md"),
                         "---\nchapter_range: 1-10\n---\n# 第一卷\n\n第一卷主線事件。\n")
    project.write_atomic(layout.path(root, layout.VOLUMES_SUBDIR, "vol-02.md"),
                         "---\nchapter_range: 11-20\n---\n# 第二卷\n\n第二卷獨立支線。\n")
    project.write_atomic(layout.path(root, layout.FORESHADOWING),
                         "| 編號 | 內容 | 預計回收 | 狀態 | 最後出現 | 優先級 |\n|---|---|---|---|---|---|\n")
    project.write_atomic(layout.path(root, layout.GLOSSARY),
                         "| 名詞 | 類別 | 說明 |\n|---|---|---|\n")
    project.write_atomic(layout.path(root, layout.STATE_CARD), "# 狀態卡\n\n目前無進度。\n")
    return root


class ChapterCardsBatchTest(unittest.TestCase):
    def setUp(self):
        prompts.set_lang("zh-TW")

    @staticmethod
    def _range_from(msgs):
        m = re.search(r"本次只需輸出第(\d+)～(\d+)章", msgs[-1]["content"])
        return (int(m.group(1)), int(m.group(2))) if m else (None, None)

    def test_batch_size_adapts_to_max_output(self):
        with tempfile.TemporaryDirectory() as d:
            _make_book(d)
            c4 = _FakeCtx(d, prov={"max_output": 4096, "context_tokens": 32768})
            c8 = _FakeCtx(d, prov={"max_output": 8192, "context_tokens": 32768})
            c32 = _FakeCtx(d, prov={"max_output": 32768, "context_tokens": 65536})
            s4 = native_files._cards_batch_size(c4, d)
            s8 = native_files._cards_batch_size(c8, d)
            s32 = native_files._cards_batch_size(c32, d)
            self.assertLessEqual(s4, s8)
            self.assertLessEqual(s8, s32)
            self.assertLessEqual(s32, 8)
            # Explicit override
            self.assertEqual(native_files._cards_batch_size(c8, d, {"cards_per_call": 5}), 5)

    def test_volume_outline_prioritizes_target_volume(self):
        with tempfile.TemporaryDirectory() as d:
            _make_book(d)
            c = _FakeCtx(d)
            target, other = native_files._volume_outline_texts(c, 1, 5)
            self.assertIn("第一卷主線事件", target)
            self.assertNotIn("第二卷獨立支線", target)
            self.assertIn("第二卷獨立支線", other)

    def test_batched_auto_persists_and_feeds_previous_card(self):
        with tempfile.TemporaryDirectory() as d:
            _make_book(d)

            def responder(idx, label, msgs):
                if "1～3" in label:
                    return "\n\n".join(_card_block(n) for n in (1, 2, 3)), False
                if "4～6" in label:
                    return "\n\n".join(_card_block(n) for n in (4, 5, 6)), False
                if "7～8" in label:
                    return "\n\n".join(_card_block(n) for n in (7, 8)), False
                return "", False

            c = _FakeCtx(d, prov={"type": "openai", "max_output": 8192, "context_tokens": 32768}, responder=responder)
            native_files.run_chapter_cards(c, {"from": 1, "to": 8, "auto": True, "cards_per_call": 3}, "sys")

            self.assertEqual(len(c.calls), 3)
            # Batch 2 should receive ch-0003 card written in Batch 1 as previous chapter card
            self.assertIn("第3章主線推進", c.calls[1]["user"])
            # Batch 3 should receive ch-0006 card written in Batch 2
            self.assertIn("第6章主線推進", c.calls[2]["user"])
            for n in range(1, 9):
                _, txt = context.card_text(d, n)
                self.assertIn("第%d章主線推進" % n, txt)

    def test_truncation_auto_recovers_missing_chapters(self):
        with tempfile.TemporaryDirectory() as d:
            _make_book(d)

            def responder(idx, label, msgs):
                # Batch 1 (1..4) truncates after writing only ch 1 and ch 2
                if idx == 1:
                    return "\n\n".join(_card_block(n) for n in (1, 2)) + "\n<<<檔案 outline/chapters/ch-0003.md>>>\n未完", True
                # Recovery pass should ask for 3..4 (sub-batch size 2)
                if "3～4" in label:
                    return "\n\n".join(_card_block(n) for n in (3, 4)), False
                if "5～6" in label:
                    return "\n\n".join(_card_block(n) for n in (5, 6)), False
                return "", False

            c = _FakeCtx(d, prov={"type": "openai", "max_output": 8192, "context_tokens": 32768}, responder=responder)
            native_files.run_chapter_cards(c, {"from": 1, "to": 6, "auto": True, "cards_per_call": 4}, "sys")

            self.assertEqual(len(c.calls), 3)
            for n in range(1, 7):
                _, txt = context.card_text(d, n)
                self.assertIn("第%d章主線推進" % n, txt)

    def test_interactive_overview_confirmed_then_batched(self):
        with tempfile.TemporaryDirectory() as d:
            _make_book(d)
            P = prompts.pack("zh-TW")

            def responder(idx, label, msgs):
                if idx == 1:
                    return "| 章號 | 章名 | 一句話 |\n|---|---|---|\n| 1 | 起 | 開場 |\n| 6 | 結 | 收束 |", False
                if "1～3" in label:
                    return "\n\n".join(_card_block(n) for n in (1, 2, 3)), False
                if "4～6" in label:
                    return "\n\n".join(_card_block(n) for n in (4, 5, 6)), False
                return "", False

            c = _FakeCtx(
                d,
                prov={"type": "openai", "max_output": 8192, "context_tokens": 32768},
                responder=responder,
                answers=[P["gate_option_confirm"]],
            )
            native_files.run_chapter_cards(c, {"from": 1, "to": 6, "cards_per_call": 3}, "sys")

            self.assertEqual(len(c.job.asks), 1)
            self.assertEqual(len(c.calls), 3)
            # Confirmed overview table must be injected into each batch
            self.assertIn("| 6 | 結 | 收束 |", c.calls[1]["user"])
            self.assertIn("| 6 | 結 | 收束 |", c.calls[2]["user"])
            for n in range(1, 7):
                _, txt = context.card_text(d, n)
                self.assertIn("第%d章主線推進" % n, txt)

    def test_interactive_small_range_uses_confirmed_overview_in_fresh_pack(self):
        """1～8 章（單批）也要先總覽確認，再用全新的單次上下文寫檔，不靠多輪歷史。"""
        with tempfile.TemporaryDirectory() as d:
            _make_book(d)
            P = prompts.pack("zh-TW")

            def responder(idx, label, msgs):
                if idx == 1:
                    return "OVERVIEW_TOKEN\n| 章號 | 章名 |\n| 1 | 起 |", False
                a, b = self._range_from(msgs)
                if a is None:
                    return "", False
                return "\n\n".join(_card_block(n) for n in range(a, b + 1)), False

            c = _FakeCtx(d, prov={"type": "openai", "max_output": 32768, "context_tokens": 1000000},
                         responder=responder, answers=[P["gate_option_confirm"]])
            native_files.run_chapter_cards(c, {"from": 1, "to": 8}, "sys")
            self.assertEqual(2, len(c.calls), [x["label"] for x in c.calls])
            self.assertIn("（總覽）", c.calls[0]["label"])
            self.assertNotIn("章數較多", c.calls[0]["user"])
            self.assertEqual(["system", "user"], c.calls[1]["roles"])      # 不是多輪歷史
            self.assertIn("OVERVIEW_TOKEN", c.calls[1]["user"])            # 已確認總覽表明確重注入
            self.assertIn("已確認的單元總覽表", c.calls[1]["user"])
            self.assertIn("第一卷主線事件", c.calls[1]["user"])
            for n in range(1, 9):
                _, txt = context.card_text(d, n)
                self.assertIn("第%d章主線推進" % n, txt)

    def test_interactive_partial_write_keeps_overview_on_retry(self):
        with tempfile.TemporaryDirectory() as d:
            _make_book(d)
            P = prompts.pack("zh-TW")

            def responder(idx, label, msgs):
                if idx == 1:
                    return "OVERVIEW_TOKEN\n| 章號 | 章名 |\n| 1 | 起 |", False
                a, b = self._range_from(msgs)
                if idx == 2:
                    return "\n\n".join(_card_block(n) for n in (1, 2)), False
                if a is None:
                    return "", False
                return "\n\n".join(_card_block(n) for n in range(a, b + 1)), False

            c = _FakeCtx(d, prov={"type": "openai", "max_output": 32768, "context_tokens": 1000000},
                         responder=responder, answers=[P["gate_option_confirm"]])
            native_files.run_chapter_cards(c, {"from": 1, "to": 8}, "sys")
            self.assertGreaterEqual(len(c.calls), 3, [x["label"] for x in c.calls])
            for call in c.calls[1:]:
                self.assertIn("OVERVIEW_TOKEN", call["user"])
            for n in range(1, 9):
                _, txt = context.card_text(d, n)
                self.assertIn("第%d章主線推進" % n, txt)

    def test_auto_batch_prompt_does_not_claim_confirmed_overview(self):
        with tempfile.TemporaryDirectory() as d:
            _make_book(d)

            def responder(idx, label, msgs):
                a, b = self._range_from(msgs)
                if a is None:
                    return "", False
                return "\n\n".join(_card_block(n) for n in range(a, b + 1)), False

            c = _FakeCtx(d, prov={"type": "openai", "max_output": 8192, "context_tokens": 32768}, responder=responder)
            native_files.run_chapter_cards(c, {"from": 1, "to": 4, "auto": True, "cards_per_call": 2}, "sys")
            self.assertEqual(2, len(c.calls))
            for call in c.calls:
                self.assertNotIn("已確認的單元總覽表", call["user"])
            for n in range(1, 5):
                _, txt = context.card_text(d, n)
                self.assertIn("第%d章主線推進" % n, txt)

    def test_card_context_injects_formal_and_draft_character_bodies(self):
        with tempfile.TemporaryDirectory() as d:
            _make_book(d)
            project.write_atomic(layout.path(d, layout.CHARACTERS, "林默.md"),
                                 "---\ntype: character\nname: 林默\nstatus: canon\n---\n\n# 林默\n\n## 一句話\n\n記者\n\n## 動機\n\nFORMAL_CHAR_FULL_TOKEN\n")
            project.write_atomic(layout.path(d, layout.BIBLE_DRAFTS, "蘇晴.md"),
                                 "---\ntype: character\nname: 蘇晴\nstatus: draft\n---\n\n# 蘇晴\n\n## 一句話\n\n證人\n\n## 動機\n\nDRAFT_CHAR_FULL_TOKEN\n")
            project.write_atomic(layout.path(d, layout.VOLUMES_SUBDIR, "vol-01.md"),
                                 "---\nchapter_range: 1-10\n---\n# 第一卷\n\n林默遇見證人蘇晴。\n")
            c = _FakeCtx(d, prov={"type": "openai", "max_output": 32768, "context_tokens": 1000000})
            _label, task, pk, _ = native_files.spec_chapter_cards(c, {"from": 1, "to": 2})
            txt, _used, _dropped = pk.build()
            self.assertIn("FORMAL_CHAR_FULL_TOKEN", txt)
            self.assertIn("DRAFT_CHAR_FULL_TOKEN", txt)
            self.assertNotIn(prompts.pack("zh-TW")["cards_no_bible_guard"], task)
            self.assertNotIn(prompts.pack("zh-TW")["cards_drafts_only_note"], task)

    def test_drafts_only_uses_draft_note_not_no_bible_guard(self):
        with tempfile.TemporaryDirectory() as d:
            _make_book(d)
            project.write_atomic(layout.path(d, layout.BIBLE_DRAFTS, "蘇晴.md"),
                                 "---\ntype: character\nname: 蘇晴\nstatus: draft\n---\n\n# 蘇晴\n\n## 動機\n\nDRAFT_ONLY_TOKEN\n")
            project.write_atomic(layout.path(d, layout.VOLUMES_SUBDIR, "vol-01.md"),
                                 "---\nchapter_range: 1-10\n---\n# 第一卷\n\n蘇晴登場。\n")
            c = _FakeCtx(d, prov={"type": "openai", "max_output": 32768, "context_tokens": 1000000})
            _label, task, pk, _ = native_files.spec_chapter_cards(c, {"from": 1, "to": 2})
            txt, _used, _dropped = pk.build()
            self.assertIn("DRAFT_ONLY_TOKEN", txt)
            self.assertIn(prompts.pack("zh-TW")["cards_drafts_only_note"], task)
            self.assertNotIn(prompts.pack("zh-TW")["cards_no_bible_guard"], task)

    def test_no_characters_at_all_keeps_original_guard(self):
        with tempfile.TemporaryDirectory() as d:
            _make_book(d)
            c = _FakeCtx(d, prov={"type": "openai", "max_output": 32768, "context_tokens": 1000000})
            _label, task, _pk, _ = native_files.spec_chapter_cards(c, {"from": 1, "to": 2})
            self.assertIn(prompts.pack("zh-TW")["cards_no_bible_guard"], task)

    def test_form_exposes_overwrite_checkbox(self):
        fields = {f["key"]: f for f in actions.ACTIONS["chapter_cards"]["fields"]}
        self.assertIn("overwrite", fields)
        self.assertEqual("checkbox", fields["overwrite"]["type"])


if __name__ == "__main__":
    unittest.main()
