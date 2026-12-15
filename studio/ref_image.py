# -*- coding: utf-8 -*-
"""
角色／設定參考圖搜尋與反推視覺卡：
  1. 依角色名搜尋公開來源（專屬 Wiki／Fandom／Wikipedia、AniList、Jikan/MAL），免 API Key。
  2. 安全下載選定的參考圖存成角色主圖。
  3. 複用 picwrite 的 PNG Info + 本機 WD14（0 VRAM）／VLM 反推引擎，
     自動將外觀標籤拆分為 body_tags 與 outfit_tags，寫入結構化視覺卡與繪圖提示。
"""
import concurrent.futures
import ipaddress
import json
import os
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import illust, layout, project, tracking, visual_card

USER_AGENT = "NovelStudio-RefImage/1.0 (+https://github.com/yamasoo/novel-studio)"
MAX_IMAGE_BYTES = 15 * 1024 * 1024

# 不適合放進固定角色視覺卡的構圖／背景／品質／姿勢雜訊標籤
_NOISE_TAG_RX = re.compile(
    r"^(?:1girl|1boy|1other|solo|multiple girls|multiple boys|2girls|2boys|"
    r"looking at viewer|looking away|looking back|looking to the side|"
    r"simple background|white background|grey background|black background|gradient background|"
    r"transparent background|blurry background|outdoors|indoors|day|night|sky|cloud|clouds|"
    r"portrait|upper body|upper_body|cowboy shot|full body|close-up|from side|from behind|profile|"
    r"masterpiece|best quality|highres|absurdres|newest|recent|safe|general|sensitive|questionable|explicit|"
    r"standing|sitting|walking|running|lying|smile|smiling|open mouth|closed mouth|blush|frown|serious|"
    r"depth of field|bokeh|cinematic lighting|dramatic lighting|sunlight|moonlight|shadow|watermark|signature|"
    r"speech bubble|text|english text|japanese text|chinese text|comic|anime screenshot|official art|character sheet)$",
    re.IGNORECASE,
)

# 判斷是否屬於「服裝／配件」標籤（其餘外觀歸入 body_tags）
_OUTFIT_HINT_RX = re.compile(
    r"\b(?:uniform|military|suit|jacket|coat|cloak|cape|robe|dress|gown|skirt|pants|trousers|shorts|"
    r"shirt|blouse|sweater|hoodie|vest|tie|necktie|bowtie|ribbon|scarf|cravat|ascot|collar|epaulettes|"
    r"armor|armour|pauldron|gauntlet|helmet|hat|cap|beret|crown|tiara|headband|veil|"
    r"boots|shoes|heels|sandals|socks|stockings|thighhighs|leggings|gloves|belt|sash|badge|medal|"
    r"glasses|eyewear|goggles|monocle|earrings|necklace|choker|pendant|bracelet|ring|"
    r"kimono|yukata|hanfu|cheongsam|qipao|apron|swimsuit|bikini|lingerie|underwear|bra|panties|"
    r"sleeve|sleeves|long sleeves|short sleeves|sleeveless|button|zipper|pocket|fabric|leather|silk)\b",
    re.IGNORECASE,
)


class RefImageError(Exception):
    pass


def _http_json(url, *, method="GET", body=None, headers=None, timeout=8):
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def _normalize_wiki_api_urls(wiki_url):
    raw = str(wiki_url or "").strip()
    if not raw:
        return []
    if not re.match(r"^https?://", raw, re.IGNORECASE):
        raw = "https://" + raw
    parsed = urllib.parse.urlparse(raw)
    if not parsed.netloc:
        return []
    origin = "%s://%s" % (parsed.scheme, parsed.netloc)
    if parsed.path.endswith("api.php"):
        return [origin + parsed.path]
    # Fandom / 獨立 MediaWiki 通常在 /api.php；Wikipedia 與部分站點在 /w/api.php
    return [origin + "/api.php", origin + "/w/api.php"]


def suggest_wiki_url(book_dir):
    """從本書知識庫（kb/）已匯入的來源網址自動推測專屬 Wiki 網域。"""
    kb_dir = Path(book_dir) / "kb"
    if not kb_dir.is_dir():
        return ""
    for p in sorted(kb_dir.glob("*.md"))[:30]:
        try:
            head = p.read_text(encoding="utf-8", errors="ignore")[:800]
        except OSError:
            continue
        m = re.search(r"https?://[^\s)\"'>]+", head)
        if not m:
            continue
        u = urllib.parse.urlparse(m.group(0))
        host = (u.netloc or "").lower()
        if any(k in host for k in ("fandom.com", "wiki", "pedia", "moegirl")):
            return "%s://%s" % (u.scheme, u.netloc)
    return ""


