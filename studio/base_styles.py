# -*- coding: utf-8 -*-
"""基本畫風：內建在工作台的短畫風詞（Danbooru 標籤），和樣式表的畫風一起出現在「選畫風」裡。

和樣式表不同的地方：
- 每個只有 1 個標籤，不寫長描述（長描述會稀釋每個詞的力道）。
- 組裝提示詞時一律放在最前面（在品質詞、人數、角色之前）。
- 同一組只能選一個（「畫面效果」例外，可以疊加），選畫風的視窗會自動取消同組的另一個。

名稱（name）一律 base_ 開頭的英文 ID；中文只放在顯示用的 zh 與分類名稱。
括號要跳脫（\\(medium\\)），不然會被當成加權語法。
"""

import json
import os
import re

PREFIX = "base_"
PACK_PREFIX = "pack_"
TOP = "基本畫風"              # literal-ok: 顯示用的分類名稱
PACK_TOP = "畫風包"           # literal-ok: 顯示用的分類名稱
MULTI_GROUPS = ("effect",)    # 可以複選的組
_PACK_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "presets", "art_style_pack.json")

# (組 ID, 顯示名稱)
GROUPS = (
    ("anime", "動漫上色"),
    ("real", "寫實／3D"),
    ("special", "特殊形式"),
    ("line", "線條"),
    ("tone", "色調"),
    ("medium", "媒材"),
    ("frame", "畫面類型"),
    ("era", "年代"),
    ("effect", "畫面效果"),
)

