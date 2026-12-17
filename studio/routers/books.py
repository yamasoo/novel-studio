# -*- coding: utf-8 -*-
"""書架、建書、遷移、匯入、番外、漂移、書況與設定。"""
import os
import secrets
import threading
import time
from fastapi import HTTPException, Query, Request, APIRouter
from fastapi.concurrency import run_in_threadpool
from studio import layout
from studio import migrate
from studio import actions, drift, fingerprint, illust, importer, kb, lang as lang_mod, native_files, project, prompts, providers, recovery, reverse, runner as runner_mod, sdna, setup_flow, spawn, spinoff, wb_check


_APP = None


def _bind(appmod):
    global _APP
    _APP = appmod


def import_info():
    return {"has_opencc": importer.has_opencc(), "books": _APP._book_list()}


async def import_preview(req: Request):
    body = await req.json()
    return _APP.wrap(lambda: importer.preview(body.get("payload") or {}, body.get("opts") or {}))


async def import_commit(req: Request):
    body = await req.json()
    lib = _APP.library()
    opts = body.get("opts") or {}
    if body.get("new_book"):
        name = (body.get("new_book") or "").strip()
        _APP.wrap(lambda: importer.plan(body.get("payload") or {}, opts))  # 先確認拆得出章節，再建書
        d = _APP.wrap(lambda: project.create_book(lib, name))
        importer.set_import_lang(d, opts.get("lang"))   # 先記語言，骨架（_templates/style.md 等）、CLAUDE.md 與之後的提示詞才會用對的語言
        native_files.ensure_skeleton(d, _APP.PLUGIN_DIR)
        importer.make_claude_md(d, _APP.PLUGIN_DIR, name)
        book_id = os.path.basename(d)
    else:
        book_id = body.get("book") or ""
        d = _APP.book_dir(book_id)
        _APP._guard_book(book_id)
    r = _APP.wrap(lambda: importer.commit(d, body.get("payload") or {}, opts, _APP.check_text))
    r["book"] = book_id
    return r


SUGGESTED_LIBRARY = os.path.join(os.path.expanduser("~"), "Documents", "小說")  # literal-ok: 建議的書庫位置（使用者自己的資料夾）


def books():
    lib = _APP.CONFIG.get("library")
    items = project.list_books(lib)
    if lib and os.path.isdir(lib):
        for b in items:
            if b.get("is_book") and not b.get("needs_migration"):
                cov = illust.cover_info(os.path.join(lib, b["id"]))
                if cov:
                    b["cover"] = cov["path"]
                    b["cover_mtime"] = cov["mtime"]
    return {"library": lib, "exists": os.path.isdir(lib or ""), "books": items,
            "suggested": SUGGESTED_LIBRARY, "suggested_exists": os.path.isdir(SUGGESTED_LIBRARY),
            "shared_needs_migration": migrate.library_needs_migration(lib)}


def _migrate_view(d, r):
    """移轉結果給前端：路徑改成書內相對路徑。"""
    out = dict(r)
    for k in ("backup", "report"):
        if out.get(k):
            out[k] = os.path.relpath(out[k], d).replace(os.sep, "/")
    return out


async def migrate_book(book_id: str, req: Request):
    body = await req.json() if (await req.body()) else {}
    dry = bool(body.get("dry_run"))
    d = _APP.book_dir(book_id, allow_old=True)
    if not dry:
        _APP._guard_book(book_id)
    r = _migrate_view(d, _APP.wrap(lambda: migrate.migrate(d, dry_run=dry)))
    try:
        r["library"] = migrate.migrate_library(_APP.CONFIG.get("library"), dry_run=dry)
    except project.ProjectError as e:
        r["library_error"] = str(e)
    return r


async def migrate_shared(req: Request):
    body = await req.json() if (await req.body()) else {}
    lib = _APP.CONFIG.get("library")
    if not lib or not os.path.isdir(lib):
        raise HTTPException(400, "書庫資料夾不存在，請先在設定中指定。")
    return {"library": _APP.wrap(lambda: migrate.migrate_library(lib, dry_run=bool(body.get("dry_run"))))}


