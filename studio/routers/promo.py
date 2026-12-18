# -*- coding: utf-8 -*-
"""宣傳頁：圖卡素材、金句清單、提案簡報。"""
from fastapi import APIRouter, Request

from studio import promo

_APP = None


def promo_source(book_id: str, spoilers: int = 0):
    return _APP.wrap(lambda: promo.source(_APP.book_dir(book_id), bool(spoilers)))


def promo_quotes(book_id: str, no: int):
    return {"quotes": _APP.wrap(lambda: promo.quotes(_APP.book_dir(book_id), no))}


async def promo_deck(book_id: str, req: Request):
    d = _APP.book_dir(book_id)
    opts = await req.json()
    return _APP.wrap(lambda: promo.build_deck(d, opts))


def build_router(appmod):
    global _APP
    _APP = appmod
    router = APIRouter()
    router.get("/api/books/{book_id}/promo")(promo_source)
    router.get("/api/books/{book_id}/promo/quotes/{no}")(promo_quotes)
    router.post("/api/books/{book_id}/promo/deck")(promo_deck)
    return router
