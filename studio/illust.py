# -*- coding: utf-8 -*-
"""
插圖：每個章節、角色、勢力、世界觀項目、封面都可以有插圖（全部選用）。

書目錄/illust/
├── .gitignore                 圖片預設不進 git
├── cover/
├── chapters/第003章/
├── characters/林晚/   factions/沈家/   world/玉珮/
每個資料夾：圖片 + 同名 .json（提示詞、seed、參數、來源片段）+ _illustrations.json（主圖、提示詞草稿）

能在本機做的都在本機做：挑片段（打分）、中文→Danbooru 標籤查表、套用 StyleSelectorXL 樣式表、
組裝 Anima 提示詞。只有「把中文場景寫成英文描述」這一步需要 AI（另外的任務）。
"""
import base64
import copy
import csv
import json
import os
import random
import re
import shutil
import time
import zipfile
from xml.etree import ElementTree as ET

from . import project, prompts, visual_card
from . import layout, sections
from . import base_styles

ROOT = layout.ILLUST
INDEX = layout.ILLUST_INDEX
IMG_EXT = (".png", ".jpg", ".jpeg", ".webp")
# （設定資料夾, 顯示用的類別名稱）。插圖資料夾裡用設定資料夾的最後一段當子資料夾（illust/characters/林晚/）
ENTITY_DIRS = ((layout.CHARACTERS, "角色"), (layout.FACTIONS, "勢力"), (layout.WORLD, "世界觀"))   # literal-ok: 顯示用的類別名稱
CARD_HEAD = "## 繪圖提示"

DEFAULTS = {
    "forge_url": "http://127.0.0.1:7860",
    "forge_dir": "",
    "style_sheet": "",
    "tag_csv": "",
    "tag_zh_csv": "",
    "params": "Steps: 30, Sampler: Euler a, CFG scale: 4.5",
    "width": 896, "height": 1152,
    "quality": "masterpiece, best quality, score_7",
    "safety": "safe",
    "negative": "worst quality, low quality, score_1, score_2, score_3, artist name",
    "format": "mixed",            # mixed：標籤＋自然語言；tags：只有標籤；natural：自然語言為主
    "style_source": "prompt",     # 樣式表用哪個欄位：prompt、naturl_prompt、both
    "show_nsfw_styles": False,
    "save_in_forge": False,       # 也存一份在 Forge 的 outputs 資料夾
    "provider": "",               # 產生提示詞用的 AI（空白＝面板目前的執行者）
    # 出圖後端：forge＝Forge Neo；comfy＝ComfyUI
    "backend": "forge",
    "comfy_url": "http://127.0.0.1:8188",
    "comfy_profile": "anima",
    "comfy_keep_output": False,   # 也存一份在 ComfyUI 的 output 資料夾（否則只放暫存）
    "comfy_lora_dir": "",         # 讀 LoRA 同名 JSON 用；空白＝問 ComfyUI
    "forge_loras": [],            # Forge 出圖時加進提示詞的 LoRA（<lora:名稱:強度>）
    # ComfyUI 出圖設定：workflow 留空＝用 examples/comfy/ 的範本；模型留空＝照 workflow
    "comfy_profiles": [
        {"id": "anima", "name": "Anima", "kind": "anima", "workflow": "", "unet": "", "clip": "", "vae": "",
         "steps": "", "cfg": "", "sampler": "", "scheduler": "",
         "upsampler": False, "upsampler_clip": "", "negative": "", "loras": []},
        {"id": "moss", "name": "MOSS-Image", "kind": "moss", "workflow": "", "unet": "", "clip": "", "vae": "",
         "steps": "", "cfg": "", "sampler": "", "scheduler": "",
         "upsampler": False, "upsampler_mode": "layout_json", "upsampler_clip": "", "negative": "", "loras": []},
    ],
}
SIZES = [("直式", 896, 1152), ("橫式", 1152, 896), ("方形", 1024, 1024), ("寬螢幕", 1344, 768), ("長直式", 768, 1344)]


class IllustError(project.ProjectError):
    pass


# ---------------------------------------------------------------------------
# LoRA：同目錄同名 .json（Forge／A1111「Edit metadata」的格式）
# ---------------------------------------------------------------------------
LORA_TRIGGER_WORDS = 3   # 觸發詞只取 activation text 的前幾個詞


def lora_hint(path):
    """讀 LoRA 旁邊的同名 JSON：觸發詞取 activation text 前 3 個詞，強度用 preferred weight（0＝沒設，用 1）。
    沒有 JSON 或 activation text 空白時，觸發詞用檔名。不讀 negative text。"""
    stem = os.path.splitext(os.path.basename(str(path or "").replace("\\", "/")))[0]
    out = {"trigger": stem, "strength": 1.0, "json": False}
    j = os.path.splitext(str(path or ""))[0] + ".json"
    if path and os.path.isfile(j):
        try:
            with open(j, encoding="utf-8-sig") as f:
                d = json.load(f)
        except (OSError, ValueError):
            return out
        out["json"] = True
        words = [w.strip() for w in re.split(r"[,，\n]", str(d.get("activation text") or "")) if w.strip()]
        if words:
            out["trigger"] = ", ".join(words[:LORA_TRIGGER_WORDS])
        try:
            w = float(d.get("preferred weight") or 0)
        except (TypeError, ValueError):
            w = 0
        if w > 0:
            out["strength"] = round(w, 2)
    return out


# ---------------------------------------------------------------------------
# 目標與路徑
# ---------------------------------------------------------------------------
def target_dir(book_dir, target):
    """target：cover、chapter:3、entity:bible/characters/林晚.md。回傳 (絕對路徑, 相對路徑, 說明)。"""
    if target == "cover":
        rel = ROOT + "/" + layout.ILLUST_COVER
        label = "封面"
    elif target.startswith("chapter:"):
        no = int(target.split(":", 1)[1])
        rel = ROOT + "/" + layout.ILLUST_CHAPTERS + "/" + layout.chapter_stem(no)
        label = "第%d章" % no
    elif target.startswith("entity:"):
        f = target.split(":", 1)[1].replace("\\", "/")
        m = re.match(r"^%s/(%s|%s|%s)/([^/]+)\.md$" % tuple(re.escape(x) for x in (
            layout.BIBLE, *(layout.parts(s)[-1] for s in (layout.CHARACTERS, layout.FACTIONS, layout.WORLD)))), f)
        if not m:
            raise IllustError("只有角色、勢力、世界觀的設定檔可以加插圖")
        rel = "%s/%s/%s" % (ROOT, m.group(1), m.group(2))
        label = m.group(2)
    else:
        raise IllustError("不認得的插圖目標：%s" % target)
    return os.path.join(book_dir, *rel.split("/")), rel, label


def _ensure_root(book_dir):
    d = os.path.join(book_dir, ROOT)
    os.makedirs(d, exist_ok=True)
    gi = os.path.join(d, ".gitignore")
    if not os.path.exists(gi):
        with open(gi, "w", encoding="utf-8", newline="\n") as f:
            f.write("# 插圖檔案很大，預設不進 git。想一起版本控制就刪掉這個檔案。\n*\n!.gitignore\n")


def _read_json(p, default):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _write_json(p, data):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def load_index(book_dir, target):
    d, _, _ = target_dir(book_dir, target)
    return _read_json(os.path.join(d, INDEX), {})


def save_index(book_dir, target, idx):
    d, _, _ = target_dir(book_dir, target)
    _ensure_root(book_dir)
    _write_json(os.path.join(d, INDEX), idx)


def list_images(book_dir, target):
    d, rel, label = target_dir(book_dir, target)
    idx = _read_json(os.path.join(d, INDEX), {})
    out = []
    if os.path.isdir(d):
        for f in os.listdir(d):
            if f.lower().endswith(IMG_EXT):
                p = os.path.join(d, f)
                meta = _read_json(os.path.splitext(p)[0] + ".json", {})
                out.append({"file": f, "path": rel + "/" + f, "mtime": os.path.getmtime(p), "size": os.path.getsize(p),
                            "seed": meta.get("seed"), "origin": meta.get("origin", "upload"),
                            "width": meta.get("width"), "height": meta.get("height"),
                            "prompt": meta.get("prompt", ""), "upsampled_prompt": meta.get("upsampled_prompt", ""),
                            "negative": meta.get("negative", ""), "comfy_profile": meta.get("comfy_profile", ""),
                            "main": f == idx.get("main")})
    out.sort(key=lambda x: -x["mtime"])
    if out and not any(x["main"] for x in out) and idx.get("main") is None:
        pass
    return {"target": target, "label": label, "dir": rel, "images": out, "main": idx.get("main"),
            "draft": idx.get("draft") or {}}


def main_image(book_dir, target):
    """主圖的絕對路徑；沒有指定主圖就用最新一張；都沒有回傳 None。"""
    try:
        d, _, _ = target_dir(book_dir, target)
    except IllustError:
        return None
    if not os.path.isdir(d):
        return None
    idx = _read_json(os.path.join(d, INDEX), {})
    if idx.get("main") and os.path.isfile(os.path.join(d, idx["main"])):
        return os.path.join(d, idx["main"])
    return None


def cover_info(book_dir):
    """書架用封面資訊：優先取 illust/cover/ 主圖，未指定主圖時取最新一張；無圖回傳 None。"""
    p = main_image(book_dir, "cover")
    if not p:
        try:
            d, _, _ = target_dir(book_dir, "cover")
        except IllustError:
            return None
        if not os.path.isdir(d):
            return None
        imgs = [os.path.join(d, f) for f in os.listdir(d) if f.lower().endswith(IMG_EXT)]
        if not imgs:
            return None
        imgs.sort(key=lambda x: os.path.getmtime(x), reverse=True)
        p = imgs[0]
    try:
        mtime = int(os.path.getmtime(p))
    except OSError:
        mtime = 0
    return {"path": ROOT + "/cover/" + os.path.basename(p), "mtime": mtime}


