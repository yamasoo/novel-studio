# -*- coding: utf-8 -*-
"""場景沙盒純文字工作區讀寫（<書庫>/_sandbox/<world_id>/）。

寫檔一律委派 studio.project.write_atomic；支援世界快照、沙盒演出紀錄與從任意回合開分支（Fork）。
"""
import copy
import json
import os
import re
import time
import uuid

import yaml

from studio import project

from . import schema

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


class SandboxError(ValueError):
    pass


def sandbox_root(library_dir: str, create: bool = False) -> str:
    if not str(library_dir or "").strip():
        raise SandboxError("尚未設定書庫資料夾，請先至設定頁指定。")
    p = os.path.join(library_dir, "_sandbox")
    if create:
        os.makedirs(p, exist_ok=True)
    return p


def safe_world_dir(library_dir: str, world_id: str, must_exist: bool = True) -> str:
    wid = str(world_id or "").strip()
    if not _SAFE_ID_RE.match(wid):
        raise SandboxError("無效的世界 ID：%s" % wid)
    root = os.path.normpath(sandbox_root(library_dir))
    d = os.path.normpath(os.path.join(root, wid))
    if os.path.dirname(d) != root:
        raise SandboxError("無效的世界路徑：%s" % wid)
    if must_exist and not os.path.isdir(d):
        raise SandboxError("找不到沙盒世界：%s" % wid)
    return d


def _read_json(path: str, default):
    if not os.path.isfile(path):
        return copy.deepcopy(default)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data
    except (OSError, json.JSONDecodeError):
        return copy.deepcopy(default)


def _write_json(path: str, data):
    project.write_atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _dump_md(fm: dict, body: str) -> str:
    clean_fm = {k: v for k, v in fm.items() if v not in (None, "", [], {}) or k in ("type", "name", "status")}
    head = yaml.safe_dump(clean_fm, allow_unicode=True, sort_keys=False).strip()
    text = (body or "").strip()
    return "---\n%s\n---\n\n%s\n" % (head, text) if text else "---\n%s\n---\n" % head


def _parse_md(path: str):
    raw = project.read_text(path)
    fm, body = project.split_frontmatter(raw)
    return fm if isinstance(fm, dict) else {}, body or ""


def list_worlds(library_dir: str) -> list[dict]:
    if not str(library_dir or "").strip():
        return []
    root = sandbox_root(library_dir, create=False)
    if not os.path.isdir(root):
        return []
    out = []
    for name in sorted(os.listdir(root)):
        d = os.path.join(root, name)
        if not os.path.isdir(d) or not os.path.isfile(os.path.join(d, "world.json")):
            continue
        meta = _read_json(os.path.join(d, "world.json"), {})
        out.append({
            "id": name,
            "title": meta.get("title") or name,
            "genres": schema.normalize_genres(meta.get("genres")),
            "calendar": meta.get("calendar") or "通用曆",
            "current_time": meta.get("current_time") or "",
            "source_book_id": meta.get("source_book_id") or "",
        })
    return out


def create_world(library_dir: str, title: str, *, genres=None, calendar="通用曆", current_time="第1年", source_book_id="", world_id="") -> dict:
    title = str(title or "").strip()
    if not title:
        raise SandboxError("世界名稱不能空白。")
    wid = str(world_id or "").strip()
    if not wid:
        slug = schema.safe_slug(title, fallback="")
        wid = slug if (slug and not os.path.exists(os.path.join(sandbox_root(library_dir, create=True), slug))) else ("world-" + uuid.uuid4().hex[:8])
    if not _SAFE_ID_RE.match(wid):
        wid = "world-" + uuid.uuid4().hex[:8]
    d = safe_world_dir(library_dir, wid, must_exist=False)
    if os.path.exists(d):
        raise SandboxError("世界 ID 已存在：%s" % wid)

    for sub in ("map", "factions", "characters", "scenes/locations", "scenes/runs", "tracking", "snapshots"):
        os.makedirs(os.path.join(d, *sub.split("/")), exist_ok=True)

    meta = schema.default_world_meta(wid, title, genres=genres, calendar=calendar, current_time=current_time, source_book_id=source_book_id)
    _write_json(os.path.join(d, "world.json"), meta)
    project.write_atomic(os.path.join(d, "rules.md"), "# 世界硬規則\n\n- 交通與訊息傳遞必須遵守地理航道耗時與延遲。\n- 角色只能根據自己已知的情報與當下處境行動。\n")
    _write_json(os.path.join(d, "map", "graph.json"), schema.default_graph())
    _write_json(os.path.join(d, "tracking", "relations.json"), schema.default_relations_table())
    _write_json(os.path.join(d, "tracking", "timeline.json"), schema.default_timeline_table())
    _write_json(os.path.join(d, "tracking", "knowledge.json"), schema.default_knowledge())
    _write_json(os.path.join(d, "tracking", "assets.json"), schema.default_assets())
    _write_json(os.path.join(d, "tracking", "clocks.json"), schema.default_clocks())
    _write_json(os.path.join(d, "tracking", "schedules.json"), schema.default_schedules())
    return meta


