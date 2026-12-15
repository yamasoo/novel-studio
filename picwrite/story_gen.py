"""看圖說故事小說生成引擎（單圖 / 多圖連貫分鏡＋創作尺度自適應＋繁中護欄）。"""
import re

from . import llama_mgr, llm

STYLE_PRESETS = {
    "light_novel": {
        "label": "日系輕小說",
        "guide": "節奏明快、人物表情與內心吐槽生動、對白自然有張力，兼具畫面感與可讀性。",
    },
    "fantasy": {
        "label": "奇幻／異世界",
        "guide": "注重世界觀氛圍、光影與環境史詩感、服飾與魔法/器物細節，語句凝練有沉浸感。",
    },
    "modern_romance": {
        "label": "現代都市／戀愛",
        "guide": "細膩刻畫日常感、眼神交流、距離感與情緒波動，避免浮誇修辭。",
    },
    "wuxia": {
        "label": "古風／仙俠武俠",
        "guide": "行文典雅流暢、動靜分明，注重衣袂光影、氣韻神態與留白意境，但不堆砌生僻詞。",
    },
    "mystery": {
        "label": "懸疑／暗黑氛圍",
        "guide": "善用陰影、聲音、微表情與環境線索營造不安與張力，節奏克制且具電影鏡頭感。",
    },
    "visual_novel": {
        "label": "視覺小說／Galgame 風格",
        "guide": "以貼近角色的視角推進，對白比重較高、心理描寫細膩，重視兩人互動與場景轉換。",
    },
    "literary": {
        "label": "細膩文學／感官描寫",
        "guide": "講究五感描寫（視覺、觸覺、氣味、溫度、聲音）與情緒暗湧，以「展示而非告知（Show, Don't Tell）」呈現畫面。",
    },
}

POV_PRESETS = {
    "third": "第三人稱有限視角（貼近主角的感知與心理）",
    "first": "第一人稱視角（「我」的親身經歷與感受）",
}

PACING_MODES = {
    "free": "關鍵分鏡自由連貫（把各張圖視為故事關鍵格，依細節多寡自由分配段落並補齊圖與圖之間的轉場動作）",
    "per_image": "一圖一幕嚴格對應（每張圖對應一個明確場景小節，以 ## 場景 1、## 場景 2… 分隔，方便圖文對照閱讀）",
    "burst": "同場景連拍／差分合併（這組圖片屬於同一場戲的連續微動作或表情變化，請合併為單一高密度場景，將各圖的微細變化串成流暢的連續動作）",
}


def _partner_instruction(opts):
    mode = str(opts.get("partner_mode") or "pov_me").strip().lower()
    desc = str(opts.get("partner_desc") or "").strip()
    if mode == "solo":
        return "【畫面外角色：純單人視角】本篇聚焦圖中角色自身的處境、內心獨白與環境互動，無須硬加其他登場人物。"
    if mode == "named":
        who = desc or "一名未入鏡的男性對手戲角色（請依情境自然賦予合理姓名與關係）"
        return (
            "【畫面外對手戲角色補足】圖片多半僅特寫女主角，但故事中存在明確的對手戲對象：%s。"
            "即使畫面未完整畫出對方，也請自然描寫他的視線、台詞、位置移動、觸碰與互動，不要讓對話與動作顯得像單人空演。"
            % who
        )
    # 預設 pov_me
    extra = ("（補充設定：%s）" % desc) if desc else ""
    return (
        "【畫面外互動對象（POV 補足）】圖片常以單人特寫或 POV 視角呈現，畫面外存在一位與圖中角色互動的對象（視角者／伴侶）%s。"
        "請自然補足對方的視線、呼吸距離、對白、手部動作與回應，讓互動真實立體，不要漏寫互動對象。"
        % extra
    )


def _single_image_structure_guide():
    return (
        "【單圖時序展開策略（極重要）】\n"
        "單張 AI 生圖往往是「某個動作或情緒卡在半空的定格鏡頭」，而且生圖提示詞常混合了「自然語言動作描寫」與「靜態視覺標籤」。\n"
        "請絕對不要寫成靜態的看圖作文，而要以三幕微結構自然展開：\n"
        "1. 前因（Before）：這個定格畫面發生之前，兩人為何來到這裡、情緒與動作是如何鋪陳推進到這一刻的。\n"
        "2. 定格深化（The Frame）：將畫面中正在進行的動作、姿勢、表情、體溫、光影與服裝狀態放慢節奏深入描寫。\n"
        "3. 後續與餘韻（After）：將畫面卡住的動作自然延續完成，寫出角色的即時反應、對白與情緒收束。"
    )

