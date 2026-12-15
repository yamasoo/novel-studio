# -*- coding: utf-8 -*-
"""書內檔案的讀寫。"""
import os
from fastapi import HTTPException, Request, APIRouter
from studio import fmkeys
from studio import project


_APP = None


def _bind(appmod):
    global _APP
    _APP = appmod


def read_file(book_id: str, path: str):
    d = _APP.book_dir(book_id)
    p = _APP.wrap(lambda: project.safe_path(d, path))
    if not os.path.isfile(p):
        raise HTTPException(404, "檔案不存在")
    text = project.read_text(p)
    fm, body = project.split_frontmatter(text)
    return {"path": project.rel_of(d, p), "text": text, "frontmatter": fm,
            "fm_view": fmkeys.view(project.split_frontmatter_raw(text)[0]),
            "mtime": os.path.getmtime(p), "chars": project.count_chars(text)}


async def write_file(book_id: str, req: Request):
    d = _APP.book_dir(book_id)
    body = await req.json()
    p = _APP.wrap(lambda: project.safe_path(d, body.get("path")))
    if not p.endswith(".md"):
        raise HTTPException(400, "只能編輯 .md 檔案")
    if _APP.RUNNER.running_for(book_id):
        raise HTTPException(409, "Claude 正在處理這本書，請等任務結束再存檔，避免互相覆蓋。")
    if os.path.isfile(p) and body.get("mtime") and abs(os.path.getmtime(p) - float(body["mtime"])) > 0.001:
        raise HTTPException(409, "檔案在你編輯期間被修改過了。請複製你的修改，重新載入後再存。")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    project.write_atomic(p, body.get("text", ""))
    return {"ok": True, "mtime": os.path.getmtime(p)}


def build_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.get("/api/books/{book_id}/file")(read_file)
    router.put("/api/books/{book_id}/file")(write_file)
    return router