# (組 ID, 名稱 ID, 標籤, 中文名, 說明)
_ITEMS = (
    ("anime", "flat_color", "flat color", "平塗", "幾乎沒有陰影漸層；力道很強"),
    ("anime", "anime_coloring", "anime coloring", "動畫賽璐璐塗", "一層亮部、一層暗部的動畫上色"),
    ("anime", "cel_shading", "cel shading", "硬邊陰影", "比賽璐璐塗更像 3D 卡通渲染"),
    ("anime", "soft_shading", "soft shading", "柔和陰影", "漸層陰影，偏輕小說彩頁"),
    ("anime", "no_lineart", "no lineart", "無線稿", "只靠色塊；搭平塗很像繪本"),
    ("anime", "painterly", "painterly", "厚塗筆觸", "筆觸明顯，會降低動漫感"),

    ("real", "realistic", "realistic", "寫實", "動漫模型只能推到半寫實；單獨用效果弱"),
    ("real", "photorealistic", "photorealistic", "照片寫實", "比寫實更往照片推；真照片請換寫實模型"),
    ("real", "3d", "3d", "3D 渲染", "動漫模型上常變成 3D 動畫或公仔感"),
    ("real", "blender", "blender \\(medium\\)", "Blender 渲染", "偏 3D 動畫"),
    ("real", "photo", "photo \\(medium\\)", "照片媒材", "Danbooru 上很少，效果有限"),

    ("special", "pixel_art", "pixel art", "像素圖", "力道很強"),
    ("special", "chibi", "chibi", "Q 版", "會改掉角色比例"),
    ("special", "low_poly", "low poly", "低多邊形", ""),
    ("special", "isometric", "isometric", "等角視角", "適合場景、地圖"),
    ("special", "sprite", "sprite", "遊戲小圖", "常搭像素圖"),
    ("special", "ukiyo_e", "ukiyo-e", "浮世繪", ""),
    ("special", "nihonga", "nihonga", "日本畫", ""),
    ("special", "art_nouveau", "art nouveau", "新藝術運動", ""),
    ("special", "ligne_claire", "ligne claire", "歐漫清線派", ""),
    ("special", "impressionism", "impressionism", "印象派", ""),
    ("special", "pop_art", "pop art", "普普風", ""),
    ("special", "abstract", "abstract", "抽象", "容易把畫面拆散"),

    ("line", "lineart", "lineart", "純線稿", "通常搭黑白"),
    ("line", "thick_outlines", "thick outlines", "粗外框線", "偏美漫、貼圖風"),
    ("line", "sketch", "sketch", "草稿感", "線條較雜"),

    ("tone", "monochrome", "monochrome", "黑白（單色）", "其他詞不要寫到具體顏色"),
    ("tone", "greyscale", "greyscale", "灰階", "其他詞不要寫到具體顏色"),
    ("tone", "limited_palette", "limited palette", "少色數", "有上色但色數少"),
    ("tone", "muted_color", "muted color", "低彩度", ""),
    ("tone", "pastel_colors", "pastel colors", "粉彩", ""),
    ("tone", "high_contrast", "high contrast", "高對比", ""),
    ("tone", "sepia", "sepia", "懷舊褐色", ""),
    ("tone", "spot_color", "spot color", "單點上色", "黑白畫面裡只有一處有顏色"),
    ("tone", "partially_colored", "partially colored", "局部上色", ""),
    ("tone", "blue_theme", "blue theme", "藍色調", ""),
    ("tone", "red_theme", "red theme", "紅色調", ""),
    ("tone", "green_theme", "green theme", "綠色調", ""),
    ("tone", "purple_theme", "purple theme", "紫色調", ""),
    ("tone", "pink_theme", "pink theme", "粉紅色調", ""),
    ("tone", "orange_theme", "orange theme", "橘色調", ""),
    ("tone", "yellow_theme", "yellow theme", "黃色調", ""),
    ("tone", "black_theme", "black theme", "黑色調", ""),

    ("medium", "watercolor", "watercolor \\(medium\\)", "水彩", ""),
    ("medium", "traditional_media", "traditional media", "手繪質感", "搭其他媒材效果較好"),
    ("medium", "faux_traditional_media", "faux traditional media", "數位仿手繪", ""),
    ("medium", "colored_pencil", "colored pencil \\(medium\\)", "色鉛筆", ""),
    ("medium", "marker", "marker \\(medium\\)", "麥克筆", ""),
    ("medium", "oil_painting", "oil painting \\(medium\\)", "油畫", ""),
    ("medium", "ink", "ink \\(medium\\)", "墨水", "搭黑白很像漫畫原稿"),

    ("frame", "anime_screenshot", "anime screenshot", "動畫截圖", "背景會變簡單"),
    ("frame", "anime_screencap", "anime screencap", "動畫截圖（舊名）", "Illustrious 訓練時的舊標籤名"),
    ("frame", "official_art", "official art", "官方繪", "陰影較完整；效果可能不明顯"),
    ("frame", "game_cg", "game cg", "遊戲 CG", ""),
    ("frame", "comic", "comic", "漫畫頁", "容易長出分格和對話框"),
    ("frame", "vector_trace", "vector trace", "向量圖感", ""),
    ("frame", "card", "card \\(medium\\)", "卡牌插圖", "可能長出卡框"),

    ("era", "2010s", "2010s \\(style\\)", "2010 年代", ""),
    ("era", "1990s", "1990s \\(style\\)", "1990 年代", ""),
    ("era", "1980s", "1980s \\(style\\)", "1980 年代", "越早期效果越弱"),

    ("effect", "film_grain", "film grain", "底片顆粒", "可以疊加在任何畫風上"),
    ("effect", "chromatic_aberration", "chromatic aberration", "色差", "鏡頭感"),
    ("effect", "depth_of_field", "depth of field", "景深", "有拍照的感覺"),
    ("effect", "blurry_background", "blurry background", "背景模糊", ""),
)

_GROUP_NAME = dict(GROUPS)


