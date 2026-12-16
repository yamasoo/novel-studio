# -*- coding: utf-8 -*-
"""章節、審查／修訂、恢復稿、草稿升格與候選稿套用。"""
import os
from fastapi import HTTPException, Request, APIRouter
from fastapi.responses import JSONResponse
from studio import layout
from studio import actions, bible_index, context, goals, illust, lang as lang_mod, native, project, promote, recovery, revision, runner as runner_mod, shared, webdav as webdav_mod


_APP = None


def _bind(appmod):
    global _APP
    _APP = appmod


def goal_result(book_id: str, no: int):
    d = _APP.book_dir(book_id)
    _, card = context.card_text(d, no)
    return {"goals": goals.freeze_goals(card), "result": goals.load(d, no)}


def review_result(book_id: str, no: int):
    return {"review": revision.load_review(_APP.book_dir(book_id), no)}


def revision_result(book_id: str, no: int):
    rec = revision.load_revision(_APP.book_dir(book_id), no)
    if rec:
        rec.pop("base_text", None)
        rec.pop("new_text", None)
    return {"revision": rec}


async def revision_apply(book_id: str, no: int, req: Request):
    d = _APP.book_dir(book_id)
    _APP._guard_pipeline(book_id)
    if _APP.RUNNER.running_for(book_id):
        raise HTTPException(409, "還有任務在執行，請稍後再套用。")
    body = await req.json()
    return _APP.wrap(lambda: revision.apply_revision(d, no, body.get("choices") or {}, _APP.check_text))


def revision_discard(book_id: str, no: int):
    revision.discard_revision(_APP.book_dir(book_id), no)
    return {"ok": True}


def recoveries(book_id: str):
    return recovery.list_all(_APP.book_dir(book_id))


def recovery_get(book_id: str, rid: str):
    return _APP.wrap(lambda: recovery.load(_APP.book_dir(book_id), rid))


def recovery_discard(book_id: str, rid: str):
    _APP.wrap(lambda: recovery.discard(_APP.book_dir(book_id), rid))
    return {"ok": True}


def recovery_to_candidate(book_id: str, rid: str):
    """直接把恢復稿存成候選稿（不續寫）。"""
    d = _APP.book_dir(book_id)
    rec = _APP.wrap(lambda: recovery.load(d, rid))
    if not rec.get("chapter"):
        raise HTTPException(400, "這份恢復稿不屬於任何章節")
    no = int(rec["chapter"])
    title, text, _ = native._split_output(rec["text"], no, native._card_title(d, no))
    cand = layout.path(d, layout.CANDIDATES)
    os.makedirs(cand, exist_ok=True)
    old = project._scan_dir(cand).get(no)
    if old:
        native.tracking.backup(d, os.path.join(cand, old), layout.CANDIDATES)
        os.remove(os.path.join(cand, old))
    name = layout.chapter_md(no)            # 章名在正文的一級標題裡（_split_output 保證有）
    fixed, _ = _APP.check_text.fix_punct(text)
    project.write_atomic(os.path.join(cand, name), fixed)
    recovery.discard(d, rid)
    return {"path": layout.CANDIDATES + "/" + name, "chapter": no}


def book_chapters(book_id: str):
    d = _APP.book_dir(book_id)
    rows = project.scan_chapters(d)
    covers = illust.chapter_covers(d)
    if covers:
        for r in rows:
            c = covers.get(r["no"])
            if c:
                r["cover"] = c
    return rows


def book_drafts(book_id: str):
    """草稿轉正式（程式化）：每份草稿的目標路徑與同名衝突。"""
    d = _APP.book_dir(book_id)
    return JSONResponse({"drafts": promote.plan(d)}, headers={"Cache-Control": "no-store"})


