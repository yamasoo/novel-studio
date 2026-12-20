# -*- coding: utf-8 -*-
"""場景沙盒統一核心資料結構（Core）＋ 可混搭題材模組（military / scifi / fantasy）。

與 novel-studio v3（studio/fmkeys.py、studio/trackjson.py）保持最大相容；
主區尚未定義的擴充欄位均記錄於 docs/sandbox-schema-extensions.md。
"""
import re
from typing import Any

GENRE_MODULES = {
    "scifi": {
        "id": "scifi",
        "label": "科幻／太空歌劇",
        "desc": "強調星際通訊延遲、躍遷航道限制、科技代差與載具能源條件。",
    },
    "fantasy": {
        "id": "fantasy",
        "label": "奇幻／異世界／西幻",
        "desc": "強調超凡體系上限與施法代價、場域屬性（禁魔／聖域／詛咒）與血脈契約。",
    },
    "xianxia": {
        "id": "xianxia",
        "label": "仙俠／玄幻／武俠",
        "desc": "強調境界壓制、靈力／內力消耗、因果業力、宗門法規與法寶丹藥代價。",
    },
    "urban": {
        "id": "urban",
        "label": "現代都市／職場",
        "desc": "強調社會規則、金錢與人脈成本、法律風險、職場權責與現實通勤／通訊。",
    },
    "mystery": {
        "id": "mystery",
        "label": "懸疑／推理／驚悚",
        "desc": "強調線索鏈因果、不在場證明、資訊不對稱與誤導成本，不可憑空讀心破案。",
    },
    "romance": {
        "id": "romance",
        "label": "戀愛／情感／輕小說",
        "desc": "強調情緒遞進、人際距離感、誤會與試探的合理動機，避免角色突兀告白或崩人設。",
    },
    "military": {
        "id": "military",
        "label": "歷史／軍事／權謀",
        "desc": "強調指揮鏈權限、後勤補給線、地形修正與政治正當性。",
    },
    "dark": {
        "id": "dark",
        "label": "暗黑／成人／官能向",
        "desc": "強調人性陰暗、權力支配、道德代價與寫實心理張力，不無故柔化角色本性與後果。",
    },
}

DEFAULT_GENRES = ["military"]

# 沙盒擴充 frontmatter 鍵（主區未定義，僅在沙盒使用並已記錄於 docs/sandbox-schema-extensions.md）
SANDBOX_CHAR_EXT_KEYS = (
    "faction_id",
    "location_id",
    "agenda",
    "bottom_line",
    "voice_anchor",
    "ext",
)
SANDBOX_FACTION_EXT_KEYS = (
    "parent_faction",
    "leader_id",
    "controlled_locations",
    "resources",
    "ext",
)

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def safe_slug(raw: Any, fallback: str = "item") -> str:
    s = re.sub(r"[^A-Za-z0-9_-]+", "-", str(raw or "").strip()).strip("-_").lower()
    if s and _ID_RE.match(s):
        return s[:64]
    return fallback


def normalize_genres(genres: Any) -> list[str]:
    if not isinstance(genres, (list, tuple)):
        return list(DEFAULT_GENRES)
    out = []
    for g in genres:
        key = str(g or "").strip().lower()
        if key in GENRE_MODULES and key not in out:
            out.append(key)
    return out or list(DEFAULT_GENRES)


def default_world_meta(world_id: str, title: str, *, genres=None, calendar="通用曆", current_time="第1年", source_book_id=""):
    return {
        "schema_version": 1,
        "id": world_id,
        "title": str(title or world_id).strip(),
        "genres": normalize_genres(genres),
        "calendar": str(calendar or "通用曆").strip(),
        "current_time": str(current_time or "第1年").strip(),
        "source_book_id": str(source_book_id or "").strip(),
    }


def default_graph():
    return {"nodes": [], "routes": []}


def default_relations_table():
    return {
        "schema_version": 3,
        "table": "relations",
        "columns": [
            {"key": "who", "label": "誰"},
            {"key": "toward", "label": "對誰"},
            {"key": "attitude", "label": "態度"},
            {"key": "note", "label": "備註"},
        ],
        "items": [],
    }


