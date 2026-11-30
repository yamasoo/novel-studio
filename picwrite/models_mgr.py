"""本機模型推薦清單與斷點續傳下載管理（小說 LLM GGUF / 無審查 VLM + mmproj / WD14 ONNX）。

特色：
  - 針對 RTX 5070 Ti 16GB VRAM 精選繁中文筆與 NSFW 友善（abliterated）模型。
  - 下載先寫入 .part，支援 HTTP Range 斷點續傳，完成後原子改名。
  - 同時管理單檔模型（LLM）與雙檔模型（VLM = gguf + mmproj；WD14 = model.onnx + selected_tags.csv）。
"""
import os
import urllib.error
import urllib.request
from pathlib import Path

RECOMMENDED_MODELS = [
    # ── 小說寫作主力 LLM（16GB VRAM 甜區優先） ──
    {
        "id": "qwen3_14b_abl_q5km",
        "kind": "llm",
        "name": "Qwen3-14B-abliterated（Q5_K_M，16GB 主力首選）",
        "tag": "繁中全能・無審查・長文穩",
        "vram": "約 11–13 GB VRAM（含 16K context）",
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
        "kind": "llm",
        "name": "Qwen3-14B-abliterated（Q4_K_M，省顯存／大上下文）",
        "tag": "繁中全能・無審查・可開 32K",
        "vram": "約 9–11 GB VRAM",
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
        "kind": "llm",
        "name": "Gemma-3-12B-it-abliterated（Q6_K，畫面感與文采）",
        "tag": "感官描寫強・無審查",
        "vram": "約 10–12 GB VRAM",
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
    {
        "id": "gemma3_27b_abl_iq4xs",
        "kind": "llm",
        "name": "Gemma-3-27B-it-abliterated（IQ4_XS，16GB 高階精修）",
        "tag": "旗艦文采・短中篇精寫",
        "vram": "約 14.5–15.5 GB VRAM（建議 8K context）",
        "size_mb": 14800,
        "files": [
            {
                "role": "model",
                "relpath": "gemma-3-27b-it-abliterated-IQ4_XS.gguf",
                "url": "https://huggingface.co/bartowski/mlabonne_gemma-3-27b-it-abliterated-GGUF/resolve/main/mlabonne_gemma-3-27b-it-abliterated-IQ4_XS.gguf",
                "min_bytes": 1000 * 1024 * 1024,
            }
        ],
    },
    {
        "id": "qwen3_8b_abl_q4km",
        "kind": "llm",
        "name": "Qwen3-8B-abliterated（Q4_K_M，極速輕量）",
        "tag": "超高速・無審查・備選",
        "vram": "約 5–6 GB VRAM",
        "size_mb": 5000,
        "files": [
            {
                "role": "model",
                "relpath": "Qwen3-8B-abliterated.Q4_K_M.gguf",
                "url": "https://huggingface.co/mradermacher/Qwen3-8B-abliterated-GGUF/resolve/main/Qwen3-8B-abliterated.Q4_K_M.gguf",
                "min_bytes": 500 * 1024 * 1024,
            }
        ],
    },

    # ── 本機多模態 VLM（llama-server --mmproj，無審查看圖反推） ──
    {
        "id": "joycaption_beta1_q4km",
        "kind": "vlm",
        "name": "JoyCaption Beta One（Q4_K_M + mmproj，NSFW 反推首選）",
        "tag": "專業看圖反推・SFW/NSFW 零拒答",
        "vram": "約 6–7 GB VRAM",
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
        "tag": "直出繁中畫面描述・無審查",
        "vram": "約 6–7 GB VRAM",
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
    {
        "id": "gemma3_12b_abl_vlm_q4km",
        "kind": "vlm",
        "name": "Gemma-3-12B-it-abliterated（Q4_K_M + mmproj，看圖寫文合一）",
        "tag": "一魚兩吃・免切模・無審查",
        "vram": "約 8.5–10 GB VRAM",
        "size_mb": 8150,
        "files": [
            {
                "role": "model",
                "relpath": "gemma-3-12b-it-abliterated-Q4_K_M.gguf",
                "url": "https://huggingface.co/bartowski/mlabonne_gemma-3-12b-it-abliterated-GGUF/resolve/main/mlabonne_gemma-3-12b-it-abliterated-Q4_K_M.gguf",
                "min_bytes": 1000 * 1024 * 1024,
            },
            {
                "role": "mmproj",
                "relpath": "mmproj-gemma-3-12b-it-abliterated-f16.gguf",
                "url": "https://huggingface.co/bartowski/mlabonne_gemma-3-12b-it-abliterated-GGUF/resolve/main/mmproj-mlabonne_gemma-3-12b-it-abliterated-f16.gguf",
                "min_bytes": 100 * 1024 * 1024,
            },
        ],
    },

    # ── WD14 ONNX 標籤反推（0 VRAM CPU 疾速推論） ──
    {
        "id": "wd_eva02_large_v3",
        "kind": "wd14",
        "name": "WD14 EVA02-Large v3（ONNX，最高精度標籤反推）",
        "tag": "二次元/插畫首選・自動分級・0 VRAM",
        "vram": "CPU 執行（約 1.2 GB 磁碟）",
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
    {
        "id": "wd_swinv2_v3",
        "kind": "wd14",
        "name": "WD14 SwinV2 v3（ONNX，輕量快速標籤反推）",
        "tag": "輕量省空間・0 VRAM",
        "vram": "CPU 執行（約 450 MB 磁碟）",
        "size_mb": 450,
        "files": [
            {
                "role": "onnx",
                "relpath": "wd14/wd-swinv2-tagger-v3/model.onnx",
                "url": "https://huggingface.co/SmilingWolf/wd-swinv2-tagger-v3/resolve/main/model.onnx",
                "min_bytes": 50 * 1024 * 1024,
            },
            {
                "role": "tags",
                "relpath": "wd14/wd-swinv2-tagger-v3/selected_tags.csv",
                "url": "https://huggingface.co/SmilingWolf/wd-swinv2-tagger-v3/resolve/main/selected_tags.csv",
                "min_bytes": 50 * 1024,
            },
        ],
    },
]

_MODEL_MAP = {m["id"]: m for m in RECOMMENDED_MODELS}


class ModelDownloadError(Exception):
    pass


def get_model_info(model_id):
    info = _MODEL_MAP.get(str(model_id or "").strip())
    if not info:
        raise ModelDownloadError("未知的模型 ID：%s" % model_id)
    return info


def resolve_model_files(model_id, models_dir):
    info = get_model_info(model_id)
    mdir = Path(models_dir)
    out = {}
    for f in info["files"]:
        out[f["role"]] = mdir / f["relpath"]
    return out


def models_status(models_dir):
    mdir = Path(models_dir)
    items = []
    known_ggufs = set()
    for info in RECOMMENDED_MODELS:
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
            "vram": info["vram"],
            "exists": all_exist,
            "size_mb": round(total_size / (1024 * 1024), 1) if total_size else 0,
            "part_mb": round(part_size / (1024 * 1024), 1) if part_size else 0,
            "expected_mb": info["size_mb"],
            "paths": role_paths,
        })

    custom_ggufs = []
    custom_mmprojs = []
    if mdir.is_dir():
        for f in sorted(mdir.glob("*.gguf")):
            if f.name in known_ggufs:
                continue
            entry = {
                "filename": f.name,
                "path": str(f),
                "size_mb": round(f.stat().st_size / (1024 * 1024), 1),
            }
            if "mmproj" in f.name.lower():
                custom_mmprojs.append(entry)
            else:
                custom_ggufs.append(entry)

    return {
        "models_dir": str(mdir),
        "recommended": items,
        "custom_ggufs": custom_ggufs,
        "custom_mmprojs": custom_mmprojs,
    }


def download_url(url, dst, *, on_progress=None, should_stop=None, min_bytes=0):
    """下載到 dst（先寫 .part，支援 Range 斷點續傳，完成後原子改名）。"""
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".part")

    existing = tmp.stat().st_size if tmp.is_file() else 0
    headers = {"User-Agent": "picture-writing/0.1"}
    if existing > 0:
        headers["Range"] = "bytes=%d-" % existing

    req = urllib.request.Request(url, headers=headers)
    try:
        resp = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as err:
        if err.code == 416 and existing > 0:
            tmp.unlink(missing_ok=True)
            existing = 0
            req = urllib.request.Request(url, headers={"User-Agent": "picture-writing/0.1"})
            try:
                resp = urllib.request.urlopen(req, timeout=60)
            except Exception as err2:
                raise ModelDownloadError("下載失敗：%s" % err2)
        else:
            raise ModelDownloadError("下載失敗（HTTP %d）：%s" % (err.code, err.reason))
    except Exception as err:
        raise ModelDownloadError("無法連線至下載來源：%s" % err)

    with resp:
        status = getattr(resp, "status", 200)
        resuming = (status == 206 and existing > 0)
        content_len = int(resp.headers.get("Content-Length") or 0)
        total = (existing + content_len) if resuming and content_len else content_len
        done = existing if resuming else 0
        mode = "ab" if resuming else "wb"

        with open(tmp, mode) as fh:
            while True:
                if should_stop and should_stop():
                    raise InterruptedError("使用者已暫停下載（已保留暫存檔，下次可續傳）")
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if on_progress:
                    on_progress(done, total)

    if min_bytes and done < min_bytes:
        raise ModelDownloadError("下載檔案大小異常（僅 %.1f MB），請重試" % (done / (1024 * 1024)))

    os.replace(tmp, dst)
    return {"path": str(dst), "size_bytes": done}


def download_model(model_id, models_dir, *, on_progress=None, should_stop=None):
    info = get_model_info(model_id)
    mdir = Path(models_dir)
    results = {}
    files = info["files"]
    for idx, f in enumerate(files):
        dst = mdir / f["relpath"]
        if dst.is_file() and dst.stat().st_size >= f.get("min_bytes", 1):
            results[f["role"]] = {"path": str(dst), "size_bytes": dst.stat().st_size, "skipped": True}
            continue

        def _cb(done, total, _idx=idx, _name=Path(f["relpath"]).name):
            if on_progress:
                on_progress(_idx, len(files), _name, done, total)

        results[f["role"]] = download_url(
            f["url"],
            dst,
            on_progress=_cb,
            should_stop=should_stop,
            min_bytes=f.get("min_bytes", 0),
        )
    return {"id": model_id, "kind": info["kind"], "files": results}


def delete_model(model_id, models_dir):
    info = get_model_info(model_id)
    mdir = Path(models_dir)
    removed = False
    for f in info["files"]:
        p = mdir / f["relpath"]
        for cand in (p, p.with_name(p.name + ".part")):
            if cand.is_file():
                cand.unlink()
                removed = True
    return removed
