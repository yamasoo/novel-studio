"""OpenAI 相容文字翻譯 Client（純標準函式庫）＋ OpenCC 繁簡轉換護欄。

HTTP 重試、Gemini 原生協定、本機代理繞過與 OpenCC 快取委派給 `studio.llm_core`。
"""
from studio.llm_core import (
    DEFAULT_GEMINI_MODEL,
    GEMINI_SAFETY_OFF as _GEMINI_SAFETY_OFF,
    LLMError,
    RETRY_STATUS,
    chat_gemini_native as _core_chat_gemini_native,
    chat_openai_compat as _core_chat_openai_compat,
    convert_chinese,
    http_error as _http_error,
    is_gemini_native as _is_gemini_native,
    is_local_url,
    opener_for as _opener,
)

from . import settings

__all__ = [
    "LLMError",
    "RETRY_STATUS",
    "_GEMINI_SAFETY_OFF",
    "_http_error",
    "_is_gemini_native",
    "_opener",
    "chat_complete",
    "convert_chinese",
    "find_provider",
    "is_local_url",
]


def find_provider(cfg, provider_id=None, direction=None):
    provs = [p for p in (cfg.get("providers") or []) if isinstance(p, dict)]
    if not provs:
        raise LLMError("config.json 沒有設定任何 providers")

    dir_override = {}
    if not provider_id and direction:
        dm = cfg.get("direction_models") or {}
        if isinstance(dm, dict) and isinstance(dm.get(direction), dict):
            dir_override = dm[direction]

    wanted = provider_id or str(dir_override.get("provider_id") or "").strip() or None
    if not wanted and direction:
        dir_map = cfg.get("direction_providers") or {}
        if isinstance(dir_map, dict):
            wanted = str(dir_map.get(direction) or "").strip() or None
    if not wanted:
        wanted = cfg.get("default_provider") or provs[0].get("id")
    for p in provs:
        if p.get("id") == wanted:
            resolved = dict(p)
            if dir_override.get("model"):
                resolved["model"] = str(dir_override["model"]).strip()
            if dir_override.get("model_path"):
                resolved["_model_path"] = str(dir_override["model_path"]).strip()
            return resolved
    raise LLMError("找不到 provider「%s」" % wanted)


def _chat_gemini_native(prov, messages, key, *, temperature=None, max_tokens=None, timeout=180, retries=2):
    return _core_chat_gemini_native(
        prov,
        messages,
        key,
        default_model=DEFAULT_GEMINI_MODEL,
        default_temp=0.3,
        temperature=temperature,
        max_tokens=max_tokens,
        timeout=timeout,
        retries=retries,
    )


def chat_complete(
    prov,
    messages,
    *,
    root=None,
    temperature=None,
    frequency_penalty=None,
    max_tokens=None,
    timeout=180,
    retries=2,
):
    base = str(prov.get("base_url") or "").rstrip("/")
    if not base:
        raise LLMError("provider 缺少 base_url")
    key = settings.resolve_api_key(prov, root=root)
    if not key and not is_local_url(base) and prov.get("key_env"):
        raise LLMError("尚未設定 API 金鑰（%s），請至設定頁填入或設定環境變數" % prov.get("key_env"))

    if _is_gemini_native(prov):
        return _chat_gemini_native(
            prov, messages, key, temperature=temperature, max_tokens=max_tokens, timeout=timeout, retries=retries
        )

    url = base + "/chat/completions"
    body = {
        "model": prov.get("model") or "default",
        "messages": messages,
        "max_tokens": int(max_tokens or prov.get("max_output") or 4096),
        "temperature": float(prov.get("temperature", 0.2) if temperature is None else temperature),
    }
    if frequency_penalty is not None:
        body["frequency_penalty"] = float(frequency_penalty)

    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer %s" % key

    return _core_chat_openai_compat(url, headers, body, base_label=base, timeout=timeout, retries=retries)