async def book_drafts_promote(book_id: str, req: Request):
    """把勾選的草稿搬到正式資料夾（程式寫 status: canon）；同名衝突不覆蓋，除非 overwrite=true。"""
    d = _APP.book_dir(book_id)
    body = await req.json()
    if _APP.RUNNER.running_for(book_id):
        raise HTTPException(409, "還有任務在執行，請等任務結束再轉正式。")
    files = body.get("files")
    if files is not None and not isinstance(files, (list, str)):
        raise HTTPException(400, "files 要是清單")
    res = _APP.wrap(lambda: promote.promote(d, files, bool(body.get("overwrite"))))
    try:
        bible_index.rebuild(d)
    except Exception:
        pass
    return res


async def check_file(book_id: str, req: Request):
    d = _APP.book_dir(book_id)
    body = await req.json()
    p = _APP.wrap(lambda: project.safe_path(d, body.get("path")))
    if not os.path.isfile(p):
        raise HTTPException(404, "檔案不存在")
    wl = _APP.check_text.load_whitelist(d)
    res = _APP.check_text.check_file(p, wl)
    rel = project.rel_of(d, p)
    if rel.startswith((layout.MANUSCRIPT, layout.CANDIDATES)):
        res["問題"] += shared.style_deviation_findings(d, project.read_text(p))
    return res


def accept(book_id: str, no: int, provider: str = None):
    d = _APP.book_dir(book_id)
    _APP._guard_pipeline(book_id)
    prov = _APP.get_provider(provider)
    if _APP.RUNNER.running_for(book_id):
        raise HTTPException(409, "還有任務在執行，請稍後再採用。")
    path = _APP.wrap(lambda: project.accept_candidate(d, no))
    webdav_mod.auto_sync_book_async(_APP.HERE, _APP.CONFIG, d)
    params = {"chapter": no, "path": path}
    title, prompt = actions.build("accept", params, book_id, lang=lang_mod.book_lang(d))
    job = _APP.RUNNER.start(_APP.attach_wb_check(runner_mod.Job(book_id, d, title, prompt, meta={"action": "accept", "params": params},
                                                      provider=prov), d, "accept", params, prov))
    return {"path": path, "job": job.to_dict()}


async def reject(book_id: str, no: int, req: Request):
    d = _APP.book_dir(book_id)
    _APP._guard_pipeline(book_id)
    body = await req.json()
    params = {"chapter": no, "note": body.get("note", "")}
    title, prompt = actions.build("reject", params, book_id, lang=lang_mod.book_lang(d))
    try:
        job = _APP.RUNNER.start(runner_mod.Job(book_id, d, title, prompt, meta={"action": "reject", "params": params},
                                          provider=_APP.get_provider(body.get("provider"))))
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    return {"job": job.to_dict()}


def discard(book_id: str, no: int):
    d = _APP.book_dir(book_id)
    _APP.wrap(lambda: project.discard_candidate(d, no))
    return {"ok": True}


def build_review_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.get("/api/books/{book_id}/goals/{no}")(goal_result)
    router.get("/api/books/{book_id}/review/{no}")(review_result)
    router.get("/api/books/{book_id}/revision/{no}")(revision_result)
    router.post("/api/books/{book_id}/revision/{no}/apply")(revision_apply)
    router.post("/api/books/{book_id}/revision/{no}/discard")(revision_discard)
    router.get("/api/books/{book_id}/recoveries")(recoveries)
    router.get("/api/books/{book_id}/recoveries/{rid}")(recovery_get)
    router.post("/api/books/{book_id}/recoveries/{rid}/discard")(recovery_discard)
    router.post("/api/books/{book_id}/recoveries/{rid}/candidate")(recovery_to_candidate)
    return router


def build_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.get("/api/books/{book_id}/chapters")(book_chapters)
    return router


def build_drafts_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.get("/api/books/{book_id}/drafts")(book_drafts)
    router.post("/api/books/{book_id}/drafts/promote")(book_drafts_promote)
    return router


def build_candidate_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.post("/api/books/{book_id}/check")(check_file)
    router.post("/api/books/{book_id}/candidate/{no}/accept")(accept)
    router.post("/api/books/{book_id}/candidate/{no}/reject")(reject)
    router.post("/api/books/{book_id}/candidate/{no}/discard")(discard)
    return router
