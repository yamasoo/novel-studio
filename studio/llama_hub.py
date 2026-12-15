# -*- coding: utf-8 -*-
"""novel-studio 全站統一本機推論底座與資源監控中心（純標準函式庫）。

職責：
  1. 唯一管理本機 llama-server 子行程，供長篇寫作（writing）、翻譯（translation）、
     看圖寫作（picwrite_llm）與看圖 VLM（vision_vlm，含 --mmproj）四個槽位互斥熱切換。
  2. 提供閒置自動釋放 VRAM（預設 10 分鐘）、Ctrl+C／程式結束確實回收、
     以及 Windows 孤兒 llama-server 行程安全回收（核對映像名稱，絕不誤殺其他程式）。
  3. 透過 nvidia-smi 提供即時 GPU VRAM／負載／溫度遙測（無 NVIDIA 顯卡時優雅降級）。
  4. 提供全站統一的模型庫清單（寫作／翻譯／VLM／WD14＋自訂掃描）與斷點續傳下載。
"""
import atexit
import contextvars
from contextlib import contextmanager
import json
import os
import shlex
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from fastapi import APIRouter, Body, Query

_FEKIT_PY = str(Path(__file__).resolve().parent.parent / "vendor" / "fekit" / "py")
if _FEKIT_PY not in sys.path and Path(_FEKIT_PY).is_dir():
    sys.path.insert(0, _FEKIT_PY)

from fekit import ApiError, JobError, JobRunner, JobStopped  # noqa: E402

ROLE_LABELS = {
    "writing": "長篇寫作 LLM",
    "translation": "小說翻譯 LLM",
    "picwrite_llm": "看圖寫作 LLM",
    "vision_vlm": "看圖反推 VLM（--mmproj）",
}

DEFAULT_CONFIG = {
    "server_bin": "",
    "basalt_bin": "",
    "host": "127.0.0.1",
    "port": 8080,
    "auto_start": True,
    "reuse_external": "ask",          # ask（詢問使用者）| always（一律直接沿用）| replace（自動關閉並切換）
    "idle_unload_minutes": 10,
    "roles": {
        "writing": {
            "model_path": "",
            "mmproj_path": "",
            "args": "-ngl 99 -c 16384 -fa on -ctk q8_0 -ctv q8_0 -np 1",
        },
        "translation": {
            "model_path": "",
            "mmproj_path": "",
            "args": "-ngl 99 -c 8192 -fa on -np 1",
        },
        "picwrite_llm": {
            "model_path": "",
            "mmproj_path": "",
            "args": "-ngl 99 -c 16384 -fa on -ctk q8_0 -ctv q8_0 -np 1",
        },
        "vision_vlm": {
            "model_path": "",
            "mmproj_path": "",
            "args": "-ngl 99 -c 8192 -fa on -ctk q8_0 -ctv q8_0 -np 1",
        },
    },
}

