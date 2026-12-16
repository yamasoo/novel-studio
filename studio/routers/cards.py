# -*- coding: utf-8 -*-
"""卡片與視覺卡（visual cards）。"""
import os
from fastapi import HTTPException, Request, APIRouter
from fastapi.concurrency import run_in_threadpool
from studio import layout
from studio import cards, illust, native, project, providers, textguard, visual_card


_APP = None


def _bind(appmod):
    global _APP
    _APP = appmod


async def book_card_save(book_id: str, req: Request):
    """手動編輯視覺卡（寫進設定檔的「## 繪圖提示」一節）。"""
    body = await req.json()
    d = _APP.book_dir(book_id)
    _APP._guard_book(book_id)
    f = body.get("file") or ""
    if not f.startswith((layout.CHARACTERS + "/", layout.FACTIONS + "/", layout.WORLD + "/")):
        raise HTTPException(400, "只有角色、勢力、世界觀的設定檔可以加視覺卡")
    p = _APP.wrap(lambda: project.safe_path(d, f))
    text = project.read_text(p)
    native.tracking.backup(d, p, "視覺卡")
    card, note = textguard.guard_text(d, illust.write_card(text, {"tags": body.get("tags") or "", "description": body.get("description") or ""}))
    textguard.notify(note)
    project.write_atomic(p, card)
    return {"card": illust.read_card(project.read_text(p))}


def book_visual_cards_list(book_id: str):
    """列出本書所有結構化角色視覺卡（bible/visual-cards/*.md）。"""
    d = _APP.book_dir(book_id)
    return {"items": visual_card.list_cards(d)}


def _find_vcard_for_file(d, f):
    char_name = os.path.splitext(os.path.basename(f))[0]
    try:
        p = project.safe_path(d, f)
        if os.path.isfile(p):
            fm, _ = project.split_frontmatter(project.read_text(p))
            if fm.get("name"):
                char_name = str(fm.get("name")).strip()
    except Exception:
        pass
    return visual_card.find_by_source(d, f, char_name=char_name)


async def book_visual_card_stage_generate(book_id: str, req: Request):
    """用 AI 把中文外觀變化說明轉成結構化英文標籤（服裝 top/bottom/set 與外觀增補 head_add/body_add/accessory_add）。"""
    body = await req.json()
    d = _APP.book_dir(book_id)
    f = (body.get("file") or "").replace("\\", "/")
    notes = str(body.get("notes") or "").strip()
    if not notes:
        raise HTTPException(400, "請先填寫「中文變化說明」，再讓 AI 產生英文欄位")
    prov = _APP.get_provider(body.get("provider"))
    if prov.get("type") == "claude_code":
        raise HTTPException(400, "自動轉英文標籤請選擇 API 執行者（非 Claude Code）")
    found = _find_vcard_for_file(d, f) if f else None
    base_card = found["card"] if found else {}
    base_head = ", ".join((base_card.get("sections") or {}).get("head") or [])
    base_def = (base_card.get("outfits") or {}).get("default") or {}
    base_out = ", ".join((base_def.get("top") or []) + (base_def.get("bottom") or []) + (base_def.get("set") or []))
    label = str(body.get("label") or "").strip()
    sys_p = (
        "You convert a Chinese character appearance/outfit change note into structured English visual tags "
        "for an illustration character card. Output ONLY a JSON object with keys: "
        "top, bottom, set, head_add, body_add, accessory_add (each is an array of short, concrete English visual tag strings). "
        "Rules: "
        "1) Put upper-body garments (shirt, coat, jacket, vest) in `top`; lower-body garments & footwear (trousers, skirt, boots, shoes) in `bottom`; one-piece outfits/dresses/suits in `set` (use `set` only if whole-body outfit, otherwise split into `top` and `bottom`). "
        "2) Put ONLY NEW or CHANGED physical/hair/scar/age traits in `head_add` or `body_add`, and NEW worn accessories (glasses, monocle, gloves, hat, jewelry, bag) in `accessory_add`. Leave arrays empty [] if unchanged. "
        "3) Strictly NO emotion words, NO action/pose words, NO abstract personality adjectives."
    )
    user_p = (
        f"Stage label: {label or '(none)'}\n"
        f"Base head (for reference, do not repeat unchanged traits): {base_head or '(none)'}\n"
        f"Base default outfit (for reference): {base_out or '(none)'}\n"
        f"Chinese description of new stage appearance/outfit:\n{notes}\n\n"
        "Return ONLY valid JSON."
    )

    def _call():
        txt, _ = providers.chat(
            _APP.HERE, prov,
            [{"role": "system", "content": sys_p}, {"role": "user", "content": user_p}],
            json_mode=True, max_tokens=1024, stage="structured",
        )
        return providers.parse_json(txt)

    try:
        data = await run_in_threadpool(_call)
    except Exception as e:
        raise HTTPException(400, "AI 產生失敗：%s" % e)
    if not isinstance(data, dict):
        raise HTTPException(400, "AI 回傳格式不是 JSON 物件")
    return {
        "top": visual_card._str_list(data.get("top")),
        "bottom": visual_card._str_list(data.get("bottom")),
        "set": visual_card._str_list(data.get("set")),
        "head_add": visual_card._str_list(data.get("head_add")),
        "body_add": visual_card._str_list(data.get("body_add")),
        "accessory_add": visual_card._str_list(data.get("accessory_add")),
    }