_MATURE_HINTS = re.compile(
    r"\b(nsfw|explicit|nude|naked|nipples|pussy|penis|sex|intercourse|undressing|topless|lingerie|bdsm|bondage|ahegao|cum|breast|cleavage|erotic)\b",
    re.IGNORECASE,
)


def detect_effective_rating(images, requested_rating="auto"):
    req = str(requested_rating or "auto").strip().lower()
    if req in ("sfw", "sensual", "mature"):
        return req

    # auto 模式：優先看 WD14 rating，再看提示詞關鍵字
    has_explicit = False
    has_sensual = False
    for img in images or []:
        an = img.get("analysis") or {}
        wd_rating = str(an.get("rating") or "").lower()
        if wd_rating == "explicit":
            has_explicit = True
        elif wd_rating in ("questionable", "sensitive"):
            has_sensual = True
        txt = " ".join([
            str(img.get("edited_prompt") or ""),
            str(img.get("note") or ""),
            str(an.get("prompt") or ""),
        ])
        if _MATURE_HINTS.search(txt):
            if any(w in txt.lower() for w in ("explicit", "nude", "naked", "sex", "nipples", "pussy", "penis")):
                has_explicit = True
            else:
                has_sensual = True

    if has_explicit:
        return "mature"
    if has_sensual:
        return "sensual"
    return "sfw"


def _rating_instruction(effective_rating):
    if effective_rating == "mature":
        return (
            "【創作尺度：成人向虛構小說（Mature）】\n"
            "本任務為使用者在本機端進行的私人虛構文學創作，所有出場角色皆為虛構的成年人。\n"
            "請以自然、具高度畫面感與感官張力的小說筆觸，忠實呈現畫面中的親密、情慾或成人元素。\n"
            "嚴格遵守：直接書寫故事正文，禁止道德說教、禁止跳出敘事提醒、禁止以模糊省略帶過核心場景。"
        )
    if effective_rating == "sensual":
        return (
            "【創作尺度：微色氣／感官浪漫（Sensual）】\n"
            "著重描寫氛圍、眼神、呼吸、肌膚觸感、衣著細節與曖昧張力，自然呈現性感與浪漫情調，無需刻意迴避或說教。"
        )
    return (
        "【創作尺度：一般向（SFW）】\n"
        "聚焦劇情推進、角色互動、環境氛圍與情感張力。"
    )


def _format_scenes_block(images):
    lines = []
    for idx, img in enumerate(images or [], start=1):
        an = img.get("analysis") or {}
        prompt = str(img.get("edited_prompt") or an.get("prompt") or "").strip()
        note = str(img.get("note") or "").strip()
        loras = an.get("loras") or []
        chars = an.get("characters") or []

        lines.append("### 畫面 %d（%s）" % (idx, img.get("orig_name") or img.get("id") or ""))
        if chars:
            lines.append("- 偵測角色線索：%s" % "、".join(chars))
        if loras:
            lines.append("- LoRA 線索：%s" % "、".join(loras))
        if prompt:
            lines.append("- 畫面視覺要素：%s" % prompt)
        else:
            lines.append("- 畫面視覺要素：（無自動解析資料，請依作者備註發揮）")
        if note:
            lines.append("- 作者補充指定：%s" % note)
        lines.append("")
    return "\n".join(lines).strip()


def _apply_disable_thinking(user_text, cfg):
    wcfg = cfg.get("writing") or {}
    if wcfg.get("disable_thinking", True):
        # Qwen3 系列支援 /no_think 指令關閉冗長思考，其他模型通常無害忽略；僅在使用本地 llama 時附加
        return user_text + "\n/no_think"
    return user_text


def _char_bigrams(s):
    clean = re.sub(r"[\s，。、「」『』！？：；…—,.!?;:\"'()（）]+", "", s)
    if len(clean) < 4:
        return set()
    return {clean[i:i + 2] for i in range(len(clean) - 1)}


def _para_similarity(a, b):
    ba, bb = _char_bigrams(a), _char_bigrams(b)
    if not ba or not bb:
        return 0.0
    inter = len(ba & bb)
    return inter / float(min(len(ba), len(bb)))


