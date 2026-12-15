# -*- coding: utf-8 -*-
"""Block 1 其他行為：API 模型文件修訂、骨架重套只補缺、結構套用覆蓋保護、訪談續答重用答案。"""
import os
import tempfile
import unittest

from studio import cards, layout, native_files, project, prompts, revision, shared, spinoff, upstream


def _write(book, rel, text):
    p = layout.path(book, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


class _Job:
    def __init__(self):
        self.status = "running"
        self.result = ""
        self.asked = []
        self.meta = {}

    def ask(self, *a, **k):
        self.asked.append(a)
        return ""

    def emit(self, *a, **k):
        pass

    def save(self):
        pass


class _Ctx:
    def __init__(self, book, out=None):
        self.book = book
        self.job = _Job()
        self.prov = {"type": "openai", "max_output": 8192, "context_tokens": 32768, "id": "fake"}
        self.truncated = False
        self.plugin_dir = ""
        self.home = "."
        self.opts = {}
        self._out = out or ""

    def budget(self, n):
        return 8000

    def call(self, msgs, **kw):
        return self._out

    def save_messages(self, *a, **k):
        pass


class Block1MiscTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.book = self.tmp.name
        _write(self.book, "CLAUDE.md", "# 測試\n")
        _write(self.book, layout.STORY_CORE, "---\ntype: story-core\n---\n\n# 故事核心\n\n## 一句話\n\n- 舊的一句\n")

    def test_native_doc_revise_saves_draft_without_touching_original(self):
        rel = layout.STORY_CORE
        before = project.read_text(layout.path(self.book, rel))
        new_doc = before.replace("舊的一句", "新的一句") + "\n<<<匯報>>>\n改了那句。\n"
        ctx = _Ctx(self.book, out=new_doc)
        native_files.run_doc_revise(ctx, {"rel": rel, "notes": "改一句"}, "sys")
        self.assertEqual(before, project.read_text(layout.path(self.book, rel)))   # 原檔沒動
        rec = revision.load_doc_revision(self.book, rel)
        self.assertIsNotNone(rec)
        self.assertEqual(1, rec["changes"])
        self.assertIn("修訂草稿", ctx.job.result)
        self.assertIn("改了那句。", rec["report"])
        # 套用後原檔才變，並蓋上上游雜湊
        revision.apply_doc_revision(self.book, rel, {})
        got = project.read_text(layout.path(self.book, rel))
        self.assertIn("新的一句", got)

    def test_native_doc_revise_rejects_unsupported_rel(self):
        with self.assertRaises(project.ProjectError):
            native_files.run_doc_revise(_Ctx(self.book), {"rel": layout.GLOSSARY}, "sys")

    def test_apply_new_fill_missing_never_overwrites(self):
        old = "# 作者寫的規則\n"
        _write(self.book, "CLAUDE.md", old)
        skel = {"title_suggestion": "霧港", "premise": "領航員想找回航線", "selling_points": ["霧"],
                "protagonist": [{"name": "沈渡", "role": "主角", "motivation": "找航線", "weakness": "怕水"}],
                "world_points": ["港口有霧"], "tone": "冷",
                "volumes": [{"no": 1, "name": "起霧", "chapter_count": 20, "main": "找船", "end": "上船"}],
                "source": "src", "guard": {"name_hits": [], "banned_count": 3}, "lang": "zh-TW",
                "protagonist_name": "沈渡"}
        old_core = project.read_text(layout.path(self.book, layout.STORY_CORE))
        res = spinoff.apply_new(self.book, skel, title="nb", lang="zh-TW", fill_missing=True)
        self.assertEqual(old, project.read_text(layout.path(self.book, "CLAUDE.md")))      # 既有不被覆蓋
        self.assertEqual(old_core, project.read_text(layout.path(self.book, layout.STORY_CORE)))
        self.assertIn("CLAUDE.md", res["skipped"])
        self.assertIn(layout.STORY_CORE, res["skipped"])
        self.assertIn(layout.BOOK_OUTLINE, res["files"])        # 缺的才補
        self.assertTrue(os.path.isfile(layout.path(self.book, layout.OUTLINE_VOLUME_ONE)))

    def test_apply_structure_overwrite_guard(self):
        lib = os.path.join(self.book, "_shared")
        lib = self.book
        sd = "_shared/" + layout.SHARED_STRUCTURES
        os.makedirs(layout.path(lib, sd), exist_ok=True)
        _write(lib, sd + "/三幕式.md", "---\ntype: chapter-structure\nname: 三幕式\n---\n\n# 第一版\n")
        book2 = os.path.join(self.book, "b2")
        os.makedirs(book2)
        shared.apply_structure(lib, "三幕式", "mine", book2)
        dst = layout.path(book2, layout.BIBLE_STRUCTURE + "/三幕式.md")
        self.assertTrue(os.path.isfile(dst))
        # 內容一樣 → 不擋
        shared.apply_structure(lib, "三幕式", "mine", book2)
        # 來源改了 → 沒帶 overwrite 不覆蓋
        _write(lib, sd + "/三幕式.md", "---\ntype: chapter-structure\nname: 三幕式\n---\n\n# 第二版\n")
        with self.assertRaises(shared.SharedError):
            shared.apply_structure(lib, "三幕式", "mine", book2)
        self.assertIn("第一版", project.read_text(dst))
        shared.apply_structure(lib, "三幕式", "mine", book2, overwrite=True)
        self.assertIn("第二版", project.read_text(dst))

    def test_setup_interview_reuses_saved_answers(self):
        P = prompts.pack("zh-TW")
        q0 = P["setup_rounds"][0]["questions"][0]
        key = q0.get("key") or "q0"
        native_files.save_setup_answers(self.book, {key: {"q": q0.get("q") or "", "a": "奇幻冒險", "default": False}})
        self.assertEqual("奇幻冒險", native_files.load_setup_answers(self.book)[key]["a"])
        ctx = _Ctx(self.book)
        ans = native_files.setup_interview(ctx, {})
        self.assertEqual("奇幻冒險", ans[key]["a"])              # 舊答案沿用
        asked = "\n".join(str(a) for a in ctx.job.asked)
        self.assertNotIn(q0.get("q") or "__none__", asked)       # 已答題不重問
        self.assertTrue(len(ctx.job.asked) > 0)                    # 其他題照問
        native_files.clear_setup_answers(self.book)
        self.assertEqual({}, native_files.load_setup_answers(self.book))


if __name__ == "__main__":
    unittest.main()
