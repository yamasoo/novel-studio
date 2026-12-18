# -*- coding: utf-8 -*-
"""任務（原生／Claude Code）、整章自動流程（pipeline）、事件與 Claude 特殊任務。"""
import asyncio
import json
import os
from fastapi import HTTPException, Request, APIRouter
from fastapi.responses import StreamingResponse
from studio import layout
from studio import actions, context, contract, foreshadow_audit, goals, illust, jsonkeys, lang as lang_mod, native, project, prompts, providers, pipeline, reader_ledger, recovery, revision, runner as runner_mod


_APP = None


def _bind(appmod):
    global _APP
    _APP = appmod


def claude_goal_job(book_id, d, prov, params):
    """用 Claude Code 核對章綱：Claude 只讀檔並回傳 JSON，驗證與存檔由工作台做。"""
    lang = lang_mod.book_lang(d)
    prompts.set_lang(lang)
    no = int(params.get("chapter"))
    _, card = context.card_text(d, no)
    gl = goals.freeze_goals(card)
    rel = context.chapter_text(d, no, (layout.CANDIDATES,))[0] if params.get("candidate") else goals.target(d, no, True)[0]
    if not gl or not rel:
        raise HTTPException(400, "第%d章沒有章綱情節點或沒有正文，無法核對。" % no)
    prompt = (goals.build_prompt(no, gl, prompts.t(lang, "claude_read_only", rel=rel)) +
              "\n" + prompts.t(lang, "json_last_only"))
    job = runner_mod.Job(book_id, d, "核對第%d章章綱" % no, prompt, provider=prov,
                         meta={"action": "goal_check", "params": params})

    def after(j):
        try:
            data = providers.parse_json(j.result or "")
        except providers.ProviderError as e:
            raise RuntimeError("無法解析 Claude 回傳的核對結果：%s" % e)
        text = project.read_text(os.path.join(d, rel))
        items = goals.verify(gl, data, text)
        goals.save(d, no, rel, text, items, prov.get("id"))
        j.result = goals.report_md(no, items)
        j.emit("result", text=j.result)
    job.after = after
    return job


def claude_review_job(book_id, d, prov, params):
    prompts.set_lang(lang_mod.book_lang(d))     # 請求執行緒：後面組提示詞與檢查都要用這本書的語言
    no = int(params.get("chapter"))
    if params.get("path"):
        rel = _APP.book_path(d, params.get("path"))          # 用戶端指定稿子：一律驗證在 正文／候選／設定 底下
    else:
        rel = context.chapter_text(d, no, (layout.CANDIDATES,))[0] if params.get("candidate") else goals.target(d, no, True)[0]
    if not rel:
        raise HTTPException(400, "第%d章沒有可以審查的稿子" % no)
    lang = lang_mod.book_lang(d)
    note = (params.get("note") or "").strip()
    prompt = prompts.t(lang, "claude_review_at", n=no, rel=rel,
                       note=(prompts.pack(lang)["author_req"] + note) if note else "")
    prompt += "\n" + revision.review_schema() + "\n" + prompts.t(lang, "json_last_only")
    job = runner_mod.Job(book_id, d, "審查第%d章" % no, prompt, provider=prov, meta={"action": "review_notes", "params": params})

    def after(j):
        try:
            data = providers.parse_json(j.result or "")
        except providers.ProviderError as e:
            raise RuntimeError("無法解析 Claude 回傳的審查結果：%s" % e)
        text = project.read_text(os.path.join(d, rel))
        rv = revision.merge_local_checks(revision.normalize_review(data, text), d, rel, _APP.check_text)
        rec = revision.save_review(d, no, rel, text, rv, prov.get("id"))
        j.result = revision.review_md(no, rec)
        j.emit("result", text=j.result)
    job.after = after
    return job


