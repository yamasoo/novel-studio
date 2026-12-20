# -*- coding: utf-8 -*-
"""場景沙盒 LLM 推演引擎（共用 studio.llm_core 與主區 providers 設定）。"""
import json
import re
import time

from studio import llm_core, providers as studio_providers

from . import prompts, workspace


def _resolve_provider(providers_list: list[dict], provider_id: str = "") -> dict:
    """從主區設定的 providers 清單選出可用供應商（支援 provider/model 展開與 key_id）。"""
    cands = [p for p in (providers_list or []) if isinstance(p, dict)]
    if provider_id:
        resolved = studio_providers.resolve(cands, provider_id)
        if resolved:
            return resolved
        for p in cands:
            if p.get("id") == provider_id:
                return p
    for p in cands:
        if p.get("id") not in ("claude_code", "") and p.get("base_url"):
            return p
    raise workspace.SandboxError("找不到可用的模型供應商，請先至「設定」頁面設定 API 或本機模型。")


def _call_llm(prov: dict, messages: list[dict], api_key: str = "", *, temperature: float = 0.8, max_tokens: int = 2048) -> str:
    if llm_core.is_gemini_native(prov):
        return llm_core.chat_gemini_native(
            prov,
            messages,
            api_key,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout=180,
            retries=1,
        )
    base = str(prov.get("base_url") or "").rstrip("/")
    if not base:
        raise workspace.SandboxError("供應商未設定 base_url：%s" % (prov.get("name") or prov.get("id") or ""))
    url = base if base.endswith("/chat/completions") else (base + "/chat/completions")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    body = {
        "model": str(prov.get("model") or "").strip(),
        "messages": messages,
        "temperature": float(temperature),
        "max_tokens": int(max_tokens),
    }
    if not body["model"]:
        del body["model"]
    return llm_core.chat_openai_compat(url, headers, body, base_label=base, timeout=180, retries=1)


def run_turn(
    library_dir: str,
    world_id: str,
    run_id: str,
    user_input: str,
    *,
    providers_list: list[dict],
    get_api_key=None,
    provider_id: str = "",
    prompt_config: dict | None = None,
    speaker: str = "作者／導演",
    llm_caller=None,
) -> dict:
    """執行一個沙盒推演回合，附加 user 與 assistant 訊息並儲存回 run JSON。"""
    world = workspace.load_world(library_dir, world_id)
    run = workspace.load_run(library_dir, world_id, run_id)
    text = str(user_input or "").strip()
    if not text:
        if not (run.get("turns") or []):
            text = "請根據目前的場景設定、在場角色、關係與情報限制，直接展開第一回合開場演繹。"
        else:
            raise workspace.SandboxError("請輸入推演指令或角色行動。")
    effective_cfg = prompt_config if isinstance(prompt_config, dict) else (run.get("prompt_config") or {})
    if isinstance(prompt_config, dict):
        run["prompt_config"] = prompt_config

    sys_prompt = prompts.build_system_prompt(world, run, effective_cfg, library_dir=library_dir)
    messages = [{"role": "system", "content": sys_prompt}]
    for t in (run.get("turns") or [])[-16:]:
        role = "assistant" if t.get("role") == "assistant" else "user"
        messages.append({"role": role, "content": str(t.get("content") or "")})
    messages.append({"role": "user", "content": text})

    t0 = time.time()
    if callable(llm_caller):
        reply = str(llm_caller(messages, effective_cfg) or "").strip()
        model_label = "mock"
    else:
        prov = _resolve_provider(providers_list, provider_id=provider_id or str(effective_cfg.get("provider_id") or ""))
        api_key = ""
        if callable(get_api_key):
            api_key = str(get_api_key(prov) or "")
        temp = float(effective_cfg.get("temperature", prov.get("temperature") or 0.8))
        max_tok = int(effective_cfg.get("max_tokens", prov.get("max_output") or 2048))
        reply = _call_llm(prov, messages, api_key, temperature=temp, max_tokens=max_tok)
        model_label = str(prov.get("model") or prov.get("name") or prov.get("id") or "")

    elapsed = round(time.time() - t0, 2)
    now = time.time()
    turns = list(run.get("turns") or [])
    turns.append({"role": "user", "speaker": speaker or "作者／導演", "content": text, "at": now})
    turns.append({"role": "assistant", "speaker": "沙盒推演", "content": reply, "model": model_label, "seconds": elapsed, "at": time.time()})
    run["turns"] = turns
    workspace.save_run(library_dir, world_id, run)
    return run


def extract_delta_draft(
    library_dir: str,
    world_id: str,
    run_id: str,
    *,
    providers_list: list[dict],
    get_api_key=None,
    provider_id: str = "",
    llm_caller=None,
) -> dict:
    """從推演對話整理結構化狀態變動草稿（Delta Draft），絕不自動寫入世界正本。"""
    world = workspace.load_world(library_dir, world_id)
    run = workspace.load_run(library_dir, world_id, run_id)
    turns = run.get("turns") or []
    if not turns:
        raise workspace.SandboxError("此場次尚無推演內容可萃取變動。")

    transcript = "\n\n".join(
        "[%s] %s" % (t.get("speaker") or t.get("role"), str(t.get("content") or ""))
        for t in turns[-12:]
    )
    sys_msg = (
        "你是狀態變動萃取器。請閱讀以下沙盒推演片段，嚴格輸出單一合法 JSON 物件（不要 markdown 說明文字），格式如下：\n"
        '{"time_advance": "無或說明", "location_changes": [{"character_id": "", "to": "", "reason": ""}], '
        '"new_knowledge": [{"fact": "", "known_by": []}], '
        '"relation_changes": [{"who": "", "toward": "", "attitude": "", "note": ""}], '
        '"clock_ticks": [{"clock_id": "", "delta": 1, "reason": ""}], '
        '"timeline_event": "簡述此場次發生的關鍵事件"}'
    )
    clocks_hint = ", ".join("%s(%s)" % (c.get("id"), c.get("title")) for c in (world.get("clocks") or {}).get("items") or [])
    user_msg = "現有角色 ID：%s\n現有地點 ID：%s\n現有時鐘：%s\n\n推演內容：\n%s" % (
        ", ".join(c.get("id") for c in world.get("characters") or []),
        ", ".join(n.get("id") for n in (world.get("graph") or {}).get("nodes") or []),
        clocks_hint or "無",
        transcript[:6000],
    )
    messages = [{"role": "system", "content": sys_msg}, {"role": "user", "content": user_msg}]

    if callable(llm_caller):
        raw = str(llm_caller(messages, {}) or "").strip()
    else:
        prov = _resolve_provider(providers_list, provider_id=provider_id)
        api_key = str(get_api_key(prov) or "") if callable(get_api_key) else ""
        raw = _call_llm(prov, messages, api_key, temperature=0.2, max_tokens=1024)

    m = re.search(r"\{[\s\S]*\}", raw)
    if not m:
        raise workspace.SandboxError("模型未回傳可解析的 JSON 變動草稿。")
    try:
        draft = json.loads(m.group(0))
    except json.JSONDecodeError as err:
        raise workspace.SandboxError("變動草稿 JSON 解析失敗：%s" % err)

    run["delta_draft"] = draft
    workspace.save_run(library_dir, world_id, run)
    return draft
