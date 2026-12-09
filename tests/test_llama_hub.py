# -*- coding: utf-8 -*-
"""全站統一本機推論底座（studio/llama_hub.py）單元測試。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from studio import llama_hub


class TestLlamaHub(unittest.TestCase):
    def test_config_seed_from_ntrans_and_save(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "ntrans.config.json").write_text(
                json.dumps({"llama": {"server_bin": "D:/llama/llama-server.exe", "port": 8081, "model_path": "D:/m/hy.gguf"}}),
                encoding="utf-8",
            )
            cfg = llama_hub.load_config(root)
            self.assertEqual(cfg["server_bin"], "D:/llama/llama-server.exe")
            self.assertEqual(cfg["port"], 8081)
            self.assertEqual(cfg["roles"]["translation"]["model_path"], "D:/m/hy.gguf")
            self.assertIn("-ctk q8_0", cfg["roles"]["writing"]["args"])

            saved = llama_hub.save_config(root, {"idle_unload_minutes": 15})
            self.assertEqual(saved["idle_unload_minutes"], 15)
            self.assertTrue((root / "llama_hub.json").is_file())

    def test_gpu_status_parse_and_fallback(self):
        fake_out = "NVIDIA GeForce RTX 5070 Ti, 11264, 16384, 42, 58\n"
        with mock.patch.object(llama_hub.subprocess, "check_output", return_value=fake_out):
            st = llama_hub.gpu_status(ttl=0)
            self.assertTrue(st["available"])
            self.assertEqual(st["gpus"][0]["name"], "NVIDIA GeForce RTX 5070 Ti")
            self.assertEqual(st["gpus"][0]["vram_total_gb"], 16.0)
            self.assertEqual(st["gpus"][0]["temp_c"], 58)

        with mock.patch.object(llama_hub.subprocess, "check_output", side_effect=FileNotFoundError()):
            st2 = llama_hub.gpu_status(ttl=0)
            self.assertFalse(st2["available"])
            self.assertEqual(st2["gpus"], [])

    def test_models_status_custom_scan(self):
        with tempfile.TemporaryDirectory() as td:
            mdir = Path(td)
            (mdir / "custom-novel-14b.gguf").write_bytes(b"1234")
            (mdir / "custom-mmproj-f16.gguf").write_bytes(b"5678")
            st = llama_hub.models_status(mdir)
            self.assertEqual([x["filename"] for x in st["custom_ggufs"]], ["custom-novel-14b.gguf"])
            self.assertEqual([x["filename"] for x in st["custom_mmprojs"]], ["custom-mmproj-f16.gguf"])

    def test_runtime_routes_mounted_in_app(self):
        import app as ns_app

        paths = set(ns_app.app.openapi()["paths"].keys())
        self.assertIn("/api/runtime/status", paths)
        self.assertIn("/api/runtime/config", paths)
        self.assertIn("/api/runtime/llama/start", paths)
        self.assertIn("/api/runtime/llama/stop", paths)
        self.assertIn("/api/runtime/models", paths)
        summary = llama_hub._remote_providers_summary(ns_app.CONFIG, Path(ns_app.HERE))
        self.assertTrue(isinstance(summary, list) and len(summary) > 0)


if __name__ == "__main__":
    unittest.main()
