"""OpenAI 相容（含 llama-server 多模態 VLM）＋ Gemini 原生呼叫器（純標準函式庫）＋ OpenCC 繁中護欄。"""
import base64
import json
import mimetypes
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import settings

RETRY_STATUS = (408, 409, 425, 429, 500, 502, 503, 504)
_OPENCC_CACHE = {}
_THINK_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL | re.IGNORECASE)
_SPECIAL_TOK_RE = re.compile(r"<\|(?:im_end|im_start|endoftext|eot_id|end_of_turn)\|>", re.IGNORECASE)

_GEMINI_SAFETY_OFF = [
    {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
]


class LLMError(Exception):
    def __init__(self, message, status=None, retryable=False):
        super().__init__(message)
        self.status = status
        self.retryable = retryable


def find_provider(cfg, provider_id=None):
    provs = [p for p in (cfg.get("providers") or []) if isinstance(p, dict)]
    if not provs:
        raise LLMError("設定檔沒有任何 providers")
    wanted = provider_id or cfg.get("default_provider") or provs[0].get("id")
    for p in provs:
        if p.get("id") == wanted:
            return dict(p)
    raise LLMError("找不到 provider「%s」" % wanted)


def is_local_url(url):
    host = urllib.parse.urlparse(str(url or "")).hostname or ""
    return host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local")


def _opener(url):
    if is_local_url(url):
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener()


def _http_error(err):
    try:
        detail = err.read().decode("utf-8", "replace")[:600]
    except Exception:
        detail = str(err)
    return LLMError("HTTP %d：%s" % (err.code, detail), status=err.code, retryable=err.code in RETRY_STATUS)


def _is_gemini_native(prov):
    ptype = str(prov.get("type") or "").strip().lower()
    base = str(prov.get("base_url") or "").strip().lower().rstrip("/")
    if "/openai" in base:
        return False
    return ptype == "gemini" or "generativelanguage.googleapis.com" in base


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
    except Exception:
        pass
    b64 = base64.b64encode(raw).decode("ascii")
    return "data:%s;base64,%s" % (mime, b64), mime, b64


def _chat_gemini_native(prov, messages, key, *, temperature=None, max_tokens=None, timeout=240, retries=2):
    base = str(prov.get("base_url") or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
    model = str(prov.get("model") or "gemini-2.5-flash").strip()
    if model.startswith("models/"):
        model = model[7:]
    url = "%s/models/%s:generateContent" % (base, urllib.parse.quote(model, safe=""))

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

    body = {
        "contents": contents,
        "generationConfig": {
            "temperature": float(prov.get("temperature", 0.8) if temperature is None else temperature),
            "maxOutputTokens": int(max_tokens or prov.get("max_output") or 8192),
        },
        "safetySettings": list(_GEMINI_SAFETY_OFF),
    }
    if sys_parts:
        body["systemInstruction"] = {"parts": sys_parts}

    headers = {"Content-Type": "application/json", "x-goog-api-key": key}
    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
    opener = _opener(url)
    last_err = None

    for attempt in range(max(1, int(retries) + 1)):
        req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
        try:
            with opener.open(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
            data = json.loads(raw)
            cands = data.get("candidates") or []
            if not cands:
                fb = data.get("promptFeedback") or {}
                raise LLMError("Gemini 未回傳候選結果（%s）" % (fb.get("blockReason") or "empty"))
            parts = ((cands[0].get("content") or {}).get("parts")) or []
            texts = [str(p.get("text") or "") for p in parts if isinstance(p, dict) and not p.get("thought")]
            return strip_thinking("".join(texts).strip())
        except urllib.error.HTTPError as err:
            last_err = _http_error(err)
            if not last_err.retryable or attempt >= retries:
                raise last_err
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as err:
            last_err = LLMError("連線失敗（%s）：%s" % (base, err), retryable=True)
            if attempt >= retries:
                raise last_err
        except json.JSONDecodeError as err:
            raise LLMError("Gemini 回傳非合法 JSON：%s" % err)
        time.sleep(min(4.0, 0.8 * (2 ** attempt)))

    raise last_err or LLMError("未知的 Gemini 呼叫錯誤")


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

    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
    opener = _opener(url)
    last_err = None

    for attempt in range(max(1, int(retries) + 1)):
        req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
        try:
            with opener.open(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
            data = json.loads(raw)
            choices = data.get("choices") or []
            if not choices:
                raise LLMError("模型未回傳 choices")
            msg = choices[0].get("message") or {}
            content = msg.get("content")
            if isinstance(content, list):
                content = "".join(str(part.get("text") or "") for part in content if isinstance(part, dict))
            return strip_thinking(str(content or "").strip())
        except urllib.error.HTTPError as err:
            last_err = _http_error(err)
            if not last_err.retryable or attempt >= retries:
                raise last_err
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as err:
            last_err = LLMError("連線失敗（%s）：%s" % (base, err), retryable=True)
            if attempt >= retries:
                raise last_err
        except json.JSONDecodeError as err:
            raise LLMError("模型回傳非合法 JSON：%s" % err)
        time.sleep(min(4.0, 0.8 * (2 ** attempt)))

    raise last_err or LLMError("未知的 LLM 呼叫錯誤")


def convert_chinese(text, mode="s2twp"):
    """使用 OpenCC 進行簡轉繁（台灣慣用語 s2twp）。未安裝 opencc 時原樣回傳。"""
    if not text or not mode:
        return text
    cc = _OPENCC_CACHE.get(mode)
    if cc is None:
        try:
            from opencc import OpenCC
            cc = OpenCC(mode)
        except Exception:
            cc = False
        _OPENCC_CACHE[mode] = cc
    if not cc:
        return text
    try:
        return cc.convert(text)
    except Exception:
        return text


def normalize_tw_punctuation(text):
    """輕量繁中標點整理（不破壞 Markdown 語法）。"""
    if not text:
        return text
    out = text.replace("\r\n", "\n")
    # 將中文語境常見的直引號或雙引號轉為全形「」
    out = re.sub(r"“([^”\n]+)”", r"「\1」", out)
    out = re.sub(r"‘([^’\n]+)’", r"『\1』", out)
    return out
