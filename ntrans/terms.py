"""高頻專有名詞統計與 AI 抽詞（類 Novelia 譯名表／KeywordGacha）。

支援兩種模式：
  1. 本地零 Token 統計（extract_local_terms）：
     - 日文：高頻片假名詞、稱謂／組織後綴詞、書名號／雙引號專名。
     - 英文：非句首高頻大寫專有名詞片語。
     - 中文：書名號／引號專名 ＋ 高頻 2–4 字重複詞初篩。
  2. AI 輔助抽詞（extract_ai_terms）：
     - 掃描前 N 章，請模型抽出角色名、地名、勢力與專有名詞並建議目標語言譯名，
       同時統計該詞在全書的實際出現次數。
"""
import re
from collections import Counter

from . import glossary, llama_mgr, llm, translator, workspace

_JA_KATAKANA_RE = re.compile(r"[\u30a1-\u30f6\u30fc・]{2,18}")
_JA_HONORIFIC_RE = re.compile(
    r"([\u4e00-\u9fff\u3040-\u309f\u30a1-\u30f6]{2,7})(?:さん|くん|ちゃん|様|殿|先生|先輩|姫|王|騎士団|帝国|王国|学院)"
)
_BRACKET_RE = re.compile(r"[『《]([^』》\n]{2,20})[』》]")
_EN_PROPER_RE = re.compile(r"(?<=[a-z,;:\-\u2014]\s)([A-Z][a-z]{1,18}(?:\s+[A-Z][a-z]{1,18}){0,3})")
_ZH_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]{2,12}")

_JA_STOP = {
    "ページ", "コメント", "シリーズ", "システム", "エネルギー", "ステータス", "スキル", "レベル",
    "アイテム", "パーティ", "パーティー", "ギルド", "モンスター", "ダンジョン", "マジック",
    "テーブル", "ドア", "ベッド", "シャツ", "ドレス", "ブーツ", "コート", "ナイフ", "ガラス",
    "カップ", "ワイン", "コーヒー", "ミルク", "パン", "スープ", "ホテル", "スマホ", "パソコン",
    "テレビ", "カメラ", "メール", "データ", "サイズ", "タイプ", "クラス", "ランク", "ポイント",
    "バランス", "タイミング", "イメージ", "パターン", "リズム", "チャンス", "ピンチ", "ショック",
    "ダメージ", "ガード", "アタック", "スピード", "パワー", "チェック", "スタート", "ストップ",
    "クリア", "リスト", "メンバー", "リーダー", "マスター", "ボス", "キャラ", "キャラクター",
    "プロローグ", "エピローグ", "タイトル", "シーン", "カット", "テスト", "メニュー", "マップ",
}

_EN_STOP = {
    "The", "This", "That", "These", "Those", "Then", "There", "Their", "They", "Them",
    "When", "What", "Where", "Which", "While", "Who", "Whom", "Whose", "Why", "How",
    "He", "She", "It", "His", "Her", "Its", "You", "Your", "We", "Our", "My", "Me",
    "But", "And", "For", "Nor", "Or", "Yet", "So", "With", "From", "Into", "Onto",
    "After", "Before", "During", "Until", "Since", "Although", "Though", "Because",
    "However", "Therefore", "Meanwhile", "Suddenly", "Finally", "Perhaps", "Maybe",
    "Yes", "No", "Well", "Now", "Just", "Still", "Even", "Only", "Also", "Very",
    "Chapter", "Part", "Volume", "Book", "Prologue", "Epilogue", "Section",
    "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday",
    "January", "February", "March", "April", "May", "June", "July", "August",
    "September", "October", "November", "December",
}

