"""長篇小說四向翻譯核心管線（日↔中、英↔中）。

設計要點：
  1. 嚴格 1:1 段落對齊：以 [1]..[N] 編號批次翻譯，解析失敗或退化時自動調溫重試，最後逐段降級保底。
  2. 動態術語表：每批只注入該批原文命中的詞條（長詞優先）。
  3. 滾動上下文：將前 N 段原文與譯文作為參考上下文，維持人稱與口吻一致。
  4. SakuraLLM 專職模式：當方向為日→中且模型為 Sakura 時，自動切換 Sakura v1.0 官方格式。
  5. 斷點續跑：每章翻譯完立即原子寫檔，跳過已完成章節（除非 force=True）。
"""
import re

from . import glossary, llama_mgr, llm, workspace

_LANG_NAMES = {
    "ja": "日文",
    "zh-TW": "繁體中文（台灣慣用語與全形標點）",
    "zh-CN": "簡體中文",
    "zh": "中文",
    "en": "自然流暢的英文（English）",
}

_LANG_NAMES_EN = {
    "ja": "Japanese",
    "zh-TW": "Traditional Chinese",
    "zh-CN": "Simplified Chinese",
    "zh": "Chinese",
    "en": "English",
}

_NUMBERED_LINE_RE = re.compile(r"^\s*(?:\[(\d+)\]|(\d+)[\.\)）:：])\s*(.*)$")


def _resolve_prompt_style(prov, direction, cfg):
    """依 provider 設定與實際模型自動判斷最佳翻譯 Prompt 風格：sakura / hymt / deepseek / gemini / standard。"""
    style = str(prov.get("prompt_style") or "auto").strip().lower()
    if style in ("sakura", "hymt", "deepseek", "gemini", "standard"):
        if style == "sakura" and direction not in ("ja->zh-TW", "ja->zh-CN"):
            return "standard"
        return style
    model_name = str(prov.get("model") or "").lower()
    base_url = str(prov.get("base_url") or "").lower()
    llama_model = str(prov.get("_model_path") or (cfg.get("llama") or {}).get("model_path") or "").lower()
    if direction in ("ja->zh-TW", "ja->zh-CN"):
        if "sakura" in model_name or (llm.is_local_url(base_url) and "sakura" in llama_model):
            return "sakura"
    if "hy-mt" in model_name or "hunyuan-mt" in model_name or (
        llm.is_local_url(base_url) and ("hy-mt" in llama_model or "hunyuan-mt" in llama_model)
    ):
        return "hymt"
    if "deepseek" in model_name or "deepseek.com" in base_url:
        return "deepseek"
    if "gemini" in model_name or "generativelanguage.googleapis.com" in base_url:
        return "gemini"
    return "standard"


def _use_sakura_prompt(prov, direction, cfg):
    return _resolve_prompt_style(prov, direction, cfg) == "sakura"


def _is_degenerated(src_text, dst_text):
    """簡易退化偵測：過短/空白、異常膨脹或嚴重重複片段。"""
    dst = str(dst_text or "").strip()
    if not dst:
        return True
    src_len = max(1, len(str(src_text or "").strip()))
    if len(dst) > max(600, src_len * 6):
        return True
    # 偵測連續重複短語（如鬼打牆重複同一句 >= 5 次）
    if re.search(r"(.{4,25})\1{4,}", dst):
        return True
    return False


def _postprocess(text, direction, opencc_tw=True):
    out = str(text or "").replace("\uf6f2", "〇").strip()
    if direction in ("ja->zh-TW", "en->zh-TW") and opencc_tw:
        out = llm.convert_chinese(out, "s2twp")
    elif direction in ("ja->zh-CN", "en->zh-CN"):
        out = llm.convert_chinese(out, "t2s")
    return out


