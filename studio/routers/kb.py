# -*- coding: utf-8 -*-
"""搜尋、取代與知識庫（kb）。"""
import json
from fastapi import HTTPException, Request, APIRouter
from fastapi.concurrency import run_in_threadpool
from studio import kb, search


_APP = None


def _bind(appmod):
    global _APP
    _APP = appmod


def book_search(book_id: str, q: str = "", scopes: str = ""):
    """前文全文搜尋（本機，不用模型）。scopes：manuscript,candidates,outline,bible,tracking（舊的中文 ID 也接受）。"""
    return search.search(_APP.book_dir(book_id), q, [s for s in scopes.split(",") if s] or None)


def _replace_args(body):
    return dict(find=str(body.get("find") or ""), repl=str(body.get("replace") or ""),
                scopes=[s for s in (body.get("scopes") or []) if s] or None,
                regex=bool(body.get("regex")), loose=bool(body.get("loose")), case=body.get("case", True) is not False)


async def book_replace_preview(book_id: str, req: Request):
    """進階搜尋與取代：列出每一處會換成什麼（不寫檔）。"""
    body = await req.json()
    return _APP.wrap(lambda: search.replace_preview(_APP.book_dir(book_id), **_replace_args(body)))


async def book_replace_apply(book_id: str, req: Request):
    """只換勾選的位置；預覽之後被改過的檔案會跳過。每次都留一份原檔，可以復原。"""
    body = await req.json()
    return _APP.wrap(lambda: search.replace_apply(_APP.book_dir(book_id), selected=body.get("selected") or {},
                                             hashes=body.get("hashes") or {}, **_replace_args(body)))


def book_replace_history(book_id: str):
    return {"items": search.replace_history(_APP.book_dir(book_id))}


async def book_replace_undo(book_id: str, req: Request):
    body = await req.json()
    return _APP.wrap(lambda: search.replace_undo(_APP.book_dir(book_id), str(body.get("id") or "")))


def book_kb_list(book_id: str):
    d = _APP.book_dir(book_id)
    return {
        "items": kb.list_all(d),
        "cs_kbs": kb.list_cs_kbs(),
        "supported_ext": sorted(kb.SUPPORTED),
    }


async def book_kb_create(book_id: str, req: Request):
    body = await req.json()
    try:
        item = kb.create(_APP.book_dir(book_id), body.get("name", ""), body.get("description", ""))
    except kb.KBError as e:
        raise HTTPException(400, str(e))
    return {"kb": item}


async def book_kb_update(book_id: str, kb_id: str, req: Request):
    body = await req.json()
    try:
        item = kb.update(_APP.book_dir(book_id), kb_id, body or {})
    except kb.KBError as e:
        raise HTTPException(400, str(e))
    return {"kb": item}


def book_kb_delete(book_id: str, kb_id: str):
    try:
        kb.delete(_APP.book_dir(book_id), kb_id)
    except kb.KBError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


async def book_kb_upload(book_id: str, kb_id: str, req: Request):
    filename = req.headers.get("X-Filename") or "upload.txt"
    data = await req.body()
    try:
        name = kb.add_upload(_APP.book_dir(book_id), kb_id, filename, data)
    except kb.KBError as e:
        raise HTTPException(400, str(e))
    return {"name": name, "size": len(data)}


def book_kb_remove_file(book_id: str, kb_id: str, name: str):
    try:
        kb.remove_upload(_APP.book_dir(book_id), kb_id, name)
    except kb.KBError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


async def book_kb_index(book_id: str, kb_id: str, req: Request):
    full = False
    try:
        raw = await req.body()
        if raw:
            full = bool((json.loads(raw) or {}).get("full"))
    except ValueError:
        pass
    try:
        stats = await run_in_threadpool(kb.build_index, _APP.book_dir(book_id), kb_id, full)
    except kb.KBError as e:
        raise HTTPException(400, str(e))
    return {"stats": stats}


async def book_kb_import_wiki(book_id: str, kb_id: str, req: Request):
    body = await req.json()
    raw_urls = (body or {}).get("urls")
    urls = [l.strip() for l in raw_urls.splitlines() if l.strip()] if isinstance(raw_urls, str) else list(raw_urls or [])
    max_pages = int((body or {}).get("max_pages") or 20)
    reindex = bool((body or {}).get("reindex", True))
    try:
        res = await run_in_threadpool(kb.import_wiki, _APP.book_dir(book_id), kb_id, urls, max_pages, reindex)
    except kb.KBError as e:
        raise HTTPException(400, str(e))
    return res


def book_kb_search(book_id: str, q: str = "", ids: str = "", k: int = 5):
    kb_ids = [x for x in ids.split(",") if x] or None
    return {"hits": kb.search(_APP.book_dir(book_id), q, top_k=k, kb_ids=kb_ids, only_enabled=False)}


async def book_kb_from_cs(book_id: str, req: Request):
    body = await req.json()
    cs_id = str((body or {}).get("cs_kb_id") or "").strip()
    mode = str((body or {}).get("mode") or "mount").strip()
    try:
        item = (kb.clone_cs_kb(_APP.book_dir(book_id), cs_id) if mode == "clone"
                else kb.mount_cs_kb(_APP.book_dir(book_id), cs_id))
    except kb.KBError as e:
        raise HTTPException(400, str(e))
    return {"kb": item}


def build_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.get("/api/books/{book_id}/search")(book_search)
    router.post("/api/books/{book_id}/replace/preview")(book_replace_preview)
    router.post("/api/books/{book_id}/replace/apply")(book_replace_apply)
    router.get("/api/books/{book_id}/replace/history")(book_replace_history)
    router.post("/api/books/{book_id}/replace/undo")(book_replace_undo)
    router.get("/api/books/{book_id}/kb")(book_kb_list)
    router.post("/api/books/{book_id}/kb")(book_kb_create)
    router.put("/api/books/{book_id}/kb/{kb_id}")(book_kb_update)
    router.delete("/api/books/{book_id}/kb/{kb_id}")(book_kb_delete)
    router.post("/api/books/{book_id}/kb/{kb_id}/upload")(book_kb_upload)
    router.delete("/api/books/{book_id}/kb/{kb_id}/files/{name}")(book_kb_remove_file)
    router.post("/api/books/{book_id}/kb/{kb_id}/index")(book_kb_index)
    router.post("/api/books/{book_id}/kb/{kb_id}/import-wiki")(book_kb_import_wiki)
    router.get("/api/books/{book_id}/kb/search")(book_kb_search)
    router.post("/api/books/{book_id}/kb/from-cs")(book_kb_from_cs)
    return router