async def book_visual_card_stage_save(book_id: str, req: Request):
    """新增或更新一筆跨卷外觀階段（追加模式，不覆蓋既有基底外觀與預設服裝）。"""
    body = await req.json()
    d = _APP.book_dir(book_id)
    _APP._guard_book(book_id)
    f = (body.get("file") or "").replace("\\", "/")
    if not f.startswith(layout.CHARACTERS + "/"):
        raise HTTPException(400, "只有角色設定檔可以新增跨卷外觀階段")
    found = _find_vcard_for_file(d, f)
    if not found:
        raise HTTPException(400, "請先建立這名角色的基底視覺卡，再新增跨卷外觀階段")
    stage = body.get("stage") or {}
    outfit = body.get("outfit") or None
    sync_char = bool(body.get("sync_character"))
    rel, saved, chk, synced = visual_card.upsert_stage(d, found["card"], stage, outfit_data=outfit, sync_character=sync_char)
    return {"file": rel, "card": saved, "check": chk, "vn": visual_card.compose_vn_prompts(saved), "synced": synced}


async def book_visual_card_stage_delete(book_id: str, req: Request):
    """刪除單一跨卷外觀階段（保留基底外觀與預設服裝）。"""
    body = await req.json()
    d = _APP.book_dir(book_id)
    _APP._guard_book(book_id)
    f = (body.get("file") or "").replace("\\", "/")
    sid = str(body.get("stage_id") or "").strip()
    found = _find_vcard_for_file(d, f)
    if not found or not sid:
        raise HTTPException(404, "找不到對應的視覺卡或階段")
    rel, saved, chk = visual_card.delete_stage(d, found["card"], sid)
    return {"file": rel, "card": saved, "check": chk, "vn": visual_card.compose_vn_prompts(saved)}


def book_visual_card_by_file(book_id: str, file: str = "", outfit: str = "default"):
    """依角色設定檔路徑取得對應的結構化視覺卡、檢查結果與 VN 提示詞組裝。"""
    d = _APP.book_dir(book_id)
    f = (file or "").replace("\\", "/")
    if not f.startswith(layout.CHARACTERS + "/"):
        return {"exists": False, "supported": False}
    char_name, aliases = os.path.splitext(os.path.basename(f))[0], []
    p = _APP.wrap(lambda: project.safe_path(d, f))
    if os.path.isfile(p):
        fm, _ = project.split_frontmatter(project.read_text(p))
        if fm.get("name"):
            char_name = str(fm.get("name")).strip()
        if isinstance(fm.get("aliases"), list):
            aliases = [str(a).strip() for a in fm.get("aliases") if str(a).strip()]
    found = visual_card.find_by_source(d, f, char_name=char_name)
    if not found:
        stub = visual_card.normalize_card(
            {}, name=char_name, aliases=aliases, source=f, fill_vn_defaults=True
        )
        return {"exists": False, "supported": True, "stub": stub}
    c = found["card"]
    return {
        "exists": True,
        "supported": True,
        "file": found["file"],
        "card": c,
        "check": found["check"],
        "vn": visual_card.compose_vn_prompts(c, outfit=outfit or "default"),
        "comic_markdown": visual_card.render_card(c, include_vn=False),
    }


