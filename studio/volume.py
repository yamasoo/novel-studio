# -*- coding: utf-8 -*-
"""卷綱的唯一解析入口：找某章屬於哪一卷、哪幾章沒有卷綱、下一個卷號。

為什麼要集中：續寫合約與漂移工具原本各有一套（一個找不到退回第一卷、一個退回最後一卷），
兩邊都會靜默拿到錯的卷。這裡只認**正式卷綱**（`outline/volumes/` 裡的 `.md`：`vol-01.md`，「幕」是 `act-01.md`；
作者自己取名的檔也算，卷號看檔名或卷名裡的「第N卷」）。
草稿放在 `outline/drafts/`（`vol-01.md`、修訂 `vol-01.revision.md`、卷綱更新 `volume-update_ch-…`），
不會被當成正式卷綱（見 `docs/卷先行.md`）。
"""
import difflib
import os
import re

from . import project, textguard
from . import fmkeys, layout, sections
from . import lang as lang_mod

DIRS = (layout.VOLUMES_SUBDIR,)
DRAFT_DIR = layout.VOLUME_DRAFTS      # 草稿放獨立資料夾：正式卷綱只認 DIRS 底下的檔
_STEM = re.compile(r"^(vol|act)-0*(\d+)(?=[.\-_]|$)", re.I)


def _kind(f):
    """卷 或 幕：act-01.md、或舊式檔名裡有「幕」。"""
    m = _STEM.match(f)
    if m:
        return "幕" if m.group(1).lower() == "act" else "卷"
    return "幕" if "幕" in f else "卷"