def _build_standard_messages(src_paras, direction, hits, context_pairs, custom_instruction="", *, style="standard"):
    src_lang, tgt_lang, _ = workspace.VALID_DIRECTIONS[direction]
    src_label = _LANG_NAMES.get(src_lang, src_lang)
    tgt_label = _LANG_NAMES.get(tgt_lang, tgt_lang)
    numbered = ["[%d] %s" % (i, p) for i, p in enumerate(src_paras, start=1)]

    # Hy-MT3 官方建議：使用完整英文語言名稱，並直接於 User Turn 給出翻譯指令（無預設 system prompt）
    if style == "hymt":
        src_en = _LANG_NAMES_EN.get(src_lang, src_lang)
        tgt_en = _LANG_NAMES_EN.get(tgt_lang, tgt_lang)
        parts = [
            "Translate the following %s novel paragraphs into natural, literary %s." % (src_en, tgt_en),
            "Rules: Keep the exact numbered prefixes [1] through [%d], one paragraph per line. Do not omit, summarize, or add explanations." % len(src_paras),
        ]
        if hits:
            parts.append("Glossary (must follow strictly):\n" + glossary.prompt_lines(hits))
        if context_pairs:
            ctx_lines = ["Previous context (for pronoun and tone consistency only, do not translate):"]
            for c_src, c_dst in context_pairs:
                ctx_lines.append("%s => %s" % (c_src, c_dst))
            parts.append("\n".join(ctx_lines))
        if custom_instruction:
            parts.append("Additional instruction: " + custom_instruction.strip())
        parts.append("\n".join(numbered))
        return [{"role": "user", "content": "\n\n".join(parts)}]

    # Gemini 官方建議三段式結構（[Role & Constraints] -> [Context & Glossary] -> [Input]）＋防寒暄贅語
    if style == "gemini":
        sys_parts = [
            "[Role]\nYou are a professional literary translator specializing in translating %s novels into %s." % (
                _LANG_NAMES_EN.get(src_lang, src_lang), _LANG_NAMES_EN.get(tgt_lang, tgt_lang)
            ),
            "[Constraints]\n"
            "- Produce natural, idiomatic literary prose (never stiff word-for-word machine translation).\n"
            "- Strictly preserve the exact numbered prefixes [1] to [%d], one paragraph per line, with no merging or skipping.\n"
            "- Output ONLY the numbered translated lines. Never add introductory text, notes, or markdown fences." % len(src_paras),
        ]
        if custom_instruction:
            sys_parts.append("[Extra Style]\n" + custom_instruction.strip())
        user_parts = []
        if hits:
            user_parts.append("[Glossary]\n" + glossary.prompt_lines(hits))
        if context_pairs:
            ctx_lines = ["[Previous Context - Reference Only]"]
            for c_src, c_dst in context_pairs:
                ctx_lines.append("Source: %s\nTranslation: %s" % (c_src, c_dst))
            user_parts.append("\n".join(ctx_lines))
        user_parts.append("[Input Paragraphs]\n" + "\n".join(numbered))
        return [
            {"role": "system", "content": "\n\n".join(sys_parts)},
            {"role": "user", "content": "\n\n".join(user_parts)},
        ]

    # DeepSeek 與通用標準風格（DeepSeek 強化防省略／防摘要指令，搭配建議溫度 1.3）
    sys_parts = [
        "你是一位專業的小說文學譯者，負責將%s小說翻譯為%s。" % (src_label, tgt_label),
        "請忠實傳達原文語氣、角色個性、敘事節奏與情感張力，行文自然流暢，避免生硬機翻感。",
        "嚴格規則：",
        "1. 輸入共有 %d 個編號段落（[1] 到 [%d]），請逐段完整翻譯，不可省略、摘要或淡化描寫，輸出必須嚴格保留 [1] 到 [%d] 編號前綴，每段一行。" % (len(src_paras), len(src_paras), len(src_paras)),
        "2. 只輸出翻譯結果，不要加入任何解釋、開場白、註腳或 Markdown 程式碼區塊。",
    ]
    if hits:
        sys_parts.append("3. 遇到以下專有名詞時，必須嚴格採用指定譯名：\n" + glossary.prompt_lines(hits))
    if custom_instruction:
        sys_parts.append("4. 額外譯者指示：" + custom_instruction.strip())

    user_parts = []
    if context_pairs:
        ctx_lines = ["【前文脈絡參考（僅供維持人稱與語氣連貫，請勿重複翻譯）】"]
        for c_src, c_dst in context_pairs:
            ctx_lines.append("原文：%s\n譯文：%s" % (c_src, c_dst))
        user_parts.append("\n".join(ctx_lines))

    user_parts.append("【請翻譯以下段落】\n" + "\n".join(numbered))

    return [
        {"role": "system", "content": "\n".join(sys_parts)},
        {"role": "user", "content": "\n\n".join(user_parts)},
    ]


