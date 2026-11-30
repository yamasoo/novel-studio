"""AI 生圖中繼資料（META）解析器與提示詞淨化器。

支援格式：
  1. PNG tEXt / iTXt / zTXt：
     - A1111 / Forge / Forge Neo（parameters）
     - ComfyUI（prompt 節點圖連線回溯 + workflow）
     - NovelAI（Comment JSON / v4_prompt + Description）
  2. JPEG / WebP：
     - EXIF UserComment（ASCII / UNICODE UTF-16BE/LE）與 ImageDescription
"""
import json
import re
import struct
import zlib
from pathlib import Path

_LORA_RE = re.compile(r"<lora:([^:>]+)(?::[^>]+)?>", re.IGNORECASE)
_EMBED_RE = re.compile(r"<(?:hypernet|lyco|ti):[^>]+>", re.IGNORECASE)
_WEIGHT_PAREN_RE = re.compile(r"\(([^()]+?):[0-9.]+\)")

# 僅影響畫質／模型權重、對小說劇情無幫助的常見咒語（小寫比對）
_NOISE_TAGS = {
    "masterpiece", "best quality", "high quality", "ultra high quality",
    "amazing quality", "very aesthetic", "aesthetic", "absurdres", "highres",
    "incredibly absurdres", "huge filesize", "8k", "4k", "uhd", "hdr",
    "newest", "recent", "latest", "year 2024", "year 2025", "year 2023",
    "score_9", "score_8_up", "score_7_up", "score_6_up", "score_5_up", "score_4_up",
    "source_anime", "source_cartoon", "source_furry", "source_pony",
    "rating_explicit", "rating_questionable", "rating_safe", "rating_sensitive",
    "rating:explicit", "rating:questionable", "rating:safe", "rating:sensitive", "rating:general",
    "commentary request", "translation request", "english commentary", "japanese commentary",
    "highly detailed", "ultra detailed", "intricate details", "detailed",
    "extremely detailed", "sharp focus", "photorealistic", "realistic",
    "official art", "official style", "anime coloring", "cel shading",
    "break", "add_detail", "flat color", "high resolution", "wallpaper",
    "depth of field", "chromatic aberration", "lens flare",
}

_NOISE_PREFIXES = (
    "score_", "source_", "year ", "artist:", "by ", "lora:", "embedding:",
)


def extract_loras(text):
    if not text:
        return []
    seen = []
    for m in _LORA_RE.finditer(text):
        name = m.group(1).strip()
        if name and name not in seen:
            seen.append(name)
    return seen


def clean_prompt_for_story(prompt):
    """清理生圖咒語中的權重括號、LoRA 語法與純畫質雜訊，保留對故事有意義的描述。"""
    if not prompt:
        return ""
    text = str(prompt).replace("\r\n", "\n")
    text = _LORA_RE.sub("", text)
    text = _EMBED_RE.sub("", text)
    text = re.sub(r"\bBREAK\b", ",", text)
    # 展開 (tag:1.2) -> tag
    for _ in range(3):
        nxt = _WEIGHT_PAREN_RE.sub(r"\1", text)
        if nxt == text:
            break
        text = nxt
    text = text.replace("\\(", "(").replace("\\)", ")").replace("{", "").replace("}", "")
    text = re.sub(r"[()\[\]]+", "", text)

    parts = []
    seen = set()
    for raw_piece in re.split(r"[,\n]+", text):
        piece = re.sub(r"\s+", " ", raw_piece).strip(" ,.;:")
        if not piece:
            continue
        low = piece.lower().replace("_", " ").strip()
        low_us = piece.lower().strip()
        if low in _NOISE_TAGS or low_us in _NOISE_TAGS:
            continue
        if any(low.startswith(pref) or low_us.startswith(pref) for pref in _NOISE_PREFIXES):
            continue
        key = low
        if key in seen:
            continue
        seen.add(key)
        parts.append(piece.replace("_", " "))
    return ", ".join(parts)