def claude_revise_job(book_id, d, prov, params):
    prompts.set_lang(lang_mod.book_lang(d))     # 同上：修訂稿的提示詞與檢查都依這本書的語言
    no = int(params.get("chapter"))
    rv = revision.load_review(d, no)
    notes = revision.notes_text(rv, params.get("ids") or [], params.get("extra") or "")
    if not notes:
        raise HTTPException(400, "請至少勾選一條審查意見，或寫下你自己的修改意見。")
    rel = (rv or {}).get("path")
    rel = _APP.book_path(d, rel) if rel else goals.target(d, no, True)[0]
    if not rel:
        raise HTTPException(400, "第%d章沒有可以修訂的稿子" % no)
    draft = layout.revision_draft(no)
    prompt = prompts.t(lang_mod.book_lang(d), "claude_revise_at", n=no, rel=rel, notes=notes, draft=draft)
    job = runner_mod.Job(book_id, d, "修訂第%d章" % no, prompt, provider=prov, meta={"action": "revise_notes", "params": params})
    base_text = project.read_text(os.path.join(d, rel))

    def after(j):
        p = os.path.join(d, draft)
        if not os.path.isfile(p):
            raise RuntimeError("Claude 沒有產生修訂稿（%s）。" % draft)
        new_text = project.read_text(p)
        os.remove(p)
        title = native._split_output(new_text, no, native._card_title(d, no))[0]
        revision.save_revision(d, no, rel, base_text, title, new_text, notes, j.result, prov.get("id"))
        n = sum(1 for b in revision.diff_blocks(base_text, new_text) if b["type"] == "change")
        j.result = "**第%d章修訂好了**：共 %d 處段落變更，原稿沒有被改動。請到章節頁逐段確認。\n\n%s" % (no, n, j.result or "")
        j.emit("result", text=j.result)
    job.after = after
    return job


def claude_recover_job(book_id, d, prov, params):
    rec = _APP.wrap(lambda: recovery.load(d, params.get("id")))
    if not rec.get("chapter"):
        raise HTTPException(400, "這份恢復稿不屬於任何章節")
    no = int(rec["chapter"])
    lang = lang_mod.book_lang(d)
    prompt = prompts.t(lang, "recover_continue", n=no, rid=rec["id"], ch=layout.chapter_stem(no), rule=actions.candidate_rule(lang))
    job = runner_mod.Job(book_id, d, "續寫第%d章" % no, prompt, provider=prov, meta={"action": "recover_continue", "params": params})
    job.after = lambda j: recovery.discard(d, rec["id"]) if project._scan_dir(layout.path(d, layout.CANDIDATES)).get(no) else None
    return job


def claude_illust_job(book_id, d, prov, params):
    lang = lang_mod.book_lang(d)
    prompts.set_lang(lang)
    try:
        kind, passage, chars, places = native.illust_inputs(d, params)
    except (native.NativeError, project.ProjectError) as e:
        raise HTTPException(400, str(e))
    system, user = illust.ai_scene_prompt(d, params.get("target"), passage, chars, places, kind)
    prompt = system + "\n\n" + user + "\n\n" + prompts.t(lang, "json_no_files_tail")
    job = runner_mod.Job(book_id, d, "產生插圖提示詞", prompt, provider=prov, meta={"action": "illust_prompt", "params": params})

    def after(j):
        try:
            data = providers.parse_json(j.result or "")
        except providers.ProviderError as e:
            raise RuntimeError("無法解析 Claude 回傳的結果：%s" % e)
        j.result = native.save_illust_result(d, params, data, prov.get("id"))
        j.emit("result", text=j.result)
    job.after = after
    return job


def claude_card_job(book_id, d, prov, params):
    lang = lang_mod.book_lang(d)
    prompts.set_lang(lang)
    f = params.get("file") or ""
    text = context.read(d, f)
    if not text:
        raise HTTPException(400, "找不到 %s" % f)
    system, user = illust.ai_card_prompt(text, os.path.splitext(os.path.basename(f))[0], f.split("/")[1])
    prompt = system + "\n\n" + user + "\n\n" + prompts.t(lang, "json_no_files_tail")
    job = runner_mod.Job(book_id, d, "產生視覺卡", prompt, provider=prov, meta={"action": "visual_card", "params": params})

    def after(j):
        try:
            data = providers.parse_json(j.result or "")
        except providers.ProviderError as e:
            raise RuntimeError("無法解析 Claude 回傳的結果：%s" % e)
        j.result = native.save_card_result(d, params, data)
        j.emit("result", text=j.result)
    job.after = after
    return job


