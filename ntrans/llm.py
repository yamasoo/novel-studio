"""OpenAI 相容文字翻譯 Client（純標準函式庫）＋ OpenCC 繁簡轉換護欄。"""
import json
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

from . import settings

RETRY_STATUS = (408, 409, 425, 429, 500, 502, 503, 504)
_OPENCC_CACHE = {}


class LLMError(Exception):
    def __init__(self, message, status=None, retryable=False):
        super().__init__(message)
        self.status = status
        self.retryable = retryable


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


_GEMINI_SAFETY_OFF = [
    {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
]


def _is_gemini_native(prov):
    ptype = str(prov.get("type") or "").strip().lower()
    base = str(prov.get("base_url") or "").strip().lower().rstrip("/")
    if "/openai" in base:
        return False
    return ptype == "gemini" or "generativelanguage.googleapis.com" in base


def _chat_gemini_native(prov, messages, key, *, temperature=None, max_tokens=None, timeout=180, retries=2):
    base = str(prov.get("base_url") or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
    model = str(prov.get("model") or "gemini-3.8-flash").strip()
    if model.startswith("models/"):
        model = model[7:]
    url = "%s/models/%s:generateContent" % (base, urllib.parse.quote(model, safe=""))

    sys_parts = []
    contents = []
    for m in messages or []:
        role = str(m.get("role") or "user")
        text = str(m.get("content") or "")
        if role == "system":
            if text.strip():
                sys_parts.append({"text": text})
        else:
            g_role = "model" if role == "assistant" else "user"
            contents.append({"role": g_role, "parts": [{"text": text}]})

    body = {
        "contents": contents,
        "generationConfig": {
            "temperature": float(prov.get("temperature", 0.3) if temperature is None else temperature),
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
            return "".join(texts).strip()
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
            return str(content or "").strip()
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
    """使用 OpenCC 進行簡轉繁（台灣慣用語 s2twp）或繁轉簡（t2s）。若未安裝 opencc 則原樣回傳。"""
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
