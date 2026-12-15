# -*- coding: utf-8 -*-
"""插圖設定、ComfyUI／Forge 狀態、佇列與書本插圖操作。"""
import os
import re
from fastapi import HTTPException, Request, APIRouter
from fastapi.responses import FileResponse
from studio import layout
from studio import comfy, context, forge, illust, project, providers, visual_card
from studio import llama_hub as llama_hub_mod


_APP = None


def _bind(appmod):
    global _APP
    _APP = appmod


EXAMPLE_SHEET = "examples/styles.example.json"   # 實際路徑 = appmod.HERE / EXAMPLE_SHEET


def _sheet_path(cfg):
    """樣式表：設定的路徑；沒填就用專案附的範例（examples/styles.example.json）。"""
    p = cfg.get("style_sheet") or os.path.join(_APP.HERE, EXAMPLE_SHEET)
    return p if os.path.isfile(p) else ""


def illust_config():
    cfg = _APP.illust_cfg()
    t, z = illust.tag_dict_paths(cfg)
    sheet = _sheet_path(cfg)
    n = 0
    err = ""
    try:
        n = len(illust.load_sheet(cfg.get("style_sheet") or sheet)) if (cfg.get("style_sheet") or sheet) else 0
    except Exception as e:  # noqa: BLE001
        err = str(e)
    return {"config": cfg, "sizes": illust.SIZES, "tag_csv": t, "tag_zh_csv": z, "sheet": sheet, "sheet_count": n,
            "sheet_is_example": bool(sheet) and not cfg.get("style_sheet"),
            "sheet_error": err, "providers": [{"id": c["id"], "name": c["name"], "type": c["type"]}
                                              for c in providers.choices(_APP.CONFIG.get("providers") or [])]}


