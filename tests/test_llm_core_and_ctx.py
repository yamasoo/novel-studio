# -*- coding: utf-8 -*-
"""共用 LLM 核心（studio.llm_core）與顯式路由上下文（studio.app_ctx）單元測試。"""
import gc
import types
import unittest

import app as ns_app
from ntrans import llm as ntrans_llm
from picwrite import llm as picwrite_llm
from studio import app_ctx, llm_core, providers


class TestLLMCore(unittest.TestCase):
    def test_single_source_of_truth_constants(self):
        self.assertEqual(len(llm_core.GEMINI_SAFETY_OFF), 5)
        self.assertIs(providers.GEMINI_SAFETY_OFF, llm_core.GEMINI_SAFETY_OFF)
        self.assertIs(ntrans_llm._GEMINI_SAFETY_OFF, llm_core.GEMINI_SAFETY_OFF)
        self.assertIs(picwrite_llm._GEMINI_SAFETY_OFF, llm_core.GEMINI_SAFETY_OFF)
        self.assertIs(ntrans_llm.LLMError, llm_core.LLMError)
        self.assertIs(picwrite_llm.LLMError, llm_core.LLMError)

    def test_is_local_url(self):
        local_prov = next(p for p in providers.DEFAULT_PROVIDERS if p["id"] == "llamacpp")
        deepseek = next(p for p in providers.DEFAULT_PROVIDERS if p["id"] == "deepseek")
        self.assertTrue(llm_core.is_local_url(local_prov["base_url"]))
        self.assertTrue(llm_core.is_local_url(local_prov["base_url"].replace("127.0.0.1", "localhost")))
        self.assertTrue(llm_core.is_local_url(local_prov["base_url"].replace("127.0.0.1", "[::1]")))
        self.assertFalse(llm_core.is_local_url(deepseek["base_url"]))

    def test_is_gemini_native(self):
        gemini = next(p for p in providers.DEFAULT_PROVIDERS if p["id"] == "gemini")
        deepseek = next(p for p in providers.DEFAULT_PROVIDERS if p["id"] == "deepseek")
        self.assertTrue(llm_core.is_gemini_native(gemini))
        self.assertTrue(llm_core.is_gemini_native({"type": "openai", "base_url": gemini["base_url"]}))
        self.assertFalse(llm_core.is_gemini_native({"type": "gemini", "base_url": gemini["base_url"] + "/openai"}))
        self.assertFalse(llm_core.is_gemini_native(deepseek))

    def test_to_gemini_contents_text_and_multimodal(self):
        msgs = [
            {"role": "system", "content": "系統指令"},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "描述這張圖"},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
                ],
            },
            {"role": "assistant", "content": "好的"},
        ]
        sys_parts, contents = llm_core._to_gemini_contents(msgs)
        self.assertEqual(sys_parts, [{"text": "系統指令"}])
        self.assertEqual(len(contents), 2)
        self.assertEqual(contents[0]["role"], "user")
        self.assertEqual(contents[0]["parts"][0], {"text": "描述這張圖"})
        self.assertEqual(contents[0]["parts"][1], {"inlineData": {"mimeType": "image/png", "data": "AAAA"}})
        self.assertEqual(contents[1], {"role": "model", "parts": [{"text": "好的"}]})


class TestAppCtxAndLocks(unittest.TestCase):
    def test_resource_lock_manager_reclaims_unused_entries(self):
        mgr = app_ctx.ResourceLockManager()
        lk = mgr.get("book:temp-1")
        self.assertTrue(lk.acquire(blocking=False))
        self.assertFalse(mgr.get("book:temp-1").acquire(blocking=False))
        lk.release()
        self.assertEqual(len(mgr), 1)
        del lk
        gc.collect()
        self.assertEqual(len(mgr), 0)

    def test_app_context_delegates_public_and_dynamic_attrs(self):
        calls = []
        mod = types.SimpleNamespace(
            CONFIG={"library": "L1"},
            _restart={"requested": False},
            _book_list=lambda: ["b1"],
            _guard_book=lambda bid: calls.append(("book", bid)),
            _guard_pipeline=lambda bid: calls.append(("pipe", bid)),
        )
        ctx = app_ctx.AppContext.from_module(mod)
        self.assertEqual(ctx.book_list(), ["b1"])
        ctx.guard_book("b1")
        ctx.guard_pipeline("b1")
        ctx.request_restart()
        self.assertEqual(calls, [("book", "b1"), ("pipe", "b1")])
        self.assertTrue(mod._restart["requested"])
        # monkeypatch 動態可見
        mod.CONFIG = {"library": "L2"}
        self.assertEqual(ctx.CONFIG["library"], "L2")

    def test_lock_key_for_path(self):
        self.assertEqual(ns_app._lock_key_for_path("/api/books/my%20book/chapters"), "book:my book")
        self.assertEqual(ns_app._lock_key_for_path("/api/shared/file"), "shared")
        self.assertEqual(ns_app._lock_key_for_path("/api/ntrans/books/t1/translate"), "ntrans:t1")
        self.assertEqual(ns_app._lock_key_for_path("/api/picwrite/projects/p1/generate"), "picwrite:p1")
        self.assertIsNone(ns_app._lock_key_for_path("/api/config"))
        self.assertIs(ns_app.app.state.ctx, ns_app.APP_CTX)


if __name__ == "__main__":
    unittest.main()
