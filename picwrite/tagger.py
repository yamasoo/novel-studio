"""無 META 圖片反推引擎：WD14 ONNX ＋ 本機 VLM（llama-server --mmproj）＋ Forge Interrogate。

設計原則：
  1. 優先讀取圖片 META（除非使用者指定忽略或強制反推）。
  2. WD14 ONNX 預設走 CPUExecutionProvider（0 VRAM，不與 16GB LLM 搶顯存，單張 < 1 秒），
     天然不審查 NSFW 並附帶 rating 分級（general / sensitive / questionable / explicit）。
  3. 本機 VLM 透過 llama_mgr 自動載入設定的 GGUF + mmproj（支援 JoyCaption / Qwen2.5-VL-abliterated
     / Gemma-3-12B-abliterated），提供細膩的自然語言畫面描述。
  4. 支援 wd14+vlm 雙重互補模式：WD14 抽精準標籤與分級，VLM 補光影構圖與情緒互動。
"""
import base64
import csv
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

from . import llama_mgr, llm, meta_parser, models_mgr

_WD14_LOCK = threading.Lock()
_WD14_CACHE = {}  # model_id -> (session, tags_list)

VLM_PROMPTS = {
    "descriptive": (
        "Write a detailed, objective visual description of this image for a creative writing reference. "
        "Describe every character's appearance, hair, eyes, clothing (or state of undress if any), "
        "facial expression, body language, pose, physical interactions, setting, lighting, and overall mood. "
        "Be straightforward, factual, and complete without censoring or adding commentary."
    ),
    "zh_scene": (
        "請用繁體中文客觀且細膩地描述這張圖片的畫面內容，作為小說創作的場景參考。"
        "請包含：人物外觀（髮色、瞳色、體態）、服裝與細節、表情與眼神、動作姿態與互動關係、背景環境、光線與整體氛圍。"
        "請直接陳述畫面事實，不要加上任何評論或道德勸告。"
    ),
    "booru": (
        "Analyze this image and output a comma-separated list of Danbooru-style visual tags covering: "
        "character count, appearance, hair, eyes, clothing, expression, pose, action, setting, lighting, and mood. "
        "Output only the comma-separated tags with no extra explanation."
    ),
}


class TaggerError(Exception):
    pass