UNIFIED_MODELS = [
    # ── 小說寫作 / 看圖創作（依顯卡分級標示） ──
    {
        "id": "gemma4_26b_a4b_uncensored_basalt",
        "kind": "writing",
        "name": "Gemma-4-26B-A4B-Uncensored（Basalt NVFP4-F8，16GB 寫作旗艦）",
        "tag": "長篇敘事旗艦・無審查・Basalt 專用",
        "gpu_tier": "推薦顯卡：16GB VRAM（RTX 5060 Ti 16G / 5070 Ti+，需 Basalt 0.6.0+）",
        "vram": "約 14–16 GB（含自動動態分流）",
        "size_mb": 17600,
        "files": [
            {
                "role": "model",
                "relpath": "TrevorJS_gemma-4-26B-A4B-it-uncensored-NVFP4-F8.basalt",
                "url": "https://huggingface.co/geoffsym/TrevorJS_gemma-4-26B-A4B-it-uncensored-basalt/resolve/main/TrevorJS_gemma-4-26B-A4B-it-uncensored-NVFP4-F8.basalt",
                "min_bytes": 1000 * 1024 * 1024,
            }
        ],
    },
    {
        "id": "gemma4_26b_a4b_heretic_iq4xs",
        "kind": "writing",
        "name": "Gemma-4-26B-A4B-Heretic（IQ4_XS GGUF，llama.cpp 旗艦）",
        "tag": "Heretic 去拒絕・MoE 3.8B 激活・無審查",
        "gpu_tier": "推薦顯卡：16GB VRAM（可搭 --n-cpu-moe 分流）或 24GB VRAM 全載入",
        "vram": "約 15–17 GB（含 KV Cache）",
        "size_mb": 14440,
        "files": [
            {
                "role": "model",
                "relpath": "gemma-4-26B-A4B-it-ultra-uncensored-heretic.IQ4_XS.gguf",
                "url": "https://huggingface.co/mradermacher/gemma-4-26B-A4B-it-ultra-uncensored-heretic-GGUF/resolve/main/gemma-4-26B-A4B-it-ultra-uncensored-heretic.IQ4_XS.gguf",
                "min_bytes": 1000 * 1024 * 1024,
            }
        ],
    },
    {
        "id": "gemma4_12b_abl_q6k",
        "kind": "writing",
        "name": "Gemma-4-12B-Abliterated（Q6_K GGUF，16GB 全 VRAM 長文）",
        "tag": "全 VRAM 零分流・可開 32K+ 上下文・無審查",
        "gpu_tier": "推薦顯卡：12–16GB VRAM（RTX 4060 Ti 16G / 5070 Ti / 4080+）",
        "vram": "約 10–12 GB",
        "size_mb": 10025,
        "files": [
            {
                "role": "model",
                "relpath": "gemma-4-12B-it-abliterated-uncensored.Q6_K.gguf",
                "url": "https://huggingface.co/mradermacher/gemma-4-12B-it-abliterated-uncensored-GGUF/resolve/main/gemma-4-12B-it-abliterated-uncensored.Q6_K.gguf",
                "min_bytes": 1000 * 1024 * 1024,
            }
        ],
    },
    {
        "id": "qwen3_14b_abl_q5km",
        "kind": "writing",
        "name": "Qwen3-14B-abliterated（Q5_K_M，16GB 主力）",
        "tag": "繁中長文・無審查",
        "gpu_tier": "推薦顯卡：16GB VRAM（RTX 4060 Ti 16G / 5070 Ti / 4080+）",
        "vram": "約 11–13 GB",
        "size_mb": 10500,
        "files": [
            {
                "role": "model",
                "relpath": "Huihui-Qwen3-14B-abliterated.Q5_K_M.gguf",
                "url": "https://huggingface.co/mradermacher/Qwen3-14B-abliterated-GGUF/resolve/main/Qwen3-14B-abliterated.Q5_K_M.gguf",
                "min_bytes": 1000 * 1024 * 1024,
            }
        ],
    },
    {
        "id": "qwen3_14b_abl_q4km",
        "kind": "writing",
        "name": "Qwen3-14B-abliterated（Q4_K_M，省顯存／大上下文）",
        "tag": "繁中長文・可開 32K",
        "gpu_tier": "推薦顯卡：12–16GB VRAM（RTX 3060 12G / 4070 / 5070 Ti）",
        "vram": "約 9–11 GB",
        "size_mb": 9000,
        "files": [
            {
                "role": "model",
                "relpath": "Huihui-Qwen3-14B-abliterated.Q4_K_M.gguf",
                "url": "https://huggingface.co/mradermacher/Qwen3-14B-abliterated-GGUF/resolve/main/Qwen3-14B-abliterated.Q4_K_M.gguf",
                "min_bytes": 1000 * 1024 * 1024,
            }
        ],
    },
    {
        "id": "gemma3_12b_abl_q6k",
        "kind": "writing",
        "name": "Gemma-3-12B-it-abliterated（Q6_K，畫面與文采）",
        "tag": "感官描寫強・無審查",
        "gpu_tier": "推薦顯卡：12–16GB VRAM（RTX 4070 / 5070 Ti+）",
        "vram": "約 10–12 GB",
        "size_mb": 10000,
        "files": [
            {
                "role": "model",
                "relpath": "gemma-3-12b-it-abliterated-Q6_K.gguf",
                "url": "https://huggingface.co/bartowski/mlabonne_gemma-3-12b-it-abliterated-GGUF/resolve/main/mlabonne_gemma-3-12b-it-abliterated-Q6_K.gguf",
                "min_bytes": 1000 * 1024 * 1024,
            }
        ],
    },
    # ── 小說翻譯（與 ntrans 共用） ──
    {
        "id": "hy_mt3_7b_q4km",
        "kind": "translation",
        "name": "Tencent Hy-MT3-7B（Q4_K_M，多語翻譯首選）",
        "tag": "中↔日 / 中↔英 102 語",
        "gpu_tier": "推薦顯卡：8GB+ VRAM（RTX 3060 / 4060 8G 起）",
        "vram": "約 6–8 GB",
        "size_mb": 4700,
        "files": [
            {
                "role": "model",
                "relpath": "Hy-MT3-7B-Q4_K_M.gguf",
                "url": "https://huggingface.co/tencent/Hy-MT3-7B-GGUF/resolve/main/Hy-MT3-7B-Q4_K_M.gguf",
                "min_bytes": 500 * 1024 * 1024,
            }
        ],
    },
    {
        "id": "hy_mt3_30b_a3b_q4km",
        "kind": "translation",
        "name": "Tencent Hy-MT3-30B-A3B（Q4_K_M，MoE 旗艦）",
        "tag": "中↔日 / 中↔英 旗艦（3B 激活）",
        "gpu_tier": "推薦顯卡：24GB VRAM（RTX 3090 / 4090）或 16GB+32GB RAM 混合",
        "vram": "約 20–24 GB VRAM/RAM",
        "size_mb": 19000,
        "files": [
            {
                "role": "model",
                "relpath": "Hy-MT3-30B-A3B-Q4_K_M.gguf",
                "url": "https://huggingface.co/tencent/Hy-MT3-30B-A3B-GGUF/resolve/main/Hy-MT3-30B-A3B-Q4_K_M.gguf",
                "min_bytes": 1000 * 1024 * 1024,
            }
        ],
    },
    {
        "id": "sakura_14b_iq4xs",
        "kind": "translation",
        "name": "SakuraLLM-14B v1.0（IQ4_XS，日→中輕小說省顯存）",
        "tag": "日→中 輕小說旗艦",
        "gpu_tier": "推薦顯卡：12GB+ VRAM（RTX 3060 12G / 4070 / 5070 Ti）",
        "vram": "約 10–12 GB",
        "size_mb": 8400,
        "files": [
            {
                "role": "model",
                "relpath": "sakura-14b-qwen2.5-v1.0-iq4xs.gguf",
                "url": "https://huggingface.co/SakuraLLM/Sakura-14B-Qwen2.5-v1.0-GGUF/resolve/main/sakura-14b-qwen2.5-v1.0-iq4xs.gguf",
                "min_bytes": 1000 * 1024 * 1024,
            }
        ],
    },
    {
        "id": "sakura_14b_q6k",
        "kind": "translation",
        "name": "SakuraLLM-14B v1.0（Q6_K，日→中輕小說高畫質）",
        "tag": "日→中 輕小說旗艦",
        "gpu_tier": "推薦顯卡：16GB VRAM（RTX 4060 Ti 16G / 5070 Ti / 4080+）",
        "vram": "約 14–16 GB",
        "size_mb": 12400,
        "files": [
            {
                "role": "model",
                "relpath": "sakura-14b-qwen2.5-v1.0-q6k.gguf",
                "url": "https://huggingface.co/SakuraLLM/Sakura-14B-Qwen2.5-v1.0-GGUF/resolve/main/sakura-14b-qwen2.5-v1.0-q6k.gguf",
                "min_bytes": 1000 * 1024 * 1024,
            }
        ],
    },
    {
        "id": "sakura_1_5b_q5ks",
        "kind": "translation",
        "name": "SakuraLLM-1.5B v1.0（Q5_K_S，極速輕量）",
        "tag": "日→中 輕量備選",
        "gpu_tier": "推薦顯卡：4GB VRAM 入門卡或純 CPU 皆可",
        "vram": "約 2–4 GB",
        "size_mb": 1100,
        "files": [
            {
                "role": "model",
                "relpath": "sakura-1.5b-qwen2.5-v1.0-Q5KS.gguf",
                "url": "https://huggingface.co/shing3232/Sakura-1.5B-Qwen2.5-v1.0-GGUF-IMX/resolve/main/sakura-1.5b-qwen2.5-v1.0-Q5KS.gguf",
                "min_bytes": 100 * 1024 * 1024,
            }
        ],
    },
    # ── 看圖反推 VLM（--mmproj） ──
    {
        "id": "joycaption_beta1_q4km",
        "kind": "vlm",
        "name": "JoyCaption Beta One（Q4_K_M + mmproj，NSFW 反推首選）",
        "tag": "看圖反推・SFW/NSFW 零拒答",
        "gpu_tier": "推薦顯卡：8GB+ VRAM（RTX 4060 8G / 5070 Ti 皆順跑）",
        "vram": "約 6–7 GB",
        "size_mb": 5900,
        "files": [
            {
                "role": "model",
                "relpath": "llama-joycaption-beta-one-hf-llava.Q4_K_M.gguf",
                "url": "https://huggingface.co/mradermacher/llama-joycaption-beta-one-hf-llava-GGUF/resolve/main/llama-joycaption-beta-one-hf-llava.Q4_K_M.gguf",
                "min_bytes": 500 * 1024 * 1024,
            },
            {
                "role": "mmproj",
                "relpath": "llama-joycaption-beta-one-llava-mmproj-model-f16.gguf",
                "url": "https://huggingface.co/concedo/llama-joycaption-beta-one-hf-llava-mmproj-gguf/resolve/main/llama-joycaption-beta-one-llava-mmproj-model-f16.gguf",
                "min_bytes": 100 * 1024 * 1024,
            },
        ],
    },
    {
        "id": "qwen25_vl_7b_abl_q4km",
        "kind": "vlm",
        "name": "Qwen2.5-VL-7B-abliterated（Q4_K_M + mmproj，中文看圖）",
        "tag": "直出繁中描述・無審查",
        "gpu_tier": "推薦顯卡：8GB+ VRAM（RTX 4060 8G / 5070 Ti 皆順跑）",
        "vram": "約 6–7 GB",
        "size_mb": 6100,
        "files": [
            {
                "role": "model",
                "relpath": "Qwen2.5-VL-7B-Instruct-abliterated.Q4_K_M.gguf",
                "url": "https://huggingface.co/mradermacher/Qwen2.5-VL-7B-Instruct-abliterated-GGUF/resolve/main/Qwen2.5-VL-7B-Instruct-abliterated.Q4_K_M.gguf",
                "min_bytes": 500 * 1024 * 1024,
            },
            {
                "role": "mmproj",
                "relpath": "Qwen2.5-VL-7B-Instruct-abliterated.mmproj-f16.gguf",
                "url": "https://huggingface.co/mradermacher/Qwen2.5-VL-7B-Instruct-abliterated-GGUF/resolve/main/Qwen2.5-VL-7B-Instruct-abliterated.mmproj-f16.gguf",
                "min_bytes": 100 * 1024 * 1024,
            },
        ],
    },
    # ── WD14 ONNX（0 VRAM） ──
    {
        "id": "wd_eva02_large_v3",
        "kind": "wd14",
        "name": "WD14 EVA02-Large v3（ONNX，最高精度標籤反推）",
        "tag": "二次元/插畫首選・0 VRAM",
        "gpu_tier": "純 CPU 執行（免獨顯、不佔 VRAM）",
        "vram": "CPU 執行（約 1.2 GB）",
        "size_mb": 1220,
        "files": [
            {
                "role": "onnx",
                "relpath": "wd14/wd-eva02-large-tagger-v3/model.onnx",
                "url": "https://huggingface.co/SmilingWolf/wd-eva02-large-tagger-v3/resolve/main/model.onnx",
                "min_bytes": 100 * 1024 * 1024,
            },
            {
                "role": "tags",
                "relpath": "wd14/wd-eva02-large-tagger-v3/selected_tags.csv",
                "url": "https://huggingface.co/SmilingWolf/wd-eva02-large-tagger-v3/resolve/main/selected_tags.csv",
                "min_bytes": 50 * 1024,
            },
        ],
    },
]