def load_world(library_dir: str, world_id: str) -> dict:
    d = safe_world_dir(library_dir, world_id)
    meta = _read_json(os.path.join(d, "world.json"), schema.default_world_meta(world_id, world_id))
    meta["genres"] = schema.normalize_genres(meta.get("genres"))
    rules = project.read_text(os.path.join(d, "rules.md")) if os.path.isfile(os.path.join(d, "rules.md")) else ""
    style = project.read_text(os.path.join(d, "style.md")) if os.path.isfile(os.path.join(d, "style.md")) else ""
    graph = _read_json(os.path.join(d, "map", "graph.json"), schema.default_graph())
    relations = _read_json(os.path.join(d, "tracking", "relations.json"), schema.default_relations_table())
    timeline = _read_json(os.path.join(d, "tracking", "timeline.json"), schema.default_timeline_table())
    knowledge = _read_json(os.path.join(d, "tracking", "knowledge.json"), schema.default_knowledge())
    assets = _read_json(os.path.join(d, "tracking", "assets.json"), schema.default_assets())
    clocks = _read_json(os.path.join(d, "tracking", "clocks.json"), schema.default_clocks())
    schedules = _read_json(os.path.join(d, "tracking", "schedules.json"), schema.default_schedules())

    characters = list_entities(d, "characters", schema.normalize_character_data)
    factions = list_entities(d, "factions", schema.normalize_faction_data)
    scenes = list_runs(d)
    snapshots = list_snapshots(d)
    return {
        "meta": meta,
        "rules": rules,
        "style": style,
        "graph": graph,
        "factions": factions,
        "characters": characters,
        "relations": relations,
        "timeline": timeline,
        "knowledge": knowledge,
        "assets": assets,
        "clocks": clocks,
        "schedules": schedules,
        "runs": scenes,
        "snapshots": snapshots,
    }


def save_world_meta(library_dir: str, world_id: str, patch: dict) -> dict:
    d = safe_world_dir(library_dir, world_id)
    p = os.path.join(d, "world.json")
    meta = _read_json(p, schema.default_world_meta(world_id, world_id))
    for k in ("title", "calendar", "current_time", "source_book_id"):
        if k in patch:
            meta[k] = str(patch.get(k) or "").strip()
    if "genres" in patch:
        meta["genres"] = schema.normalize_genres(patch.get("genres"))
    _write_json(p, meta)
    if "rules" in patch:
        project.write_atomic(os.path.join(d, "rules.md"), str(patch.get("rules") or ""))
    if "style" in patch:
        project.write_atomic(os.path.join(d, "style.md"), str(patch.get("style") or ""))
    return meta


def save_style(library_dir: str, world_id: str, text: str) -> str:
    d = safe_world_dir(library_dir, world_id)
    content = str(text or "")
    project.write_atomic(os.path.join(d, "style.md"), content)
    return content


def list_entities(world_dir: str, subdir: str, normalizer) -> list[dict]:
    folder = os.path.join(world_dir, subdir)
    if not os.path.isdir(folder):
        return []
    items = []
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".md"):
            continue
        eid = name[:-3]
        fm, body = _parse_md(os.path.join(folder, name))
        merged = dict(fm)
        merged["body"] = body
        items.append(normalizer(merged, eid))
    return items


def save_character(library_dir: str, world_id: str, data: dict) -> dict:
    d = safe_world_dir(library_dir, world_id)
    cid = str(data.get("id") or "").strip() or schema.safe_slug(data.get("name"), fallback="char-" + uuid.uuid4().hex[:6])
    if not _SAFE_ID_RE.match(cid):
        cid = "char-" + uuid.uuid4().hex[:6]
    norm = schema.normalize_character_data(data, cid)
    fm = {k: v for k, v in norm.items() if k not in ("id", "body")}
    project.write_atomic(os.path.join(d, "characters", cid + ".md"), _dump_md(fm, norm["body"]))
    return norm