async def new_book(req: Request):
    body = await req.json()
    lib = _APP.CONFIG.get("library")
    if not lib:
        raise HTTPException(400, "請先設定書庫資料夾")
    mode = str(body.get("mode") or "interview").strip()
    if mode not in ("interview", "skeleton"):
        raise HTTPException(400, "開書方式不對")
    ref = (body.get("ref") or "").strip()
    if mode == "skeleton" and not ref:
        raise HTTPException(400, "用參考書骨架直接開書，要先選一本參考書")
    prov = _APP.get_provider(body.get("provider"))
    if mode == "skeleton" and prov.get("type") == "claude_code":
        raise HTTPException(400, "用骨架直接開書要走 API 的執行者（Claude Code 不行），請先切換執行者。")
    os.makedirs(lib, exist_ok=True)
    resumed = False
    try:
        d = project.create_book(lib, body.get("name", ""))
    except project.ProjectError as e:
        d = project.resumable_book_dir(lib, body.get("name", ""))
        if not d:
            raise HTTPException(400, str(e))
        resumed = True
        _APP._guard_book(os.path.basename(d))     # 上一輪的開書任務還在跑就不要重開
    name = os.path.basename(d)
    if not resumed or body.get("lang"):
        lang_mod.set_book_lang(d, body.get("lang"))   # 先記下這本書的語言，開書訪談的指令與之後的所有提示詞才會用對的語言
    # 一建立就把資料夾與空白範本補齊（CLAUDE.md 仍由開書訪談產生）；訪談中途取消時
    # 書架會把它當成未完成的書顯示，同名再開也能接續同一個資料夾，不必手動刪除。
    _APP.wrap(lambda: native_files.ensure_skeleton(d, _APP.PLUGIN_DIR))
    seeded = []
    if ref:                          # 參考書（P6）：把它的風格指標與章節結構補進新書，全程不呼叫模型
        try:
            ref_dir = _APP.book_dir(ref)
            prompts.set_lang(lang_mod.book_lang(ref_dir))
            fp = fingerprint.build(ref_dir)          # 指紋很貴（大書 10 秒以上）：只算一次，DNA 直接重用
            seeded = spawn.seed(d, name, fp, sdna.build(ref_dir, fp), source=ref)
        except Exception as e:       # 參考書讀不到不該讓「開新書」失敗
            print("（參考書 seed 失敗：%s）" % e, flush=True)
        finally:
            prompts.set_lang(lang_mod.book_lang(d))
    mounted_kbs = []
    cs_kb_ids = [str(x).strip() for x in (body.get("cs_kbs") or []) if str(x).strip()]
    cs_kb_mode = "clone" if str(body.get("cs_kb_mode") or "mount").strip() == "clone" else "mount"
    for cs_id in cs_kb_ids:
        try:
            item = kb.clone_cs_kb(d, cs_id) if cs_kb_mode == "clone" else kb.mount_cs_kb(d, cs_id)
            mounted_kbs.append(item.get("name") or cs_id)
        except Exception as e:
            print("（參考知識庫掛載失敗 %s：%s）" % (cs_id, e), flush=True)
    job = None
    if mode != "skeleton" and body.get("start_setup", True):
        params = {"idea": body.get("idea", "")}
        title, prompt = actions.build("setup_new", params, name, lang=lang_mod.book_lang(d))
        job = _APP.RUNNER.start(runner_mod.Job(name, d, title, prompt,
                                          meta={"action": "setup_new", "params": params,
                                                "provider_type": prov.get("type")},
                                          provider=prov))
    return {"id": name, "job": job.to_dict() if job else None, "seeded": seeded,
            "mounted_kbs": mounted_kbs, "mode": mode}


def list_cs_kbs():
    """列出 Chat Studio 的知識庫（開新書彈窗進階選項用）。"""
    return {"cs_kbs": kb.list_cs_kbs()}


SPINOFF_TASKS = {}


SPINOFF_LOCK = threading.Lock()


SPINOFF_KEEP = 20


