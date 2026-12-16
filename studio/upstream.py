# -*- coding: utf-8 -*-
"""上游內容雜湊與 stale 判定（Block 1：開書鏈五層）。

故事核心 → 全書大綱 → 卷綱 → 初始設定（角色／勢力／世界／名詞表）→ 章綱。
每份下游檔的 frontmatter 記 `upstream_hash`：上次由程式產生／修訂套用／核可／忽略時，
上游來源內容的雜湊（sha1[:16]）。掃描時重算上游雜湊，和記錄不同就標 stale——只提示，
不阻擋、不改檔。舊檔沒有 upstream_hash 就不算 stale（沒有基準）。

另外提供孤兒章綱判定：有正式卷綱時，章號不在任何卷綱 chapter_range 裡的章綱。
"""
import hashlib
import os

from . import layout, project

FM_KEY = "upstream_hash"


def _under(rel, folder):
    return rel.startswith(folder + "/") and rel.endswith(".md")


def kind_of(rel):
    """這份路徑屬於哪一層（下游）；不是追蹤的文件就回 None。"""
    rel = (rel or "").replace("\\", "/").lstrip("/")
    if rel == layout.STORY_CORE:
        return "story-core"
    if rel == layout.BOOK_OUTLINE:
        return "book-outline"
    if _under(rel, layout.VOLUMES_SUBDIR):
        return "volume-outline"
    if _under(rel, layout.CHARACTERS) or _under(rel, layout.FACTIONS) or _under(rel, layout.WORLD):
        return "settings"
    if _under(rel, layout.REVERSE_CARDS):
        return None
    if _under(rel, layout.CHAPTER_CARDS):
        return "chapter-card"
    return None


def _files_in(book_dir, folder):
    d = layout.path(book_dir, folder)
    out = []
    if os.path.isdir(d):
        for f in sorted(os.listdir(d)):
            if f.endswith(".md"):
                out.append(folder + "/" + f)
    return out


def volumes(book_dir):
    """正式卷綱（含作者自訂的「幕」）的相對路徑清單。"""
    return _files_in(book_dir, layout.VOLUMES_SUBDIR)


def settings_files(book_dir):
    """初始設定層：名詞表＋正式角色／勢力／世界觀檔。"""
    out = [layout.GLOSSARY] if os.path.isfile(layout.path(book_dir, layout.GLOSSARY)) else []
    for folder in (layout.CHARACTERS, layout.FACTIONS, layout.WORLD):
        out += _files_in(book_dir, folder)
    return out


def _volume_range(book_dir, rel):
    """正式卷綱的章節範圍 (lo, hi)；讀不到或沒範圍就回 None。"""
    import re
    try:
        fm, _ = project.split_frontmatter(project.read_text(layout.path(book_dir, rel)))
    except OSError:
        return None
    nums = [int(x) for x in re.findall(r"\d+", str(fm.get("chapter_range") or ""))]
    if len(nums) < 2:
        return None
    return nums[0], nums[-1]


def _own_volume(book_dir, no):
    """這一章屬於哪一份正式卷綱（範圍 [lo,hi] 有含 no 的第一份；不看 kind）。不呼叫 volume.py 以避免循環。"""
    for rel in volumes(book_dir):
        rng = _volume_range(book_dir, rel)
        if rng and rng[0] <= int(no) <= rng[1]:
            return rel
    return None


def sources(book_dir, rel):
    """這份下游檔的上游來源相對路徑（排序、去重由 _digest 做）。"""
    rel = (rel or "").replace("\\", "/")
    k = kind_of(rel)
    if k in (None, "story-core"):
        return []
    if k == "book-outline":
        return [layout.STORY_CORE]
    if k == "volume-outline":
        return [layout.STORY_CORE, layout.BOOK_OUTLINE]
    if k == "settings":
        return [layout.STORY_CORE, layout.BOOK_OUTLINE] + volumes(book_dir)
    # chapter-card：故事核心＋全書大綱＋自家卷綱（找不到就全部卷綱）＋全部初始設定
    out = [layout.STORY_CORE, layout.BOOK_OUTLINE]
    vs = volumes(book_dir)
    no = project.chapter_no(os.path.basename(rel))
    own = _own_volume(book_dir, no) if (no is not None and vs) else None
    if own:
        out.append(own)
    elif vs:
        out += vs
    out += settings_files(book_dir)
    return out


def _digest(book_dir, rels):
    h = hashlib.sha1()
    for rel in sorted(set(rels)):
        p = layout.path(book_dir, rel)
        try:
            with open(p, "rb") as fh:
                b = fh.read()
        except OSError:
            continue
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(b)
        h.update(b"\0")
    return h.hexdigest()[:16]


