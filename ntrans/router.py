"""novel-studio 整合用 FastAPI APIRouter（prefix='/api/ntrans'）。

設計原則：
  1. 獨立於 novel-studio 主檔 app.py，僅需 app.include_router(build_router(...)) 兩行掛載。
  2. 翻譯書庫獨立存放於 <書庫>/_translations/（或 <root>/translations/），絕不汙染寫作書架與 manuscript/。
  3. 翻譯設定獨立存於 ntrans.config.json（預設退回 ntrans/config.example.json），
     API 金鑰共用 novel-studio 的環境變數、.env 與系統金鑰庫（keyring service 'novel-studio'）。
  4. 提供 /books/sync-from-ns/{ns_book_id}：將寫作書的 manuscript/*.md 與 bible/glossary.md 增量同步到翻譯書架，
     完整保留既有的段落譯文，不改動寫作書任何檔案。
"""
import json
import os
import sys
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import FileResponse, Response

_FEKIT_PY = str(Path(__file__).resolve().parent.parent / "vendor" / "fekit" / "py")
if _FEKIT_PY not in sys.path and Path(_FEKIT_PY).is_dir():
    sys.path.insert(0, _FEKIT_PY)

from fekit import ApiError, JobError, JobRunner, JobStopped, safe_filename  # noqa: E402

from . import (
    __version__ as NTRANS_VERSION,
    export,
    glossary,
    ingest,
    llama_mgr,
    llm,
    models_mgr,
    settings,
    terms,
    translator,
    workspace,
)