def _build_sakura_messages(src_paras, hits):
    sys_prompt = "你是一个轻小说翻译模型，可以流畅通顺地以日本轻小说的风格将日文翻译成简体中文，并联系上下文正确使用人称代词，不擅自添加原文中没有的代词。"
    user_parts = []
    if hits:
        user_parts.append("根据以下术语表（可以为空）：\n" + glossary.sakura_lines(hits))
    user_parts.append("将下面的日文文本翻译成中文：\n" + "\n".join(src_paras))
    return [
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": "\n".join(user_parts)},
    ]


def _parse_numbered_output(raw_text, expected_count):
    lines = [ln.strip() for ln in str(raw_text or "").replace("\r\n", "\n").splitlines() if ln.strip()]
    # 去除外層可能出現的 markdown code fence
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].startswith("```"):
        lines = lines[:-1]

    mapped = {}
    last_idx = None
    for ln in lines:
        m = _NUMBERED_LINE_RE.match(ln)
        if m:
            idx = int(m.group(1) or m.group(2))
            if 1 <= idx <= expected_count:
                mapped[idx] = m.group(3).strip()
                last_idx = idx
                continue
        if last_idx is not None and last_idx in mapped:
            mapped[last_idx] = (mapped[last_idx] + " " + ln).strip()

    if len(mapped) == expected_count and all(mapped.get(i) for i in range(1, expected_count + 1)):
        return [mapped[i] for i in range(1, expected_count + 1)]

    # 若模型未加編號但行數剛好吻合，也可直接採用
    if len(lines) == expected_count:
        cleaned = []
        for ln in lines:
            m = _NUMBERED_LINE_RE.match(ln)
            cleaned.append(m.group(3).strip() if m else ln)
        if all(cleaned):
            return cleaned
    return None


def _parse_sakura_output(raw_text, expected_count):
    lines = [ln.strip() for ln in str(raw_text or "").replace("\r\n", "\n").splitlines() if ln.strip()]
    if len(lines) == expected_count:
        return lines
    return None