def claude_reader_job(book_id, d, prov, params):
    if not project.read_table(d, layout.TIMELINE)["rows"]:
        raise HTTPException(400, "這本書還沒有時間線，沒有東西可以轉換")
    job = runner_mod.Job(book_id, d, "從時間線建立讀者認知", reader_ledger.claude_prompt(d), provider=prov,
                         meta={"action": "reader_init", "params": params})

    def after(j):
        try:
            data = providers.parse_json(j.result or "")
        except providers.ProviderError as e:
            raise RuntimeError("無法解析 Claude 回傳的結果：%s" % e)
        j.result = reader_ledger.save_draft(d, reader_ledger.merge([jsonkeys.to_keys(data)]))
        j.emit("result", text=j.result)
    job.after = after
    return job


def claude_reader_recon_job(book_id, d, prov, params):
    try:
        prompt = reader_ledger.recon_claude_prompt(d)
    except project.ProjectError as e:
        raise HTTPException(400, str(e))
    job = runner_mod.Job(book_id, d, "比對讀者認知回收", prompt, provider=prov, meta={"action": "reader_reconcile", "params": params})

    def after(j):
        try:
            data = providers.parse_json(j.result or "")
        except providers.ProviderError as e:
            raise RuntimeError("無法解析 Claude 回傳的結果：%s" % e)
        j.result = reader_ledger.apply_recon(d, [jsonkeys.to_keys(data)])
        j.emit("result", text=j.result)
    job.after = after
    return job


def claude_foreshadow_recon_job(book_id, d, prov, params):
    try:
        prompt = foreshadow_audit.recon_claude_prompt(d)
    except project.ProjectError as e:
        raise HTTPException(400, str(e))
    job = runner_mod.Job(book_id, d, "比對伏筆回收", prompt, provider=prov, meta={"action": "foreshadow_reconcile", "params": params})

    def after(j):
        try:
            data = providers.parse_json(j.result or "")
        except providers.ProviderError as e:
            raise RuntimeError("無法解析 Claude 回傳的結果：%s" % e)
        j.result = foreshadow_audit.apply_recon(d, [jsonkeys.to_keys(data)])
        j.emit("result", text=j.result)
    job.after = after
    return job


def claude_deslop_job(book_id, d, prov, params):
    """Claude Code 去 AI 味：不改原稿，改好的全文寫到暫存檔，工作台建立逐段對照（或流程裡直接全部套用）。"""
    no = int(params.get("chapter"))
    where = (layout.CANDIDATES,) if params.get("candidate") else (layout.MANUSCRIPT,)
    rel, base_text = context.chapter_text(d, no, where)
    if not base_text:
        raise HTTPException(400, "第%d章沒有%s" % (no, "正文" if where[0] == layout.MANUSCRIPT else "候選稿"))  # literal-ok: 錯誤訊息文字
    pending = revision.load_revision(d, no)
    if pending and not params.get("auto_apply"):
        raise HTTPException(409, "第%d章還有一份待確認的修訂。請先到章節頁的「修訂對照」套用或捨棄，再去 AI 味。" % no)
    draft = layout.revision_draft(no)
    note = (params.get("note") or "").strip()
    lang = lang_mod.book_lang(d)
    prompts.set_lang(lang)
    prompt = prompts.t(lang, "claude_deslop_at", n=no, rel=rel, draft=draft,
                       note=(prompts.pack(lang)["author_req"] + note) if note else "",
                       table=prompts.t(lang, "change_table_rule"))
    job = runner_mod.Job(book_id, d, "去AI味 第%d章" % no, prompt, provider=prov, meta={"action": "deslop", "params": params})

    def after(j):
        p = os.path.join(d, draft)
        if not os.path.isfile(p):
            raise RuntimeError("Claude 沒有產生去 AI 味的稿子（%s）。" % draft)
        new_text = project.read_text(p)
        os.remove(p)
        if pending:
            revision.discard_revision(d, no)
        title = native._split_output(new_text, no, native._card_title(d, no))[0]
        fixed, _ = _APP.check_text.fix_punct(new_text)
        j.result = native.deslop_result(d, book_id, no, rel, base_text, title, fixed, j.result or "", prov.get("id"),
                                        auto_apply=bool(params.get("auto_apply")), checker=_APP.check_text)
        j.emit("result", text=j.result)
    job.after = after
    return job


