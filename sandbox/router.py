# -*- coding: utf-8 -*-
"""場景沙盒 FastAPI APIRouter（prefix='/api/sandbox'）。

獨立掛載於主檔 app.py，比照 ntrans/ 與 picwrite/ 模式；
工作區隔離於 `<書庫>/_sandbox/<world_id>/`。
"""
import os
import sys
from pathlib import Path

from fastapi import APIRouter, Body

_FEKIT_PY = str(Path(__file__).resolve().parent.parent / "vendor" / "fekit" / "py")
if _FEKIT_PY not in sys.path and Path(_FEKIT_PY).is_dir():
    sys.path.insert(0, _FEKIT_PY)

from fekit import ApiError  # noqa: E402

import json

from studio import providers as studio_providers  # noqa: E402

from . import bridge, prompts, schema, simulator, workspace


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
        pid = str(prov.get("key_id") or prov.get("id") or "")
        if not pid:
            return ""
        try:
            from studio import vault
            return str(vault.get("provider:" + pid) or "")
        except Exception:
            return ""

    def _wrap(fn):
        try:
            return fn()
        except workspace.SandboxError as err:
            raise ApiError(str(err), status=400)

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
            "prompts": prompts.list_prompt_options(),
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
            raise ApiError("請選擇要匯入的主區書本。", status=400)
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
            return prompts.build_system_prompt(w, r, cfg)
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
        if not book_id:
            raise ApiError("請選擇目標主區書本。", status=400)
        bdir = get_book_dir(book_id) if callable(get_book_dir) else os.path.join(_lib(), book_id)
        return _wrap(lambda: bridge.export_run_to_book(_lib(), world_id, run_id, bdir, target_zone=zone))

    return router
