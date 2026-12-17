# -*- coding: utf-8 -*-
"""設定資料（bible）、追蹤、反推、契約、關聯與索引。"""
import os
import time
from fastapi import HTTPException, Request, APIRouter
from studio import fmkeys, layout
from studio import tables
from studio import bible_index, contract, native, project, relations, reverse, tracking


_APP = None


def _bind(appmod):
    global _APP
    _APP = appmod


def book_bible(book_id: str):
    d = _APP.book_dir(book_id)
    data = project.bible(d)
    # 反推草稿不併進「bible/drafts」清單（語意不同），只給張數讓草稿分頁顯示提示卡。
    data["reverse_drafts"] = sum(len(v) for v in reverse.draft_groups(d).values())
    return data


async def book_bible_delete(book_id: str, req: Request):
    """刪除設定集的一個檔案：不永久刪除，移到 .studio/trash/，再重建索引。"""
    d = _APP.book_dir(book_id)
    body = await req.json()
    rel = str(body.get("path") or "").strip().replace("\\", "/")
    allowed = (layout.CHARACTERS + "/", layout.FACTIONS + "/", layout.WORLD + "/", layout.BIBLE_DRAFTS + "/")
    if not rel or ".." in rel.split("/") or not any(rel.startswith(p) for p in allowed):
        raise HTTPException(400, "只能刪除設定集裡的角色、勢力、世界觀或草稿。")
    p = _APP.wrap(lambda: project.safe_path(d, rel))
    if not os.path.isfile(p):
        raise HTTPException(404, "找不到這個設定檔")
    trash = layout.path(d, layout.STUDIO_TRASH)
    os.makedirs(trash, exist_ok=True)
    cat = rel.split("/")[1] if len(rel.split("/")) > 2 else "設定"  # literal-ok: 顯示用分類名
    base = "%s_%s_%s" % (time.strftime("%Y%m%d-%H%M%S"), cat, os.path.basename(p))
    dst = os.path.join(trash, base)
    i = 2
    while os.path.exists(dst):
        dst = os.path.join(trash, "%s_%d.md" % (os.path.splitext(base)[0], i))
        i += 1
    try:
        os.replace(p, dst)
    except OSError as e:
        raise HTTPException(400, "刪除失敗：%s" % e)
    warn = ""
    try:
        bible_index.rebuild(d)
    except Exception as e:  # 索引是產生物，重建失敗不影響刪除
        warn = "索引重建失敗：%s" % e
    return {"deleted": rel, "moved_to": project.rel_of(d, dst), "warning": warn}


def book_tracking(book_id: str):
    d = _APP.book_dir(book_id)
    cs_dir = layout.path(d, layout.CHARACTER_STATES)
    chars = project.list_entries(d, layout.CHARACTER_STATES) if os.path.isdir(cs_dir) else []
    for c in chars:
        fm, _ = project.split_frontmatter(project.read_text(os.path.join(d, c["file"])))
        c["last"] = fmkeys.ch_disp(fm.get("last_appearance"))
        c["updated_to"] = fmkeys.ch_disp(fm.get("updated_through"))
    ov = project.overview(d)
    return {
        "foreshadow": tables.read(d, "foreshadow", layout.FORESHADOWING),
        "foreshadow_draft": tables.read(d, "foreshadow", layout.FORESHADOWING_DRAFT),
        "timeline": tables.read(d, "timeline", layout.TIMELINE),
        "glossary": tables.read(d, "glossary", layout.GLOSSARY),
        "reader": tables.read(d, "reader", tracking.RP_FILE),
        "reader_draft": tables.read(d, "reader", tracking.RP_DRAFT),
        "relations": tables.read(d, "relations", relations.FILE),
        "relations_draft": tables.read(d, "relations", relations.DRAFT),
        "relations_graph": relations.graph_data(d),
        "characters": chars,
        "latest": ov["latest"],
        "stale_foreshadow": int(_APP.CONFIG.get("stale_foreshadow", project.STALE_FORESHADOW_CHAPTERS)),
    }


def reverse_info(book_id: str, provider: str = None, upto: int = 0):
    """從正文建立設定：目前進度、草稿、費用估算。"""
    d = _APP.book_dir(book_id)
    prov = _APP.get_provider(provider)
    st = reverse.state(d)
    return {"state": st, "estimate": reverse.estimate(d, prov, upto or None),
            "has_settings": bool(project.list_entries(d, layout.CHARACTERS)) or bool(project.read_table(d, layout.FORESHADOWING)["rows"])}