async def illust_config_save(req: Request):
    body = await req.json()
    cur = dict(_APP.CONFIG.get("illust") or {})
    for k in illust.DEFAULTS:
        if k in body:
            cur[k] = body[k]
    for k in ("width", "height"):
        if k in cur:
            try:
                cur[k] = max(256, min(4096, int(cur[k]) // 8 * 8))
            except (TypeError, ValueError):
                cur.pop(k)
    if "comfy_profiles" in body:
        cur["comfy_profiles"] = _clean_profiles(body["comfy_profiles"])
    if "forge_loras" in body:
        cur["forge_loras"] = _clean_loras(body["forge_loras"])
    cur["comfy_lora_dir"] = str(cur.get("comfy_lora_dir") or "").strip()
    if cur.get("backend") not in ("forge", "comfy"):
        cur["backend"] = "forge"
    _APP.CONFIG["illust"] = cur
    _APP.save_config_or_400(_APP.CONFIG)
    return illust_config()


PROFILE_KEYS = ("id", "name", "kind", "workflow", "unet", "clip", "vae",
                "steps", "cfg", "sampler", "scheduler",
                "upsampler", "upsampler_clip", "negative")


def _clean_profiles(items):
    out, seen = [], set()
    for i, p in enumerate(items or []):
        if not isinstance(p, dict):
            continue
        q = {k: p.get(k, "") for k in PROFILE_KEYS}
        q["kind"] = q["kind"] if q["kind"] in comfy.KINDS else "anima"
        q["upsampler"] = bool(p.get("upsampler"))
        q["name"] = str(q["name"] or comfy.KINDS[q["kind"]]["label"]).strip()[:40]
        pid = re.sub(r"[^\w-]", "", str(q["id"] or "")) or "p%d" % (i + 1)
        while pid in seen:
            pid += "_"
        seen.add(pid)
        q["id"] = pid
        for k in ("workflow", "unet", "clip", "vae", "sampler", "scheduler", "upsampler_clip", "negative"):
            q[k] = str(q[k] or "").strip()
        try:
            st = int(q["steps"]) if str(q["steps"]).strip() != "" else ""
            q["steps"] = max(1, min(150, st)) if isinstance(st, int) else ""
        except (TypeError, ValueError):
            q["steps"] = ""
        try:
            cf = float(q["cfg"]) if str(q["cfg"]).strip() != "" else ""
            q["cfg"] = round(max(0.0, min(30.0, cf)), 2) if isinstance(cf, float) else ""
        except (TypeError, ValueError):
            q["cfg"] = ""
        q["loras"] = _clean_loras(p.get("loras"))
        out.append(q)
    return out or list(illust.DEFAULTS["comfy_profiles"])


def _clean_loras(items):
    """LoRA 清單：檔名、強度（-4～4）、是否使用、觸發詞；最多 8 個。檔名空白的也保留（設定頁還在選）。"""
    out = []
    for x in (items or [])[:8]:
        if not isinstance(x, dict):
            continue
        try:
            st = max(-4.0, min(4.0, round(float(x.get("strength", 1)), 2)))
        except (TypeError, ValueError):
            st = 1.0
        out.append({"name": str(x.get("name") or "").strip(), "strength": st, "on": bool(x.get("on", True)),
                    "trigger": str(x.get("trigger") or "").strip()[:200]})
    return out


def comfy_profile(cfg, pid=None):
    profs = cfg.get("comfy_profiles") or illust.DEFAULTS["comfy_profiles"]
    pid = pid or cfg.get("comfy_profile")
    return next((p for p in profs if p.get("id") == pid), profs[0])


def illust_comfy_status():
    """連線 ComfyUI：版本、可選的模型檔、各出圖設定的 workflow 檢查結果。"""
    cfg = _APP.illust_cfg()
    base = cfg.get("comfy_url") or illust.DEFAULTS["comfy_url"]
    try:
        stats = comfy.system_stats(base)
        info = comfy.object_info(base)
    except comfy.ComfyError as e:
        return {"ok": False, "error": str(e)}
    lists = comfy.model_lists(info)
    profs = []
    for p in cfg.get("comfy_profiles") or illust.DEFAULTS["comfy_profiles"]:
        r = {"id": p["id"], "guess": comfy.guess_models(p.get("kind"), lists)}
        try:
            path = p.get("workflow") or comfy.template_path(p.get("kind"))
            r["summary"] = comfy.summary(comfy.load_workflow(path), info, p)
            if p.get("upsampler") and "TextGenerate" not in info:
                r["summary"]["missing"].append("TextGenerate（Prompt Upsampler 需要較新的 ComfyUI）")
        except (comfy.ComfyError, OSError) as e:
            r["error"] = str(e)
        profs.append(r)
    sysinfo = stats.get("system") or {}
    devs = stats.get("devices") or []
    return {"ok": True, "version": sysinfo.get("comfyui_version") or "", "device": devs[0].get("name") if devs else "",
            "lists": lists, "profiles": profs}


async def illust_comfy_inspect(req: Request):
    """檢查一份 workflow（不需要連線 ComfyUI）。"""
    body = await req.json()
    path = (body.get("workflow") or "").strip() or comfy.template_path(body.get("kind") or "anima")
    if not os.path.isfile(path):
        raise HTTPException(400, "找不到檔案：%s" % path)
    try:
        return comfy.summary(comfy.load_workflow(path))
    except comfy.ComfyError as e:
        raise HTTPException(400, str(e))


FORGE_LORA_PATHS = {}   # 名稱 → 檔案路徑（測試連線時更新，讀同名 JSON 用）


def _forge_base():
    return _APP.illust_cfg().get("forge_url") or illust.DEFAULTS["forge_url"]


def _lora_folder(path, roots):
    p = path.replace("\\", "/")
    for r in roots:
        if r and p.lower().startswith(r.lower()):
            sub = os.path.dirname(p[len(r):].strip("/"))
            return sub
    return os.path.basename(os.path.dirname(p))


def illust_forge_status():
    try:
        out = forge.status(_forge_base())
    except forge.ForgeError as e:
        return {"ok": False, "error": str(e)}
    try:
        items = forge.loras(_forge_base())
        dirs = [os.path.dirname(x["path"].replace("\\", "/")) for x in items if x["path"]]
        root = os.path.commonpath(dirs).replace("\\", "/") if dirs else ""
        FORGE_LORA_PATHS.clear()
        FORGE_LORA_PATHS.update({x["name"]: x["path"] for x in items})
        out["loras"] = [{"name": x["name"], "folder": _lora_folder(x["path"], [root])} for x in items]
    except (forge.ForgeError, ValueError) as e:
        out["loras"], out["lora_error"] = [], str(e)
    return out


def _comfy_lora_roots(cfg):
    if cfg.get("comfy_lora_dir"):
        return [cfg["comfy_lora_dir"]]
    try:
        fp = comfy._req(cfg.get("comfy_url") or illust.DEFAULTS["comfy_url"], "/internal/folder_paths", timeout=6)
    except comfy.ComfyError:
        return []
    v = (fp or {}).get("loras") or []
    if v and isinstance(v[0], list):   # 有些版本是 [[路徑…], [副檔名…]]
        v = v[0]
    return [str(x) for x in v if isinstance(x, str)]


async def illust_lora_hint(req: Request):
    """選 LoRA 時：讀同目錄同名 JSON，建議觸發詞（前 3 個詞）與強度；找不到就用檔名。"""
    body = await req.json()
    name = str(body.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "沒有 LoRA 名稱")
    cfg = _APP.illust_cfg()
    path = ""
    if body.get("backend") == "comfy":
        rel = name.replace("\\", "/")
        for r in _comfy_lora_roots(cfg):
            cand = os.path.join(r, *rel.split("/"))
            if os.path.isfile(cand) or os.path.isfile(os.path.splitext(cand)[0] + ".json"):
                path = cand
                break
        path = path or rel
    else:
        path = FORGE_LORA_PATHS.get(name) or ""
        if not path:
            try:
                FORGE_LORA_PATHS.update({x["name"]: x["path"] for x in forge.loras(_forge_base())})
            except forge.ForgeError:
                pass
            path = FORGE_LORA_PATHS.get(name) or name
    return illust.lora_hint(path)


async def illust_forge_params(req: Request):
    body = await req.json()
    d = body.get("forge_dir") or _APP.illust_cfg().get("forge_dir")
    line = _APP.wrap(lambda: illust.params_from_forge_dir(d))
    raw = open(os.path.join(d, "params.txt"), encoding="utf-8", errors="replace").read()
    w, h = illust.params_size(raw)
    return {"params": line, "width": w, "height": h}


def illust_styles(nsfw: bool = False):
    cfg = _APP.illust_cfg()
    path = cfg.get("style_sheet") or _sheet_path(cfg)
    out = _APP.wrap(lambda: illust.sheet_index(path or "", nsfw or bool(cfg.get("show_nsfw_styles"))))
    if not path:
        out["missing"] = True        # 沒有樣式表也照樣列出內建的「基本畫風」
    return out


def illust_queue(book: str = None):
    return _APP.FORGE_QUEUE.list(book)


def illust_queue_cancel(qid: str):
    return {"ok": _APP.FORGE_QUEUE.cancel(qid)}


def _has_running_llm_jobs():
    return any(j.status == "running" for j in _APP.RUNNER.jobs.values())


def illust_vram_check():
    return llama_hub_mod.check_vram_for_image(_APP.HERE, busy_writing=_has_running_llm_jobs())


async def illust_vram_release(req: Request):
    body = await req.json()
    return llama_hub_mod.release_for_image(
        _APP.HERE,
        stop_managed=bool(body.get("stop_managed", True)),
        kill_external_pids=body.get("kill_pids") or [],
    )


def book_illust(book_id: str, target: str):
    d = _APP.book_dir(book_id)
    info = _APP.wrap(lambda: illust.list_images(d, target))
    info["style"] = illust.load_book_style(d)
    draft = info.get("draft")
    if isinstance(draft, dict) and isinstance(draft.get("chars"), list):
        for ch in draft["chars"]:
            if not isinstance(ch, dict):
                continue
            vc = visual_card.find_by_source(d, ch.get("file") or "", char_name=ch.get("name") or "")
            if vc and isinstance(vc.get("card"), dict):
                c = vc["card"]
                ch["stages"] = [{"id": s["id"], "label": s["label"], "from_chapter": s["from_chapter"]}
                                for s in (c.get("stages") or [])]
                ch["outfits"] = [{"id": oid, "notes": str((ov or {}).get("notes") or "").strip()}
                                 for oid, ov in (c.get("outfits") or {}).items()]
    return info


def book_illust_overview(book_id: str):
    d = _APP.book_dir(book_id)
    return {"items": illust.overview(d), "style": illust.load_book_style(d),
            "chapters": [{"no": r["no"], "title": r["title"]} for r in project.scan_chapters(d) if r["text_file"] or r["candidate_file"]]}


async def book_illust_style(book_id: str, req: Request):
    return illust.save_book_style(_APP.book_dir(book_id), await req.json())


def book_illust_image(book_id: str, path: str, w: int = 0):
    d = _APP.book_dir(book_id)
    p = _APP.wrap(lambda: illust.image_path(d, path))
    if w and 64 <= int(w) <= 1200:
        try:
            import hashlib
            from PIL import Image
            st = os.stat(p)
            key = hashlib.sha1(("%s|%d|%d" % (path, int(st.st_mtime), int(w))).encode("utf-8")).hexdigest()[:20]
            tdir = os.path.join(d, ".studio", "cache", "thumbs")
            tp = os.path.join(tdir, "%s_%d.webp" % (key, int(w)))
            if not os.path.isfile(tp):
                os.makedirs(tdir, exist_ok=True)
                with Image.open(p) as im:
                    if im.width > int(w):
                        nh = max(1, int(im.height * (int(w) / float(im.width))))
                        im = im.convert("RGB").resize((int(w), nh), Image.LANCZOS)
                        tmp = tp + ".tmp"
                        im.save(tmp, format="WEBP", quality=82, method=4)
                        os.replace(tmp, tp)
                    else:
                        tp = p
            if os.path.isfile(tp):
                return FileResponse(tp, headers={"Cache-Control": "max-age=86400"})
        except Exception:
            pass
    return FileResponse(p, headers={"Cache-Control": "max-age=86400"})


async def book_illust_upload(book_id: str, req: Request):
    body = await req.json()
    return {"files": _APP.wrap(lambda: illust.upload(_APP.book_dir(book_id), body.get("target"), body.get("files")))}


async def book_illust_ref_search(book_id: str, req: Request):
    """依角色名／關鍵字搜尋公開 Bangumi／Wiki／Fandom／AniList／MyAnimeList 參考圖（免 API Key）。"""
    from studio import ref_image
    body = await req.json()
    d = _APP.book_dir(book_id)
    suggested = ref_image.suggest_wiki_url(d)
    query = str(body.get("query") or "").strip()
    if not query:
        return {"items": [], "suggested_wiki": suggested, "resolved_names": []}
    wiki_url = str(body.get("wiki_url") or "").strip()
    sources = body.get("sources") or ("bangumi", "wiki", "anilist", "jikan")
    try:
        items, resolved = ref_image.search_ref_images(
            query, wiki_url=wiki_url, sources=sources, limit=int(body.get("limit") or 12), return_meta=True
        )
    except ref_image.RefImageError as e:
        raise HTTPException(400, str(e))
    return {"items": items, "suggested_wiki": suggested, "resolved_names": resolved}


async def book_illust_ref_import(book_id: str, req: Request):
    """下載選定的參考圖存進插圖資料夾，可選設為主圖並以 WD14／VLM 反推視覺卡。"""
    import base64
    from studio import ref_image
    body = await req.json()
    d = _APP.book_dir(book_id)
    target = str(body.get("target") or "").strip()
    url = str(body.get("url") or "").strip()
    if not target or not url:
        raise HTTPException(400, "缺少 target 或圖片網址")
    try:
        raw, ext = ref_image.download_ref_image(url)
    except ref_image.RefImageError as e:
        raise HTTPException(400, str(e))
    b64 = base64.b64encode(raw).decode("ascii")
    saved_files = _APP.wrap(lambda: illust.upload(d, target, [{"name": "ref" + ext, "data": b64}]))
    fname = saved_files[0] if saved_files else ""
    if fname and body.get("set_main", True):
        _APP.wrap(lambda: illust.set_main(d, target, fname))
    vcard_info = None
    vcard_err = ""
    if fname and body.get("reverse_vcard") and target.startswith("entity:"):
        entry_rel = target.split(":", 1)[1]
        tdir, _, _ = illust.target_dir(d, target)
        img_abs = os.path.join(tdir, fname)
        try:
            vcard_info = ref_image.reverse_image_to_vcard(
                _APP.HERE, d, entry_rel, img_abs, engine=str(body.get("engine") or "auto")
            )
        except ref_image.RefImageError as e:
            vcard_err = str(e)
    return {"file": fname, "vcard": vcard_info, "vcard_error": vcard_err}


async def book_illust_reverse_vcard(book_id: str, req: Request):
    """從角色／設定已上傳的主圖（或指定圖片）反推結構化視覺卡與繪圖提示。"""
    from studio import ref_image
    body = await req.json()
    d = _APP.book_dir(book_id)
    entry_rel = str(body.get("file") or "").strip()
    if not entry_rel:
        raise HTTPException(400, "缺少設定檔路徑")
    target = "entity:" + entry_rel
    info = _APP.wrap(lambda: illust.list_images(d, target))
    fname = str(body.get("image_file") or "").strip() or info.get("main") or (info["images"][0]["file"] if info.get("images") else "")
    if not fname:
        raise HTTPException(400, "這個角色還沒有任何圖片，請先到「插圖」分頁上傳或搜尋參考圖。")
    tdir, _, _ = illust.target_dir(d, target)
    img_abs = os.path.join(tdir, fname)
    try:
        res = ref_image.reverse_image_to_vcard(_APP.HERE, d, entry_rel, img_abs, engine=str(body.get("engine") or "auto"))
    except ref_image.RefImageError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "image_file": fname, **res}


async def book_illust_main(book_id: str, req: Request):
    body = await req.json()
    _APP.wrap(lambda: illust.set_main(_APP.book_dir(book_id), body.get("target"), body.get("file")))
    return {"ok": True}


async def book_illust_delete(book_id: str, req: Request):
    body = await req.json()
    _APP.wrap(lambda: illust.delete_image(_APP.book_dir(book_id), body.get("target"), body.get("file")))
    return {"ok": True}


async def book_illust_draft(book_id: str, req: Request):
    body = await req.json()
    _APP.wrap(lambda: illust.save_draft(_APP.book_dir(book_id), body.get("target"), body.get("draft") or {}))
    return {"ok": True}


async def book_illust_pick(book_id: str, req: Request):
    """本機挑片段：依動作詞、畫面詞、章綱情節點打分，回傳前三段。"""
    body = await req.json()
    d = _APP.book_dir(book_id)
    no = int(body.get("chapter"))
    rel, text = context.chapter_text(d, no, (layout.MANUSCRIPT, layout.CANDIDATES))
    if not text:
        raise HTTPException(400, "第%d章還沒有正文或候選稿" % no)
    _, card = context.card_text(d, no)
    cspecs = illust.pick_character_specs(d)
    return {"source": rel, "passages": illust.pick_passages(text, body.get("mode") or "highlight", card or "", char_specs=cspecs)}


async def book_illust_detect(book_id: str, req: Request):
    """片段裡出現的角色、地點，以及本機中文→標籤查表的結果。"""
    body = await req.json()
    d = _APP.book_dir(book_id)
    text = body.get("text") or ""
    target = body.get("target") or ""
    all_cards = illust.entity_cards(d)
    if text:
        ents = [e for e in all_cards if any(n and n in text for n in [e["name"]] + list(e.get("aliases") or []))]
    else:
        ents = []
    if target.startswith("entity:"):
        f = target.split(":", 1)[1]
        own = [e for e in all_cards if e["file"] == f]
        ents = own + [e for e in ents if e["file"] != f]
    out = {"entities": ents, "all": [{"name": e["name"], "kind": e["kind"], "file": e["file"], "has_card": bool(e["card"]),
                                      "stages": (e.get("card") or {}).get("stages") or [],
                                      "outfits": (e.get("card") or {}).get("outfits") or []}
                                     for e in all_cards]}
    # 中文→標籤查表很慢（要載入整份對照表、逐詞比對），只有明確要求時才做；目前前端都改用 /api/illust/zh
    if body.get("zh"):
        cfg = _APP.illust_cfg()
        t, z = illust.tag_dict_paths(cfg)
        out.update(zh_tags=illust.zh_lookup(text, z, t) if text and z else [], has_dict=bool(z))
    return out


def _resolve_backend_profile(cfg, bs, backend=None, profile=None):
    """決定本書出圖執行者與 ComfyUI 設定：明確指定 → 本書畫風預設 → 全域設定（ComfyUI 優先選 MOSS）。"""
    eff_backend = backend or (bs or {}).get("backend") or cfg.get("backend") or "comfy"
    want_prof = profile or (bs or {}).get("comfy_profile")
    if eff_backend == "comfy" and not want_prof:
        moss = next((p for p in (cfg.get("comfy_profiles") or []) if p.get("kind") == "moss"), None)
        want_prof = moss.get("id") if moss else None
    prof = comfy_profile(cfg, want_prof) if eff_backend == "comfy" else None
    return eff_backend, prof


def _backend_cfg(cfg, spec, backend=None, profile=None):
    """依出圖後端調整提示詞格式：MOSS-Image 用自然語言、不加品質與分級標籤、不用畫師標籤。"""
    cfg = dict(cfg)
    if (backend or cfg.get("backend")) != "comfy":
        return cfg
    p = comfy_profile(cfg, profile)
    if p.get("negative"):
        cfg["negative"] = p["negative"]
    if p.get("kind") == "moss":
        spec["format"] = "natural"
        spec["quality"], spec["safety"], spec["artist"] = "", "", ""
        cfg.update(format="natural", quality="", safety="", style_source="naturl_prompt",
                   negative=p.get("negative") or comfy.MOSS_NEGATIVE, allow_text=True, moss_layout=True)
    return cfg


async def book_illust_assemble(book_id: str, req: Request):
    body = await req.json()
    d = _APP.book_dir(book_id)
    cfg = _APP.illust_cfg()
    spec = dict(body.get("draft") or {})
    bs = illust.load_book_style(d)
    if "styles" not in spec:
        spec["styles"] = bs.get("styles") or []
    if "artist" not in spec:
        spec["artist"] = bs.get("artist") or ""
    spec["extra"] = ", ".join(x for x in [spec.get("extra") or "", bs.get("extra") or ""] if x)
    spec["negative_extra"] = ", ".join(x for x in [spec.get("negative_extra") or "", bs.get("negative_extra") or ""] if x)
    # 舊草稿若還沒帶結構化視覺卡的 body_tags/outfit_tags，或有跨卷外觀階段時，依章號即時解析對應階段
    ch_no = body.get("chapter")
    if not ch_no:
        t_raw = str(body.get("target") or spec.get("target") or "")
        if t_raw.startswith("chapter:"):
            try:
                ch_no = int(t_raw.split(":", 1)[1])
            except (TypeError, ValueError):
                ch_no = None
    hydrated = []
    for c in spec.get("chars") or []:
        c2 = dict(c)
        om = str(c2.get("outfit_mode") or "default")
        explicit_outfit = om.split(":", 1)[1] if om.startswith("outfit:") else None
        if explicit_outfit:
            c2["outfit_mode"] = "default"
        if c2.get("file"):
            vc = visual_card.find_by_source(d, c2["file"])
            if vc:
                has_stages = bool((vc.get("card") or {}).get("stages"))
                if not c2.get("body_tags") or explicit_outfit or (has_stages and (ch_no or c2.get("stage_id"))):
                    c2.update(illust._card_parts_from_vcard(
                        vc, chapter_no=ch_no, stage_id=c2.get("stage_id"), outfit=explicit_outfit
                    ))
        hydrated.append(c2)
    if hydrated:
        spec["chars"] = hydrated
    eff_backend, eff_prof = _resolve_backend_profile(cfg, bs, body.get("backend"), body.get("profile"))
    cfg = _backend_cfg(cfg, spec, eff_backend, eff_prof.get("id") if eff_prof else None)
    cfg["moss_clean_tags"] = bool(bs.get("moss_clean_tags", True))
    r = _APP.wrap(lambda: illust.assemble(spec, cfg, _sheet_path(cfg)))
    t, _ = illust.tag_dict_paths(cfg)
    notes = []
    if t:
        tag_part = ", ".join(x for x in [spec.get("action_tags", ""), spec.get("scene_tags", ""), spec.get("composition", "")]
                             + [c.get("action", "") for c in spec.get("chars") or []] if x)
        _, notes = illust.check_tags(tag_part, t)
    r["notes"] = notes
    return r


async def book_illust_generate(book_id: str, req: Request):
    body = await req.json()
    d = _APP.book_dir(book_id)
    cfg = _APP.illust_cfg()
    target = body.get("target")
    _, _, label = _APP.wrap(lambda: illust.target_dir(d, target))
    if not (body.get("positive") or "").strip():
        raise HTTPException(400, "提示詞是空的")
    bs = illust.load_book_style(d)
    w = body.get("width") or (bs.get("cover_width") if target == "cover" else bs.get("width")) or cfg.get("width")
    h = body.get("height") or (bs.get("cover_height") if target == "cover" else bs.get("height")) or cfg.get("height")
    draft = body.get("draft") or {}
    if draft:
        illust.save_draft(d, target, draft)
    meta = {"styles": draft.get("styles"), "passage": (draft.get("passage") or "")[:600], "target": target}
    backend, prof = _resolve_backend_profile(cfg, bs, body.get("backend"), body.get("profile"))
    if prof:
        w, h = int(w) // 16 * 16, int(h) // 16 * 16   # MOSS／Flux2 系的 latent 要 16 的倍數
        if prof.get("kind") == "moss" and illust.clean_texts(draft.get("texts")):
            meta["texts"] = illust.clean_texts(draft.get("texts"))
    positive = body["positive"]
    if backend != "comfy":
        on = comfy.active_loras({"loras": cfg.get("forge_loras") or []})
        if on:
            added = [x for x in on if "<lora:%s:" % x["name"] not in positive]   # 提示詞裡自己寫的以提示詞為準
            positive = forge.with_loras(positive, on)
            if added:
                meta["loras"] = [{"name": x["name"], "strength": x["strength"]} for x in added]
    if body.get("auto_release_llm", True) and not _has_running_llm_jobs():
        if llama_hub_mod._proc_running():
            llama_hub_mod.stop(force_port=False)
    it = _APP.FORGE_QUEUE.add(book_id, d, target, label, positive, body.get("negative") or "",
                         body.get("params") if body.get("params") is not None else cfg.get("params") or "",
                         body.get("seed", -1), w, h, body.get("count") or 1, meta, backend=backend, profile=prof)
    return _APP.FORGE_QUEUE._pub(it)


def illust_tags_suggest(q: str = "", limit: int = 15, mode: str = "all"):
    """即時標籤補全（類 tagcomplete）：依設定的 tag_csv / tag_zh_csv 搜尋英文、別名或中文標籤。"""
    t, z = illust.tag_dict_paths(_APP.illust_cfg())
    return illust.suggest_tags(q, t, z, limit=limit, mode=mode)


async def illust_zh(req: Request):
    """中文→Danbooru 標籤查表（本機）。"""
    body = await req.json()
    t, z = illust.tag_dict_paths(_APP.illust_cfg())
    if not z:
        return {"tags": [], "has_dict": False}
    return {"tags": illust.zh_lookup(body.get("text") or "", z, t, limit=60), "has_dict": True}


def build_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.get("/api/illust/config")(illust_config)
    router.post("/api/illust/config")(illust_config_save)
    router.get("/api/illust/comfy/status")(illust_comfy_status)
    router.post("/api/illust/comfy/inspect")(illust_comfy_inspect)
    router.get("/api/illust/forge/status")(illust_forge_status)
    router.post("/api/illust/lora_hint")(illust_lora_hint)
    router.post("/api/illust/forge/params")(illust_forge_params)
    router.get("/api/illust/styles")(illust_styles)
    router.get("/api/illust/queue")(illust_queue)
    router.post("/api/illust/queue/{qid}/cancel")(illust_queue_cancel)
    router.get("/api/illust/vram-check")(illust_vram_check)
    router.post("/api/illust/vram-release")(illust_vram_release)
    router.get("/api/books/{book_id}/illust")(book_illust)
    router.get("/api/books/{book_id}/illust/overview")(book_illust_overview)
    router.post("/api/books/{book_id}/illust/style")(book_illust_style)
    router.get("/api/books/{book_id}/illust/image")(book_illust_image)
    router.post("/api/books/{book_id}/illust/upload")(book_illust_upload)
    router.post("/api/books/{book_id}/illust/ref_search")(book_illust_ref_search)
    router.post("/api/books/{book_id}/illust/ref_import")(book_illust_ref_import)
    router.post("/api/books/{book_id}/illust/reverse_vcard")(book_illust_reverse_vcard)
    router.post("/api/books/{book_id}/illust/main")(book_illust_main)
    router.post("/api/books/{book_id}/illust/delete")(book_illust_delete)
    router.post("/api/books/{book_id}/illust/draft")(book_illust_draft)
    router.post("/api/books/{book_id}/illust/pick")(book_illust_pick)
    router.post("/api/books/{book_id}/illust/detect")(book_illust_detect)
    router.post("/api/books/{book_id}/illust/assemble")(book_illust_assemble)
    router.post("/api/books/{book_id}/illust/generate")(book_illust_generate)
    return router


def build_tags_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.get("/api/illust/tags/suggest")(illust_tags_suggest)
    router.post("/api/illust/zh")(illust_zh)
    return router
