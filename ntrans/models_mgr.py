"""建議本機 GGUF 模型清單與下載管理（下載至專案 models/ 目錄）。

特色：
  - 優先收錄 Tencent HY-MT1.5-7B（四向通用）與 SakuraLLM-14B v1.0（日→中輕小說旗艦）。
  - 下載先寫入 .part，支援 HTTP Range 斷點續傳，完成後才原子改名成 .gguf。
  - 支援背景任務回報進度與中途取消（保留 .part 以便續傳）。
"""
import os
import urllib.error
import urllib.request
from pathlib import Path

RECOMMENDED_MODELS = [
    {
        "id": "hy_mt3_7b_q4km",
        "name": "Tencent Hy-MT3-7B（Q4_K_M，最新第三代）",
        "tag": "中↔日 / 中↔英 102 語首選",
        "vram": "約 6–8 GB VRAM",
        "filename": "Hy-MT3-7B-Q4_K_M.gguf",
        "url": "https://huggingface.co/tencent/Hy-MT3-7B-GGUF/resolve/main/Hy-MT3-7B-Q4_K_M.gguf",
        "size_mb": 4700,
        "min_bytes": 500 * 1024 * 1024,
        "prompt_style": "standard",
    },
    {
        "id": "hy_mt3_30b_a3b_q4km",
        "name": "Tencent Hy-MT3-30B-A3B（Q4_K_M，最新 MoE 旗艦）",
        "tag": "中↔日 / 中↔英 旗艦（3B 激活）",
        "vram": "約 20–24 GB VRAM/RAM",
        "filename": "Hy-MT3-30B-A3B-Q4_K_M.gguf",
        "url": "https://huggingface.co/tencent/Hy-MT3-30B-A3B-GGUF/resolve/main/Hy-MT3-30B-A3B-Q4_K_M.gguf",
        "size_mb": 19000,
        "min_bytes": 1000 * 1024 * 1024,
        "prompt_style": "standard",
    },
    {
        "id": "sakura_14b_iq4xs",
        "name": "SakuraLLM-14B v1.0（IQ4_XS，省顯存）",
        "tag": "日→中 輕小說旗艦",
        "vram": "約 10–12 GB VRAM",
        "filename": "sakura-14b-qwen2.5-v1.0-iq4xs.gguf",
        "url": "https://huggingface.co/SakuraLLM/Sakura-14B-Qwen2.5-v1.0-GGUF/resolve/main/sakura-14b-qwen2.5-v1.0-iq4xs.gguf",
        "size_mb": 8400,
        "min_bytes": 1000 * 1024 * 1024,
        "prompt_style": "sakura",
    },
    {
        "id": "sakura_14b_q6k",
        "name": "SakuraLLM-14B v1.0（Q6_K，高畫質）",
        "tag": "日→中 輕小說旗艦",
        "vram": "約 14–16 GB VRAM",
        "filename": "sakura-14b-qwen2.5-v1.0-q6k.gguf",
        "url": "https://huggingface.co/SakuraLLM/Sakura-14B-Qwen2.5-v1.0-GGUF/resolve/main/sakura-14b-qwen2.5-v1.0-q6k.gguf",
        "size_mb": 12400,
        "min_bytes": 1000 * 1024 * 1024,
        "prompt_style": "sakura",
    },
    {
        "id": "hunyuan_mt_7b_q4km",
        "name": "Tencent Hunyuan-MT 1.5 7B（Q4_K_M，舊版）",
        "tag": "中↔日 / 中↔英 舊版相容",
        "vram": "約 6–8 GB VRAM",
        "filename": "HY-MT1.5-7B.Q4_K_M.gguf",
        "url": "https://huggingface.co/mradermacher/HY-MT1.5-7B-GGUF/resolve/main/HY-MT1.5-7B.Q4_K_M.gguf",
        "size_mb": 4730,
        "min_bytes": 500 * 1024 * 1024,
        "prompt_style": "standard",
    },
    {
        "id": "sakura_1_5b_q5ks",
        "name": "SakuraLLM-1.5B v1.0（Q5_K_S，輕量快速）",
        "tag": "日→中 輕量備選",
        "vram": "約 2–4 GB VRAM",
        "filename": "sakura-1.5b-qwen2.5-v1.0-Q5KS.gguf",
        "url": "https://huggingface.co/shing3232/Sakura-1.5B-Qwen2.5-v1.0-GGUF-IMX/resolve/main/sakura-1.5b-qwen2.5-v1.0-Q5KS.gguf",
        "size_mb": 1100,
        "min_bytes": 100 * 1024 * 1024,
        "prompt_style": "sakura",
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


def models_status(models_dir):
    mdir = Path(models_dir)
    items = []
    known_names = set()
    for info in RECOMMENDED_MODELS:
        known_names.add(info["filename"])
        p = mdir / info["filename"]
        part = mdir / (info["filename"] + ".part")
        size = p.stat().st_size if p.is_file() else 0
        part_size = part.stat().st_size if part.is_file() else 0
        exists = size >= info["min_bytes"]
        items.append({
            "id": info["id"],
            "name": info["name"],
            "tag": info["tag"],
            "vram": info["vram"],
            "filename": info["filename"],
            "path": str(p),
            "exists": exists,
            "size_mb": round(size / (1024 * 1024), 1) if size else 0,
            "part_mb": round(part_size / (1024 * 1024), 1) if part_size else 0,
            "expected_mb": info["size_mb"],
            "prompt_style": info["prompt_style"],
        })

    custom = []
    if mdir.is_dir():
        for f in sorted(mdir.glob("*.gguf")):
            if f.name in known_names:
                continue
            custom.append({
                "filename": f.name,
                "path": str(f),
                "size_mb": round(f.stat().st_size / (1024 * 1024), 1),
            })

    return {
        "models_dir": str(mdir),
        "recommended": items,
        "custom": custom,
    }


def download_url(url, dst, *, on_progress=None, should_stop=None, min_bytes=0):
    """下載到 dst（先寫 .part，支援 Range 斷點續傳，完成後原子改名）。"""
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".part")

    existing = tmp.stat().st_size if tmp.is_file() else 0
    headers = {"User-Agent": "novel-studio-transfer/0.1"}
    if existing > 0:
        headers["Range"] = "bytes=%d-" % existing

    req = urllib.request.Request(url, headers=headers)
    try:
        resp = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as err:
        # 若伺服器回 416（Range 超出範圍），清掉 .part 重下
        if err.code == 416 and existing > 0:
            tmp.unlink(missing_ok=True)
            existing = 0
            req = urllib.request.Request(url, headers={"User-Agent": "novel-studio-transfer/0.1"})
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
    dst = Path(models_dir) / info["filename"]
    return download_url(
        info["url"],
        dst,
        on_progress=on_progress,
        should_stop=should_stop,
        min_bytes=info.get("min_bytes", 0),
    )


def delete_model(model_id, models_dir):
    info = get_model_info(model_id)
    mdir = Path(models_dir)
    removed = False
    for name in (info["filename"], info["filename"] + ".part"):
        p = mdir / name
        if p.is_file():
            p.unlink()
            removed = True
    return removed