def reverse_diff(book_id: str, group: str = "", rel: str = ""):
    """一份反推草稿和它會動到的正式檔的逐段差異（採用前的對照視窗）。"""
    d = _APP.book_dir(book_id)
    return _APP.wrap(lambda: reverse.diff_group(d, group, rel))


def reverse_cards(book_id: str):
    """已採用的反推章綱清單（大綱頁唯讀對照用）。"""
    return {"cards": reverse.chapter_cards(_APP.book_dir(book_id))}


async def reverse_op(book_id: str, op: str, req: Request):
    d = _APP.book_dir(book_id)
    body = await req.json() if (req.headers.get("content-type") or "").startswith("application/json") else {}
    if _APP.RUNNER.running_for(book_id):
        raise HTTPException(409, "還有任務在執行，請等它結束。")
    if op == "adopt":
        r = _APP.wrap(lambda: reverse.adopt(d, body.get("group"), body.get("mode"), body.get("files")))
        _APP.wrap(lambda: contract.ensure(d))      # 拆書採用之後就有資料可以立續寫合約了（已存在且章數沒變就不動）
        return r
    if op == "discard":
        return _APP.wrap(lambda: reverse.discard(d, body.get("group")))
    if op == "reset":
        reverse.reset(d)
        return {"ok": True}
    raise HTTPException(404, "不支援的操作")


def contract_get(book_id: str):
    """續寫合約：這本書不能違背的事實（唯讀；要重產生用 POST）。"""
    d = _APP.book_dir(book_id)
    return {"path": contract.REL, "exists": os.path.isfile(contract.path(d)), "text": contract.text(d)}


async def contract_build(book_id: str, req: Request):
    d = _APP.book_dir(book_id)
    try:
        body = await req.json() if (req.headers.get("content-type") or "").startswith("application/json") else {}
    except ValueError:
        body = {}
    notes = []
    rel = _APP.wrap(lambda: contract.ensure(d, force=bool((body or {}).get("force")), notes=notes))
    return {"path": contract.REL, "changed": bool(rel), "text": contract.text(d), "warnings": notes}


def reader_draft_op(book_id: str, op: str):
    d = _APP.book_dir(book_id)
    if op == "adopt":
        rel = _APP.wrap(lambda: tracking.adopt_reader_draft(d))
        tracking.git_commit(d, "採用讀者認知帳本")
        return {"ok": True, "file": rel}
    if op == "discard":
        tracking.discard_reader_draft(d)
        return {"ok": True}
    raise HTTPException(404, "不支援的操作")


def foreshadow_draft_op(book_id: str, op: str):
    d = _APP.book_dir(book_id)
    if op == "adopt":
        rel = _APP.wrap(lambda: tracking.adopt_foreshadow_draft(d))
        tracking.git_commit(d, "採用伏筆總表")
        return {"ok": True, "file": rel}
    if op == "discard":
        tracking.discard_foreshadow_draft(d)
        return {"ok": True}
    raise HTTPException(404, "不支援的操作")


def relations_op(book_id: str, op: str):
    """角色關係表：build＝從角色檔的「## 關係」轉成草稿（不用模型）；adopt／discard＝採用或捨棄草稿。"""
    d = _APP.book_dir(book_id)
    if _APP.RUNNER.running_for(book_id):
        raise HTTPException(409, "還有任務在執行，請等它結束。")
    if op == "build":
        return {"ok": True, "message": _APP.wrap(lambda: relations.build_draft(d))}
    if op == "adopt":
        rel = _APP.wrap(lambda: relations.adopt_draft(d))
        tracking.git_commit(d, "採用角色關係表")
        return {"ok": True, "file": rel}
    if op == "discard":
        relations.discard_draft(d)
        return {"ok": True}
    raise HTTPException(404, "不支援的操作")


def bible_index_view(book_id: str):
    """設定索引（即時掃描，不寫檔）：設定檔、名詞表、疑似重複。"""
    return bible_index.build(_APP.book_dir(book_id))


def bible_index_rebuild(book_id: str):
    """重新產生 bible/_index.md（給 novel-bible skill 先讀）。"""
    d = _APP.book_dir(book_id)
    return bible_index.rebuild(d)