def _search_mediawiki(api_url, query, label, limit=6):
    qs = urllib.parse.urlencode({
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrsearch": query,
        "gsrlimit": str(limit),
        "prop": "pageimages|info",
        "piprop": "original|thumbnail",
        "pithumbsize": "480",
        "inprop": "url",
    })
    data = _http_json("%s?%s" % (api_url, qs), timeout=7)
    pages = (data.get("query") or {}).get("pages") or {}
    out = []
    for p in sorted(pages.values(), key=lambda x: x.get("index", 999)):
        orig = (p.get("original") or {}).get("source") or ""
        thumb = (p.get("thumbnail") or {}).get("source") or orig
        img = orig or thumb
        if not img or img.lower().endswith(".svg"):
            continue
        out.append({
            "title": str(p.get("title") or query),
            "subtitle": label,
            "source": label,
            "image_url": img,
            "thumb_url": thumb or img,
            "page_url": str(p.get("fullurl") or ""),
        })
    return out


def _search_wiki_site(wiki_url, query, limit=6):
    api_urls = _normalize_wiki_api_urls(wiki_url)
    host = urllib.parse.urlparse(api_urls[0]).netloc if api_urls else "Wiki"
    for api_url in api_urls:
        try:
            items = _search_mediawiki(api_url, query, host, limit=limit)
            if items:
                return items
        except Exception:
            continue
    return []


def _search_wikipedia(query, limit=4):
    has_kana = bool(re.search(r"[\u3040-\u30ff]", query))
    has_cjk = bool(re.search(r"[\u4e00-\u9fff]", query))
    langs = []
    if has_kana:
        langs.append(("ja", "Wikipedia (JA)"))
    if has_cjk:
        langs.append(("zh", "Wikipedia (ZH)"))
    langs.append(("en", "Wikipedia (EN)"))
    out = []
    for code, lbl in langs[:2]:
        try:
            out.extend(_search_mediawiki("https://%s.wikipedia.org/w/api.php" % code, query, lbl, limit=limit))
        except Exception:
            continue
    return out


def _search_anilist(query, limit=6):
    gql = """
    query ($search: String, $perPage: Int) {
      Page(perPage: $perPage) {
        characters(search: $search) {
          name { full native }
          image { large medium }
          siteUrl
          media(perPage: 1, sort: POPULARITY_DESC) {
            nodes { title { native romaji } }
          }
        }
      }
    }
    """
    data = _http_json(
        "https://graphql.anilist.co",
        method="POST",
        body={"query": gql, "variables": {"search": query, "perPage": limit}},
        timeout=8,
    )
    chars = ((data.get("data") or {}).get("Page") or {}).get("characters") or []
    out = []
    for ch in chars:
        img_obj = ch.get("image") or {}
        img = img_obj.get("large") or img_obj.get("medium") or ""
        if not img or "default.jpg" in img:
            continue
        nm = ch.get("name") or {}
        title = nm.get("native") or nm.get("full") or query
        if nm.get("full") and nm.get("native") and nm["full"] != nm["native"]:
            title = "%s (%s)" % (nm["native"], nm["full"])
        media_nodes = (ch.get("media") or {}).get("nodes") or []
        sub = ""
        if media_nodes:
            mt = media_nodes[0].get("title") or {}
            sub = mt.get("native") or mt.get("romaji") or ""
        out.append({
            "title": title,
            "subtitle": sub or "AniList",
            "source": "AniList",
            "image_url": img,
            "thumb_url": img_obj.get("medium") or img,
            "page_url": str(ch.get("siteUrl") or ""),
        })
    return out


def _search_jikan(query, limit=6):
    qs = urllib.parse.urlencode({"q": query, "limit": str(limit)})
    data = _http_json("https://api.jikan.moe/v4/characters?%s" % qs, timeout=8)
    out = []
    for ch in data.get("data") or []:
        imgs = (ch.get("images") or {}).get("webp") or (ch.get("images") or {}).get("jpg") or {}
        img = imgs.get("image_url") or ""
        if not img or "questionmark" in img:
            continue
        name = ch.get("name") or query
        kanji = ch.get("name_kanji") or ""
        title = ("%s (%s)" % (kanji, name)) if (kanji and kanji != name) else name
        out.append({
            "title": title,
            "subtitle": "MyAnimeList",
            "source": "MAL",
            "image_url": img,
            "thumb_url": imgs.get("small_image_url") or img,
            "page_url": str(ch.get("url") or ""),
        })
    return out


