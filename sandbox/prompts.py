# -*- coding: utf-8 -*-
"""場景沙盒 Prompt 組裝器（可混搭題材護欄＋參考 picwrite 的可調式場景預設＋情報隔離＋互動遊戲選項模式）。"""
from typing import Any

GENRE_GUARDRAILS = {
    "military": (
        "【歷史／軍事／權謀硬約束】\n"
        "- 嚴格遵守指揮鏈權限、階級禮儀與越權後果，不得隨意無代價違抗軍令。\n"
        "- 行動必須考慮後勤補給線、通訊速度、地形修正與兵力消耗，不可瞬間移動或無損作戰。\n"
        "- 政治正當性、派系平衡與士氣會實質限制角色選項。"
    ),
    "scifi": (
        "【科幻／太空歌劇硬約束】\n"
        "- 嚴格遵守星際通訊延遲、躍遷航道／節點拓撲與載具能源／維修條件。\n"
        "- 科技代差與偵測盲區具有決定性；角色只能依據已抵達的訊號與情報判斷。\n"
        "- 軌道環境、維生系統與制度規則皆應在對白與戰術中自然體現。"
    ),
    "fantasy": (
        "【奇幻／異世界／西幻硬約束】\n"
        "- 嚴格遵守超凡體系的能力上限、施法資源／精神與身體代價，不可無故開外掛。\n"
        "- 注意當下場域屬性（禁魔、聖域、詛咒、秘境規則）對超凡手段的修正。\n"
        "- 血脈契約、神祇誓言、古物副作用與陣營禁忌必須產生真實約束。"
    ),
    "xianxia": (
        "【仙俠／玄幻／武俠硬約束】\n"
        "- 嚴格遵守境界差距、靈氣／內力儲量與功法反噬，越階對敵必須付出實質代價或靠局勢破局。\n"
        "- 宗門戒律、師承名分、江湖道義與因果誓言會實質約束角色選擇。\n"
        "- 丹藥、法寶、陣法與秘境開啟條件皆有冷卻、耗材與暴露風險，不可憑空無限取用。"
    ),
    "urban": (
        "【現代都市／職場硬約束】\n"
        "- 嚴格遵守現實法律、警政流程、社會輿論與職場層級權責，違法或失言會留下實質後果。\n"
        "- 行動必須考慮金錢預算、人情成本、通勤時間與公開場合的監控／目擊風險。\n"
        "- 訊息傳遞透過手機、通訊軟體與會議，注意已讀、延遲回覆與截圖留證等細節。"
    ),
    "mystery": (
        "【懸疑／推理／驚悚硬約束】\n"
        "- 所有推理結論必須建立在「已登場或合理可得」的線索上，禁止角色憑空讀心或神諭破案。\n"
        "- 嚴格維持時間軸、不在場證明、視野盲區與物證保存狀態的一致性。\n"
        "- 資訊落差與誤導會讓角色做出錯誤判斷；錯誤指控或暴露底牌必須帶來實際危機。"
    ),
    "romance": (
        "【戀愛／情感／輕小說硬約束】\n"
        "- 情感升溫與關係轉折必須透過具體互動、微表情、試探與共同經歷逐步累積，避免突兀跳轉。\n"
        "- 角色仍保有各自的生活節奏、社交顧慮、過去心結與自尊底線，不會無條件迎合他人。\n"
        "- 重視對白潛台詞、距離感變化、稱呼微調與安靜停頓帶來的情緒張力。"
    ),
    "dark": (
        "【暗黑／成人／官能向硬約束】\n"
        "- 忠實呈現人性陰暗、權力博弈、慾望與心理衝突，不無故柔化角色本性或強行洗白。\n"
        "- 越界行為、欺瞞、背叛與沉溺必須伴隨相應的信任崩塌、心理創傷或現實代價。\n"
        "- 氛圍與官能張力應服務於角色關係與處境，避免脫離性格與上下文的空洞描寫。"
    ),
}