def chapter_covers(book_dir):
    """一次掃描各章的選定主圖（illust/chapters/*/index.json 的 main）；不開圖檔，給章節卡片列表用。"""
    root = os.path.join(book_dir, ROOT, layout.ILLUST_CHAPTERS)
    if not os.path.isdir(root):
        return {}
    out = {}
    try:
        entries = list(os.scandir(root))
    except OSError:
        return {}
    for entry in entries:
        if not entry.is_dir():
            continue
        m = re.search(r"(\d+)", entry.name)
        if not m:
            continue
        no = int(m.group(1))
        idx = _read_json(os.path.join(entry.path, INDEX), {})
        main = idx.get("main")
        if not main:
            continue
        p = os.path.join(entry.path, main)
        try:
            if not os.path.isfile(p):
                continue
            mtime = int(os.path.getmtime(p))
        except OSError:
            continue
        out[no] = {"path": "%s/%s/%s/%s" % (ROOT, layout.ILLUST_CHAPTERS, entry.name, main), "mtime": mtime}
    return out


def set_main(book_dir, target, name):
    d, _, _ = target_dir(book_dir, target)
    if name and not os.path.isfile(os.path.join(d, os.path.basename(name))):
        raise IllustError("找不到這張圖")
    idx = load_index(book_dir, target)
    idx["main"] = os.path.basename(name) if name else None
    save_index(book_dir, target, idx)


def save_draft(book_dir, target, draft):
    idx = load_index(book_dir, target)
    idx["draft"] = draft
    save_index(book_dir, target, idx)


def _new_name(d, seed=None, ext=".png"):
    base = time.strftime("%Y%m%d-%H%M%S") + ("-%s" % seed if seed not in (None, "", -1) else "")
    name, n = base + ext, 2
    while os.path.exists(os.path.join(d, name)):
        name = "%s-%d%s" % (base, n, ext)
        n += 1
    return name


def _sniff_ext(data):
    if data.startswith(b"\x89PNG"):
        return ".png"
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


def _image_size(data):
    try:
        if data.startswith(b"\x89PNG"):
            return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
        if data[:3] == b"\xff\xd8\xff":
            i = 2
            while i < len(data):
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker in (0xC0, 0xC1, 0xC2):
                    return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
                i += 2 + int.from_bytes(data[i + 2:i + 4], "big")
    except Exception:
        pass
    return None, None


def save_image(book_dir, target, data, meta):
    """存一張圖（bytes），回傳檔名。meta 寫進同名 .json。"""
    ext = _sniff_ext(data)
    if not ext:
        raise IllustError("只能存 PNG、JPG、WEBP 圖片")
    d, rel, _ = target_dir(book_dir, target)
    _ensure_root(book_dir)
    os.makedirs(d, exist_ok=True)
    name = _new_name(d, meta.get("seed"), ext)
    with open(os.path.join(d, name), "wb") as f:
        f.write(data)
    w, h = _image_size(data)
    meta = dict(meta, created=time.time(), width=meta.get("width") or w, height=meta.get("height") or h)
    stem = os.path.splitext(name)[0]
    _write_json(os.path.join(d, stem + ".json"), meta)
    final_prompt = str(meta.get("upsampled_prompt") or meta.get("prompt") or "").strip()
    if final_prompt:
        txt_p = os.path.join(d, stem + ".txt")
        tmp_p = txt_p + ".tmp"
        with open(tmp_p, "w", encoding="utf-8", newline="\n") as f:
            f.write(final_prompt + "\n")
        os.replace(tmp_p, txt_p)
    idx = load_index(book_dir, target)
    if not idx.get("main"):
        idx["main"] = name
        save_index(book_dir, target, idx)
    return name


def upload(book_dir, target, files):
    names = []
    for f in files or []:
        try:
            data = base64.b64decode(f.get("data") or "")
        except Exception:
            raise IllustError("圖片「%s」讀取失敗" % f.get("name"))
        if len(data) > 30 * 1024 * 1024:
            raise IllustError("圖片「%s」超過 30MB" % f.get("name"))
        names.append(save_image(book_dir, target, data, {"origin": "upload", "source_name": f.get("name")}))
    if not names:
        raise IllustError("請選擇圖片")
    return names


def delete_image(book_dir, target, name):
    d, _, _ = target_dir(book_dir, target)
    name = os.path.basename(name or "")
    p = os.path.join(d, name)
    if not name.lower().endswith(IMG_EXT) or not os.path.isfile(p):
        raise IllustError("找不到這張圖")
    bak = layout.path(book_dir, layout.STUDIO_BACKUP, layout.ILLUST)
    os.makedirs(bak, exist_ok=True)
    stamp = int(time.time())
    shutil.move(p, os.path.join(bak, "%d_%s" % (stamp, name)))
    side = os.path.splitext(p)[0] + ".json"
    if os.path.isfile(side):
        shutil.move(side, os.path.join(bak, "%d_%s" % (stamp, os.path.basename(side))))
    idx = load_index(book_dir, target)
    if idx.get("main") == name:
        rest = [x for x in os.listdir(d) if x.lower().endswith(IMG_EXT)]
        idx["main"] = sorted(rest)[-1] if rest else None
        save_index(book_dir, target, idx)


def image_path(book_dir, rel):
    p = project.safe_path(book_dir, rel)
    if not rel.replace("\\", "/").startswith(ROOT + "/") or not p.lower().endswith(IMG_EXT) or not os.path.isfile(p):
        raise IllustError("找不到這張圖")
    return p


def overview(book_dir):
    """全書插圖總覽：封面、各章、各設定項目的張數與主圖。"""
    out = []
    root = os.path.join(book_dir, ROOT)

    def add(target):
        try:
            info = list_images(book_dir, target)
        except IllustError:
            return
        if info["images"]:
            out.append({"target": target, "label": info["label"], "count": len(info["images"]),
                        "main": (info["dir"] + "/" + info["main"]) if info["main"] else info["dir"] + "/" + info["images"][0]["file"]})
    add("cover")
    for r in project.scan_chapters(book_dir):
        add("chapter:%d" % r["no"])
    for rel_dir, _ in ENTITY_DIRS:
        d = os.path.join(root, layout.parts(rel_dir)[-1])
        if os.path.isdir(d):
            for name in sorted(os.listdir(d)):
                add("entity:" + layout.entry(rel_dir, name))
    return out


# ---------------------------------------------------------------------------
# 視覺卡：設定檔裡的「## 繪圖提示」一節
# ---------------------------------------------------------------------------
CARD_HEAD_RX = r"## " + sections.head_rx("common", "illust_prompt")
# 視覺卡的列點欄位：(鍵, 繁中, English, 日本語)
CARD_FIELDS = (("tags", "標籤", "Tags", "タグ"), ("description", "描述", "Description", "説明"),
               ("position", "預設位置", "Default position", "既定の位置"))


def read_card(text):
    m = re.search(r"(?msi)^" + CARD_HEAD_RX + r"[^\n]*\n(.*?)(?=^## |\Z)", text or "")
    if not m:
        return None
    sec = re.sub(r"<!--.*?-->", "", m.group(1), flags=re.S)
    card = {"tags": "", "description": "", "position": ""}
    for line in sec.split("\n"):
        s = line.strip().lstrip("-").strip()
        for key, *labs in CARD_FIELDS:
            mm = re.match(r"^(?:%s)\s*[:：]\s*(.*)$" % "|".join(map(re.escape, labs)), s, re.I)
            if mm:
                card[key] = mm.group(1).strip()
    return card if (card["tags"] or card["description"]) else None


def write_card(text, card):
    lang = sections.write_lang(prompts.cur_lang())
    i = {"zh-TW": 1, "en": 2, "ja": 3}[lang]
    sep = ": " if lang == "en" else "："
    lines = ["## " + sections.label("common", "illust_prompt", lang),
             prompts.cur()["il_card_comment"],
             "- %s%s%s" % (CARD_FIELDS[0][i], sep, normalize_tags(card.get("tags", ""))),
             "- %s%s%s" % (CARD_FIELDS[1][i], sep, (card.get("description") or "").strip())]
    sec = "\n".join(lines) + "\n"
    pat = re.compile(r"(?msi)^" + CARD_HEAD_RX + r"[^\n]*\n.*?(?=^## |\Z)")
    if pat.search(text):
        return pat.sub(sec + "\n", text, count=1).rstrip() + "\n"
    return text.rstrip() + "\n\n" + sec


def _card_parts_from_vcard(vc, chapter_no=None, stage_id=None, outfit=None):
    """從結構化視覺卡拆出：性別標籤、永駐外觀（含跨卷階段差異）、對應服裝。"""
    raw = vc.get("card") if isinstance(vc, dict) and isinstance(vc.get("card"), dict) else vc
    c = visual_card.normalize_card(raw, fill_vn_defaults=False)
    secs, eff_outfit, stage = visual_card.effective_parts(c, chapter_no=chapter_no, outfit=outfit, stage_id=stage_id)
    head_joined = " ".join(secs.get("head") or []).lower()
    gender = ""
    if re.search(r"\b(?:woman|female|girl|lady)\b", head_joined):
        gender = "1girl"
    elif re.search(r"\b(?:man|male|boy|gentleman)\b", head_joined):
        gender = "1boy"
    body_parts = []
    for k in ("head", "body", "upper", "lower", "accessory"):
        body_parts.extend(secs.get(k) or [])
    ov = c["outfits"].get(eff_outfit) or c["outfits"].get("default") or {}
    outfit_parts = []
    for pk in visual_card.OUTFIT_PARTS:
        outfit_parts.extend(ov.get(pk) or [])
    return {
        "gender": gender,
        "body_tags": normalize_tags(", ".join(p for p in body_parts if p)),
        "outfit_tags": normalize_tags(", ".join(p for p in outfit_parts if p)),
        "stage_id": stage["id"] if stage else "",
        "stage_label": stage["label"] if stage else "",
    }


