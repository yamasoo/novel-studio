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


if __name__ == "__main__":
    unittest.main()
