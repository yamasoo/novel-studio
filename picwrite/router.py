"""看圖說故事 FastAPI APIRouter（prefix='/api/picwrite'）。

設計原則完全比照 novel-studio/ntrans/router.py：
  1. 獨立於主檔 app.py，日後併入 novel-studio 只需 app.include_router(build_router(...)) 兩行掛載。
  2. 所有耗時任務（模型下載、圖片反推、小說生成）皆透過 fekit.JobRunner 非同步執行。
"""
import sys
from pathlib import Path
from urllib.parse import quote, unquote

from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import FileResponse, Response

_FEKIT_PY = str(Path(__file__).resolve().parent.parent / "vendor" / "fekit" / "py")
if _FEKIT_PY not in sys.path and Path(_FEKIT_PY).is_dir():
    sys.path.insert(0, _FEKIT_PY)

from fekit import ApiError, JobError, JobRunner, JobStopped  # noqa: E402

from . import (
    __version__ as PICWRITE_VERSION,
    export,
    llama_mgr,
    llm,
    meta_parser,
    models_mgr,
    settings,
    story_gen,
    tagger,
    workspace,
)


def build_router(
    root,
    get_library_dir=None,
    get_ns_book_dir=None,
    *,
    get_shared_providers=None,
    runner=None,
    workspace_dir_fn=None,
    models_dir_fn=None,
    config_path=None,
):
    root_path = Path(root).resolve()
    cfg_path = Path(config_path) if config_path else (root_path / "picwrite.config.json")
    runner = runner if runner is not None else JobRunner(queue=True)
    router = APIRouter(prefix="/api/picwrite", tags=["picwrite"])

    def _ws_dir():
        if callable(workspace_dir_fn):
            d = Path(workspace_dir_fn())
        elif callable(get_library_dir) and str(get_library_dir() or "").strip():
            d = Path(str(get_library_dir()).strip()) / "_picwrite"
        else:
            d = root_path / "workspace"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _models_dir():
        d = Path(models_dir_fn()) if callable(models_dir_fn) else (root_path / "models")
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _load_cfg():
        cfg = settings.load(path=cfg_path if cfg_path.is_file() else None, root=root_path)
        if callable(get_shared_providers):
            shared = get_shared_providers() or []
            merged = []
            seen = set()
            # 優先保留本機 llama 寫作供應商
            for p in cfg.get("providers") or []:
                if isinstance(p, dict) and p.get("id") == "local-llama":
                    merged.append(dict(p))
                    seen.add("local-llama")
                    break
            for p in shared:
                if not isinstance(p, dict):
                    continue
                pid = str(p.get("id") or "")
                if not pid or pid in ("claude_code", "llamacpp") or pid in seen:
                    continue
                item = {
                    "id": pid,
                    "type": p.get("type") or "openai",
                    "name": p.get("name") or pid,
                    "base_url": p.get("base_url") or "",
                    "model": p.get("model") or "",
                    "temperature": float(p.get("temperature") or 0.8),
                    "max_output": int(p.get("max_output") or 4096),
                    "key_env": p.get("key_env") or "",
                    "key_id": pid,
                }
                merged.append(item)
                seen.add(pid)
            if merged:
                cfg["providers"] = merged
        return cfg

    # ── 健康檢查與預設選項 ──
    @router.get("/health")
    def api_health():
        return {
            "ok": True,
            "version": PICWRITE_VERSION,
            "styles": [{"id": k, "label": v["label"]} for k, v in story_gen.STYLE_PRESETS.items()],
            "povs": [{"id": k, "label": v} for k, v in story_gen.POV_PRESETS.items()],
        }

    # ── 設定與金鑰 ──
    @router.get("/settings")
    def api_get_settings():
        cfg = _load_cfg()
        return settings.public_view(cfg, root=root_path)

    @router.put("/settings")
    def api_put_settings(body: dict = Body(...)):
        try:
            saved = settings.save(body, path=cfg_path, root=root_path)
            return settings.public_view(saved, root=root_path)
        except ValueError as err:
            raise ApiError(400, str(err), "validation")

    @router.post("/settings/apikey")
    def api_save_apikey(body: dict = Body(...)):
        try:
            settings.save_api_key(
                body.get("key_env"),
                body.get("secret") if "secret" in body else body.get("value"),
                root=root_path,
                account=body.get("account"),
                storage=str(body.get("storage") or "dotenv"),
            )
            return {"ok": True, "keys": settings.key_status(_load_cfg(), root=root_path)}
        except (ValueError, RuntimeError) as err:
            raise ApiError(400, str(err), "validation")

    @router.post("/providers/test")
    def api_provider_test(body: dict = Body(default={})):
        cfg = _load_cfg()
        pid = (body or {}).get("provider_id")
        try:
            prov = llm.find_provider(cfg, provider_id=pid)
            llama_mgr.ensure_started_for_writing(cfg, prov.get("base_url") or "", _models_dir())
            reply = llm.chat_complete(
                prov,
                [
                    {"role": "system", "content": "Reply with OK only."},
                    {"role": "user", "content": "Say OK."},
                ],
                root=root_path,
                max_tokens=128,
                timeout=30,
                retries=0,
            )
            return {"ok": True, "provider_id": prov.get("id"), "reply": reply[:80]}
        except (llm.LLMError, llama_mgr.LlamaError) as err:
            raise ApiError(400, str(err), "provider_test_failed")

    # ── 本機 llama-server 管理 ──
    @router.get("/llama/status")
    def api_llama_status():
        return llama_mgr.status(_load_cfg(), _models_dir())

    @router.post("/llama/start")
    def api_llama_start(body: dict = Body(default={})):
        cfg = _load_cfg()
        mode = str((body or {}).get("mode") or "writing").strip().lower()
        try:
            if mode == "vlm":
                llama_mgr.ensure_started_for_vlm(cfg, _models_dir())
                return llama_mgr.status(cfg, _models_dir())
            return llama_mgr.start(
                cfg,
                _models_dir(),
                model_path_override=(body or {}).get("model_path"),
                mmproj_path_override=(body or {}).get("mmproj_path"),
            )
        except llama_mgr.LlamaError as err:
            raise ApiError(400, str(err), "llama_error")

    @router.post("/llama/stop")
    def api_llama_stop():
        cfg = _load_cfg()
        llama_mgr.stop(cfg, _models_dir())
        return llama_mgr.status(cfg, _models_dir())

    # ── 模型清單與下載 ──
    @router.get("/models")
    def api_models():
        return models_mgr.models_status(_models_dir())

    @router.post("/models/download")
    def api_download_model(body: dict = Body(...)):
        model_id = str(body.get("model_id") or "").strip()
        try:
            info = models_mgr.get_model_info(model_id)
        except models_mgr.ModelDownloadError as err:
            raise ApiError(404, str(err), "not_found")

        mdir = _models_dir()

        def _work(job):
            job.say("開始下載：%s" % info["name"])

            def _on_prog(idx, total_files, fname, done, total):
                pct = (done / total * 100.0) if total else 0.0
                job.set(
                    note="[%d/%d] %s：%.1f / %.1f MB (%.1f%%)"
                    % (idx + 1, total_files, fname, done / 1048576.0, total / 1048576.0, pct),
                    progress=(done, total) if total else None,
                )

            try:
                res = models_mgr.download_model(
                    model_id,
                    mdir,
                    on_progress=_on_prog,
                    should_stop=lambda: job.stop_requested,
                )
            except InterruptedError as err:
                raise JobStopped(str(err))
            except models_mgr.ModelDownloadError as err:
                raise JobError(str(err))

            # 若下載完畢且尚未設定對應路徑，自動幫忙填入設定檔
            try:
                cfg = _load_cfg()
                lcfg = dict(cfg.get("llama") or {})
                changed = False
                if info["kind"] == "llm" and not lcfg.get("model_path"):
                    lcfg["model_path"] = res["files"]["model"]["path"]
                    changed = True
                elif info["kind"] == "vlm":
                    if not lcfg.get("vlm_model_path"):
                        lcfg["vlm_model_path"] = res["files"]["model"]["path"]
                        changed = True
                    if not lcfg.get("vlm_mmproj_path") and "mmproj" in res["files"]:
                        lcfg["vlm_mmproj_path"] = res["files"]["mmproj"]["path"]
                        changed = True
                if changed:
                    settings.save({"llama": lcfg}, path=cfg_path, root=root_path)
                    job.say("已自動將新下載的模型寫入本機設定")
            except Exception:
                pass
            job.say("下載完成：%s" % info["name"])
            return res

        job = runner.start(_work, kind="download:" + model_id, title="下載模型：" + info["name"])
        return {"job_id": job.id, "job": job.summary()}

    @router.delete("/models/{model_id}")
    def api_delete_model(model_id: str):
        try:
            removed = models_mgr.delete_model(model_id, _models_dir())
            return {"ok": True, "removed": removed}
        except models_mgr.ModelDownloadError as err:
            raise ApiError(404, str(err), "not_found")

    # ── 背景任務查詢 ──
    @router.get("/jobs")
    def api_list_jobs():
        return {"jobs": [j.summary() for j in runner.jobs()]}

    @router.get("/jobs/{job_id}")
    def api_get_job(job_id: str, since: int = Query(default=0)):
        job = runner.require(job_id)
        return job.patch(since=since)

    @router.post("/jobs/{job_id}/stop")
    def api_stop_job(job_id: str):
        job = runner.require(job_id)
        job.request_stop()
        return {"ok": True}

    # ── 專案 CRUD ──
    @router.get("/projects")
    def api_list_projects():
        return {"projects": workspace.list_projects(_ws_dir())}

    @router.post("/projects")
    def api_create_project(body: dict = Body(default={})):
        title = str((body or {}).get("title") or "未命名看圖故事").strip()
        return workspace.create_project(_ws_dir(), title=title)

    @router.get("/projects/{pid}")
    def api_get_project(pid: str):
        try:
            return workspace.load_project(_ws_dir(), pid)
        except (ValueError, FileNotFoundError) as err:
            raise ApiError(404, str(err), "not_found")

    @router.patch("/projects/{pid}")
    def api_patch_project(pid: str, body: dict = Body(...)):
        try:
            return workspace.update_project(_ws_dir(), pid, body or {})
        except (ValueError, FileNotFoundError) as err:
            raise ApiError(404, str(err), "not_found")

    @router.delete("/projects/{pid}")
    def api_delete_project(pid: str):
        try:
            ok = workspace.delete_project(_ws_dir(), pid)
            return {"ok": ok}
        except ValueError as err:
            raise ApiError(400, str(err), "validation")

    # ── 圖片（與同名 .txt 提示詞檔）上傳（純二進位 body，無須 python-multipart 依賴） ──
    @router.post("/projects/{pid}/images")
    async def api_upload_images(pid: str, request: Request, filename: str = Query(default="")):
        ws = _ws_dir()
        try:
            workspace.load_project(ws, pid)
        except (ValueError, FileNotFoundError) as err:
            raise ApiError(404, str(err), "not_found")

        raw = await request.body()
        if not raw:
            raise ApiError(400, "上傳的檔案內容為空", "validation")
        hdr_name = unquote(request.headers.get("X-Filename") or "").strip()
        fname = filename.strip() or hdr_name or "image.png"

        # 若為同名 .txt 提示詞檔（最優先），直接解析並配對套用至對應圖片
        if Path(fname).suffix.lower() == ".txt":
            txt = raw.decode("utf-8-sig", errors="replace")
            parsed = meta_parser.parse_sidecar_text(txt)
            if not parsed:
                return {"added": [], "sidecar": False, "project": workspace.load_project(ws, pid)}
            res = workspace.attach_sidecar_text(ws, pid, fname, parsed)
            return {"added": [], "sidecar": True, "matched": res.get("matched", False), "project": res["project"]}

        entry = workspace.add_image(ws, pid, fname, raw)
        # 1. 最優先：檢查是否有先前一同拖入的同名 .txt 提示詞檔
        pending_sc = workspace.pop_pending_sidecar(ws, pid, fname)
        if pending_sc:
            res = workspace.attach_sidecar_text(ws, pid, fname, pending_sc)
            entry = res.get("image") or entry
        else:
            # 2. 次優先：讀取圖片內嵌 AI 生圖 META
            try:
                img_path = workspace.get_image_path(ws, pid, entry["id"])
                meta = meta_parser.parse_image_meta(img_path)
                if meta.get("has_meta"):
                    an = {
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
                    entry = workspace.update_image(ws, pid, entry["id"], {"analysis": an, "sync_prompt": True})
                else:
                    an = {
                        "source": "pending",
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
                    }
                    entry = workspace.update_image(ws, pid, entry["id"], {"analysis": an, "sync_prompt": False})
            except Exception:
                pass

        proj_after = workspace.load_project(ws, pid)
        if proj_after.get("auto_title"):
            suggested = workspace.suggest_title_from_image(entry.get("orig_name"), entry.get("analysis"))
            if suggested:
                proj_after = workspace.update_project(ws, pid, {"title": suggested, "auto_title": True})
        return {"added": [entry], "project": proj_after}

    @router.get("/projects/{pid}/images/{img_id}/file")
    def api_get_image_file(pid: str, img_id: str):
        try:
            p = workspace.get_image_path(_ws_dir(), pid, img_id)
            return FileResponse(str(p))
        except (ValueError, FileNotFoundError) as err:
            raise ApiError(404, str(err), "not_found")

    @router.patch("/projects/{pid}/images/{img_id}")
    def api_patch_image(pid: str, img_id: str, body: dict = Body(...)):
        try:
            return workspace.update_image(_ws_dir(), pid, img_id, body or {})
        except (ValueError, FileNotFoundError) as err:
            raise ApiError(404, str(err), "not_found")

    @router.post("/projects/{pid}/images/reorder")
    def api_reorder_images(pid: str, body: dict = Body(...)):
        try:
            return workspace.reorder_images(_ws_dir(), pid, (body or {}).get("order") or [])
        except (ValueError, FileNotFoundError) as err:
            raise ApiError(404, str(err), "not_found")

    @router.delete("/projects/{pid}/images/{img_id}")
    def api_delete_image(pid: str, img_id: str):
        try:
            ok = workspace.delete_image(_ws_dir(), pid, img_id)
            return {"ok": ok}
        except (ValueError, FileNotFoundError) as err:
            raise ApiError(404, str(err), "not_found")

    # ── 圖片反推任務（支援單張或整組批次） ──
    @router.post("/projects/{pid}/analyze")
    def api_analyze_images(pid: str, body: dict = Body(default={})):
        ws = _ws_dir()
        mdir = _models_dir()
        try:
            proj = workspace.load_project(ws, pid)
        except (ValueError, FileNotFoundError) as err:
            raise ApiError(404, str(err), "not_found")

        image_id = (body or {}).get("image_id")
        engine = str((body or {}).get("engine") or "auto").strip().lower()
        prefer_meta = (body or {}).get("prefer_meta")
        vlm_mode = (body or {}).get("vlm_mode")
        targets = [img for img in (proj.get("images") or []) if (not image_id or img["id"] == image_id)]
        if not targets:
            raise ApiError(400, "沒有可解析的圖片", "validation")

        def _work(job):
            cfg = _load_cfg()
            done_count = 0
            for idx, img in enumerate(targets, start=1):
                job.checkpoint()
                job.set(note="解析第 %d/%d 張：%s" % (idx, len(targets), img.get("orig_name")), progress=(idx - 1, len(targets)))
                job.say("[%d/%d] 解析圖片：%s（引擎：%s）" % (idx, len(targets), img.get("orig_name"), engine))
                img_path = workspace.get_image_path(ws, pid, img["id"])
                try:
                    res = tagger.analyze_image(
                        img_path,
                        cfg,
                        mdir,
                        root=root_path,
                        engine=engine,
                        prefer_meta=prefer_meta,
                        vlm_mode=vlm_mode,
                    )
                except (tagger.TaggerError, llama_mgr.LlamaError, llm.LLMError) as err:
                    raise JobError("解析 %s 失敗：%s" % (img.get("orig_name"), err))
                workspace.update_image(ws, pid, img["id"], {"analysis": res, "sync_prompt": True})
                done_count += 1
                job.say("  → 來源：%s%s" % (res.get("source"), ("（分級：" + res["rating"] + "）") if res.get("rating") else ""))
            job.set(progress=(len(targets), len(targets)))
            return {"analyzed": done_count, "project": workspace.load_project(ws, pid)}

        job = runner.start(_work, kind="analyze:" + pid, title="反推圖片提示詞（%d 張）" % len(targets))
        return {"job_id": job.id, "job": job.summary()}

    # ── 小說生成任務 ──
    @router.post("/projects/{pid}/generate")
    def api_generate_story(pid: str, body: dict = Body(default={})):
        ws = _ws_dir()
        mdir = _models_dir()
        try:
            proj = workspace.load_project(ws, pid)
        except (ValueError, FileNotFoundError) as err:
            raise ApiError(404, str(err), "not_found")

        mode = str((body or {}).get("mode") or "write").strip().lower()
        provider_id = (body or {}).get("provider_id")
        revise_instruction = str((body or {}).get("revise_instruction") or "").strip()
        options = (body or {}).get("options") if isinstance((body or {}).get("options"), dict) else {}
        if "premise" in (body or {}):
            proj = workspace.update_project(ws, pid, {"premise": str((body or {}).get("premise") or "")})

        has_images = bool(proj.get("images") or [])
        has_text = bool(
            str(proj.get("premise") or "").strip()
            or str((options or {}).get("custom_instruction") or (proj.get("options") or {}).get("custom_instruction") or "").strip()
            or (mode in ("revise", "continue", "polish") and str(proj.get("story_draft") or "").strip())
        )
        if not has_images and not has_text:
            raise ApiError(400, "請先上傳圖片，或在「文字情境／故事構想」輸入一段文字", "validation")

        if options:
            proj = workspace.update_project(ws, pid, {"options": options})

        def _work(job):
            cfg = _load_cfg()
            cur = workspace.load_project(ws, pid)
            opts = {**(cur.get("options") or {}), **options}
            beat_sheet = str(cur.get("beat_sheet") or "")

            try:
                if mode == "beat_only" or (mode == "write" and len(cur.get("images") or []) >= 2 and opts.get("use_beat_sheet", True)):
                    job.set(note="階段 1/2：規劃角色統一表與分鏡節拍表…")
                    job.say("階段 1/2：規劃角色統一表與分鏡節拍表…")
                    beat_sheet = story_gen.generate_beat_sheet(
                        cur, cfg, mdir, root=root_path, provider_id=provider_id, options=opts
                    )
                    workspace.update_project(ws, pid, {"beat_sheet": beat_sheet})
                    if mode == "beat_only":
                        job.say("分鏡節拍表完成！")
                        return {"beat_sheet": beat_sheet, "project": workspace.load_project(ws, pid)}

                job.checkpoint()
                job.set(note="階段 2/2：呼叫模型撰寫故事…")
                job.say("階段 2/2：呼叫模型撰寫故事（模式：%s）…" % mode)
                res = story_gen.generate_story(
                    cur,
                    cfg,
                    mdir,
                    root=root_path,
                    provider_id=provider_id,
                    options=opts,
                    beat_sheet=beat_sheet,
                    mode=mode,
                    revise_instruction=revise_instruction,
                )
                text = res["text"]
                # 覆寫前自動保留上一版草稿快照
                if str(cur.get("story_draft") or "").strip():
                    label_map = {"write": "重新生成前", "revise": "改寫前", "polish": "潤飾前", "continue": "續寫前"}
                    workspace.snapshot_draft_version(ws, pid, label=label_map.get(mode, "更新前"))
                if mode == "continue" and str(cur.get("story_draft") or "").strip():
                    new_draft = str(cur.get("story_draft") or "").rstrip() + "\n\n" + text
                else:
                    new_draft = text
                patch_data = {"story_draft": new_draft}
                # 若專案仍是自動命名，順手把故事 # 標題同步成顯示名稱
                if cur.get("auto_title"):
                    heading = workspace.extract_story_heading(new_draft)
                    if heading:
                        patch_data["title"] = heading
                        patch_data["auto_title"] = False
                updated = workspace.update_project(ws, pid, patch_data)
                job.say("故事生成完成（尺度：%s，約 %d 字）" % (res["effective_rating"], len(new_draft)))
                return {"result": res, "project": updated}
            except (llama_mgr.LlamaError, llm.LLMError, ValueError) as err:
                raise JobError(str(err))

        job = runner.start(_work, kind="generate:" + pid, title="看圖生成小說（%s）" % mode)
        return {"job_id": job.id, "job": job.summary()}

    # ── 草稿歷史版本還原 ──
    @router.post("/projects/{pid}/versions/{ver_id}/restore")
    def api_restore_version(pid: str, ver_id: str):
        try:
            proj = workspace.restore_draft_version(_ws_dir(), pid, ver_id)
            return {"ok": True, "project": proj}
        except (ValueError, FileNotFoundError) as err:
            raise ApiError(404, str(err), "not_found")

    # ── 匯出 Markdown / TXT / 圖文 EPUB 3 ──
    @router.get("/projects/{pid}/export")
    def api_export(pid: str, fmt: str = Query(default="md"), with_images: bool = Query(default=True)):
        ws = _ws_dir()
        try:
            proj = workspace.load_project(ws, pid)
        except (ValueError, FileNotFoundError) as err:
            raise ApiError(404, str(err), "not_found")

        f = fmt.lower().strip()
        if f == "epub":
            try:
                fname, payload = export.export_epub(ws, pid, with_images=with_images)
            except ValueError as err:
                raise ApiError(400, str(err), "validation")
            return Response(
                content=payload,
                media_type="application/epub+zip",
                headers={"Content-Disposition": "attachment; filename*=UTF-8''%s" % quote(fname)},
            )

        title = proj.get("title") or "story"
        draft = str(proj.get("story_draft") or "").strip()
        if not draft:
            raise ApiError(400, "此專案尚未生成任何故事內容", "validation")

        ext = "txt" if f == "txt" else "md"
        filename = quote("%s.%s" % (export.safe_export_name(title), ext))
        return Response(
            content=draft.encode("utf-8"),
            media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename*=UTF-8''%s" % filename},
        )

    # ── 無 python-multipart 備援圖片上傳（直接送二進位 body） ──
    @router.post("/projects/{pid}/images/raw")
    async def api_upload_image_raw(pid: str, request: Request, filename: str = Query(default="image.png")):
        ws = _ws_dir()
        try:
            workspace.load_project(ws, pid)
        except (ValueError, FileNotFoundError) as err:
            raise ApiError(404, str(err), "not_found")
        raw = await request.body()
        if not raw:
            raise ApiError(400, "上傳的圖片內容為空", "validation")
        entry = workspace.add_image(ws, pid, filename, raw)
        try:
            img_path = workspace.get_image_path(ws, pid, entry["id"])
            meta = meta_parser.parse_image_meta(img_path)
            if meta.get("has_meta"):
                an = {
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
                entry = workspace.update_image(ws, pid, entry["id"], {"analysis": an, "sync_prompt": True})
        except Exception:
            pass
        return {"added": [entry], "project": workspace.load_project(ws, pid)}

    # ── 合併進 novel-studio 時：送入指定寫作書 candidates/ 候選稿（嚴禁覆寫 manuscript/） ──
    @router.post("/projects/{pid}/send-to-ns/{ns_book_id}")
    def api_send_to_ns(pid: str, ns_book_id: str, body: dict = Body(default={})):
        if not callable(get_ns_book_dir):
            raise ApiError(400, "目前為獨立運行模式，尚未掛載至 novel-studio 書庫", "not_integrated")
        try:
            ns_dir = get_ns_book_dir(ns_book_id)
            chapter_no = (body or {}).get("chapter_no")
            include_images = bool((body or {}).get("include_images", True))
            res = workspace.send_draft_to_ns_candidates(
                _ws_dir(), pid, ns_dir, chapter_no=chapter_no, include_images=include_images
            )
            return {"ok": True, **res}
        except (ValueError, FileNotFoundError) as err:
            raise ApiError(400, str(err), "send_failed")

    # ── 唯讀匯入 novel-studio 指定書籍的角色設定至角色小卡 ──
    @router.post("/projects/{pid}/import-ns-chars/{ns_book_id}")
    def api_import_ns_chars(pid: str, ns_book_id: str):
        if not callable(get_ns_book_dir):
            raise ApiError(400, "目前為獨立運行模式，尚未掛載至 novel-studio 書庫", "not_integrated")
        try:
            ns_dir = Path(get_ns_book_dir(ns_book_id)).resolve()
            char_dir = ns_dir / "bible" / "characters"
            if not char_dir.is_dir():
                raise ValueError("此書籍尚無 bible/characters/ 角色設定檔")
            lines = []
            for f in sorted(char_dir.glob("*.md"))[:20]:
                raw = f.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
                # 剝除 frontmatter
                if raw.startswith("---\n"):
                    end = raw.find("\n---\n", 4)
                    if end != -1:
                        raw = raw[end + 5:]
                title = f.stem
                summary = ""
                for ln in raw.splitlines():
                    s = ln.strip()
                    if not s:
                        continue
                    if s.startswith("# "):
                        title = s[2:].strip()
                    elif not s.startswith("#") and not summary:
                        summary = s[:80]
                lines.append("%s：%s" % (title, summary) if summary else title)
            if not lines:
                raise ValueError("bible/characters/ 內沒有角色設定檔")
            sheet = "\n".join(lines)
            proj = workspace.update_project(_ws_dir(), pid, {"character_sheet": sheet})
            return {"ok": True, "count": len(lines), "project": proj}
        except (ValueError, FileNotFoundError) as err:
            raise ApiError(400, str(err), "import_failed")

    return router