def _strip_clothing_tags(tags):
    """沒有結構化視覺卡時，盡力從舊版標籤裡過濾掉常見服裝詞（供 custom／nude 模式用）。"""
    out = []
    for t in normalize_tags(tags).split(", "):
        if not t:
            continue
        if visual_card._CLOTHING_RE.search(t):
            continue
        out.append(t)
    return ", ".join(out)


_ENT_CACHE = {}          # 書資料夾 → (檔案簽章, 結果)；設定檔或視覺卡一改，簽章就不同


def _entity_signature(book_dir):
    """角色／勢力／世界觀與視覺卡資料夾裡每個 .md 的（名稱、修改時間、大小）。只 stat，不讀內容。"""
    sig = []
    dirs = [(rel, project.safe_path(book_dir, rel)) for rel, _ in ENTITY_DIRS]
    dirs.append((layout.VISUAL_CARDS, layout.path(book_dir, layout.VISUAL_CARDS)))
    for rel, d in dirs:
        try:
            with os.scandir(d) as it:
                for e in it:
                    if e.name.endswith(".md") and e.is_file():
                        st = e.stat()
                        sig.append((rel, e.name, st.st_mtime_ns, st.st_size))
        except (FileNotFoundError, NotADirectoryError):
            continue
    sig.sort()
    return tuple(sig)


def entity_cards(book_dir):
    """所有角色、勢力、世界觀項目的名稱、別名與視覺卡。

    角色、地點一多時很慢（每個檔案都要讀、每個角色都要找視覺卡），所以：
    視覺卡只讀一次建索引；整個結果依檔案簽章快取，檔案沒變就直接回傳上次的結果（複本）。"""
    key = os.path.abspath(book_dir)
    sig = _entity_signature(book_dir)
    hit = _ENT_CACHE.get(key)
    if hit and hit[0] == sig:
        return copy.deepcopy(hit[1])
    by_source = {}
    by_name = {}
    vcards = None
    out = []
    for rel_dir, sub in ENTITY_DIRS:
        for e in project.list_entries(book_dir, rel_dir):
            text = project.read_text(os.path.join(book_dir, e["file"]))
            card = read_card(text)
            if sub == "角色":
                if vcards is None:                # 和 visual_card.find_by_source 同樣的比對：先比 source，再退回比 name
                    vcards = visual_card.list_cards(book_dir)
                    for item in vcards:
                        src = (item["card"].get("source") or "").replace("\\", "/")
                        if src:
                            by_source.setdefault(src, item)
                        nm = (item["card"].get("name") or "").strip()
                        if nm:
                            by_name.setdefault(nm, item)
                vc = by_source.get((e["file"] or "").replace("\\", "/")) or by_name.get((e["name"] or "").strip())
                if vc:
                    parts = _card_parts_from_vcard(vc)
                    if not card:
                        card = visual_card.to_legacy_card(vc)
                    else:
                        card = dict(card)
                    card["body_tags"] = parts["body_tags"]
                    card["outfit_tags"] = parts["outfit_tags"]
                    card["gender"] = parts["gender"]
                    card["structured"] = True
                    card["stages"] = [
                        {"id": s["id"], "label": s["label"], "from_chapter": s["from_chapter"]}
                        for s in ((vc.get("card") or {}).get("stages") or [])
                    ]
                    card["outfits"] = [
                        {"id": oid, "notes": str((ov or {}).get("notes") or "").strip()}
                        for oid, ov in ((vc.get("card") or {}).get("outfits") or {}).items()
                    ]
            out.append({"kind": sub, "name": e["name"], "file": e["file"],
                        "aliases": [str(a) for a in (e.get("aliases") or [])],
                        "card": card, "appearance": _appearance(text)})
    _ENT_CACHE[key] = (sig, out)
    return copy.deepcopy(out)


def _appearance(text):
    """設定檔裡描述外觀的段落（給 AI 產生視覺卡用）。"""
    body = project.split_frontmatter(text)[1]
    parts = []
    for m in re.finditer(r"(?ms)^##+\s*([^\n]*)\n(.*?)(?=^## |\Z)", body):
        if re.search(r"外貌|外觀|長相|形象|樣貌|外表|服裝|特徵|描述|一句話|簡介|概述"
                     r"|(?i:looks|appearance|description|one line)|外見|ひとこと", m.group(1)):
            t = re.sub(r"<!--.*?-->", "", m.group(2), flags=re.S).strip()
            if t:
                parts.append("【%s】%s" % (m.group(1).strip(), t))
    return "\n".join(parts)[:1500]


def mentioned(book_dir, text):
    """片段裡提到的角色、地點（依第一次出現的位置排序）。"""
    found = []
    for e in entity_cards(book_dir):
        pos = [text.find(n) for n in [e["name"]] + e["aliases"] if n and len(n) >= 2 and n in text]
        if pos:
            found.append((min(pos), e))
    found.sort(key=lambda x: x[0])
    return [e for _, e in found]


# ---------------------------------------------------------------------------
# 挑片段（本機打分）
# ---------------------------------------------------------------------------
ACTION = list("揮砍刺劈斬躍跳衝撲抓推拉踢擋拔射閃翻摔撞奔跑扯甩握舉扔丟砸擲踹按壓拽搶追逃攔撕咬抱扶接拋踏蹬滾爬撐揪掐扣抽捅戳攥拎")
ACTION += ["轉身", "抬手", "伸手", "站起", "跪下", "倒下", "跌", "撲倒", "擋住", "拔出", "推開", "衝進", "跳下", "翻身", "揮手"]
VISUAL = ["紅", "白", "黑", "青", "金", "銀", "紫", "綠", "藍", "黃", "光", "火", "燈", "燭", "月", "日", "雨", "雪", "霧", "血", "煙", "風",
          "雲", "影", "夜", "晨", "黃昏", "窗", "門", "簾", "花", "樹", "水", "河", "橋", "街", "屋簷", "衣", "袖", "髮", "劍", "刀",
          "玉", "紙", "燈籠", "火光", "陽光", "月光", "雨水", "雪花"]
INNER = ["想", "覺得", "心裡", "明白", "知道", "記得", "以為", "彷彿", "似乎", "也許", "或許", "思索", "回憶"]


def _paras(text):
    body = project.split_frontmatter(text)[1]
    body = re.sub(r"(?m)^\s*#.*$", "", body)
    return [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip() and not re.fullmatch(r"[-*_＊\s]{3,}", p.strip())]


_MAIN_ROLE_RE = re.compile(r"(主角|男主|女主|主人公|核心角色|protagonist|main\s*character|lead)", re.I)
_SUPPORT_ROLE_RE = re.compile(r"(主要配角|要角|重要配角|配角|反派|搭檔|supporting|secondary|antagonist)", re.I)


def pick_character_specs(book_dir):
    """掃描本書角色設定檔與視覺卡，回傳供挑段落加權用的清單：[{name, tokens, weight}]。"""
    if not book_dir or not os.path.isdir(book_dir):
        return []
    vc_names = set()
    try:
        for item in visual_card.list_cards(book_dir):
            nm = str(item.get("name") or "").strip()
            if nm:
                vc_names.add(nm)
    except Exception:
        pass
    out = []
    cdir = os.path.join(book_dir, *layout.CHARACTERS.split("/"))
    if not os.path.isdir(cdir):
        return []
    for fn in sorted(os.listdir(cdir)):
        if not fn.endswith(".md") or fn.startswith("_"):
            continue
        p = os.path.join(cdir, fn)
        try:
            text = project.read_text(p)
            fm, body = project.split_frontmatter(text)
        except Exception:
            continue
        stem = os.path.splitext(fn)[0]
        name = str(fm.get("name") or fm.get("名稱") or stem).strip() or stem
        aliases_raw = fm.get("aliases") or fm.get("別名") or fm.get("稱呼") or []
        if isinstance(aliases_raw, str):
            aliases = [x.strip() for x in re.split(r"[,，、/]", aliases_raw) if x.strip()]
        elif isinstance(aliases_raw, list):
            aliases = [str(x).strip() for x in aliases_raw if str(x).strip()]
        else:
            aliases = []
        tokens = []
        for tok in [name, stem] + aliases:
            if len(tok) >= 2 and tok not in tokens:
                tokens.append(tok)
        if not tokens:
            continue
        role_txt = " ".join(str(fm.get(k) or "") for k in ("role", "importance", "tier", "定位", "角色定位", "身分"))
        weight = 1.0
        if _MAIN_ROLE_RE.search(role_txt):
            weight += 1.5
        elif _SUPPORT_ROLE_RE.search(role_txt):
            weight += 0.8
        if name in vc_names or stem in vc_names or CARD_HEAD in body:
            weight += 0.5
        out.append({"name": name, "tokens": tokens, "weight": weight})
    return out


