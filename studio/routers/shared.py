# -*- coding: utf-8 -*-
"""共用庫（_shared/）的文風、章節結構與作者偏好。"""
import os
from fastapi import HTTPException, Request, APIRouter
from studio import fmkeys, layout
from studio import actions, context, importer, lang as lang_mod, native, project, prompts, runner as runner_mod, shared, style_design


_APP = None


def _bind(appmod):
    global _APP
    _APP = appmod


def _sample_text(body):
    """文風分析的樣本：貼上的文字、上傳的檔案，或某本書的正文。"""
    src = body.get("source")
    if src == "book":
        d = _APP.book_dir(body.get("book") or "")
        a = int(body["from"]) if body.get("from") else None
        b = int(body["to"]) if body.get("to") else None
        text = shared.book_sample(d, a, b)
        if not text.strip():
            raise HTTPException(400, "這本書在這個範圍內沒有正文")
        return text, shared.book_names(d)
    if src in ("text", "files"):
        payload = {"text": body.get("text") or ""} if src == "text" else {"files": body.get("files") or []}
        parts = _APP.wrap(lambda: importer.load_sources(payload))
        return "\n\n".join(p[1] for p in parts), []
    return None, []


def shared_overview():
    lib = _APP.library()
    d = shared.shared_dir(lib)
    prefs = os.path.join(d, layout.SHARED_PREFS)
    banned = _APP.check_text.parse_banned(project.read_text(prefs)) if os.path.isfile(prefs) else []
    return {"dir": d, "exists": os.path.isdir(d), "styles": _APP.wrap(lambda: shared.list_styles(lib)),
            "structures": _APP.wrap(lambda: shared.list_structures(lib)),
            "prefs": {"exists": os.path.isfile(prefs), "banned": len(banned),
                      "active": bool(os.path.isfile(prefs) and shared._meaningful(project.read_text(prefs)))},
            "books": _APP._book_list(),
            "book_langs": {b: lang_mod.book_lang(_APP.book_dir(b)) for b in _APP._book_list()}}   # 套用時，語言不同的書要標出來


def shared_init():
    d = _APP.wrap(lambda: shared.shared_dir(_APP.library(), create=True))
    return {"dir": d}


def shared_file(path: str):
    lib = _APP.library()
    if path.startswith("preset:"):
        p = os.path.join(shared.PRESET_DIR, os.path.basename(path[7:]))
        readonly = True
    else:
        p = _APP.wrap(lambda: shared.safe_shared_path(lib, path))
        readonly = False
    if not os.path.isfile(p):
        raise HTTPException(404, "檔案不存在")
    text = project.read_text(p)
    raw = project.split_frontmatter_raw(text)[0]
    # 內建結構的檔名是英文 ID（three-act.md），文件列顯示 frontmatter 的 name（三幕式）
    title = str(raw.get("name") or "") if readonly else ""
    return {"path": path, "text": text, "mtime": os.path.getmtime(p), "chars": project.count_chars(text),
            "readonly": readonly, "metrics": shared.parse_metrics(text),
            "fm_view": fmkeys.view(raw), "title": title}


async def shared_file_put(req: Request):
    body = await req.json()
    path = body.get("path") or ""
    if path.startswith("preset:"):
        raise HTTPException(400, "內建結構不能直接修改，請先「複製到我的結構」")
    p = _APP.wrap(lambda: shared.safe_shared_path(_APP.library(), path))
    if not p.endswith(".md"):
        raise HTTPException(400, "只能編輯 .md 檔案")
    if os.path.isfile(p) and body.get("mtime") and abs(os.path.getmtime(p) - float(body["mtime"])) > 0.001:
        raise HTTPException(409, "檔案在你編輯期間被修改過了。請複製你的修改，重新載入後再存。")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(body.get("text", ""))
    return {"ok": True, "mtime": os.path.getmtime(p)}


async def shared_style_new(req: Request):
    body = await req.json()
    lib = _APP.library()
    src = body.get("source") or "blank"
    if src == "copy_book":
        d = _APP.book_dir(body.get("book") or "")
        return _APP.wrap(lambda: shared.create_style(lib, body.get("name"), source=("book", d)))
    # 語言：用某本書的正文當樣本就是那本書的語言，其他（貼上、上傳、空白範本）用選的語言
    lang = lang_mod.book_lang(_APP.book_dir(body.get("book") or "")) if src == "book" else lang_mod.normalize(body.get("lang"))
    prompts.set_lang(lang)      # 文字指標與範本都依這個語言挑
    text, names = _sample_text(body)
    if text:
        _APP.wrap(lambda: shared.analyze(text, names))  # 樣本太短時先報錯
    return _APP.wrap(lambda: shared.create_style(lib, body.get("name"), sample_text=text, exclude=names, lang=lang))