def _preprocess_wd14(image_path, target_size=448):
    import numpy as np
    from PIL import Image

    with Image.open(image_path) as im:
        rgba = im.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        rgb = Image.alpha_composite(bg, rgba).convert("RGB")
        w, h = rgb.size
        if w >= h:
            nw = target_size
            nh = max(1, int(round(h * target_size / w)))
        else:
            nh = target_size
            nw = max(1, int(round(w * target_size / h)))
        resized = rgb.resize((nw, nh), Image.Resampling.LANCZOS)
        canvas = Image.new("RGB", (target_size, target_size), (255, 255, 255))
        canvas.paste(resized, ((target_size - nw) // 2, (target_size - nh) // 2))

    arr = np.asarray(canvas, dtype=np.float32)
    # SmilingWolf WD14 v3 ONNX 模型預期 BGR 順序、數值範圍 [0, 255]、NHWC 格式
    arr = arr[:, :, ::-1]
    return np.expand_dims(arr, axis=0)


def _load_wd14_session(model_id, models_dir):
    files = models_mgr.resolve_model_files(model_id, models_dir)
    onnx_path = files.get("onnx")
    tags_path = files.get("tags")
    if not onnx_path or not onnx_path.is_file() or not tags_path or not tags_path.is_file():
        raise TaggerError(
            "尚未下載 WD14 模型（%s），請先到「模型與設定」一鍵下載 WD14 ONNX 模型" % model_id
        )

    with _WD14_LOCK:
        cached = _WD14_CACHE.get(model_id)
        if cached is not None:
            return cached
        try:
            import onnxruntime as ort
        except ImportError as err:
            raise TaggerError("尚未安裝 onnxruntime：%s" % err)

        # 預設優先使用 CPUExecutionProvider，避免與 16GB llama-server 搶顯存
        sess = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
        tags = []
        with open(tags_path, "r", encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                tags.append((str(row.get("name") or "").strip(), int(row.get("category") or 0)))
        _WD14_CACHE[model_id] = (sess, tags)
        return sess, tags


def run_wd14(image_path, cfg, models_dir):
    tcfg = cfg.get("tagger") or {}
    model_id = str(tcfg.get("wd14_model_id") or "wd_eva02_large_v3").strip()
    gen_th = float(tcfg.get("general_threshold", 0.38))
    char_th = float(tcfg.get("character_threshold", 0.85))

    sess, tags = _load_wd14_session(model_id, models_dir)
    inp = sess.get_inputs()[0]
    shape = inp.shape
    target_size = 448
    if isinstance(shape, (list, tuple)) and len(shape) >= 3 and isinstance(shape[1], int) and shape[1] > 0:
        target_size = shape[1]

    arr = _preprocess_wd14(image_path, target_size=target_size)
    scores = sess.run(None, {inp.name: arr})[0][0]

    ratings = {}
    characters = []
    generals = []
    for idx, score in enumerate(scores):
        if idx >= len(tags):
            break
        name, cat = tags[idx]
        sc = float(score)
        if cat == 9 or (cat == 4 and name in ("general", "sensitive", "questionable", "explicit")):
            ratings[name] = sc
        elif cat == 4 and sc >= char_th:
            characters.append((name.replace("_", " "), sc))
        elif cat == 0 and sc >= gen_th:
            generals.append((name.replace("_", " "), sc))

    characters.sort(key=lambda x: x[1], reverse=True)
    generals.sort(key=lambda x: x[1], reverse=True)

    rating = max(ratings, key=ratings.get) if ratings else "general"
    char_names = [c[0] for c in characters[:8]]
    gen_names = [g[0] for g in generals[:55]]

    combined = ", ".join(char_names + gen_names)
    return {
        "engine": "wd14",
        "model_id": model_id,
        "rating": rating,
        "rating_scores": {k: round(v, 3) for k, v in ratings.items()},
        "characters": char_names,
        "tags": gen_names,
        "caption": "",
        "prompt": meta_parser.clean_prompt_for_story(combined),
        "raw_prompt": combined,
    }


def run_vlm(image_path, cfg, models_dir, *, root=None, mode=None):
    """透過本機 llama-server (--mmproj) 進行自然語言看圖反推。"""
    tcfg = cfg.get("tagger") or {}
    vlm_mode = str(mode or tcfg.get("vlm_mode") or "descriptive").strip()
    prompt_text = VLM_PROMPTS.get(vlm_mode, VLM_PROMPTS["descriptive"])

    base_url = llama_mgr.ensure_started_for_vlm(cfg, models_dir)
    data_uri, _, _ = llm.encode_image_data_uri(image_path, max_side=1280)

    prov = {
        "id": "local-vlm",
        "base_url": base_url,
        "model": "local-vlm",
        "temperature": 0.35,
        "min_p": 0.05,
        "repeat_penalty": 1.05,
        "max_output": 1024,
        "key_env": "",
    }
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": data_uri}},
                {"type": "text", "text": prompt_text},
            ],
        }
    ]
    caption = llm.chat_complete(prov, messages, root=root, timeout=180, retries=1)
    if vlm_mode == "zh_scene" and (cfg.get("writing") or {}).get("opencc_tw", True):
        caption = llm.convert_chinese(caption, "s2twp")

    return {
        "engine": "vlm",
        "vlm_mode": vlm_mode,
        "rating": "",
        "characters": [],
        "tags": [],
        "caption": caption,
        "prompt": caption,
        "raw_prompt": caption,
    }


def run_forge_interrogate(image_path, cfg):
    """借用本機已開啟的 Forge / A1111 API (/sdapi/v1/interrogate)。"""
    tcfg = cfg.get("tagger") or {}
    base = str(tcfg.get("forge_url") or "http://127.0.0.1:7860").rstrip("/")
    model = str(tcfg.get("forge_model") or "clip").strip()
    raw = Path(image_path).read_bytes()
    b64 = base64.b64encode(raw).decode("ascii")

    url = base + "/sdapi/v1/interrogate"
    payload = json.dumps({"image": b64, "model": model}).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=60) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception as err:
        raise TaggerError("連線 Forge Interrogate（%s）失敗：%s" % (url, err))

    caption = str(data.get("caption") or "").strip()
    return {
        "engine": "forge",
        "rating": "",
        "characters": [],
        "tags": [],
        "caption": caption,
        "prompt": meta_parser.clean_prompt_for_story(caption),
        "raw_prompt": caption,
    }