def pick_passages(text, mode="highlight", hints="", top=3, window=(120, 420), char_specs=None):
    """把段落組成 120～420 字的片段打分，回傳前 top 名。mode：highlight（精華）、action（動作）、character（角色出場）。"""
    paras = _paras(text)
    cands = []
    for i in range(len(paras)):
        buf, n = [], 0
        for j in range(i, len(paras)):
            buf.append(paras[j])
            n += len(paras[j])
            if n >= window[0]:
                break
        if n < 40:
            continue
        seg = "\n\n".join(buf)
        if len(seg) > window[1] * 1.5:
            seg = seg[:int(window[1] * 1.5)]
        cands.append((i, i + len(buf) - 1, seg))
    hint_grams = set()
    for h in re.findall(r"[一-鿿]{2,}", hints or ""):
        hint_grams |= {h[k:k + 2] for k in range(len(h) - 1)}
    scored = []
    for a, b, seg in cands:
        chars = max(1, len(re.findall(r"[一-鿿]", seg)))
        act = sum(seg.count(w) for w in ACTION)
        vis = sum(seg.count(w) for w in VISUAL)
        inner = sum(seg.count(w) for w in INNER)
        dlg = sum(len(x) for x in re.findall(r"「([^」]*)」", seg)) / chars
        sents = [s for s in re.split(r"[。！？…]+", seg) if s.strip()]
        short = sum(1 for s in sents if len(s) <= 10) / max(1, len(sents))
        excl = seg.count("！")
        hint = sum(1 for g in hint_grams if g in seg) if hint_grams else 0
        matched = []
        for cs in (char_specs or []):
            if any(tok in seg for tok in cs.get("tokens") or []):
                matched.append((cs["name"], float(cs.get("weight") or 1.0)))
        char_weight = sum(w for _, w in matched)
        char_names = [nm for nm, _ in matched]
        k = 100.0 / chars
        if mode == "character":
            inter_bonus = 6.0 if len(matched) >= 2 else 0.0
            empty_pen = -20.0 if not matched else 0.0
            score = (char_weight * 5.0 + inter_bonus + empty_pen
                     + vis * k * 1.6 + act * k * 1.2 + hint * 0.8 + short * 1.0 - dlg * 3 - inner * k * 1.2)
        elif mode == "action":
            score = act * k * 3 + short * 4 + excl * 0.8 + vis * k * 1 - dlg * 6 - inner * k * 2 + hint * 0.6
        else:
            score = vis * k * 2.2 + act * k * 1.5 + hint * 1.2 + short * 1.5 - dlg * 4 - inner * k * 1.5
        reasons = []
        if char_names:
            reasons.append("出場：" + "、".join(char_names[:4]))
        if act:
            reasons.append("動作詞 %d" % act)
        if vis:
            reasons.append("畫面詞 %d" % vis)
        if hint:
            reasons.append("對上章綱 %d" % hint)
        if dlg > 0.4:
            reasons.append("對白多")
        scored.append({"start": a, "end": b, "text": seg, "score": round(score, 2),
                       "reasons": "、".join(reasons), "characters": char_names})
    scored.sort(key=lambda x: -x["score"])
    out = []
    for s in scored:
        if any(not (s["end"] < o["start"] or s["start"] > o["end"]) for o in out):
            continue
        out.append(s)
        if len(out) >= top:
            break
    return out


# ---------------------------------------------------------------------------
# Danbooru 標籤：正規化、驗證、中文查表（用 tagcomplete 附的 csv）
# ---------------------------------------------------------------------------
_TAGS = {"path": None, "mtime": None, "tags": {}, "alias": {}, "sorted": []}
_ZH = {"path": None, "mtime": None, "pairs": [], "en2zh": {}}
COUNT_TAGS = re.compile(r"^(\d+|6\+)(girls?|boys?|others?)$|^(solo|multiple girls|multiple boys)$")


def normalize_tag(t):
    t = t.strip().strip(",").strip()
    if not t:
        return ""
    if re.match(r"^score_\d", t):          # score 標籤保留底線
        return t
    if t.startswith("@") or t.startswith("("):
        return t.replace("_", " ") if not t.startswith("(") else t
    return re.sub(r"\s+", " ", t.replace("_", " "))


def normalize_tags(s):
    seen, out = set(), []
    for t in re.split(r"[,，、\n]+", s or ""):
        n = normalize_tag(t)
        if n and n.lower() not in seen:
            seen.add(n.lower())
            out.append(n)
    return ", ".join(out)


def _load_tags(path):
    if not path or not os.path.isfile(path):
        return None
    mt = os.path.getmtime(path)
    if _TAGS["path"] == path and _TAGS["mtime"] == mt:
        return _TAGS
    tags, alias = {}, {}
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            parts = line.rstrip("\n").split(",", 3)
            if len(parts) < 3:
                continue
            name = parts[0].replace("_", " ")
            try:
                cnt = int(parts[2])
            except ValueError:
                cnt = 0
            tags[name] = (parts[1], cnt)
            if len(parts) > 3:
                for a in parts[3].strip('"').split(","):
                    a = a.strip().replace("_", " ")
                    if a and not a.startswith("/"):
                        alias.setdefault(a, name)
    sorted_tags = sorted(tags.items(), key=lambda x: -x[1][1])
    _TAGS.update(path=path, mtime=mt, tags=tags, alias=alias, sorted=sorted_tags)
    return _TAGS


def check_tags(s, path):
    """回傳 (改正後的標籤字串, [說明])。不存在的標籤保留但提醒；別名換成正式名稱。"""
    db = _load_tags(path)
    tags = [t for t in normalize_tags(s).split(", ") if t]
    if not db:
        return ", ".join(tags), []
    out, notes = [], []
    for t in tags:
        low = t.lower()
        if low.startswith(("@", "score_", "(")) or low in ("safe", "sensitive", "nsfw", "explicit", "newest", "recent", "mid", "early", "old") \
                or re.match(r"^year \d{4}$", low) or low in ("masterpiece", "best quality", "good quality", "normal quality"):
            out.append(t)
            continue
        if low in db["tags"]:
            out.append(t)
        elif low in db["alias"]:
            out.append(db["alias"][low])
            notes.append("「%s」→「%s」" % (t, db["alias"][low]))
        else:
            out.append(t)
            notes.append("「%s」不是 Danbooru 標籤（Anima 也能讀自然語言，留著無妨）" % t)
    return ", ".join(out), notes


def _load_zh(path):
    if not path or not os.path.isfile(path):
        return None
    mt = os.path.getmtime(path)
    if _ZH["path"] == path and _ZH["mtime"] == mt:
        return _ZH
    pairs, en2zh = [], {}
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            parts = line.rstrip("\n").split(",", 2)
            if len(parts) < 3:
                continue
            tag = parts[0].replace("_", " ").strip()
            cat = parts[1].strip()
            for zh in parts[2].split("|"):
                zh = zh.strip()
                if not zh or not re.search(r"[一-鿿]", zh):
                    continue
                if tag and tag not in en2zh:
                    en2zh[tag] = zh
                if cat in ("0",) and len(zh) >= 2:
                    pairs.append((zh, tag))
    pairs.sort(key=lambda x: -len(x[0]))
    _ZH.update(path=path, mtime=mt, pairs=pairs, en2zh=en2zh)
    return _ZH


def zh_lookup(text, zh_path, tag_path=None, limit=40):
    """在中文文字裡找出對照表有的詞，轉成標籤（長詞優先，不重疊）。回傳 [{zh, tag, count}]。"""
    db = _load_zh(zh_path)
    if not db:
        return []
    pop = _load_tags(tag_path) if tag_path else None
    used = [False] * len(text)
    hits = {}
    for zh, tag in db["pairs"]:
        start = 0
        while True:
            i = text.find(zh, start)
            if i < 0:
                break
            if not any(used[i:i + len(zh)]):
                for k in range(i, i + len(zh)):
                    used[k] = True
                h = hits.setdefault(tag, {"zh": zh, "tag": tag, "count": 0})
                h["count"] += 1
            start = i + 1
    out = list(hits.values())
    # 對照表裡有些短詞對得很鬆（例如兩個字對到四個英文字的標籤），過濾掉
    out = [h for h in out if not (len(h["zh"]) <= 2 and len(h["tag"].split()) >= 3)]
    if pop:
        for h in out:
            h["popularity"] = pop["tags"].get(h["tag"], ("0", 0))[1]
        out = [h for h in out if h["popularity"] >= 50]
        out.sort(key=lambda h: (-h["count"], -h.get("popularity", 0)))
    else:
        out.sort(key=lambda h: -h["count"])
    return out[:limit]


def tag_dict_paths(cfg):
    """設定的路徑，沒填就從 Forge 資料夾找 tagcomplete／tagcomplete-neo 附的檔案。"""
    t, z = str(cfg.get("tag_csv") or "").strip(), str(cfg.get("tag_zh_csv") or "").strip()
    fd = str(cfg.get("forge_dir") or "").strip()
    bases = []
    if fd:
        for ext in ("sd-webui-tagcomplete-neo", "a1111-sd-webui-tagcomplete"):
            cand = os.path.join(fd, "extensions", ext, "tags")
            if os.path.isdir(cand):
                bases.append(cand)
    if not t:
        for base in bases:
            for n in ("danbooru.csv", "danbooru_e621_merged.csv"):
                if os.path.isfile(os.path.join(base, n)):
                    t = os.path.join(base, n)
                    break
            if t:
                break
    if not z:
        for base in bases:
            for n in ("danbooru-0-zh.csv", "zh_cn.csv", "danbooru-zh.csv", "danbooru_zh.csv", "danbooru_zh_tw.csv"):
                if os.path.isfile(os.path.join(base, n)):
                    z = os.path.join(base, n)
                    break
            if z:
                break
    return t if os.path.isfile(t) else "", z if os.path.isfile(z) else ""