_MODEL_MAP = {m["id"]: m for m in UNIFIED_MODELS}

_LOCK = threading.Lock()
_PROC = None
_META = {}
_LAST_USED = 0.0
_IDLE_MINUTES = 10
_WATCHDOG_STARTED = False
_LAST_HOST = "127.0.0.1"
_LAST_PORT = 8080
_EXTERNAL_REUSE_KEY = None            # (host, port, loaded_name)：本工作階段已確認直接沿用的外部模型
_ASK_EXTERNAL_CTX = contextvars.ContextVar("llama_hub_ask_external", default=None)
REUSE_EXTERNAL_MODES = ("ask", "always", "replace")


@contextmanager
def with_ask_external(fn):
    """在呼叫 providers.chat 期間掛上互動確認回呼（不改動 providers.chat 函式簽名）。"""
    tok = _ASK_EXTERNAL_CTX.set(fn)
    try:
        yield
    finally:
        _ASK_EXTERNAL_CTX.reset(tok)


class LlamaHubError(Exception):
    pass


class ExternalModelPrompt(LlamaHubError):
    """埠上已有外部啟動的 llama-server 模型，需由使用者確認是否直接使用或替換。"""

    def __init__(self, port, loaded_model, target_model):
        self.port = int(port)
        self.loaded_model = str(loaded_model or "")
        self.target_model = str(target_model or "")
        super().__init__(
            "埠 %d 已有外部啟動的模型「%s」在執行；請先確認要直接使用它，或改為切換成「%s」。"
            % (self.port, self.loaded_model or "未知模型", self.target_model or "設定的模型")
        )


def _no_proxy_opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _cfg_path(root):
    return Path(root).resolve() / "llama_hub.json"


def _deep_merge_cfg(raw):
    reuse_raw = str((raw or {}).get("reuse_external") or "ask").strip().lower()
    out = {
        "server_bin": str((raw or {}).get("server_bin") or "").strip(),
        "basalt_bin": str((raw or {}).get("basalt_bin") or "").strip(),
        "host": str((raw or {}).get("host") or "127.0.0.1").strip() or "127.0.0.1",
        "port": int((raw or {}).get("port") or 8080),
        "auto_start": (raw or {}).get("auto_start", True) is not False,
        "reuse_external": reuse_raw if reuse_raw in REUSE_EXTERNAL_MODES else "ask",
        "idle_unload_minutes": max(0, int((raw or {}).get("idle_unload_minutes", 10))),
        "roles": {},
    }
    raw_roles = (raw or {}).get("roles") if isinstance((raw or {}).get("roles"), dict) else {}
    for rkey, rdef in DEFAULT_CONFIG["roles"].items():
        rr = raw_roles.get(rkey) if isinstance(raw_roles.get(rkey), dict) else {}
        out["roles"][rkey] = {
            "model_path": str(rr.get("model_path") or "").strip(),
            "mmproj_path": str(rr.get("mmproj_path") or "").strip(),
            "args": str(rr.get("args") if rr.get("args") is not None else rdef["args"]).strip(),
        }
    return out


def load_config(root):
    p = _cfg_path(root)
    if p.is_file():
        try:
            return _deep_merge_cfg(json.loads(p.read_text(encoding="utf-8")))
        except Exception:
            pass
    # 首次載入時若存在 ntrans.config.json，自動繼承 server_bin 與翻譯模型路徑
    seed = json.loads(json.dumps(DEFAULT_CONFIG))
    nt_cfg = Path(root).resolve() / "ntrans.config.json"
    if nt_cfg.is_file():
        try:
            nt = json.loads(nt_cfg.read_text(encoding="utf-8"))
            ll = nt.get("llama") or {}
            if ll.get("server_bin"):
                seed["server_bin"] = str(ll["server_bin"]).strip()
            if ll.get("host"):
                seed["host"] = str(ll["host"]).strip()
            if ll.get("port"):
                seed["port"] = int(ll["port"])
            if ll.get("model_path"):
                seed["roles"]["translation"]["model_path"] = str(ll["model_path"]).strip()
        except Exception:
            pass
    return _deep_merge_cfg(seed)


def save_config(root, patch):
    cur = load_config(root)
    if isinstance(patch, dict):
        for k in ("server_bin", "basalt_bin", "host", "port", "auto_start", "reuse_external", "idle_unload_minutes"):
            if k in patch:
                cur[k] = patch[k]
        if isinstance(patch.get("roles"), dict):
            for rk, rv in patch["roles"].items():
                if rk in cur["roles"] and isinstance(rv, dict):
                    cur["roles"][rk].update(rv)
    merged = _deep_merge_cfg(cur)
    p = _cfg_path(root)
    if p.is_file():
        p.with_name(p.name + ".bak").write_bytes(p.read_bytes())
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, p)
    touch(merged["idle_unload_minutes"])
    return merged


def touch(idle_minutes=None):
    global _LAST_USED, _IDLE_MINUTES
    _LAST_USED = time.time()
    if idle_minutes is not None:
        try:
            _IDLE_MINUTES = max(0, int(idle_minutes))
        except (TypeError, ValueError):
            pass


def _start_watchdog_once():
    global _WATCHDOG_STARTED
    if _WATCHDOG_STARTED:
        return
    _WATCHDOG_STARTED = True

    def _loop():
        while True:
            time.sleep(30)
            try:
                idle_min = int(_IDLE_MINUTES or 0)
                if idle_min <= 0:
                    continue
                with _LOCK:
                    if _proc_running() and _LAST_USED > 0 and (time.time() - _LAST_USED) >= idle_min * 60:
                        _stop_locked()
            except Exception:
                continue

    threading.Thread(target=_loop, name="ns-llama-hub-idle", daemon=True).start()


