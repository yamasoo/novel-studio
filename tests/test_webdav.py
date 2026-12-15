# -*- coding: utf-8 -*-
"""測試 WebDAV（Koofr）設定、HTTPS 防護、固定檔名覆蓋上傳與密碼獨立存放。"""
import os
import tempfile
import unittest
from unittest import mock

from studio import webdav


class TestWebDAV(unittest.TestCase):
    def test_normalize_cfg_and_https_guard(self):
        cfg = webdav.normalize_cfg({"url": "https://app.koofr.net/dav/Koofr/", "folder": "/aibooks/nstudio/", "auto_sync": True})
        self.assertEqual(cfg["url"], "https://app.koofr.net/dav/Koofr")
        self.assertEqual(cfg["folder"], "aibooks/nstudio")
        self.assertTrue(cfg["auto_sync"])

        with self.assertRaises(webdav.WebDAVError):
            webdav._validate_url("http://example.com/dav")
        # localhost 允許測試
        self.assertEqual(webdav._validate_url("http://127.0.0.1:8080/dav/"), "http://127.0.0.1:8080/dav")

    def test_fixed_remote_name_sanitizes_title(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(webdav.fixed_remote_name(td, "epub", "霧港:物語/測試"), "霧港_物語_測試.epub")
            self.assertEqual(webdav.fixed_remote_name(td, "txt", "霧港物語"), "霧港物語.txt")
            # title 為空時自動從 export.book_title(book_dir) 取得書名（不應報 AttributeError）
            self.assertTrue(webdav.fixed_remote_name(td, "epub", "").endswith(".epub"))

    def test_upload_creates_folder_and_puts_file(self):
        calls = []

        def fake_req(url, method, username, password, data=None, headers=None, timeout=30):
            calls.append((method, url, len(data) if data else 0))
            if method == "MKCOL":
                return 201, b""
            if method == "PUT":
                return 204, b""
            return 200, b""

        with tempfile.TemporaryDirectory() as td:
            fp = os.path.join(td, "book.epub")
            with open(fp, "wb") as f:
                f.write(b"PK\x03\x04dummy-epub")
            with mock.patch.object(webdav, "_request", side_effect=fake_req):
                res = webdav.upload_file("https://app.koofr.net/dav/Koofr", "u@example.com", "app-pw", "aibooks/nstudio", "霧港物語.epub", fp)
            self.assertTrue(res["ok"])
            self.assertEqual(res["remote_path"], "aibooks/nstudio/霧港物語.epub")
            self.assertEqual(calls[0][0], "MKCOL")
            self.assertEqual(calls[1][0], "MKCOL")
            self.assertEqual(calls[2][0], "PUT")
            self.assertIn("aibooks/nstudio/%E9%9C%A7%E6%B8%AF%E7%89%A9%E8%AA%9E.epub", calls[2][1])

    def test_public_cfg_never_exposes_password(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(webdav, "get_password", return_value="super-secret"):
                pub = webdav.public_cfg(td, {"webdav": {"username": "u@example.com", "folder": "books"}})
            self.assertTrue(pub["has_password"])
            self.assertNotIn("password", pub)
            self.assertNotIn("super-secret", str(pub))


if __name__ == "__main__":
    unittest.main()