def suggest_tags(q, tag_path, zh_path=None, limit=15, mode="all"):
    """即時標籤補全（類 tagcomplete）：支援英文前綴／子字串、別名、中文反查、畫師 @ 優先。"""
    q_raw = str(q or "").strip()
    if not q_raw:
        return {"items": [], "has_dict": bool(tag_path or zh_path)}
    limit = max(1, min(40, int(limit or 15)))
    artist_only = (mode == "artist") or q_raw.startswith("@")
    q_clean = q_raw.lstrip("@").strip().replace("_", " ").lower()
    if not q_clean:
        return {"items": [], "has_dict": bool(tag_path or zh_path)}

    db = _load_tags(tag_path) if tag_path else None
    zdb = _load_zh(zh_path) if zh_path else None
    en2zh = zdb["en2zh"] if zdb else {}
    has_dict = bool(db or zdb)
    if not has_dict:
        return {"items": [], "has_dict": False}

    seen = set()
    items = []

    # 1. 中文查詢：從中文對照表找符合的項目
    if re.search(r"[一-鿿]", q_clean) and zdb:
        prefix_zh, sub_zh = [], []
        for zh, tag in zdb["pairs"]:
            if tag in seen:
                continue
            if zh.startswith(q_clean):
                prefix_zh.append((zh, tag))
            elif q_clean in zh:
                sub_zh.append((zh, tag))
        cand = prefix_zh + sub_zh
        scored = []
        for zh, tag in cand:
            if tag in seen:
                continue
            seen.add(tag)
            cat, cnt = db["tags"].get(tag, ("0", 0)) if db else ("0", 0)
            if artist_only and cat != "1":
                continue
            exact = 1 if zh == q_clean else (0 if zh.startswith(q_clean) else -1)
            scored.append((exact, cnt, tag, cat, zh))
        scored.sort(key=lambda x: (-x[0], -x[1]))
        for _, cnt, tag, cat, zh in scored[:limit]:
            items.append({
                "tag": tag,
                "insert": ("@" + tag) if (artist_only or cat == "1") else tag,
                "cat": cat,
                "count": cnt,
                "zh": zh,
            })
        return {"items": items, "has_dict": True}

    # 2. 英文查詢：依熱門度掃描前綴命中 → 子字串命中 → 別名命中
    if db:
        prefix_hits, sub_hits = [], []
        for name, (cat, cnt) in db["sorted"]:
            if artist_only and cat != "1":
                continue
            low = name.lower()
            if low.startswith(q_clean):
                prefix_hits.append((name, cat, cnt))
                if len(prefix_hits) >= limit:
                    break
            elif q_clean in low and len(sub_hits) < limit:
                sub_hits.append((name, cat, cnt))
        for name, cat, cnt in (prefix_hits + sub_hits):
            if name in seen:
                continue
            seen.add(name)
            items.append({
                "tag": name,
                "insert": ("@" + name) if (artist_only or (mode == "artist" and cat == "1")) else name,
                "cat": cat,
                "count": cnt,
                "zh": en2zh.get(name, ""),
            })
            if len(items) >= limit:
                break
        # 不足時補別名命中
        if len(items) < limit:
            alias_hits = []
            for al, canon in db["alias"].items():
                if canon in seen:
                    continue
                if q_clean in al.lower():
                    cat, cnt = db["tags"].get(canon, ("0", 0))
                    if artist_only and cat != "1":
                        continue
                    alias_hits.append((al.lower().startswith(q_clean), cnt, al, canon, cat))
            alias_hits.sort(key=lambda x: (-int(x[0]), -x[1]))
            for _, cnt, al, canon, cat in alias_hits:
                if canon in seen:
                    continue
                seen.add(canon)
                items.append({
                    "tag": canon,
                    "insert": ("@" + canon) if (artist_only or (mode == "artist" and cat == "1")) else canon,
                    "cat": cat,
                    "count": cnt,
                    "alias": al,
                    "zh": en2zh.get(canon, ""),
                })
                if len(items) >= limit:
                    break
    return {"items": items, "has_dict": True}


# ---------------------------------------------------------------------------
# StyleSelectorXL 樣式表（.xlsx／.json），規則和 Forge 擴充一致
# ---------------------------------------------------------------------------
_SHEET = {"path": None, "mtime": None, "styles": []}
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def _read_xlsx(path):
    """只用標準函式庫讀第一個工作表（樣式表格式單純，不需要 openpyxl）。"""
    with zipfile.ZipFile(path) as z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.findall("m:si", NS):
                shared.append("".join(t.text or "" for t in si.iter("{%s}t" % NS["m"])))
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        first = wb.find("m:sheets/m:sheet", NS)
        rid = first.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
        target = next(r.get("Target") for r in rels if r.get("Id") == rid)
        sheet_path = "xl/" + target.lstrip("/").replace("xl/", "", 1) if not target.startswith("/xl/") else target.lstrip("/")
        root = ET.fromstring(z.read(sheet_path))
        rows = []
        for row in root.iter("{%s}row" % NS["m"]):
            cells = {}
            for c in row.findall("m:c", NS):
                ref = c.get("r") or ""
                col = 0
                for ch in re.match(r"[A-Z]+", ref).group(0):
                    col = col * 26 + (ord(ch) - 64)
                t = c.get("t")
                v = c.find("m:v", NS)
                if t == "s" and v is not None:
                    val = shared[int(v.text)]
                elif t == "inlineStr":
                    val = "".join(x.text or "" for x in c.iter("{%s}t" % NS["m"]))
                else:
                    val = v.text if v is not None else ""
                cells[col - 1] = val or ""
            if cells:
                rows.append([cells.get(i, "") for i in range(max(cells) + 1)])
    if not rows:
        return []
    head = [str(h).strip() for h in rows[0]]
    out = []
    for r in rows[1:]:
        item = {head[i]: r[i] for i in range(min(len(head), len(r))) if head[i]}
        out.append(item)
    return out


def _read_csv_or_txt_sheet(path):
    """相容 WebUI styles.csv（name,prompt,negative_prompt）與純文字畫風清單（每行一項）。"""
    out = []
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        first = f.readline().strip()
        f.seek(0)
        norm_head = first.replace(" ", "").lower()
        if norm_head.startswith("name,prompt") or ("name" in norm_head and "prompt" in norm_head and "," in norm_head):
            for row in csv.DictReader(f):
                name = str(row.get("name") or "").strip()
                if not name:
                    continue
                out.append({
                    "name": name,
                    "prompt": str(row.get("prompt") or "").strip(),
                    "natural_prompt": str(row.get("natural_prompt") or row.get("naturl_prompt") or "").strip(),
                    "negative_prompt": str(row.get("negative_prompt") or "").strip(),
                    "category": str(row.get("category") or "CSV 樣式表").strip(),
                    "namezh": str(row.get("namezh") or row.get("zh") or "").strip(),
                    "nameen": str(row.get("nameen") or row.get("en") or "").strip(),
                })
        else:
            for line in f:
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                out.append({
                    "name": s,
                    "prompt": s,
                    "natural_prompt": s,
                    "negative_prompt": "",
                    "category": "自訂清單",
                    "namezh": "",
                    "nameen": s,
                })
    return out


def load_sheet(path):
    if not path:
        return []
    if not os.path.isfile(path):
        raise IllustError("找不到樣式表：%s" % path)
    mt = os.path.getmtime(path)
    if _SHEET["path"] == path and _SHEET["mtime"] == mt:
        return _SHEET["styles"]
    if path.lower().endswith(".xlsx"):
        raw = _read_xlsx(path)
    elif path.lower().endswith((".csv", ".txt")):
        raw = _read_csv_or_txt_sheet(path)
    else:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    styles, seen = [], set()
    for it in raw:
        name = str(it.get("name") or "").strip()
        if not name or name in seen:     # 同名只取第一筆（和擴充一樣）
            continue
        seen.add(name)
        cats = [c.strip() for c in re.split(r"[,;，；]", str(it.get("category") or "")) if c.strip()]
        styles.append({"name": name, "prompt": str(it.get("prompt") or ""),
                       "natural": str(it.get("naturl_prompt") or it.get("natural_prompt") or ""),
                       "negative": str(it.get("negative_prompt") or ""),
                       "categories": cats, "zh": str(it.get("namezh") or ""), "en": str(it.get("nameen") or "")})
    _SHEET.update(path=path, mtime=mt, styles=styles)
    return styles


def _is_nsfw(st):
    return any(c.lower().startswith("nsfw") for c in st["categories"])


def sheet_index(path, show_nsfw=False):
    """給介面用：分類樹與每個樣式的簡短資訊。內建的「基本畫風」排在最前面（沒有樣式表也有）。"""
    try:
        styles = load_sheet(path)
    except IllustError:
        styles = []
    out, cats = [], {}
    for st in base_styles.styles():
        out.append({"name": st["name"], "zh": st["zh"], "en": st["en"], "categories": st["categories"],
                    "prompt": st["prompt"].replace("\\", ""), "natural": st.get("natural", ""),
                    "base": bool(st.get("base")), "pack": bool(st.get("pack")), "group": st["group"],
                    "multi": st["multi"], "note": st["note"]})
        for c in st["categories"]:
            cats[c] = cats.get(c, 0) + 1
    for st in styles:
        if not show_nsfw and _is_nsfw(st):
            continue
        out.append({"name": st["name"], "zh": st["zh"], "en": st["en"], "categories": st["categories"],
                    "prompt": st["prompt"][:160], "natural": st["natural"][:160]})
        for c in st["categories"]:
            cats[c] = cats.get(c, 0) + 1
    return {"styles": out, "categories": sorted(cats.items(), key=lambda x: x[0]), "total": len(styles)}


def resolve_dynamic(text, rng):
    """{A|B|C} 隨機選一個（可以巢狀）。"""
    pat = re.compile(r"\{([^{}]*\|[^{}]*)\}")
    for _ in range(20):
        m = pat.search(text)
        if not m:
            break
        text = text[:m.start()] + rng.choice(m.group(1).split("|")) + text[m.end():]
    return text


def apply_styles(core, natural_core, names, path, source="prompt", seed=0):
    """回傳 (正向, 負向片段, 實際用到的名稱)。規則同 StyleSelectorXL：{prompt} 換成原本的提示詞。"""
    if not names:
        return core, "", []
    by = {s["name"]: s for s in load_sheet(path)}
    rng = random.Random(seed)
    pos, negs, nats, used = core, [], [], []
    for n in names:
        st = by.get(n)
        if not st:
            continue
        used.append(n)
        if source in ("prompt", "both") or not st["natural"]:
            tpl = st["prompt"]
            if "{prompt}" in tpl:
                pos = tpl.replace("{prompt}", pos)
            elif tpl.strip():
                pos = (pos + ", " + tpl) if pos else tpl
        if source in ("naturl_prompt", "both") and st["natural"]:
            nats.append(st["natural"].replace("{prompt}", ""))
        if st["negative"].strip(" ,"):
            negs.append(st["negative"].strip(" ,"))
    pos = resolve_dynamic(pos, rng)
    nat = resolve_dynamic(" ".join(nats), rng)
    pos = re.sub(r"\s*,\s*(,\s*)+", ", ", pos).strip(" ,")
    pos = re.sub(r"\.\s*,\s*", ". ", pos)
    if nat.strip():
        pos = pos + ("\n" if pos else "") + re.sub(r"\s+", " ", nat).strip()
    return pos, resolve_dynamic(", ".join(negs), rng), used