def _parse_a1111_parameters(raw_text):
    text = str(raw_text or "").strip()
    if not text:
        return None
    pos = text
    neg = ""
    params_line = ""

    neg_idx = text.find("\nNegative prompt:")
    if neg_idx == -1 and text.startswith("Negative prompt:"):
        neg_idx = 0

    steps_match = re.search(r"\nSteps:\s*\d+", text)
    if neg_idx != -1:
        pos = text[:neg_idx].strip()
        rest = text[neg_idx:].lstrip("\n")
        if rest.startswith("Negative prompt:"):
            rest = rest[len("Negative prompt:"):].strip()
        m = re.search(r"\nSteps:\s*\d+", rest)
        if m:
            neg = rest[:m.start()].strip()
            params_line = rest[m.start():].strip()
        else:
            neg = rest.strip()
    elif steps_match:
        pos = text[:steps_match.start()].strip()
        params_line = text[steps_match.start():].strip()

    loras = extract_loras(pos)
    model_name = ""
    m_model = re.search(r"Model:\s*([^,\n]+)", params_line)
    if m_model:
        model_name = m_model.group(1).strip()

    cleaned = clean_prompt_for_story(pos)
    if not pos and not neg:
        return None
    return {
        "has_meta": True,
        "generator": "a1111_forge",
        "positive": pos,
        "negative": neg,
        "cleaned": cleaned,
        "loras": loras,
        "model": model_name,
        "raw_params": params_line[:600],
    }


_COMFY_SKIP_LINK_KEYS = {
    "clip", "model", "vae", "latent", "samples", "image", "images", "mask",
    "negative", "neg", "uc", "control_net", "style_model", "clip_vision",
    "guider", "sigmas", "noise", "sampler", "scheduler",
}
_COMFY_SKIP_STR_SUBSTRS = (
    "neg", "delimiter", "separator", "sep", "regex", "find", "replace",
    "mode", "seed", "file", "path", "name", "lora", "ckpt", "unet", "vae",
    "sampler", "scheduler", "dtype", "device", "prefix_file", "action",
)
_COMFY_TEXT_KEYS = (
    "populated_text", "text", "text_g", "text_l", "clip_l", "t5xxl",
    "text_positive", "positive", "prompt", "string", "string_a", "string_b",
    "text_a", "text_b", "text1", "text2", "text_1", "text_2", "value",
    "prefix", "suffix", "a", "b", "wildcard_text",
)


def _is_comfy_text_key(k):
    kl = str(k or "").lower()
    if kl in _COMFY_TEXT_KEYS:
        return True
    if any(bad in kl for bad in _COMFY_SKIP_STR_SUBSTRS):
        return False
    return kl.startswith(("text", "string", "prompt", "part_", "chunk_"))


def _collect_comfy_node_ids(nodes, node_id, visited=None):
    if visited is None:
        visited = set()
    nid = str(node_id)
    if nid in visited or nid not in nodes:
        return visited
    visited.add(nid)
    node = nodes.get(nid)
    if not isinstance(node, dict):
        return visited
    inputs = node.get("inputs") or {}
    for k, val in inputs.items():
        if str(k).lower() in ("clip", "model", "vae", "latent", "samples", "image", "mask"):
            continue
        if isinstance(val, list) and len(val) >= 1:
            _collect_comfy_node_ids(nodes, val[0], visited)
    return visited


def _collect_comfy_text_from_node(nodes, node_id, visited=None):
    if visited is None:
        visited = set()
    nid = str(node_id)
    if nid in visited or nid not in nodes:
        return []
    visited.add(nid)
    node = nodes.get(nid)
    if not isinstance(node, dict):
        return []
    cls = str(node.get("class_type") or "").lower()
    inputs = node.get("inputs") or {}
    texts = []

    # Wildcard 節點優先取已展開的 populated_text，避免抓到未展開的 __wildcard__
    pop = inputs.get("populated_text")
    if isinstance(pop, str) and pop.strip():
        return [pop.strip()]

    # ComfySwitchNode：依 switch 布林值只走作用中的那一條支線
    if "switch" in cls and ("on_true" in inputs or "on_false" in inputs):
        branch = inputs.get("on_true") if inputs.get("switch") else inputs.get("on_false")
        if isinstance(branch, str) and branch.strip():
            return [branch.strip()]
        if isinstance(branch, list) and len(branch) >= 1:
            return _collect_comfy_text_from_node(nodes, branch[0], visited)
        return []

    # 1. 先檢查已知與符合規則的文字輸入鍵（支援直接字串與上游連線）
    handled_keys = set()
    for key in _COMFY_TEXT_KEYS:
        if key not in inputs:
            continue
        handled_keys.add(key)
        val = inputs.get(key)
        if isinstance(val, str) and val.strip():
            texts.append(val.strip())
        elif isinstance(val, list) and len(val) >= 1:
            texts.extend(_collect_comfy_text_from_node(nodes, val[0], visited))

    # 2. 掃描其他自訂節點的文字／連線輸入（例如 StringConcatenate、Reroute、Switch、ConditioningConcat）
    for key, val in inputs.items():
        if key in handled_keys:
            continue
        kl = str(key).lower()
        if kl in _COMFY_SKIP_LINK_KEYS:
            continue
        if isinstance(val, list) and len(val) >= 1:
            if (
                _is_comfy_text_key(kl)
                or "conditioning" in kl
                or "reroute" in cls
                or "switch" in cls
                or "concat" in cls
                or "join" in cls
                or "prompt" in cls
                or "text" in cls
                or "string" in cls
                or "wildcard" in cls
                or any(k in cls for k in ("conditioning", "controlnet", "fluxguidance", "cfg", "guider"))
            ):
                texts.extend(_collect_comfy_text_from_node(nodes, val[0], visited))
        elif isinstance(val, str) and val.strip() and _is_comfy_text_key(kl):
            # 排除極短單純分隔符（如 "," 或 "\n"）
            if len(val.strip()) >= 2:
                texts.append(val.strip())

    return texts


