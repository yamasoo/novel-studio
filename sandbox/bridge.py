# -*- coding: utf-8 -*-
"""主區（novel-studio v3）與場景沙盒的雙向橋接模組。

原則：
1. 匯入（import_from_book）：唯讀讀取主區書本的 bible/characters/*.md、bible/factions/*.md、
   bible/world/*.md、tracking/relations.(json|md)、tracking/timeline.(json|md)，不修改主區。
2. 匯出（export_run_to_book）：僅寫入 `<book>/outline/drafts/` 或 `<book>/candidates/`，
   絕對禁止寫入 `manuscript/`。
"""
import json
import os
import re
import time

from studio import layout, project

from . import schema, workspace


def _load_tracking_table(book_dir: str, rel_md: str, default_fn):
    """優先讀同名 .json；若不存在則嘗試解析 .md 表格。"""
    md_path = layout.path(book_dir, rel_md)
    json_path = md_path[:-3] + ".json" if md_path.endswith(".md") else (md_path + ".json")
    if os.path.isfile(json_path):
        try:
            with open(json_path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("items"), list):
                return data
        except (OSError, json.JSONDecodeError):
            pass
    if os.path.isfile(md_path):
        try:
            text = project.read_text(md_path)
            headers, rows = project.parse_md_table(text)
            base = default_fn()
            keys = [c["key"] for c in base["columns"]]
            labels = [c["label"] for c in base["columns"]]
            items = []
            for r in rows:
                row_obj = {}
                if isinstance(r, dict):
                    vals = list(r.values())
                    for i, k in enumerate(keys):
                        val = r.get(labels[i])
                        if val is None:
                            val = r.get(k)
                        if val is None and i < len(vals):
                            val = vals[i]
                        row_obj[k] = str(val or "").strip()
                else:
                    for i, k in enumerate(keys):
                        row_obj[k] = str(r[i]).strip() if i < len(r) else ""
                if any(row_obj.values()):
                    items.append(row_obj)
            base["items"] = items
            return base
        except Exception:
            pass
    return default_fn()


def _safe_target_name(raw: str, fallback: str = "sandbox-scene") -> str:
    s = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", str(raw or "").strip()).strip("-_")
    return (s[:48] or fallback)


