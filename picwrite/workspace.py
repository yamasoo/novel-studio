"""看圖說故事專案工作區管理（純本機 JSON + Markdown + 圖片檔，強制原子寫檔與備份）。"""
import json
import os
import re
import shutil
import time
import uuid
from pathlib import Path

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
ALLOWED_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


def _now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def write_atomic(path, text):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp.%d" % os.getpid())
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, p)


def write_bytes_atomic(path, data):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp.%d" % os.getpid())
    tmp.write_bytes(data)
    os.replace(tmp, p)


def _safe_id(pid):
    s = str(pid or "").strip()
    if not _ID_RE.match(s):
        raise ValueError("不合法的專案或圖片 ID：%s" % s)
    return s


def project_dir(workspace_root, pid):
    root = Path(workspace_root).resolve()
    p = (root / _safe_id(pid)).resolve()
    if p.parent != root:
        raise ValueError("路徑越界")
    return p


def _meta_path(workspace_root, pid):
    return project_dir(workspace_root, pid) / "project.json"


def _save_project(workspace_root, data):
    pid = _safe_id(data["id"])
    data["updated_at"] = _now_iso()
    mp = _meta_path(workspace_root, pid)
    write_atomic(mp, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    # 同步輸出純文字草稿檔（方便使用者直接用編輯器檢視）
    draft = str(data.get("story_draft") or "")
    if draft.strip():
        dp = project_dir(workspace_root, pid) / "draft.md"
        if dp.is_file():
            bdir = project_dir(workspace_root, pid) / "backups"
            bdir.mkdir(parents=True, exist_ok=True)
            bname = "draft_%s.md" % time.strftime("%Y%m%d_%H%M%S")
            (bdir / bname).write_bytes(dp.read_bytes())
            # 僅保留最新 30 份備份
            baks = sorted(bdir.glob("draft_*.md"))
            for old in baks[:-30]:
                old.unlink(missing_ok=True)
        write_atomic(dp, draft)
    return data


def list_projects(workspace_root):
    root = Path(workspace_root)
    if not root.is_dir():
        return []
    items = []
    for d in root.iterdir():
        if not d.is_dir():
            continue
        mp = d / "project.json"
        if not mp.is_file():
            continue
        try:
            data = json.loads(mp.read_text(encoding="utf-8"))
        except Exception:
            continue
        imgs = data.get("images") or []
        items.append({
            "id": data.get("id") or d.name,
            "title": data.get("title") or "未命名故事",
            "image_count": len(imgs),
            "cover_image_id": imgs[0]["id"] if imgs else "",
            "has_story": bool(str(data.get("story_draft") or "").strip()),
            "story_chars": len(str(data.get("story_draft") or "").strip()),
            "created_at": data.get("created_at") or "",
            "updated_at": data.get("updated_at") or "",
        })
    items.sort(key=lambda x: x.get("updated_at") or "", reverse=True)
    return items


def _is_default_title(title):
    s = str(title or "").strip()
    if not s:
        return True
    return s in ("未命名看圖故事", "新看圖故事", "未命名故事") or s.startswith("看圖故事 ")


def suggest_title_from_image(orig_name, analysis=None):
    """依圖片 META 角色/LoRA 或圖檔名稱產生合理的初始顯示名稱。"""
    an = analysis if isinstance(analysis, dict) else {}
    chars = [str(c).strip() for c in (an.get("characters") or []) if str(c).strip()]
    if chars:
        return "%s的故事" % chars[0]
    loras = [str(x).strip() for x in (an.get("loras") or []) if str(x).strip()]
    if loras:
        clean_lora = re.sub(r"[_-]+", " ", loras[0]).strip()
        if clean_lora:
            return "%s的故事" % clean_lora[:32]
    stem = Path(orig_name or "").stem.strip()
    if stem and not stem.startswith("img_"):
        return stem[:40]
    return ""


def extract_story_heading(draft_text):
    for line in str(draft_text or "").replace("\r\n", "\n").splitlines():
        s = line.strip()
        if s.startswith("# "):
            t = s[2:].strip().strip("《》「」")
            if t:
                return t[:50]
        elif s:
            break
    return ""


def create_project(workspace_root, title="未命名看圖故事", *, auto_title=None):
    root = Path(workspace_root)
    root.mkdir(parents=True, exist_ok=True)
    pid = "pw_%s_%s" % (time.strftime("%Y%m%d_%H%M%S"), uuid.uuid4().hex[:6])
    pdir = project_dir(root, pid)
    (pdir / "images").mkdir(parents=True, exist_ok=True)
    now = _now_iso()
    clean_title = str(title or "未命名看圖故事").strip() or "未命名看圖故事"
    is_auto = _is_default_title(clean_title) if auto_title is None else bool(auto_title)
    data = {
        "id": pid,
        "title": clean_title,
        "auto_title": is_auto,
        "created_at": now,
        "updated_at": now,
        "images": [],
        "options": {
            "style": "light_novel",
            "pov": "third",
            "rating": "auto",
            "words": 1500,
            "lang": "zh-TW",
            "use_beat_sheet": True,
            "pacing_mode": "free",
            "partner_mode": "pov_me",
            "partner_desc": "",
            "custom_instruction": "",
            "system_prompt": "",
            "system_prompt_scope": "local",
            "system_prompt_mode": "append",
        },
        "premise": "",
        "character_sheet": "",
        "beat_sheet": "",
        "story_draft": "",
        "draft_versions": [],
    }
    return _save_project(root, data)


def load_project(workspace_root, pid):
    mp = _meta_path(workspace_root, pid)
    if not mp.is_file():
        raise FileNotFoundError("找不到專案：%s" % pid)
    return json.loads(mp.read_text(encoding="utf-8"))


def update_project(workspace_root, pid, patch):
    data = load_project(workspace_root, pid)
    if "title" in patch and str(patch["title"]).strip():
        data["title"] = str(patch["title"]).strip()
        if "auto_title" not in patch:
            data["auto_title"] = False
    if "auto_title" in patch:
        data["auto_title"] = bool(patch["auto_title"])
    if "premise" in patch:
        data["premise"] = str(patch["premise"] or "")
    if "character_sheet" in patch:
        data["character_sheet"] = str(patch["character_sheet"] or "")
    if "beat_sheet" in patch:
        data["beat_sheet"] = str(patch["beat_sheet"] or "")
    if "story_draft" in patch:
        data["story_draft"] = str(patch["story_draft"] or "")
    if "options" in patch and isinstance(patch["options"], dict):
        data["options"] = {**(data.get("options") or {}), **patch["options"]}
    return _save_project(workspace_root, data)


def snapshot_draft_version(workspace_root, pid, label="自動備份"):
    """將目前的非空草稿存入 draft_versions（最多保留 20 版），回傳更新後的專案。"""
    data = load_project(workspace_root, pid)
    cur = str(data.get("story_draft") or "").strip()
    if not cur:
        return data
    versions = list(data.get("draft_versions") or [])
    if versions and versions[0].get("text") == cur:
        return data
    ver = {
        "id": "v_%s_%s" % (time.strftime("%H%M%S"), uuid.uuid4().hex[:4]),
        "label": str(label or "歷史版本"),
        "created_at": _now_iso(),
        "chars": len(cur),
        "text": cur,
    }
    versions.insert(0, ver)
    data["draft_versions"] = versions[:20]
    return _save_project(workspace_root, data)


def restore_draft_version(workspace_root, pid, ver_id):
    data = load_project(workspace_root, pid)
    versions = list(data.get("draft_versions") or [])
    target = next((v for v in versions if v.get("id") == ver_id), None)
    if not target:
        raise FileNotFoundError("找不到指定版本：%s" % ver_id)
    cur = str(data.get("story_draft") or "").strip()
    if cur and cur != target.get("text"):
        versions.insert(0, {
            "id": "v_%s_%s" % (time.strftime("%H%M%S"), uuid.uuid4().hex[:4]),
            "label": "還原前自動保存",
            "created_at": _now_iso(),
            "chars": len(cur),
            "text": cur,
        })
        data["draft_versions"] = versions[:20]
    data["story_draft"] = str(target.get("text") or "")
    return _save_project(workspace_root, data)


def delete_project(workspace_root, pid):
    pdir = project_dir(workspace_root, pid)
    if not pdir.is_dir():
        return False
    shutil.rmtree(pdir)
    return True


def add_image(workspace_root, pid, orig_filename, raw_bytes, initial_analysis=None):
    data = load_project(workspace_root, pid)
    ext = Path(orig_filename or "image.png").suffix.lower()
    if ext not in ALLOWED_EXTS:
        ext = ".png"
    img_id = "img_%s" % uuid.uuid4().hex[:10]
    fname = img_id + ext
    img_path = project_dir(workspace_root, pid) / "images" / fname
    write_bytes_atomic(img_path, raw_bytes)

    analysis = initial_analysis if isinstance(initial_analysis, dict) else {}
    entry = {
        "id": img_id,
        "filename": fname,
        "orig_name": Path(orig_filename or fname).name,
        "note": "",
        "analysis": analysis,
        "edited_prompt": str(analysis.get("prompt") or ""),
        "added_at": _now_iso(),
    }
    data.setdefault("images", []).append(entry)
    _save_project(workspace_root, data)
    return entry


def get_image_path(workspace_root, pid, img_id):
    data = load_project(workspace_root, pid)
    iid = _safe_id(img_id)
    for img in data.get("images") or []:
        if img.get("id") == iid:
            p = (project_dir(workspace_root, pid) / "images" / img["filename"]).resolve()
            if p.is_file():
                return p
    raise FileNotFoundError("找不到圖片：%s" % img_id)


def update_image(workspace_root, pid, img_id, patch):
    data = load_project(workspace_root, pid)
    iid = _safe_id(img_id)
    target = None
    for img in data.get("images") or []:
        if img.get("id") == iid:
            target = img
            break
    if not target:
        raise FileNotFoundError("找不到圖片：%s" % img_id)
    if "note" in patch:
        target["note"] = str(patch["note"] or "")
    if "edited_prompt" in patch:
        target["edited_prompt"] = str(patch["edited_prompt"] or "")
    if "analysis" in patch and isinstance(patch["analysis"], dict):
        target["analysis"] = patch["analysis"]
        if patch.get("sync_prompt", True):
            target["edited_prompt"] = str(patch["analysis"].get("prompt") or target.get("edited_prompt") or "")
    _save_project(workspace_root, data)
    return target


def reorder_images(workspace_root, pid, order_ids):
    data = load_project(workspace_root, pid)
    imgs = data.get("images") or []
    by_id = {img["id"]: img for img in imgs}
    new_list = []
    seen = set()
    for iid in order_ids or []:
        if iid in by_id and iid not in seen:
            new_list.append(by_id[iid])
            seen.add(iid)
    for img in imgs:
        if img["id"] not in seen:
            new_list.append(img)
    data["images"] = new_list
    return _save_project(workspace_root, data)


def delete_image(workspace_root, pid, img_id):
    data = load_project(workspace_root, pid)
    iid = _safe_id(img_id)
    kept = []
    removed = None
    for img in data.get("images") or []:
        if img.get("id") == iid:
            removed = img
        else:
            kept.append(img)
    if not removed:
        return False
    p = project_dir(workspace_root, pid) / "images" / removed["filename"]
    p.unlink(missing_ok=True)
    data["images"] = kept
    _save_project(workspace_root, data)
    return True


def attach_sidecar_text(workspace_root, pid, txt_filename, parsed_analysis):
    """將同名 .txt 提示詞掛載至對應圖片（最優先）；若圖片尚未抵達則暫存於 pending_sidecars。"""
    data = load_project(workspace_root, pid)
    stem = Path(txt_filename or "").stem.strip().lower()
    if not stem:
        return {"matched": False, "project": data}

    matched_img = None
    for img in data.get("images") or []:
        if Path(img.get("orig_name") or "").stem.strip().lower() == stem:
            matched_img = img
            break

    if matched_img is not None:
        old_an = matched_img.get("analysis") or {}
        new_an = {
            "source": "sidecar_txt",
            "generator": "sidecar_txt",
            "rating": parsed_analysis.get("rating") or old_an.get("rating") or "",
            "characters": old_an.get("characters") or [],
            "loras": parsed_analysis.get("loras") or old_an.get("loras") or [],
            "model": parsed_analysis.get("model") or old_an.get("model") or "",
            "positive": parsed_analysis.get("positive") or "",
            "negative": parsed_analysis.get("negative") or "",
            "caption": "",
            "prompt": parsed_analysis.get("cleaned") or parsed_analysis.get("positive") or "",
            "width": old_an.get("width", 0),
            "height": old_an.get("height", 0),
        }
        matched_img["analysis"] = new_an
        matched_img["edited_prompt"] = new_an["prompt"]
        _save_project(workspace_root, data)
        return {"matched": True, "image": matched_img, "project": data}

    pending = dict(data.get("pending_sidecars") or {})
    pending[stem] = parsed_analysis
    data["pending_sidecars"] = pending
    _save_project(workspace_root, data)
    return {"matched": False, "pending": True, "project": data}


def pop_pending_sidecar(workspace_root, pid, orig_filename):
    data = load_project(workspace_root, pid)
    stem = Path(orig_filename or "").stem.strip().lower()
    pending = dict(data.get("pending_sidecars") or {})
    if stem and stem in pending:
        val = pending.pop(stem)
        data["pending_sidecars"] = pending
        _save_project(workspace_root, data)
        return val
    return None


def send_draft_to_ns_candidates(workspace_root, pid, ns_book_dir, *, chapter_no=None, include_images=True):
    """將看圖故事草稿安全寫入 novel-studio 書籍的 candidates/ch-XXXX.md（嚴禁改動 manuscript/），
    並可同步將本專案圖片匯入該章節的 illust/chapters/ch-XXXX/ 插圖目錄。"""
    proj = load_project(workspace_root, pid)
    draft = str(proj.get("story_draft") or "").strip()
    if not draft:
        raise ValueError("此專案尚未生成故事草稿")

    book_root = Path(ns_book_dir).resolve()
    if not book_root.is_dir():
        raise FileNotFoundError("找不到目標書籍目錄：%s" % book_root)

    cand_dir = book_root / "candidates"
    ms_dir = book_root / "manuscript"
    cand_dir.mkdir(parents=True, exist_ok=True)

    if chapter_no is None:
        max_no = 0
        for d in (ms_dir, cand_dir):
            if not d.is_dir():
                continue
            for f in d.glob("ch-*.md"):
                m = re.match(r"^ch-(\d+)\.md$", f.name)
                if m:
                    max_no = max(max_no, int(m.group(1)))
        chapter_no = max_no + 1
    else:
        chapter_no = int(chapter_no)
        if chapter_no < 1 or chapter_no > 9999:
            raise ValueError("章號必須在 1–9999 之間")

    target = cand_dir / ("ch-%04d.md" % chapter_no)
    # 若已有舊候選稿，先備份至 .studio/backup/（保留最新 30 份）
    if target.is_file():
        bdir = book_root / ".studio" / "backup"
        bdir.mkdir(parents=True, exist_ok=True)
        bname = "picwrite_%s_%s.md" % (target.stem, time.strftime("%Y%m%d_%H%M%S"))
        (bdir / bname).write_bytes(target.read_bytes())
        baks = sorted(bdir.glob("picwrite_%s_*.md" % target.stem))
        for old in baks[:-30]:
            old.unlink(missing_ok=True)

    # 確保第一行有 # 標題（符合 novel-studio v3 章節規範）
    if not draft.lstrip().startswith("# "):
        title = str(proj.get("title") or ("第 %d 章" % chapter_no)).strip()
        draft = "# %s\n\n%s" % (title, draft)

    write_atomic(target, draft.rstrip() + "\n")

    # 同步將本專案圖片匯入該章節插圖（illust/chapters/ch-XXXX/）
    added_illusts = []
    if include_images:
        imgs = proj.get("images") or []
        if imgs:
            try:
                from studio import illust as ns_illust
            except Exception:
                ns_illust = None
            if ns_illust is not None:
                ch_target = "chapter:%d" % chapter_no
                for img in imgs:
                    try:
                        img_path = get_image_path(workspace_root, pid, img.get("id") or "")
                        raw = img_path.read_bytes()
                        if not raw:
                            continue
                        an = img.get("analysis") or {}
                        meta = {
                            "origin": "picwrite",
                            "source_name": img.get("orig_name") or img_path.name,
                            "prompt": str(img.get("prompt_override") or an.get("prompt") or an.get("positive") or ""),
                            "negative": str(an.get("negative") or ""),
                        }
                        saved_name = ns_illust.save_image(str(book_root), ch_target, raw, meta)
                        added_illusts.append(saved_name)
                    except Exception:
                        continue

    return {
        "chapter_no": chapter_no,
        "path": str(target),
        "filename": target.name,
        "illustrations_added": len(added_illusts),
        "illustration_files": added_illusts,
    }
