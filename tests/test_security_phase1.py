# -*- coding: utf-8 -*-
"""第 1 期資安修復（P1 五組）回歸測試。"""
import io
import os
import unittest
import urllib.error
import urllib.request
from unittest import mock

import app as app_mod
from studio import project, providers, ref_image, runner, webdav


class TestPhase1Security(unittest.TestCase):
    def test_claude_code_defaults_and_disallowed_bash(self):
        self.assertEqual(app_mod.DEFAULT_CONFIG["permission_mode"], "default")
        self.assertFalse(any(str(t).startswith("Bash") for t in app_mod.DEFAULT_CONFIG["allowed_tools"]))
        r = runner.Runner(
            home=".",
            plugin_dir="",
            get_config=lambda: {"permission_mode": "default", "allowed_tools": ["Skill"]},
        )
        job = runner.Job("測試書", ".", "測試", "p")
        with mock.patch.object(runner, "find_claude", return_value="/usr/bin/claude"):
            cmd = r.build_cmd(job)
        self.assertIn("--disallowedTools", cmd)
        idx = cmd.index("--disallowedTools")
        self.assertEqual(cmd[idx + 1], "Bash")

    def test_claude_env_strips_unrelated_secrets(self):
        with mock.patch.dict(os.environ, {
            "OPENAI_API_KEY": "sk-secret",
            "AWS_SECRET_ACCESS_KEY": "aws-secret",
            "CLAUDE_TEST_FLAG": "1",
        }, clear=False):
            env = runner._claude_env()
        self.assertNotIn("OPENAI_API_KEY", env)
        self.assertNotIn("AWS_SECRET_ACCESS_KEY", env)
        self.assertEqual(env.get("CLAUDE_TEST_FLAG"), "1")
        self.assertEqual(env.get("PYTHONIOENCODING"), "utf-8")

    def test_job_id_traversal_blocked(self):
        for bad in ("..\\..\\outside", "../secrets", "a/b", "a\\b", "", "x" * 65, "id.json", "abc\n"):
            self.assertFalse(runner.is_valid_job_id(bad), msg=bad)
        for good in ("20261215-140000-abcdef", "job_123"):
            self.assertTrue(runner.is_valid_job_id(good), msg=good)

    def test_load_job_file_blocks_outside_json(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            book_dir = os.path.join(tmp, "book")
            os.makedirs(os.path.join(book_dir, ".studio", "jobs"), exist_ok=True)
            outside = os.path.join(tmp, "canary.json")
            with open(outside, "w", encoding="utf-8") as f:
                f.write('{"secret": "leaked"}')
            self.assertIsNone(runner.load_job_file(book_dir, "..\\..\\..\\canary"))
            self.assertIsNone(runner.load_job_file(book_dir, "../../../canary"))

    def test_loopback_host_only(self):
        self.assertEqual(app_mod._safe_host("0.0.0.0"), "127.0.0.1")
        self.assertEqual(app_mod._safe_host("192.168.1.10"), "127.0.0.1")
        self.assertEqual(app_mod._safe_host("127.0.0.1"), "127.0.0.1")
        self.assertEqual(app_mod._safe_host("localhost"), "localhost")

    def test_cross_origin_redirect_refused(self):
        for handler_cls in (providers._SameOriginRedirectHandler, webdav._SameOriginRedirectHandler):
            h = handler_cls()
            req = urllib.request.Request("https://api.example.com/v1/chat", headers={"Authorization": "Bearer secret"})
            with self.assertRaises(urllib.error.HTTPError):
                h.redirect_request(req, io.BytesIO(b""), 302, "Found", {}, "https://evil.attacker.com/steal")

    def test_security_headers_present(self):
        try:
            from fastapi.testclient import TestClient
        except (ImportError, RuntimeError):
            self.skipTest("需要 httpx 才能跑 TestClient")
        with TestClient(app_mod.app, base_url="http://127.0.0.1:8765") as client:
            r = client.get("/api/config")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers.get("x-frame-options"), "DENY")
        self.assertIn("frame-ancestors 'none'", r.headers.get("content-security-policy", ""))
        self.assertEqual(r.headers.get("x-content-type-options"), "nosniff")

    def test_non_utf8_read_and_list_books_isolation(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            bad_book = os.path.join(tmp, "bad_book")
            os.makedirs(os.path.join(bad_book, "bible"), exist_ok=True)
            with open(os.path.join(bad_book, "CLAUDE.md"), "w", encoding="utf-8") as f:
                f.write("# Bad\n")
            with open(os.path.join(bad_book, "book.json"), "w", encoding="utf-8") as f:
                f.write('{"format_version": 3, "title": "Bad", "lang": "zh-TW"}')
            bad_core = os.path.join(bad_book, "bible", "story-core.md")
            with open(bad_core, "wb") as f:
                f.write(b"\xff\xfe\x80\x81")
            with self.assertRaises(project.ProjectError):
                project.read_text(bad_core)

            good_book = os.path.join(tmp, "good_book")
            os.makedirs(os.path.join(good_book, "bible"), exist_ok=True)
            with open(os.path.join(good_book, "CLAUDE.md"), "w", encoding="utf-8") as f:
                f.write("# Good\n")
            with open(os.path.join(good_book, "book.json"), "w", encoding="utf-8") as f:
                f.write('{"format_version": 3, "title": "Good", "lang": "zh-TW"}')
            with open(os.path.join(good_book, "bible", "story-core.md"), "w", encoding="utf-8") as f:
                f.write("---\ntype: story-core\n---\n好書\n")

            books = project.list_books(tmp)
            by_id = {b["id"]: b for b in books}
            self.assertIn("good_book", by_id)
            self.assertNotIn("error", by_id["good_book"])
            self.assertIn("bad_book", by_id)
            self.assertIn("error", by_id["bad_book"])

    def test_ref_image_ssrf_fail_closed(self):
        with self.assertRaises(ref_image.RefImageError):
            ref_image._validate_public_url("http://127.0.0.1/test.png")
        with mock.patch("socket.getaddrinfo", side_effect=OSError("DNS fail")):
            with self.assertRaises(ref_image.RefImageError):
                ref_image._validate_public_url("https://nonexistent.invalid/test.png")

    def test_config_security_migration_one_time(self):
        old_cfg = {
            "permission_mode": "acceptEdits",
            "allowed_tools": ["Skill", "Bash(python:*)", "Bash(git:*)"],
            "stale_foreshadow": 10,
        }
        changed = app_mod._migrate_config_security(old_cfg)
        self.assertTrue(changed)
        self.assertEqual(old_cfg["permission_mode"], "default")
        self.assertEqual(old_cfg["allowed_tools"], ["Skill"])
        self.assertEqual(old_cfg["stale_foreshadow"], project.STALE_FORESHADOW_CHAPTERS)
        self.assertEqual(old_cfg["security_migration_v"], 1)
        # 遷移過一次後，不再覆蓋使用者手動調整
        old_cfg["allowed_tools"] = ["Skill", "Bash(python:*)"]
        self.assertFalse(app_mod._migrate_config_security(old_cfg))
        self.assertEqual(old_cfg["allowed_tools"], ["Skill", "Bash(python:*)"])
        # 非數字版本、無窮大與小寫 bash 也不拋錯
        weird_cfg = {"security_migration_v": "oops", "allowed_tools": ["Skill", "bash(python:*)"], "stale_foreshadow": float("inf")}
        self.assertTrue(app_mod._migrate_config_security(weird_cfg))
        self.assertEqual(weird_cfg["allowed_tools"], ["Skill"])
        self.assertEqual(weird_cfg["security_migration_v"], 1)
        self.assertEqual(app_mod._safe_int(float("inf"), 99), 99)

    def test_load_messages_blocks_traversal(self):
        import tempfile
        from studio import native
        with tempfile.TemporaryDirectory() as tmp:
            book_dir = os.path.join(tmp, "book")
            os.makedirs(os.path.join(book_dir, ".studio", "jobs"), exist_ok=True)
            with open(os.path.join(tmp, "canary.messages.json"), "w", encoding="utf-8") as f:
                f.write('{"messages": ["leaked"]}')
            self.assertIsNone(native.load_messages(book_dir, "..\\..\\..\\canary"))
            self.assertIsNone(native.load_messages(book_dir, "../../../canary"))

    def test_claude_print_uses_clean_env(self):
        captured = {}
        class _FakeProc:
            def __init__(self, *a, **kw):
                captured["env"] = kw.get("env") or {}
                self.returncode = 0
                self.stdin = io.BytesIO()
                self.stdout = io.BytesIO()
                self.stderr = io.BytesIO()
            def communicate(self, data):
                return (b'{"result": "ok"}', b"")
            def kill(self):
                pass
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "sk-leak"}, clear=False):
            with mock.patch.object(runner, "find_claude", return_value="/usr/bin/claude"):
                with mock.patch("subprocess.Popen", side_effect=_FakeProc):
                    txt, _ = runner.claude_print({}, "hi")
        self.assertEqual(txt, "ok")
        self.assertNotIn("OPENAI_API_KEY", captured["env"])



if __name__ == "__main__":
    unittest.main()