# ---------------------------------------------------------------------------
# 組裝 Anima 提示詞
# ---------------------------------------------------------------------------
def _count_tags(chars):
    """依角色視覺卡裡的 1girl／1boy（或結構化卡性別）算人數標籤。"""
    g = b = 0
    for c in chars:
        tl = [x.lower() for x in normalize_tags(c.get("tags", "")).split(", ")]
        gen = str(c.get("gender") or "").lower()
        if gen == "1girl" or any(re.match(r"^\d*girls?$", x) for x in tl):
            g += 1
        elif gen == "1boy" or any(re.match(r"^\d*boys?$", x) for x in tl):
            b += 1
        else:
            bt = str(c.get("body_tags") or "").lower()
            if re.search(r"\b(?:woman|female|girl|lady)\b", bt):
                g += 1
            elif re.search(r"\b(?:man|male|boy|gentleman)\b", bt):
                b += 1
    parts = []
    if g:
        parts.append("1girl" if g == 1 else "%dgirls" % g)
    if b:
        parts.append("1boy" if b == 1 else "%dboys" % b)
    if len(chars) == 1 and parts:
        parts.append("solo")
    return parts


def _strip_count(tags):
    return ", ".join(t for t in normalize_tags(tags).split(", ") if t and not COUNT_TAGS.match(t.lower()))


# 沒有角色的畫面（艦艇、建築、物件展示圖）：補 no humans、拿掉人物取景標籤，負面提示詞擋人物
NO_HUMANS = "no humans"
PERSON_FRAMING = re.compile(r"^(full body|upper body|lower body|cowboy shot|portrait|looking at viewer|standing|sitting|solo focus)$", re.I)
PERSON_WORDS = re.compile(r"\b(man|men|woman|women|girls?|boys?|people|person|persons|soldiers?|crew|crewmen|figures?|pilots?|officers?|crowd|"
                          r"captain|sailors?|operators?|characters?)\b", re.I)
NO_HUMANS_NEG = "1girl, 1boy, 1other, humans, person, crowd"


def sanitize_card(card, kind):
    """非角色的視覺卡：刪掉人數標籤（1girl、1other、solo……），第一個標籤固定是 no humans。"""
    card = dict(card or {})
    if kind in ("角色", "characters"):
        return card
    tags = [t for t in normalize_tags(card.get("tags", "")).split(", ") if t and not COUNT_TAGS.match(t.lower())
            and t.lower() != NO_HUMANS]
    card["tags"] = ", ".join([NO_HUMANS] + tags)
    return card


def _wants_people(*texts):
    """場景標籤或描述句裡是不是本來就要有人（路人、船員之類）。"""
    for t in texts:
        if not t:
            continue
        if any(COUNT_TAGS.match(x.lower()) for x in normalize_tags(t).split(", ") if x):
            return True
        if PERSON_WORDS.search(t):
            return True
    return False


def _sentence(s):
    s = (s or "").strip()
    return s if not s or s[-1] in ".!?。" else s + "."


# 圖中文字（目前只給 ComfyUI 的 MOSS-Image：寫成描述句，照官方 Prompt Enhancer 的文字規則）
TEXT_KINDS = {"title": "title text", "sign": "text on a signboard", "bubble": "speech bubble",
              "caption": "caption text", "other": "text"}
TEXT_POS = {"tl": "in the top-left corner", "t": "across the top", "tr": "in the top-right corner",
            "l": "on the left side", "c": "in the center", "r": "on the right side",
            "bl": "in the bottom-left corner", "b": "across the bottom", "br": "in the bottom-right corner"}
TEXT_SIZE = {"l": "large", "m": "medium-sized", "s": "small"}
TEXT_FONT = {"": "", "brush": "brush calligraphy", "bold": "bold sans-serif", "serif": "elegant serif",
             "hand": "handwritten", "pixel": "pixel"}
TEXT_NEG = re.compile(r"^(text|english text|chinese text|japanese text|letters?|title|speech bubble|artist name|signature)$", re.I)
MAX_TEXTS = 6


def clean_texts(items):
    out = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        t = str(it.get("text") or "").strip().replace('"', "”")
        if not t:
            continue
        out.append({"text": t[:120], "kind": it.get("kind") if it.get("kind") in TEXT_KINDS else "title",
                    "pos": it.get("pos") if it.get("pos") in TEXT_POS else "t",
                    "size": it.get("size") if it.get("size") in TEXT_SIZE else "l",
                    "font": it.get("font") if it.get("font") in TEXT_FONT else "",
                    "color": re.sub(r"\s+", " ", str(it.get("color") or "")).strip()[:40],
                    "book": bool(it.get("book"))})
    return out[:MAX_TEXTS]


def text_layout_items(items):
    """MOSS 版面 JSON 用的 text items（每個獨立物件，含原文 text 欄位）。"""
    out = []
    for it in clean_texts(items):
        font = TEXT_FONT[it["font"]]
        look = " ".join(x for x in [it["color"], (font + " lettering") if font else ""] if x)
        size = TEXT_SIZE[it["size"]]
        if it["kind"] == "bubble":
            s = 'A %s speech bubble %s with the text "%s"' % (size, TEXT_POS[it["pos"]], it["text"])
        else:
            s = 'A %s %s "%s" %s' % (size, TEXT_KINDS[it["kind"]], it["text"], TEXT_POS[it["pos"]])
        if look:
            s += ", in %s" % look
        out.append({"label": "text", "caption": s + ".", "text": it["text"]})
    return out


def text_sentences(items):
    """回傳英文描述句。文字內容放雙引號、原文照放（中文保留中文）。"""
    lines = []
    for it in clean_texts(items):
        font = TEXT_FONT[it["font"]]
        look = " ".join(x for x in [it["color"], (font + " lettering") if font else ""] if x)
        size = TEXT_SIZE[it["size"]]
        if it["kind"] == "bubble":
            s = 'A %s speech bubble %s with the text "%s"' % (size, TEXT_POS[it["pos"]], it["text"])
        else:
            s = 'A %s %s "%s" %s' % (size, TEXT_KINDS[it["kind"]], it["text"], TEXT_POS[it["pos"]])
        lines.append(s + (", in " + look if look else "") + ", clearly legible.")
    if lines:
        lines.append("No other text appears in the image.")
    return " ".join(lines)


_NUDE_WORDS = re.compile(r"\b(nude|naked|topless|bottomless|completely nude|undressed)\b", re.I)
SAFETY_MODES = ("safe", "sensitive", "nsfw", "explicit")
OUTFIT_MODES = ("default", "custom", "nude")


def _char_tags_for_mode(c):
    """依角色的 outfit_mode（default / custom / nude）取出該送給 Anima 的外觀標籤（已去除 1girl/1boy）。
    回傳 (traits_str, outfit_str, is_structured)。"""
    mode = str(c.get("outfit_mode") or "default").strip().lower()
    if mode not in OUTFIT_MODES:
        mode = "default"
    body_tags = normalize_tags(c.get("body_tags") or "")
    outfit_tags = normalize_tags(c.get("outfit_tags") or "")
    if body_tags:
        traits = _strip_count(body_tags)
        outfit = outfit_tags if mode == "default" else ""
        return traits, outfit, True
    raw_tags = _strip_count(c.get("tags") or "")
    if mode == "default":
        return raw_tags, "", False
    return _strip_clothing_tags(raw_tags), "", False


def _is_redundant_desc(desc, traits, outfit):
    """判斷 description 是否只是 tags／結構化卡的重複拼接（避免在 Anima 裡重複貼兩遍）。"""
    d = re.sub(r"[^a-z0-9]+", " ", (desc or "").lower()).strip()
    if not d:
        return True
    ref = re.sub(r"[^a-z0-9]+", " ", (traits + " " + outfit).lower()).strip()
    if not ref:
        return False
    d_toks = set(d.split())
    r_toks = set(ref.split())
    if not d_toks:
        return True
    return len(d_toks - r_toks) <= max(2, int(len(d_toks) * 0.25))


_DEDUP_STOP = {"a", "an", "the", "is", "are", "was", "were", "in", "on", "at", "of", "to", "with", "and", "or", "by", "from", "wearing", "standing", "sitting"}


def _content_tokens(text):
    toks = re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).split()
    return {t for t in toks if len(t) > 1 and t not in _DEDUP_STOP}


def _dedup_tags_against(tag_str, ref_text):
    """從逗號分隔標籤中移除已被 ref_text 涵蓋的重複標籤，保留真正新增的資訊。"""
    if not tag_str:
        return ""
    ref_norm = " " + re.sub(r"[^a-z0-9]+", " ", (ref_text or "").lower()).strip() + " "
    ref_toks = _content_tokens(ref_text)
    out, seen = [], set()
    for raw in tag_str.split(","):
        t = raw.strip()
        if not t:
            continue
        low = t.lower()
        if low in seen:
            continue
        seen.add(low)
        norm = re.sub(r"[^a-z0-9]+", " ", low).strip()
        if norm and (" " + norm + " ") in ref_norm:
            continue
        t_toks = _content_tokens(t)
        if t_toks and len(t_toks) >= 2 and t_toks.issubset(ref_toks):
            continue
        out.append(t)
    return ", ".join(out)


def _dedup_sentences(text, ref_text):
    """去掉與既有外觀／場景高度重複的句子（避免角色視覺卡與 AI 英文描述寫兩遍同一件事）。"""
    s = (text or "").strip()
    if not s:
        return ""
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", s) if p.strip()]
    if not parts:
        return ""
    acc_toks = _content_tokens(ref_text)
    kept = []
    for p in parts:
        p_toks = _content_tokens(p)
        if not p_toks:
            continue
        novel = p_toks - acc_toks
        if acc_toks and len(novel) <= max(1, int(len(p_toks) * 0.2)):
            continue
        kept.append(p)
        acc_toks |= p_toks
    return " ".join(kept)