def _translate_single_para(src_text, direction, prov, cfg, hits, context_pairs, *, root=None, chat_fn=None):
    call = chat_fn or llm.chat_complete
    t_cfg = cfg.get("translation") or {}
    opencc_tw = bool(t_cfg.get("opencc_tw", True))
    custom = str(t_cfg.get("custom_instruction") or "")
    sakura = _use_sakura_prompt(prov, direction, cfg)

    if sakura:
        msgs = _build_sakura_messages([src_text], hits)
    else:
        src_lang, tgt_lang, _ = workspace.VALID_DIRECTIONS[direction]
        src_label = _LANG_NAMES.get(src_lang, src_lang)
        tgt_label = _LANG_NAMES.get(tgt_lang, tgt_lang)
        sys_lines = [
            "你是一位專業小說譯者，請將以下%s段落翻譯成%s。只輸出譯文，不要任何解釋。" % (src_label, tgt_label)
        ]
        if hits:
            sys_lines.append("術語表：\n" + glossary.prompt_lines(hits))
        if custom:
            sys_lines.append(custom)
        user_text = src_text
        if context_pairs:
            ctx = "\n".join("前文：%s => %s" % (s, d) for s, d in context_pairs[-2:])
            user_text = ctx + "\n\n請翻譯以下段落：\n" + src_text
        msgs = [{"role": "system", "content": "\n".join(sys_lines)}, {"role": "user", "content": user_text}]

    base_temp = float(prov.get("temperature", 0.2))
    last_out = ""
    for attempt in range(2):
        raw = call(
            prov,
            msgs,
            root=root,
            temperature=base_temp + (0.15 * attempt),
            frequency_penalty=0.2 * attempt if attempt else None,
            retries=1,
        )
        cleaned = re.sub(r"^\s*\[\d+\]\s*", "", raw.strip()).strip()
        last_out = _postprocess(cleaned, direction, opencc_tw=opencc_tw)
        if not _is_degenerated(src_text, last_out):
            return last_out
    return last_out or src_text


def translate_chunk(
    src_paras,
    direction,
    prov,
    cfg,
    glossary_entries,
    context_pairs,
    *,
    root=None,
    chat_fn=None,
):
    src_paras = [str(p or "").replace("\uf6f2", "〇") for p in (src_paras or [])]
    if not src_paras:
        return []
    call = chat_fn or llm.chat_complete
    t_cfg = cfg.get("translation") or {}
    max_retries = max(0, int(t_cfg.get("max_retries", 2)))
    opencc_tw = bool(t_cfg.get("opencc_tw", True))
    custom = str(t_cfg.get("custom_instruction") or "")
    hits = glossary.match(glossary_entries, src_paras)
    style = _resolve_prompt_style(prov, direction, cfg)
    sakura = style == "sakura"

    if len(src_paras) == 1:
        return [_translate_single_para(src_paras[0], direction, prov, cfg, hits, context_pairs, root=root, chat_fn=call)]

    msgs = _build_sakura_messages(src_paras, hits) if sakura else _build_standard_messages(
        src_paras, direction, hits, context_pairs, custom_instruction=custom, style=style
    )
    base_temp = float(prov.get("temperature", 0.2))

    for attempt in range(max_retries + 1):
        raw = call(
            prov,
            msgs,
            root=root,
            temperature=min(0.8, base_temp + 0.15 * attempt),
            frequency_penalty=0.2 * attempt if attempt else None,
            retries=1,
        )
        parsed = _parse_sakura_output(raw, len(src_paras)) if sakura else _parse_numbered_output(raw, len(src_paras))
        if parsed and len(parsed) == len(src_paras):
            processed = [_postprocess(t, direction, opencc_tw=opencc_tw) for t in parsed]
            if not any(_is_degenerated(s, d) for s, d in zip(src_paras, processed)):
                return processed

    # 降級保底：逐段翻譯，保證 1:1 段落對齊絕不跑位
    results = []
    rolling = list(context_pairs or [])
    for p in src_paras:
        p_hits = glossary.match(hits, [p])
        out = _translate_single_para(p, direction, prov, cfg, p_hits, rolling[-3:], root=root, chat_fn=call)
        results.append(out)
        rolling.append((p, out))
    return results


def _make_chunks(paragraphs, max_chars):
    limit = max(300, int(max_chars or 1400))
    chunks = []
    cur = []
    acc = 0
    for p in paragraphs:
        text = str(p.get("src") or "")
        if cur and (acc + len(text) > limit or len(cur) >= 18):
            chunks.append(cur)
            cur = []
            acc = 0
        cur.append(p)
        acc += len(text)
    if cur:
        chunks.append(cur)
    return chunks


