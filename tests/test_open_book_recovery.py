# -*- coding: utf-8 -*-
"""開書：建立當下就補骨架，訪談中斷不會留下書架看不到的孤兒目錄；半成品可用同名接續。"""
import os
import sys
import tempfile
import unittest
from unittest import mock
from urllib.parse import quote

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from fastapi.testclient import TestClient
except (ImportError, RuntimeError):
    raise unittest.SkipTest("TestClient 需要 httpx／httpx2，這個環境沒有")

import app as app_mod
from studio import bookmeta, layout, project  # noqa: E402


def _write(root, rel, text):
    p = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


class OpenBookRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.lib = self.tmp.name
        self.patch = mock.patch.dict(app_mod.CONFIG, {"library": self.lib})
        self.patch.start()
        self.client = TestClient(app_mod.app, base_url="http://127.0.0.1:8765")
        self.headers = {"x-fe-token": app_mod.fe.token}

    def tearDown(self):
        self.client.close()
        self.patch.stop()
        self.tmp.cleanup()

    def _new(self, name):
        return self.client.post("/api/books", headers=self.headers,
                                json={"name": name, "mode": "interview", "lang": "zh-TW", "start_setup": False})

    def test_new_book_is_visible_on_shelf_and_has_skeleton_before_interview(self):
        r = self._new("尚未訪談")
        self.assertEqual(200, r.status_code, r.text)
        d = os.path.join(self.lib, "尚未訪談")
        # 骨架先建好；CLAUDE.md 仍由開書訪談產生，但書架已看得到（incomplete）
        self.assertTrue(os.path.isfile(layout.path(d, layout.STORY_CORE)))
        self.assertFalse(project.is_book(d))
        books = {b["id"]: b for b in self.client.get("/api/books").json()["books"]}
        self.assertTrue(books["尚未訪談"]["is_book"])
        self.assertTrue(books["尚未訪談"].get("incomplete"))

    def test_same_name_resumes_incomplete_book_folder(self):
        d = os.path.join(self.lib, "半成品")
        project.create_book(self.lib, "半成品")   # 只有 book.json、沒有 CLAUDE.md（舊版中斷後的樣子）
        _write(d, ".studio/setup-answers.json", '{"answers": {"genre": {"a": "懸疑"}}}')
        r = self._new("半成品")
        self.assertEqual(200, r.status_code, r.text)
        self.assertEqual("半成品", r.json()["id"])
        self.assertTrue(os.path.isfile(layout.path(d, layout.STORY_CORE)))   # 骨架補上了
        self.assertTrue(os.path.isfile(os.path.join(d, ".studio", "setup-answers.json")))
        self.assertEqual("zh-TW", bookmeta.read(d).get("lang"))
        books = {b["id"]: b for b in self.client.get("/api/books").json()["books"]}
        self.assertTrue(books["半成品"].get("incomplete"))

    def test_existing_folder_with_content_still_rejected(self):
        d = os.path.join(self.lib, "別的資料夾")
        _write(d, "筆記.md", "# 我的東西\n")
        r = self._new("別的資料夾")
        self.assertEqual(400, r.status_code, r.text)
        self.assertIn("已經有同名資料夾", r.text)
        self.assertFalse(os.path.exists(os.path.join(d, "CLAUDE.md")))

    def test_create_book_rolls_back_directory_when_meta_write_fails(self):
        with mock.patch("studio.bookmeta.write", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                project.create_book(self.lib, "壞書")
        self.assertFalse(os.path.exists(os.path.join(self.lib, "壞書")))


if __name__ == "__main__":
    unittest.main()
