"""OpenAI 相容（含 llama-server 多模態 VLM）＋ Gemini 原生呼叫器（純標準函式庫）＋ OpenCC 繁中護欄。

HTTP 重試、Gemini 原生協定、本機代理繞過與 OpenCC 快取委派給 `studio.llm_core`。
"""
import base64
import logging
import mimetypes
import re
from pathlib import Path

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

log = logging.getLogger("novel-studio.picwrite.llm")

_THINK_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL | re.IGNORECASE)
_SPECIAL_TOK_RE = re.compile(r"<\|(?:im_end|im_start|endoftext|eot_id|end_of_turn)\|>", re.IGNORECASE)

__all__ = [
    "LLMError",
    "RETRY_STATUS",
    "_GEMINI_SAFETY_OFF",
    "_http_error",
    "_is_gemini_native",
    "_opener",
    "chat_complete",
    "convert_chinese",
    "encode_image_data_uri",
    "find_provider",
    "is_local_url",
    "normalize_tw_punctuation",
    "strip_thinking",
]


def find_provider(cfg, provider_id=None):
    provs = [p for p in (cfg.get("providers") or []) if isinstance(p, dict)]
    if not provs:
        raise LLMError("設定檔沒有任何 providers")
    wanted = provider_id or cfg.get("default_provider") or provs[0].get("id")
    for p in provs:
        if p.get("id") == wanted:
            return dict(p)
    raise LLMError("找不到 provider「%s」" % wanted)


def strip_thinking(text):
    if not text:
        return ""
    cleaned = _THINK_RE.sub("", str(text))
    # 若模型的 chat template 已在 prompt 開了 <think>，回覆開頭會只出現孤立的 </think>
    lower = cleaned.lower()
    end_idx = lower.rfind("</think>")
    if end_idx != -1:
        after = cleaned[end_idx + len("</think>"):].strip()
        if after:
            cleaned = after
    cleaned = _SPECIAL_TOK_RE.sub("", cleaned)
    return cleaned.strip()


def encode_image_data_uri(image_path, *, max_side=1280):
    """將圖片縮放並編碼為 base64 data URI（避免超大圖爆 VLM token）。"""
    p = Path(image_path)
    if not p.is_file():
        raise LLMError("找不到圖片檔：%s" % image_path)
    mime = mimetypes.guess_type(str(p))[0] or "image/png"
    raw = p.read_bytes()
    try:
        from io import BytesIO
        from PIL import Image

        with Image.open(p) as im:
            if max(im.size) > max_side:
                im = im.convert("RGB")
                im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
                buf = BytesIO()
                im.save(buf, format="JPEG", quality=90)
                raw = buf.getvalue()
                mime = "image/jpeg"
    except Exception as err:
        log.debug("圖片縮放失敗（%s），改送原圖：%s", p.name, err)
    b64 = base64.b64encode(raw).decode("ascii")
    return "data:%s;base64,%s" % (mime, b64), mime, b64


def _chat_gemini_native(prov, messages, key, *, temperature=None, max_tokens=None, timeout=240, retries=2):
    text = _core_chat_gemini_native(
        prov,
        messages,
        key,
        default_model=DEFAULT_GEMINI_MODEL,
        default_temp=0.8,
        temperature=temperature,
        max_tokens=max_tokens,
        timeout=timeout,
        retries=retries,
    )
    return strip_thinking(text)


def chat_complete(
    prov,
    messages,
    *,
    root=None,
    temperature=None,
    min_p=None,
    repeat_penalty=None,
    frequency_penalty=None,
    max_tokens=None,
    timeout=300,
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
        "temperature": float(prov.get("temperature", 0.8) if temperature is None else temperature),
    }

    # llama.cpp 專屬寫作取樣參數（僅在本地 OpenAI 相容端點傳送，避免雲端 API 拒收未知欄位）
    if is_local_url(base):
        eff_min_p = prov.get("min_p") if min_p is None else min_p
        eff_rep = prov.get("repeat_penalty") if repeat_penalty is None else repeat_penalty
        if eff_min_p is not None:
            body["min_p"] = float(eff_min_p)
        if eff_rep is not None:
            body["repeat_penalty"] = float(eff_rep)
        body["repeat_last_n"] = int(prov.get("repeat_last_n") or 256)
        if prov.get("presence_penalty") is not None:
            body["presence_penalty"] = float(prov["presence_penalty"])
        elif temperature is None or float(temperature) >= 0.5:
            body["presence_penalty"] = 0.35
        if frequency_penalty is None and (temperature is None or float(temperature) >= 0.5):
            body["frequency_penalty"] = float(prov.get("frequency_penalty", 0.2))
        # llama.cpp 內建 DRY（Don't Repeat Yourself）防情節／句型迴圈取樣器
        if temperature is None or float(temperature) >= 0.5:
            body["dry_multiplier"] = float(prov.get("dry_multiplier", 0.8))
            body["dry_base"] = float(prov.get("dry_base", 1.75))
            body["dry_allowed_length"] = int(prov.get("dry_allowed_length", 2))
            body["dry_penalty_last_n"] = int(prov.get("dry_penalty_last_n", 2048))
    if frequency_penalty is not None:
        body["frequency_penalty"] = float(frequency_penalty)

    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer %s" % key

    text = _core_chat_openai_compat(url, headers, body, base_label=base, timeout=timeout, retries=retries)
    return strip_thinking(text)


def normalize_tw_punctuation(text):
    """輕量繁中標點整理（不破壞 Markdown 語法）。"""
    if not text:
        return text
    out = text.replace("\r\n", "\n")
    # 將中文語境常見的直引號或雙引號轉為全形「」
    out = re.sub(r"“([^”\n]+)”", r"「\1」", out)
    out = re.sub(r"‘([^’\n]+)’", r"『\1』", out)
    return out