def _parse_comfyui_prompt(prompt_json_str):
    try:
        data = json.loads(prompt_json_str) if isinstance(prompt_json_str, str) else prompt_json_str
    except Exception:
        return None
    if not isinstance(data, dict) or not data:
        return None

    pos_texts = []
    neg_texts = []
    neg_node_ids = set()
    loras = []
    model_name = ""

    # 1. 掃描 LoRA 與 Checkpoint 名稱
    for node in data.values():
        if not isinstance(node, dict):
            continue
        cls = str(node.get("class_type") or "").lower()
        inputs = node.get("inputs") or {}
        if "lora" in cls:
            for lk, lv in inputs.items():
                if "lora" in str(lk).lower() and isinstance(lv, str) and lv.strip() and lv.strip().lower() != "none":
                    loras.append(Path(lv).stem)
        if ("checkpoint" in cls or "unetloader" in cls or "diffusionmodelloader" in cls) and not model_name:
            cn = inputs.get("ckpt_name") or inputs.get("unet_name")
            if isinstance(cn, str) and cn.strip():
                model_name = Path(cn).stem

    # 2. 先標記所有 negative 支線節點，並從 Sampler / Guider 的 positive / conditioning / negative 回溯
    for node in data.values():
        if not isinstance(node, dict):
            continue
        cls = str(node.get("class_type") or "").lower()
        inputs = node.get("inputs") or {}
        if "negative" in inputs and isinstance(inputs["negative"], list) and inputs["negative"]:
            _collect_comfy_node_ids(data, inputs["negative"][0], neg_node_ids)
            neg_texts.extend(_collect_comfy_text_from_node(data, inputs["negative"][0]))
        if "positive" in inputs and isinstance(inputs["positive"], list) and inputs["positive"]:
            pos_texts.extend(_collect_comfy_text_from_node(data, inputs["positive"][0]))
        elif ("basicguider" in cls or "fluxguidance" in cls) and isinstance(inputs.get("conditioning"), list) and inputs["conditioning"]:
            pos_texts.extend(_collect_comfy_text_from_node(data, inputs["conditioning"][0]))

    # 3. 若沒找到 sampler 連線，退而掃描非 negative 支線的 TextEncode 節點（遞迴追蹤上游）
    if not pos_texts:
        for nid, node in data.items():
            if str(nid) in neg_node_ids or not isinstance(node, dict):
                continue
            cls = str(node.get("class_type") or "").lower()
            if "textencode" in cls or "prompt" in cls:
                pos_texts.extend(_collect_comfy_text_from_node(data, nid))

    # 去重保序，並排除意外混入的完全相同 negative 文本
    neg_unique = list(dict.fromkeys(t for t in neg_texts if t))
    neg_set = set(neg_unique)
    pos_unique = list(dict.fromkeys(t for t in pos_texts if t and t not in neg_set))
    pos = ", ".join(pos_unique)
    neg = ", ".join(neg_unique)
    if not pos and not neg:
        return None
    loras.extend(extract_loras(pos))
    loras = list(dict.fromkeys(loras))
    return {
        "has_meta": True,
        "generator": "comfyui",
        "positive": pos,
        "negative": neg,
        "cleaned": clean_prompt_for_story(pos),
        "loras": loras,
        "model": model_name,
        "raw_params": "",
    }