def _find_ns_cover(src_dir, ns_meta):
    """依序尋找 novel-studio 書籍封面：book.json cover → illust/cover/（含 v2 插圖/封面/）→ 舊版根目錄封面。"""
    cands = []
    if (ns_meta or {}).get("cover"):
        cands.append(src_dir / str(ns_meta["cover"]))
    for icov in (src_dir / "illust" / "cover", src_dir / "插圖" / "封面"):
        if icov.is_dir():
            for idx_name in ("_illustrations.json", "index.json"):
                idx_file = icov / idx_name
                if idx_file.is_file():
                    try:
                        main_name = json.loads(idx_file.read_text(encoding="utf-8")).get("main")
                        if main_name:
                            cands.append(icov / str(main_name))
                    except Exception:
                        pass
            imgs = sorted(
                (p for p in icov.iterdir() if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            cands.extend(imgs)
    for rel in (
        "cover.jpg", "cover.jpeg", "cover.png", "cover.webp",
        "illustrations/cover.jpg", "illustrations/cover.png", "illustrations/cover.webp",
        "images/cover.jpg", "images/cover.png", "images/cover.webp",
    ):
        cands.append(src_dir / rel)
    for cand in cands:
        if cand.is_file():
            return cand.read_bytes(), (cand.suffix.lower() or ".jpg")
    return None, ".jpg"


def _sync_ns_bible_docs(src_dir, bdir):
    """將原書 bible/ 的故事核心、角色、勢力、世界觀、名詞表以唯讀快照同步至譯書的 bible_docs/，並保留已翻譯段落。"""
    bible_dir = src_dir / "bible"
    if not bible_dir.is_dir():
        return []
    out_dir = bdir / "bible_docs"
    out_dir.mkdir(parents=True, exist_ok=True)
    # 載入既有譯文快取（以原文精確對應，避免重新同步蓋掉已翻好的段落）
    trans_cache = {}
    title_cache = {}
    for old_f in out_dir.glob("doc-*.json"):
        try:
            old = json.loads(old_f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if old.get("title") and old.get("title_trans"):
            title_cache[old["title"]] = old["title_trans"]
        for p in old.get("paragraphs") or []:
            if str(p.get("dst") or "").strip():
                trans_cache[p["src"]] = str(p["dst"])

    sources = []
    sc = bible_dir / "story-core.md"
    if sc.is_file():
        sources.append(("故事核心", "故事核心", sc))
    for sub, kind in (("characters", "角色"), ("factions", "勢力"), ("world", "世界觀")):
        d = bible_dir / sub
        if d.is_dir():
            for p in sorted(d.glob("*.md")):
                if not p.name.startswith("_"):
                    sources.append((kind, p.stem, p))
    gl = bible_dir / "glossary.md"
    if gl.is_file():
        sources.append(("名詞表", "名詞表", gl))

    for old_f in out_dir.glob("doc-*.json"):
        old_f.unlink()

    index = []
    for idx, (kind, title, fpath) in enumerate(sources, start=1):
        try:
            raw = fpath.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
        except Exception:
            continue
        # 去掉 YAML frontmatter，保留正文段落供雙語翻譯
        if raw.startswith("---\n"):
            end = raw.find("\n---\n", 4)
            if end != -1:
                raw = raw[end + 5:]
        lines = [ln.strip() for ln in raw.split("\n") if ln.strip()]
        if not lines:
            continue
        doc_id = "doc-%04d" % idx
        paras = []
        for p_idx, src in enumerate(lines, start=1):
            paras.append({"id": p_idx, "src": src, "dst": trans_cache.get(src, "")})
        translated = bool(paras) and all(str(p["dst"]).strip() for p in paras)
        doc_data = {
            "id": doc_id,
            "kind": kind,
            "title": title,
            "title_trans": title_cache.get(title, ""),
            "paragraphs": paras,
            "translated": translated,
        }
        workspace.write_json_atomic(out_dir / (doc_id + ".json"), doc_data)
        index.append({
            "id": doc_id,
            "kind": kind,
            "title": title,
            "title_trans": doc_data["title_trans"],
            "para_count": len(paras),
            "translated": translated,
        })
    workspace.write_json_atomic(out_dir / "index.json", {"docs": index})
    return index


def _sync_ns_book(library_root, ns_book_id, ns_book_path, *, direction=None, default_targets=None):
    """將 novel-studio 寫作書唯讀同步（首次建立或增量更新）到翻譯書架，保留未變動段落的既有譯文。"""
    src_dir = Path(ns_book_path).resolve()
    ms_dir = src_dir / "manuscript"
    if not ms_dir.is_dir():
        raise ValueError("此書籍尚無 manuscript/ 正文定稿，請先至少定稿一章再翻譯")

    ns_meta = {}
    meta_file = src_dir / "book.json"
    if meta_file.is_file():
        ns_meta = json.loads(meta_file.read_text(encoding="utf-8"))
    book_title = str(ns_meta.get("title") or ns_book_id).strip()
    ns_lang = str(ns_meta.get("lang") or "").lower()

    md_files = sorted(ms_dir.glob("*.md"))
    if not md_files:
        raise ValueError("manuscript/ 目前沒有任何已定稿章節（.md）")

    chapters = []
    sample_texts = []
    for idx, f in enumerate(md_files, start=1):
        raw = ingest.normalize_source_text(f.read_text(encoding="utf-8-sig")).replace("\r\n", "\n")
        ch_title = ""
        paras = []
        for line in raw.split("\n"):
            s = line.strip()
            if not s:
                continue
            if not ch_title and s.startswith("#"):
                ch_title = s.lstrip("#").strip()
                continue
            paras.append(s)
        if not paras:
            continue
        chapters.append({"title": ch_title or f.stem or ("第 %d 章" % idx), "paragraphs": paras})
        if len(sample_texts) < 10:
            sample_texts.extend(paras[:5])

    if not chapters:
        raise ValueError("manuscript/ 章節內容皆為空")

    # 檢查翻譯書庫是否已有同一本寫作書的連結紀錄
    existing_book = None
    for b in workspace.list_books(library_root):
        try:
            full = workspace.load_book(library_root, b["id"])
        except Exception:
            continue
        if full.get("ns_book_id") == ns_book_id:
            existing_book = full
            break

    if existing_book is None:
        if not direction:
            if ns_lang.startswith("ja"):
                src_lang = "ja"
            elif ns_lang.startswith("en"):
                src_lang = "en"
            elif ns_lang.startswith("zh"):
                src_lang = "zh"
            else:
                src_lang = ingest.detect_source_lang("\n".join(sample_texts))
            direction = ingest.default_direction_for_lang(src_lang, default_targets=default_targets)

        # 偵測封面
        cover_bytes, cover_ext = _find_ns_cover(src_dir, ns_meta)

        meta = workspace.create_book(
            library_root,
            title=book_title,
            author=str(ns_meta.get("author") or ""),
            direction=direction,
            source_type="novel-studio",
            chapters=chapters,
            cover_bytes=cover_bytes,
            cover_ext=cover_ext,
        )
        meta["ns_book_id"] = ns_book_id
        meta = workspace.save_book(library_root, meta["id"], meta)
    else:
        # 增量同步：保留所有原文完全相同段落的譯文與章節譯名
        bid = existing_book["id"]
        bdir = workspace.safe_book_dir(library_root, bid)
        trans_cache = {}
        title_cache = {}
        for item in existing_book.get("chapters") or []:
            try:
                old_ch = workspace.load_chapter(library_root, bid, item["id"])
            except Exception:
                continue
            if old_ch.get("title") and old_ch.get("title_trans"):
                title_cache[old_ch["title"]] = old_ch["title_trans"]
            for p in old_ch.get("paragraphs") or []:
                if str(p.get("dst") or "").strip():
                    trans_cache[p["src"]] = (p["dst"], bool(p.get("edited")))

        ch_dir = bdir / "chapters"
        for old_f in ch_dir.glob("*.json"):
            old_f.unlink()

        now = workspace.now_iso()
        ch_index = []
        for idx, ch in enumerate(chapters, start=1):
            cid = "ch-%04d" % idx
            paras = []
            for p_idx, src in enumerate(ch["paragraphs"], start=1):
                dst, edited = trans_cache.get(src, ("", False))
                paras.append({"id": p_idx, "src": src, "dst": dst, "edited": edited})
            ctitle = str(ch["title"]).strip()
            t_trans = title_cache.get(ctitle, "")
            translated = bool(paras) and all(str(p["dst"]).strip() for p in paras)
            ch_data = {
                "id": cid,
                "index": idx,
                "title": ctitle,
                "title_trans": t_trans,
                "paragraphs": paras,
                "meta": {"provider_id": "", "model": "", "updated_at": now if translated else ""},
            }
            workspace.write_json_atomic(workspace.safe_chapter_path(bdir, cid), ch_data)
            ch_index.append({
                "id": cid,
                "index": idx,
                "title": ctitle,
                "title_trans": t_trans,
                "para_count": len(paras),
                "char_count": sum(len(p["src"]) for p in paras),
                "translated": translated,
                "provider_id": "",
                "updated_at": now if translated else "",
            })

        existing_book["title"] = book_title
        existing_book["chapters"] = ch_index
        if direction and direction in workspace.VALID_DIRECTIONS:
            src_lang, tgt_lang, _ = workspace.VALID_DIRECTIONS[direction]
            existing_book["direction"] = direction
            existing_book["source_lang"] = src_lang
            existing_book["target_lang"] = tgt_lang
        meta = workspace.save_book(library_root, bid, existing_book)
        if not meta.get("cover_file"):
            cover_bytes, cover_ext = _find_ns_cover(src_dir, ns_meta)
            if cover_bytes:
                meta = workspace.set_book_cover(library_root, bid, cover_bytes, filename="cover" + cover_ext)

    # 合併同步 bible/glossary.md（清除過去誤把「類別」當譯名的殘留詞條，且不覆蓋手改譯名）
    bdir = workspace.safe_book_dir(library_root, meta["id"])
    raw_cur = glossary.load(bdir)
    cleaned_cur = [e for e in raw_cur if (e.get("dst") or "").strip() not in glossary.CATEGORY_WORDS]
    changed = len(cleaned_cur) != len(raw_cur)
    cur_entries = {e["src"]: e for e in cleaned_cur}
    gloss_md = src_dir / "bible" / "glossary.md"
    if gloss_md.is_file():
        ns_entries = glossary.parse_novel_studio_glossary(gloss_md.read_text(encoding="utf-8-sig"))
        for e in ns_entries:
            if e["src"] not in cur_entries:
                cur_entries[e["src"]] = e
                changed = True
    if changed:
        glossary.save(bdir, list(cur_entries.values()))

    # 唯讀複製原書設定集到譯書自己的 bible_docs/（可獨立雙語翻譯，不改原書）
    _sync_ns_bible_docs(src_dir, bdir)

    return meta


def build_router(root_dir, get_library_dir, get_ns_book_dir=None):
    root = Path(root_dir).resolve()
    models_dir = root / "models"
    cfg_path = root / "ntrans.config.json"
    example_path = Path(__file__).resolve().parent / "config.example.json"
    runner = JobRunner(queue=True)
    router = APIRouter(prefix="/api/ntrans", tags=["ntrans"])

    def _lib_dir():
        base = str(get_library_dir() or "").strip()
        p = (Path(base) / "_translations") if base else (root / "translations")
        p.mkdir(parents=True, exist_ok=True)
        return p

    def _cfg():
        if cfg_path.is_file():
            return settings.load(path=cfg_path)
        return settings.load(path=example_path)

    def _save_cfg(body):
        if not cfg_path.is_file() and example_path.is_file():
            cfg_path.write_text(example_path.read_text(encoding="utf-8"), encoding="utf-8")
        return settings.save(body, path=cfg_path)

    def _key_status(cfg):
        rows = []
        dotenv = settings.load_dotenv(root)
        secrets = settings.load_secrets(root)
        for prov in cfg.get("providers") or []:
            if not isinstance(prov, dict):
                continue
            env = str(prov.get("key_env") or "")
            acc = str(prov.get("key_id") or prov.get("id") or "")
            from_env = bool(env and os.environ.get(env, "").strip())
            from_dotenv = bool(env and dotenv.get(env, "").strip())
            from_keyring = bool(settings.keyring_get(acc))
            from_secrets = bool(acc and str(secrets.get(acc) or "").strip())
            source = "env" if from_env else ("dotenv" if from_dotenv else ("keyring" if from_keyring else ("secrets.json" if from_secrets else "")))
            rows.append({
                "id": prov.get("id"),
                "name": prov.get("name") or prov.get("id"),
                "key_env": env,
                "configured": bool(source),
                "source": source,
            })
        return rows

    @router.get("/info")
    def api_info():
        return {
            "version": NTRANS_VERSION,
            "library": str(_lib_dir()),
            "directions": [
                {"id": k, "source": v[0], "target": v[1], "label": v[2]}
                for k, v in workspace.VALID_DIRECTIONS.items()
            ],
        }

    # ── 背景任務輪詢與停止 ──
    @router.get("/jobs")
    def api_jobs_list():
        return {"jobs": [j.summary() for j in runner.jobs()]}

    @router.post("/jobs/{job_id}/stop")
    def api_job_stop(job_id: str):
        job = runner.require(job_id)
        job.request_stop()
        return job.summary()

    # ── 書架與匯入 ──
    @router.get("/books")
    def api_books_list():
        return {"books": workspace.list_books(_lib_dir())}

    @router.post("/books/preview-txt")
    async def api_preview_txt(request: Request, custom_regex: str = Query(""), chunk_chars: int = Query(3500)):
        raw = await request.body()
        if not raw:
            raise ApiError(400, "檔案內容為空", "empty_file")
        try:
            return ingest.preview_txt_split(
                raw,
                custom_regex=custom_regex or None,
                chunk_chars=chunk_chars,
                default_targets=(_cfg().get("default_targets") or {}),
            )
        except ValueError as err:
            raise ApiError(400, str(err), "preview_error")

    @router.post("/books/import-file")
    async def api_import_file(
        request: Request,
        title: str = Query(""),
        author: str = Query(""),
        direction: str = Query(""),
        custom_regex: str = Query(""),
        chunk_chars: int = Query(3500),
    ):
        filename = safe_filename(request.headers.get("x-filename") or "untitled.txt")
        ext = Path(filename).suffix.lower()
        raw = await request.body()
        if not raw:
            raise ApiError(400, "上傳的檔案為空", "empty_file")
        default_targets = (_cfg().get("default_targets") or {})
        try:
            if ext == ".epub":
                meta = ingest.import_epub_bytes(
                    _lib_dir(), filename, raw, title=title, author=author,
                    direction=direction or None, default_targets=default_targets,
                )
            elif ext in (".txt", ".md", ""):
                meta = ingest.import_txt_bytes(
                    _lib_dir(), filename, raw, title=title, author=author,
                    direction=direction or None, default_targets=default_targets,
                    custom_regex=custom_regex or None, chunk_chars=chunk_chars,
                )
            else:
                raise ApiError(400, "目前支援 .txt、.md 與 .epub 檔案", "unsupported_ext")
        except ValueError as err:
            raise ApiError(400, str(err), "ingest_error")
        return {"book": meta}

    @router.post("/books/sync-from-ns/{ns_book_id}")
    def api_sync_from_ns(ns_book_id: str, body: dict = Body(default={})):
        if not get_ns_book_dir:
            raise ApiError(400, "目前模式未提供寫作書同步功能", "unsupported")
        direction = str((body or {}).get("direction") or "").strip() or None
        try:
            ns_dir = get_ns_book_dir(ns_book_id)
            meta = _sync_ns_book(
                _lib_dir(),
                ns_book_id,
                ns_dir,
                direction=direction,
                default_targets=(_cfg().get("default_targets") or {}),
            )
        except Exception as err:
            raise ApiError(400, str(err), "sync_failed")
        return {"book": meta}

    @router.get("/books/{book_id}")
    def api_book_get(book_id: str):
        try:
            return {"book": workspace.load_book(_lib_dir(), book_id)}
        except (FileNotFoundError, ValueError) as err:
            raise ApiError(404, str(err), "not_found")

    @router.patch("/books/{book_id}")
    def api_book_patch(book_id: str, body: dict = Body(...)):
        try:
            meta = workspace.update_book_meta(
                _lib_dir(),
                book_id,
                title=body.get("title"),
                title_trans=body.get("title_trans"),
                author=body.get("author"),
                direction=body.get("direction"),
            )
        except (FileNotFoundError, ValueError) as err:
            raise ApiError(400, str(err), "update_failed")
        return {"book": meta}

    @router.delete("/books/{book_id}")
    def api_book_delete(book_id: str):
        try:
            workspace.delete_book(_lib_dir(), book_id)
        except (FileNotFoundError, ValueError) as err:
            raise ApiError(404, str(err), "not_found")
        return {"deleted": book_id}

    @router.get("/books/{book_id}/cover")
    def api_book_cover(book_id: str):
        try:
            meta = workspace.load_book(_lib_dir(), book_id)
            bdir = workspace.safe_book_dir(_lib_dir(), book_id)
        except (FileNotFoundError, ValueError) as err:
            raise ApiError(404, str(err), "not_found")
        cfile = meta.get("cover_file") or ""
        p = (bdir / cfile) if cfile else None
        if not p or not p.is_file():
            raise ApiError(404, "此書沒有封面圖", "no_cover")
        return FileResponse(p)

    @router.post("/books/{book_id}/cover")
    async def api_book_cover_upload(book_id: str, request: Request):
        filename = safe_filename(request.headers.get("x-filename") or "cover.jpg")
        raw = await request.body()
        if not raw:
            raise ApiError(400, "圖片內容為空", "empty_file")
        if len(raw) > 15 * 1024 * 1024:
            raise ApiError(413, "封面圖片不可超過 15 MB", "too_large")
        try:
            meta = workspace.set_book_cover(_lib_dir(), book_id, raw, filename=filename)
        except (FileNotFoundError, ValueError) as err:
            raise ApiError(400, str(err), "cover_failed")
        return {"book": meta}

    @router.post("/books/{book_id}/progress")
    def api_book_progress(book_id: str, body: dict = Body(...)):
        try:
            meta = workspace.update_read_progress(
                _lib_dir(), book_id, body.get("chapter_id") or "", body.get("scroll_ratio") or 0.0
            )
        except (FileNotFoundError, ValueError) as err:
            raise ApiError(400, str(err), "progress_failed")
        return {"read_progress": meta.get("read_progress")}

    @router.post("/books/{book_id}/resplit")
    def api_book_resplit(book_id: str, body: dict = Body(default={})):
        try:
            meta = ingest.resplit_book(
                _lib_dir(),
                book_id,
                custom_regex=str((body or {}).get("custom_regex") or "").strip() or None,
                chunk_chars=int((body or {}).get("chunk_chars") or 3500),
            )
        except (FileNotFoundError, ValueError) as err:
            raise ApiError(400, str(err), "resplit_failed")
        return {"book": meta}

    # ── 章節與段落 ──
    @router.get("/books/{book_id}/chapters/{chapter_id}")
    def api_chapter_get(book_id: str, chapter_id: str):
        try:
            return {"chapter": workspace.load_chapter(_lib_dir(), book_id, chapter_id)}
        except (FileNotFoundError, ValueError) as err:
            raise ApiError(404, str(err), "not_found")

    @router.patch("/books/{book_id}/chapters/{chapter_id}/paragraphs/{para_id}")
    def api_paragraph_edit(book_id: str, chapter_id: str, para_id: int, body: dict = Body(...)):
        try:
            ch = workspace.edit_paragraph(_lib_dir(), book_id, chapter_id, para_id, body.get("dst", ""))
        except (FileNotFoundError, ValueError, KeyError) as err:
            raise ApiError(400, str(err), "edit_failed")
        return {"chapter": ch}

    # ── 術語表與高頻專名 ──
    @router.get("/books/{book_id}/glossary")
    def api_glossary_get(book_id: str):
        bdir = workspace.safe_book_dir(_lib_dir(), book_id)
        entries = glossary.load(bdir)
        return {"entries": entries, "tsv": glossary.to_tsv(entries)}

    @router.put("/books/{book_id}/glossary")
    def api_glossary_put(book_id: str, body: dict = Body(...)):
        bdir = workspace.safe_book_dir(_lib_dir(), book_id)
        entries = glossary.parse(body.get("tsv") or "") if "tsv" in body else (body.get("entries") or [])
        saved = glossary.save(bdir, entries)
        return {"entries": saved, "tsv": glossary.to_tsv(saved)}

    @router.post("/books/{book_id}/glossary/import-json")
    async def api_glossary_import_json(
        book_id: str, request: Request, merge: bool = Query(True), convert_tw: bool = Query(True)
    ):
        meta = workspace.load_book(_lib_dir(), book_id)
        bdir = workspace.safe_book_dir(_lib_dir(), book_id)
        raw = await request.body()
        if not raw:
            raise ApiError(400, "上傳的 JSON 檔案為空", "empty_file")
        opencc_mode = "s2twp" if (convert_tw and meta.get("target_lang") == "zh-TW") else None
        try:
            incoming = glossary.parse_json(ingest.decode_text_bytes(raw), opencc_mode=opencc_mode)
        except ValueError as err:
            raise ApiError(400, str(err), "invalid_json")
        if merge:
            merged = {e["src"]: e for e in glossary.load(bdir)}
            for e in incoming:
                merged[e["src"]] = e
            final_entries = list(merged.values())
        else:
            final_entries = incoming
        saved = glossary.save(bdir, final_entries)
        return {"imported": len(incoming), "entries": saved, "tsv": glossary.to_tsv(saved)}

    @router.get("/books/{book_id}/glossary/export")
    def api_glossary_export(book_id: str, fmt: str = Query("novelia")):
        meta = workspace.load_book(_lib_dir(), book_id)
        bdir = workspace.safe_book_dir(_lib_dir(), book_id)
        entries = glossary.load(bdir)
        base_name = export._safe_filename(meta.get("title_trans") or meta.get("title") or book_id, "")
        fmt = fmt.lower().strip()
        if fmt == "novelia":
            payload = glossary.to_novelia_json(entries).encode("utf-8")
            fname, media = base_name + "_novelia_glossary.json", "application/json; charset=utf-8"
        elif fmt == "multilang":
            payload = glossary.to_multilang_json(
                entries,
                direction=meta.get("direction") or "",
                source_lang=meta.get("source_lang") or "",
                target_lang=meta.get("target_lang") or "",
                title=meta.get("title") or "",
            ).encode("utf-8")
            fname, media = base_name + "_glossary_v1.json", "application/json; charset=utf-8"
        else:
            payload = glossary.to_tsv(entries).encode("utf-8")
            fname, media = base_name + "_glossary.tsv", "text/tab-separated-values; charset=utf-8"
        return Response(content=payload, media_type=media, headers={"Content-Disposition": "attachment; filename*=UTF-8''%s" % quote(fname)})

    @router.get("/books/{book_id}/terms/local")
    def api_terms_local(book_id: str, min_count: int = Query(2), limit: int = Query(120)):
        try:
            return terms.extract_local_terms(_lib_dir(), book_id, min_count=min_count, limit=limit)
        except (FileNotFoundError, ValueError) as err:
            raise ApiError(400, str(err), "terms_failed")

    @router.get("/books/{book_id}/terms/from-ns")
    def api_terms_from_ns(book_id: str):
        try:
            meta = workspace.load_book(_lib_dir(), book_id)
            bdir = workspace.safe_book_dir(_lib_dir(), book_id)
        except (FileNotFoundError, ValueError) as err:
            raise ApiError(404, str(err), "not_found")
        ns_book_id = str(meta.get("ns_book_id") or "").strip()
        if not ns_book_id or not get_ns_book_dir:
            return {"ns_book_id": "", "terms": []}
        try:
            src_dir = Path(get_ns_book_dir(ns_book_id)).resolve()
        except Exception:
            return {"ns_book_id": ns_book_id, "terms": []}
        if not src_dir.is_dir():
            return {"ns_book_id": ns_book_id, "terms": []}

        # 讀取譯書所有章節原文以統計出現次數
        full_src = []
        for item in meta.get("chapters") or []:
            try:
                ch = workspace.load_chapter(_lib_dir(), book_id, item["id"])
                full_src.append("\n".join(p.get("src") or "" for p in (ch.get("paragraphs") or [])))
            except Exception:
                continue
        corpus = "\n".join(full_src)
        existing = {e["src"]: e for e in glossary.load(bdir)}

        seen = {}
        def _add(name, kind, note=""):
            nm = str(name or "").strip()
            if not nm or nm in seen:
                return
            ex = existing.get(nm) or {}
            ex_dst = str(ex.get("dst") or "").strip()
            if ex_dst in glossary.CATEGORY_WORDS:
                ex_dst = ""
            seen[nm] = {
                "src": nm,
                "kind": kind,
                "count": corpus.count(nm) if corpus else 0,
                "existing_dst": ex_dst,
                "existing_note": ex.get("note") or note or kind,
            }

        bible_dir = src_dir / "bible"
        for sub, kind in (("characters", "角色"), ("factions", "勢力"), ("world", "世界觀")):
            d = bible_dir / sub
            if not d.is_dir():
                continue
            for p in sorted(d.glob("*.md")):
                if p.name.startswith("_"):
                    continue
                _add(p.stem, kind, kind)

        gloss_md = bible_dir / "glossary.md"
        if gloss_md.is_file():
            for raw in gloss_md.read_text(encoding="utf-8-sig").splitlines():
                line = raw.strip()
                if not line.startswith("|") or not line.endswith("|"):
                    continue
                cells = [c.strip() for c in line.strip("|").split("|")]
                if not cells or all(all(ch in "-: " for ch in c) for c in cells if c):
                    continue
                first = cells[0]
                if not first or first in ("名詞", "術語", "原文", "名稱", "詞條", "Term", "Name", "用語"):
                    continue
                note = " / ".join(c for c in cells[1:3] if c and c != "-")
                _add(first, "名詞表", note[:120])

        rows = sorted(seen.values(), key=lambda x: (-x["count"], x["kind"], x["src"]))
        return {"ns_book_id": ns_book_id, "terms": rows}

    @router.get("/books/{book_id}/bible")
    def api_bible_list(book_id: str):
        try:
            meta = workspace.load_book(_lib_dir(), book_id)
            bdir = workspace.safe_book_dir(_lib_dir(), book_id)
        except (FileNotFoundError, ValueError) as err:
            raise ApiError(404, str(err), "not_found")
        idx_file = bdir / "bible_docs" / "index.json"
        if not idx_file.is_file() and meta.get("ns_book_id") and get_ns_book_dir:
            try:
                src_dir = Path(get_ns_book_dir(meta["ns_book_id"])).resolve()
                if src_dir.is_dir():
                    _sync_ns_bible_docs(src_dir, bdir)
            except Exception:
                pass
        docs = []
        if idx_file.is_file():
            try:
                docs = json.loads(idx_file.read_text(encoding="utf-8")).get("docs") or []
            except Exception:
                docs = []
        return {"ns_book_id": meta.get("ns_book_id") or "", "docs": docs}

    @router.get("/books/{book_id}/bible/{doc_id}")
    def api_bible_get(book_id: str, doc_id: str):
        try:
            bdir = workspace.safe_book_dir(_lib_dir(), book_id)
        except (FileNotFoundError, ValueError) as err:
            raise ApiError(404, str(err), "not_found")
        if not doc_id.startswith("doc-") or "/" in doc_id or "\\" in doc_id or ".." in doc_id:
            raise ApiError(400, "無效的設定檔 ID", "bad_doc_id")
        p = bdir / "bible_docs" / (doc_id + ".json")
        if not p.is_file():
            raise ApiError(404, "找不到設定檔", "not_found")
        return {"doc": json.loads(p.read_text(encoding="utf-8"))}

    @router.post("/books/{book_id}/bible/translate")
    def api_bible_translate(book_id: str, body: dict = Body(default={})):
        try:
            meta = workspace.load_book(_lib_dir(), book_id)
            bdir = workspace.safe_book_dir(_lib_dir(), book_id)
        except (FileNotFoundError, ValueError) as err:
            raise ApiError(404, str(err), "not_found")
        doc_id = str((body or {}).get("doc_id") or "").strip() or None
        force = bool((body or {}).get("force"))
        provider_id = (body or {}).get("provider_id") or None
        idx_file = bdir / "bible_docs" / "index.json"
        if not idx_file.is_file():
            raise ApiError(400, "此書尚未同步設定集", "no_bible")
        idx_data = json.loads(idx_file.read_text(encoding="utf-8"))
        docs = idx_data.get("docs") or []
        targets = [d for d in docs if (d["id"] == doc_id if doc_id else (force or not d.get("translated")))]
        if not targets:
            raise ApiError(400, "沒有需要翻譯的設定檔", "nothing_to_translate")

        def _work(job):
            cfg = _cfg()
            direction = meta.get("direction") or "zh->ja"
            prov = llm.find_provider(cfg, provider_id=provider_id, direction=direction)
            llama_mgr.ensure_started_for_url(
                cfg, prov.get("base_url") or "", models_dir=models_dir, model_path_override=prov.get("_model_path")
            )
            gloss_entries = glossary.load(bdir)
            chunk_chars = int((cfg.get("translation") or {}).get("chunk_chars", 1400))
            done_docs = 0
            for d_idx, item in enumerate(targets, start=1):
                if _check_stop(job):
                    raise JobStopped()
                p_file = bdir / "bible_docs" / (item["id"] + ".json")
                if not p_file.is_file():
                    continue
                doc = json.loads(p_file.read_text(encoding="utf-8"))
                paras = doc.get("paragraphs") or []
                pending = [i for i, p in enumerate(paras) if force or not str(p.get("dst") or "").strip()]
                job.set(phase="streaming", progress=(d_idx - 1, len(targets)), note="翻譯設定集：%s（%d/%d）" % (doc.get("title"), d_idx, len(targets)))
                if pending:
                    to_run = [paras[i] for i in pending]
                    chunks = translator._make_chunks(to_run, chunk_chars)
                    offset = 0
                    for ch_paras in chunks:
                        if _check_stop(job):
                            raise JobStopped()
                        src_list = [x["src"] for x in ch_paras]
                        dst_list = translator.translate_chunk(src_list, direction, prov, cfg, gloss_entries, [], root=root)
                        for k, dst in enumerate(dst_list):
                            paras[pending[offset + k]]["dst"] = dst
                        offset += len(ch_paras)
                doc["paragraphs"] = paras
                doc["translated"] = bool(paras) and all(str(p.get("dst") or "").strip() for p in paras)
                workspace.write_json_atomic(p_file, doc)
                for d_meta in docs:
                    if d_meta["id"] == item["id"]:
                        d_meta["translated"] = doc["translated"]
                workspace.write_json_atomic(idx_file, {"docs": docs})
                done_docs += 1
            job.set(phase="idle", progress=(len(targets), len(targets)), note="設定集翻譯完成（%d 篇）" % done_docs)
            return {"book_id": book_id, "done": done_docs}

        title = "翻譯設定集：%s" % (targets[0]["title"] if len(targets) == 1 else ("%s（%d 篇）" % (meta.get("title") or book_id, len(targets))))
        return runner.start(_work, kind="bible", title=title).summary()

    @router.post("/books/{book_id}/terms/translate")
    def api_terms_translate(book_id: str, body: dict = Body(...)):
        term_list = body.get("terms") or []
        if not isinstance(term_list, list) or not term_list:
            raise ApiError(400, "請提供要翻譯的名詞清單", "empty_terms")
        try:
            return terms.translate_term_list(
                _lib_dir(), book_id, term_list, _cfg(),
                provider_id=body.get("provider_id") or None, root=root, models_dir=models_dir,
            )
        except (FileNotFoundError, ValueError, llm.LLMError, llama_mgr.LlamaError) as err:
            raise ApiError(400, str(err), "terms_translate_failed")

    @router.post("/books/{book_id}/terms/ai")
    def api_terms_ai(book_id: str, body: dict = Body(default={})):
        meta = workspace.load_book(_lib_dir(), book_id)
        max_chapters = int((body or {}).get("max_chapters") or 5)
        provider_id = (body or {}).get("provider_id") or None

        def _work(job):
            cfg = _cfg()
            job.set(phase="starting", note="AI 專有名詞抽詞：《%s》" % meta.get("title", book_id))
            try:
                res = terms.extract_ai_terms(
                    _lib_dir(), book_id, cfg, max_chapters=max_chapters, provider_id=provider_id,
                    root=root, models_dir=models_dir,
                    on_progress=lambda d, t, n: job.set(phase="streaming", progress=(d, max(1, t)), note=n),
                    cancel_check=lambda: _check_stop(job),
                )
            except (JobStopped, InterruptedError):
                raise JobStopped()
            except Exception as err:
                raise JobError(str(err))
            res["book_id"] = book_id
            job.set(phase="idle", note="AI 抽詞完成（%d 個名詞）" % len(res.get("terms") or []))
            return res

        return runner.start(_work, kind="terms", title="AI 抽詞：《%s》" % (meta.get("title") or book_id)).summary()

    def _check_stop(job):
        try:
            job.checkpoint()
            return False
        except JobStopped:
            return True

    # ── 翻譯與重翻任務 ──
    @router.post("/books/{book_id}/translate")
    def api_book_translate(book_id: str, body: dict = Body(default={})):
        meta = workspace.load_book(_lib_dir(), book_id)
        chapter_ids = (body or {}).get("chapter_ids") or None
        provider_id = (body or {}).get("provider_id") or None
        force = bool((body or {}).get("force", False))

        def _work(job):
            cfg = _cfg()
            job.set(phase="starting", note="準備翻譯：《%s》" % meta.get("title", book_id))
            try:
                res = translator.translate_book(
                    _lib_dir(), book_id, cfg, chapter_ids=chapter_ids, provider_id=provider_id,
                    force=force, root=root, models_dir=models_dir,
                    on_progress=lambda d, t, n: job.set(phase="streaming", progress=(d, max(1, t)), note=n),
                    cancel_check=lambda: _check_stop(job),
                )
            except (JobStopped, InterruptedError):
                raise JobStopped()
            except Exception as err:
                raise JobError(str(err))
            job.set(phase="idle", note="翻譯完成（%d/%d 章）" % (res["translated"], res["total"]))
            return res

        return runner.start(_work, kind="translate", title="翻譯《%s》" % (meta.get("title") or book_id)).summary()

    @router.post("/books/{book_id}/chapters/{chapter_id}/retranslate-paragraphs")
    def api_retranslate_paragraphs(book_id: str, chapter_id: str, body: dict = Body(...)):
        para_ids = body.get("para_ids") or []
        if not isinstance(para_ids, list) or not para_ids:
            raise ApiError(400, "請至少勾選一個段落", "empty_para_ids")
        meta = workspace.load_book(_lib_dir(), book_id)
        provider_id = body.get("provider_id") or None

        def _work(job):
            cfg = _cfg()
            job.set(phase="starting", note="重翻已選段落（%d 段）" % len(para_ids))
            try:
                res = translator.retranslate_paragraphs(
                    _lib_dir(), book_id, chapter_id, para_ids, cfg, provider_id=provider_id,
                    root=root, models_dir=models_dir,
                    on_progress=lambda d, t, n: job.set(phase="streaming", progress=(d, max(1, t)), note=n),
                    cancel_check=lambda: _check_stop(job),
                )
            except (JobStopped, InterruptedError):
                raise JobStopped()
            except Exception as err:
                raise JobError(str(err))
            job.set(phase="idle", note="已重翻 %d 段" % res["updated_paragraphs"])
            return {"book_id": book_id, "chapter_id": chapter_id, "updated_paragraphs": res["updated_paragraphs"]}

        return runner.start(_work, kind="retranslate_paras", title="重翻《%s》已選段落" % (meta.get("title") or book_id)).summary()

    @router.post("/books/{book_id}/retranslate-by-terms")
    def api_retranslate_by_terms(book_id: str, body: dict = Body(default={})):
        meta = workspace.load_book(_lib_dir(), book_id)
        term_srcs = (body or {}).get("term_srcs") or None
        only_missing_dst = (body or {}).get("only_missing_dst", True)
        provider_id = (body or {}).get("provider_id") or None

        def _work(job):
            cfg = _cfg()
            job.set(phase="starting", note="掃描含術語段落…")
            try:
                res = translator.retranslate_by_terms(
                    _lib_dir(), book_id, cfg, term_srcs=term_srcs, only_missing_dst=bool(only_missing_dst),
                    provider_id=provider_id, root=root, models_dir=models_dir,
                    on_progress=lambda d, t, n: job.set(phase="streaming", progress=(d, max(1, t)), note=n),
                    cancel_check=lambda: _check_stop(job),
                )
            except (JobStopped, InterruptedError):
                raise JobStopped()
            except Exception as err:
                raise JobError(str(err))
            job.set(phase="idle", note="術語重翻完成（%d 章 / %d 段）" % (res["chapters_updated"], res["paragraphs_updated"]))
            return res

        return runner.start(_work, kind="retranslate_terms", title="術語重翻：《%s》" % (meta.get("title") or book_id)).summary()

    # ── 匯出 ──
    @router.get("/books/{book_id}/export")
    def api_book_export(book_id: str, fmt: str = Query("epub"), mode: str = Query("bilingual")):
        fmt, mode = fmt.lower().strip(), mode.lower().strip()
        try:
            if fmt == "epub":
                filename, payload = export.export_epub(_lib_dir(), book_id, mode=mode)
                media = "application/epub+zip"
            elif fmt == "txt":
                filename, payload = export.export_txt(_lib_dir(), book_id, mode=mode)
                media = "text/plain; charset=utf-8"
            else:
                raise ApiError(400, "fmt 必須是 epub 或 txt", "invalid_fmt")
        except (FileNotFoundError, ValueError) as err:
            raise ApiError(400, str(err), "export_failed")
        return Response(content=payload, media_type=media, headers={"Content-Disposition": "attachment; filename*=UTF-8''%s" % quote(filename)})

    # ── 設定、金鑰、llama-server 與模型下載 ──
    @router.get("/settings")
    def api_settings_get():
        cfg = _cfg()
        return {
            "config": {k: v for k, v in cfg.items() if not str(k).startswith("_")},
            "keys": _key_status(cfg),
            "llama": llama_mgr.status(cfg, models_dir),
        }

    @router.put("/settings")
    def api_settings_put(body: dict = Body(...)):
        try:
            saved = _save_cfg(body)
        except ValueError as err:
            raise ApiError(400, str(err), "invalid_settings")
        return {
            "config": {k: v for k, v in saved.items() if not str(k).startswith("_")},
            "keys": _key_status(saved),
            "llama": llama_mgr.status(saved, models_dir),
        }

    @router.post("/settings/key")
    def api_settings_key_set(body: dict = Body(...)):
        env_name = str(body.get("key_env") or "").strip()
        account = str(body.get("account") or "").strip()
        secret = str(body.get("secret") or "").strip()
        if not secret:
            raise ApiError(400, "金鑰不能空白", "empty_key")
        if body.get("storage") == "keyring" and account:
            settings.keyring_set(account, secret)
        elif env_name:
            settings.save_dotenv_key(root, env_name, secret)
        else:
            raise ApiError(400, "缺少 key_env 或 account", "missing_target")
        return {"keys": _key_status(_cfg())}

    @router.get("/llama/status")
    def api_llama_status():
        return llama_mgr.status(_cfg(), models_dir)

    @router.post("/llama/start")
    def api_llama_start(body: dict = Body(default={})):
        try:
            return llama_mgr.start(_cfg(), models_dir, model_path_override=str((body or {}).get("model_path") or "").strip() or None)
        except llama_mgr.LlamaError as err:
            raise ApiError(400, str(err), "llama_error")

    @router.post("/llama/stop")
    def api_llama_stop():
        llama_mgr.stop()
        return llama_mgr.status(_cfg(), models_dir)

    @router.get("/models")
    def api_models_status():
        return models_mgr.models_status(models_dir)

    @router.post("/models/download")
    def api_models_download(body: dict = Body(...)):
        model_id = str(body.get("model_id") or "").strip()
        info = models_mgr.get_model_info(model_id)

        def _work(job):
            job.set(phase="starting", note="準備下載：%s" % info["name"])
            last_mb = {"v": -1}

            def _prog(done_b, total_b):
                dmb = int(done_b // (1024 * 1024))
                tmb = int(total_b // (1024 * 1024)) if total_b else info["size_mb"]
                if dmb != last_mb["v"]:
                    last_mb["v"] = dmb
                    pct = int(dmb * 100 / tmb) if tmb else 0
                    job.set(phase="streaming", progress=(dmb, max(1, tmb)), note="下載 %s：%d / %d MB（%d%%）" % (info["filename"], dmb, tmb, pct))

            try:
                res = models_mgr.download_model(model_id, models_dir, on_progress=_prog, should_stop=lambda: _check_stop(job))
            except (JobStopped, InterruptedError):
                raise JobStopped()
            except Exception as err:
                raise JobError(str(err))
            job.set(phase="idle", note="模型下載完成：%s" % info["filename"])
            return res

        return runner.start(_work, kind="download", title="下載模型：%s" % info["name"]).summary()

    @router.delete("/models/{model_id}")
    def api_models_delete(model_id: str):
        models_mgr.delete_model(model_id, models_dir)
        return models_mgr.models_status(models_dir)

    @router.post("/providers/test")
    def api_provider_test(body: dict = Body(default={})):
        cfg = _cfg()
        try:
            prov = llm.find_provider(cfg, provider_id=(body or {}).get("provider_id"))
            llama_mgr.ensure_started_for_url(cfg, prov.get("base_url") or "", models_dir=models_dir, model_path_override=prov.get("_model_path"))
            reply = llm.chat_complete(
                prov,
                [{"role": "system", "content": "Reply with OK only."}, {"role": "user", "content": "Say OK."}],
                root=root, max_tokens=256, timeout=30, retries=0,
            )
        except (llm.LLMError, llama_mgr.LlamaError) as err:
            raise ApiError(400, str(err), "provider_test_failed")
        return {"ok": True, "provider_id": prov.get("id"), "reply": reply[:80]}

    return router