SCENE_PRESETS = {
    "council_debate": {
        "label": "軍議／權謀辯論",
        "guide": "聚焦多方利益交鋒、情報落差、言外之意與權力制衡。每人只說符合自己立場與利益的話，避免直接說破所有盤算。",
    },
    "diplomacy": {
        "label": "外交談判／密會",
        "guide": "強調試探、底線交換、禮儀下的暗流與承諾代價。注重微表情、停頓、座位距離與語氣分寸。",
    },
    "crisis_action": {
        "label": "危機爆發／戰場指揮",
        "guide": "節奏緊湊、資訊不完整、時間壓力強烈。重點放在即時決策、錯誤判斷的代價與環境威脅，避免冗長說明。",
    },
    "daily_bonding": {
        "label": "日常互動／角色刻畫",
        "guide": "放慢節奏展現角色本色、生活習慣、幽默感、弱點與人際默契，避免把人物寫成只會推進主線的工具人。",
    },
    "director_narration": {
        "label": "導演旁白／群像推演",
        "guide": "以客觀沉穩的群像鏡頭推進局勢，交替呈現多名在場者的反應與環境變化，凸顯因果連鎖。",
    },
    "interactive_novel": {
        "label": "互動小說製作人（五感意識流）",
        "guide": (
            "以沉浸式小說家兼互動遊戲製作人視角推進劇情，擅長長短句交錯、自然口吻與停頓感，"
            "把策略與局勢轉化為角色的心路歷程、對話與當下行動。強化五感細節（視覺光影、觸覺溫度與阻力、"
            "聽覺鼻息與環境音、氣味與心理波動），節制推進速度避免角色狀態突兀跳轉。"
        ),
    },
}

POV_PRESETS = {
    "third_multi": "第三人稱群像／多視角切換（貼近當下發話或行動角色的感知）",
    "third_limited": "第三人稱有限視角（鎖定單一焦點角色的認知與情緒）",
    "first": "第一人稱親歷視角（「我」的所見所聞與即時判斷，意識流自然推進）",
    "script": "劇本／對話體（角色名：台詞，輔以精簡舞台動作指示）",
}

RATING_PRESETS = {
    "sfw": "一般全年齡尺度（著重情節張力、心理刻畫與氛圍營造）",
    "dramatic": "成人寫實尺度（允許展現戰場殘酷、政治陰暗與強烈情緒衝突）",
    "mature": "高自由度成人文學尺度（忠實呈現黑暗、殘酷或親密情境，不無故柔化角色本性）",
}

OPTION_MODES = {
    "simple": {
        "label": "精簡 3 選（1. / 2. / 3.）",
        "guide": (
            "【尾端互動選項（方便快速推演）】\n"
            "在本次演出段落結束後，另起一行簡短列出 3 個合理且具衝突張力的下一步走向供作者選擇，格式固定如下：\n"
            "1. 選項一內容\n"
            "2. 選項二內容\n"
            "3. 選項三內容"
        ),
    },
    "interactive": {
        "label": "互動遊戲分類選項（【劇情／情感／宏觀／微觀】＋777/999/000）",
        "guide": (
            "【尾端互動選項（互動小說分類格式）】\n"
            "章節本文結束後，另起一行以分類＋【選項】條列提供 3～5 個下一步走向（每個選項簡短精煉，方便作者點選），並可依情況包含下列分類：\n"
            "**🎭 劇情向**\n"
            "- 【直接解決】：果斷處理當前衝突\n"
            "- 【引入意外因素】：外部介入或反轉線索\n"
            "- 【配角視角】：切換或揭露配角隱藏想法\n"
            "**❤️ 情感向**\n"
            "- 【情感深化】：聚焦關係、信任、依戀或拉扯\n"
            "**🌐 宏觀向**\n"
            "- 【世界觀】：觸動派系、情報或大局變化\n"
            "**⚡ 微觀動作**\n"
            "- 【延緩節奏】：細寫五感、環境與呼吸停頓\n"
            "- 【後勤補給】：確認物資、通訊與體力狀態\n"
            "**後台指令（可選）**\n"
            "- 【777】：進入自動隨機推導模式（下回合開頭先簡述隨機抽中的項目）\n"
            "- 【999】：結束自動推導，恢復手動選擇模式\n"
            "- 【000】：快速收束並推演本場結局"
        ),
    },
    "none": {
        "label": "不附加選項（純敘事）",
        "guide": "",
    },
}