_ZH_STOP_CHARS = set("的一是在不了有和人這中大為上個國我以要他時來用們生到作地於出就分對成會可主發年動同工也能下過子說產種面而方後多定行學法所民得經十三之進著等部度家電力裡如水化高自二理起小物現實加量都兩體制機當使點從業本去把性好應開它合還因由其些然前外天政四日那社義事平形相全表間樣與關各重新線內數正心反你明看原又麼利比或但質氣第向道命此變條只沒結解問意建月公無系軍很情者最立代想已通並提直題黨程展五果料象員革位入常文總次品式活設及管特件長求老頭基資邊流路級少圖山統接知較將組見計別她手角期根論運農指幾九區強放決西被幹做必戰先回則任取據處隊南給色光門即保治北造百規熱領七海口東導器壓志世金增爭濟階油思術極交受聯什認六共權收證改清己美再採轉更單風切打白教速花帶安場身車例真務具萬每目至達走積示議聲報鬥完類八離華名確才科張信馬節話米整空元況今集溫傳土許步群廣石記需段研界拉林律叫且究觀越織裝影算低持音眾書布復容兒須際商非驗連斷深難近礦千週委素技備半辦青省列習響約支般史感勞便團往酸歷市克何除消構府稱太準精值號率族維劃選標寫存候毛親快效斯院查江型眼王按格養易置派層片始卻專狀育廠京識適屬圓包火住調滿縣局照參紅細引聽該鐵價嚴")
_ZH_COMMON_2 = {
    "這個", "那個", "什麼", "怎麼", "沒有", "不是", "可以", "已經", "一個", "自己", "我們", "他們",
    "她們", "你們", "因為", "所以", "但是", "如果", "雖然", "只是", "還是", "就是", "時候", "現在",
    "這樣", "那樣", "一下", "一點", "一起", "一直", "開始", "知道", "覺得", "看到", "聽到", "想到",
    "出來", "進去", "過去", "過來", "起來", "下去", "地方", "東西", "問題", "事情", "聲音", "眼神",
}


def _collect_book_texts(library_root, book_id):
    meta = workspace.load_book(library_root, book_id)
    texts = []
    for item in meta.get("chapters") or []:
        ch = workspace.load_chapter(library_root, book_id, item["id"])
        if ch.get("title"):
            texts.append(str(ch["title"]))
        for p in ch.get("paragraphs") or []:
            if p.get("src"):
                texts.append(str(p["src"]))
    return meta, "\n".join(texts)


def extract_local_terms(library_root, book_id, *, min_count=2, limit=120):
    """本地零 Token 高頻專有名詞統計（支援日／英／中）。"""
    meta, full_text = _collect_book_texts(library_root, book_id)
    bdir = workspace.safe_book_dir(library_root, book_id)
    existing_map = {e["src"]: e for e in glossary.load(bdir)}
    src_lang = meta.get("source_lang") or "ja"

    counts = Counter()
    kinds = {}

    def _add(term, kind):
        t = str(term or "").lstrip(" ・ー\t\r\n").rstrip(" ・\t\r\n")
        if len(t) < 2 or len(t) > 32:
            return
        counts[t] += 1
        kinds.setdefault(t, kind)

    # 1. 通用括弧專名（『…』、《…》）
    for m in _BRACKET_RE.finditer(full_text):
        _add(m.group(1), "括弧專名")

    if src_lang == "ja":
        for m in _JA_KATAKANA_RE.finditer(full_text):
            w = m.group(0).lstrip("・ー").rstrip("・")
            if len(w) >= 2 and w not in _JA_STOP:
                _add(w, "片假名")
        for m in _JA_HONORIFIC_RE.finditer(full_text):
            w = m.group(1).strip()
            if len(w) >= 2 and w not in _JA_STOP:
                _add(w, "稱謂/組織")
    elif src_lang == "en":
        for m in _EN_PROPER_RE.finditer(full_text):
            w = m.group(1).strip()
            if w in _EN_STOP:
                continue
            words = w.split()
            if len(words) == 1 and words[0] in _EN_STOP:
                continue
            _add(w, "英文專名")
    else:
        # 中文：除書名號專名外，以 2–3 字高頻詞初篩（過濾高頻虛詞）
        c2 = Counter()
        for run in _ZH_CJK_RUN_RE.findall(full_text):
            n = len(run)
            for size in (2, 3):
                for i in range(0, n - size + 1):
                    gram = run[i : i + size]
                    if gram in _ZH_COMMON_2:
                        continue
                    if all(ch in _ZH_STOP_CHARS for ch in gram):
                        continue
                    c2[gram] += 1
        for gram, cnt in c2.most_common(limit * 2):
            if cnt >= max(3, int(min_count)):
                counts[gram] += cnt
                kinds.setdefault(gram, "高頻詞")

    rows = []
    min_c = max(1, int(min_count or 2))
    for term, cnt in counts.most_common(int(limit or 120) * 2):
        if cnt < min_c:
            continue
        ex = existing_map.get(term)
        rows.append({
            "src": term,
            "count": cnt,
            "kind": kinds.get(term, "專名"),
            "existing_dst": ex["dst"] if ex else "",
            "existing_note": ex.get("note", "") if ex else "",
        })
        if len(rows) >= int(limit or 120):
            break

    return {
        "source_lang": src_lang,
        "direction": meta.get("direction") or "ja->zh-TW",
        "terms": rows,
    }


