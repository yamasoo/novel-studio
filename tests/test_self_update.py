# -*- coding: utf-8 -*-
"""UI 一鍵更新與版本號單一來源的單元測試。"""
import importlib.util
import json
import os
import tempfile
import unittest
from unittest import mock

from studio import self_update
from studio.version import VERSION


def _load_updater():
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools", "updater.py")
    spec = importlib.util.spec_from_file_location("ns_updater_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestSelfUpdate(unittest.TestCase):
    def test_semver_compare(self):
        self.assertEqual(self_update.parse_semver("v3.4.1"), (3, 4, 1))
        self.assertEqual(self_update.parse_semver("3.4.0-rc1"), (3, 4, 0))
        self.assertIsNone(self_update.parse_semver("invalid"))
        self.assertTrue(self_update.is_newer_version("v9.0.0", "3.3.0"))
        self.assertFalse(self_update.is_newer_version("v3.3.0", "3.3.0"))
        self.assertFalse(self_update.is_newer_version("v3.2.9", "3.3.0"))

    def test_check_update_stable_and_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_release = {
                "tag_name": "v9.9.9",
                "name": "v9.9.9",
                "body": "notes",
                "published_at": "2026-12-21T00:00:00Z",
                "html_url": "",
                "zipball_url": "",
            }
            with mock.patch.object(self_update, "is_git_repo", return_value=False), \
                 mock.patch.object(self_update, "_github_get_json", return_value=fake_release) as m_get:
                r1 = self_update.check_update(tmp, channel="dev", force=False, now=1000.0)
                self.assertEqual(r1["channel"], "stable")
                self.assertEqual(r1["mode"], "zip")
                self.assertTrue(r1["has_update"])
                self.assertEqual(r1["latest_version"], "9.9.9")
                self.assertEqual(m_get.call_count, 1)

                # 第二次在 TTL 內應走快取，不再打 GitHub API
                r2 = self_update.check_update(tmp, channel="stable", force=False, now=1060.0)
                self.assertTrue(r2["cached"])
                self.assertEqual(m_get.call_count, 1)

                # force=True 應重新呼叫
                r3 = self_update.check_update(tmp, channel="stable", force=True, now=1061.0)
                self.assertFalse(r3["cached"])
                self.assertEqual(m_get.call_count, 2)

    def test_check_update_dev_channel(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_commit = {
                "sha": "abcdef1234567890",
                "html_url": "",
                "commit": {"message": "feat: test", "committer": {"date": "2026-12-21T00:00:00Z"}},
            }
            with mock.patch.object(self_update, "is_git_repo", return_value=True), \
                 mock.patch.object(self_update, "current_commit", return_value="1111111"), \
                 mock.patch.object(self_update, "current_branch", return_value="dev"), \
                 mock.patch.object(self_update, "git_dirty_files", return_value=[]), \
                 mock.patch.object(self_update, "_github_get_json", return_value=fake_commit):
                res = self_update.check_update(tmp, channel="dev", force=True, now=2000.0)
                self.assertEqual(res["channel"], "dev")
                self.assertEqual(res["mode"], "git")
                self.assertEqual(res["latest_commit"], "abcdef1")
                self.assertTrue(res["has_update"])

    def test_updater_exclusions(self):
        up = _load_updater()
        for rel in (
            [".studio", "backup", "x.md"],
            [".env"],
            [".env.local"],
            [".venv", "Scripts", "python.exe"],
            ["venv", "bin", "python"],
            ["config.json"],
            ["secrets.json"],
            ["models", "a.gguf"],
            ["app.py.bak"],
            ["studio", "__pycache__", "x.cpython-312.pyc"],
        ):
            self.assertTrue(up.should_exclude(rel), f"should exclude {rel}")

        for rel in (
            ["app.py"],
            ["studio", "version.py"],
            ["static", "ns_update.js"],
            ["requirements.txt"],
        ):
            self.assertFalse(up.should_exclude(rel), f"should NOT exclude {rel}")

    def test_write_update_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = self_update.write_update_request(tmp, channel="dev", mode="git")
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
            self.assertEqual(data["channel"], "dev")
            self.assertEqual(data["mode"], "git")
            self.assertEqual(data["from_version"], VERSION)


if __name__ == "__main__":
    unittest.main()
