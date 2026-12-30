# -*- coding: utf-8 -*-
"""測試 Fast 精簡自動流程與精簡上下文模式（含 KV Cache 靜態前置排序）。"""
import json
import os
import tempfile
import unittest

from studio import context, contract, layout, llama_hub, pipeline, project, revision


def _make_book(root):
    for sub in (layout.CHARACTERS, layout.CHAPTER_CARDS, layout.CANDIDATES, layout.MANUSCRIPT, layout.TRACKING):
        os.makedirs(os.path.join(root, *sub.split("/")), exist_ok=True)
    with open(os.path.join(root, "book.json"), "w", encoding="utf-8") as fh:
        json.dump({"schema_version": 3, "title": "測試書", "lang": "zh-TW"}, fh)
    project.write_atomic(os.path.join(root, "CLAUDE.md"), "# 規則\n固定規則內容\n")
    project.write_atomic(layout.path(root, layout.STYLE), "---\ntype: style\n---\n\n# 文風\n短句輕快。\n")
    project.write_atomic(layout.path(root, layout.STATE_CARD), "---\ntype: state-card\n---\n\n# 狀態\n主角在城外。\n")
    project.write_atomic(layout.path(root, layout.CONTRACT), "---\ntype: contract\n---\n\n# 續寫合約\n不可違背事實。\n")
    project.write_atomic(
        layout.path(root, layout.CHAPTER_CARDS, "ch-0001.md"),
        "---\ntype: chapter-card\nchapter: 1\ntitle: 開端\n---\n\n# 第0001章 開端\n\n## 情節點\n1. 主角進城。\n",
    )


class _DummyChecker:
    def __init__(self, issues):
        self._issues = issues

    def load_whitelist(self, book_dir):
        return set()

    def check_file(self, path, wl):
        return {"問題": list(self._issues)}


