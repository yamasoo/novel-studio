# -*- coding: utf-8 -*-
"""Block 4：既有 provider base_url 不可改、per-book 變更鎖、500 也補安全標頭。"""
import asyncio
import tempfile
import unittest
from unittest import mock
from urllib.parse import quote

try:
    from fastapi.testclient import TestClient
except (ImportError, RuntimeError):
    raise unittest.SkipTest("TestClient 需要 httpx／httpx2，這個環境沒有")

from fastapi.responses import JSONResponse
import app as app_mod


class _Req:
    def __init__(self, method, path):
        self.method = method
        self.path = path
        self.url = type("U", (), {"path": path})()


async def _ok(req):
    return JSONResponse({"ok": True})


async def _boom(req):
    raise RuntimeError("boom")


class Block4SecurityTest(unittest.TestCase):
    def test_security_headers_added_to_unhandled_500(self):
        resp = asyncio.run(app_mod._security_headers(_Req("GET", "/api/boom"), _boom))
        self.assertEqual(500, resp.status_code)
        self.assertEqual("DENY", resp.headers.get("X-Frame-Options"))
        self.assertEqual("frame-ancestors 'none'", resp.headers.get("Content-Security-Policy"))
        self.assertEqual("nosniff", resp.headers.get("X-Content-Type-Options"))
        self.assertIn(b"server_error", resp.body)

    def test_normal_response_still_gets_headers(self):
        resp = asyncio.run(app_mod._security_headers(_Req("GET", "/api/config"), _ok))
        self.assertEqual(200, resp.status_code)
        self.assertEqual("DENY", resp.headers.get("X-Frame-Options"))

    def test_per_book_write_lock_blocks_second_mutation_only(self):
        book = "退婚之後"
        lk = app_mod._book_lock_for(book)
        self.assertTrue(lk.acquire(blocking=False))
        try:
            q = quote(book)
            r1 = asyncio.run(app_mod._book_write_lock(_Req("POST", "/api/books/%s/cards/approve" % q), _ok))
            self.assertEqual(409, r1.status_code)
            self.assertIn(b"book_busy", r1.body)
            # 讀取不被鎖、其他書不被鎖、非變更方法不被鎖
            r2 = asyncio.run(app_mod._book_write_lock(_Req("GET", "/api/books/%s/chapters" % q), _ok))
            self.assertEqual(200, r2.status_code)
            r3 = asyncio.run(app_mod._book_write_lock(_Req("POST", "/api/books/other/foo"), _ok))
            self.assertEqual(200, r3.status_code)
        finally:
            lk.release()
        r4 = asyncio.run(app_mod._book_write_lock(_Req("POST", "/api/books/%s/cards/approve" % quote(book)), _ok))
        self.assertEqual(200, r4.status_code)

    def test_provider_base_url_is_immutable(self):
        with tempfile.TemporaryDirectory() as lib:
            cfg = {"library": lib,
                   "providers": [
                       {"id": "claude_code", "type": "claude_code", "name": "Claude Code"},
                       {"id": "ds", "type": "openai", "name": "DS", "base_url": "https://api.example.com/v1",
                        "model": "m", "key_env": "K"},
                   ],
                   "default_provider": "ds"}
            with mock.patch.dict(app_mod.CONFIG, cfg):
                with mock.patch.object(app_mod, "save_config", lambda cfg: None):
                    client = TestClient(app_mod.app, base_url="http://127.0.0.1:8765")
                    try:
                        headers = {"x-fe-token": app_mod.fe.token}
                        bad = {"providers": [{"id": "ds", "type": "openai", "name": "DS",
                                              "base_url": "https://evil.example.com/v1", "model": "m", "key_env": "K"}]}
                        r = client.post("/api/providers", json=bad, headers=headers)
                        self.assertEqual(400, r.status_code, r.text)
                        self.assertIn("base_url", r.text)
                        self.assertEqual("DENY", r.headers.get("X-Frame-Options"))
                        same = {"providers": [{"id": "ds", "type": "openai", "name": "DS",
                                              "base_url": "https://api.example.com/v1", "model": "m", "key_env": "K"}]}
                        r2 = client.post("/api/providers", json=same, headers=headers)
                        self.assertEqual(200, r2.status_code, r2.text)
                    finally:
                        client.close()


if __name__ == "__main__":
    unittest.main()