def _to_simplified(text):
    """若環境有 opencc，將繁中關鍵字轉簡中以提升 Bangumi 中文索引命中率。"""
    try:
        from opencc import OpenCC
        return OpenCC("tw2s").convert(text)
    except Exception:
        return text


def _search_bangumi(query, limit=6):
    """Bangumi 番組計畫官方 API（免 Key，原生支援中文／日文角色名搜尋）。"""
    q_s = _to_simplified(query)
    queries = [query] if q_s == query else [query, q_s]
    out, seen_ids = [], set()
    for q in queries:
        try:
            url = "https://api.bgm.tv/v0/search/characters?limit=%d" % int(limit)
            data = _http_json(url, method="POST", body={"keyword": q}, timeout=8)
        except Exception:
            continue
        for ch in data.get("data") or []:
            cid = ch.get("id")
            if cid in seen_ids:
                continue
            seen_ids.add(cid)
            imgs = ch.get("images") or {}
            img = imgs.get("large") or imgs.get("medium") or imgs.get("grid") or ""
            if not img:
                continue
            native = str(ch.get("name") or "").strip()
            zh_name = ""
            for box in ch.get("infobox") or []:
                if isinstance(box, dict) and box.get("key") in ("简体中文名", "中文名"):
                    v = box.get("value")
                    if isinstance(v, str) and v.strip():
                        zh_name = v.strip()
                        break
            title = ("%s (%s)" % (zh_name, native)) if (zh_name and native and zh_name != native) else (zh_name or native or q)
            out.append({
                "title": title,
                "subtitle": native or "Bangumi",
                "source": "Bangumi",
                "image_url": img,
                "thumb_url": imgs.get("medium") or img,
                "page_url": ("https://bgm.tv/character/%s" % cid) if cid else "",
                "native_name": native,
            })
            if len(out) >= int(limit):
                return out
    return out


def _wiki_langlinks(query):
    """從中文維基百科查詢對應的英文／日文條目標題，供橋接搜尋 AniList／Fandom／MAL。"""
    out = []
    try:
        qs = urllib.parse.urlencode({
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": query,
            "gsrlimit": "2",
            "prop": "langlinks",
            "lllang": "en",
            "lllimit": "5",
        })
        data = _http_json("https://zh.wikipedia.org/w/api.php?%s" % qs, timeout=6)
        for p in sorted(((data.get("query") or {}).get("pages") or {}).values(), key=lambda x: x.get("index", 999)):
            for ll in p.get("langlinks") or []:
                t = str(ll.get("*") or ll.get("title") or "").strip()
                if t and t not in out:
                    out.append(t)
    except Exception:
        pass
    try:
        qs = urllib.parse.urlencode({
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": query,
            "gsrlimit": "2",
            "prop": "langlinks",
            "lllang": "ja",
            "lllimit": "5",
        })
        data = _http_json("https://zh.wikipedia.org/w/api.php?%s" % qs, timeout=6)
        for p in sorted(((data.get("query") or {}).get("pages") or {}).values(), key=lambda x: x.get("index", 999)):
            for ll in p.get("langlinks") or []:
                t = str(ll.get("*") or ll.get("title") or "").strip()
                if t and t not in out:
                    out.append(t)
    except Exception:
        pass
    return out[:4]


