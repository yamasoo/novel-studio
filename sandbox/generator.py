# -*- coding: utf-8 -*-
"""場景沙盒 AI 世界圖譜／人物／秘密生成器（支援從文字發想或掛載的知識庫 KB 萃取）。"""
import json
import os
import re

from studio import kb

from . import schema, simulator, workspace


def collect_kb_context(
    library_dir: str,
    world_id: str,
    query: str,
    *,
    kb_source: str = "world",
    book_id: str = "",
    book_dir: str = "",
    kb_ids: list[str] | None = None,
    top_k: int = 8,
) -> str:
    """從沙盒世界自己的 KB 或主區某本書的 KB 檢索背景片段。"""
    q = str(query or "").strip() or "世界 勢力 地點 人物 秘密 規則"
    target_dir = ""
    if kb_source == "book" and book_dir and os.path.isdir(book_dir):
        target_dir = book_dir
    else:
        target_dir = workspace.safe_world_dir(library_dir, world_id)
    try:
        hits = kb.search(target_dir, q, top_k=top_k, kb_ids=kb_ids or None, only_enabled=False)
    except Exception:
        return ""
    if not hits:
        return ""
    lines = []
    for i, h in enumerate(hits, 1):
        title = str(h.get("source") or h.get("title") or ("片段%d" % i))
        text = str(h.get("text") or "").strip()[:500]
        if text:
            lines.append("[%d] %s：%s" % (i, title, text))
    return "\n\n".join(lines)


def _extract_json(raw: str) -> dict:
    m = re.search(r"\{[\s\S]*\}", str(raw or ""))
    if not m:
        raise workspace.SandboxError("模型未回傳可解析的 JSON 結構，請再試一次或更換模型。")
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError as err:
        raise workspace.SandboxError("JSON 解析失敗：%s" % err)