def extract_ai_terms(
    library_root,
    book_id,
    cfg,
    *,
    max_chapters=5,
    provider_id=None,
    root=None,
    models_dir=None,
    on_progress=None,
    cancel_check=None,
    chat_fn=None,
):
    """請 AI 掃描前 N 章抽取角色名、地名、勢力與專有名詞並建議譯名，再統計全書出現次數。"""
    meta, full_text = _collect_book_texts(library_root, book_id)
    bdir = workspace.safe_book_dir(library_root, book_id)
    existing_map = {e["src"]: e for e in glossary.load(bdir)}

    direction = meta.get("direction") or "ja->zh-TW"
    src_lang, tgt_lang, _ = workspace.VALID_DIRECTIONS[direction]
    tgt_label = translator._LANG_NAMES.get(tgt_lang, tgt_lang)

    prov = llm.find_provider(cfg, provider_id=provider_id, direction=direction)
    if chat_fn is None:
        llama_mgr.ensure_started_for_url(
            cfg,
            prov.get("base_url") or "",
            models_dir=models_dir,
            model_path_override=prov.get("_model_path"),
        )
    call = chat_fn or llm.chat_complete

    chapters = (meta.get("chapters") or [])[: max(1, int(max_chapters or 5))]
    total = len(chapters)
    extracted = {}

    sys_prompt = (
        "你是一位專業小說編輯，負責從小說文本中抽取需要統一譯名的專有名詞"
        "（人物姓名、稱號、地名、勢力組織、特殊道具／招式），並提供自然一致的%s譯名。\n"
        "嚴格輸出格式：每行一條，使用「原文->譯名 #分類」（例如：リナ->莉娜 #人名）。\n"
        "不要輸出常見普通名詞，不要加序號或額外說明。" % tgt_label
    )

    for idx, item in enumerate(chapters, start=1):
        if cancel_check and cancel_check():
            raise InterruptedError("使用者已停止 AI 抽詞")
        ch = workspace.load_chapter(library_root, book_id, item["id"])
        sample = "\n".join(p["src"] for p in (ch.get("paragraphs") or []))[:4500]
        if not sample.strip():
            continue
        if on_progress:
            on_progress(idx - 1, total, "AI 掃描抽詞：%s（%d/%d）" % (ch.get("title") or item["id"], idx, total))
        raw = call(
            prov,
            [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": "請從以下章節抽取專有名詞與建議譯名：\n\n" + sample},
            ],
            root=root,
            temperature=0.15,
            max_tokens=1500,
            retries=1,
        )
        for entry in glossary.parse(raw):
            src = entry["src"]
            if src not in extracted:
                extracted[src] = entry
        if on_progress:
            on_progress(idx, total, "已掃描：%s（%d/%d）" % (ch.get("title") or item["id"], idx, total))

    rows = []
    for src, entry in extracted.items():
        cnt = full_text.count(src)
        ex = existing_map.get(src)
        rows.append({
            "src": src,
            "dst": ex["dst"] if ex else entry["dst"],
            "note": (ex.get("note") if ex else entry.get("note")) or "AI 建議",
            "count": cnt,
            "kind": entry.get("note") or "AI 抽取",
            "existing_dst": ex["dst"] if ex else "",
        })
    rows.sort(key=lambda r: (-r["count"], r["src"]))
    return {"direction": direction, "scanned_chapters": total, "terms": rows}