def search_ref_images(query, *, wiki_url="", sources=("bangumi", "wiki", "anilist", "jikan"), limit=12, return_meta=False):
    """並行搜尋多個公開圖源（含 Bangumi 中文庫與跨語原名橋接），去重後回傳候選圖清單。"""
    q = str(query or "").strip()
    if not q:
        raise RefImageError("請輸入要搜尋的角色名稱或關鍵字")
    srcs = {str(s).lower() for s in (sources or ())}
    has_cjk = bool(re.search(r"[\u4e00-\u9fff]", q))

    # 第一步：中文查詢先並行跑 Bangumi 與中文維基 langlinks，取得日／英原名橋接其他英文圖庫
    bgm_items = []
    resolved_names = []
    if has_cjk and ("bangumi" in srcs or "anilist" in srcs or "jikan" in srcs or bool(wiki_url)):
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            f_bgm = pool.submit(_search_bangumi, q, 6) if "bangumi" in srcs else None
            f_ll = pool.submit(_wiki_langlinks, q)
            if f_bgm is not None:
                try:
                    bgm_items = f_bgm.result(timeout=9) or []
                except Exception:
                    bgm_items = []
            try:
                resolved_names.extend(f_ll.result(timeout=7) or [])
            except Exception:
                pass
        for it in bgm_items[:2]:
            nn = str(it.get("native_name") or "").strip()
            if nn and nn != q and nn not in resolved_names:
                resolved_names.insert(0, nn)
    elif "bangumi" in srcs:
        try:
            bgm_items = _search_bangumi(q, 6)
        except Exception:
            bgm_items = []

    # 挑選給英文／日文圖庫用的查詢詞（優先使用橋接到的英文／日文原名）
    en_name = next((n for n in resolved_names if re.search(r"[A-Za-z]{2,}", n)), "")
    jp_name = next((n for n in resolved_names if re.search(r"[\u3040-\u30ff]", n)), "")
    intl_q = en_name or jp_name or q

    tasks = []
    if "wiki" in srcs:
        if str(wiki_url or "").strip():
            # 專屬 Wiki 若是英文站（網址不含 zh），優先用橋接後的英文原名搜
            wu_low = str(wiki_url).lower()
            wq = intl_q if (has_cjk and "zh." not in wu_low and "/zh" not in wu_low) else q
            tasks.append(("custom_wiki", lambda _q=wq: _search_wiki_site(wiki_url, _q, limit=6)))
        else:
            tasks.append(("wikipedia", lambda: _search_wikipedia(q, limit=4)))
    if "anilist" in srcs:
        tasks.append(("anilist", lambda: _search_anilist(intl_q, limit=6)))
    if "jikan" in srcs:
        tasks.append(("jikan", lambda: _search_jikan(intl_q, limit=6)))

    results = list(bgm_items)
    if tasks:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(tasks))) as pool:
            futs = [(name, pool.submit(fn)) for name, fn in tasks]
            for _, fut in futs:
                try:
                    results.extend(fut.result(timeout=10) or [])
                except Exception:
                    continue

    deduped, seen = [], set()
    for it in results:
        u = str(it.get("image_url") or "").strip()
        if not u or u in seen:
            continue
        seen.add(u)
        deduped.append({k: v for k, v in it.items() if k != "native_name"})
        if len(deduped) >= int(limit):
            break
    if return_meta:
        return deduped, resolved_names[:4]
    return deduped


def _validate_public_url(url):
    p = urllib.parse.urlparse(str(url or "").strip())
    if p.scheme not in ("http", "https") or not p.hostname:
        raise RefImageError("只支援 http:// 或 https:// 圖片網址")
    host = p.hostname.lower()
    if host in ("localhost", "127.0.0.1", "::1", "0.0.0.0") or host.endswith(".local"):
        raise RefImageError("不允許下載本機位址")
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        raise RefImageError("無法解析圖片主機名稱")
    if not infos:
        raise RefImageError("無法解析圖片主機名稱")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise RefImageError("不允許下載內部網路位址")
    return p.geturl()


class _PublicOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        _validate_public_url(target)
        return super().redirect_request(req, fp, code, msg, headers, target)


def download_ref_image(url):
    """下載遠端參考圖並驗證為圖片格式，回傳 (bytes, ext)。"""
    safe_url = _validate_public_url(url)
    req = urllib.request.Request(safe_url, headers={"User-Agent": USER_AGENT, "Accept": "image/*,*/*;q=0.8"})
    opener = urllib.request.build_opener(_PublicOnlyRedirectHandler())
    try:
        with opener.open(req, timeout=15) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            raw = resp.read(MAX_IMAGE_BYTES + 1)
    except RefImageError:
        raise
    except Exception as err:
        raise RefImageError("下載圖片失敗：%s" % err)
    if not raw:
        raise RefImageError("下載到的圖片內容為空")
    if len(raw) > MAX_IMAGE_BYTES:
        raise RefImageError("圖片超過 15 MB 上限")

    ext = ""
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        ext = ".png"
    elif raw[:3] == b"\xff\xd8\xff":
        ext = ".jpg"
    elif raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        ext = ".webp"
    elif raw[:6] in (b"GIF87a", b"GIF89a"):
        ext = ".gif"
    elif "png" in ctype:
        ext = ".png"
    elif "webp" in ctype:
        ext = ".webp"
    elif "jpeg" in ctype or "jpg" in ctype:
        ext = ".jpg"
    if not ext:
        raise RefImageError("網址回傳的不是有效的圖片檔（Content-Type: %s）" % (ctype or "unknown"))
    return raw, ext


def split_tags_body_outfit(tags):
    """將反推標籤拆分為固定外觀（body_tags）與服裝配件（outfit_tags），同時過濾背景與構圖雜訊。"""
    body, outfit = [], []
    seen = set()
    for raw in tags or []:
        t = str(raw or "").strip().replace("_", " ")
        if not t:
            continue
        low = t.lower()
        if low in seen or _NOISE_TAG_RX.match(low):
            continue
        seen.add(low)
        if _OUTFIT_HINT_RX.search(low):
            outfit.append(t)
        else:
            body.append(t)
    return ", ".join(body[:28]), ", ".join(outfit[:24])