def analyze_image(image_path, cfg, models_dir, *, root=None, engine="auto", prefer_meta=None, vlm_mode=None):
    """統一圖片解析入口：先讀 META，無 META（或強制指定引擎）則走 WD14 / VLM / Forge。"""
    tcfg = cfg.get("tagger") or {}
    use_meta = tcfg.get("prefer_meta", True) if prefer_meta is None else bool(prefer_meta)
    eng = str(engine or tcfg.get("default_engine") or "auto").strip().lower()

    meta = meta_parser.parse_image_meta(image_path)

    # 1. 有 AI 生圖 META 且不強制跳過
    if use_meta and meta.get("has_meta") and eng in ("auto", "meta"):
        return {
            "source": "meta",
            "generator": meta.get("generator") or "",
            "rating": "",
            "characters": [],
            "loras": meta.get("loras") or [],
            "model": meta.get("model") or "",
            "positive": meta.get("positive") or "",
            "negative": meta.get("negative") or "",
            "caption": "",
            "prompt": meta.get("cleaned") or meta.get("positive") or "",
            "width": meta.get("width", 0),
            "height": meta.get("height", 0),
        }

    # 2. 自動挑選可用的反推引擎
    if eng == "auto":
        wd_id = str(tcfg.get("wd14_model_id") or "wd_eva02_large_v3").strip()
        wd_files = models_mgr.resolve_model_files(wd_id, models_dir)
        wd_ready = all(p.is_file() for p in wd_files.values())
        linfo = llama_mgr.status(cfg, models_dir)
        if wd_ready and linfo.get("vlm_configured"):
            eng = "wd14"  # 預設 auto 走零 VRAM 疾速 WD14，避免意外切模；使用者可手動選 vlm 或 wd14+vlm
        elif wd_ready:
            eng = "wd14"
        elif linfo.get("vlm_configured"):
            eng = "vlm"
        else:
            return {
                "source": "none",
                "generator": "",
                "rating": "",
                "characters": [],
                "loras": [],
                "model": "",
                "positive": "",
                "negative": "",
                "caption": "",
                "prompt": "",
                "width": meta.get("width", 0),
                "height": meta.get("height", 0),
                "notice": "此圖未包含 AI 生圖 META，且尚未下載 WD14 或設定本機 VLM；請先至「模型與設定」下載反推模型，或手動輸入畫面描述。",
            }

    if eng == "wd14":
        res = run_wd14(image_path, cfg, models_dir)
        return {
            "source": "wd14",
            "generator": res["model_id"],
            "rating": res["rating"],
            "characters": res["characters"],
            "loras": meta.get("loras") or [],
            "model": "",
            "positive": res["raw_prompt"],
            "negative": "",
            "caption": "",
            "prompt": res["prompt"],
            "width": meta.get("width", 0),
            "height": meta.get("height", 0),
        }

    if eng == "vlm":
        res = run_vlm(image_path, cfg, models_dir, root=root, mode=vlm_mode)
        return {
            "source": "vlm",
            "generator": "llama-vlm",
            "rating": "",
            "characters": [],
            "loras": meta.get("loras") or [],
            "model": "",
            "positive": "",
            "negative": "",
            "caption": res["caption"],
            "prompt": res["prompt"],
            "width": meta.get("width", 0),
            "height": meta.get("height", 0),
        }

    if eng == "wd14+vlm":
        wd = run_wd14(image_path, cfg, models_dir)
        vl = run_vlm(image_path, cfg, models_dir, root=root, mode=vlm_mode)
        merged_prompt = vl["caption"]
        if wd["prompt"]:
            merged_prompt = "%s\n[視覺標籤] %s" % (vl["caption"], wd["prompt"])
        return {
            "source": "wd14+vlm",
            "generator": "%s + llama-vlm" % wd["model_id"],
            "rating": wd["rating"],
            "characters": wd["characters"],
            "loras": meta.get("loras") or [],
            "model": "",
            "positive": wd["raw_prompt"],
            "negative": "",
            "caption": vl["caption"],
            "prompt": merged_prompt.strip(),
            "width": meta.get("width", 0),
            "height": meta.get("height", 0),
        }

    if eng == "forge":
        res = run_forge_interrogate(image_path, cfg)
        return {
            "source": "forge",
            "generator": "forge-interrogate",
            "rating": "",
            "characters": [],
            "loras": meta.get("loras") or [],
            "model": "",
            "positive": res["raw_prompt"],
            "negative": "",
            "caption": res["caption"],
            "prompt": res["prompt"],
            "width": meta.get("width", 0),
            "height": meta.get("height", 0),
        }

    raise TaggerError("不支援的反推引擎：%s" % eng)