def _load_pack():
    """載入離線畫風包（presets/art_style_pack.json），同時支援 MOSS 自然語言與 Anima 短標籤。"""
    if not os.path.isfile(_PACK_FILE):
        return []
    try:
        with open(_PACK_FILE, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return []
    gmap = {g["id"]: g.get("zh") or g["id"] for g in (raw.get("groups") or []) if isinstance(g, dict) and g.get("id")}
    out = []
    for it in raw.get("styles") or []:
        if not isinstance(it, dict) or not it.get("id"):
            continue
        sid = str(it["id"])
        grp = str(it.get("group") or "")
        opening = str(it.get("opening") or "").strip()
        rendering = str(it.get("rendering") or "").strip()
        anima_tags = str(it.get("anima_tags") or "").strip()
        drop_tags = [str(x).strip().lower() for x in (it.get("drop_tags") or []) if str(x).strip()]
        natural = ", ".join(x for x in (opening, rendering) if x)
        out.append({
            "name": sid,
            "prompt": anima_tags,
            "natural": natural,
            "opening": opening,
            "rendering": rendering,
            "drop_tags": drop_tags,
            "negative": "",
            "categories": ["%s > %s" % (PACK_TOP, gmap.get(grp, grp or "其他"))],
            "zh": str(it.get("zh") or sid),
            "en": opening,
            "base": False,
            "pack": True,
            "group": grp,
            "multi": True,
            "note": "MOSS 用自然語言（置頂＋筆觸），Anima 用短標籤（自動濾衝突詞）",
        })
    return out


_PACK_LIST = _load_pack()
_PACK_BY_NAME = {s["name"]: s for s in _PACK_LIST}


def pack_styles():
    return list(_PACK_LIST)


def styles():
    """和 illust.load_sheet() 同樣的格式，包含基本畫風與離線畫風包。"""
    out = []
    for group, key, tag, zh, note in _ITEMS:
        out.append({"name": PREFIX + key, "prompt": tag, "natural": "", "negative": "",
                    "categories": ["%s > %s" % (TOP, _GROUP_NAME[group])],
                    "zh": zh, "en": tag.replace("\\", ""), "base": True, "pack": False, "group": group,
                    "multi": group in MULTI_GROUPS, "note": note})
    out.extend(_PACK_LIST)
    return out


_BY_NAME = {s["name"]: s for s in styles() if s.get("base")}


def is_base(name):
    return str(name or "") in _BY_NAME


def is_pack(name):
    return str(name or "") in _PACK_BY_NAME


def split(names):
    """把選到的畫風拆成（基本畫風, 其餘畫風）；所有分類皆允許多選疊加（僅去除重複名稱）。"""
    base, rest = [], []
    for n in names or []:
        if n in _BY_NAME:
            if n not in base:
                base.append(n)
        else:
            rest.append(n)
    return base, rest


def split_all(names):
    """拆成（基本畫風, 離線畫風包, 樣式表畫風），各自去重。"""
    base, pack, rest = [], [], []
    for n in names or []:
        if n in _BY_NAME:
            if n not in base:
                base.append(n)
        elif n in _PACK_BY_NAME:
            if n not in pack:
                pack.append(n)
        else:
            if n not in rest:
                rest.append(n)
    return base, pack, rest


def pack_moss_parts(names):
    """離線畫風包 → (openings, renderings, drop_tags) 給 MOSS 自然語言模式用。"""
    openings, renderings, drops = [], [], set()
    for n in names or []:
        st = _PACK_BY_NAME.get(n)
        if not st:
            continue
        if st["opening"] and st["opening"] not in openings:
            openings.append(st["opening"])
        if st["rendering"] and st["rendering"] not in renderings:
            renderings.append(st["rendering"])
        drops.update(st["drop_tags"])
    return ", ".join(openings), ", ".join(renderings), drops


def pack_anima_tags(names):
    """離線畫風包 → (anima_tags 字串, drop_tags 集合) 給 Anima / Danbooru 模式用。"""
    tags_out, seen, drops = [], set(), set()
    for n in names or []:
        st = _PACK_BY_NAME.get(n)
        if not st:
            continue
        for t in (x.strip() for x in st["prompt"].split(",") if x.strip()):
            low = t.replace("\\", "").lower()
            if low not in seen:
                seen.add(low)
                tags_out.append(t)
        drops.update(st["drop_tags"])
    return ", ".join(tags_out), drops


def drop_conflicts_text(text, drop_tags):
    """從逗號分隔的提示詞段落中移除與畫風包衝突的標籤（保留原句結構）。"""
    if not text or not drop_tags:
        return text
    drops = {d.replace("\\", "").strip().lower() for d in drop_tags if d}
    out_lines = []
    for line in str(text).splitlines():
        parts = [p.strip() for p in line.split(",")]
        kept = []
        for p in parts:
            norm = p.replace("\\", "").strip(" .").lower()
            if norm and norm in drops:
                continue
            if p:
                kept.append(p)
        rebuilt = ", ".join(kept)
        rebuilt = re.sub(r"\s*,\s*(,\s*)+", ", ", rebuilt).strip(" ,")
        if rebuilt:
            out_lines.append(rebuilt)
    return "\n".join(out_lines)


def tags(names):
    """基本畫風名稱 → 標籤字串（依組的順序排：上色、寫實、特殊、線條、色調、媒材、類型、年代、效果）。"""
    order = {g: i for i, (g, _) in enumerate(GROUPS)}
    picked = sorted((_BY_NAME[n] for n in names if n in _BY_NAME), key=lambda s: order[s["group"]])
    return ", ".join(s["prompt"] for s in picked)
