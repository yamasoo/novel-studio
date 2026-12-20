# -*- coding: utf-8 -*-
"""場景沙盒 FastAPI APIRouter（prefix='/api/sandbox'）。

獨立掛載於主檔 app.py，比照 ntrans/ 與 picwrite/ 模式；
工作區隔離於 `<書庫>/_sandbox/<world_id>/`。
"""
import os
import sys
from pathlib import Path

from fastapi import APIRouter, Body, Request
from fastapi.concurrency import run_in_threadpool

_FEKIT_PY = str(Path(__file__).resolve().parent.parent / "vendor" / "fekit" / "py")
if _FEKIT_PY not in sys.path and Path(_FEKIT_PY).is_dir():
    sys.path.insert(0, _FEKIT_PY)

from fekit import ApiError  # noqa: E402

import json

from fastapi.responses import Response  # noqa: E402
from urllib.parse import quote  # noqa: E402

from studio import kb, llm_core, providers as studio_providers  # noqa: E402

from . import bridge, generator, prompts, publish, schema, simulator, templates, workspace


def build_router(
    root,
    get_library_dir,
    get_book_dir,
    *,
    get_shared_providers=None,
    get_provider_key=None,
):
    router = APIRouter(prefix="/api/sandbox", tags=["sandbox"])

    def _lib() -> str:
        return str(get_library_dir() or "").strip() if callable(get_library_dir) else ""

    def _provs() -> list[dict]:
        return list(get_shared_providers() or []) if callable(get_shared_providers) else []

    def _key(prov: dict) -> str:
        if callable(get_provider_key):
            try:
                return str(get_provider_key(prov) or "")
            except Exception:
                return ""
        try:
            return str(studio_providers.api_key(str(root), prov) or "")
        except Exception:
            return ""

    def _wrap(fn):
        try:
            return fn()
        except workspace.SandboxError as err:
            raise ApiError(400, str(err))
        except llm_core.LLMError as err:
            raise ApiError(502, "模型呼叫失敗：" + str(err))
        except ValueError as err:
            raise ApiError(400, str(err))

    @router.get("/health")
    def health():
        provs = [
            {"id": c["id"], "name": c["name"], "type": c.get("type") or "", "unset": bool(c.get("unset"))}
            for c in studio_providers.choices(_provs())
            if c.get("type") != "claude_code"
        ]
        return {
            "ok": True,
            "genres": schema.GENRE_MODULES,
            "prompts": prompts.list_prompt_options(_lib()),
            "providers": provs,
        }

    @router.get("/books")
    def list_books():
        lib = _lib()
        if not lib or not os.path.isdir(lib):
            return {"books": []}
        out = []
        for name in sorted(os.listdir(lib)):
            if name.startswith("_") or name.startswith("."):
                continue
            d = os.path.join(lib, name)
            if os.path.isdir(d) and (os.path.isfile(os.path.join(d, "book.json")) or os.path.isdir(os.path.join(d, "bible"))):
                title = name
                meta_path = os.path.join(d, "book.json")
                if os.path.isfile(meta_path):
                    try:
                        with open(meta_path, encoding="utf-8") as f:
                            info = json.load(f)
                        if isinstance(info, dict) and info.get("title"):
                            title = info["title"]
                    except Exception:
                        pass
                out.append({"id": name, "title": title})
        return {"books": out}

    @router.get("/books/{book_id}/chapters")
    def list_chapters(book_id: str):
        bdir = get_book_dir(book_id) if callable(get_book_dir) else os.path.join(_lib(), book_id)
        return {"chapters": _wrap(lambda: bridge.list_book_chapters(bdir, book_id))}

    @router.get("/books/{book_id}/chapter")
    def get_chapter(book_id: str, zone: str = "manuscript", file: str = "", tail: int = 0):
        bdir = get_book_dir(book_id) if callable(get_book_dir) else os.path.join(_lib(), book_id)
        return _wrap(lambda: bridge.read_book_chapter(bdir, book_id, zone, file, tail_chars=tail))

    @router.get("/worlds")
    def list_worlds():
        return {"worlds": _wrap(lambda: workspace.list_worlds(_lib()))}

    @router.post("/worlds")
    def create_world(body: dict = Body(...)):
        meta = _wrap(lambda: workspace.create_world(
            _lib(),
            body.get("title") or "",
            genres=body.get("genres"),
            calendar=body.get("calendar") or "通用曆",
            current_time=body.get("current_time") or "第1年",
            source_book_id=body.get("source_book_id") or "",
            world_id=body.get("id") or "",
        ))
        return {"world": meta}

    @router.get("/worlds/{world_id}")
    def get_world(world_id: str):
        return _wrap(lambda: workspace.load_world(_lib(), world_id))

    @router.put("/worlds/{world_id}")
    def update_world(world_id: str, body: dict = Body(...)):
        meta = _wrap(lambda: workspace.save_world_meta(_lib(), world_id, body))
        return {"meta": meta}

    @router.delete("/worlds/{world_id}")
    def remove_world(world_id: str):
        return _wrap(lambda: workspace.delete_world(_lib(), world_id))

    @router.delete("/worlds/{world_id}/runs/{run_id}")
    def remove_run(world_id: str, run_id: str):
        return _wrap(lambda: workspace.delete_run(_lib(), world_id, run_id))

    @router.get("/shared-styles")
    def list_shared_styles():
        def _do():
            from studio import layout, shared
            d = os.path.join(shared.shared_dir(_lib(), create=False), layout.SHARED_STYLES)
            if not os.path.isdir(d):
                return {"items": []}
            items = []
            for fname in sorted(os.listdir(d)):
                if not fname.endswith(".md") or fname.startswith("_"):
                    continue
                items.append(fname[:-3])
            return {"items": items}
        return _wrap(_do)

    @router.post("/worlds/{world_id}/style/apply-shared")
    def apply_shared_style(world_id: str, body: dict = Body(...)):
        def _do():
            from studio import layout, project, shared
            name = str(body.get("name") or "").strip()
            if not name:
                raise workspace.SandboxError("請選擇要套用的共用文風。")
            safe_name = shared._name_ok(name)
            src = os.path.join(shared.shared_dir(_lib(), create=False), layout.SHARED_STYLES, safe_name + ".md")
            if not os.path.isfile(src):
                raise workspace.SandboxError("找不到共用文風：%s" % safe_name)
            text = project.read_text(src)
            workspace.save_style(_lib(), world_id, text)
            return {"name": safe_name, "style": text}
        return _wrap(_do)

    @router.post("/worlds/{world_id}/characters")
    def upsert_character(world_id: str, body: dict = Body(...)):
        char = _wrap(lambda: workspace.save_character(_lib(), world_id, body))
        return {"character": char}

    @router.delete("/worlds/{world_id}/characters/{char_id}")
    def remove_character(world_id: str, char_id: str):
        _wrap(lambda: workspace.delete_character(_lib(), world_id, char_id))
        return {"ok": True}

    @router.post("/worlds/{world_id}/factions")
    def upsert_faction(world_id: str, body: dict = Body(...)):
        fac = _wrap(lambda: workspace.save_faction(_lib(), world_id, body))
        return {"faction": fac}

    @router.put("/worlds/{world_id}/graph")
    def save_graph(world_id: str, body: dict = Body(...)):
        graph = _wrap(lambda: workspace.save_graph(_lib(), world_id, body))
        return {"graph": graph}

    @router.put("/worlds/{world_id}/tracking/{table_name}")
    def save_tracking(world_id: str, table_name: str, body: dict = Body(...)):
        data = _wrap(lambda: workspace.save_tracking(_lib(), world_id, table_name, body))
        return {"data": data}

    @router.post("/worlds/{world_id}/import-book")
    def import_book(world_id: str, body: dict = Body(...)):
        book_id = str(body.get("book_id") or "").strip()
        if not book_id:
            raise ApiError(400, "請選擇要匯入的主區書本。")
        bdir = get_book_dir(book_id) if callable(get_book_dir) else os.path.join(_lib(), book_id)
        summary = _wrap(lambda: bridge.import_from_book(_lib(), world_id, bdir, book_id))
        return {"summary": summary}

    @router.post("/worlds/{world_id}/snapshots")
    def create_snapshot(world_id: str, body: dict = Body(default={})):
        snap = _wrap(lambda: workspace.create_snapshot(_lib(), world_id, label=str((body or {}).get("label") or "")))
        return {"snapshot": snap}

    @router.post("/worlds/{world_id}/runs")
    def create_run(world_id: str, body: dict = Body(...)):
        run = _wrap(lambda: workspace.create_run(_lib(), world_id, body))
        return {"run": run}

    @router.get("/worlds/{world_id}/runs/{run_id}")
    def get_run(world_id: str, run_id: str):
        return {"run": _wrap(lambda: workspace.load_run(_lib(), world_id, run_id))}

    @router.post("/worlds/{world_id}/runs/{run_id}/prompt-preview")
    def preview_prompt(world_id: str, run_id: str, body: dict = Body(default={})):
        def _do():
            w = workspace.load_world(_lib(), world_id)
            r = workspace.load_run(_lib(), world_id, run_id)
            cfg = body.get("prompt_config") if isinstance(body, dict) else None
            return prompts.build_system_prompt(w, r, cfg, library_dir=_lib())
        return {"system_prompt": _wrap(_do)}

    @router.post("/worlds/{world_id}/runs/{run_id}/turn")
    def run_turn(world_id: str, run_id: str, body: dict = Body(...)):
        def _do():
            return simulator.run_turn(
                _lib(),
                world_id,
                run_id,
                body.get("input") or "",
                providers_list=_provs(),
                get_api_key=_key,
                provider_id=str(body.get("provider_id") or ""),
                prompt_config=body.get("prompt_config") if isinstance(body.get("prompt_config"), dict) else None,
                speaker=str(body.get("speaker") or "作者／導演"),
                home=str(root),
            )
        return {"run": _wrap(_do)}

    @router.post("/worlds/{world_id}/runs/{run_id}/fork")
    def fork_run(world_id: str, run_id: str, body: dict = Body(...)):
        turn_index = int(body.get("turn_index") if body.get("turn_index") is not None else 0)
        new_title = str(body.get("title") or "").strip()
        forked = _wrap(lambda: workspace.fork_run(_lib(), world_id, run_id, turn_index, new_title=new_title))
        return {"run": forked}

    @router.post("/worlds/{world_id}/runs/{run_id}/extract-delta")
    def extract_delta(world_id: str, run_id: str, body: dict = Body(default={})):
        def _do():
            return simulator.extract_delta_draft(
                _lib(),
                world_id,
                run_id,
                providers_list=_provs(),
                get_api_key=_key,
                provider_id=str((body or {}).get("provider_id") or ""),
                home=str(root),
            )
        return {"delta_draft": _wrap(_do)}

    @router.post("/worlds/{world_id}/runs/{run_id}/apply-delta")
    def apply_delta(world_id: str, run_id: str, body: dict = Body(default={})):
        def _do():
            w = workspace.load_world(_lib(), world_id)
            run = workspace.load_run(_lib(), world_id, run_id)
            draft = (body or {}).get("delta") if isinstance((body or {}).get("delta"), dict) else run.get("delta_draft")
            if not isinstance(draft, dict):
                raise workspace.SandboxError("目前沒有可套用的變動草稿。")
            # 1. 套用角色移動
            chars_by_id = {c["id"]: c for c in w.get("characters") or []}
            for mv in draft.get("location_changes") or []:
                cid = str(mv.get("character_id") or "").strip()
                to_loc = str(mv.get("to") or "").strip()
                if cid in chars_by_id and to_loc:
                    chars_by_id[cid]["location_id"] = to_loc
                    workspace.save_character(_lib(), world_id, chars_by_id[cid])
            # 2. 套用新情報
            new_k = draft.get("new_knowledge") or []
            if new_k:
                kdata = dict(w.get("knowledge") or {"items": []})
                items = list(kdata.get("items") or [])
                for nk in new_k:
                    if isinstance(nk, dict) and str(nk.get("fact") or "").strip():
                        items.append({"fact": str(nk["fact"]).strip(), "known_by": nk.get("known_by") or []})
                workspace.save_tracking(_lib(), world_id, "knowledge", {"items": items})
            # 3. 套用關係變化
            rel_ch = draft.get("relation_changes") or []
            if rel_ch:
                rdata = dict(w.get("relations") or schema.default_relations_table())
                items = list(rdata.get("items") or [])
                for rc in rel_ch:
                    if isinstance(rc, dict) and rc.get("who") and rc.get("toward"):
                        items.append({
                            "who": str(rc.get("who")),
                            "toward": str(rc.get("toward")),
                            "attitude": str(rc.get("attitude") or ""),
                            "note": str(rc.get("note") or ""),
                        })
                rdata["items"] = items
                workspace.save_tracking(_lib(), world_id, "relations", rdata)
            # 4. 套用危機時鐘推進
            ticks = draft.get("clock_ticks") or []
            if ticks:
                cdata = dict(w.get("clocks") or {"items": []})
                citems = list(cdata.get("items") or [])
                by_id = {c.get("id"): c for c in citems}
                for tk in ticks:
                    cid = str(tk.get("clock_id") or "").strip()
                    if cid in by_id:
                        delta_v = int(tk.get("delta") or 1)
                        by_id[cid]["progress"] = max(0, min(int(by_id[cid].get("max") or 4), int(by_id[cid].get("progress") or 0) + delta_v))
                workspace.save_tracking(_lib(), world_id, "clocks", {"items": citems})
            # 5. 新增時間線事件
            tl_ev = str(draft.get("timeline_event") or "").strip()
            if tl_ev:
                tdata = dict(w.get("timeline") or schema.default_timeline_table())
                items = list(tdata.get("items") or [])
                items.append({
                    "story_time": (w.get("meta") or {}).get("current_time") or "",
                    "actual_event": tl_ev,
                    "related_characters": "、".join(run.get("participants") or []),
                    "source": "sandbox:" + run_id,
                })
                tdata["items"] = items
                workspace.save_tracking(_lib(), world_id, "timeline", tdata)
            run["delta_draft"] = None
            workspace.save_run(_lib(), world_id, run)
            return workspace.load_world(_lib(), world_id)

        return {"world": _wrap(_do)}

    @router.post("/worlds/{world_id}/runs/{run_id}/export-book")
    def export_book(world_id: str, run_id: str, body: dict = Body(...)):
        book_id = str(body.get("book_id") or "").strip()
        zone = str(body.get("zone") or "drafts").strip()
        export_mode = str(body.get("export_mode") or "full").strip()
        if not book_id:
            raise ApiError(400, "請選擇目標主區書本。")
        bdir = get_book_dir(book_id) if callable(get_book_dir) else os.path.join(_lib(), book_id)
        return _wrap(lambda: bridge.export_run_to_book(_lib(), world_id, run_id, bdir, target_zone=zone, export_mode=export_mode))

    # ── Phase 2：主書庫一鍵送到沙盒 & 候選稿 Diff／備份回寫 ──
    @router.post("/books/{book_id}/open-chapter")
    def open_chapter_in_sandbox(book_id: str, body: dict = Body(...)):
        def _do():
            bdir = get_book_dir(book_id) if callable(get_book_dir) else os.path.join(_lib(), book_id)
            zone = str(body.get("zone") or "manuscript").strip().lower()
            rel_file = str(body.get("file") or "").strip()
            mode = str(body.get("mode") or "rewrite").strip().lower()
            if mode not in ("continue", "rewrite"):
                mode = "rewrite"
            book_title = str(body.get("book_title") or "").strip()
            if not book_title:
                bp = os.path.join(bdir, "book.json")
                if os.path.isfile(bp):
                    try:
                        with open(bp, encoding="utf-8") as f:
                            info = json.load(f)
                        if isinstance(info, dict) and info.get("title"):
                            book_title = str(info["title"])
                    except Exception:
                        pass
            wmeta = bridge.ensure_world_for_book(_lib(), bdir, book_id, book_title=book_title)
            wid = wmeta["id"]
            tail_limit = 4000 if mode == "continue" else 0
            loaded = bridge.read_book_chapter(bdir, book_id, zone, rel_file, tail_chars=tail_limit)

            source_chapter = {
                "book_id": book_id,
                "zone": loaded["zone"],
                "rel_file": loaded["rel_file"],
                "title": loaded["title"],
                "mode": mode,
            }
            tpl_id = "chapter_continue" if mode == "continue" else "chapter_rewrite"
            custom_sys = ""
            try:
                tpl = templates.get_template(_lib(), tpl_id)
                custom_sys = tpl.get("body") or ""
            except Exception:
                pass
            prompt_cfg = {
                "option_mode": "interactive" if mode == "continue" else "none",
                "system_prompt_mode": "append",
                "custom_system": custom_sys,
            }
            if mode == "continue":
                scene_brief = (
                    "【接續單章（唯讀載入）】%s（%s／%s）\n以下為前情內容，請直接接續章尾展開後續推演：\n\n%s"
                    % (loaded["title"], loaded["zone_label"], loaded["rel_file"], loaded["text"])
                )
                init_turns = []
                title = "續演｜" + loaded["title"]
            else:
                scene_brief = (
                    "【改寫／分歧模式】來源單章：%s（%s／%s）\n目標：請依導演指示改寫或重演此章節，輸出結果不會直接更動主書庫正文。"
                    % (loaded["title"], loaded["zone_label"], loaded["rel_file"])
                )
                init_turns = [{
                    "role": "user",
                    "speaker": "原章節參考（唯讀）",
                    "content": "【%s】\n\n%s" % (loaded["title"], loaded["text"]),
                }]
                title = "改寫｜" + loaded["title"]

            run = workspace.create_run(_lib(), wid, {
                "title": title,
                "scene_brief": scene_brief,
                "source_chapter": source_chapter,
                "turns": init_turns,
                "prompt_config": prompt_cfg,
            })
            return {"world_id": wid, "run_id": run["id"], "run": run}
        return _wrap(_do)

    @router.get("/books/{book_id}/sandbox-candidates")
    def list_book_sandbox_candidates(book_id: str):
        bdir = get_book_dir(book_id) if callable(get_book_dir) else os.path.join(_lib(), book_id)
        return {"items": _wrap(lambda: bridge.list_sandbox_candidates(bdir, book_id))}

    @router.post("/books/{book_id}/candidates/diff")
    def diff_sandbox_candidate(book_id: str, body: dict = Body(...)):
        bdir = get_book_dir(book_id) if callable(get_book_dir) else os.path.join(_lib(), book_id)
        return _wrap(lambda: bridge.diff_chapter_with_candidate(
            bdir,
            str(body.get("origin_zone") or "manuscript"),
            str(body.get("origin_file") or ""),
            str(body.get("cand_zone") or "candidates"),
            str(body.get("cand_file") or ""),
        ))

    @router.post("/books/{book_id}/candidates/apply")
    def apply_sandbox_candidate(book_id: str, body: dict = Body(...)):
        bdir = get_book_dir(book_id) if callable(get_book_dir) else os.path.join(_lib(), book_id)
        return _wrap(lambda: bridge.apply_candidate_to_chapter(
            bdir,
            str(body.get("origin_zone") or "manuscript"),
            str(body.get("origin_file") or ""),
            str(body.get("cand_zone") or "candidates"),
            str(body.get("cand_file") or ""),
            mode=str(body.get("mode") or "replace"),
        ))

    # ── Phase 3：整合 picwrite 產出工具（Pixiv 標籤/封面 Prompt 與 EPUB 3 匯出） ──
    @router.post("/worlds/{world_id}/runs/{run_id}/pixiv-meta")
    def generate_pixiv_meta_endpoint(world_id: str, run_id: str, body: dict = Body(default={})):
        return _wrap(lambda: publish.generate_pixiv_meta(
            _lib(),
            world_id,
            run_id,
            providers_list=_provs(),
            get_api_key=_key,
            provider_id=str((body or {}).get("provider_id") or ""),
            home=str(root),
        ))

    @router.get("/worlds/{world_id}/runs/{run_id}/export-epub")
    def export_run_epub_endpoint(world_id: str, run_id: str):
        fname, data = _wrap(lambda: publish.export_run_epub(_lib(), world_id, run_id))
        return Response(
            content=data,
            media_type="application/epub+zip",
            headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(fname)},
        )

    # ── Editable Markdown Prompt 模板庫（<書庫>/_sandbox/_templates/*.md） ──
    @router.get("/templates")
    def list_templates():
        return {"templates": _wrap(lambda: templates.list_templates(_lib()))}

    @router.get("/templates/{template_id}")
    def get_template(template_id: str):
        return {"template": _wrap(lambda: templates.get_template(_lib(), template_id))}

    @router.put("/templates/{template_id}")
    def save_template(template_id: str, body: dict = Body(...)):
        content = str((body or {}).get("raw") or (body or {}).get("content") or "")
        return {"template": _wrap(lambda: templates.save_template(_lib(), template_id, content))}

    @router.delete("/templates/{template_id}")
    def delete_template(template_id: str):
        return _wrap(lambda: templates.delete_template(_lib(), template_id))

    # ── 沙盒知識庫掛載（重用 studio.kb，可建世界 KB 或借用主區書本 KB） ──
    @router.get("/worlds/{world_id}/kb")
    def world_kb_list(world_id: str):
        def _do():
            wdir = workspace.safe_world_dir(_lib(), world_id)
            return {
                "items": kb.list_all(wdir),
                "cs_kbs": kb.list_cs_kbs(),
                "supported_ext": sorted(kb.SUPPORTED),
            }
        return _wrap(_do)

    @router.post("/worlds/{world_id}/kb")
    def world_kb_create(world_id: str, body: dict = Body(...)):
        def _do():
            wdir = workspace.safe_world_dir(_lib(), world_id)
            try:
                return {"kb": kb.create(wdir, body.get("name", ""), body.get("description", ""))}
            except kb.KBError as err:
                raise workspace.SandboxError(str(err))
        return _wrap(_do)

    @router.post("/worlds/{world_id}/kb/{kb_id}/upload")
    async def world_kb_upload(world_id: str, kb_id: str, req: Request):
        filename = req.headers.get("X-Filename") or "upload.txt"
        data = await req.body()
        def _do():
            wdir = workspace.safe_world_dir(_lib(), world_id)
            try:
                name = kb.add_upload(wdir, kb_id, filename, data)
                return {"name": name, "size": len(data)}
            except kb.KBError as err:
                raise workspace.SandboxError(str(err))
        return _wrap(_do)

    @router.post("/worlds/{world_id}/kb/{kb_id}/index")
    async def world_kb_index(world_id: str, kb_id: str, body: dict = Body(default={})):
        full = bool((body or {}).get("full"))
        def _do():
            wdir = workspace.safe_world_dir(_lib(), world_id)
            try:
                return kb.build_index(wdir, kb_id, full)
            except kb.KBError as err:
                raise workspace.SandboxError(str(err))
        return {"stats": await run_in_threadpool(lambda: _wrap(_do))}

    @router.delete("/worlds/{world_id}/kb/{kb_id}")
    def world_kb_delete(world_id: str, kb_id: str):
        def _do():
            wdir = workspace.safe_world_dir(_lib(), world_id)
            try:
                kb.delete(wdir, kb_id)
                return {"ok": True}
            except kb.KBError as err:
                raise workspace.SandboxError(str(err))
        return _wrap(_do)

    @router.get("/worlds/{world_id}/kb/search")
    def world_kb_search(world_id: str, q: str = "", ids: str = "", k: int = 5):
        def _do():
            wdir = workspace.safe_world_dir(_lib(), world_id)
            kb_ids = [x for x in ids.split(",") if x] or None
            return {"hits": kb.search(wdir, q, top_k=k, kb_ids=kb_ids, only_enabled=False)}
        return _wrap(_do)

    # ── AI 世界圖譜／資產與人物／秘密生成（可選搭配知識庫檢索） ──
    @router.post("/worlds/{world_id}/ai-generate-world")
    def ai_generate_world(world_id: str, body: dict = Body(default={})):
        def _do():
            premise = str((body or {}).get("premise") or "")
            kb_source = str((body or {}).get("kb_source") or "world")
            book_id = str((body or {}).get("book_id") or "")
            kb_ids = (body or {}).get("kb_ids") or None
            bdir = get_book_dir(book_id) if (book_id and callable(get_book_dir)) else ""
            ctx_text = ""
            if (body or {}).get("use_kb", False):
                ctx_text = generator.collect_kb_context(
                    _lib(), world_id, premise,
                    kb_source=kb_source, book_id=book_id, book_dir=bdir, kb_ids=kb_ids,
                )
            return generator.generate_world_graph(
                _lib(), world_id, premise,
                kb_context=ctx_text,
                apply_changes=bool((body or {}).get("apply", True)),
                providers_list=_provs(),
                get_api_key=_key,
                provider_id=str((body or {}).get("provider_id") or ""),
                home=str(root),
            )
        return _wrap(_do)

    @router.post("/worlds/{world_id}/ai-generate-characters")
    def ai_generate_characters(world_id: str, body: dict = Body(default={})):
        def _do():
            premise = str((body or {}).get("premise") or "")
            kb_source = str((body or {}).get("kb_source") or "world")
            book_id = str((body or {}).get("book_id") or "")
            kb_ids = (body or {}).get("kb_ids") or None
            bdir = get_book_dir(book_id) if (book_id and callable(get_book_dir)) else ""
            ctx_text = ""
            if (body or {}).get("use_kb", False):
                ctx_text = generator.collect_kb_context(
                    _lib(), world_id, premise,
                    kb_source=kb_source, book_id=book_id, book_dir=bdir, kb_ids=kb_ids,
                )
            return generator.generate_characters_and_secrets(
                _lib(), world_id, premise,
                kb_context=ctx_text,
                apply_changes=bool((body or {}).get("apply", True)),
                providers_list=_provs(),
                get_api_key=_key,
                provider_id=str((body or {}).get("provider_id") or ""),
                home=str(root),
            )
        return _wrap(_do)

    return router