def _parse_novelai(comment_str, description_str=""):
    try:
        data = json.loads(comment_str) if isinstance(comment_str, str) else {}
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}

    pos = str(data.get("prompt") or description_str or "").strip()
    neg = str(data.get("uc") or "").strip()

    # NovelAI v4 結構支援
    v4 = data.get("v4_prompt")
    if isinstance(v4, dict):
        cap = v4.get("caption") or {}
        if isinstance(cap, dict):
            base = str(cap.get("base_caption") or "").strip()
            chars = [
                str(c.get("char_caption") or "").strip()
                for c in (cap.get("char_captions") or [])
                if isinstance(c, dict) and str(c.get("char_caption") or "").strip()
            ]
            combined = ", ".join(x for x in ([base] + chars) if x)
            if combined:
                pos = combined

    if not pos:
        return None
    return {
        "has_meta": True,
        "generator": "novelai",
        "positive": pos,
        "negative": neg,
        "cleaned": clean_prompt_for_story(pos),
        "loras": extract_loras(pos),
        "model": "NovelAI",
        "raw_params": "",
    }


def _read_png_chunks_raw(path):
    """直接讀 PNG tEXt / zTXt / iTXt chunk（補充 Pillow 可能遺漏的欄位）。"""
    out = {}
    try:
        raw = Path(path).read_bytes()
    except Exception:
        return out
    if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return out
    pos = 8
    n = len(raw)
    while pos + 12 <= n:
        length = struct.unpack(">I", raw[pos:pos + 4])[0]
        ctype = raw[pos + 4:pos + 8]
        data_start = pos + 8
        data_end = data_start + length
        if data_end > n:
            break
        chunk = raw[data_start:data_end]
        pos = data_end + 4
        try:
            if ctype == b"tEXt" and b"\x00" in chunk:
                k, v = chunk.split(b"\x00", 1)
                out[k.decode("latin1", "replace")] = v.decode("utf-8", "replace")
            elif ctype == b"zTXt" and b"\x00" in chunk:
                k, rest = chunk.split(b"\x00", 1)
                if len(rest) >= 2 and rest[0] == 0:
                    out[k.decode("latin1", "replace")] = zlib.decompress(rest[1:]).decode("utf-8", "replace")
            elif ctype == b"iTXt" and b"\x00" in chunk:
                k, rest = chunk.split(b"\x00", 1)
                if len(rest) >= 2:
                    comp_flag = rest[0]
                    after = rest[2:]
                    # lang\0translated\0text
                    parts = after.split(b"\x00", 2)
                    if len(parts) == 3:
                        text_bytes = zlib.decompress(parts[2]) if comp_flag == 1 else parts[2]
                        out[k.decode("latin1", "replace")] = text_bytes.decode("utf-8", "replace")
        except Exception:
            continue
        if ctype == b"IEND":
            break
    return out


def _decode_exif_user_comment(val):
    if isinstance(val, str):
        return val.strip()
    if not isinstance(val, (bytes, bytearray)):
        return ""
    b = bytes(val)
    if b.startswith(b"UNICODE\x00"):
        body = b[8:]
        # A1111/Forge 常用 UTF-16BE，但也可能有 UTF-16LE
        for enc in ("utf-16-be", "utf-16-le", "utf-8"):
            try:
                decoded = body.decode(enc).strip("\x00 ").strip()
                if decoded and ("\n" in decoded or "Steps:" in decoded or "," in decoded or len(decoded) > 4):
                    return decoded
            except Exception:
                continue
    elif b.startswith(b"ASCII\x00\x00\x00"):
        return b[8:].decode("utf-8", "replace").strip("\x00 ").strip()
    return b.decode("utf-8", "replace").strip("\x00 ").strip()


def _extract_exif_text(im):
    texts = []
    try:
        exif = im.getexif()
        if exif:
            # 0x010E ImageDescription
            desc = exif.get(0x010E)
            if isinstance(desc, str) and desc.strip():
                texts.append(desc.strip())
            # ExifIFD (0x8769) -> 0x9286 UserComment
            ifd = exif.get_ifd(0x8769) if hasattr(exif, "get_ifd") else {}
            if ifd and 0x9286 in ifd:
                uc = _decode_exif_user_comment(ifd[0x9286])
                if uc:
                    texts.append(uc)
            if 0x9286 in exif:
                uc = _decode_exif_user_comment(exif[0x9286])
                if uc:
                    texts.append(uc)
    except Exception:
        pass
    return texts


_RATING_TAG_RE = re.compile(r"\brating\s*[:_]\s*(explicit|questionable|sensitive|general|safe)\b", re.IGNORECASE)


def _extract_rating_hint(text):
    m = _RATING_TAG_RE.search(str(text or ""))
    if not m:
        return ""
    val = m.group(1).lower()
    return "general" if val == "safe" else val