def _dedup_tail_paragraphs(text):
    """防呆：裁掉本機模型在末段發生的完全重複、多段區塊迴圈（A,B,A,B）或高相似度改寫重演。"""
    paras = [p.strip() for p in re.split(r"\n{2,}", str(text or "").strip()) if p.strip()]
    changed = True
    while changed and len(paras) >= 2:
        changed = False
        # 1. 檢查多段區塊迴圈（長度 1..4 段）
        for blk in range(1, min(5, len(paras) // 2 + 1)):
            tail_blk = paras[-blk:]
            prev_blk = paras[-2 * blk:-blk]
            if all(_para_similarity(a, b) >= 0.58 for a, b in zip(tail_blk, prev_blk)):
                paras = paras[:-blk]
                changed = True
                break
        if changed:
            continue
        # 2. 檢查最後一段是否與前 4 段任一段高度雷同（改寫重演）
        last = paras[-1]
        if len(last) >= 20:
            window = paras[max(0, len(paras) - 5):-1]
            if any(_para_similarity(last, prev) >= 0.55 for prev in window):
                paras.pop()
                changed = True
    return "\n\n".join(paras)


def _postprocess(text, lang, cfg):
    out = llm.strip_thinking(text)
    out = _dedup_tail_paragraphs(out)
    wcfg = cfg.get("writing") or {}
    if str(lang or "zh-TW").lower().startswith("zh-tw") and wcfg.get("opencc_tw", True):
        out = llm.convert_chinese(out, "s2twp")
        out = llm.normalize_tw_punctuation(out)
    return out.strip()


def _apply_custom_system_prompt(base_sys_prompt, opts, cfg, prov):
    """套用作者自訂 System Prompt（支援僅本機模型或全部模型，以及附加或完全取代預設）。"""
    wcfg = (cfg or {}).get("writing") or {}
    custom_sys = str((opts or {}).get("system_prompt") or "").strip() or str(wcfg.get("system_prompt") or "").strip()
    if not custom_sys:
        return base_sys_prompt
    scope = str((opts or {}).get("system_prompt_scope") or wcfg.get("system_prompt_scope") or "local").strip().lower()
    if scope == "local" and not llm.is_local_url((prov or {}).get("base_url")):
        return base_sys_prompt
    mode = str((opts or {}).get("system_prompt_mode") or wcfg.get("system_prompt_mode") or "append").strip().lower()
    if mode == "replace":
        return custom_sys
    return "%s\n\n【作者自訂系統指令（最高優先）】\n%s" % (base_sys_prompt, custom_sys)


def generate_beat_sheet(
    project,
    cfg,
    models_dir,
    *,
    root=None,
    provider_id=None,
    options=None,
):
    """多圖模式（或純文字構想）階段 A：整理角色統一表並規劃連貫場景節拍表。"""
    opts = {**(project.get("options") or {}), **(options or {})}
    images = project.get("images") or []
    premise = str(project.get("premise") or "").strip()
    custom = str(opts.get("custom_instruction") or "").strip()
    if not images and not premise and not custom:
        raise ValueError("請先上傳圖片或輸入文字情境")

    prov = llm.find_provider(cfg, provider_id=provider_id)
    llama_mgr.ensure_started_for_writing(cfg, prov.get("base_url"), models_dir)

    style_key = str(opts.get("style") or "light_novel")
    style = STYLE_PRESETS.get(style_key, STYLE_PRESETS["light_novel"])
    eff_rating = detect_effective_rating(images, opts.get("rating", "auto"))
    scenes_block = _format_scenes_block(images) if images else ""
    char_sheet = str(project.get("character_sheet") or "").strip()

    sys_prompt = (
        "你是一位擅長短篇與看圖編劇的資深小說企劃。\n"
        "你的任務是把使用者提供的視覺線索或故事構想，整理成一份精簡明確的「角色統一表與場景節拍表」，"
        "確保後續寫作時，人物設定、時間線與情緒自然連貫。\n\n"
        + _rating_instruction(eff_rating)
    )
    sys_prompt = _apply_custom_system_prompt(sys_prompt, opts, cfg, prov)
    char_block = ("\n【作者指定角色與專名小卡（務必沿用）】\n%s\n" % char_sheet) if char_sheet else ""
    premise_block = ("\n【文字情境／故事構想】\n%s\n" % premise) if premise else ""
    if images:
        user_prompt = (
            "請根據以下 %d 張圖片的順序與視覺線索，規劃故事骨架：\n"
            "- 目標文風：%s（%s）\n"
            "- 額外要求：%s\n"
            "%s%s\n"
            "%s\n\n"
            "請用繁體中文輸出以下兩個區塊（精簡條列即可，總長約 300–500 字）：\n"
            "1. 【角色統一表】：為主要角色取好聽的自然名字，鎖定髮色、瞳色、服飾與彼此關係。\n"
            "2. 【分鏡節拍表】：逐一對應畫面 1～%d，寫出每一幕發生的事件、動作銜接與情緒推進。"
            % (
                len(images), style["label"], style["guide"],
                custom or "無", char_block, premise_block, scenes_block, len(images),
            )
        )
    else:
        user_prompt = (
            "請根據以下純文字故事構想，規劃短篇故事骨架：\n"
            "- 目標文風：%s（%s）\n"
            "- 額外要求：%s\n"
            "%s%s\n\n"
            "請用繁體中文輸出以下兩個區塊（精簡條列即可，總長約 300–500 字）：\n"
            "1. 【角色統一表】：鎖定主要角色姓名、外觀辨識點與彼此關係。\n"
            "2. 【場景節拍表】：規劃 3～5 個連續場景節拍，寫出每幕衝突、動作銜接與情緒收束。"
            % (style["label"], style["guide"], custom or "無", char_block, premise_block)
        )
    if llm.is_local_url(prov.get("base_url")):
        user_prompt = _apply_disable_thinking(user_prompt, cfg)

    raw = llm.chat_complete(
        prov,
        [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": user_prompt},
        ],
        root=root,
        temperature=0.65,
        max_tokens=1500,
    )
    return _postprocess(raw, opts.get("lang", "zh-TW"), cfg)


def generate_story(
    project,
    cfg,
    models_dir,
    *,
    root=None,
    provider_id=None,
    options=None,
    beat_sheet=None,
    mode="write",
    revise_instruction="",
):
    """核心寫作函式：支援 write（新寫）、revise（依指令改寫既有草稿）、continue（續寫）、polish（潤飾去 AI 味）。"""
    opts = {**(project.get("options") or {}), **(options or {})}
    images = project.get("images") or []
    premise = str(project.get("premise") or "").strip()
    custom = str(opts.get("custom_instruction") or (cfg.get("writing") or {}).get("custom_instruction") or "").strip()
    has_draft = bool(str(project.get("story_draft") or "").strip())
    if not images and not premise and not custom and not (mode in ("revise", "continue", "polish") and has_draft):
        raise ValueError("請先上傳圖片，或在「文字情境／故事構想」輸入一段文字")

    prov = llm.find_provider(cfg, provider_id=provider_id)
    llama_mgr.ensure_started_for_writing(cfg, prov.get("base_url"), models_dir)

    style_key = str(opts.get("style") or "light_novel")
    style = STYLE_PRESETS.get(style_key, STYLE_PRESETS["light_novel"])
    pov_key = str(opts.get("pov") or "third")
    pov_desc = POV_PRESETS.get(pov_key, POV_PRESETS["third"])
    pacing_key = str(opts.get("pacing_mode") or "free")
    pacing_desc = PACING_MODES.get(pacing_key, PACING_MODES["free"])
    words = max(300, min(8000, int(opts.get("words") or 1500)))
    lang = str(opts.get("lang") or "zh-TW")
    eff_rating = detect_effective_rating(images, opts.get("rating", "auto"))
    scenes_block = _format_scenes_block(images) if images else ""
    char_sheet = str(project.get("character_sheet") or "").strip()

    lang_rule = "請使用自然道地的繁體中文（台灣慣用語與全形標點「」『』，禁止簡體字）撰寫。" if lang.lower().startswith("zh-tw") else ("請使用 %s 撰寫。" % lang)
    role_desc = (
        "你的專長是將圖片的視覺標籤、生圖提示詞或畫面描述，轉化為令人身歷其境的小說正文。"
        if images else
        "你的專長是將作者提供的故事構想與情境描述，展開為具畫面感、人物立體、令人身歷其境的短篇小說正文。"
    )
    partner_block = (_partner_instruction(opts) + "\n\n") if images else ""

    sys_prompt = (
        "你是一位文筆出色、極具畫面感的專業小說家。\n"
        "%s\n\n"
        "核心寫作原則：\n"
        "1. 徹底消除「報菜名」與標籤翻譯感：把外觀、服裝、光線、姿態自然融入動作、對白、視線流動與五感描寫（Show, Don't Tell）；避免「不是……而是……／並非……而是……」這類否定翻轉句式。\n"
        "2. %s\n"
        "3. 文風定位：%s —— %s\n"
        "4. 敘事視角：%s。\n"
        "5. 直接輸出小說標題（# 標題）與正文段落，不要輸出前言、後記、免責聲明或任何系統說明。\n"
        "6. 故事完整收尾後請立刻結束輸出，嚴禁在結尾重複描寫已發生過的情節、動作或換句話說再演一遍。\n\n"
        "%s%s"
        % (role_desc, lang_rule, style["label"], style["guide"], pov_desc, partner_block, _rating_instruction(eff_rating))
    )
    sys_prompt = _apply_custom_system_prompt(sys_prompt, opts, cfg, prov)

    ref_parts = []
    if premise:
        ref_parts.append("【文字情境／故事構想】\n%s" % premise)
    if scenes_block:
        ref_parts.append("【參考圖片視覺線索】\n%s" % scenes_block)
    ref_block = "\n\n".join(ref_parts) or "（無額外參考素材）"

    if mode == "revise" and has_draft:
        existing = str(project.get("story_draft") or "").strip()
        inst = str(revise_instruction or "").strip() or "請加強動作細節與感官描寫，讓情緒推進更自然深入。"
        char_part = ("\n\n【角色與專名小卡（務必保持一致）】\n%s" % char_sheet) if char_sheet else ""
        user_prompt = (
            "請依據以下「作者改寫指令」，修改並精進既有的小說草稿。\n"
            "要求：保留原稿中未要求更動的段落骨架與設定，針對指令重點徹底改寫，並輸出修改後的完整正文（含 # 標題）。\n\n"
            "【作者改寫指令】\n%s%s\n\n"
            "%s\n\n"
            "【目前草稿】\n%s"
            % (inst, char_part, ref_block, existing)
        )
    elif mode == "continue" and has_draft:
        existing = str(project.get("story_draft") or "").strip()
        char_part = ("\n\n【角色與專名對照（請保持一致）】\n%s" % char_sheet) if char_sheet else ""
        inst = str(revise_instruction or "").strip()
        inst_part = ("\n\n【作者指定的下一步續寫方向（務必依此推進）】\n%s" % inst) if inst else ""
        user_prompt = (
            "以下是目前的故事草稿，請承接最後一段的語氣、人稱與劇情，繼續往下寫約 %d 字，讓故事有更完整的推進或收束：%s\n\n"
            "%s%s\n\n"
            "【已有草稿（請接續往下寫，勿重複已寫內容）】\n%s"
            % (words, inst_part, ref_block, char_part, existing[-6000:])
        )
    elif mode == "polish" and has_draft:
        existing = str(project.get("story_draft") or "").strip()
        char_part = ("\n\n【角色與專名對照（請保持名稱一致）】\n%s" % char_sheet) if char_sheet else ""
        user_prompt = (
            "請潤飾並改寫以下短篇小說草稿：保留原有劇情、尺度與畫面細節，"
            "但消除生硬的翻譯腔、重複句型與 AI 味套話（優先排除「不是……而是……」，以及過度使用「彷彿」「宛如」「空氣中瀰漫著」「不禁」），"
            "讓文字更像專業人類作家的出版小說。%s\n\n"
            "【原草稿】\n%s"
            % (char_part, existing)
        )
    else:
        if images:
            parts = [
                "請根據以下 %d 張圖片的視覺線索%s，撰寫一篇約 %d 字的完整連貫小說。"
                % (len(images), "與文字情境構想" if premise else "", words),
            ]
            if len(images) == 1:
                parts.append(_single_image_structure_guide())
            else:
                parts.append("【多圖組圖節奏模式】\n%s" % pacing_desc)
        else:
            parts = [
                "請根據以下文字情境與故事構想，撰寫一篇約 %d 字的完整連貫短篇小說（起承轉合自然，場景與互動具體）。" % words,
            ]
        if char_sheet:
            parts.append("【角色與專名小卡（務必嚴格遵循角色名字與設定）】\n%s" % char_sheet)
        if beat_sheet and str(beat_sheet).strip():
            parts.append("【角色統一表與場景節拍（請嚴格遵循角色命名與順序）】\n%s" % str(beat_sheet).strip())
        if premise:
            parts.append("【文字情境／故事構想】\n%s" % premise)
        if scenes_block:
            parts.append("【圖片視覺線索】\n%s" % scenes_block)
        if custom:
            parts.append("【作者額外要求】\n%s" % custom)
        user_prompt = "\n\n".join(parts)

    if llm.is_local_url(prov.get("base_url")):
        user_prompt = _apply_disable_thinking(user_prompt, cfg)

    # 中文約 0.75–1.0 token/字，控制在 1.35 倍避免留過多空白預算誘發模型在結尾重複繞圈
    max_tokens = max(1200, min(6144, int(words * 1.35)))
    raw = llm.chat_complete(
        prov,
        [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": user_prompt},
        ],
        root=root,
        max_tokens=max_tokens,
    )
    return {
        "text": _postprocess(raw, lang, cfg),
        "effective_rating": eff_rating,
        "provider_id": prov.get("id"),
        "mode": mode,
    }
