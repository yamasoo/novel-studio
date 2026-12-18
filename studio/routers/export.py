# -*- coding: utf-8 -*-
"""匯出、下載與 WebDAV。"""
import os
from fastapi import HTTPException, Request, APIRouter
from fastapi.responses import FileResponse
from urllib.parse import quote
from studio import export, webdav as webdav_mod


_APP = None


def _bind(appmod):
    global _APP
    _APP = appmod


def export_meta(book_id: str):
    return export.meta(_APP.book_dir(book_id))


async def export_run(book_id: str, req: Request):
    d = _APP.book_dir(book_id)
    opts = await req.json()
    return _APP.wrap(lambda: export.export(d, opts))


def export_download(book_id: str, name: str, view: int = 0):
    p = _APP.wrap(lambda: export.export_path(_APP.book_dir(book_id), name))
    if name.endswith(".html") and view:      # 直接播放提案簡報；sandbox 讓頁面碰不到工作台的 API
        return FileResponse(p, media_type="text/html; charset=utf-8",
                            headers={"Content-Security-Policy": "sandbox allow-scripts allow-modals", "Cache-Control": "no-store"})
    mt = "application/epub+zip" if name.endswith(".epub") else "text/plain; charset=utf-8"
    return FileResponse(p, media_type=mt,
                        headers={"Content-Disposition": "attachment; filename=\"novel%s\"; filename*=UTF-8''%s"
                                 % (os.path.splitext(name)[1], quote(name))})


def export_delete(book_id: str, name: str):
    _APP.wrap(lambda: export.delete_export(_APP.book_dir(book_id), name))
    return {"ok": True}


def webdav_get():
    return webdav_mod.public_cfg(_APP.HERE, _APP.CONFIG)


async def webdav_save(req: Request):
    body = await req.json()
    wd = webdav_mod.normalize_cfg(body)
    _APP.CONFIG["webdav"] = wd
    _APP.save_config_or_400(_APP.CONFIG)
    if body.get("clear_password"):
        webdav_mod.save_password(_APP.HERE, "")
    elif str(body.get("password") or "").strip():
        webdav_mod.save_password(_APP.HERE, str(body.get("password")).strip())
    return webdav_mod.public_cfg(_APP.HERE, _APP.CONFIG)


async def webdav_test(req: Request):
    body = await req.json()
    wd = webdav_mod.normalize_cfg({**webdav_mod.normalize_cfg(_APP.CONFIG.get("webdav")), **(body or {})})
    pw = str((body or {}).get("password") or "").strip() or webdav_mod.get_password(_APP.HERE)
    try:
        return webdav_mod.test_connection(wd["url"], wd["username"], pw, folder=wd["folder"])
    except webdav_mod.WebDAVError as e:
        raise HTTPException(400, str(e))


async def export_webdav_push(book_id: str, req: Request):
    d = _APP.book_dir(book_id)
    body = await req.json()
    existing_file = str((body or {}).get("file") or "").strip()
    if existing_file:
        exp_res = {"file": existing_file}
        title = str((body or {}).get("title") or "").strip()
    else:
        exp_res = _APP.wrap(lambda: export.export(d, body or {}))
        title = str((body or {}).get("title") or "").strip()
    try:
        wd_res = webdav_mod.push_export(_APP.HERE, _APP.CONFIG, d, exp_res, title=title)
    except webdav_mod.WebDAVError as e:
        raise HTTPException(400, str(e))
    return {**exp_res, "webdav": wd_res}


def build_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.get("/api/books/{book_id}/export")(export_meta)
    router.post("/api/books/{book_id}/export")(export_run)
    router.get("/api/books/{book_id}/exports/{name}")(export_download)
    router.delete("/api/books/{book_id}/exports/{name}")(export_delete)
    router.get("/api/webdav")(webdav_get)
    router.post("/api/webdav")(webdav_save)
    router.post("/api/webdav/test")(webdav_test)
    router.post("/api/books/{book_id}/export/webdav")(export_webdav_push)
    return router