def import_from_book(library_dir: str, world_id: str, book_dir: str, book_id: str) -> dict:
    """唯讀從主區書本匯入角色、勢力、地點節點與關係／時間線到既有沙盒世界。"""
    if not book_dir or not os.path.isdir(book_dir):
        raise workspace.SandboxError("找不到主區書本：%s" % book_id)

    world = workspace.load_world(library_dir, world_id)
    summary = {"characters": 0, "factions": 0, "nodes": 0, "relations": 0, "timeline": 0}

    # 1. 角色
    chars_dir = layout.path(book_dir, layout.CHARACTERS)
    if os.path.isdir(chars_dir):
        for fname in sorted(os.listdir(chars_dir)):
            if not fname.endswith(".md") or fname.startswith("_"):
                continue
            fpath = os.path.join(chars_dir, fname)
            fm, body = project.split_frontmatter(project.read_text(fpath))
            fm = fm if isinstance(fm, dict) else {}
            cid = schema.safe_slug(fname[:-3], fallback="char-" + str(summary["characters"] + 1))
            data = {
                "id": cid,
                "name": fm.get("name") or fname[:-3],
                "aliases": fm.get("aliases") if isinstance(fm.get("aliases"), list) else [],
                "role": fm.get("role") or "supporting",
                "tags": fm.get("tags") if isinstance(fm.get("tags"), list) else [],
                "status": fm.get("status") or "canon",
                "faction_id": fm.get("faction_id") or "",
                "location_id": fm.get("location_id") or "",
                "agenda": fm.get("agenda") or "",
                "bottom_line": fm.get("bottom_line") or "",
                "voice_anchor": fm.get("voice_anchor") or "",
                "ext": fm.get("ext") if isinstance(fm.get("ext"), dict) else {},
                "body": body or "",
            }
            workspace.save_character(library_dir, world_id, data)
            summary["characters"] += 1

    # 2. 勢力
    fac_dir = layout.path(book_dir, layout.FACTIONS)
    if os.path.isdir(fac_dir):
        for fname in sorted(os.listdir(fac_dir)):
            if not fname.endswith(".md") or fname.startswith("_"):
                continue
            fpath = os.path.join(fac_dir, fname)
            fm, body = project.split_frontmatter(project.read_text(fpath))
            fm = fm if isinstance(fm, dict) else {}
            fid = schema.safe_slug(fname[:-3], fallback="fac-" + str(summary["factions"] + 1))
            data = {
                "id": fid,
                "name": fm.get("name") or fname[:-3],
                "tags": fm.get("tags") if isinstance(fm.get("tags"), list) else [],
                "status": fm.get("status") or "canon",
                "parent_faction": fm.get("parent_faction") or "",
                "leader_id": fm.get("leader_id") or "",
                "controlled_locations": fm.get("controlled_locations") or [],
                "resources": fm.get("resources") or "",
                "ext": fm.get("ext") if isinstance(fm.get("ext"), dict) else {},
                "body": body or "",
            }
            workspace.save_faction(library_dir, world_id, data)
            summary["factions"] += 1

    # 3. 世界地點節點（只新增尚未存在的 id，保留手動拉好的座標）
    world_subdir = layout.path(book_dir, layout.WORLD)
    if os.path.isdir(world_subdir):
        graph = dict(world.get("graph") or schema.default_graph())
        existing_nodes = list(graph.get("nodes") or [])
        existing_ids = {n.get("id") for n in existing_nodes if isinstance(n, dict)}
        for fname in sorted(os.listdir(world_subdir)):
            if not fname.endswith(".md") or fname.startswith("_"):
                continue
            nid = schema.safe_slug(fname[:-3], fallback="")
            if not nid or nid in existing_ids:
                continue
            fm, body = project.split_frontmatter(project.read_text(os.path.join(world_subdir, fname)))
            fm = fm if isinstance(fm, dict) else {}
            idx = len(existing_nodes)
            existing_nodes.append({
                "id": nid,
                "name": fm.get("name") or fname[:-3],
                "pos": {"x": 120 + (idx % 4) * 180, "y": 100 + (idx // 4) * 140},
                "owner_faction": fm.get("owner_faction") or "",
                "traits": fm.get("tags") if isinstance(fm.get("tags"), list) else [],
                "description": (body or "").strip()[:300],
            })
            existing_ids.add(nid)
            summary["nodes"] += 1
        if summary["nodes"] > 0:
            workspace.save_graph(library_dir, world_id, {"nodes": existing_nodes, "routes": graph.get("routes") or []})

    # 4. 關係表與時間線
    rel = _load_tracking_table(book_dir, layout.RELATIONS, schema.default_relations_table)
    if rel.get("items"):
        workspace.save_tracking(library_dir, world_id, "relations", rel)
        summary["relations"] = len(rel["items"])

    tl = _load_tracking_table(book_dir, layout.TIMELINE, schema.default_timeline_table)
    if tl.get("items"):
        workspace.save_tracking(library_dir, world_id, "timeline", tl)
        summary["timeline"] = len(tl["items"])

    # 5. 本書文風（唯讀複製 bible/style.md）
    style_path = layout.path(book_dir, layout.STYLE)
    if os.path.isfile(style_path):
        style_text = (project.read_text(style_path) or "").strip()
        if style_text:
            workspace.save_style(library_dir, world_id, style_text)
            summary["style"] = 1

    workspace.save_world_meta(library_dir, world_id, {"source_book_id": str(book_id or "")})
    return summary


def export_run_to_book(
    library_dir: str,
    world_id: str,
    run_id: str,
    book_dir: str,
    target_zone: str = "drafts",
    export_mode: str = "full",
) -> dict:
    """將沙盒推演場次匯出為 Markdown 至主區 `outline/drafts/` 或 `candidates/`。

    export_mode:
      - "full"：匯出完整多回合推演紀錄（預設）
      - "latest"：僅匯出最後一則 AI 定稿正文（適合單章改寫／修稿回送候選稿區）

    紅線：絕不寫入 `manuscript/`。
    """
    if not book_dir or not os.path.isdir(book_dir):
        raise workspace.SandboxError("找不到目標主區書本。")
    zone = str(target_zone or "drafts").strip().lower()
    if zone == "candidates":
        rel_dir = layout.CANDIDATES
    elif zone == "drafts":
        rel_dir = layout.VOLUME_DRAFTS
    else:
        raise workspace.SandboxError("僅允許匯出至 drafts（outline/drafts/）或 candidates（candidates/），禁止寫入 manuscript/。")

    emode = str(export_mode or "full").strip().lower()
    if emode not in ("full", "latest"):
        emode = "full"

    run = workspace.load_run(library_dir, world_id, run_id)
    world = workspace.load_world(library_dir, world_id)
    meta = world.get("meta") or {}
    src_ch = run.get("source_chapter") if isinstance(run.get("source_chapter"), dict) else None

    out_dir = layout.path(book_dir, rel_dir)
    os.makedirs(out_dir, exist_ok=True)
    slug = _safe_target_name(run.get("title") or run_id)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    prefix = "sandbox-revise" if emode == "latest" else "sandbox"
    fname = "%s-%s-%s.md" % (prefix, slug, stamp)
    fpath = os.path.join(out_dir, fname)

    lines = [
        "---",
        "type: draft",
        "status: draft",
        "source: scene-sandbox",
        "sandbox_world: %s" % world_id,
        "sandbox_run: %s" % run_id,
        "export_mode: %s" % emode,
        "title: %s" % (run.get("title") or run_id),
    ]
    if src_ch:
        origin_path = "%s/%s" % (src_ch.get("zone") or "", src_ch.get("rel_file") or "")
        lines += [
            "origin_book_id: %s" % (src_ch.get("book_id") or ""),
            "origin_chapter: %s" % origin_path.strip("/"),
            "origin_mode: %s" % (src_ch.get("mode") or "continue"),
        ]
    lines += [
        "---",
        "",
    ]

    if emode == "latest":
        last_ai = ""
        for t in reversed(run.get("turns") or []):
            if str(t.get("role") or "") == "assistant" and str(t.get("content") or "").strip():
                last_ai = str(t.get("content") or "").strip()
                break
        if not last_ai:
            raise workspace.SandboxError("此場次尚無可匯出的 AI 定稿正文。")
        lines += [last_ai, ""]
    else:
        lines += [
            "# %s" % (run.get("title") or "沙盒推演場次"),
            "",
            "- 來源世界：%s（`%s`）" % (meta.get("title") or world_id, world_id),
            "- 曆法時間：%s %s" % (meta.get("calendar") or "", meta.get("current_time") or ""),
            "- 地點 ID：%s" % (run.get("location_id") or "未指定"),
            "- 在場角色：%s" % ("、".join(run.get("participants") or []) or "未指定"),
            "",
        ]
        if run.get("scene_brief"):
            lines += ["## 場景初始情境", "", run["scene_brief"].strip(), ""]
        lines += ["## 推演紀錄", ""]
        for i, t in enumerate(run.get("turns") or [], 1):
            role = t.get("role") or "user"
            speaker = t.get("speaker") or ("作者／導演" if role == "user" else "沙盒推演")
            lines += ["### 回合 %d｜%s" % (i, speaker), "", str(t.get("content") or "").strip(), ""]

        if run.get("delta_draft"):
            lines += [
                "## 狀態變動草稿（Delta Draft）",
                "",
                "```json",
                json.dumps(run["delta_draft"], ensure_ascii=False, indent=2),
                "```",
                "",
            ]

    project.write_atomic(fpath, "\n".join(lines).strip() + "\n")
    rel_out = rel_dir + "/" + fname
    return {"rel_path": rel_out, "filename": fname, "zone": zone, "export_mode": emode}


_CHAPTER_ZONES = (
    ("manuscript", layout.MANUSCRIPT, "正文"),
    ("drafts", layout.VOLUME_DRAFTS, "草稿"),
    ("candidates", layout.CANDIDATES, "候選稿"),
)


def _resolve_chapter_zone(book_dir: str, zone: str) -> tuple[str, str]:
    z = str(zone or "").strip().lower()
    for key, rel_dir, label in _CHAPTER_ZONES:
        if z == key:
            return layout.path(book_dir, rel_dir), label
    raise workspace.SandboxError("不支援的章節區域：%s（僅允許 manuscript / drafts / candidates）" % z)


def list_book_chapters(book_dir: str, book_id: str = "") -> list[dict]:
    """唯讀列出主區書本的單章 Markdown 清單（正文 / 草稿 / 候選稿）。"""
    if not book_dir or not os.path.isdir(book_dir):
        raise workspace.SandboxError("找不到主區書本：%s" % book_id)
    out = []
    for key, rel_dir, label in _CHAPTER_ZONES:
        base_dir = layout.path(book_dir, rel_dir)
        if not os.path.isdir(base_dir):
            continue
        for cur_root, dirs, files in os.walk(base_dir):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            for fname in sorted(files):
                if not fname.endswith(".md") or fname.startswith("_") or fname.startswith("."):
                    continue
                full = os.path.join(cur_root, fname)
                rel_file = os.path.relpath(full, base_dir).replace("\\", "/")
                try:
                    raw = project.read_text(full)
                    fm, body = project.split_frontmatter(raw)
                    fm = fm if isinstance(fm, dict) else {}
                    title = str(fm.get("title") or "").strip()
                    if not title:
                        for ln in (body or "").splitlines():
                            s = ln.strip()
                            if s.startswith("# "):
                                title = s[2:].strip()
                                break
                    if not title:
                        title = os.path.splitext(fname)[0]
                    chars = len((body or "").strip())
                except Exception:
                    continue
                out.append({
                    "zone": key,
                    "zone_label": label,
                    "rel_file": rel_file,
                    "title": title,
                    "chars": chars,
                })
    return out


def read_book_chapter(book_dir: str, book_id: str, zone: str, rel_file: str, tail_chars: int = 0) -> dict:
    """唯讀讀取主區單章內容（含路徑穿越防護）。"""
    if not book_dir or not os.path.isdir(book_dir):
        raise workspace.SandboxError("找不到主區書本：%s" % book_id)
    base_dir, label = _resolve_chapter_zone(book_dir, zone)
    rel_clean = str(rel_file or "").strip().replace("\\", "/").lstrip("/")
    if not rel_clean or not rel_clean.endswith(".md") or ".." in rel_clean.split("/"):
        raise workspace.SandboxError("無效的章節路徑。")
    target = os.path.realpath(os.path.join(base_dir, rel_clean))
    base_real = os.path.realpath(base_dir)
    if not (target == base_real or target.startswith(base_real + os.sep)):
        raise workspace.SandboxError("章節路徑超出允許範圍。")
    if not os.path.isfile(target):
        raise workspace.SandboxError("找不到指定單章：%s" % rel_clean)

    raw = project.read_text(target)
    fm, body = project.split_frontmatter(raw)
    fm = fm if isinstance(fm, dict) else {}
    text = (body or "").strip()
    total_chars = len(text)
    title = str(fm.get("title") or "").strip()
    if not title:
        for ln in text.splitlines():
            s = ln.strip()
            if s.startswith("# "):
                title = s[2:].strip()
                break
    if not title:
        title = os.path.splitext(os.path.basename(rel_clean))[0]

    truncated = False
    limit = int(tail_chars or 0)
    if limit > 0 and len(text) > limit:
        text = "…（前略，保留最後 %d 字）\n\n" % limit + text[-limit:]
        truncated = True
    return {
        "book_id": str(book_id or ""),
        "zone": str(zone or "").strip().lower(),
        "zone_label": label,
        "rel_file": rel_clean,
        "title": title,
        "chars": total_chars,
        "truncated": truncated,
        "text": text,
    }


def ensure_world_for_book(library_dir: str, book_dir: str, book_id: str, book_title: str = "") -> dict:
    """找出已綁定該書的沙盒世界；若無則自動建立輕量沙盒世界並唯讀匯入設定集。"""
    bid = str(book_id or "").strip()
    if not bid:
        raise workspace.SandboxError("缺少書本 ID。")
    for w in workspace.list_worlds(library_dir):
        if str(w.get("source_book_id") or "").strip() == bid:
            return w
    title = (str(book_title or bid).strip() + "（沙盒）")
    meta = workspace.create_world(library_dir, title, genres=["military", "fantasy"], source_book_id=bid)
    try:
        import_from_book(library_dir, meta["id"], book_dir, bid)
    except Exception:
        pass
    return meta


def list_sandbox_candidates(book_dir: str, book_id: str = "") -> list[dict]:
    """列出主區 candidates/ 與 outline/drafts/ 中由場景沙盒匯出且含 origin_chapter 溯源的檔案。"""
    if not book_dir or not os.path.isdir(book_dir):
        raise workspace.SandboxError("找不到主區書本：%s" % book_id)
    out = []
    for key, rel_dir, label in (("candidates", layout.CANDIDATES, "候選稿"), ("drafts", layout.VOLUME_DRAFTS, "草稿")):
        base_dir = layout.path(book_dir, rel_dir)
        if not os.path.isdir(base_dir):
            continue
        for fname in sorted(os.listdir(base_dir), reverse=True):
            if not fname.endswith(".md") or fname.startswith("_") or not fname.startswith("sandbox-"):
                continue
            full = os.path.join(base_dir, fname)
            try:
                fm, body = project.split_frontmatter(project.read_text(full))
            except Exception:
                continue
            fm = fm if isinstance(fm, dict) else {}
            if fm.get("source") != "scene-sandbox":
                continue
            out.append({
                "zone": key,
                "zone_label": label,
                "rel_file": fname,
                "title": str(fm.get("title") or fname),
                "export_mode": str(fm.get("export_mode") or "full"),
                "origin_chapter": str(fm.get("origin_chapter") or ""),
                "chars": len((body or "").strip()),
            })
    return out


def diff_chapter_with_candidate(book_dir: str, origin_zone: str, origin_file: str, cand_zone: str, cand_file: str) -> dict:
    """產生主區原章節與沙盒候選稿之間的 unified diff。"""
    import difflib

    orig = read_book_chapter(book_dir, "", origin_zone, origin_file)
    cand = read_book_chapter(book_dir, "", cand_zone, cand_file)
    diff_lines = list(difflib.unified_diff(
        orig["text"].splitlines(),
        cand["text"].splitlines(),
        fromfile="%s/%s" % (origin_zone, origin_file),
        tofile="%s/%s" % (cand_zone, cand_file),
        lineterm="",
    ))
    return {
        "origin_chars": orig["chars"],
        "candidate_chars": cand["chars"],
        "changed": bool(diff_lines),
        "diff": "\n".join(diff_lines[:400]),
    }


def apply_candidate_to_chapter(
    book_dir: str,
    origin_zone: str,
    origin_file: str,
    cand_zone: str,
    cand_file: str,
    mode: str = "replace",
) -> dict:
    """將沙盒定稿套用或附加回原章節（寫入前必定自動備份原檔至 candidates/_backup/）。

    mode:
      - "replace"：保留原檔 YAML frontmatter，替換正文（改寫模式用）
      - "append"：保留原檔 YAML frontmatter 與原有正文，將續寫內容附加在末尾（續寫模式用）
    """
    orig_base, _ = _resolve_chapter_zone(book_dir, origin_zone)
    orig_clean = str(origin_file or "").strip().replace("\\", "/").lstrip("/")
    if not orig_clean or not orig_clean.endswith(".md") or ".." in orig_clean.split("/"):
        raise workspace.SandboxError("無效的原章節路徑。")
    orig_path = os.path.realpath(os.path.join(orig_base, orig_clean))
    orig_base_real = os.path.realpath(orig_base)
    if not (orig_path == orig_base_real or orig_path.startswith(orig_base_real + os.sep)) or not os.path.isfile(orig_path):
        raise workspace.SandboxError("找不到原章節：%s" % orig_clean)

    cand = read_book_chapter(book_dir, "", cand_zone, cand_file)
    new_body = cand["text"].strip()
    if not new_body:
        raise workspace.SandboxError("候選稿內容為空，已中止套用。")

    apply_mode = "append" if str(mode or "").strip().lower() == "append" else "replace"

    # 1. 自動備份原檔
    backup_dir = os.path.join(layout.path(book_dir, layout.CANDIDATES), "_backup")
    os.makedirs(backup_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    bak_name = "%s-%s" % (stamp, os.path.basename(orig_clean))
    bak_path = os.path.join(backup_dir, bak_name)
    raw_orig = project.read_text(orig_path)
    project.write_atomic(bak_path, raw_orig)

    # 2. 保留原章節 YAML frontmatter
    orig_fm_block = ""
    old_body = raw_orig
    if raw_orig.startswith("---"):
        m = re.match(r"^(---\r?\n[\s\S]*?\r?\n---\r?\n)", raw_orig)
        if m:
            orig_fm_block = m.group(1)
            old_body = raw_orig[m.end():]
    old_body = old_body.strip()

    if apply_mode == "append":
        merged_body = (old_body + "\n\n" + new_body) if old_body else new_body
    else:
        merged_body = new_body

    updated = (orig_fm_block + "\n" + merged_body + "\n") if orig_fm_block else (merged_body + "\n")
    project.write_atomic(orig_path, updated)

    return {
        "applied_to": "%s/%s" % (origin_zone, orig_clean),
        "backup_path": "%s/_backup/%s" % (layout.CANDIDATES, bak_name),
        "mode": apply_mode,
        "chars": len(merged_body),
    }