def translate_chapter(
    library_root,
    book_id,
    chapter_id,
    cfg,
    *,
    provider_id=None,
    force=False,
    root=None,
    models_dir=None,
    on_progress=None,
    cancel_check=None,
    chat_fn=None,
):
    meta = workspace.load_book(library_root, book_id)
    direction = meta.get("direction") or "ja->zh-TW"
    prov = llm.find_provider(cfg, provider_id=provider_id, direction=direction)
    if chat_fn is None:
        llama_mgr.ensure_started_for_url(
            cfg,
            prov.get("base_url") or "",
            models_dir=models_dir,
            model_path_override=prov.get("_model_path"),
        )

    bdir = workspace.safe_book_dir(library_root, book_id)
    gloss_entries = glossary.load(bdir)
    ch = workspace.load_chapter(library_root, book_id, chapter_id)
    paras = ch.get("paragraphs") or []

    t_cfg = cfg.get("translation") or {}
    chunk_chars = int(t_cfg.get("chunk_chars", 1400))
    context_paras = max(0, int(t_cfg.get("context_paras", 3)))

    # 1. 翻譯章節標題
    if (force or not str(ch.get("title_trans") or "").strip()) and str(ch.get("title") or "").strip():
        title_hits = glossary.match(gloss_entries, [ch["title"]])
        ch["title_trans"] = _translate_single_para(
            ch["title"], direction, prov, cfg, title_hits, [], root=root, chat_fn=chat_fn
        )

    # 2. 分塊翻譯內文段落
    pending = [p for p in paras if force or not str(p.get("dst") or "").strip()]
    if not pending:
        ch.setdefault("meta", {})
        ch["meta"]["provider_id"] = prov.get("id") or ""
        ch["meta"]["model"] = prov.get("model") or ""
        return workspace.save_chapter(library_root, book_id, chapter_id, ch, sync_book=True)

    # 建立前文滾動視窗（若接續翻譯，先載入已完成段落作為上下文）
    context_pairs = []
    chunks = _make_chunks(paras, chunk_chars)
    total_chunks = len(chunks)

    for c_idx, chunk in enumerate(chunks, start=1):
        if cancel_check and cancel_check():
            workspace.save_chapter(library_root, book_id, chapter_id, ch, sync_book=True)
            raise InterruptedError("使用者已取消翻譯任務")

        need = [p for p in chunk if force or not str(p.get("dst") or "").strip()]
        if need:
            src_list = [p["src"] for p in chunk]
            dst_list = translate_chunk(
                src_list,
                direction,
                prov,
                cfg,
                gloss_entries,
                context_pairs[-context_paras:] if context_paras else [],
                root=root,
                chat_fn=chat_fn,
            )
            for p, d in zip(chunk, dst_list):
                if force or not str(p.get("dst") or "").strip():
                    p["dst"] = d
                    p["edited"] = False
            ch.setdefault("meta", {})
            ch["meta"]["provider_id"] = prov.get("id") or ""
            ch["meta"]["model"] = prov.get("model") or ""
            workspace.save_chapter(library_root, book_id, chapter_id, ch, sync_book=True)

        for p in chunk:
            if p.get("dst"):
                context_pairs.append((p["src"], p["dst"]))
        if on_progress:
            on_progress(c_idx, total_chunks, ch.get("title") or chapter_id)

    return workspace.load_chapter(library_root, book_id, chapter_id)