def delete_character(library_dir: str, world_id: str, char_id: str):
    d = safe_world_dir(library_dir, world_id)
    if not _SAFE_ID_RE.match(str(char_id or "")):
        raise SandboxError("無效的角色 ID")
    p = os.path.join(d, "characters", char_id + ".md")
    if os.path.isfile(p):
        os.remove(p)


def save_faction(library_dir: str, world_id: str, data: dict) -> dict:
    d = safe_world_dir(library_dir, world_id)
    fid = str(data.get("id") or "").strip() or schema.safe_slug(data.get("name"), fallback="fac-" + uuid.uuid4().hex[:6])
    if not _SAFE_ID_RE.match(fid):
        fid = "fac-" + uuid.uuid4().hex[:6]
    norm = schema.normalize_faction_data(data, fid)
    fm = {k: v for k, v in norm.items() if k not in ("id", "body")}
    project.write_atomic(os.path.join(d, "factions", fid + ".md"), _dump_md(fm, norm["body"]))
    return norm


def save_graph(library_dir: str, world_id: str, graph: dict) -> dict:
    d = safe_world_dir(library_dir, world_id)
    nodes = [schema.normalize_node(n, i) for i, n in enumerate(graph.get("nodes") or []) if isinstance(n, dict)]
    routes = [schema.normalize_route(r) for r in (graph.get("routes") or []) if isinstance(r, dict) and r.get("from") and r.get("to")]
    out = {"nodes": nodes, "routes": routes}
    _write_json(os.path.join(d, "map", "graph.json"), out)
    return out


def save_tracking(library_dir: str, world_id: str, name: str, data: dict) -> dict:
    allowed = ("relations", "timeline", "knowledge", "assets", "clocks", "schedules")
    if name not in allowed:
        raise SandboxError("不支援的追蹤表：%s" % name)
    d = safe_world_dir(library_dir, world_id)
    if name == "clocks":
        items = [schema.normalize_clock(c, i) for i, c in enumerate(data.get("items") or []) if isinstance(c, dict)]
        data = {"items": items}
    _write_json(os.path.join(d, "tracking", name + ".json"), data)
    return data


def list_runs(world_dir: str) -> list[dict]:
    folder = os.path.join(world_dir, "scenes", "runs")
    if not os.path.isdir(folder):
        return []
    out = []
    for name in sorted(os.listdir(folder), reverse=True):
        if not name.endswith(".json"):
            continue
        r = _read_json(os.path.join(folder, name), None)
        if not isinstance(r, dict):
            continue
        out.append({
            "id": r.get("id") or name[:-5],
            "title": r.get("title") or name[:-5],
            "location_id": r.get("location_id") or "",
            "participants": r.get("participants") or [],
            "parent_id": r.get("parent_id") or "",
            "turn_count": len(r.get("turns") or []),
            "updated_at": r.get("updated_at") or 0,
        })
    out.sort(key=lambda x: x["updated_at"], reverse=True)
    return out


def load_run(library_dir: str, world_id: str, run_id: str) -> dict:
    d = safe_world_dir(library_dir, world_id)
    if not _SAFE_ID_RE.match(str(run_id or "")):
        raise SandboxError("無效的場次 ID")
    p = os.path.join(d, "scenes", "runs", run_id + ".json")
    if not os.path.isfile(p):
        raise SandboxError("找不到推演場次：%s" % run_id)
    return _read_json(p, {})


def create_run(library_dir: str, world_id: str, payload: dict) -> dict:
    d = safe_world_dir(library_dir, world_id)
    rid = "run-" + time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
    now = time.time()
    init_turns = []
    for t in (payload.get("turns") or []):
        if isinstance(t, dict) and str(t.get("content") or "").strip():
            role = "assistant" if str(t.get("role") or "") == "assistant" else "user"
            init_turns.append({
                "role": role,
                "speaker": str(t.get("speaker") or ("作者／導演" if role == "user" else "沙盒推演")).strip(),
                "content": str(t.get("content") or "").strip(),
                "ts": float(t.get("ts") or now),
            })
    run = {
        "id": rid,
        "title": str(payload.get("title") or "未命名場景").strip(),
        "location_id": str(payload.get("location_id") or "").strip(),
        "participants": [str(x).strip() for x in (payload.get("participants") or []) if str(x).strip()],
        "scene_brief": str(payload.get("scene_brief") or "").strip(),
        "prompt_config": payload.get("prompt_config") if isinstance(payload.get("prompt_config"), dict) else {},
        "parent_id": str(payload.get("parent_id") or "").strip(),
        "branch_point": payload.get("branch_point"),
        "source_chapter": payload.get("source_chapter") if isinstance(payload.get("source_chapter"), dict) else None,
        "turns": init_turns,
        "delta_draft": None,
        "created_at": now,
        "updated_at": now,
    }
    _write_json(os.path.join(d, "scenes", "runs", rid + ".json"), run)
    return run