def generate_world_graph(
    library_dir: str,
    world_id: str,
    premise: str,
    *,
    kb_context: str = "",
    apply_changes: bool = True,
    providers_list: list[dict] | None = None,
    get_api_key=None,
    provider_id: str = "",
    home: str = "",
    llm_caller=None,
) -> dict:
    """依世界概念或知識庫內容，AI 生成地理節點、路線、勢力、危機時鐘與世界硬規則。"""
    world = workspace.load_world(library_dir, world_id)
    genres = ", ".join((world.get("meta") or {}).get("genres") or ["military"])
    sys_msg = (
        "你是專業的小說世界架構師。請根據使用者提供的構想與參考資料，輸出單一合法 JSON 物件（不要 markdown 說明），格式如下：\n"
        '{"rules": "3-6 條精簡世界硬規則（Markdown 條列）", '
        '"nodes": [{"id": "english-slug", "name": "地點中文名", "owner_faction": "勢力id", "traits": ["特性1","特性2"], "description": "簡述"}], '
        '"routes": [{"from": "node-id-a", "to": "node-id-b", "travel_time": "3日", "comm_delay": "2小時", "is_supply_line": true, "conditions": ""}], '
        '"factions": [{"id": "english-slug", "name": "勢力中文名", "resources": "核心資源", "body": "簡述"}], '
        '"clocks": [{"id": "CLK01", "title": "危機時鐘標題", "progress": 0, "max": 4, "trigger": "滿格觸發後果"}]}\n'
        "規範：node id / faction id 一律使用小寫英文連字號；生成 4~6 個彼此相連的地點節點、4~7 條路線、2~3 個勢力與 2 個危機時鐘。"
    )
    user_msg = "世界題材模組：%s\n現有世界名稱：%s\n\n使用者構想：\n%s\n%s" % (
        genres,
        (world.get("meta") or {}).get("title") or world_id,
        str(premise or "").strip() or "請依現有世界名稱與參考資料生成核心圖譜。",
        ("\n參考知識庫片段：\n" + kb_context) if kb_context else "",
    )
    messages = [{"role": "system", "content": sys_msg}, {"role": "user", "content": user_msg}]

    if callable(llm_caller):
        raw = str(llm_caller(messages, {}) or "")
    else:
        prov = simulator._resolve_provider(providers_list or [], provider_id=provider_id)
        api_key = str(get_api_key(prov) or "") if callable(get_api_key) else ""
        raw = simulator._call_llm(prov, messages, api_key, temperature=0.5, max_tokens=2048, stage="structured", home=home)

    data = _extract_json(raw)
    result = {"nodes": 0, "routes": 0, "factions": 0, "clocks": 0, "rules_updated": False, "draft": data}

    if apply_changes:
        if data.get("rules"):
            workspace.save_world_meta(library_dir, world_id, {"rules": str(data["rules"]).strip()})
            result["rules_updated"] = True
        for f in data.get("factions") or []:
            if isinstance(f, dict) and (f.get("name") or f.get("id")):
                workspace.save_faction(library_dir, world_id, {
                    "id": schema.safe_slug(f.get("id") or f.get("name"), "fac"),
                    "name": f.get("name") or f.get("id"),
                    "resources": f.get("resources") or "",
                    "body": f.get("body") or "",
                })
                result["factions"] += 1
        nodes_in = [n for n in (data.get("nodes") or []) if isinstance(n, dict) and (n.get("name") or n.get("id"))]
        routes_in = [r for r in (data.get("routes") or []) if isinstance(r, dict) and r.get("from") and r.get("to")]
        if nodes_in:
            norm_nodes = []
            for i, n in enumerate(nodes_in):
                nid = schema.safe_slug(n.get("id") or n.get("name"), "loc-%d" % (i + 1))
                norm_nodes.append(schema.normalize_node({
                    "id": nid,
                    "name": n.get("name") or nid,
                    "pos": {"x": 110 + (i % 3) * 260, "y": 90 + (i // 3) * 160},
                    "owner_faction": schema.safe_slug(n.get("owner_faction"), "") if n.get("owner_faction") else "",
                    "traits": n.get("traits") or [],
                    "description": n.get("description") or "",
                }, i))
            valid_ids = {n["id"] for n in norm_nodes}
            norm_routes = []
            for r in routes_in:
                fa = schema.safe_slug(r.get("from"), "")
                tb = schema.safe_slug(r.get("to"), "")
                if fa in valid_ids and tb in valid_ids and fa != tb:
                    norm_routes.append(schema.normalize_route({
                        "from": fa, "to": tb,
                        "travel_time": r.get("travel_time") or "2日",
                        "comm_delay": r.get("comm_delay") or "",
                        "is_supply_line": bool(r.get("is_supply_line", False)),
                        "conditions": r.get("conditions") or "",
                    }))
            workspace.save_graph(library_dir, world_id, {"nodes": norm_nodes, "routes": norm_routes})
            result["nodes"] = len(norm_nodes)
            result["routes"] = len(norm_routes)
        clocks_in = [c for c in (data.get("clocks") or []) if isinstance(c, dict) and c.get("title")]
        if clocks_in:
            existing = list((world.get("clocks") or {}).get("items") or [])
            for c in clocks_in:
                existing.append(schema.normalize_clock(c, len(existing)))
            workspace.save_tracking(library_dir, world_id, "clocks", {"items": existing})
            result["clocks"] = len(clocks_in)

    return result


def generate_characters_and_secrets(
    library_dir: str,
    world_id: str,
    premise: str,
    *,
    kb_context: str = "",
    apply_changes: bool = True,
    providers_list: list[dict] | None = None,
    get_api_key=None,
    provider_id: str = "",
    home: str = "",
    llm_caller=None,
) -> dict:
    """依構想或知識庫內容，AI 生成人物卡片、人物關係與秘密情報（情報隔離）。"""
    world = workspace.load_world(library_dir, world_id)
    factions = ", ".join(f.get("id") for f in world.get("factions") or [])
    locs = ", ".join(n.get("id") for n in (world.get("graph") or {}).get("nodes") or [])
    sys_msg = (
        "你是擅長人物立體化與情報戲劇張力的編劇。請輸出單一合法 JSON 物件（不要 markdown 說明），格式如下：\n"
        '{"characters": [{"id": "english-slug", "name": "中文姓名", "faction_id": "", "location_id": "", '
        '"role": "protagonist|supporting|antagonist", "agenda": "當前目標與算計", "bottom_line": "絕對底線", '
        '"voice_anchor": "說話習慣與語氣", "body": "簡短背景與性格矛盾"}], '
        '"relations": [{"who": "char-id-a", "toward": "char-id-b", "attitude": "態度詞", "note": "關係重點"}], '
        '"secrets": [{"fact": "秘密情報內容", "known_by": ["char-id-a"]}]}\n'
        "規範：生成 4~6 位性格鮮明、避免工具人化的角色，3~6 條有張力的關係，以及 2~4 條只有少數人知曉的秘密情報。"
    )
    user_msg = "現有勢力 ID：%s\n現有地點 ID：%s\n\n構想／需求：\n%s\n%s" % (
        factions or "未定",
        locs or "未定",
        str(premise or "").strip() or "請依現有世界圖譜與參考資料建立核心人物與秘密情報。",
        ("\n參考知識庫片段：\n" + kb_context) if kb_context else "",
    )
    messages = [{"role": "system", "content": sys_msg}, {"role": "user", "content": user_msg}]

    if callable(llm_caller):
        raw = str(llm_caller(messages, {}) or "")
    else:
        prov = simulator._resolve_provider(providers_list or [], provider_id=provider_id)
        api_key = str(get_api_key(prov) or "") if callable(get_api_key) else ""
        raw = simulator._call_llm(prov, messages, api_key, temperature=0.6, max_tokens=2048, stage="structured", home=home)

    data = _extract_json(raw)
    result = {"characters": 0, "relations": 0, "secrets": 0, "draft": data}

    if apply_changes:
        for c in data.get("characters") or []:
            if isinstance(c, dict) and (c.get("name") or c.get("id")):
                workspace.save_character(library_dir, world_id, {
                    "id": schema.safe_slug(c.get("id") or c.get("name"), "char"),
                    "name": c.get("name") or c.get("id"),
                    "faction_id": schema.safe_slug(c.get("faction_id"), "") if c.get("faction_id") else "",
                    "location_id": schema.safe_slug(c.get("location_id"), "") if c.get("location_id") else "",
                    "role": c.get("role") or "supporting",
                    "agenda": c.get("agenda") or "",
                    "bottom_line": c.get("bottom_line") or "",
                    "voice_anchor": c.get("voice_anchor") or "",
                    "body": c.get("body") or "",
                })
                result["characters"] += 1
        rel_in = [r for r in (data.get("relations") or []) if isinstance(r, dict) and r.get("who") and r.get("toward")]
        if rel_in:
            rdata = dict(world.get("relations") or schema.default_relations_table())
            items = list(rdata.get("items") or [])
            for r in rel_in:
                items.append({
                    "who": str(r["who"]),
                    "toward": str(r["toward"]),
                    "attitude": str(r.get("attitude") or ""),
                    "note": str(r.get("note") or ""),
                })
            rdata["items"] = items
            workspace.save_tracking(library_dir, world_id, "relations", rdata)
            result["relations"] = len(rel_in)
        sec_in = [s for s in (data.get("secrets") or []) if isinstance(s, dict) and str(s.get("fact") or "").strip()]
        if sec_in:
            kdata = dict(world.get("knowledge") or schema.default_knowledge())
            items = list(kdata.get("items") or [])
            for s in sec_in:
                known = s.get("known_by") if isinstance(s.get("known_by"), list) else []
                items.append({"fact": str(s["fact"]).strip(), "known_by": [str(x).strip() for x in known if str(x).strip()]})
            kdata["items"] = items
            workspace.save_tracking(library_dir, world_id, "knowledge", kdata)
            result["secrets"] = len(sec_in)

    return result