def translate_book(
    library_root,
    book_id,
    cfg,
    *,
    chapter_ids=None,
    provider_id=None,
    force=False,
    root=None,
    models_dir=None,
    on_progress=None,
    cancel_check=None,
    chat_fn=None,
):
    meta = workspace.load_book(library_root, book_id)
    chapters = meta.get("chapters") or []
    wanted = set(chapter_ids) if chapter_ids else None
    targets = [c for c in chapters if (wanted is None or c["id"] in wanted)]
    if not force:
        targets = [c for c in targets if not c.get("translated")]

    # 若書名尚未有譯名，順便翻譯書名
    if (force or not str(meta.get("title_trans") or "").strip()) and str(meta.get("title") or "").strip():
        direction = meta.get("direction") or "ja->zh-TW"
        prov = llm.find_provider(cfg, provider_id=provider_id, direction=direction)
        if chat_fn is None:
            llama_mgr.ensure_started_for_url(cfg, prov.get("base_url") or "", models_dir=models_dir)
        bdir = workspace.safe_book_dir(library_root, book_id)
        hits = glossary.match(glossary.load(bdir), [meta["title"]])
        title_trans = _translate_single_para(
            meta["title"], direction, prov, cfg, hits, [], root=root, chat_fn=chat_fn
        )
        workspace.update_book_meta(library_root, book_id, title_trans=title_trans)

    total = len(targets)
    done = 0
    for idx, ch_item in enumerate(targets, start=1):
        if cancel_check and cancel_check():
            break
        cid = ch_item["id"]
        if on_progress:
            on_progress(idx - 1, total, "正在翻譯：%s（%d/%d）" % (ch_item.get("title") or cid, idx, total))
        translate_chapter(
            library_root,
            book_id,
            cid,
            cfg,
            provider_id=provider_id,
            force=force,
            root=root,
            models_dir=models_dir,
            cancel_check=cancel_check,
            chat_fn=chat_fn,
        )
        done += 1
        if on_progress:
            on_progress(done, total, "已完成：%s（%d/%d）" % (ch_item.get("title") or cid, done, total))

    return {"book_id": book_id, "translated": done, "total": total}


def _group_contiguous(indices, max_unit=6):
    """將已排序的段落索引分組為連續的小型翻譯單元（每組最多 max_unit 段，兼顧上下文與重翻速度）。"""
    if not indices:
        return []
    groups = []
    cur = [indices[0]]
    for idx in indices[1:]:
        if idx == cur[-1] + 1 and len(cur) < max_unit:
            cur.append(idx)
        else:
            groups.append(cur)
            cur = [idx]
    if cur:
        groups.append(cur)
    return groups


def retranslate_paragraphs(
    library_root,
    book_id,
    chapter_id,
    para_ids,
    cfg,
    *,
    provider_id=None,
    root=None,
    models_dir=None,
    on_progress=None,
    cancel_check=None,
    chat_fn=None,
):
    """僅重翻單章內指定的段落 ID（自動分組為 5–6 段小型翻譯單元並帶入前文脈絡與術語表）。"""
    wanted = {int(pid) for pid in (para_ids or [])}
    if not wanted:
        raise ValueError("請至少勾選一個段落")

    meta = workspace.load_book(library_root, book_id)
    direction = meta.get("direction") or "ja->zh-TW"
    prov = llm.find_provider(cfg, provider_id=provider_id, direction=direction)
    if chat_fn is None:
        llama_mgr.ensure_started_for_url(
            cfg,
            prov.get("base_url") or "",
            models_dir=models_dir,
            model_path_override=prov.get("_model_path"),
        )

    bdir = workspace.safe_book_dir(library_root, book_id)
    gloss_entries = glossary.load(bdir)
    ch = workspace.load_chapter(library_root, book_id, chapter_id)
    paras = ch.get("paragraphs") or []

    t_cfg = cfg.get("translation") or {}
    context_paras = max(1, int(t_cfg.get("context_paras", 3)))

    target_indices = [i for i, p in enumerate(paras) if int(p.get("id") or 0) in wanted]
    if not target_indices:
        raise ValueError("在本章找不到指定的段落")

    units = _group_contiguous(target_indices, max_unit=6)
    total_units = len(units)
    updated = 0

    for u_idx, unit in enumerate(units, start=1):
        if cancel_check and cancel_check():
            workspace.save_chapter(library_root, book_id, chapter_id, ch, sync_book=True)
            raise InterruptedError("使用者已取消重翻任務")

        first_i = unit[0]
        ctx_pairs = []
        for ci in range(max(0, first_i - context_paras), first_i):
            if str(paras[ci].get("dst") or "").strip():
                ctx_pairs.append((paras[ci]["src"], paras[ci]["dst"]))

        src_list = [paras[i]["src"] for i in unit]
        dst_list = translate_chunk(
            src_list,
            direction,
            prov,
            cfg,
            gloss_entries,
            ctx_pairs,
            root=root,
            chat_fn=chat_fn,
        )
        for i, d in zip(unit, dst_list):
            paras[i]["dst"] = d
            paras[i]["edited"] = False
            updated += 1

        ch.setdefault("meta", {})
        ch["meta"]["provider_id"] = prov.get("id") or ""
        ch["meta"]["model"] = prov.get("model") or ""
        workspace.save_chapter(library_root, book_id, chapter_id, ch, sync_book=True)
        if on_progress:
            on_progress(u_idx, total_units, "已重翻 %d/%d 個單元（%d 段）" % (u_idx, total_units, updated))

    return {
        "book_id": book_id,
        "chapter_id": chapter_id,
        "updated_paragraphs": updated,
        "chapter": workspace.load_chapter(library_root, book_id, chapter_id),
    }