def claude_consolidate_job(book_id, d, prov, params):
    lang = lang_mod.book_lang(d)
    prompts.set_lang(lang)
    f = params.get("file") or ""
    try:
        system, user = native.consolidate_prompt(d, f)
    except (native.NativeError, project.ProjectError) as e:
        raise HTTPException(400, str(e))
    prompt = system + "\n\n" + user
    job = runner_mod.Job(book_id, d, "AI 整併重複段落", prompt, provider=prov,
                         meta={"action": "consolidate_entry", "params": params})

    def after(j):
        j.result = native.save_consolidate_result(d, f, j.result or "")
        j.emit("result", text=j.result)
    job.after = after
    return job


def claude_doc_revise_job(book_id, d, prov, params):
    """Claude Code 通用文件修訂：修訂後的完整文件寫到暫存檔，工作台建立逐段對照（原檔不動）。"""
    rel = str(params.get("rel") or "").replace("\\", "/").lstrip("/")
    if not revision.doc_revisable(rel):
        raise HTTPException(400, "這份文件不支援修訂：%s" % rel)
    full = _APP.wrap(lambda: project.safe_path(d, rel))
    if not os.path.isfile(full):
        raise HTTPException(404, "找不到文件：%s" % rel)
    base_text = project.read_text(full)
    draft = layout.STUDIO_REVISIONS + "/docs/" + revision._doc_key(rel) + ".draft.md"
    os.makedirs(os.path.dirname(layout.path(d, draft)), exist_ok=True)
    lang = lang_mod.book_lang(d)
    prompts.set_lang(lang)
    notes = str(params.get("notes") or "").strip()
    prompt = prompts.t(lang, "claude_doc_revise_at", rel=rel, draft=draft,
                       note=(prompts.pack(lang)["author_req"] + notes) if notes else "")
    job = runner_mod.Job(book_id, d, "修訂文件：%s" % rel.rsplit("/", 1)[-1], prompt, provider=prov,
                         meta={"action": "doc_revise", "params": params})

    def after(j):
        p = layout.path(d, draft)
        if not os.path.isfile(p):
            raise RuntimeError("Claude 沒有產出修訂稿（%s）。" % draft)
        new_text = project.read_text(p)
        os.remove(p)
        revision.save_doc_revision(d, rel, base_text, new_text, notes, j.result or "", prov.get("id"))
        j.result = prompts.t(lang, "doc_revise_ready") + "\n\n" + (j.result or "")
        j.emit("result", text=j.result)
    job.after = after
    return job


async def start_job(book_id: str, req: Request):
    d = _APP.book_dir(book_id)
    _APP._guard_pipeline(book_id)
    body = await req.json()
    action = body.get("action", "free")
    resume = body.get("resume")
    if resume not in (None, ""):
        if isinstance(resume, bool) or (isinstance(resume, int) and resume <= 0):
            raise HTTPException(400, "無效的接續任務編號")
        resume = str(resume)
        if not runner_mod.is_valid_job_id(resume):
            raise HTTPException(400, "無效的接續任務編號")
    else:
        resume = None
    prov = _APP.get_provider(body.get("provider"))
    if resume and body.get("resume_provider") and body["resume_provider"] != prov["id"]:
        prov = _APP.get_provider(body["resume_provider"])   # 接續對話一定用原本的執行者
    params = body.get("params") or {}
    if action in ("write", "chapter_cards") and not str(params.get("from") or "").strip():
        raise HTTPException(400, "請先填「從第幾章」；不要用空白送出，免得寫到第 1 章。")
    return _APP.launch_job(book_id, d, action, params, prov, resume=resume, text=params.get("text", "")).to_dict()