def probe_alive(host, port, timeout=1.2):
    # Windows 本機未開埠時 urllib 逐一試兩個路徑會疊加連線逾時；先用短逾時 TCP 探測快速判定。
    import socket
    try:
        with socket.create_connection((host, int(port)), timeout=min(float(timeout), 0.25)):
            pass
    except OSError:
        return False
    opener = _no_proxy_opener()
    for path in ("/health", "/v1/models"):
        url = "http://%s:%d%s" % (host, int(port), path)
        try:
            with opener.open(url, timeout=timeout) as resp:
                if 200 <= resp.status < 300:
                    return True
        except Exception:
            continue
    return False


def probe_loaded_model(host, port, timeout=1.0):
    opener = _no_proxy_opener()
    url = "http://%s:%d/v1/models" % (host, int(port))
    try:
        with opener.open(url, timeout=timeout) as resp:
            if not (200 <= resp.status < 300):
                return ""
            data = json.loads(resp.read().decode("utf-8", "replace"))
            items = data.get("data") or data.get("models") or []
            if items and isinstance(items[0], dict):
                return str(items[0].get("id") or items[0].get("name") or items[0].get("model") or "").strip()
    except Exception:
        return ""
    return ""


def _proc_running():
    return _PROC is not None and _PROC.poll() is None


def _same_name(a, b):
    a_s, b_s = str(a or "").strip(), str(b or "").strip()
    if not a_s and not b_s:
        return True
    if not a_s or not b_s:
        return False
    return Path(a_s).name.lower() == Path(b_s).name.lower() or a_s.lower() == b_s.lower()


def _find_llama_pids_on_port(port):
    pids = set()
    if os.name != "nt":
        return []
    try:
        out = subprocess.check_output(
            ["netstat", "-ano", "-p", "TCP"],
            text=True,
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=5,
        )
        needle = ":%d" % int(port)
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[0].upper() == "TCP" and parts[3].upper() == "LISTENING":
                if parts[1].endswith(needle):
                    try:
                        pids.add(int(parts[4]))
                    except ValueError:
                        pass
    except Exception:
        return []
    verified = []
    for pid in pids:
        try:
            info = subprocess.check_output(
                ["tasklist", "/FI", "PID eq %d" % pid, "/FO", "CSV", "/NH"],
                text=True,
                errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=5,
            )
            first_col = info.strip().split(",")[0].strip('"').lower()
            if "llama-server" in first_col or first_col.startswith("llama") or first_col.startswith("basalt"):
                verified.append(pid)
        except Exception:
            continue
    return verified


def _kill_orphan_llama_on_port(host, port):
    pids = _find_llama_pids_on_port(port)
    if not pids:
        return False
    for pid in pids:
        try:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/F", "/T"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    timeout=8,
                )
            else:
                os.kill(pid, 15)
        except Exception:
            continue
    deadline = time.time() + 6.0
    while time.time() < deadline:
        if not probe_alive(host, port, timeout=0.6):
            return True
        time.sleep(0.3)
    return not probe_alive(host, port, timeout=0.6)


def _stop_locked():
    global _PROC, _META
    if _PROC is not None:
        try:
            if _PROC.poll() is None:
                _PROC.terminate()
                try:
                    _PROC.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    _PROC.kill()
        except Exception:
            pass
    _PROC = None
    _META = {}


def stop(*, host=None, port=None, force_port=True):
    global _EXTERNAL_REUSE_KEY
    h = host or _LAST_HOST
    p = port or _LAST_PORT
    with _LOCK:
        _EXTERNAL_REUSE_KEY = None
        _stop_locked()
        if force_port and p and probe_alive(h, p, timeout=0.6):
            _kill_orphan_llama_on_port(h, p)


def confirm_use_external(root=None, host=None, port=None):
    """標記本工作階段直接使用目前埠上外部啟動的 llama-server，不自動關閉切換。"""
    global _EXTERNAL_REUSE_KEY
    cfg = load_config(root) if root else _deep_merge_cfg({})
    h = host or cfg["host"]
    p = int(port or cfg["port"] or 8080)
    if not probe_alive(h, p, timeout=1.0):
        raise LlamaHubError("埠 %d 目前沒有執行中的 llama-server" % p)
    loaded_raw = probe_loaded_model(h, p, timeout=1.0)
    loaded_name = Path(loaded_raw).name if loaded_raw else ""
    with _LOCK:
        _EXTERNAL_REUSE_KEY = (h, p, loaded_name)
    touch(cfg["idle_unload_minutes"])
    return status(root)


_TRANSLATION_ONLY_HINTS = ("hy-mt", "hunyuan-mt", "sakura-")
_VLM_ONLY_HINTS = ("joycaption", "mmproj")
_LLAMA_ONLY_VAL_FLAGS = {"-ngl", "--n-gpu-layers", "-c", "--ctx-size", "-fa", "--flash-attn", "-ctk", "--cache-type-k", "-ctv", "--cache-type-v", "-np", "--parallel", "--mmproj", "-m", "--model", "--host", "--port"}


def _is_basalt_model(path):
    return str(path or "").strip().lower().endswith(".basalt")


def _is_basalt_bin(path):
    s = str(path or "").strip()
    return bool(s) and Path(s).stem.lower().startswith("basalt")


def _basalt_root(basalt_bin):
    s = str(basalt_bin or "").strip()
    if not s:
        return None
    p = Path(s).resolve()
    return p.parent.parent if p.parent.name.lower() == "bin" else p.parent


def _find_matching_basalt_config(basalt_bin, target_model):
    broot = _basalt_root(basalt_bin)
    if not broot:
        return None
    cfg_file = broot / "basalt_config.json"
    if not cfg_file.is_file():
        return None
    target_name = Path(str(target_model or "")).name.lower()
    if not target_name:
        return None
    try:
        data = json.loads(cfg_file.read_text(encoding="utf-8"))
    except Exception:
        return None
    models = data.get("models") if isinstance(data, dict) else None
    if isinstance(models, list):
        for item in models:
            m = item.get("model") if isinstance(item, dict) else ""
            if m and Path(str(m)).name.lower() == target_name:
                return cfg_file
    return None


def _filter_basalt_args(use_args):
    if not use_args:
        return []
    tokens = shlex.split(use_args, posix=(os.name != "nt"))
    out = []
    skip_next = False
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        i += 1
        if skip_next:
            skip_next = False
            continue
        low = tok.lower()
        if low in ("-c", "--ctx-size"):
            if i < len(tokens):
                out.extend(["--max-context", tokens[i]])
                i += 1
            continue
        if low.startswith(("-c=", "--ctx-size=")):
            val = tok.split("=", 1)[1]
            if val:
                out.extend(["--max-context", val])
            continue
        if low in _LLAMA_ONLY_VAL_FLAGS:
            skip_next = True
            continue
        if any(low.startswith(flag + "=") for flag in _LLAMA_ONLY_VAL_FLAGS):
            continue
        if tok.startswith("--"):
            out.append(tok)
            if "=" not in tok and i < len(tokens) and not tokens[i].startswith("-"):
                out.append(tokens[i])
                i += 1
    return out