def reverse_image_to_vcard(root, book_dir, entry_rel, image_path, *, engine="auto"):
    """從既有人物／設定圖反推外觀標籤與描述，寫入結構化視覺卡與「繪圖提示」。"""
    from picwrite import settings as pw_settings
    from picwrite import tagger as pw_tagger

    img_p = Path(image_path)
    if not img_p.is_file():
        raise RefImageError("找不到圖片檔：%s" % image_path)

    root_p = Path(root).resolve()
    models_dir = root_p / "models"
    pw_cfg = pw_settings.load(root_p / "picwrite.config.json", Path(root_p) / "picwrite" / "config.example.json")
    try:
        res = pw_tagger.analyze_image(str(img_p), pw_cfg, models_dir, root=root_p, engine=engine)
    except Exception as err:
        raise RefImageError("圖片反推失敗：%s" % err)

    raw_tags = list(res.get("tags") or [])
    if not raw_tags and (res.get("positive") or res.get("prompt")):
        src_str = str(res.get("positive") or "")
        # VLM 引擎只回傳自然語言 caption／prompt（非逗號標籤）
        if src_str:
            raw_tags = [x.strip() for x in re.split(r"[,，\n]", src_str) if x.strip()]
    caption = str(res.get("caption") or "").strip()
    if not caption and res.get("source") == "vlm":
        caption = str(res.get("prompt") or "").strip()
    body_tags, outfit_tags = split_tags_body_outfit(raw_tags)
    all_tags = ", ".join(x for x in (body_tags, outfit_tags) if x)
    if not all_tags and not caption:
        notice = str(res.get("notice") or "").strip()
        raise RefImageError(notice or "無法從圖片擷取外觀標籤（請確認已安裝 WD14 模型或開啟 VLM）")

    entry_abs = project.safe_path(book_dir, entry_rel)
    if not os.path.isfile(entry_abs):
        raise RefImageError("找不到設定檔：%s" % entry_rel)
    entry_text = project.read_text(entry_abs)
    name = os.path.splitext(os.path.basename(entry_rel))[0]
    used_engine = str(res.get("source") or res.get("engine") or engine)

    if entry_rel.replace("\\", "/").startswith(layout.CHARACTERS + "/"):
        existing = visual_card.find_by_source(book_dir, entry_rel, char_name=name)
        base = dict(existing["card"]) if (existing and isinstance(existing.get("card"), dict)) else visual_card.normalize_card({}, name=name, source=entry_rel)
        secs = dict(base.get("sections") or {})
        outfits = dict(base.get("outfits") or {})
        body_list = [x.strip() for x in body_tags.split(",") if x.strip()]
        outfit_list = [x.strip() for x in outfit_tags.split(",") if x.strip()]
        if body_list:
            secs["head"] = body_list
        elif caption:
            # 只有 VLM 自然語言描述時，將描述寫入 sections.head，確保視覺卡欄位不為空
            secs["head"] = [caption]
        if outfit_list:
            cur_def = dict(outfits.get("default") or {})
            cur_def["set"] = outfit_list
            cur_def.setdefault("top", [])
            cur_def.setdefault("bottom", [])
            cur_def.setdefault("notes", "從主圖反推")
            outfits["default"] = cur_def
        base["sections"] = secs
        base["outfits"] = outfits
        base["source"] = entry_rel
        base["name"] = base.get("name") or name
        if caption:
            base["body"] = caption
        rel, saved, _ = visual_card.save_card(book_dir, base, backup_tag="從圖反推視覺卡")
        legacy = visual_card.to_legacy_card(saved)
        if caption:
            legacy["description"] = caption
        updated_md = illust.write_card(entry_text, legacy)
        tracking.backup(book_dir, entry_abs, "從圖反推視覺卡")
        project.write_atomic(entry_abs, updated_md)
        return {
            "engine": used_engine,
            "vcard_file": rel,
            "body_tags": body_tags,
            "outfit_tags": outfit_tags,
            "description": legacy.get("description") or caption,
        }

    # 勢力／世界觀：寫入「## 繪圖提示」
    updated_md = illust.write_card(entry_text, {"tags": all_tags, "description": caption})
    tracking.backup(book_dir, entry_abs, "從圖反推繪圖提示")
    project.write_atomic(entry_abs, updated_md)
    return {
        "engine": used_engine,
        "vcard_file": "",
        "body_tags": body_tags,
        "outfit_tags": outfit_tags,
        "description": caption,
    }