async def bible_merge(book_id: str, req: Request):
    """把勾選的疑似重複併入保留的那一份。舊檔移到 bible/_merged/，不刪除。"""
    d = _APP.book_dir(book_id)
    body = await req.json()
    if _APP.RUNNER.running_for(book_id):
        raise HTTPException(409, "Claude 正在處理這本書，請等任務結束再合併設定。")
    report = _APP.wrap(lambda: bible_index.merge(d, body.get("canonical"), body.get("duplicates") or []))
    bible_index.rebuild(d)
    return report


async def bible_set_category(book_id: str, req: Request):
    """批次改設定檔的「分類」（世界觀）、「定位」（角色）、「狀態」。先全部檢查，通過才寫入。"""
    d = _APP.book_dir(book_id)
    body = await req.json()
    cat = body.get("category")
    role = body.get("role")
    status = body.get("status")
    files = body.get("files") or []
    if cat is None and role is None and status is None:
        raise HTTPException(400, "沒有要改的內容")
    # 介面送中文顯示字或英文 ID 都收（fmkeys 換算），寫回時照檔案格式
    if cat is not None and fmkeys.value_en("category", cat) not in {e for e, _ in fmkeys.VALUES["category"]}:
        raise HTTPException(400, "分類不在固定清單內")
    if role is not None and fmkeys.value_en("role", role) not in {e for e, _ in fmkeys.VALUES["role"]}:
        raise HTTPException(400, "定位不在固定清單內")
    if status is not None and fmkeys.value_en("status", status) not in ("canon", "draft"):
        raise HTTPException(400, "狀態只能是 正式 或 草稿")
    if not isinstance(files, list) or not files:
        raise HTTPException(400, "沒有選取項目")
    if _APP.RUNNER.running_for(book_id):
        raise HTTPException(409, "Claude 正在處理這本書，請等任務結束再改分類。")
    targets = []
    for rel in files:
        if not isinstance(rel, str):
            raise HTTPException(400, "檔案路徑格式錯誤")
        norm = rel.replace("\\", "/").lstrip("/")
        p = _APP.wrap(lambda: project.safe_path(d, norm))
        allowed = (layout.CHARACTERS + "/", layout.FACTIONS + "/", layout.WORLD + "/")
        if not norm.startswith(allowed) or not p.endswith(".md") or not os.path.isfile(p):
            raise HTTPException(400, "只能改 bible/characters、bible/factions、bible/world 裡的 .md 檔：" + rel)
        if cat is not None and not norm.startswith(layout.WORLD + "/"):
            raise HTTPException(400, "只有世界觀可以改分類：" + rel)
        if role is not None and not norm.startswith(layout.CHARACTERS + "/"):
            raise HTTPException(400, "只有角色可以改定位：" + rel)
        targets.append(p)
    for p in targets:
        text = project.read_text(p)
        if cat is not None:
            text = project.set_frontmatter_field(text, "category", cat)
        if role is not None:
            text = project.set_frontmatter_field(text, "role", role)
        if status is not None:
            text = project.set_frontmatter_field(text, "status", status)
        native.tracking.backup(d, p, "改分類前")
        project.write_atomic(p, text)
    return {"ok": True, "updated": len(targets)}


def build_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.get("/api/books/{book_id}/bible")(book_bible)
    return router


def build_delete_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.post("/api/books/{book_id}/bible/delete")(book_bible_delete)
    return router


def build_tracking_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.get("/api/books/{book_id}/tracking")(book_tracking)
    router.get("/api/books/{book_id}/reverse")(reverse_info)
    router.get("/api/books/{book_id}/reverse/diff")(reverse_diff)
    router.get("/api/books/{book_id}/reverse/cards")(reverse_cards)
    router.post("/api/books/{book_id}/reverse/{op}")(reverse_op)
    router.get("/api/books/{book_id}/contract")(contract_get)
    router.post("/api/books/{book_id}/contract")(contract_build)
    return router


def build_relations_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.post("/api/books/{book_id}/tracking/reader/{op}")(reader_draft_op)
    router.post("/api/books/{book_id}/tracking/foreshadow/{op}")(foreshadow_draft_op)
    router.post("/api/books/{book_id}/tracking/relations/{op}")(relations_op)
    return router


def build_index_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.get("/api/books/{book_id}/bible/index")(bible_index_view)
    router.post("/api/books/{book_id}/bible/index/rebuild")(bible_index_rebuild)
    router.post("/api/books/{book_id}/bible/merge")(bible_merge)
    router.post("/api/books/{book_id}/bible/category")(bible_set_category)
    return router