def _resolve_safety(spec, cfg):
    """單張圖分級覆寫：''＝跟隨全域設定、'none'＝不加分級標籤、其餘直接套用。"""
    raw = spec.get("safety")
    if raw is None or raw == "":
        return cfg.get("safety", "")
    if str(raw).strip().lower() == "none":
        return ""
    return str(raw).strip()


def assemble(spec, cfg, sheet_path=None):
    """spec：{format, quality, safety, artist, chars:[{name, tags, description, body_tags, outfit_tags, outfit_mode, position, action}],
    scene_tags, action_tags, composition, sentences, extra, negative_extra, styles:[], style_source, seed}
    回傳 {positive, negative, styles_used}。"""
    fmt = spec.get("format") or cfg.get("format") or "mixed"
    quality = spec.get("quality", cfg.get("quality", ""))
    safety = _resolve_safety(spec, cfg)
    artist = normalize_tags(spec.get("artist") or "")
    artist = ", ".join(a if a.startswith("@") else "@" + a for a in artist.split(", ") if a)
    chars = [c for c in spec.get("chars") or []
             if (c.get("tags") or c.get("body_tags") or c.get("description") or c.get("action"))]
    head = normalize_tags(", ".join(x for x in [quality, safety] if x))
    count = _count_tags(chars)
    places = spec.get("places") or []
    # 地點、物件不是角色：舊視覺卡裡誤寫的 1girl、1other 之類一律拿掉
    place_tags = [_strip_count(pl.get("tags", "")) for pl in places]
    no_humans = bool(not chars and places and not _wants_people(spec.get("action_tags", ""), spec.get("scene_tags", ""),
                                                                  spec.get("extra", ""), spec.get("sentences", "")))
    scene = normalize_tags(", ".join(x for x in ([NO_HUMANS] if no_humans else [])
                                     + [spec.get("action_tags", ""), spec.get("scene_tags", "")]
                                     + place_tags
                                     + [spec.get("composition", ""), spec.get("extra", "")] if x))
    if no_humans:
        scene = ", ".join(t for t in scene.split(", ") if t and not PERSON_FRAMING.match(t))
    place_desc = " ".join(_sentence(pl.get("description", "")) for pl in places if pl.get("description"))
    sentences = (spec.get("sentences") or "").strip()
    lines = []
    if fmt == "tags":
        tags = [head, ", ".join(count)]
        for c in chars:
            traits, outfit, _ = _char_tags_for_mode(c)
            mode = str(c.get("outfit_mode") or "default").strip().lower()
            act = normalize_tags(c.get("action", ""))
            nude_tag = "nude" if (mode == "nude" and not _NUDE_WORDS.search(act + " " + scene)) else ""
            tags += [traits, outfit, nude_tag, act]
        tags += [artist, scene]
        lines.append(normalize_tags(", ".join(t for t in tags if t)))
    else:
        first = normalize_tags(", ".join(x for x in [head, ", ".join(count) if fmt == "mixed" else "", artist] if x))
        if first:
            lines.append(first + ".")
        if len(chars) >= 2:
            lines.append("The image depicts %d distinct characters." % len(chars))
            pos_names = {"left": "On the left", "right": "On the right", "center": "In the center",
                         "back": "In the background"}
            auto = ["left", "right", "center", "back"]
            for i, c in enumerate(chars):
                p = (c.get("position") or "").lower() or auto[min(i, 3)]
                traits, outfit, is_struct = _char_tags_for_mode(c)
                mode = str(c.get("outfit_mode") or "default").strip().lower()
                act = normalize_tags(c.get("action", ""))
                seg_parts = []
                if traits:
                    seg_parts.append(traits)
                if outfit:
                    seg_parts.append("wearing " + outfit)
                elif mode == "nude" and not _NUDE_WORDS.search(act):
                    seg_parts.append("nude")
                if act:
                    seg_parts.append(act)
                seg = pos_names.get(p, "In the center") + ": " + ", ".join(seg_parts)
                desc = (c.get("description") or "").strip()
                if desc and not is_struct and mode == "default" and not _is_redundant_desc(desc, traits, outfit):
                    seg += ". " + _sentence(desc)
                else:
                    seg = _sentence(seg)
                lines.append(seg.strip())
        elif chars:
            c = chars[0]
            traits, outfit, is_struct = _char_tags_for_mode(c)
            mode = str(c.get("outfit_mode") or "default").strip().lower()
            act = normalize_tags(c.get("action", ""))
            nude_tag = "nude" if (mode == "nude" and not _NUDE_WORDS.search(act + " " + scene)) else ""
            if fmt == "mixed":
                t = normalize_tags(", ".join(x for x in [traits, outfit, nude_tag, act] if x))
                if t:
                    lines.append(t + ".")
            desc = (c.get("description") or "").strip()
            if desc and not is_struct and mode == "default" and not _is_redundant_desc(desc, traits, outfit):
                lines.append(_sentence(desc))
            elif fmt == "natural":
                t = ", ".join(x for x in [traits, ("wearing " + outfit) if outfit else "", nude_tag, act] if x)
                if t:
                    lines.append(_sentence(t))
        prior_text = "\n".join(lines)
        scene_clean = _dedup_tags_against(scene, prior_text) if scene else ""
        if fmt == "mixed" and scene_clean:
            lines.append(scene_clean + ".")
            prior_text += "\n" + scene_clean
        if sentences:
            sent_clean = _dedup_sentences(sentences, prior_text)
            if sent_clean:
                lines.append(sent_clean)
                prior_text += "\n" + sent_clean
        if place_desc and fmt != "tags":
            pdesc_clean = _dedup_sentences(place_desc, prior_text)
            if pdesc_clean:
                lines.append(pdesc_clean)
                prior_text += "\n" + pdesc_clean
        if fmt == "natural" and scene:
            rem_scene = _dedup_tags_against(scene, prior_text)
            if rem_scene:
                lines.append("Scene elements: " + rem_scene + ".")
    if no_humans and fmt != "tags":
        lines.append("No people or characters appear in the image.")
    texts = text_sentences(spec.get("texts")) if cfg.get("allow_text") else ""
    if texts:
        lines.append(texts)
    core = "\n".join(l for l in lines if l.strip())
    neg = normalize_tags(", ".join(x for x in [cfg.get("negative", ""), spec.get("negative_extra", ""),
                                               NO_HUMANS_NEG if no_humans else ""] if x))
    if texts:   # 負面提示詞裡和文字有關的詞會跟要放的字互相抵消
        neg = ", ".join(t for t in neg.split(", ") if t and not TEXT_NEG.match(t.strip("() ").split(":")[0]))
    if cfg.get("moss_layout") or spec.get("moss_layout"):
        return _assemble_moss_layout(spec, cfg, sheet_path, chars, places, scene, place_desc, sentences, no_humans, neg)
    base_names, pack_names, styles = base_styles.split_all(spec.get("styles") or [])
    if styles and sheet_path:
        core, sneg, used = apply_styles(core, "", styles, sheet_path, spec.get("style_source") or cfg.get("style_source", "prompt"),
                                        int(spec.get("seed") or 0) if str(spec.get("seed") or "").lstrip("-").isdigit() else 0)
        if sneg:
            neg = normalize_tags(neg + ", " + sneg)
    else:
        used = []
    # 離線畫風包（雙模型）：依目標格式套用 MOSS 自然語言（置頂＋筆觸）或 Anima 短標籤，並濾掉衝突詞
    if pack_names:
        if fmt == "natural":
            p_open, p_render, p_drops = base_styles.pack_moss_parts(pack_names)
            core = base_styles.drop_conflicts_text(core, p_drops)
            if p_open:
                s_open = _sentence(p_open[:1].upper() + p_open[1:])
                core = (s_open + "\n" + core) if core else s_open
            if p_render:
                s_render = _sentence(p_render[:1].upper() + p_render[1:])
                core = (core + "\n" + s_render) if core else s_render
        else:
            p_tags, p_drops = base_styles.pack_anima_tags(pack_names)
            core = base_styles.drop_conflicts_text(core, p_drops)
            if p_tags:
                core = (p_tags + ", " + core) if fmt == "tags" else ((p_tags + ".\n" + core) if core else p_tags + ".")
        used = pack_names + used
    # 基本畫風（短標籤）一律放在整段提示詞的最前面，力道最大
    front = base_styles.tags(base_names)
    if front:
        core = (front + ", " + core) if fmt == "tags" else ((front + ".\n" + core) if core else front + ".")
        used = base_names + used
    return {"positive": core, "negative": neg, "styles_used": used}