def _build_launch_spec(
    cfg,
    *,
    target_model,
    target_mmproj="",
    use_args="",
    host="127.0.0.1",
    port=8080,
    server_bin_override=None,
    basalt_bin_override=None,
):
    use_basalt = _is_basalt_model(target_model) or _is_basalt_bin(server_bin_override or "")
    if use_basalt:
        exe = (
            str(basalt_bin_override or "").strip()
            or (str(server_bin_override or "").strip() if _is_basalt_bin(server_bin_override) else "")
            or str(cfg.get("basalt_bin") or "").strip()
        )
        if not exe or not Path(exe).is_file():
            raise LlamaHubError("找不到 basalt.exe 執行檔：請至設定頁「本機引擎與模型中心」填入 Basalt 路徑")
        broot = _basalt_root(exe) or Path(exe).resolve().parent
        matched_cfg = _find_matching_basalt_config(exe, target_model)
        if matched_cfg:
            cmd = [exe, "serve", "--config", str(matched_cfg), "--host", host, "--port", str(port), "--fit-max-tokens"]
        else:
            extra = _filter_basalt_args(use_args)
            extra_low = {t.split("=", 1)[0].lower() for t in extra}
            cmd = [exe, "serve", target_model, "--host", host, "--port", str(port)]
            if "--max-context" not in extra_low:
                cmd.extend(["--max-context", "32768"])
            if "--fit-max-tokens" not in extra_low:
                cmd.append("--fit-max-tokens")
            cmd.extend(extra)
        return {
            "engine": "basalt",
            "exe": exe,
            "cmd": cmd,
            "cwd": str(broot),
            "config_file": str(matched_cfg) if matched_cfg else "",
        }

    exe = str(server_bin_override or cfg.get("server_bin") or "").strip()
    if not exe or not Path(exe).is_file():
        raise LlamaHubError("找不到 llama-server 執行檔：請至設定頁「本機引擎與模型中心」填入路徑")
    cmd = [exe, "-m", target_model, "--host", host, "--port", str(port)]
    if target_mmproj:
        cmd.extend(["--mmproj", target_mmproj])
    if use_args:
        cmd.extend(shlex.split(use_args, posix=(os.name != "nt")))
    return {
        "engine": "llama.cpp",
        "exe": exe,
        "cmd": cmd,
        "cwd": str(Path(exe).resolve().parent),
        "config_file": "",
    }


def _find_default_gguf(models_dir, role="writing"):
    if not models_dir:
        return ""
    p = Path(models_dir)
    if not p.is_dir():
        return ""
    ggufs = sorted(f for f in p.glob("*.gguf") if "mmproj" not in f.name.lower())
    if not ggufs:
        return ""
    if role in ("writing", "picwrite_llm"):
        # 寫作槽位絕不誤抓翻譯專用模型（Hy-MT / Sakura）或純 Caption VLM（JoyCaption）
        writing_cands = [
            f for f in ggufs
            if not any(h in f.name.lower() for h in _TRANSLATION_ONLY_HINTS + _VLM_ONLY_HINTS)
        ]
        return str(writing_cands[0]) if writing_cands else ""
    if role == "translation":
        trans_cands = [f for f in ggufs if any(h in f.name.lower() for h in _TRANSLATION_ONLY_HINTS)]
        return str(trans_cands[0]) if trans_cands else str(ggufs[0])
    return str(ggufs[0])


def status(root=None, models_dir=None):
    cfg = load_config(root) if root else _deep_merge_cfg({})
    host, port = cfg["host"], cfg["port"]
    managed = _proc_running()
    alive = probe_alive(host, port, timeout=0.7)
    loaded_raw = probe_loaded_model(host, port, timeout=0.7) if alive else ""
    active_path = _META.get("model_path") if managed else ""
    active_mmproj = _META.get("mmproj_path") if managed else ""
    active_role = _META.get("role") if managed else ""
    loaded_name = Path(active_path).name if active_path else (Path(loaded_raw).name if loaded_raw else "")
    idle_sec = int(max(0, time.time() - _LAST_USED)) if (managed and _LAST_USED > 0) else 0
    idle_limit = int(cfg["idle_unload_minutes"]) * 60
    rem = max(0, idle_limit - idle_sec) if (managed and idle_limit > 0) else None
    external = bool(alive and not managed)
    reused = bool(external and (cfg["reuse_external"] == "always" or _EXTERNAL_REUSE_KEY == (host, port, loaded_name)))
    return {
        "host": host,
        "port": port,
        "base_url": "http://%s:%d/v1" % (host, port),
        "server_bin": cfg["server_bin"],
        "bin_exists": bool(cfg["server_bin"] and Path(cfg["server_bin"]).is_file()),
        "basalt_bin": cfg["basalt_bin"],
        "basalt_exists": bool(cfg["basalt_bin"] and Path(cfg["basalt_bin"]).is_file()),
        "engine": _META.get("engine", "") if managed else "",
        "running": alive or managed,
        "ready": alive,
        "managed": managed,
        "external": external,
        "external_reused": reused,
        "reuse_external": cfg["reuse_external"],
        "pid": _PROC.pid if managed else None,
        "active_role": active_role,
        "active_role_label": ROLE_LABELS.get(active_role, ""),
        "active_model": active_path,
        "active_mmproj": active_mmproj,
        "vision_active": bool(active_mmproj),
        "loaded_model": loaded_name,
        "loaded_model_id": loaded_raw,
        "idle_unload_minutes": cfg["idle_unload_minutes"],
        "idle_seconds": idle_sec,
        "idle_remaining_seconds": rem,
    }