def _shared_style_path(name):
    safe_name = _APP.wrap(lambda: shared._name_ok(name))
    styles_dir = os.path.realpath(os.path.join(shared.shared_dir(_APP.library()), layout.SHARED_STYLES))
    p = os.path.realpath(os.path.join(styles_dir, safe_name + ".md"))
    try:
        if os.path.commonpath([styles_dir, p]) != styles_dir or p == styles_dir:
            raise HTTPException(400, "無效的文風名稱")
    except ValueError:
        raise HTTPException(400, "無效的文風名稱")
    return p


async def shared_style_restat(name: str, req: Request):
    body = await req.json()
    text, names = _sample_text(body)
    if not text:
        raise HTTPException(400, "請提供樣本文字")
    p = _shared_style_path(name)
    if not os.path.isfile(p):
        raise HTTPException(404, "找不到這個文風")
    m = _APP.wrap(lambda: shared.analyze(text, names))
    t = shared.put_metrics(project.read_text(p), m)
    project.write_atomic(p, t)
    return {"metrics": m}


async def shared_style_apply(name: str, req: Request):
    body = await req.json()
    _APP._guard_book(body.get("book"))
    return {"path": _APP.wrap(lambda: shared.apply_style(_APP.library(), name, _APP.book_dir(body.get("book") or "")))}


async def shared_style_compare(name: str, req: Request):
    body = await req.json()
    p = _shared_style_path(name)
    if not os.path.isfile(p):
        raise HTTPException(404, "找不到這個文風")
    target = shared.parse_metrics(project.read_text(p))
    if not target:
        raise HTTPException(400, "這個文風還沒有文字指標，請先「重新統計」")
    text, names = _sample_text(dict(body, source=body.get("source") or "book"))
    actual = _APP.wrap(lambda: shared.analyze(text, names))
    return {"rows": shared.compare(target, actual), "actual": actual}


def start_shared_style(body):
    """請 AI 設計／調整／試寫共用文風（任務掛在 _shared 底下）；回傳啟動後的任務。"""
    lib = _APP.library()
    params = {k: body.get(k) for k in ("mode", "name", "genre", "feel", "refs", "pov", "readers", "avoid", "note", "overwrite")}
    text, names = _sample_text(body)
    params["sample"] = text or ""
    params["exclude"] = ",".join(names)
    shared.shared_dir(lib, create=True)
    d = _APP.book_dir(shared.SHARED)
    try:
        info = style_design.prepare(lib, params)
    except (style_design.DesignError, shared.SharedError) as e:
        raise HTTPException(400, str(e))
    prov = _APP.get_provider(body.get("provider"))
    lang = lang_mod.normalize(body.get("lang") or prompts.cur_lang())
    params["lang"] = lang          # 共用庫沒有「書的語言」：任務照介面選的語言組提示詞
    prompts.set_lang(lang)
    title = actions.build("style_design", params, shared.SHARED, lang=lang)[0]
    try:
        if prov.get("type") == "claude_code":
            job = runner_mod.Job(shared.SHARED, d, title, style_design.claude_prompt(info, params, _APP.PLUGIN_DIR),
                                 provider=prov, meta={"action": "style_design", "params": {k: v for k, v in params.items() if k != "sample"}})

            def after(j):
                try:
                    j.result = style_design.finish(lib, info, j.result or "")
                except style_design.DesignError as e:
                    raise RuntimeError(str(e))
                j.emit("result", text=j.result)
            job.after = after
        else:
            job = runner_mod.Job(shared.SHARED, d, title, "（由工作台組裝）", provider=prov,
                                 meta={"action": "style_design", "params": params})
        job = _APP.RUNNER.start(job)
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    return job


async def shared_style_design(req: Request):
    """請 AI 設計／調整／試寫共用文風（任務掛在 _shared 底下）。"""
    return start_shared_style(await req.json()).to_dict()


