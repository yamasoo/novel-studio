# -*- coding: utf-8 -*-
"""大綱、卷、備份、卡檢查、過時提示與文件修訂。"""
from fastapi import HTTPException, Query, Request, APIRouter
from fastapi.responses import JSONResponse
from studio import backups, project, revision, upcheck, upstream, volume


_APP = None


def _bind(appmod):
    global _APP
    _APP = appmod


def book_backups(book_id: str):
    """.studio/backup 的備份清單（新→舊）＋子資料夾（illust、反推備份等）。"""
    d = _APP.book_dir(book_id)
    return JSONResponse(_APP.wrap(lambda: backups.list_backups(d)), headers={"Cache-Control": "no-store"})


def book_backup_detail(book_id: str, name: str):
    """一份備份的內容與（對目前目標檔的）逐段差異。"""
    d = _APP.book_dir(book_id)
    return _APP.wrap(lambda: backups.detail(d, name))


async def book_backup_restore(book_id: str, req: Request):
    """還原一份備份：先備份目前的目標檔，再原子寫回。"""
    d = _APP.book_dir(book_id)
    body = await req.json()
    name = str(body.get("name") or "")
    target = str(body.get("target") or "")
    if _APP.RUNNER.running_for(book_id):
        raise HTTPException(409, "還有任務在執行，請等任務結束再還原。")
    return _APP.wrap(lambda: backups.restore(d, name, target))


def book_outline(book_id: str):
    return JSONResponse(project.outline_files(_APP.book_dir(book_id)), headers={"Cache-Control": "no-store"})


def book_volumes(book_id: str):
    """卷先行的狀態：正式卷綱、草稿、下一個卷號與建議起始章。"""
    d = _APP.book_dir(book_id)
    vols = volume.list_volumes(d)
    _idx = upstream.Index(d)
    for _v in vols:
        _c = _idx.check(_v["rel"])
        _v["stale"] = bool(_c and _c["stale"])
    data = {"volumes": vols, "drafts": volume.drafts(d),
            "plans": volume.plan_drafts(d), "revisions": volume.revisions(d),
            "next": volume.next_no(d), "from": volume.next_start(d)}
    # 草稿一產生就要看得到：不要讓瀏覽器拿舊的卷況
    return JSONResponse(data, headers={"Cache-Control": "no-store"})


async def book_volume_adopt(book_id: str, req: Request):
    """採用卷綱草稿：搬到正式卷綱、狀態改「已確認」。"""
    _APP._guard_book(book_id)
    d = _APP.book_dir(book_id)
    body = await req.json()
    try:
        no = int(body.get("volume"))
    except (TypeError, ValueError):
        raise HTTPException(400, "缺少卷號")
    res = _APP.wrap(lambda: volume.adopt(d, no))
    return {"rel": res["rel"], "warnings": res["warnings"],
            "volumes": volume.list_volumes(d), "drafts": volume.drafts(d)}


def book_volume_revision(book_id: str, no: int):
    """修訂草稿與正式卷綱的 diff（給作者看過再套用）。"""
    d = _APP.book_dir(book_id)
    info = _APP.wrap(lambda: volume.revision_info(d, no))
    if not info:
        raise HTTPException(404, "找不到這一卷的修訂草稿")
    return info


async def book_volume_revision_apply(book_id: str, req: Request):
    """套用修訂草稿：備份正式卷綱、狀態改「已確認」、同步全書大綱，刪掉草稿。"""
    d = _APP.book_dir(book_id)
    body = await req.json()
    try:
        no = int(body.get("volume"))
    except (TypeError, ValueError):
        raise HTTPException(400, "缺少卷號")
    choices = body.get("choices") if isinstance(body.get("choices"), dict) else None
    res = _APP.wrap(lambda: volume.apply_revision(d, no, choices))
    return {"rel": res["rel"], "warnings": res["warnings"],
            "volumes": volume.list_volumes(d), "revisions": volume.revisions(d)}


async def book_volume_outline_sync(book_id: str, req: Request):
    """把已採用的卷綱重新同步進全書大綱（補卷契約；只補不覆蓋）。"""
    d = _APP.book_dir(book_id)
    body = await req.json()
    try:
        no = int(body.get("volume"))
    except (TypeError, ValueError):
        raise HTTPException(400, "缺少卷號")
    warnings = _APP.wrap(lambda: volume.sync_outline(d, no))
    return {"warnings": warnings, "volumes": volume.list_volumes(d)}