def _pipe_hooks(book_id, d, prov_id):
    def launch(action, params, pid=None):
        return _APP.launch_job(book_id, d, action, params, _APP.get_provider(pid or prov_id))
    return {"launch": launch, "cancel": _APP.RUNNER.cancel, "checker": _APP.check_text,
            "busy": lambda: _APP.RUNNER.running_for(book_id) is not None,
            "style_check": lambda: bool(_APP.CONFIG.get("pipeline_style_check", True)),
            # 自動駕駛：每 K 章停下來驗「必須修」與「文風」（K=0 表示不檢查）
            "autopilot_every": int(_APP.CONFIG.get("autopilot_every") or 0)}


def _pipe_view(book_id, d):
    p = _APP.PIPES.get(book_id) or _APP.PIPES.restore(book_id, d, _pipe_hooks(book_id, d, _APP.CONFIG.get("default_provider")))
    return p.to_dict() if p else None


def pipeline_get(book_id: str):
    d = _APP.book_dir(book_id)
    return {"pipeline": _pipe_view(book_id, d), "steps": [{"key": k, "label": v} for k, v in pipeline.STEPS],
            "fast_steps": [{"key": k, "label": v} for k, v in pipeline.FAST_STEPS],
            "severities": revision.SEVERITIES,
            "defaults": {"severities": _APP.CONFIG.get("pipeline_severities") or pipeline.DEFAULT_SEVERITIES,
                         "mode": _APP.CONFIG.get("pipeline_mode") or "stop",
                         "profile": _APP.CONFIG.get("pipeline_profile") or "full",
                         "cold_read": bool(_APP.CONFIG.get("pipeline_cold_read")),
                         "write_points_per_call": int(_APP.CONFIG.get("write_points_per_call") or 0),
                         "step_providers": _APP.CONFIG.get("pipeline_providers") or {}},
            "ai_steps": pipeline.AI_STEPS}


async def pipeline_start(book_id: str, req: Request):
    d = _APP.book_dir(book_id)
    body = await req.json()
    if _APP.PIPES.active(book_id):
        raise HTTPException(409, "這本書已經有整章自動流程在執行")
    if _APP.RUNNER.running_for(book_id):
        raise HTTPException(409, "還有任務在執行，請等它結束再開始。")
    try:
        a = int(body.get("from"))
        b = int(body.get("to") or a)
    except (TypeError, ValueError):
        raise HTTPException(400, "請輸入章號")
    a, b = min(a, b), max(a, b)
    if a < 1:
        raise HTTPException(400, "章號要從 1 開始")
    if b - a >= 50:
        raise HTTPException(400, "一次最多 50 章")
    raw_prof = body.get("profile")
    profile = raw_prof if raw_prof in ("full", "fast", "turbo") else "full"
    if profile in ("full", "fast") and _APP.CONFIG.get("pipeline_profile") != profile:
        _APP.CONFIG["pipeline_profile"] = profile
        _APP.save_config(_APP.CONFIG)
    texts = project._scan_dir(layout.path(d, layout.MANUSCRIPT))
    cands = project._scan_dir(layout.path(d, layout.CANDIDATES))
    if profile != "turbo":
        done = [n for n in range(a, b + 1) if n in texts and n not in cands]
        if done:
            raise HTTPException(400, "這些章節已經定稿了：%s。整章自動流程只處理還沒定稿的章節（已有候選稿的會從核對開始）。"
                                % "、".join("第%d章" % n for n in done))
    prov = _APP.get_provider(body.get("provider"))
    mode = body.get("mode") or _APP.CONFIG.get("pipeline_mode") or "stop"
    sev = body.get("severities")
    _APP.wrap(lambda: contract.ensure(d))     # 開始整章自動流程前，先把續寫合約補到最新章數
    if sev is None:
        sev = _APP.CONFIG.get("pipeline_severities") or pipeline.DEFAULT_SEVERITIES
    ids = _APP.provider_ids()
    sp = body.get("step_providers")
    if sp is None:
        # 超速文本模式只有單一執行者選單，不套用整章流程的各步驟覆寫，避免蓋掉使用者剛選的引擎
        sp = {} if profile == "turbo" else (_APP.CONFIG.get("pipeline_providers") or {})
    missing = [v for v in (sp or {}).values() if v and v not in ids]
    if missing:
        raise HTTPException(400, "步驟指定的執行者不存在：%s，請到設定修改。" % "、".join(missing))
    raw_ppc = body.get("points_per_call")
    ppc = None
    if raw_ppc not in (None, ""):
        try:
            ppc = max(0, int(raw_ppc))
        except (TypeError, ValueError):
            ppc = None
    try:
        p = pipeline.Pipeline.create(book_id, d, _pipe_hooks(book_id, d, prov["id"]), a, b, mode, sev, prov["id"], body.get("note"),
                                     pipeline.clean_step_providers(sp, ids), profile=profile, points_per_call=ppc,
                                     cold_read=bool(body.get("cold_read", _APP.CONFIG.get("pipeline_cold_read"))))
        _APP.PIPES.put(p)
    except pipeline.PipelineError as e:
        raise HTTPException(409, str(e))
    p.start()
    return {"pipeline": p.to_dict()}