def start(
    root,
    *,
    role="writing",
    model_path_override=None,
    mmproj_path_override=None,
    args_override=None,
    server_bin_override=None,
    basalt_bin_override=None,
    host_override=None,
    port_override=None,
    models_dir=None,
    wait_seconds=60,
    ask_external=None,
    force_replace=False,
):
    global _PROC, _META, _LAST_HOST, _LAST_PORT, _EXTERNAL_REUSE_KEY
    cfg = load_config(root)
    host = str(host_override or cfg["host"]).strip() or "127.0.0.1"
    port = int(port_override or cfg["port"] or 8080)
    _LAST_HOST, _LAST_PORT = host, port
    server_bin = str(server_bin_override or cfg["server_bin"]).strip()
    role_key = role if role in cfg["roles"] else "writing"
    rcfg = cfg["roles"][role_key]

    target_model = str(model_path_override or "").strip() or rcfg["model_path"]
    if not target_model and role_key == "picwrite_llm":
        target_model = cfg["roles"]["writing"]["model_path"]
    if not target_model and models_dir:
        target_model = _find_default_gguf(models_dir, role=role_key)

    target_mmproj = (
        str(mmproj_path_override).strip()
        if mmproj_path_override is not None
        else rcfg["mmproj_path"]
    )
    use_args = rcfg["args"] if args_override is None else str(args_override).strip()

    # 若埠上已有外部啟動的 llama-server 且模型與設定不同，先在鎖外詢問使用者（避免阻塞其他狀態查詢）
    need_ask = None
    with _LOCK:
        alive = probe_alive(host, port, timeout=1.0)
        if alive and not _proc_running():
            loaded_raw = probe_loaded_model(host, port, timeout=1.0)
            loaded_name = Path(loaded_raw).name if loaded_raw else ""
            same_model = _same_name(loaded_raw, target_model)
            mmproj_ok = not target_mmproj
            if (not target_model) or (same_model and mmproj_ok):
                touch(cfg["idle_unload_minutes"])
                return status(root, models_dir)
            policy = cfg.get("reuse_external", "ask")
            if not force_replace:
                if policy == "always" or _EXTERNAL_REUSE_KEY == (host, port, loaded_name):
                    touch(cfg["idle_unload_minutes"])
                    return status(root, models_dir)
                if policy == "ask":
                    need_ask = (loaded_name, Path(target_model).name if target_model else "")

    if need_ask is not None:
        loaded_name, target_name = need_ask
        cb = ask_external if callable(ask_external) else _ASK_EXTERNAL_CTX.get()
        if not callable(cb):
            raise ExternalModelPrompt(port, loaded_name, target_name)
        choice = cb(port=port, loaded_model=loaded_name, target_model=target_name)
        if choice == "always":
            save_config(root, {"reuse_external": "always"})
            with _LOCK:
                _EXTERNAL_REUSE_KEY = (host, port, loaded_name)
            touch(cfg["idle_unload_minutes"])
            return status(root, models_dir)
        if choice != "replace":
            with _LOCK:
                _EXTERNAL_REUSE_KEY = (host, port, loaded_name)
            touch(cfg["idle_unload_minutes"])
            return status(root, models_dir)
        force_replace = True

    with _LOCK:
        alive = probe_alive(host, port, timeout=1.0)
        if alive:
            loaded_raw = probe_loaded_model(host, port, timeout=1.0)
            active_model = _META.get("model_path") if _proc_running() else loaded_raw
            active_mmproj = _META.get("mmproj_path") if _proc_running() else ""
            same_model = _same_name(active_model, target_model)
            mmproj_ok = (not target_mmproj) or _same_name(active_mmproj, target_mmproj)
            if (not target_model) or (same_model and mmproj_ok):
                touch(cfg["idle_unload_minutes"])
                return status(root, models_dir)
            if _proc_running():
                _stop_locked()
            elif _kill_orphan_llama_on_port(host, port):
                _EXTERNAL_REUSE_KEY = None
            else:
                raise LlamaHubError(
                    "埠 %d 已被外部非 llama-server 程序佔用，無法自動切換為 %s"
                    % (port, Path(target_model).name)
                )

        if not target_model or not Path(target_model).is_file():
            if role_key in ("writing", "picwrite_llm"):
                raise LlamaHubError(
                    "尚未指定「%s」的模型檔（.gguf / .basalt）。請至「設定 → 本機引擎與模型庫」下載或套用寫作模型！"
                    % ROLE_LABELS.get(role_key, role_key)
                )
            raise LlamaHubError("找不到模型檔（.gguf / .basalt）：%s" % (target_model or "（尚未指定）"))
        if target_mmproj and not _is_basalt_model(target_model) and not Path(target_mmproj).is_file():
            raise LlamaHubError("找不到視覺投影檔（mmproj）：%s" % target_mmproj)

        spec = _build_launch_spec(
            cfg,
            target_model=target_model,
            target_mmproj="" if _is_basalt_model(target_model) else target_mmproj,
            use_args=use_args,
            host=host,
            port=port,
            server_bin_override=server_bin_override,
            basalt_bin_override=basalt_bin_override,
        )
        engine_label = "Basalt" if spec["engine"] == "basalt" else "llama-server"

        if _proc_running():
            _stop_locked()

        # 啟動本機寫作模型前，先請 ComfyUI 卸載顯卡上的生圖模型（沒開就靜默略過）
        _free_comfy_if_configured()

        kwargs = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "cwd": spec["cwd"],
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        try:
            _PROC = subprocess.Popen(spec["cmd"], **kwargs)
        except OSError as err:
            _PROC = None
            raise LlamaHubError("啟動 %s 失敗：%s" % (engine_label, err))
        _META = {
            "engine": spec["engine"],
            "role": role_key,
            "model_path": target_model,
            "mmproj_path": "" if spec["engine"] == "basalt" else target_mmproj,
            "port": port,
        }
        touch(cfg["idle_unload_minutes"])
        _start_watchdog_once()

    deadline = time.time() + float(wait_seconds)
    while time.time() < deadline:
        if not _proc_running():
            code = _PROC.returncode if _PROC else -1
            raise LlamaHubError("%s 啟動後異常結束（退出碼 %s），請檢查啟動參數與顯存" % (engine_label, code))
        if probe_alive(host, port, timeout=1.0):
            return status(root, models_dir)
        time.sleep(0.5)
    raise LlamaHubError("等待 %s 就緒逾時（%d 秒）" % (engine_label, int(wait_seconds)))


_GPU_CACHE = {"ts": 0.0, "data": None}


def gpu_status(ttl=3.0):
    """透過 nvidia-smi 讀取即時 GPU VRAM、負載與溫度（純標準庫，無 NVIDIA 顯卡時安全退回；附短 TTL 快取減少重複子行程）。"""
    now = time.time()
    if ttl > 0 and _GPU_CACHE["data"] is not None and (now - _GPU_CACHE["ts"]) < ttl:
        return _GPU_CACHE["data"]
    try:
        kwargs = {"text": True, "errors": "replace", "timeout": 3}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            **kwargs,
        )
    except Exception:
        res = {"available": False, "gpus": []}
        _GPU_CACHE["ts"] = now
        _GPU_CACHE["data"] = res
        return res

    gpus = []
    for line in out.splitlines():
        parts = [x.strip() for x in line.split(",")]
        if len(parts) < 5:
            continue
        try:
            used = float(parts[1])
            total = float(parts[2])
            util = float(parts[3])
            temp = float(parts[4])
        except ValueError:
            continue
        gpus.append({
            "name": parts[0],
            "vram_used_mb": round(used),
            "vram_total_mb": round(total),
            "vram_used_gb": round(used / 1024.0, 2),
            "vram_total_gb": round(total / 1024.0, 2),
            "vram_pct": round((used / total * 100.0) if total else 0.0, 1),
            "util_pct": round(util),
            "temp_c": round(temp),
        })
    res = {"available": bool(gpus), "gpus": gpus}
    _GPU_CACHE["ts"] = now
    _GPU_CACHE["data"] = res
    return res


# ---------------------------------------------------------------------------
# 雙向 VRAM 防呆：寫文前卸載 ComfyUI；生圖前自動停管轄 LLM、偵測外部 LLM
# ---------------------------------------------------------------------------
_COMFY_URL_FN = None
_LLM_EXE_NAMES = ("llama-server.exe", "llama-server", "basalt.exe", "basalt")


def set_comfy_url_provider(fn):
    """註冊取得 ComfyUI 網址的函式（供寫文啟動本機 LLM 前呼叫 /free）。"""
    global _COMFY_URL_FN
    _COMFY_URL_FN = fn if callable(fn) else None


def comfy_free(url, timeout=3.0):
    """請 ComfyUI 卸載模型、釋放 VRAM；ComfyUI 沒開或不支援時靜默回傳 False。"""
    base = str(url or "").strip().rstrip("/")
    if not base:
        return False
    try:
        body = json.dumps({"unload_models": True, "free_memory": True}).encode("utf-8")
        req = urllib.request.Request(
            base + "/free",
            data=body,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=timeout):
            return True
    except Exception:
        return False


def _free_comfy_if_configured():
    if not callable(_COMFY_URL_FN):
        return False
    try:
        url = _COMFY_URL_FN()
    except Exception:
        return False
    if not url:
        return False
    return comfy_free(url, timeout=2.5)


def _is_llm_image_name(name):
    base = os.path.basename(str(name or "").strip().replace("\\", "/")).lower()
    return base in _LLM_EXE_NAMES