def retranslate_by_terms(
    library_root,
    book_id,
    cfg,
    *,
    term_srcs=None,
    only_missing_dst=True,
    provider_id=None,
    root=None,
    models_dir=None,
    on_progress=None,
    cancel_check=None,
    chat_fn=None,
):
    """掃描全書已翻譯段落，只重翻命中術語表（且譯文尚未反映新譯名）的小型翻譯單元。"""
    meta = workspace.load_book(library_root, book_id)
    bdir = workspace.safe_book_dir(library_root, book_id)
    all_entries = glossary.load(bdir)
    if term_srcs:
        wanted_src = {str(s).strip() for s in term_srcs if str(s).strip()}
        entries = [e for e in all_entries if e["src"] in wanted_src]
    else:
        entries = all_entries

    if not entries:
        raise ValueError("術語表為空或找不到指定詞條，請先儲存術語表")

    # 預先掃描全書需要重翻的章節與段落
    plan = []
    total_paras = 0
    for item in meta.get("chapters") or []:
        ch = workspace.load_chapter(library_root, book_id, item["id"])
        hit_ids = []
        for p in ch.get("paragraphs") or []:
            src = str(p.get("src") or "")
            dst = str(p.get("dst") or "").strip()
            if not dst:
                continue
            matched = False
            for e in entries:
                if e["src"] in src:
                    if (not only_missing_dst) or (e["dst"] not in dst):
                        matched = True
                        break
            if matched:
                hit_ids.append(int(p["id"]))
        if hit_ids:
            plan.append((item["id"], item.get("title") or item["id"], hit_ids))
            total_paras += len(hit_ids)

    if not plan:
        return {"book_id": book_id, "chapters_updated": 0, "paragraphs_updated": 0}

    done_paras = 0
    chapters_done = 0
    for cid, ctitle, pids in plan:
        if cancel_check and cancel_check():
            break
        if on_progress:
            on_progress(done_paras, total_paras, "套用術語重翻：%s（%d 段）" % (ctitle, len(pids)))
        res = retranslate_paragraphs(
            library_root,
            book_id,
            cid,
            pids,
            cfg,
            provider_id=provider_id,
            root=root,
            models_dir=models_dir,
            cancel_check=cancel_check,
            chat_fn=chat_fn,
        )
        done_paras += res["updated_paragraphs"]
        chapters_done += 1
        if on_progress:
            on_progress(done_paras, total_paras, "已完成 %s（累計 %d/%d 段）" % (ctitle, done_paras, total_paras))

    return {
        "book_id": book_id,
        "chapters_updated": chapters_done,
        "paragraphs_updated": done_paras,
    }
