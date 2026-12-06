"""作品術語表：人名、地名、專有名詞的固定譯法，存成 library/<book_id>/glossary.tsv。

支援格式：
  1. TSV：原文<TAB>譯文<TAB>備註
  2. Sakura 格式：原文->譯文 #備註
  3. novel-studio bible/glossary.md Markdown 表格自動匯入

翻譯每批段落時只送出該批原文實際出現的詞條（長詞優先），避免無關詞條干擾模型。
"""
import json
import re
from pathlib import Path

from . import llm, workspace

FILENAME = "glossary.tsv"
MAX_ENTRIES = 3000


def parse(text):
    entries = {}
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "\t" in raw:
            parts = [p.strip() for p in raw.split("\t")]
            src = parts[0]
            dst = parts[1] if len(parts) > 1 else ""
            note = parts[2] if len(parts) > 2 else ""
        elif "->" in line:
            src, _, rest = line.partition("->")
            dst, _, note = rest.partition("#")
            src, dst, note = src.strip(), dst.strip(), note.strip()
        else:
            continue
        if not src or not dst:
            continue
        entries[src] = {"src": src[:120], "dst": dst[:120], "note": note[:200]}
        if len(entries) >= MAX_ENTRIES:
            break
    return list(entries.values())


CATEGORY_WORDS = {
    "機構", "地點", "勢力", "人物", "名詞", "角色", "組織", "世界觀", "物品",
    "技能", "稱號", "事件", "艦船", "科技", "專有名詞", "概念", "其他",
    "Location", "Faction", "Character", "Term", "Person", "Organization", "Place",
}


def parse_novel_studio_glossary(md_text):
    """從 novel-studio 的 bible/glossary.md 表格提取術語（僅當表格明確有譯名欄時才帶入譯文，避免把「類別」誤當譯名）。"""
    out = []
    col2_is_category = False
    for raw in str(md_text or "").splitlines():
        line = raw.strip()
        if not line.startswith("|") or not line.endswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 2:
            continue
        if all(re.fullmatch(r":?-+:?", c) for c in cells if c):
            continue
        first = cells[0]
        if first in ("名詞", "術語", "原文", "名稱", "詞條", "Term", "Name", "用語"):
            c2 = cells[1] if len(cells) >= 2 else ""
            if any(k in c2 for k in ("類別", "分類", "類型", "屬性", "說明", "Kind", "Category", "Type", "Description")):
                col2_is_category = True
            continue
        if col2_is_category:
            continue
        src = first
        dst = cells[1] if len(cells) >= 2 else ""
        note = " / ".join(c for c in cells[2:] if c)
        if src and dst and dst != "-" and dst not in CATEGORY_WORDS:
            out.append({"src": src[:120], "dst": dst[:120], "note": note[:200]})
    return out


def to_tsv(entries):
    lines = ["# 原文\t譯文\t備註"]
    for e in entries or []:
        cols = [e.get("src", ""), e.get("dst", ""), e.get("note", "")]
        lines.append("\t".join(str(c).replace("\t", " ").replace("\n", " ") for c in cols).rstrip("\t"))
    return "\n".join(lines) + "\n"


def path_for(book_dir):
    return Path(book_dir) / FILENAME


def load(book_dir):
    p = path_for(book_dir)
    if not p.is_file():
        return []
    return parse(p.read_text(encoding="utf-8"))


def save(book_dir, entries):
    workspace.write_atomic(path_for(book_dir), to_tsv(entries))
    return entries


def match(entries, texts):
    """回傳原文有出現在 texts 中的詞條（長詞優先，避免短詞吃掉長詞）。"""
    joined = "\n".join(str(t or "") for t in (texts or []))
    if not joined.strip():
        return []
    hits = [e for e in entries or [] if e.get("src") and e["src"] in joined]
    return sorted(hits, key=lambda e: -len(e["src"]))


def sakura_lines(entries):
    out = []
    for e in entries or []:
        line = "%s->%s" % (e["src"], e["dst"])
        if e.get("note"):
            line += " #%s" % e["note"]
        out.append(line)
    return "\n".join(out)


def prompt_lines(entries):
    out = []
    for e in entries or []:
        line = "%s → %s" % (e["src"], e["dst"])
        if e.get("note"):
            line += "（%s）" % e["note"]
        out.append(line)
    return "\n".join(out)


def parse_json(raw_text, *, opencc_mode=None):
    """解析 JSON 術語表：同時相容 Novelia 扁平格式 {"原文": "譯名"} 與本專案多語完整格式。"""
    try:
        data = json.loads(str(raw_text or ""))
    except json.JSONDecodeError as err:
        raise ValueError("JSON 術語表格式錯誤：%s" % err)

    if not isinstance(data, dict):
        raise ValueError("JSON 術語表最外層必須是物件（{...}）")

    raw_items = []
    if isinstance(data.get("entries"), list):
        # 本專案多語擴充格式
        for item in data["entries"]:
            if not isinstance(item, dict):
                continue
            raw_items.append((item.get("src", ""), item.get("dst", ""), item.get("note", "")))
    elif isinstance(data.get("map"), dict) and data.get("format"):
        for k, v in data["map"].items():
            raw_items.append((k, v, ""))
    else:
        # Novelia 扁平格式 {"原文": "譯名"}
        for k, v in data.items():
            if isinstance(v, str):
                raw_items.append((k, v, ""))

    entries = {}
    for src_raw, dst_raw, note_raw in raw_items:
        src = str(src_raw or "").strip()
        dst = str(dst_raw or "").strip()
        note = str(note_raw or "").strip()
        if not src or not dst:
            continue
        if opencc_mode:
            dst = llm.convert_chinese(dst, opencc_mode)
        entries[src] = {"src": src[:120], "dst": dst[:120], "note": note[:200]}
        if len(entries) >= MAX_ENTRIES:
            break
    return list(entries.values())


def to_novelia_json(entries):
    """匯出 100% 相容 Novelia 的扁平 {"原文": "譯名"} JSON。"""
    mapping = {}
    for e in entries or []:
        src = str(e.get("src") or "").strip()
        dst = str(e.get("dst") or "").strip()
        if src and dst:
            mapping[src] = dst
    return json.dumps(mapping, ensure_ascii=False, indent=2) + "\n"


def to_multilang_json(entries, *, direction="", source_lang="", target_lang="", title=""):
    """匯出本專案多語完整 JSON（保留語向、語言代碼、備註，同時內附扁平 map）。"""
    clean = []
    mapping = {}
    for e in entries or []:
        src = str(e.get("src") or "").strip()
        dst = str(e.get("dst") or "").strip()
        note = str(e.get("note") or "").strip()
        if not src or not dst:
            continue
        clean.append({"src": src, "dst": dst, "note": note})
        mapping[src] = dst
    payload = {
        "format": "ntrans-glossary-v1",
        "title": str(title or ""),
        "direction": str(direction or ""),
        "source_lang": str(source_lang or ""),
        "target_lang": str(target_lang or ""),
        "entries": clean,
        "map": mapping,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