def _pid_image_name(pid):
    """核對 PID 對應的映像名稱，絕不誤殺非 LLM 行程。"""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return ""
    if pid <= 0:
        return ""
    if os.name == "nt":
        try:
            out = subprocess.check_output(
                ["tasklist", "/FI", "PID eq %d" % pid, "/FO", "CSV", "/NH"],
                text=True,
                errors="replace",
                timeout=4,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            for line in out.splitlines():
                line = line.strip()
                if not line or line.startswith("INFO:"):
                    continue
                parts = [p.strip().strip('"') for p in line.split(",")]
                if len(parts) >= 2 and parts[1].isdigit() and int(parts[1]) == pid:
                    return parts[0]
        except Exception:
            return ""
        return ""
    try:
        return Path("/proc/%d/comm" % pid).read_text(encoding="utf-8", errors="replace").strip()
    except Exception:
        return ""


def gpu_llm_processes():
    """透過 nvidia-smi 列出目前佔用 GPU VRAM 的 llama-server / basalt 行程。"""
    managed_pid = _PROC.pid if _proc_running() else None
    try:
        kwargs = {"text": True, "errors": "replace", "timeout": 3}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-compute-apps=pid,process_name,used_memory",
                "--format=csv,noheader,nounits",
            ],
            **kwargs,
        )
    except Exception:
        return []

    items = []
    seen = set()
    for line in out.splitlines():
        parts = [x.strip() for x in line.split(",")]
        if len(parts) < 3:
            continue
        try:
            pid = int(parts[0])
        except ValueError:
            continue
        raw_name = parts[1]
        if not _is_llm_image_name(raw_name) or pid in seen:
            continue
        seen.add(pid)
        try:
            mem_mb = round(float(parts[2]))
        except ValueError:
            mem_mb = 0
        exe_name = os.path.basename(raw_name.replace("\\", "/"))
        items.append({
            "pid": pid,
            "name": exe_name,
            "vram_mb": mem_mb,
            "vram_gb": round(mem_mb / 1024.0, 2),
            "managed": bool(managed_pid is not None and pid == managed_pid),
        })
    return items


def check_vram_for_image(root=None, busy_writing=False):
    """生圖前檢查 VRAM 佔用：區分 NS 管轄的本機 LLM 與外部程式拉起的 LLM。"""
    st = status(root)
    procs = gpu_llm_processes()
    managed_info = None
    if st.get("managed"):
        mpid = st.get("pid")
        hit = next((p for p in procs if p["pid"] == mpid), None)
        managed_info = {
            "pid": mpid,
            "engine": st.get("engine") or "llama-server",
            "model": st.get("loaded_model") or "",
            "vram_gb": hit["vram_gb"] if hit else None,
        }
    external = [p for p in procs if not p.get("managed")]
    # 若無 nvidia-smi 但設定埠上偵測到外部 LLM，仍回報給前端提醒
    if not external and st.get("external"):
        external.append({
            "pid": None,
            "name": "llama-server / basalt",
            "port": st.get("port"),
            "model": st.get("loaded_model") or "",
            "vram_gb": None,
            "managed": False,
        })
    return {
        "ok": True,
        "managed": managed_info,
        "busy_writing": bool(busy_writing),
        "external": external,
    }


def release_for_image(root=None, stop_managed=True, kill_external_pids=None):
    """生圖前釋放 VRAM：停止 NS 管轄 LLM，並依使用者確認安全關閉指定外部 LLM PID。"""
    stopped_managed = False
    if stop_managed and _proc_running():
        stop(force_port=False)
        stopped_managed = True

    killed = []
    failed = []
    for raw_pid in (kill_external_pids or []):
        try:
            pid = int(raw_pid)
        except (TypeError, ValueError):
            continue
        if pid <= 0:
            continue
        img = _pid_image_name(pid)
        if not _is_llm_image_name(img):
            failed.append({"pid": pid, "reason": "映像名稱不符（%s），已略過" % (img or "未知")})
            continue
        try:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/F", "/T"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    timeout=8,
                )
            else:
                os.kill(pid, 15)
            killed.append(pid)
        except Exception as err:
            failed.append({"pid": pid, "reason": str(err)})

    if stopped_managed or killed:
        time.sleep(0.5)
        _GPU_CACHE["ts"] = 0.0
    return {
        "ok": True,
        "stopped_managed": stopped_managed,
        "killed_pids": killed,
        "failed": failed,
    }


def models_status(models_dir, root=None):
    mdir = Path(models_dir)
    cfg = load_config(root) if root else _deep_merge_cfg({})
    basalt_bin = cfg.get("basalt_bin", "")
    broot = _basalt_root(basalt_bin) if basalt_bin else None
    items = []
    known_ggufs = set()
    for info in UNIFIED_MODELS:
        all_exist = True
        total_size = 0
        part_size = 0
        role_paths = {}
        for f in info["files"]:
            p = mdir / f["relpath"]
            role_paths[f["role"]] = str(p)
            if p.suffix.lower() == ".gguf":
                known_ggufs.add(p.name)
            part = p.with_name(p.name + ".part")
            sz = p.stat().st_size if p.is_file() else 0
            psz = part.stat().st_size if part.is_file() else 0
            total_size += sz
            part_size += psz
            if sz < f.get("min_bytes", 1):
                all_exist = False
        items.append({
            "id": info["id"],
            "kind": info["kind"],
            "name": info["name"],
            "tag": info["tag"],
            "gpu_tier": info.get("gpu_tier") or "",
            "vram": info["vram"],
            "exists": all_exist,
            "size_mb": round(total_size / 1048576.0, 1) if total_size else 0,
            "part_mb": round(part_size / 1048576.0, 1) if part_size else 0,
            "expected_mb": info["size_mb"],
            "paths": role_paths,
        })

    custom_ggufs = []
    custom_mmprojs = []
    basalt_models = []
    seen_basalt = set()
    if mdir.is_dir():
        for f in sorted(mdir.glob("*.gguf")):
            if f.name in known_ggufs:
                continue
            entry = {
                "filename": f.name,
                "path": str(f),
                "size_mb": round(f.stat().st_size / 1048576.0, 1),
                "engine": "llama.cpp",
            }
            if "mmproj" in f.name.lower():
                custom_mmprojs.append(entry)
            else:
                custom_ggufs.append(entry)

    basalt_dirs = [mdir]
    if broot:
        for cand_dir in (broot / "models", broot):
            if cand_dir.is_dir() and cand_dir not in basalt_dirs:
                basalt_dirs.append(cand_dir)
    for bdir in basalt_dirs:
        if not bdir.is_dir():
            continue
        for f in sorted(bdir.glob("*.basalt")):
            key = str(f.resolve()).lower()
            if key in seen_basalt:
                continue
            seen_basalt.add(key)
            has_cfg = bool(basalt_bin and _find_matching_basalt_config(basalt_bin, str(f)))
            entry = {
                "filename": f.name,
                "path": str(f),
                "size_mb": round(f.stat().st_size / 1048576.0, 1),
                "engine": "basalt",
                "has_config": has_cfg,
            }
            basalt_models.append(entry)
            custom_ggufs.append(entry)

    return {
        "models_dir": str(mdir),
        "recommended": items,
        "custom_ggufs": custom_ggufs,
        "custom_mmprojs": custom_mmprojs,
        "basalt_models": basalt_models,
    }


