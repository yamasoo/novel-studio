# -*- coding: utf-8 -*-
"""全站共用的 LLM HTTP 傳輸核心、Gemini 原生呼叫、重試與 OpenCC 快取（純標準函式庫）。

供 `studio/providers.py`、`ntrans/llm.py`、`picwrite/llm.py` 共用，避免三處各維護一份
安全過濾清單、本機代理繞過、重試迴圈與 OpenCC 快取而發生設定漂移。
"""
import json
import logging
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

log = logging.getLogger("novel-studio.llm_core")

RETRY_STATUS = (408, 409, 425, 429, 500, 502, 503, 504)
DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"

GEMINI_SAFETY_OFF = [
    {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_CIVIC_INTEGRITY", "threshold": "BLOCK_NONE"},
]

_OPENCC_CACHE = {}
_OPENCC_LOCK = threading.Lock()


class LLMError(Exception):
    def __init__(self, message, status=None, retryable=False):
        super().__init__(message)
        self.status = status
        self.retryable = retryable


def is_local_url(url):
    host = urllib.parse.urlparse(str(url or "")).hostname or ""
    return host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local")


def opener_for(url):
    """本機端點繞過系統代理，避免 127.0.0.1 / localhost 請求被代理攔截。"""
    if is_local_url(url):
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener()


def http_error(err):
    try:
        detail = err.read().decode("utf-8", "replace")[:600]
    except Exception as read_err:
        log.debug("讀取 HTTP 錯誤內容失敗：%s", read_err)
        detail = str(err)
    return LLMError("HTTP %d：%s" % (err.code, detail), status=err.code, retryable=err.code in RETRY_STATUS)


def is_gemini_native(prov):
    ptype = str((prov or {}).get("type") or "").strip().lower()
    base = str((prov or {}).get("base_url") or "").strip().lower().rstrip("/")
    if "/openai" in base:
        return False
    return ptype == "gemini" or "generativelanguage.googleapis.com" in base


def post_json_with_retry(url, headers, body, *, base_label="", timeout=180, retries=2, json_err_prefix="模型回傳非合法 JSON"):
    """送出 JSON POST 並解析回傳 JSON；遇到暫時性 HTTP／連線錯誤時指數退避重試。"""
    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
    opener = opener_for(url)
    last_err = None
    total_attempts = max(1, int(retries) + 1)
    label = base_label or url

    for attempt in range(total_attempts):
        req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
        try:
            with opener.open(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
            return json.loads(raw)
        except urllib.error.HTTPError as err:
            last_err = http_error(err)
            if not last_err.retryable or attempt >= retries:
                raise last_err
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as err:
            last_err = LLMError("連線失敗（%s）：%s" % (label, err), retryable=True)
            if attempt >= retries:
                raise last_err
        except json.JSONDecodeError as err:
            raise LLMError("%s：%s" % (json_err_prefix, err))
        time.sleep(min(4.0, 0.8 * (2 ** attempt)))

    raise last_err or LLMError("未知的 LLM 呼叫錯誤")


def _to_gemini_contents(messages):
    """將 OpenAI 風格 messages（支援純文字與 data URI image_url）轉為 Gemini v1beta 格式。"""
    sys_parts = []
    contents = []
    for m in messages or []:
        role = str(m.get("role") or "user")
        content = m.get("content")
        if role == "system":
            if isinstance(content, str) and content.strip():
                sys_parts.append({"text": content})
            continue
        g_role = "model" if role == "assistant" else "user"
        parts = []
        if isinstance(content, list):
            for item in content:
                if not isinstance(item, dict):
                    continue
                if item.get("type") == "text":
                    parts.append({"text": str(item.get("text") or "")})
                elif item.get("type") == "image_url":
                    img_url = str((item.get("image_url") or {}).get("url") or "")
                    if img_url.startswith("data:") and ";base64," in img_url:
                        header, b64 = img_url.split(";base64,", 1)
                        mime = header[5:] or "image/jpeg"
                        parts.append({"inlineData": {"mimeType": mime, "data": b64}})
        else:
            parts.append({"text": str(content or "")})
        if parts:
            contents.append({"role": g_role, "parts": parts})
    return sys_parts, contents


def chat_gemini_native(
    prov,
    messages,
    key,
    *,
    default_model=DEFAULT_GEMINI_MODEL,
    default_temp=0.3,
    temperature=None,
    max_tokens=None,
    timeout=180,
    retries=2,
):
    """呼叫 Google Gemini 原生 v1beta generateContent API（支援純文字與多模態圖片）。"""
    base = str(prov.get("base_url") or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
    model = str(prov.get("model") or default_model).strip()
    if model.startswith("models/"):
        model = model[7:]
    url = "%s/models/%s:generateContent" % (base, urllib.parse.quote(model, safe=""))

    sys_parts, contents = _to_gemini_contents(messages)
    body = {
        "contents": contents,
        "generationConfig": {
            "temperature": float(prov.get("temperature", default_temp) if temperature is None else temperature),
            "maxOutputTokens": int(max_tokens or prov.get("max_output") or 8192),
        },
        "safetySettings": list(GEMINI_SAFETY_OFF),
    }
    if sys_parts:
        body["systemInstruction"] = {"parts": sys_parts}

    headers = {"Content-Type": "application/json", "x-goog-api-key": key}
    data = post_json_with_retry(
        url,
        headers,
        body,
        base_label=base,
        timeout=timeout,
        retries=retries,
        json_err_prefix="Gemini 回傳非合法 JSON",
    )
    cands = data.get("candidates") or []
    if not cands:
        fb = data.get("promptFeedback") or {}
        raise LLMError("Gemini 未回傳候選結果（%s）" % (fb.get("blockReason") or "empty"))
    parts = ((cands[0].get("content") or {}).get("parts")) or []
    texts = [str(p.get("text") or "") for p in parts if isinstance(p, dict) and not p.get("thought")]
    return "".join(texts).strip()


def chat_openai_compat(url, headers, body, *, base_label="", timeout=180, retries=2):
    """呼叫 OpenAI 相容 /chat/completions 端點並萃取回覆純文字。"""
    data = post_json_with_retry(
        url,
        headers,
        body,
        base_label=base_label or url,
        timeout=timeout,
        retries=retries,
        json_err_prefix="模型回傳非合法 JSON",
    )
    choices = data.get("choices") or []
    if not choices:
        raise LLMError("模型未回傳 choices")
    msg = choices[0].get("message") or {}
    content = msg.get("content")
    if isinstance(content, list):
        content = "".join(str(part.get("text") or "") for part in content if isinstance(part, dict))
    return str(content or "").strip()


def convert_chinese(text, mode="s2twp"):
    """使用 OpenCC 進行簡轉繁（台灣慣用語 s2twp）或繁轉簡（t2s）；未安裝 opencc 則原樣回傳。"""
    if not text or not mode:
        return text
    with _OPENCC_LOCK:
        cc = _OPENCC_CACHE.get(mode)
        if cc is None:
            try:
                from opencc import OpenCC
                cc = OpenCC(mode)
            except Exception as err:
                log.debug("OpenCC(%s) 初始化失敗，跳過轉換：%s", mode, err)
                cc = False
            _OPENCC_CACHE[mode] = cc
    if not cc:
        return text
    try:
        return cc.convert(text)
    except Exception as err:
        log.debug("OpenCC(%s) 轉換失敗，回傳原文：%s", mode, err)
        return text