async def pipeline_rewind(book_id: str, req: Request):
    """從某一步重跑：還原到那一步開始前的候選稿，之後的紀錄先備份再清掉，然後開始跑。"""
    d = _APP.book_dir(book_id)
    body = await req.json()
    _pipe_view(book_id, d)
    p = _APP.PIPES.get(book_id)
    if not p:
        raise HTTPException(404, "沒有流程")
    if _APP.RUNNER.running_for(book_id):
        raise HTTPException(409, "還有任務在執行，請等它結束再重跑。")
    try:
        p.rewind(str(body.get("step") or ""), body.get("note") or "")
    except pipeline.PipelineError as e:
        raise HTTPException(400, str(e))
    if body.get("provider"):
        p.s["provider"] = _APP.get_provider(body["provider"])["id"]
        if p.s.get("profile") == "turbo":
            p.s["step_providers"] = {}
    p.h = _pipe_hooks(book_id, d, p.s["provider"])
    p.start()
    return {"pipeline": p.to_dict()}


def pipeline_rewind_check(book_id: str):
    """每一步能不能退回（給流程頁決定要不要顯示按鈕）。"""
    d = _APP.book_dir(book_id)
    _pipe_view(book_id, d)
    p = _APP.PIPES.get(book_id)
    if not p:
        return {"steps": {}}
    return {"steps": {k: dict(zip(("ok", "why"), p.can_rewind(k))) for k, _ in pipeline.steps_of(p.s)},
            "note_steps": list(pipeline.NOTE_STEPS)}


async def pipeline_resume(book_id: str, req: Request):
    """從停下來（失敗、停止）的那一步繼續；暫停（每章停）時開始下一章。"""
    d = _APP.book_dir(book_id)
    body = await req.json()
    _pipe_view(book_id, d)
    p = _APP.PIPES.get(book_id)
    if not p:
        raise HTTPException(404, "沒有可以繼續的流程")
    if p.s["status"] == "running":
        raise HTTPException(409, "流程正在執行")
    if p.s["status"] == "done":
        raise HTTPException(400, "流程已經全部完成")
    if _APP.RUNNER.running_for(book_id):
        raise HTTPException(409, "還有任務在執行，請等它結束再繼續。")
    if body.get("provider"):
        p.s["provider"] = _APP.get_provider(body["provider"])["id"]
        if p.s.get("profile") == "turbo":
            p.s["step_providers"] = {}
    if body.get("mode") in ("stop", "continue"):
        p.s["mode"] = body["mode"]
    if p.s["status"] == "paused" and p.s["chapter"] > p.s["to"]:
        p.s["to"] = p.s["chapter"]
    p.h = _pipe_hooks(book_id, d, p.s["provider"])
    p.start()
    return {"pipeline": p.to_dict()}