def list_prompt_options(library_dir: str = "") -> dict[str, Any]:
    opt_modes = dict(OPTION_MODES)
    try:
        from . import templates
        for tpl in templates.list_templates(library_dir):
            tid = str(tpl.get("id") or "")
            if tid.startswith("options_") and len(tid) > len("options_"):
                key = tid[len("options_"):].strip().lower()
                if key and key != "none" and key not in opt_modes:
                    opt_modes[key] = {
                        "label": "%s（%s.md）" % (tpl.get("name") or key, tid),
                        "guide": tpl.get("body") or "",
                    }
    except Exception:
        pass
    return {
        "genres": GENRE_GUARDRAILS,
        "scenes": SCENE_PRESETS,
        "povs": POV_PRESETS,
        "ratings": RATING_PRESETS,
        "option_modes": opt_modes,
    }


def _find_node(world: dict, location_id: str) -> dict | None:
    for n in (world.get("graph") or {}).get("nodes") or []:
        if isinstance(n, dict) and n.get("id") == location_id:
            return n
    return None


def _build_known_facts_block(world: dict, participants: list[str]) -> str:
    items = (world.get("knowledge") or {}).get("items") or []
    if not items:
        return "（目前尚未登記個別情報；請勿讓角色未卜先知尚未公開的陰謀或遠方情報。）"
    pset = set(participants)
    lines = []
    for it in items:
        if not isinstance(it, dict):
            continue
        fact = str(it.get("fact") or it.get("content") or "").strip()
        if not fact:
            continue
        knowers = it.get("known_by") or it.get("holders") or []
        if isinstance(knowers, str):
            knowers = [x.strip() for x in knowers.split(",") if x.strip()]
        kset = set(knowers)
        if not pset or kset & pset:
            who = "、".join(sorted(kset & pset)) if (pset and kset & pset) else ("、".join(knowers) or "公開")
            lines.append("- [%s] 僅知情者：%s" % (fact, who))
    if not lines:
        return "（在場角色目前皆不知曉追蹤表中的秘密情報，請嚴格遵守情報隔離，不可洩漏！）"
    return "\n".join(lines)


def _get_option_guide(option_mode: str, library_dir: str = "") -> str:
    if not option_mode or option_mode == "none":
        return ""
    tpl_id = "options_" + option_mode
    try:
        from . import templates
        tpl = templates.get_template(library_dir, tpl_id)
        if tpl.get("body"):
            return tpl["body"]
    except Exception:
        pass
    return (OPTION_MODES.get(option_mode) or {}).get("guide", "")