def save_run(library_dir: str, world_id: str, run: dict) -> dict:
    d = safe_world_dir(library_dir, world_id)
    rid = str(run.get("id") or "")
    if not _SAFE_ID_RE.match(rid):
        raise SandboxError("無效的場次 ID")
    run["updated_at"] = time.time()
    _write_json(os.path.join(d, "scenes", "runs", rid + ".json"), run)
    return run


def fork_run(library_dir: str, world_id: str, source_run_id: str, turn_index: int, new_title: str = "") -> dict:
    src = load_run(library_dir, world_id, source_run_id)
    turns = list(src.get("turns") or [])
    cut = max(0, min(len(turns), int(turn_index) + 1))
    d = safe_world_dir(library_dir, world_id)
    rid = "run-" + time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
    now = time.time()
    forked = {
        "id": rid,
        "title": str(new_title or ("%s（分支）" % (src.get("title") or source_run_id))).strip(),
        "location_id": src.get("location_id") or "",
        "participants": list(src.get("participants") or []),
        "scene_brief": src.get("scene_brief") or "",
        "prompt_config": copy.deepcopy(src.get("prompt_config") or {}),
        "parent_id": source_run_id,
        "branch_point": cut - 1,
        "turns": copy.deepcopy(turns[:cut]),
        "delta_draft": None,
        "created_at": now,
        "updated_at": now,
    }
    _write_json(os.path.join(d, "scenes", "runs", rid + ".json"), forked)
    return forked


def list_snapshots(world_dir: str) -> list[dict]:
    folder = os.path.join(world_dir, "snapshots")
    if not os.path.isdir(folder):
        return []
    out = []
    for name in sorted(os.listdir(folder), reverse=True):
        if not name.endswith(".json"):
            continue
        s = _read_json(os.path.join(folder, name), None)
        if isinstance(s, dict):
            out.append({"id": s.get("id") or name[:-5], "label": s.get("label") or name[:-5], "created_at": s.get("created_at") or 0})
    return out


def create_snapshot(library_dir: str, world_id: str, label: str = "") -> dict:
    d = safe_world_dir(library_dir, world_id)
    sid = "snap-" + time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
    world = load_world(library_dir, world_id)
    snap = {
        "id": sid,
        "label": str(label or ("快照 " + time.strftime("%Y-%m-%d %H:%M"))).strip(),
        "created_at": time.time(),
        "state": {
            "meta": world["meta"],
            "rules": world["rules"],
            "graph": world["graph"],
            "factions": world["factions"],
            "characters": world["characters"],
            "relations": world["relations"],
            "timeline": world["timeline"],
            "knowledge": world["knowledge"],
            "assets": world["assets"],
            "clocks": world["clocks"],
            "schedules": world["schedules"],
        },
    }
    _write_json(os.path.join(d, "snapshots", sid + ".json"), snap)
    return {"id": sid, "label": snap["label"], "created_at": snap["created_at"]}


def delete_run(library_dir: str, world_id: str, run_id: str) -> dict:
    d = safe_world_dir(library_dir, world_id)
    rid = str(run_id or "").strip()
    if not _SAFE_ID_RE.match(rid):
        raise SandboxError("無效的場次 ID")
    p = os.path.join(d, "scenes", "runs", rid + ".json")
    if not os.path.isfile(p):
        raise SandboxError("找不到推演場次：%s" % rid)
    os.remove(p)
    return {"deleted": rid}


def delete_world(library_dir: str, world_id: str) -> dict:
    import shutil

    d = safe_world_dir(library_dir, world_id)
    sb_root = os.path.realpath(sandbox_root(library_dir))
    d_real = os.path.realpath(d)
    if not d_real.startswith(sb_root + os.sep) or d_real == sb_root:
        raise SandboxError("拒絕刪除超出沙盒根目錄的路徑。")
    if not os.path.isdir(d_real):
        raise SandboxError("找不到沙盒世界：%s" % world_id)
    shutil.rmtree(d_real)
    return {"deleted": world_id}