class TestFastPipelineAndCompactContext(unittest.TestCase):
    def test_fast_steps_omit_goal_deslop_style(self):
        keys = [k for k, _ in pipeline.steps_for("fast")]
        self.assertEqual(keys, ["card", "write", "review", "tick", "revise", "apply", "accept"])
        self.assertNotIn("goal", keys)
        self.assertNotIn("deslop", keys)
        self.assertNotIn("style", keys)

    def test_fast_write_passes_fast_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            _make_book(tmp)
            calls = []

            def fake_wait(action, params):
                calls.append((action, dict(params)))
                project.write_atomic(
                    layout.path(tmp, layout.CANDIDATES, "ch-0001.md"),
                    "# 第0001章 開端\n\n正文內容。\n",
                )

            p = pipeline.Pipeline.create("b", tmp, {"busy": lambda: False}, 1, 1, "stop", ["必須修"], "llamacpp", profile="fast")
            p._wait = fake_wait
            res = p._s_write(1)
            self.assertIn("ch-0001.md", res)
            self.assertEqual(calls[0][0], "write")
            self.assertTrue(calls[0][1].get("fast"))

    def test_fast_tick_merges_local_ai_issues_and_skips_when_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            _make_book(tmp)
            project.write_atomic(
                layout.path(tmp, layout.CANDIDATES, "ch-0001.md"),
                "# 第0001章 開端\n\n正文內容。\n",
            )
            revision.save_review(tmp, 1, "candidates/ch-0001.md", "# 第0001章 開端\n\n正文內容。\n", {"items": []}, "llamacpp")

            # 有本機 AI 味問題時，應合併進 extra，不跳過修訂
            checker = _DummyChecker([{"行": 3, "等級": "必須修", "類型": "AI味", "片段": "不由得", "建議": "刪掉"}])
            p = pipeline.Pipeline.create("b", tmp, {"checker": checker}, 1, 1, "stop", ["必須修"], "llamacpp", profile="fast")
            note = p._s_tick(1)
            self.assertIn("合併 AI 味", note)
            self.assertIn("不由得", p.s["ticked"]["extra"])

            # 沒有審查意見也沒有本機問題時，跳過 revise 與 apply
            p2 = pipeline.Pipeline.create("b", tmp, {"checker": _DummyChecker([])}, 1, 1, "stop", ["必須修"], "llamacpp", profile="fast")
            res2 = p2._s_tick(1)
            self.assertIsInstance(res2, tuple)
            self.assertEqual(res2[0], "skip")
            self.assertEqual(p2.step("revise")["status"], "skipped")
            self.assertEqual(p2.step("apply")["status"], "skipped")

    def test_fast_tick_dedups_local_checks_skips_punct_and_passes_ai_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            _make_book(tmp)
            cand_text = "# 第0001章 開端\n\n正文內容。\n"
            project.write_atomic(layout.path(tmp, layout.CANDIDATES, "ch-0001.md"), cand_text)
            revision.save_review(
                tmp, 1, "candidates/ch-0001.md", cand_text,
                {"items": [{
                    "id": "R1", "severity": "建議修", "category": revision.LOCAL_CATEGORY,
                    "quote": "這個視頻", "issue": "大陸用語「視頻」", "suggestion": "改為影片",
                }]},
                "llamacpp",
            )
            issues = [
                {"行": 3, "等級": "必須修", "類型": "標點", "片段": "西式引號", "建議": "改引號"},
                {"行": 3, "等級": "建議修", "類型": "大陸用語", "片段": "視頻", "建議": "台灣用語：影片"},
            ] + [
                {"行": 10 + i, "等級": "建議修", "類型": "AI味：否定翻轉", "片段": f"例{i}", "建議": "正寫"}
                for i in range(25)
            ]
            p = pipeline.Pipeline.create("b", tmp, {"checker": _DummyChecker(issues)}, 1, 1, "stop", ["必須修", "建議修"], "llamacpp", profile="fast")
            note = p._s_tick(1)
            extra = p.s["ticked"]["extra"]
            self.assertNotIn("西式引號", extra)
            self.assertNotIn("大陸用語｜視頻", extra)
            self.assertIn("例24", extra)          # 上限提高到 40，第 25 筆不應被截斷
            self.assertIn("合併 AI 味／用語 25 項", note)
            self.assertTrue(p.s["ticked"].get("ai_cleanup"))

            calls = []
            def fake_wait(action, params):
                calls.append((action, dict(params)))
                revision.save_revision(tmp, 1, "candidates/ch-0001.md", cand_text, "開端", "# 第0001章 開端\n\n改後。\n", extra, "", "llamacpp")
            p._wait = fake_wait
            p._s_revise(1)
            self.assertEqual(calls[0][0], "revise_notes")
            self.assertTrue(calls[0][1].get("ai_cleanup"))

    def test_for_chapter_kv_order_and_compact_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            _make_book(tmp)
            plugin_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "plugin")
            out_std, _, _ = context.for_chapter(tmp, plugin_dir, 1, 50000, include_craft=True, recall_on=False, compact=False)
            out_cmp, _, _ = context.for_chapter(tmp, plugin_dir, 1, 50000, include_craft=True, recall_on=False, compact=True)

            # 靜態區塊（本書規則、本書文風）排在動態區塊（續寫合約、狀態卡、章綱）前面
            self.assertLess(out_std.index("本書規則"), out_std.index("續寫合約"))
            self.assertLess(out_std.index("本書文風"), out_std.index("狀態卡"))
            self.assertLess(out_std.index("狀態卡"), out_std.index("第1章章綱"))

            # 精簡模式略過【寫作技法】區塊
            self.assertIn("【寫作技法】", out_std)
            self.assertNotIn("【寫作技法】", out_cmp)

    def test_contract_keep_of_ignores_inline_backtick_and_dedups_nested(self):
        # 正常合約（開頭引言含有 `## 作者補充` 反引號，結尾才是真正的標題）
        normal = (
            "> 重新產生時只有 `## 作者補充` 之後的內容會原樣保留。\n\n"
            "## 1. 不可變事實\n內容\n\n"
            "## 作者補充\n\n（沒有；作者自己加的規則寫在這裡）\n"
        )
        self.assertEqual(contract.keep_of(normal), "")

        # 作者真的有寫補充時應保留
        with_note = (
            "> 重新產生時只有 `## 作者補充` 之後的內容會原樣保留。\n\n"
            "## 1. 不可變事實\n內容\n\n"
            "## 作者補充\n\n- 絕對不要把主角寫死。\n"
        )
        self.assertEqual(contract.keep_of(with_note), "- 絕對不要把主角寫死。")

        # 舊版 bug 疊出多層時，取最後一個標題之後的內容（自動清理重複疊加）
        nested = (
            "> 只有 `## 作者補充` 之後的內容會原樣保留。\n\n"
            "## 作者補充\n\n` 之後的內容會原樣保留。\n\n## 1. 不可變事實\n舊內容\n\n"
            "## 作者補充\n\n- 作者手寫規則\n"
        )
        self.assertEqual(contract.keep_of(nested), "- 作者手寫規則")

    def test_basalt_args_preserves_values_and_maps_ctx(self):
        self.assertEqual(
            llama_hub._filter_basalt_args("-ngl 99 -c 65536 -fa on"),
            ["--max-context", "65536"],
        )
        self.assertEqual(
            llama_hub._filter_basalt_args("--max-context 65536 --kv int8"),
            ["--max-context", "65536", "--kv", "int8"],
        )
        self.assertEqual(
            llama_hub._filter_basalt_args("--max-context=65536 --kv=int8"),
            ["--max-context=65536", "--kv=int8"],
        )


if __name__ == "__main__":
    unittest.main()