def _spinoff_put(tid, state):
    with SPINOFF_LOCK:
        SPINOFF_TASKS[tid] = state
        while len(SPINOFF_TASKS) > SPINOFF_KEEP:
            SPINOFF_TASKS.pop(next(iter(SPINOFF_TASKS)))


def _spinoff_get(tid):
    with SPINOFF_LOCK:
        st = SPINOFF_TASKS.get(tid)
        return dict(st) if st else None


async def spinoff_start(book_id: str, req: Request):
    """開始用參考書產生故事骨架（背景執行；用 GET …/spinoff/{task} 看進度）。"""
    d = _APP.book_dir(book_id)
    body = await req.json()
    source = (body.get("source") or "").strip()
    if not source:
        raise HTTPException(400, "請先選一本參考書")
    src = _APP.book_dir(source)
    if os.path.normpath(src) == os.path.normpath(d):
        raise HTTPException(400, "參考書不能是同一本")
    prov = _APP.get_provider(body.get("provider"))
    if prov.get("type") == "claude_code":
        raise HTTPException(400, "產生骨架要走 API 的執行者（Claude Code 不行），請在右側面板上方切換。")
    note = (body.get("note") or "").strip()
    apply = bool(body.get("apply"))
    fill_missing = bool(body.get("fill_missing"))
    if apply:
        # 「用骨架直接開書」只給還沒有 CLAUDE.md 的新書；已經有專案的書要走 fill_missing（只補缺、不覆蓋既有）。
        p = os.path.join(d, "CLAUDE.md")
        if os.path.isfile(p) and not fill_missing:
            try:
                old = project.read_text(p)
            except OSError:
                old = ""
            if "用參考書骨架直接開書" not in old:
                raise HTTPException(409, "這本書已經是專案，不能用『直接開書』覆蓋；重套骨架請帶 fill_missing（只補缺、不覆蓋）。")
        _APP.wrap(lambda: native_files.ensure_skeleton(d, _APP.PLUGIN_DIR))
    tid = secrets.token_hex(8)
    state = {"id": tid, "book": book_id, "status": "running", "stage": "排隊中…",
             "error": "", "result": None, "started": time.time()}
    _spinoff_put(tid, state)

    def run():
        try:
            lang = lang_mod.book_lang(d)
            prompts.set_lang(lang)
            data = spinoff.generate(prov, src, note, lang=lang, progress=lambda msg: state.update(stage=msg))
            rel = spinoff.save(d, data)
            applied = (spinoff.apply_new(d, data, title=book_id, lang=lang, source=source, fill_missing=fill_missing)
                       if apply else None)
            state.update(status="done", stage="完成",
                         result={"draft": rel, "preview": spinoff.show(data),
                                 "guard": data.get("guard") or {}, "applied": applied})
        except SystemExit as e:
            state.update(status="error", error=str(e))
        except providers.ProviderError as e:
            state.update(status="error", error="模型回覆有問題：%s" % e)
        except project.ProjectError as e:
            state.update(status="error", error="套用失敗：%s" % e)
        except Exception as e:      # 背景執行緒：不要讓例外默默消失
            state.update(status="error", error="產生失敗：%s" % e)
        finally:
            prompts.set_lang(lang_mod.book_lang(d))

    threading.Thread(target=run, daemon=True).start()
    return {"task": tid, "stage": state["stage"]}


def spinoff_status(book_id: str, task_id: str):
    st = _spinoff_get(task_id)
    if not st or st.get("book") != book_id:
        raise HTTPException(404, "找不到這個骨架任務")
    st["elapsed"] = round(time.time() - float(st.get("started") or time.time()), 1)
    st.pop("started", None)
    return st


def drift_report(book_id: str, from_: int = Query(None, alias="from"), to: int = None, lang: str = "zh-TW"):
    """卷末體檢：本機計算的漂移報告（不呼叫模型）。lang：介面語言（報告只在頁面上給作者看）。"""
    d = _APP.book_dir(book_id)
    prompts.set_lang(lang_mod.book_lang(d))
    info = drift.drift(d, from_, to)
    ui = lang if lang in drift.T else "zh-TW"
    fs = drift.findings(info, ui)
    return {"report": drift.report_md(d, info, lang=ui), "findings": fs,
            "range": info.get("range") or [], "count": len(fs)}