def pipeline_stop(book_id: str):
    _APP.book_dir(book_id)
    p = _APP.PIPES.get(book_id)
    if not p or p.s["status"] != "running":
        raise HTTPException(400, "沒有執行中的流程")
    p.stop()
    return {"ok": True}


def pipeline_clear(book_id: str):
    d = _APP.book_dir(book_id)
    p = _APP.PIPES.get(book_id)
    if p and p.s["status"] == "running":
        raise HTTPException(409, "流程正在執行，請先停止")
    _APP.PIPES.pipes.pop(book_id, None)
    sp = layout.path(d, layout.STUDIO_PIPELINE_CURRENT)
    if os.path.isfile(sp):
        os.remove(sp)
    return {"ok": True}


def job_history(book_id: str):
    d = _APP.book_dir(book_id)
    hist = runner_mod.load_history(d)
    run = _APP.RUNNER.running_for(book_id)
    if run:
        hist = [run.to_dict()] + [h for h in hist if h["id"] != run.id]
    return hist


def job_detail(book_id: str, job_id: str):
    if not runner_mod.is_valid_job_id(job_id):
        raise HTTPException(400, "無效的任務編號")
    j = _APP.RUNNER.get(job_id)
    if j:
        return j.to_dict(True)
    data = runner_mod.load_job_file(_APP.book_dir(book_id), job_id)
    if not data:
        raise HTTPException(404, "找不到任務")
    return data


def cancel_job(job_id: str):
    return {"ok": _APP.RUNNER.cancel(job_id)}


async def job_events(job_id: str, request: Request, since: int = 0):
    job = _APP.RUNNER.get(job_id)
    if not job:
        raise HTTPException(404, "任務不在執行中")

    async def gen():
        i = since
        idle = 0
        while True:
            if await request.is_disconnected():
                break
            evs = job.events[i:]
            for ev in evs:
                yield "data: %s\n\n" % json.dumps(ev, ensure_ascii=False)
            i += len(evs)
            if job.status != "running" and i >= len(job.events) and job.ended:
                yield "event: close\ndata: {}\n\n"
                break
            if not evs:
                idle += 1
                if idle % 75 == 0:
                    yield ": ping\n\n"
            else:
                idle = 0
            await asyncio.sleep(0.2)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


CLAUDE_SPECIAL_JOBS = {
    "deslop": claude_deslop_job,
    "reader_init": claude_reader_job,
    "reader_reconcile": claude_reader_recon_job,
    "foreshadow_reconcile": claude_foreshadow_recon_job,
    "goal_check": claude_goal_job,
    "review_notes": claude_review_job,
    "revise_notes": claude_revise_job,
    "recover_continue": claude_recover_job,
    "illust_prompt": claude_illust_job,
    "visual_card": claude_card_job,
    "consolidate_entry": claude_consolidate_job,
    "doc_revise": claude_doc_revise_job,
}


def build_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.post("/api/books/{book_id}/jobs")(start_job)
    router.get("/api/books/{book_id}/pipeline")(pipeline_get)
    router.post("/api/books/{book_id}/pipeline")(pipeline_start)
    router.post("/api/books/{book_id}/pipeline/rewind")(pipeline_rewind)
    router.get("/api/books/{book_id}/pipeline/rewind_check")(pipeline_rewind_check)
    router.post("/api/books/{book_id}/pipeline/resume")(pipeline_resume)
    router.post("/api/books/{book_id}/pipeline/stop")(pipeline_stop)
    router.post("/api/books/{book_id}/pipeline/clear")(pipeline_clear)
    router.get("/api/books/{book_id}/jobs")(job_history)
    router.get("/api/books/{book_id}/jobs/{job_id}")(job_detail)
    router.post("/api/jobs/{job_id}/cancel")(cancel_job)
    router.get("/api/jobs/{job_id}/events")(job_events)
    return router