def _download_url(url, dst, *, on_progress=None, should_stop=None, min_bytes=0):
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".part")
    existing = tmp.stat().st_size if tmp.is_file() else 0
    headers = {"User-Agent": "novel-studio-llama-hub/0.1"}
    if existing > 0:
        headers["Range"] = "bytes=%d-" % existing
    req = urllib.request.Request(url, headers=headers)
    try:
        resp = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as err:
        if err.code == 416 and existing > 0:
            tmp.unlink(missing_ok=True)
            existing = 0
            resp = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "novel-studio-llama-hub/0.1"}), timeout=60)
        else:
            raise LlamaHubError("下載失敗（HTTP %d）：%s" % (err.code, err.reason))
    except Exception as err:
        raise LlamaHubError("無法連線下載來源：%s" % err)

    with resp:
        resuming = getattr(resp, "status", 200) == 206 and existing > 0
        clen = int(resp.headers.get("Content-Length") or 0)
        total = (existing + clen) if resuming and clen else clen
        done = existing if resuming else 0
        with open(tmp, "ab" if resuming else "wb") as fh:
            while True:
                if should_stop and should_stop():
                    raise InterruptedError("使用者已暫停下載（保留暫存檔，下次可續傳）")
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if on_progress:
                    on_progress(done, total)
    if min_bytes and done < min_bytes:
        raise LlamaHubError("檔案大小異常（僅 %.1f MB），請重試" % (done / 1048576.0))
    os.replace(tmp, dst)
    return {"path": str(dst), "size_bytes": done}


def download_model(model_id, models_dir, *, on_progress=None, should_stop=None):
    info = _MODEL_MAP.get(str(model_id or "").strip())
    if not info:
        raise LlamaHubError("未知的模型 ID：%s" % model_id)
    mdir = Path(models_dir)
    results = {}
    files = info["files"]
    for idx, f in enumerate(files):
        dst = mdir / f["relpath"]
        if dst.is_file() and dst.stat().st_size >= f.get("min_bytes", 1):
            results[f["role"]] = {"path": str(dst), "size_bytes": dst.stat().st_size, "skipped": True}
            continue

        def _cb(done, total, _i=idx, _n=Path(f["relpath"]).name):
            if on_progress:
                on_progress(_i, len(files), _n, done, total)

        results[f["role"]] = _download_url(f["url"], dst, on_progress=_cb, should_stop=should_stop, min_bytes=f.get("min_bytes", 0))
    return {"id": model_id, "kind": info["kind"], "files": results}


def delete_model(model_id, models_dir):
    info = _MODEL_MAP.get(str(model_id or "").strip())
    if not info:
        raise LlamaHubError("未知的模型 ID：%s" % model_id)
    mdir = Path(models_dir)
    removed = False
    for f in info["files"]:
        p = mdir / f["relpath"]
        for cand in (p, p.with_name(p.name + ".part")):
            if cand.is_file():
                cand.unlink()
                removed = True
    return removed


def _remote_providers_summary(ns_cfg, root=None):
    from . import providers as ns_providers

    home = str(root) if root else str(Path(__file__).resolve().parent.parent)
    out = []
    for p in (ns_cfg or {}).get("providers") or []:
        if not isinstance(p, dict):
            continue
        pid = str(p.get("id") or "")
        ptype = str(p.get("type") or "")
        is_local = (pid == "llamacpp") or ("127.0.0.1" in str(p.get("base_url") or "")) or ("localhost" in str(p.get("base_url") or ""))
        vision = bool(p.get("vision")) or ptype == "gemini" or ("openrouter" in str(p.get("base_url") or "").lower())
        key_ok = True if (is_local or ptype == "claude_code") else bool(ns_providers.api_key(home, p))
        out.append({
            "id": pid,
            "name": p.get("name") or pid,
            "type": ptype,
            "model": p.get("model") or "",
            "is_local": is_local,
            "vision": vision,
            "key_ok": key_ok,
        })
    return out


def build_router(root, get_ns_config_fn=None):
    root_path = Path(root).resolve()
    models_dir = root_path / "models"
    runner = JobRunner(queue=True)
    router = APIRouter(prefix="/api/runtime", tags=["runtime"])

    @router.get("/status")
    def api_runtime_status():
        ns_cfg = get_ns_config_fn() if callable(get_ns_config_fn) else {}
        return {
            "llama": status(root_path, models_dir),
            "gpu": gpu_status(),
            "roles": ROLE_LABELS,
            "providers": _remote_providers_summary(ns_cfg, root_path),
            "illust_backend": str((ns_cfg or {}).get("illust_backend") or ""),
        }

    @router.get("/config")
    def api_runtime_get_config():
        return load_config(root_path)

    @router.put("/config")
    def api_runtime_put_config(body: dict = Body(...)):
        try:
            return save_config(root_path, body or {})
        except (ValueError, TypeError) as err:
            raise ApiError(400, str(err), "validation")

    @router.post("/llama/start")
    def api_runtime_llama_start(body: dict = Body(default={})):
        b = body or {}
        try:
            if b.get("use_external"):
                return confirm_use_external(root_path)
            return start(
                root_path,
                role=str(b.get("role") or "writing"),
                model_path_override=b.get("model_path"),
                mmproj_path_override=b.get("mmproj_path"),
                models_dir=models_dir,
                force_replace=bool(b.get("force_replace")),
            )
        except ExternalModelPrompt as err:
            raise ApiError(409, str(err), "external_running")
        except LlamaHubError as err:
            raise ApiError(400, str(err), "llama_error")

    @router.post("/llama/stop")
    def api_runtime_llama_stop():
        cfg = load_config(root_path)
        stop(host=cfg["host"], port=cfg["port"], force_port=True)
        return status(root_path, models_dir)

    @router.get("/models")
    def api_runtime_models():
        return models_status(models_dir, root=root_path)

    @router.post("/models/download")
    def api_runtime_download(body: dict = Body(...)):
        mid = str((body or {}).get("model_id") or "").strip()
        info = _MODEL_MAP.get(mid)
        if not info:
            raise ApiError(404, "未知的模型 ID：%s" % mid, "not_found")

        def _work(job):
            job.say("開始下載：%s" % info["name"])

            def _cb(idx, total_f, fname, done, total):
                pct = (done / total * 100.0) if total else 0.0
                job.set(
                    note="[%d/%d] %s：%.1f / %.1f MB (%.1f%%)" % (idx + 1, total_f, fname, done / 1048576.0, total / 1048576.0, pct),
                    progress=(done, total) if total else None,
                )

            try:
                res = download_model(mid, models_dir, on_progress=_cb, should_stop=lambda: job.stop_requested)
            except InterruptedError as err:
                raise JobStopped(str(err))
            except LlamaHubError as err:
                raise JobError(str(err))
            job.say("下載完成：%s" % info["name"])
            return res

        job = runner.start(_work, kind="runtime-download:" + mid, title="下載模型：" + info["name"])
        return {"job_id": job.id, "job": job.summary()}

    @router.delete("/models/{model_id}")
    def api_runtime_delete_model(model_id: str):
        try:
            removed = delete_model(model_id, models_dir)
            return {"ok": True, "removed": removed}
        except LlamaHubError as err:
            raise ApiError(404, str(err), "not_found")

    @router.get("/jobs")
    def api_runtime_jobs():
        return {"jobs": [j.summary() for j in runner.jobs()]}

    @router.get("/jobs/{job_id}")
    def api_runtime_job_patch(job_id: str, since: int = Query(default=0)):
        return runner.require(job_id).patch(since=since)

    @router.post("/jobs/{job_id}/stop")
    def api_runtime_job_stop(job_id: str):
        runner.require(job_id).request_stop()
        return {"ok": True}

    return router


atexit.register(lambda: stop(force_port=False))