async def drift_plan(book_id: str, req: Request):
    """用模型產生「卷綱更新」草稿（只送摘要與卷綱，約 1 次呼叫）。"""
    d = _APP.book_dir(book_id)
    body = await req.json()
    a, b = int(body.get("from") or 1), int(body.get("to") or 1)
    prov = _APP.get_provider(body.get("provider"))
    if prov.get("type") == "claude_code":
        raise HTTPException(400, "產生卷綱草稿要走 API 的執行者（Claude Code 不行）。")
    prompts.set_lang(lang_mod.book_lang(d))
    info = await run_in_threadpool(drift.drift, d, a, b)
    res = await run_in_threadpool(drift.llm_pass, prov, d, info)
    if res.get("error"):        # 失敗不存草稿：不然「附加」會把失敗訊息寫進卷綱
        return {"plan_md": "", "draft": "", "volume_file": drift.volume_rel(d, b),
                "error": res["error"]}
    text = drift.plan_md(res, a, b)
    notes = []
    rel = drift.save_plan(d, a, b, text, notes=notes)
    return {"plan_md": text, "draft": rel, "volume_file": drift.volume_rel(d, b), "error": "",
            "warnings": notes}


async def drift_apply(book_id: str, req: Request):
    """把草稿附加到卷綱（原檔先備份；只附加、不覆蓋）。"""
    d = _APP.book_dir(book_id)
    body = await req.json()
    a, b = int(body.get("from") or 1), int(body.get("to") or 1)
    draft = (body.get("draft") or "").strip()
    if not draft:
        raise HTTPException(400, "沒有草稿可以附加")
    p = _APP.wrap(lambda: project.safe_path(d, draft))
    if not os.path.isfile(p) or not draft.startswith((layout.CANDIDATES + "/", layout.VOLUME_DRAFTS + "/")):
        raise HTTPException(400, "草稿路徑不對：%s" % draft)
    notes = []
    rel, bak = _APP.wrap(lambda: drift.apply_plan(d, b, project.read_text(p), a, b, notes))
    return {"volume_file": rel, "backup": os.path.basename(bak or ""), "warnings": notes}


def book_overview(book_id: str):
    d = _APP.book_dir(book_id)
    ov = project.overview(d, int(_APP.CONFIG.get("stale_foreshadow", project.STALE_FORESHADOW_CHAPTERS)), int(_APP.CONFIG.get("stale_character", 15)))
    ov["is_book"] = project.is_book(d)
    ov["lang"] = lang_mod.book_lang(d)
    ov["unit"] = lang_mod.count_unit(ov["lang"])      # chars＝字（中日文）、words＝詞（英文）
    wb = wb_check.alerts(d, ov.get("latest") or 0)   # 回寫檢查放在追蹤落後後面、其他提醒前面
    lag = 1 if ov["alerts"] and ov["alerts"][0]["kind"] == "追蹤落後" else 0
    ov["alerts"][lag:lag] = [a for a in wb if a["kind"] == "回寫檢查"]
    ov["alerts"] += [a for a in wb if a["kind"] != "回寫檢查"]
    rv_drafts = sum(len(v) for v in reverse.draft_groups(d).values())
    if rv_drafts and project.list_entries(d, layout.CHARACTERS):
        ov["alerts"].insert(0, {"level": "info", "kind": "設定草稿等你核對", "action": "reverse",
                                "text": "「從正文建立設定」或「整理名詞表」產生了 %d 份草稿，還沒採用或捨棄。" % rv_drafts})
    elif ov.get("latest") and not project.list_entries(d, layout.CHARACTERS) and not project.read_table(d, layout.FORESHADOWING)["rows"]:
        st = reverse.state(d)
        ov["alerts"].insert(0, {"level": "info", "kind": "從正文建立設定", "action": "reverse",
                                "text": ("正文有 %d 章，但還沒有角色與追蹤資料。可以讓 AI 從正文反推設定、大綱與追蹤（先存成草稿）。" % ov["latest"])
                                if not st.get("processed") else "已從正文抽取到第 %d 章%s。" % (
                                    max(st["processed"]), "，草稿等你核對" if any(st["drafts"].values()) else "，還沒跑完")})
    recs = recovery.list_all(d)
    if recs:
        ov["alerts"].insert(0, {"level": "warn", "kind": "恢復稿",
                                "text": "有 %d 份中斷的輸出被保留下來，可以接著寫或捨棄。" % len(recs), "action": "recoveries"})
    rdir = layout.path(d, layout.STUDIO_REVISIONS)
    if os.path.isdir(rdir):
        for f in sorted(os.listdir(rdir)):
            m = __import__("re").match(r"第0*(\d+)章\.json$", f)
            if m:
                ov["alerts"].insert(0, {"level": "info", "kind": "待確認修訂",
                                        "text": "第%s章有修訂等你逐段確認。" % m.group(1), "chapter": int(m.group(1)), "tab": "revision"})
    run = _APP.RUNNER.running_for(book_id)
    ov["running"] = run.to_dict() if run else None
    # 開書前段與卷層：六步進度、下一步、卷進度、初始設定、訪談狀態
    # （判定在 studio/setup_flow.py，總覽與面板共用）
    chs = project.scan_chapters(d)      # 這三個判定共用同一份章節掃描（原本各掃一次，大書要十幾秒）
    ov["steps"] = setup_flow.steps(d, chs)
    ov["next_step"] = setup_flow.next_step(d, chs)
    ov["volume"] = setup_flow.volume_state(d, chs)
    ov["initial_setup"] = setup_flow.settings_state(d)
    ov["setup"] = setup_flow.interview_state(d, run)
    return ov