def book_card_check(book_id: str, from_: int = Query(None, alias="from"), to: int = None):
    """章綱體檢：拿角色設定回頭對章綱（正文還沒寫就先抓劇透）。"""
    d = _APP.book_dir(book_id)
    a, b = int(from_ or 1), int(to or from_ or 1)
    a, b = min(a, b), max(a, b)
    rows = _APP.wrap(lambda: upcheck.findings(d, a, b, cards=True))
    return {"range": [a, b], "findings": rows, "count": len(rows)}


def book_stale(book_id: str):
    d = _APP.book_dir(book_id)
    idx = upstream.Index(d)
    out = []
    for rel in upstream.all_rels(d):
        chk = idx.check(rel)
        if chk:
            out.append({k: chk[k] for k in ("rel", "kind", "stale", "recorded", "current")})
    return JSONResponse({"items": out}, headers={"Cache-Control": "no-store"})


async def book_stale_ack(book_id: str, req: Request):
    """作者按「維持現狀」：把目前的上游雜湊記成新基準（先備份原檔）。"""
    d = _APP.book_dir(book_id)
    body = await req.json()
    rel = str(body.get("rel") or "").replace("\\", "/").lstrip("/")
    if not upstream.kind_of(rel):
        raise HTTPException(400, "這份文件不在上游雜湊追蹤範圍內")
    _APP.wrap(lambda: project.safe_path(d, rel))
    if _APP.RUNNER.running_for(book_id):
        raise HTTPException(409, "還有任務在執行，請等任務結束再改。")
    return _APP.wrap(lambda: upstream.ack(d, rel))


def book_doc_revision(book_id: str, rel: str = ""):
    d = _APP.book_dir(book_id)
    if not rel:
        return {"pending": revision.pending_doc_revisions(d)}
    rel = rel.replace("\\", "/").lstrip("/")
    rec = revision.load_doc_revision(d, rel)
    if not rec:
        return {"revision": None}
    for k in ("base_text", "new_text"):
        rec.pop(k, None)
    return {"revision": rec}


async def book_doc_revision_apply(book_id: str, req: Request):
    d = _APP.book_dir(book_id)
    body = await req.json()
    rel = str(body.get("rel") or "").replace("\\", "/").lstrip("/")
    choices = body.get("choices") or {}
    if not isinstance(choices, dict):
        raise HTTPException(400, "choices 格式錯誤")
    if _APP.RUNNER.running_for(book_id):
        raise HTTPException(409, "還有任務在執行，請等任務結束再套用。")
    return _APP.wrap(lambda: revision.apply_doc_revision(d, rel, choices))


async def book_doc_revision_discard(book_id: str, req: Request):
    d = _APP.book_dir(book_id)
    body = await req.json()
    rel = str(body.get("rel") or "").replace("\\", "/").lstrip("/")
    _APP.wrap(lambda: revision.discard_doc_revision(d, rel))
    return {"ok": True}


def build_backups_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.get("/api/books/{book_id}/backups")(book_backups)
    router.get("/api/books/{book_id}/backups/detail")(book_backup_detail)
    router.post("/api/books/{book_id}/backups/restore")(book_backup_restore)
    return router


def build_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.get("/api/books/{book_id}/outline")(book_outline)
    router.get("/api/books/{book_id}/volumes")(book_volumes)
    router.post("/api/books/{book_id}/volumes/adopt")(book_volume_adopt)
    router.get("/api/books/{book_id}/volumes/revision/{no}")(book_volume_revision)
    router.post("/api/books/{book_id}/volumes/revision/apply")(book_volume_revision_apply)
    router.post("/api/books/{book_id}/volumes/outline-sync")(book_volume_outline_sync)
    router.get("/api/books/{book_id}/card-check")(book_card_check)
    router.get("/api/books/{book_id}/stale")(book_stale)
    router.post("/api/books/{book_id}/stale/ack")(book_stale_ack)
    return router


def build_doc_revision_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.get("/api/books/{book_id}/doc-revision")(book_doc_revision)
    router.post("/api/books/{book_id}/doc-revision/apply")(book_doc_revision_apply)
    router.post("/api/books/{book_id}/doc-revision/discard")(book_doc_revision_discard)
    return router