class Index:
    """一次請求內的雜湊快取（同一份請求裡不重複讀同一份來源）。"""

    def __init__(self, book_dir):
        self.book_dir = book_dir
        self._d = {}
        self._dsrc = {}       # 來源清單 → 雜湊（同一卷的章綱共用同一份來源）
        self._blob = {}       # 來源檔內容（同一份請求只讀一次）
        self._rels = {}       # 下游檔 → 來源清單
        self._vols = None     # 正式卷綱清單
        self._vrange = {}     # 卷綱 → (lo, hi)
        self._settings = None

    def _volume_list(self):
        if self._vols is None:
            self._vols = volumes(self.book_dir)
        return self._vols

    def _volume_bounds(self, rel):
        if rel not in self._vrange:
            self._vrange[rel] = _volume_range(self.book_dir, rel)
        return self._vrange[rel]

    def _own(self, no):
        for rel in self._volume_list():
            rng = self._volume_bounds(rel)
            if rng and rng[0] <= int(no) <= rng[1]:
                return rel
        return None

    def _settings_list(self):
        if self._settings is None:
            self._settings = settings_files(self.book_dir)
        return self._settings

    def _blob_of(self, rel):
        if rel not in self._blob:
            try:
                with open(layout.path(self.book_dir, rel), "rb") as fh:
                    self._blob[rel] = fh.read()
            except OSError:
                self._blob[rel] = None
        return self._blob[rel]

    def sources(self, rel):
        """同 sources()，但卷綱範圍與清單整份請求只解析一次。"""
        rel = (rel or "").replace("\\", "/")
        k = kind_of(rel)
        if k in (None, "story-core"):
            return []
        if k == "book-outline":
            return [layout.STORY_CORE]
        if k == "volume-outline":
            return [layout.STORY_CORE, layout.BOOK_OUTLINE]
        if k == "settings":
            return [layout.STORY_CORE, layout.BOOK_OUTLINE] + self._volume_list()
        out = [layout.STORY_CORE, layout.BOOK_OUTLINE]
        vs = self._volume_list()
        no = project.chapter_no(os.path.basename(rel))
        own = self._own(no) if (no is not None and vs) else None
        if own:
            out.append(own)
        elif vs:
            out += vs
        out += self._settings_list()
        return out

    def digest(self, rel):
        k = kind_of(rel)
        if not k or k == "story-core":
            return None
        if rel in self._d:
            return self._d[rel]
        key = tuple(sorted(set(self._rels.setdefault(rel, self.sources(rel)))))
        if key not in self._dsrc:
            h = hashlib.sha1()
            for src in key:
                b = self._blob_of(src)
                if b is None:
                    continue
                h.update(src.encode("utf-8"))
                h.update(b"\0")
                h.update(b)
                h.update(b"\0")
            self._dsrc[key] = h.hexdigest()[:16]
        self._d[rel] = self._dsrc[key]
        return self._d[rel]

    def recorded(self, rel, text=None):
        if text is None:
            p = layout.path(self.book_dir, rel)
            if not os.path.isfile(p):
                return ""
            text = project.read_text(p)
        fm, _ = project.split_frontmatter(text)
        return str(fm.get(FM_KEY) or "").strip()

    def check(self, rel, text=None):
        k = kind_of(rel)
        if not k:
            return None
        cur = self.digest(rel)
        rec = self.recorded(rel, text)
        return {"rel": rel, "kind": k, "recorded": rec, "current": cur,
                "stale": bool(cur and rec and rec != cur)}

    def stamp_text(self, rel, text):
        """把目前的 upstream_hash 蓋進 text 的 frontmatter；不在追蹤範圍或沒上游就原樣回傳。"""
        cur = self.digest(rel)
        if not cur:
            return text
        fm, _ = project.split_frontmatter(text)
        if str(fm.get(FM_KEY) or "").strip() == cur:
            return text
        return project.set_frontmatter_field(text, FM_KEY, cur)


def check(book_dir, rel):
    return Index(book_dir).check(rel)


def stamp_text(book_dir, rel, text):
    return Index(book_dir).stamp_text(rel, text)


def stamp(book_dir, rel):
    """寫檔後把目前的上游雜湊蓋進 frontmatter（沒有變就不動檔）。"""
    p = layout.path(book_dir, rel)
    if not os.path.isfile(p):
        return False
    text = project.read_text(p)
    new = Index(book_dir).stamp_text(rel, text)
    if new != text:
        project.write_atomic(p, new)
        return True
    return False


def ack(book_dir, rel):
    """作者按「維持現狀」：把目前的上游雜湊記成新基準（先備份原檔）。"""
    p = layout.path(book_dir, rel)
    if not os.path.isfile(p):
        raise project.ProjectError("檔案不存在：%s" % rel)
    idx = Index(book_dir)
    text = project.read_text(p)
    new = idx.stamp_text(rel, text)
    if new != text:
        from . import tracking
        tracking.backup(book_dir, p, "維持現狀前")
        project.write_atomic(p, new)
    return idx.check(rel, new)


def all_rels(book_dir):
    """所有受上游雜湊追蹤的既有檔案（供總覽列 stale 用）。"""
    out = []
    for rel in [layout.STORY_CORE, layout.BOOK_OUTLINE]:
        if os.path.isfile(layout.path(book_dir, rel)):
            out.append(rel)
    out += volumes(book_dir)
    out += settings_files(book_dir)
    cards = project._scan_dir(layout.path(book_dir, layout.CHAPTER_CARDS))
    out += [layout.CHAPTER_CARDS + "/" + f for _, f in sorted(cards.items())]
    return out


def orphans(book_dir):
    """孤兒章綱：有正式卷綱時，章號不在任何卷綱 [lo, hi] 裡的章綱。沒有卷綱就不算。"""
    from . import volume
    vols = [v for v in volume.list_volumes(book_dir) if v.get("lo") is not None and v.get("hi") is not None]
    if not vols:
        return []
    out = []
    cards = project._scan_dir(layout.path(book_dir, layout.CHAPTER_CARDS))
    for no, f in sorted(cards.items()):
        if not any(v["lo"] <= no <= v["hi"] for v in vols):
            out.append({"no": no, "rel": layout.CHAPTER_CARDS + "/" + f})
    return out