async def shared_style_save(req: Request):
    body = await req.json()
    return _APP.wrap(lambda: shared.save_style_from_book(_APP.library(), body.get("name"), _APP.book_dir(body.get("book") or ""),
                                                    bool(body.get("overwrite"))))


def shared_delete(kind: str, name: str):
    if kind not in ("styles", "structures"):
        raise HTTPException(404, "不支援")
    _APP.wrap(lambda: shared.delete_item(_APP.library(), "style" if kind == "styles" else "structure", name))
    return {"ok": True}


async def shared_structure_new(req: Request):
    body = await req.json()
    if body.get("copy_preset"):
        return _APP.wrap(lambda: shared.copy_preset(_APP.library(), body["copy_preset"], body.get("name")))
    return _APP.wrap(lambda: shared.new_structure(_APP.library(), body.get("name"), lang=body.get("lang")))


async def shared_structure_apply(name: str, req: Request):
    body = await req.json()
    _APP._guard_book(body.get("book"))
    d = _APP.book_dir(body.get("book") or "")
    return {"path": _APP.wrap(lambda: shared.apply_structure(_APP.library(), name, body.get("origin") or "mine", d,
                                                        bool(body.get("default")), bool(body.get("overwrite"))))}


def book_structures(book_id: str, chapter: int = None):
    d = _APP.book_dir(book_id)
    out = {"list": shared.book_structures(d)}
    if chapter:
        name, _, src = shared.structure_for(d, chapter, target_length=native._target_chars(d, chapter))
        _, card = context.card_text(d, chapter)
        fm = project.split_frontmatter(card)[0] if card else {}
        out["chapter"] = {"assigned": str(fm.get("structure") or ""), "effective": name, "from": src, "has_card": bool(card)}  # literal-ok: frontmatter 鍵，P2 換
    return out


async def book_structure_default(book_id: str, req: Request):
    body = await req.json()
    _APP._guard_book(book_id)
    _APP.wrap(lambda: shared.set_book_default(_APP.book_dir(book_id), body.get("name") or None))
    return {"ok": True}


def book_structure_apply_presets(book_id: str):
    _APP._guard_book(book_id)
    return _APP.wrap(lambda: shared.apply_all_presets(_APP.library(), _APP.book_dir(book_id)))


async def chapter_structure(book_id: str, no: int, req: Request):
    body = await req.json()
    _APP._guard_book(book_id)
    _APP.wrap(lambda: shared.set_chapter_structure(_APP.book_dir(book_id), no, body.get("name") or None))
    return {"ok": True}


async def book_style_compare(book_id: str, req: Request):
    """本書的 bible/style.md 文字指標 vs 正文實際統計。"""
    body = await req.json()
    d = _APP.book_dir(book_id)
    sp = layout.path(d, layout.STYLE)
    target = shared.parse_metrics(project.read_text(sp)) if os.path.isfile(sp) else {}
    text, names = _sample_text(dict(body, source="book", book=book_id))
    actual = _APP.wrap(lambda: shared.analyze(text, names))
    return {"rows": shared.compare(target, actual) if target else [], "actual": actual, "has_target": bool(target)}


def build_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.get("/api/shared")(shared_overview)
    router.post("/api/shared/init")(shared_init)
    router.get("/api/shared/file")(shared_file)
    router.put("/api/shared/file")(shared_file_put)
    router.post("/api/shared/styles")(shared_style_new)
    router.post("/api/shared/styles/{name}/restat")(shared_style_restat)
    router.post("/api/shared/styles/{name}/apply")(shared_style_apply)
    router.post("/api/shared/styles/{name}/compare")(shared_style_compare)
    router.post("/api/shared/styles/design")(shared_style_design)
    router.post("/api/shared/styles/save")(shared_style_save)
    router.delete("/api/shared/{kind}/{name}")(shared_delete)
    router.post("/api/shared/structures")(shared_structure_new)
    router.post("/api/shared/structures/{name}/apply")(shared_structure_apply)
    router.get("/api/books/{book_id}/structures")(book_structures)
    router.post("/api/books/{book_id}/structures/default")(book_structure_default)
    router.post("/api/books/{book_id}/structures/apply-presets")(book_structure_apply_presets)
    router.post("/api/books/{book_id}/chapters/{no}/structure")(chapter_structure)
    router.post("/api/books/{book_id}/style-compare")(book_style_compare)
    return router