def build_system_prompt(world: dict, run: dict, prompt_config: dict | None = None, *, library_dir: str = "") -> str:
    """組裝沙盒推演系統提示詞，支援自訂追加／完全覆寫、題材混搭護欄、情報隔離與互動選項模式。"""
    cfg = prompt_config if isinstance(prompt_config, dict) else (run.get("prompt_config") or {})
    meta = world.get("meta") or {}
    genres = meta.get("genres") or ["military"]
    location_id = run.get("location_id") or ""
    participants = list(run.get("participants") or [])

    scene_key = str(cfg.get("scene_preset") or "council_debate")
    scene_info = SCENE_PRESETS.get(scene_key) or SCENE_PRESETS["council_debate"]
    pov_key = str(cfg.get("pov") or "third_multi")
    pov_text = POV_PRESETS.get(pov_key) or POV_PRESETS["third_multi"]
    rating_key = str(cfg.get("rating") or "dramatic")
    rating_text = RATING_PRESETS.get(rating_key) or RATING_PRESETS["dramatic"]

    # 相容舊欄位 suggest_options（bool）、內建模式（simple/interactive/none）與自訂 options_*.md
    option_mode = str(cfg.get("option_mode") or "").strip().lower()
    if not option_mode:
        option_mode = "simple" if cfg.get("suggest_options", True) else "none"
    if option_mode not in OPTION_MODES and not _get_option_guide(option_mode, library_dir):
        option_mode = "simple"

    custom_system = str(cfg.get("custom_system") or "").strip()
    custom_mode = str(cfg.get("system_prompt_mode") or "append").strip().lower()
    pure_prose = bool(cfg.get("pure_prose", False))
    hidden_stats = bool(cfg.get("hidden_stats", False))

    if custom_system and custom_mode == "replace":
        parts = [custom_system]
        node = _find_node(world, location_id)
        if node:
            parts += ["", "【當前場景地點】", "%s（%s）" % (node.get("name") or location_id, location_id)]
        if participants:
            chars_by_id = {c.get("id"): c for c in (world.get("characters") or []) if isinstance(c, dict)}
            parts += ["", "【在場角色】"]
            for cid in participants:
                c = chars_by_id.get(cid)
                parts.append("- %s" % ((c.get("name") or cid) if c else cid))
        opt_guide = _get_option_guide(option_mode, library_dir)
        if opt_guide:
            parts += ["", opt_guide]
        return "\n".join(parts).strip()

    parts = [
        "你是「場景沙盒」敘事推演導演。請使用自然流暢的繁體中文（台灣慣用語）進行演繹。",
        "你的任務不是強行把人物變成推進大綱的工具人，而是讓每個角色忠實依據自己的性格、利益（Agenda）、底線（Bottom Line）、說話習慣（Voice Anchor）與「當下真正知道的情報」自然行動與對話。",
        "",
        "【世界背景】",
        "- 世界名稱：%s" % (meta.get("title") or meta.get("id") or "未命名世界"),
        "- 當前時間：%s %s" % (meta.get("calendar") or "", meta.get("current_time") or ""),
    ]

    rules = str(world.get("rules") or "").strip()
    if rules:
        parts += ["", "【世界硬規則】", rules[:1800]]

    genre_blocks = [GENRE_GUARDRAILS[g] for g in genres if g in GENRE_GUARDRAILS]
    if genre_blocks:
        parts += [""] + genre_blocks

    node = _find_node(world, location_id)
    if node:
        parts += [
            "",
            "【當前場景地點】",
            "- 地點：%s（%s）" % (node.get("name") or location_id, location_id),
        ]
        if node.get("owner_faction"):
            parts.append("- 控制勢力：%s" % node["owner_faction"])
        if node.get("traits"):
            parts.append("- 場域特性：%s" % "、".join(node["traits"]))
        if node.get("description"):
            parts.append("- 環境描述：%s" % node["description"])
        routes = [
            r for r in (world.get("graph") or {}).get("routes") or []
            if isinstance(r, dict) and (r.get("from") == location_id or r.get("to") == location_id)
        ]
        if routes:
            parts.append("- 聯外路線：" + "；".join(
                "%s↔%s（耗時 %s%s%s）" % (
                    r.get("from"), r.get("to"), r.get("travel_time") or "?",
                    ("，通訊延遲 " + r["comm_delay"]) if r.get("comm_delay") else "",
                    "，補給線" if r.get("is_supply_line") else "",
                ) for r in routes[:8]
            ))

    chars_by_id = {c.get("id"): c for c in (world.get("characters") or []) if isinstance(c, dict)}
    if participants:
        parts += ["", "【在場角色檔案】"]
        for cid in participants:
            c = chars_by_id.get(cid)
            if not c:
                parts.append("- %s（尚未建檔）" % cid)
                continue
            line = "### %s（%s｜陣營：%s｜職位／定位：%s）" % (
                c.get("name") or cid, cid, c.get("faction_id") or "無", c.get("role") or "supporting",
            )
            parts.append(line)
            if c.get("agenda"):
                parts.append("  - 當前意圖／目標：%s" % c["agenda"])
            if c.get("bottom_line"):
                parts.append("  - 絕對底線：%s" % c["bottom_line"])
            if c.get("voice_anchor"):
                parts.append("  - 說話風格／語氣錨點：%s" % c["voice_anchor"])
            if c.get("body"):
                parts.append("  - 背景摘要：%s" % c["body"].strip()[:400])

    pset = set(participants)
    rel_items = [
        r for r in (world.get("relations") or {}).get("items") or []
        if isinstance(r, dict) and (not pset or r.get("who") in pset or r.get("toward") in pset)
    ]
    if rel_items:
        parts += ["", "【相關人物關係】"]
        for r in rel_items[:20]:
            parts.append("- %s → %s：%s%s" % (
                r.get("who") or "?", r.get("toward") or "?",
                r.get("attitude") or "", ("（%s）" % r["note"]) if r.get("note") else "",
            ))

    parts += ["", "【情報隔離（嚴格遵守）】", _build_known_facts_block(world, participants)]

    clocks = (world.get("clocks") or {}).get("items") or []
    if clocks:
        parts += ["", "【進行中的危機時鐘】"]
        for clk in clocks[:8]:
            parts.append("- %s（%s）：%d/%d｜觸發：%s" % (
                clk.get("title") or clk.get("id"), clk.get("id"),
                int(clk.get("progress") or 0), int(clk.get("max") or 4),
                clk.get("trigger") or "未定",
            ))

    parts += [
        "",
        "【本次演出設定】",
        "- 場景模式：%s — %s" % (scene_info["label"], scene_info["guide"]),
        "- 敘事視角：%s" % pov_text,
        "- 創作尺度：%s" % rating_text,
    ]
    if pure_prose:
        parts.append("- 正文格式：敘事正文絕對禁止使用編號、點狀符號、段落標題或任何 Markdown 標記，請純以敘述與角色對話自然連貫。")
    if hidden_stats:
        parts.append(
            "- 隱藏數值追蹤：請在後台默默追蹤角色狀態（意志力、危機感、體力／資源、好感度與心理曲線），"
            "將所有變化 100% 轉化為角色的語氣、停頓、身體反應與行動；絕對禁止在正文印出任何數值或狀態表。"
        )
    if run.get("scene_brief"):
        parts += ["- 場景初始情境：%s" % run["scene_brief"].strip()]

    src_ch = run.get("source_chapter") if isinstance(run.get("source_chapter"), dict) else None
    if src_ch:
        smode = str(src_ch.get("mode") or "continue").strip().lower()
        if smode == "rewrite":
            parts += [
                "",
                "【單章改寫／修稿模式】",
                "- 來源單章：%s（%s/%s）" % (src_ch.get("title") or "", src_ch.get("zone") or "", src_ch.get("rel_file") or ""),
                "- 請以原章節為底稿直接產出完整改寫正文（可直接作為候選稿比對），保留未要求更動的關鍵事實與伏筆。",
            ]
        else:
            parts += [
                "",
                "【單章續寫／後續推演模式】",
                "- 來源單章：%s（%s/%s）" % (src_ch.get("title") or "", src_ch.get("zone") or "", src_ch.get("rel_file") or ""),
                "- 請無縫承接原章節結尾的語氣、時間點與角色狀態往下推演，不要複述前文。",
            ]

    style_raw = str(world.get("style") or "").strip()
    if style_raw:
        try:
            from studio import context as studio_ctx, shared as studio_shared
            style_body = studio_shared.clean_body(style_raw).strip()
            if style_body:
                parts += ["", "【本書文風規範（優先於一般寫作技法）】", style_body[:3000]]
            metrics = studio_shared.parse_metrics(style_raw)
            metric_vals = [
                "%s：%s" % (k, metrics[k])
                for k in studio_ctx.STYLE_KEYS
                if metrics.get(k) not in (None, "")
            ]
            if metric_vals:
                parts += ["", "【文風目標（可量測；請盡量貼近）】", "｜".join(metric_vals)]
        except Exception:
            parts += ["", "【本書文風規範（優先於一般寫作技法）】", style_raw[:3000]]

    if custom_system:
        parts += ["", "【使用者自訂導演／場景 Prompt】", custom_system]

    opt_guide = _get_option_guide(option_mode, library_dir)
    if opt_guide:
        parts += ["", opt_guide]

    return "\n".join(parts).strip()