def _assemble_moss_layout(spec, cfg, sheet_path, chars, places, scene, place_desc, sentences, no_humans, neg):
    """純 Python 直接組裝 MOSS-Image 原生版面 JSON（{"summary":{"caption":...},"items":[...]}），免開 Upsampler 即可使用。"""
    base_names, pack_names, styles = base_styles.split_all(spec.get("styles") or [])
    p_open, p_render, p_drops = base_styles.pack_moss_parts(pack_names) if pack_names else ("", "", set())
    base_plain = base_styles.tags(base_names).replace("\\", "") if base_names else ""

    sheet_nat, used = "", []
    if styles and sheet_path:
        s_pos, sneg, used = apply_styles(
            "", "", styles, sheet_path,
            spec.get("style_source") or cfg.get("style_source", "naturl_prompt"),
            int(spec.get("seed") or 0) if str(spec.get("seed") or "").lstrip("-").isdigit() else 0,
        )
        sheet_nat = re.sub(r"\s+", " ", s_pos).strip()
        if sneg:
            neg = normalize_tags(neg + ", " + sneg)

    def _cap_first(s):
        s = (s or "").strip()
        return (s[:1].upper() + s[1:]) if s else ""

    def _clean_drop(s):
        return base_styles.drop_conflicts_text(s, p_drops) if (s and p_drops) else (s or "")

    summary_parts = []
    if p_open:
        summary_parts.append(_sentence(_cap_first(p_open)))
    if base_plain:
        summary_parts.append(_sentence(_cap_first(base_plain)))
    if sheet_nat:
        summary_parts.append(_sentence(_cap_first(sheet_nat)))
    if sentences:
        summary_parts.append(_sentence(_clean_drop(sentences)))
    if place_desc:
        summary_parts.append(_sentence(_clean_drop(place_desc)))
    if no_humans:
        summary_parts.append("No people or characters appear in the image.")
    prior = " ".join(summary_parts)
    clean_tags = bool(cfg.get("moss_clean_tags") if "moss_clean_tags" in cfg else spec.get("moss_clean_tags", False))
    if clean_tags and sentences:
        comp_raw = _strip_count(normalize_tags(", ".join(x for x in [spec.get("composition", ""), spec.get("extra", "")] if x)))
        comp_clean = _clean_drop(_dedup_tags_against(comp_raw, prior)) if comp_raw else ""
        if comp_clean:
            summary_parts.append(_sentence("Composition: " + comp_clean))
    else:
        scene_clean = _clean_drop(_dedup_tags_against(scene, prior)) if scene else ""
        if scene_clean:
            summary_parts.append(_sentence("Scene elements: " + scene_clean))
    if p_render:
        summary_parts.append(_sentence(_cap_first(p_render)))

    items = []
    pos_names = {"left": "On the left", "right": "On the right", "center": "In the center", "back": "In the background"}
    auto_pos = ["left", "right", "center", "back"]
    for i, c in enumerate(chars):
        traits, outfit, is_struct = _char_tags_for_mode(c)
        traits = _clean_drop(traits)
        outfit = _clean_drop(outfit)
        mode = str(c.get("outfit_mode") or "default").strip().lower()
        act = _clean_drop(normalize_tags(c.get("action", "")))
        nude_tag = "nude" if (mode == "nude" and not _NUDE_WORDS.search(act + " " + scene)) else ""
        segs = [x for x in (traits, ("wearing " + outfit) if outfit else "", nude_tag, act) if x]
        pos_key = (c.get("position") or "").lower() or (auto_pos[min(i, 3)] if len(chars) >= 2 else "center")
        lead = pos_names.get(pos_key, "In the center")
        cap = (lead + ": " + ", ".join(segs)) if segs else lead
        desc = _clean_drop((c.get("description") or "").strip())
        if desc and not is_struct and mode == "default" and not _is_redundant_desc(desc, traits, outfit):
            cap = _sentence(cap) + " " + _sentence(desc)
        else:
            cap = _sentence(cap)
        if cap.strip():
            items.append({"label": "character", "caption": cap.strip()})

    for pl in places:
        ptags = _clean_drop(_strip_count(pl.get("tags", "")))
        pdesc = _clean_drop((pl.get("description") or "").strip())
        cap = " ".join(x for x in (_sentence(_cap_first(ptags)) if ptags else "", _sentence(pdesc) if pdesc else "") if x)
        if cap:
            items.append({"label": "object", "caption": cap})

    if cfg.get("allow_text"):
        items.extend(text_layout_items(spec.get("texts")))

    summary_caption = " ".join(p for p in summary_parts if p).strip()
    payload = {"summary": {"caption": summary_caption}, "items": items}
    all_used = base_names + pack_names + used
    return {"positive": json.dumps(payload, ensure_ascii=False), "negative": neg, "styles_used": all_used}


# ---------------------------------------------------------------------------
# 本書畫風設定（illust/art-style.json）
# ---------------------------------------------------------------------------
BOOK_STYLE_DEFAULT = {"styles": [], "artist": "", "extra": "", "negative_extra": "", "width": None, "height": None,
                      "cover_width": 896, "cover_height": 1152, "backend": "comfy", "comfy_profile": "",
                      "moss_clean_tags": True}


def load_book_style(book_dir):
    d = dict(BOOK_STYLE_DEFAULT)
    d.update(_read_json(os.path.join(book_dir, ROOT, layout.ART_STYLE), {}))
    return d


def save_book_style(book_dir, data):
    cur = load_book_style(book_dir)
    for k in BOOK_STYLE_DEFAULT:
        if k in data:
            cur[k] = data[k]
    _ensure_root(book_dir)
    _write_json(os.path.join(book_dir, ROOT, layout.ART_STYLE), cur)
    return cur


# ---------------------------------------------------------------------------
# Forge 參數行（infotext 格式，例如從 PNG Info 複製的最後一行）
# ---------------------------------------------------------------------------
def params_from_forge_dir(forge_dir):
    p = os.path.join(forge_dir or "", "params.txt")
    if not os.path.isfile(p):
        raise IllustError("Forge 資料夾裡找不到 params.txt（要先在 Forge 生成過一張圖）")
    with open(p, encoding="utf-8", errors="replace") as f:
        lines = [l.strip() for l in f.read().split("\n") if l.strip()]
    line = next((l for l in reversed(lines) if re.match(r"^Steps:\s*\d+", l)), "")
    if not line:
        raise IllustError("params.txt 裡找不到參數行")
    return clean_params(line)


def clean_params(line):
    """去掉每次都不同或由工作台決定的欄位（Seed、Size、版本等）。"""
    keep = []
    for part in _split_params(line):
        key = part.split(":", 1)[0].strip()
        if key in ("Seed", "Size", "Version", "Model hash", "Variation seed", "Variation seed strength",
                   "Seed resize from", "Lora hashes", "TI hashes", "Emphasis"):
            continue
        keep.append(part.strip())
    return ", ".join(keep)


def _split_params(line):
    """依逗號切參數，但保留引號裡的逗號。"""
    out, buf, q = [], "", False
    for ch in line:
        if ch == '"':
            q = not q
        if ch == "," and not q:
            out.append(buf)
            buf = ""
        else:
            buf += ch
    if buf.strip():
        out.append(buf)
    return [x for x in out if x.strip()]


def params_size(line):
    m = re.search(r"Size:\s*(\d+)x(\d+)", line or "")
    return (int(m.group(1)), int(m.group(2))) if m else (None, None)


# ---------------------------------------------------------------------------
# 給 AI 的指示（產生場景描述、視覺卡）：只要一小段 JSON，其他由程式組裝
# ---------------------------------------------------------------------------
# 格式與規則在語言包（prompts 的 il_*），依書的語言
def _il(key):
    return prompts.cur()[key]


def ai_scene_prompt(book_dir, target, passage, char_entries, place_entries, kind="chapter"):
    """回傳 (system, user)。char_entries/place_entries 是 entity_cards() 的項目。"""
    def card_line(e):
        c = e.get("card") or {}
        return _il("il_card_line").format(name=e["name"], kind=prompts.label(e["kind"]), tags=c.get("tags") or _il("il_no_card"),
                                          desc=_il("il_card_desc").format(desc=c["description"]) if c.get("description") else "")
    parts = []
    if kind == "cover":
        core = project.read_text(layout.path(book_dir, layout.STORY_CORE)) if os.path.isfile(layout.path(book_dir, layout.STORY_CORE)) else ""
        parts.append(_il("il_task_cover"))
        parts.append(_il("il_h_core") + project.split_frontmatter(core)[1][:2500])
    elif kind == "entity":
        parts.append(_il("il_task_entity"))
        if passage:
            parts.append(_il("il_h_entity") + passage[:2500])
    else:
        parts.append(_il("il_task_chapter"))
        parts.append(_il("il_h_passage") + passage[:3000])
    if char_entries:
        parts.append(_il("il_h_chars") + "\n".join(card_line(e) for e in char_entries))
    if place_entries:
        parts.append(_il("il_h_places") + "\n".join(card_line(e) for e in place_entries))
    parts.append(_il("il_scene_schema"))
    system = prompts.cur()["illust_scene_sys"]
    return system, "\n\n".join(parts)


_KIND_LABEL = {"characters": "角色", "factions": "勢力", "world": "世界觀"}


def ai_card_prompt(entry_text, name, kind):
    zh_kind = _KIND_LABEL.get(kind, kind)
    if zh_kind == "角色":
        system, schema = prompts.cur()["illust_card_sys"], _il("il_char_vcard_schema")
    else:
        system, schema = prompts.cur()["illust_obj_card_sys"], _il("il_obj_card_schema")
    user = "%s\n%s\n\n%s" % (_il("il_card_head").format(kind=prompts.label(zh_kind), name=name),
                              project.split_frontmatter(entry_text)[1][:3000], schema)
    return system, user


def merge_scene(draft, data, char_entries):
    """把 AI 回傳的 JSON 併進草稿。"""
    draft = dict(draft or {})
    by = {e["name"]: e for e in char_entries}
    chars = []
    for c in (data or {}).get("characters") or []:
        e = by.get(str(c.get("name") or "").strip())
        if not e:
            continue
        card = e.get("card") or {}
        om = str(c.get("outfit_mode") or "default").strip().lower()
        if om not in OUTFIT_MODES:
            om = "default"
        chars.append({"name": e["name"], "file": e["file"], "tags": card.get("tags", ""), "description": card.get("description", ""),
                      "body_tags": card.get("body_tags", ""), "outfit_tags": card.get("outfit_tags", ""),
                      "outfit_mode": om,
                      "position": str(c.get("position") or "").lower(), "action": normalize_tags(str(c.get("action") or ""))})
    if chars:
        draft["chars"] = chars
    safety = str((data or {}).get("safety") or "").strip().lower()
    if safety in SAFETY_MODES:
        draft["safety"] = safety
    for k in ("action_tags", "scene_tags", "composition"):
        if data.get(k):
            draft[k] = normalize_tags(str(data[k]))
    if data.get("sentences"):
        draft["sentences"] = str(data["sentences"]).strip()
    draft["updated"] = time.time()
    return draft