def default_timeline_table():
    return {
        "schema_version": 3,
        "table": "timeline",
        "columns": [
            {"key": "story_time", "label": "故事時間"},
            {"key": "actual_event", "label": "事件"},
            {"key": "related_characters", "label": "相關角色"},
            {"key": "source", "label": "備註"},
        ],
        "items": [],
    }


def default_knowledge():
    return {"items": []}


def default_assets():
    return {"items": []}


def default_clocks():
    return {"items": []}


def default_schedules():
    return {"items": []}


def normalize_character_data(raw: dict[str, Any], char_id: str) -> dict[str, Any]:
    return {
        "id": char_id,
        "type": "character",
        "name": str(raw.get("name") or char_id).strip(),
        "aliases": raw.get("aliases") if isinstance(raw.get("aliases"), list) else [],
        "role": str(raw.get("role") or "supporting").strip(),
        "tags": raw.get("tags") if isinstance(raw.get("tags"), list) else [],
        "status": str(raw.get("status") or "canon").strip(),
        "faction_id": str(raw.get("faction_id") or "").strip(),
        "location_id": str(raw.get("location_id") or "").strip(),
        "agenda": str(raw.get("agenda") or "").strip(),
        "bottom_line": str(raw.get("bottom_line") or "").strip(),
        "voice_anchor": str(raw.get("voice_anchor") or "").strip(),
        "ext": raw.get("ext") if isinstance(raw.get("ext"), dict) else {},
        "body": str(raw.get("body") or "").strip(),
    }


def normalize_faction_data(raw: dict[str, Any], faction_id: str) -> dict[str, Any]:
    locs = raw.get("controlled_locations")
    if not isinstance(locs, list):
        locs = []
    return {
        "id": faction_id,
        "type": "faction",
        "name": str(raw.get("name") or faction_id).strip(),
        "tags": raw.get("tags") if isinstance(raw.get("tags"), list) else [],
        "status": str(raw.get("status") or "canon").strip(),
        "parent_faction": str(raw.get("parent_faction") or "").strip(),
        "leader_id": str(raw.get("leader_id") or "").strip(),
        "controlled_locations": [str(x).strip() for x in locs if str(x).strip()],
        "resources": str(raw.get("resources") or "").strip(),
        "ext": raw.get("ext") if isinstance(raw.get("ext"), dict) else {},
        "body": str(raw.get("body") or "").strip(),
    }


def normalize_node(raw: dict[str, Any], idx: int = 0) -> dict[str, Any]:
    nid = str(raw.get("id") or "").strip() or ("loc-%02d" % (idx + 1))
    pos = raw.get("pos") if isinstance(raw.get("pos"), dict) else {}
    traits = raw.get("traits") if isinstance(raw.get("traits"), list) else []
    return {
        "id": nid,
        "name": str(raw.get("name") or nid).strip(),
        "pos": {"x": float(pos.get("x", 120 + (idx % 4) * 180)), "y": float(pos.get("y", 100 + (idx // 4) * 140))},
        "owner_faction": str(raw.get("owner_faction") or "").strip(),
        "traits": [str(t).strip() for t in traits if str(t).strip()],
        "description": str(raw.get("description") or "").strip(),
    }


def normalize_route(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "from": str(raw.get("from") or "").strip(),
        "to": str(raw.get("to") or "").strip(),
        "travel_time": str(raw.get("travel_time") or "1日").strip(),
        "comm_delay": str(raw.get("comm_delay") or "").strip(),
        "is_supply_line": bool(raw.get("is_supply_line", False)),
        "conditions": str(raw.get("conditions") or "").strip(),
    }


def normalize_clock(raw: dict[str, Any], idx: int = 0) -> dict[str, Any]:
    max_v = max(1, int(raw.get("max") or 4))
    prog = max(0, min(max_v, int(raw.get("progress") or 0)))
    return {
        "id": str(raw.get("id") or ("CLK%02d" % (idx + 1))).strip(),
        "title": str(raw.get("title") or "未命名危機").strip(),
        "progress": prog,
        "max": max_v,
        "tick_rule": str(raw.get("tick_rule") or "").strip(),
        "trigger": str(raw.get("trigger") or "").strip(),
        "scope": str(raw.get("scope") or "").strip(),
    }