CN_NUM = {"零": 0, "〇": 0, "一": 1, "二": 2, "兩": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _cn_int(s):
    """把『一』『十二』『二十』『二十一』『兩』這類卷號轉成整數；認不出就回 None。"""
    s = (s or "").strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    if "十" in s:
        head, _, tail = s.partition("十")
        if "十" in tail:
            return None
        tens = CN_NUM.get(head) if head else 1
        ones = CN_NUM.get(tail) if tail else 0
        if tens is None or ones is None:
            return None
        return tens * 10 + ones
    if len(s) == 1:
        v = CN_NUM.get(s)
        return v if v else None
    return None


def no_of(raw, default=None):
    """表單或參數給的卷號（「3」「三」「第三卷」「vol-03」）→ 整數；認不出回 default。"""
    raw = str(raw if raw is not None else "").strip()
    if raw.isdigit():
        return int(raw)
    return _num_from_name(raw) or _cn_int(raw) or default


def cn_no(n):
    """卷號轉中文寫法：1→一、10→十、11→十一、20→二十；0 或 100 以上退回數字。"""
    digits = "〇一二三四五六七八九"
    try:
        n = int(n)
    except (TypeError, ValueError):
        return str(n)
    if n <= 0 or n >= 100:
        return str(n)
    if n < 10:
        return digits[n]
    tens, ones = divmod(n, 10)
    return ("" if tens == 1 else digits[tens]) + "十" + (digits[ones] if ones else "")


def _num_from_name(name):
    m = _STEM.match(name)
    if m:
        return int(m.group(2))
    m = re.search(r"第([〇零一二兩三四五六七八九十百\d]+)[卷幕]", name)
    if not m:
        return None
    raw = m.group(1)
    if raw.isdigit():
        return int(raw)
    if "百" in raw:      # 百位以上的寫法很少見，只支援「一百」「一百二十」這種
        head, _, tail = raw.partition("百")
        base = (_cn_int(head) or 1) * 100
        return base + (_cn_int(tail) or 0) if tail else base
    return _cn_int(raw)


def list_volumes(book_dir):
    """正式卷綱清單（依章節範圍起點排序）。每筆：rel/name/status/lo/hi/no。"""
    out = []
    for sub in DIRS:
        d = os.path.join(book_dir, *sub.split("/"))
        if not os.path.isdir(d):
            continue
        for f in sorted(os.listdir(d)):
            if not f.endswith(".md"):
                continue
            rel = "%s/%s" % (sub, f)
            try:
                fm = project.split_frontmatter(project.read_text(os.path.join(d, f)))[0] or {}
            except OSError:
                continue
            nums = [int(x) for x in re.findall(r"\d+", str(fm.get("chapter_range") or ""))]
            lo, hi = (nums[0], nums[-1]) if len(nums) >= 2 else (None, None)
            out.append({"rel": rel, "name": str(fm.get("title") or f), "status": str(fmkeys.disp("status", fm.get("status")) or ""),
                        "lo": lo, "hi": hi, "no": _num_from_name(f),
                        "kind": _kind(f)})
    # 同一章同時被「卷」和「幕」覆蓋時，卷優先（卷末承諾要的是卷，不是幕）
    out.sort(key=lambda v: (v["kind"] != "卷", v["lo"] if v["lo"] is not None else 10 ** 9, v["rel"]))
    return out


def find(book_dir, chapter):
    """這一章屬於哪一份正式卷綱；不在任何範圍就回 None（不再退回任何一卷）。"""
    for v in list_volumes(book_dir):
        if v["lo"] is not None and v["hi"] is not None and v["lo"] <= int(chapter) <= v["hi"]:
            return v
    return None


def cover(book_dir, start, end):
    """[start, end] 裡哪些章沒有正式卷綱。回傳章號清單（空＝都有卷綱）。"""
    out = []
    for no in range(int(start), int(end) + 1):
        if find(book_dir, no) is None:
            out.append(no)
    return out


def has_volumes(book_dir):
    return bool(list_volumes(book_dir))


def next_no(book_dir):
    """下一個卷號：檔名／卷名裡最大的卷號 + 1；都沒有就 1（只數「卷」，不數「幕」）。"""
    nums = [v["no"] for v in list_volumes(book_dir) if v["no"] and v["kind"] == "卷"]
    return (max(nums) + 1) if nums else 1


def next_start(book_dir):
    """下一卷建議從第幾章開始：現有正式卷綱的最大結束章 + 1（只數「卷」，不數「幕」）。"""
    his = [v["hi"] for v in list_volumes(book_dir) if v["hi"] and v["kind"] == "卷"]
    return (max(his) + 1) if his else 1


def draft_rel(no):
    return layout.volume_file(int(no), base=DRAFT_DIR)


def drafts(book_dir):
    """`outline/drafts/` 裡的**新卷**卷綱草稿（卷綱更新草稿不算）。每筆：rel/name/status/lo/hi/no。"""
    d = os.path.join(book_dir, *DRAFT_DIR.split("/"))
    out = []
    if not os.path.isdir(d):
        return out
    for f in sorted(os.listdir(d)):
        if not (f.endswith(".md") and _STEM.match(f) and not f.endswith(layout.VOLUME_REVISION_SUFFIX)):
            continue
        try:
            fm = project.split_frontmatter(project.read_text(os.path.join(d, f)))[0] or {}
        except OSError:
            continue
        nums = [int(x) for x in re.findall(r"\d+", str(fm.get("chapter_range") or ""))]
        lo, hi = (nums[0], nums[-1]) if len(nums) >= 2 else (None, None)
        out.append({"rel": "%s/%s" % (DRAFT_DIR, f), "name": str(fm.get("title") or f),
                    "status": str(fmkeys.disp("status", fm.get("status")) or ""), "lo": lo, "hi": hi, "no": _num_from_name(f)})
    out.sort(key=lambda v: (v["lo"] if v["lo"] is not None else 10 ** 9, v["rel"]))
    return out


def plan_drafts(book_dir):
    """`outline/drafts/` 裡的卷綱**更新**草稿（卷末體檢產生，不是新卷）。每筆：rel/name/lo/hi。"""
    d = os.path.join(book_dir, *DRAFT_DIR.split("/"))
    out = []
    if not os.path.isdir(d):
        return out
    for f in sorted(os.listdir(d)):
        if not (f.endswith(".md") and f.startswith(layout.VOLUME_UPDATE_PREFIX)):
            continue
        nums = [int(x) for x in re.findall(r"\d+", f)]
        lo, hi = (nums[0], nums[1]) if len(nums) >= 2 else (None, None)
        out.append({"rel": "%s/%s" % (DRAFT_DIR, f), "name": os.path.splitext(f)[0], "lo": lo, "hi": hi})
    return out


def _heading_volume(line):
    """讀 `### 第N卷：…` 這種標題的卷號；讀不到回 None。"""
    s = (line or "").strip()
    m = re.match(r"^###\s*第\s*([0-9〇零一二兩三四五六七八九十百]+)\s*[卷巻]", s) or \
        re.match(r"^###\s*Volume\s+([0-9]+)\b", s, re.I)
    return _cn_int(m.group(1)) if m else None


# 全書大綱「分卷」裡由工作台補上的一節（依書的語言）
OUTLINE_VOL_HEAD = {"zh-TW": "第 %d 卷：%s", "en": "Volume %d: %s", "ja": "第 %d 巻：%s"}
OUTLINE_SPAN = {"zh-TW": "篇幅：第 %d 章～第 %d 章", "en": "Length: chapters %d–%d", "ja": "分量：第 %d 章～第 %d 章"}
OUTLINE_VOL_LINK = {"zh-TW": "卷綱：`%s`（已確認）", "en": "Volume outline: `%s` (approved)", "ja": "巻プロット：`%s`（確定）"}


def _is_span(line):
    return bool(re.match(r"^-\s*(?:篇幅|分量|Length)\s*[：:]", (line or "").strip(), re.I))


def contract_bullets(text):
    """從卷綱抓「卷契約」那一段的項目（- 本卷賣點：…），用來帶進全書大綱。"""
    m = re.search(r"^##\s*" + sections.head_rx("volume-outline", "contract") + r"\s*$(.*?)(?=^##\s|\Z)", text or "", re.S | re.M | re.I)
    if not m:
        return []
    out = []
    for line in m.group(1).splitlines():
        s = line.strip()
        if s.startswith("- ") and re.search(r"[：:]", s):
            out.append(s)
    return out


_BULLET_SYNONYMS = {
    "賣點": "selling", "本卷賣點": "selling", "selling point": "selling", "selling point of this volume": "selling", "この巻の売り": "selling", "売り": "selling",
    "目標": "goal", "主角目標": "goal", "主角本卷目標": "goal", "本卷目標": "goal", "goal": "goal", "volume goal": "goal", "the lead's goal this volume": "goal", "この巻の目標": "goal", "この巻での主人公の目標": "goal",
    "對手": "opponent", "本卷對手": "opponent", "主要對手": "opponent", "opponent": "opponent", "main opponent": "opponent", "opponent this volume": "opponent", "主な敵": "opponent", "この巻の敵": "opponent",
    "卷末兌現": "payoff", "卷末大高潮": "payoff", "大高潮": "payoff", "高潮": "payoff", "payoff at the end": "payoff", "big climax at the end": "payoff", "巻末のカタルシス": "payoff", "巻末の大きな山場": "payoff",
    "卷末變化": "shift", "卷末不可逆變化": "shift", "change by the end of the volume": "shift", "irreversible shift at volume end": "shift", "巻末までの変化": "shift", "巻末の不可逆な変化": "shift",
    "卷末新鉤子": "hook", "新鉤子": "hook", "本卷埋下、留給後面的東西": "hook", "new hook at the end": "hook", "what is planted here for later": "hook", "巻末の新しい引き": "hook", "後に向けて仕込むこと": "hook",
}


def _bullet_key(line):
    s = (line or "").strip().lstrip("-").strip()
    parts = re.split(r"[：:]", s, maxsplit=1)
    raw = (parts[0].strip() if len(parts) > 1 else s).strip("* ").lower()
    return _BULLET_SYNONYMS.get(raw, raw)


def _sync_book_outline(book_dir, no, fm, bullets=None):
    """把這一卷補進 outline/book.md 的「分卷」：缺的一節就追加，缺的卷契約就補上。

    只補不覆蓋：已有的句子不動，章節範圍對不上就只警告。
    """
    rel = layout.BOOK_OUTLINE
    p = os.path.join(book_dir, *rel.split("/"))
    if not os.path.isfile(p):
        return ["沒有 outline/book.md，這次沒有同步全書大綱。"]
    text = project.read_text(p)
    lines = text.splitlines()
    start = next((i for i, x in enumerate(lines)
                  if x.startswith("## ") and sections.id_of("book-outline", x[3:]) == "volumes"), None)
    if start is None:
        return ["全書大綱沒有「分卷」段，這次沒有同步（避免把內容塞錯地方）。"]
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    rng = str(fm.get("chapter_range") or "")
    nums = [int(x) for x in re.findall(r"\d+", rng)]
    lo, hi = (nums[0], nums[-1]) if len(nums) >= 2 else (None, None)
    bullets = [b for b in (bullets or []) if b]
    name = str(fm.get("title") or ("第%d卷" % no))
    lang = sections.write_lang(lang_mod.book_lang(book_dir))
    vol_file = layout.volume_file(no)

    for i in range(start, end):
        if _heading_volume(lines[i]) != no:
            continue
        sec_end = next((j for j in range(i + 1, end) if lines[j].startswith(("### ", "## "))), end)
        span_line = next((x for x in lines[i:sec_end] if _is_span(x)), "")
        other = [int(x) for x in re.findall(r"\d+", span_line)]
        if lo is not None and len(other) >= 2 and (other[0], other[1]) != (lo, hi):
            return ["全書大綱的第 %d 卷寫的是第 %d–%d 章，這次是第 %d–%d 章；已保留原本內容。"
                    % (no, other[0], other[1], lo, hi)]
        have = {_bullet_key(x) for x in lines[i:sec_end] if x.strip().startswith("- ")}
        add = [b for b in bullets if _bullet_key(b) not in have]
        has_link = any(vol_file in x for x in lines[i:sec_end])
        if not add and has_link:
            return []
        new = list(lines)
        if add:
            # 插在「篇幅」那行後面（沒有就插在標題後面），卷綱連結留在最後
            at = next((j for j in range(i + 1, sec_end) if _is_span(lines[j])), i + 1)
            new = new[:at + 1] + add + new[at + 1:]
            sec_end += len(add)
        if not has_link:
            link_line = "- " + OUTLINE_VOL_LINK[lang] % vol_file
            insert_at = sec_end
            while insert_at > i + 1 and not new[insert_at - 1].strip():
                insert_at -= 1
            new = new[:insert_at] + [link_line] + new[insert_at:]
        return _write_outline(book_dir, p, new)

    block = ["### " + OUTLINE_VOL_HEAD[lang] % (no, name), "",
             "- " + OUTLINE_SPAN[lang] % (lo or 0, hi or 0)] + bullets + \
            ["- " + OUTLINE_VOL_LINK[lang] % vol_file, ""]
    return _write_outline(book_dir, p, lines[:end] + [""] + block + lines[end:])


def _write_outline(book_dir, p, lines):
    try:
        from . import tracking
        tracking.backup(book_dir, p, "全書大綱同步前")
    except Exception:
        pass
    text, note = textguard.guard_text(book_dir, "\n".join(lines).rstrip() + "\n")
    project.write_atomic(p, text)
    return [note] if note else []


def sync_outline(book_dir, no):
    """把已採用的卷綱重新同步進全書大綱（補缺的卷契約；只補不覆蓋）。"""
    no = int(no)
    rel = layout.volume_file(no)
    p = project.safe_path(book_dir, rel)
    if not os.path.isfile(p):
        raise project.ProjectError("找不到正式的 %s，先採用卷綱再同步。" % rel)
    text = project.read_text(p)
    fm, _body = project.split_frontmatter(text)
    return _sync_book_outline(book_dir, no, fm or {}, contract_bullets(text))


def adopt(book_dir, no):
    """把 `outline/drafts/vol-01.md` 變成正式卷綱（狀態改「已確認」），成功後刪掉草稿。

    採用前驗證：有 frontmatter、章節範圍合法（lo >= 1 且 lo <= hi）、不與既有正式卷綱重疊、正式檔不存在。
    """
    no = int(no)
    src_rel = draft_rel(no)
    src = project.safe_path(book_dir, src_rel)
    if not os.path.isfile(src):
        raise project.ProjectError("找不到第 %d 卷的卷綱草稿（%s）。" % (no, src_rel))
    text = project.read_text(src)
    fm, _body = project.split_frontmatter(text)
    if not fm:
        raise project.ProjectError("草稿沒有 frontmatter（類型、卷名、章節範圍），不能採用。")
    rng_raw = str(fm.get("chapter_range") or "").strip()
    if not rng_raw:
        raise project.ProjectError("草稿沒有「章節範圍」，不能採用；先補上第幾章到第幾章。")
    nums = [int(x) for x in re.findall(r"\d+", rng_raw)]
    if len(nums) < 2 or nums[0] < 1 or nums[0] > nums[-1]:
        raise project.ProjectError("草稿的「章節範圍」（%s）不合法：起點須 ≥ 1 且不可大於終點。" % rng_raw)
    lo, hi = nums[0], nums[-1]
    for existing in list_volumes(book_dir):
        if existing.get("kind") != "卷" or not existing.get("lo") or not existing.get("hi"):
            continue
        if max(lo, existing["lo"]) <= min(hi, existing["hi"]):
            raise project.ProjectError(
                "章節範圍（第 %d–%d 章）與既有的 %s（第 %d–%d 章）重疊，請調整後再採用。"
                % (lo, hi, existing["rel"], existing["lo"], existing["hi"]))
    dst_rel = layout.volume_file(no)
    dst = project.safe_path(book_dir, dst_rel)
    if os.path.isfile(dst):
        raise project.ProjectError("正式的 %s 已經存在，先確認是不是已經採用過。" % dst_rel)
    new_text, note = textguard.guard_text(book_dir, project.set_frontmatter_field(text, "status", "approved"))
    project.write_atomic(dst, new_text if new_text.endswith("\n") else new_text + "\n")
    from . import upstream
    upstream.stamp(book_dir, dst_rel)
    try:
        os.remove(src)
    except OSError:
        pass
    from . import setup_flow
    setup_flow.record_done(book_dir, "volume")
    warnings = [note] if note else []
    return {"rel": dst_rel,
            "warnings": warnings + list(_sync_book_outline(book_dir, no, fm, contract_bullets(text)) or [])}


def revision_rel(no):
    return layout.volume_revision_file(no, base=DRAFT_DIR)


def revisions(book_dir):
    """`outline/drafts/` 裡的「既有卷修訂」草稿。每筆：rel/name/status/lo/hi/no。"""
    d = os.path.join(book_dir, *DRAFT_DIR.split("/"))
    out = []
    if not os.path.isdir(d):
        return out
    for f in sorted(os.listdir(d)):
        if not f.endswith(layout.VOLUME_REVISION_SUFFIX):
            continue
        try:
            fm = project.split_frontmatter(project.read_text(os.path.join(d, f)))[0] or {}
        except OSError:
            continue
        nums = [int(x) for x in re.findall(r"\d+", str(fm.get("chapter_range") or ""))]
        lo, hi = (nums[0], nums[-1]) if len(nums) >= 2 else (None, None)
        out.append({"rel": "%s/%s" % (DRAFT_DIR, f), "name": str(fm.get("title") or f),
                    "status": str(fmkeys.disp("status", fm.get("status")) or ""), "lo": lo, "hi": hi, "no": _num_from_name(f)})
    out.sort(key=lambda v: (v["no"] or 0, v["rel"]))
    return out


def official(book_dir, no):
    """第 N 卷的正式卷綱（只認 DIRS 底下的檔案，草稿不算）。"""
    try:
        no = int(no)
    except (TypeError, ValueError):
        return None
    return next((v for v in list_volumes(book_dir) if v["no"] == no and v["kind"] == "卷"), None)


def revision_info(book_dir, no):
    """修訂草稿與正式卷綱的差異；沒有草稿回 None。"""
    rev = revision_rel(no)
    p = project.safe_path(book_dir, rev)
    if not os.path.isfile(p):
        return None
    text = project.read_text(p)
    v = official(book_dir, no)
    rel = v["rel"] if v else ""
    old = project.read_text(project.safe_path(book_dir, rel)) if rel else ""
    diff = "\n".join(difflib.unified_diff(
        old.splitlines(), text.splitlines(),
        fromfile=rel or "（沒有正式卷綱）", tofile=rev, lineterm="", n=3))
    from . import revision
    blocks = revision.diff_blocks_full(old, text)
    return {"rel": rev, "official": rel, "diff": diff, "text": text, "blocks": blocks,
            "changes": sum(1 for b in blocks if b["type"] == "change")}


def apply_revision(book_dir, no, choices=None):
    """把修訂草稿套回正式卷綱：備份正式檔、狀態改「已確認」、同步全書大綱，刪掉草稿。"""
    v = official(book_dir, no)
    if not v:
        raise project.ProjectError("找不到第 %s 卷的正式卷綱；新卷請用「開新卷 → 採用」。" % no)
    rel = revision_rel(no)
    src = project.safe_path(book_dir, rel)
    if not os.path.isfile(src):
        raise project.ProjectError("找不到第 %s 卷的修訂草稿（%s）。" % (no, rel))
    text = project.read_text(src)
    fm, _body = project.split_frontmatter(text)
    if not str(fm.get("chapter_range") or "").strip():
        raise project.ProjectError("修訂草稿沒有「章節範圍」，先補上第幾章到第幾章再套用。")
    dst = project.safe_path(book_dir, v["rel"])
    old_text = project.read_text(dst) if os.path.isfile(dst) else ""
    from . import revision
    if choices:
        text, _used, _kept = revision.apply_blocks_text(old_text, text, choices, full=True)
        fm, _body = project.split_frontmatter(text)
    old_checked = ""
    if os.path.isfile(dst):
        try:
            old_fm = project.split_frontmatter(project.read_text(dst))[0] or {}
            old_checked = str(old_fm.get("volume_checked") or "").strip()
        except Exception:
            old_checked = ""
    try:
        from . import tracking
        tracking.backup(book_dir, dst, "卷綱修訂前")
    except Exception:
        pass
    out_text = project.set_frontmatter_field(text, "status", "approved")
    if old_checked and "volume_checked" not in fm:
        out_text = project.set_frontmatter_field(out_text, "volume_checked", old_checked)
    new_text, note = textguard.guard_text(book_dir, out_text)
    project.write_atomic(dst, new_text if new_text.endswith("\n") else new_text + "\n")
    from . import upstream
    upstream.stamp(book_dir, v["rel"])
    try:
        os.remove(src)
    except OSError:
        pass
    warnings = [note] if note else []
    return {"rel": v["rel"],
            "warnings": warnings + list(_sync_book_outline(book_dir, int(no), fm, contract_bullets(text)) or [])}


def brief(missing, limit=3):
    """把缺卷綱的章號縮成一句：第 51～60 章（共 10 章）。"""
    missing = list(missing)
    if not missing:
        return ""
    if len(missing) == 1:
        return "第 %d 章" % missing[0]
    # 只取連續段
    runs, cur = [], [missing[0]]
    for n in missing[1:]:
        if n == cur[-1] + 1:
            cur.append(n)
        else:
            runs.append(cur)
            cur = [n]
    runs.append(cur)
    parts = ["第 %d～%d 章" % (r[0], r[-1]) if len(r) > 1 else "第 %d 章" % r[0] for r in runs[:limit]]
    more = "…" if len(runs) > limit else ""
    return "%s（共 %d 章）%s" % ("、".join(parts), len(missing), more)
