# -*- coding: utf-8 -*-
"""測試埠 8080 已有外部開啟模型時的詢問與直接沿用行為。"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from studio import llama_hub, providers


class TestLlamaExternalReuse(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        llama_hub._PROC = None
        llama_hub._META = {}
        llama_hub._EXTERNAL_REUSE_KEY = None
        llama_hub.save_config(
            self.root,
            {
                "server_bin": str(self.root / "llama-server.exe"),
                "port": 8080,
                "reuse_external": "ask",
                "roles": {"writing": {"model_path": str(self.root / "configured-model.gguf")}},
            },
        )

    def tearDown(self):
        llama_hub._EXTERNAL_REUSE_KEY = None
        self._tmp.cleanup()

    def test_ask_reuse_once_and_remember_session(self):
        asked = []

        def fake_ask(port, loaded_model, target_model):
            asked.append((port, loaded_model, target_model))
            return "reuse"

        with mock.patch.object(llama_hub, "probe_alive", return_value=True), \
             mock.patch.object(llama_hub, "probe_loaded_model", return_value="external-qwen.gguf"), \
             mock.patch.object(llama_hub, "_kill_orphan_llama_on_port") as kill_mock:
            st1 = llama_hub.start(self.root, role="writing", ask_external=fake_ask)
            self.assertEqual(len(asked), 1)
            self.assertEqual(asked[0], (8080, "external-qwen.gguf", "configured-model.gguf"))
            self.assertTrue(st1["external"] and st1["external_reused"])
            kill_mock.assert_not_called()

            # 同一工作階段同一個外部模型不再重複詢問
            st2 = llama_hub.start(self.root, role="writing", ask_external=fake_ask)
            self.assertEqual(len(asked), 1)
            self.assertTrue(st2["external_reused"])

    def test_ask_always_persists_policy(self):
        with mock.patch.object(llama_hub, "probe_alive", return_value=True), \
             mock.patch.object(llama_hub, "probe_loaded_model", return_value="external-qwen.gguf"):
            llama_hub.start(self.root, role="writing", ask_external=lambda **kw: "always")
            self.assertEqual(llama_hub.load_config(self.root)["reuse_external"], "always")

    def test_non_interactive_ask_raises_without_killing(self):
        with mock.patch.object(llama_hub, "probe_alive", return_value=True), \
             mock.patch.object(llama_hub, "probe_loaded_model", return_value="external-qwen.gguf"), \
             mock.patch.object(llama_hub, "_kill_orphan_llama_on_port") as kill_mock:
            with self.assertRaises(llama_hub.ExternalModelPrompt):
                llama_hub.start(self.root, role="writing", ask_external=None)
            kill_mock.assert_not_called()

    def test_chat_uses_external_loaded_model_id_for_strata(self):
        import json

        captured = {}

        class _FakeResp:
            headers = {"Content-Type": "application/json"}

            def read(self):
                return json.dumps({
                    "choices": [{"message": {"content": "ok"}}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 2},
                }).encode("utf-8")

            def close(self):
                pass

        class _FakeOpener:
            def open(self, req, timeout=None):
                captured["url"] = req.full_url
                captured["body"] = json.loads(req.data.decode("utf-8"))
                return _FakeResp()

        prov = {
            "id": "llamacpp",
            "base_url": "http://127.0.0.1:8080/v1",
            "model": "qwen3.8-flash-next-iq3_s",
        }
        with mock.patch.object(llama_hub, "probe_alive", return_value=True), \
             mock.patch.object(llama_hub, "probe_loaded_model", return_value="qwen4-35b-a3b-compact"), \
             mock.patch.object(providers, "_opener", return_value=_FakeOpener()):
            with llama_hub.with_ask_external(lambda **kw: "reuse"):
                text, _ = providers.chat(str(self.root), prov, [{"role": "user", "content": "hi"}])
        self.assertEqual(text, "ok")
        self.assertEqual(captured["body"]["model"], "qwen4-35b-a3b-compact")

    def test_chat_auto_rescues_local_reasoning_loop(self):
        import json

        bodies = []
        thinking_log = []

        class _LoopStreamResp:
            headers = {"Content-Type": "text/event-stream"}

            def __iter__(self):
                seg = "等等，我再確認一下這一章的咖啡店氛圍和角色站位是不是合理。"
                for _ in range(10):
                    ev = {"choices": [{"delta": {"reasoning_content": seg}}]}
                    yield ("data: " + json.dumps(ev, ensure_ascii=False) + "\n\n").encode("utf-8")
                yield b"data: [DONE]\n\n"

            def close(self):
                pass

        class _OkStreamResp:
            headers = {"Content-Type": "text/event-stream"}

            def __iter__(self):
                ev = {"choices": [{"delta": {"content": "雨滴打在咖啡館的落地窗上。"}, "finish_reason": "stop"}]}
                yield ("data: " + json.dumps(ev, ensure_ascii=False) + "\n\n").encode("utf-8")
                yield b"data: [DONE]\n\n"

            def close(self):
                pass

        class _FakeOpener:
            def open(self, req, timeout=None):
                bodies.append(json.loads(req.data.decode("utf-8")))
                return _LoopStreamResp() if len(bodies) == 1 else _OkStreamResp()

        prov = {
            "id": "llamacpp",
            "base_url": "http://127.0.0.1:8080/v1",
            "model": "qwen4-35b-a3b-compact",
        }
        with mock.patch.object(llama_hub, "probe_alive", return_value=True), \
             mock.patch.object(llama_hub, "probe_loaded_model", return_value="qwen4-35b-a3b-compact"), \
             mock.patch.object(providers, "_opener", return_value=_FakeOpener()):
            with llama_hub.with_ask_external(lambda **kw: "reuse"):
                text, _ = providers.chat(
                    str(self.root),
                    prov,
                    [{"role": "user", "content": "寫第21章"}],
                    on_thinking=thinking_log.append,
                )
        self.assertEqual(text, "雨滴打在咖啡館的落地窗上。")
        self.assertEqual(len(bodies), 2)
        self.assertEqual(bodies[1].get("chat_template_kwargs"), {"enable_thinking": False})
        self.assertEqual(bodies[1].get("reasoning_budget"), 0)
        self.assertTrue(any("思考迴圈" in t for t in thinking_log))

    def test_basalt_launch_spec_uses_matching_config_and_scans_models(self):
        import json

        broot = self.root / "basalt_app"
        bbin = broot / "bin" / "basalt.exe"
        bmod = broot / "models" / "sample-qwen.basalt"
        bmod_other = broot / "models" / "other-model.basalt"
        bbin.parent.mkdir(parents=True, exist_ok=True)
        bmod.parent.mkdir(parents=True, exist_ok=True)
        bbin.write_bytes(b"exe")
        bmod.write_bytes(b"0" * 1024)
        bmod_other.write_bytes(b"0" * 1024)
        (broot / "basalt_config.json").write_text(
            json.dumps({"version": 2, "models": [{"model": "models/sample-qwen.basalt"}], "server": {"port": 8080}}),
            encoding="utf-8",
        )
        cfg = llama_hub.save_config(self.root, {"basalt_bin": str(bbin)})

        # 有對應 basalt_config.json 時使用 serve --config
        spec1 = llama_hub._build_launch_spec(
            cfg,
            target_model=str(bmod),
            use_args="-ngl 99 -c 16384 -fa on",
            host="127.0.0.1",
            port=8080,
        )
        self.assertEqual(spec1["engine"], "basalt")
        self.assertEqual(spec1["cwd"], str(broot.resolve()))
        self.assertEqual(spec1["cmd"][:3], [str(bbin), "serve", "--config"])
        self.assertNotIn("-ngl", spec1["cmd"])

        # 無對應設定時改用 serve <model> 並過濾 llama.cpp 專用參數
        spec2 = llama_hub._build_launch_spec(
            cfg,
            target_model=str(bmod_other),
            use_args="-ngl 99 -c 16384 -fa on -ctk q8_0 --vision dynamic",
            host="127.0.0.1",
            port=8080,
        )
        self.assertEqual(spec2["engine"], "basalt")
        self.assertEqual(spec2["cmd"][:3], [str(bbin), "serve", str(bmod_other)])
        self.assertNotIn("-ngl", spec2["cmd"])
        self.assertNotIn("-fa", spec2["cmd"])
        self.assertIn("--vision", spec2["cmd"])

        # models_status 應掃描到 Basalt models/ 中的 .basalt 模型
        ms = llama_hub.models_status(self.root / "models", root=self.root)
        bnames = {m["filename"]: m for m in ms["basalt_models"]}
        self.assertIn("sample-qwen.basalt", bnames)
        self.assertTrue(bnames["sample-qwen.basalt"]["has_config"])
        self.assertIn("other-model.basalt", bnames)
        self.assertFalse(bnames["other-model.basalt"]["has_config"])


if __name__ == "__main__":
    unittest.main()