def _clean_mixed_sidecar_positive(text):
    """保留自然語言段落，只對純逗號分隔的標籤行做畫質雜訊淨化。"""
    blocks = [b.strip() for b in re.split(r"\n{2,}", str(text or "").replace("\r\n", "\n").strip()) if b.strip()]
    out_blocks = []
    for blk in blocks:
        # 判斷是否為自然語言段落（含句號且逗號比例較低）
        if ("." in blk or "。" in blk) and blk.count(",") < max(4, len(blk) // 35):
            out_blocks.append(blk)
        else:
            cleaned = clean_prompt_for_story(blk)
            if cleaned:
                out_blocks.append(cleaned)
    return "\n\n".join(out_blocks)


def parse_sidecar_text(raw_text):
    """解析與圖片同名的 .txt 提示詞檔（WebUI/Forge infotext 或 ComfyUI 雙語／自然語言提示詞）。"""
    text = str(raw_text or "").replace("\r\n", "\n").strip()
    if not text:
        return None
    rating = _extract_rating_hint(text)
    if "\nNegative prompt:" in text or text.startswith("Negative prompt:") or re.search(r"\nSteps:\s*\d+", text):
        parsed = _parse_a1111_parameters(text)
        if parsed:
            parsed["generator"] = "sidecar_txt"
            parsed["rating"] = rating
            return parsed

    # ComfyUI / 純文字 / 標籤＋自然語言混合格式
    cleaned = _clean_mixed_sidecar_positive(text)
    return {
        "has_meta": True,
        "generator": "sidecar_txt",
        "positive": text,
        "negative": "",
        "cleaned": cleaned or text,
        "rating": rating,
        "loras": extract_loras(text),
        "model": "",
        "raw_params": "",
    }


def parse_image_meta(image_path):
    """解析單張圖片的 AI 生圖 META。若無 AI META，回傳 has_meta=False。"""
    p = Path(image_path)
    if not p.is_file():
        raise FileNotFoundError("找不到圖片檔：%s" % image_path)

    info = {}
    width, height = 0, 0
    fmt = p.suffix.lstrip(".").upper()
    exif_texts = []

    try:
        from PIL import Image

        with Image.open(p) as im:
            width, height = im.size
            fmt = im.format or fmt
            for k, v in (im.info or {}).items():
                if isinstance(v, (str, bytes)):
                    info[str(k)] = v.decode("utf-8", "replace") if isinstance(v, bytes) else v
            exif_texts = _extract_exif_text(im)
    except Exception:
        pass

    if p.suffix.lower() == ".png":
        raw_chunks = _read_png_chunks_raw(p)
        for k, v in raw_chunks.items():
            if k not in info and v:
                info[k] = v

    base_meta = {
        "has_meta": False,
        "generator": "",
        "positive": "",
        "negative": "",
        "cleaned": "",
        "loras": [],
        "model": "",
        "raw_params": "",
        "width": width,
        "height": height,
        "format": fmt,
    }

    # 1. A1111 / Forge PNG parameters
    if info.get("parameters"):
        parsed = _parse_a1111_parameters(info["parameters"])
        if parsed:
            return {**base_meta, **parsed}

    # 2. ComfyUI PNG prompt
    if info.get("prompt"):
        parsed = _parse_comfyui_prompt(info["prompt"])
        if parsed:
            return {**base_meta, **parsed}

    # 3. NovelAI PNG Comment / Description
    if info.get("Software") == "NovelAI" or (info.get("Comment") and ("\"prompt\"" in info["Comment"] or "\"v4_prompt\"" in info["Comment"])):
        parsed = _parse_novelai(info.get("Comment", ""), info.get("Description", ""))
        if parsed:
            return {**base_meta, **parsed}

    # 4. JPEG / WebP EXIF UserComment / ImageDescription
    for txt in exif_texts:
        if txt.lstrip().startswith("{"):
            parsed = _parse_comfyui_prompt(txt) or _parse_novelai(txt)
            if parsed:
                return {**base_meta, **parsed}
        if "Steps:" in txt or "Negative prompt:" in txt:
            parsed = _parse_a1111_parameters(txt)
            if parsed:
                return {**base_meta, **parsed}
        # 若為純文字生圖描述（且非單純相機型號）
        if len(txt) >= 20 and ("," in txt or " " in txt):
            return {
                **base_meta,
                "has_meta": True,
                "generator": "exif_text",
                "positive": txt,
                "cleaned": clean_prompt_for_story(txt),
                "loras": extract_loras(txt),
            }

    return base_meta