async def book_visual_card_save(book_id: str, req: Request):
    """儲存結構化角色視覺卡（寫入 bible/visual-cards/<id>.md，並同步摘要至原角色檔）。"""
    body = await req.json()
    d = _APP.book_dir(book_id)
    _APP._guard_book(book_id)
    raw = body.get("card") if isinstance(body.get("card"), dict) else body
    source = str(raw.get("source") or body.get("file") or "").replace("\\", "/")
    if source and not source.startswith(layout.CHARACTERS + "/"):
        raise HTTPException(400, "結構化視覺卡目前僅支援角色設定檔")
    vrel, card, chk = _APP.wrap(lambda: visual_card.save_card(d, raw, backup_tag="視覺卡"))
    if source:
        sp = _APP.wrap(lambda: project.safe_path(d, source))
        if os.path.isfile(sp):
            text = project.read_text(sp)
            native.tracking.backup(d, sp, "視覺卡")
            legacy = illust.sanitize_card(visual_card.to_legacy_card(card), "characters")
            guarded, note = textguard.guard_text(d, illust.write_card(text, legacy))
            textguard.notify(note)
            project.write_atomic(sp, guarded)
    outfit = str(body.get("outfit") or "default")
    return {
        "file": vrel,
        "card": card,
        "check": chk,
        "vn": visual_card.compose_vn_prompts(card, outfit=outfit),
        "comic_markdown": visual_card.render_card(card, include_vn=False),
    }


async def book_cards_approve(book_id: str, req: Request):
    """核可章綱：status → approved（省略 nos＝全部章綱）。"""
    d = _APP.book_dir(book_id)
    body = await req.json()
    nos = body.get("nos")
    if nos is not None and not isinstance(nos, list):
        raise HTTPException(400, "nos 要是章號清單")
    if _APP.RUNNER.running_for(book_id):
        raise HTTPException(409, "還有任務在執行，請等任務結束再改章綱狀態。")
    return _APP.wrap(lambda: cards.approve(d, nos))


async def book_orphan_card_remove(book_id: str, req: Request):
    """孤兒章綱一鍵移到備份（先備份、再移除正式檔）。"""
    d = _APP.book_dir(book_id)
    body = await req.json()
    try:
        no = int(body.get("no"))
    except (TypeError, ValueError):
        raise HTTPException(400, "缺少章號")
    if _APP.RUNNER.running_for(book_id):
        raise HTTPException(409, "還有任務在執行，請等任務結束再移章綱。")
    if not any(x["no"] == no for x in cards.orphans(d)):
        raise HTTPException(400, "第%d章的章綱不在孤兒章綱清單裡" % no)
    return _APP.wrap(lambda: cards.move_to_backup(d, no))


def build_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.post("/api/books/{book_id}/cards")(book_card_save)
    router.get("/api/books/{book_id}/visual-cards")(book_visual_cards_list)
    router.post("/api/books/{book_id}/visual-cards/stage/generate")(book_visual_card_stage_generate)
    router.post("/api/books/{book_id}/visual-cards/stage")(book_visual_card_stage_save)
    router.delete("/api/books/{book_id}/visual-cards/stage")(book_visual_card_stage_delete)
    router.get("/api/books/{book_id}/visual-cards/by-file")(book_visual_card_by_file)
    router.post("/api/books/{book_id}/visual-cards")(book_visual_card_save)
    return router


def build_manage_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.post("/api/books/{book_id}/cards/approve")(book_cards_approve)
    router.post("/api/books/{book_id}/cards/orphan/remove")(book_orphan_card_remove)
    return router