def translate_term_list(
    library_root,
    book_id,
    term_list,
    cfg,
    *,
    provider_id=None,
    root=None,
    models_dir=None,
    chat_fn=None,
):
    """將高頻名詞清單整批交給 AI 產生建議譯名，回傳 {src: dst} 對照表。"""
    clean_terms = []
    seen = set()
    for t in term_list or []:
        s = str(t or "").strip()
        if s and s not in seen:
            seen.add(s)
            clean_terms.append(s)
    if not clean_terms:
        return {"translations": {}}

    meta = workspace.load_book(library_root, book_id)
    direction = meta.get("direction") or "ja->zh-TW"
    src_lang, tgt_lang, _ = workspace.VALID_DIRECTIONS[direction]
    tgt_label = translator._LANG_NAMES.get(tgt_lang, tgt_lang)
    t_cfg = cfg.get("translation") or {}
    opencc_tw = bool(t_cfg.get("opencc_tw", True))

    prov = llm.find_provider(cfg, provider_id=provider_id, direction=direction)
    if chat_fn is None:
        llama_mgr.ensure_started_for_url(
            cfg,
            prov.get("base_url") or "",
            models_dir=models_dir,
            model_path_override=prov.get("_model_path"),
        )
    call = chat_fn or llm.chat_complete
    sakura = translator._use_sakura_prompt(prov, direction, cfg)

    translations = {}
    batch_size = 35
    for start in range(0, len(clean_terms), batch_size):
        batch = clean_terms[start : start + batch_size]
        if sakura:
            msgs = [
                {
                    "role": "system",
                    "content": "你是一个轻小说翻译模型，请将以下日文专有名词逐行翻译成中文，每行只输出对应的中文译名，保持行数完全一致。",
                },
                {"role": "user", "content": "将下面的日文文本翻译成中文：\n" + "\n".join(batch)},
            ]
            raw = call(prov, msgs, root=root, temperature=0.1, max_tokens=1500, retries=1)
            lines = [ln.strip() for ln in raw.replace("\r\n", "\n").splitlines() if ln.strip()]
            if len(lines) == len(batch):
                for s, d in zip(batch, lines):
                    translations[s] = translator._postprocess(d, direction, opencc_tw=opencc_tw)
                continue
        # 通用 LLM（或 Sakura 行數不符時改用原文->譯名格式）
        sys_prompt = (
            "你是專業小說譯者。請將以下專有名詞（人名、地名、勢力、術語）翻譯為自然一致的%s譯名。\n"
            "嚴格規則：每行一條，格式為「原文->譯名」，不要加序號或任何解釋。" % tgt_label
        )
        raw = call(
            prov,
            [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": "\n".join(batch)},
            ],
            root=root,
            temperature=0.1,
            max_tokens=1800,
            retries=1,
        )
        parsed = glossary.parse(raw)
        for e in parsed:
            translations[e["src"]] = translator._postprocess(e["dst"], direction, opencc_tw=opencc_tw)
        # 若模型只輸出對應行數而未帶 ->，也可依序對齊
        if not parsed:
            lines = [ln.strip() for ln in raw.replace("\r\n", "\n").splitlines() if ln.strip()]
            if len(lines) == len(batch):
                for s, d in zip(batch, lines):
                    translations[s] = translator._postprocess(d, direction, opencc_tw=opencc_tw)

    return {"direction": direction, "translations": translations}