def setup_report(book_id: str, job: str = ""):
    """開書報告：三份核心檔案是程式實際檢查的結果，不是模型自述。"""
    d = _APP.book_dir(book_id)
    meta = {}
    if job:
        found = _APP.RUNNER.get(job) or runner_mod.load_job_file(d, job)
        if found is not None:
            meta = (found.get("meta") if isinstance(found, dict) else found.meta) or {}
    rep = setup_flow.report(d, meta)
    rep["claude_mode"] = ((meta.get("provider_type") or "") == "claude_code")
    rep["job"] = job
    return rep


async def set_book_language(book_id: str, req: Request):
    d = _APP.book_dir(book_id)
    _APP._guard_book(book_id)
    body = await req.json()
    lang = lang_mod.set_book_lang(d, body.get("lang"))
    return {"lang": lang, "unit": lang_mod.count_unit(lang)}


def book_setup_answers_clear(book_id: str):
    """重新開始訪談：清掉上次訪談存下來、供中斷續答重用的答案。"""
    d = _APP.book_dir(book_id)
    native_files.clear_setup_answers(d)
    return {"ok": True}


def build_import_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.get("/api/import/info")(import_info)
    router.post("/api/import/preview")(import_preview)
    router.post("/api/import/commit")(import_commit)
    return router


def build_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.get("/api/books")(books)
    router.post("/api/books/{book_id}/migrate")(migrate_book)
    router.post("/api/library/migrate")(migrate_shared)
    return router


def build_create_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.post("/api/books")(new_book)
    router.get("/api/kb/cs")(list_cs_kbs)
    return router


def build_spinoff_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.post("/api/books/{book_id}/spinoff")(spinoff_start)
    router.get("/api/books/{book_id}/spinoff/{task_id}")(spinoff_status)
    return router


def build_drift_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.get("/api/books/{book_id}/drift")(drift_report)
    router.post("/api/books/{book_id}/drift/plan")(drift_plan)
    router.post("/api/books/{book_id}/drift/apply")(drift_apply)
    return router


def build_status_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.get("/api/books/{book_id}/overview")(book_overview)
    router.get("/api/books/{book_id}/setup_report")(setup_report)
    router.post("/api/books/{book_id}/lang")(set_book_language)
    router.post("/api/books/{book_id}/setup-answers/clear")(book_setup_answers_clear)
    return router
