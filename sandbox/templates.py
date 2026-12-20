# -*- coding: utf-8 -*-
"""場景沙盒 Markdown Prompt 模板庫管理。

內建預設模板位於 `sandbox/templates/*.md`；
使用者工作區模板位於 `<書庫>/_sandbox/_templates/*.md`（可直接用編輯器或 UI 新增／修改）。
"""
import os
import re
from pathlib import Path

from studio import project

from . import workspace

BUILTIN_DIR = Path(__file__).resolve().parent / "templates"
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def user_templates_dir(library_dir: str, create: bool = False) -> Path:
    root = Path(workspace.sandbox_root(library_dir, create=create))
    d = root / "_templates"
    if create:
        d.mkdir(parents=True, exist_ok=True)
    return d


def ensure_seeded(library_dir: str) -> Path:
    """若工作區尚未有某個內建 .md 模板，則複製一份過去（絕不覆蓋使用者已修改的檔案）。"""
    udir = user_templates_dir(library_dir, create=True)
    if BUILTIN_DIR.is_dir():
        for src in sorted(BUILTIN_DIR.glob("*.md")):
            dst = udir / src.name
            if not dst.exists():
                project.write_atomic(str(dst), src.read_text(encoding="utf-8"))
    return udir


def _parse_template_file(path: Path, is_builtin: bool = False) -> dict:
    raw = project.read_text(str(path))
    fm, body = project.split_frontmatter(raw)
    fm = fm if isinstance(fm, dict) else {}
    tid = path.stem
    return {
        "id": tid,
        "filename": path.name,
        "name": str(fm.get("name") or tid).strip(),
        "category": str(fm.get("category") or "自訂").strip(),
        "description": str(fm.get("description") or "").strip(),
        "genres": fm.get("genres") if isinstance(fm.get("genres"), list) else [],
        "raw": raw,
        "body": (body or "").strip(),
        "builtin": is_builtin,
    }


def list_templates(library_dir: str) -> list[dict]:
    """回傳所有可用的 .md Prompt 模板（優先使用工作區版本，確保使用者修改立即生效）。"""
    items = []
    seen = set()
    if str(library_dir or "").strip():
        udir = ensure_seeded(library_dir)
        for p in sorted(udir.glob("*.md")):
            t = _parse_template_file(p, is_builtin=(BUILTIN_DIR / p.name).is_file())
            items.append(t)
            seen.add(t["id"])
    if BUILTIN_DIR.is_dir():
        for p in sorted(BUILTIN_DIR.glob("*.md")):
            if p.stem in seen:
                continue
            items.append(_parse_template_file(p, is_builtin=True))
    return items


def get_template(library_dir: str, template_id: str) -> dict:
    tid = str(template_id or "").strip()
    if tid.endswith(".md"):
        tid = tid[:-3]
    if not _SAFE_NAME_RE.match(tid):
        raise workspace.SandboxError("無效的模板名稱：%s" % template_id)
    if str(library_dir or "").strip():
        udir = ensure_seeded(library_dir)
        p = udir / (tid + ".md")
        if p.is_file():
            return _parse_template_file(p, is_builtin=(BUILTIN_DIR / p.name).is_file())
    bp = BUILTIN_DIR / (tid + ".md")
    if bp.is_file():
        return _parse_template_file(bp, is_builtin=True)
    raise workspace.SandboxError("找不到模板：%s" % tid)


def save_template(library_dir: str, template_id: str, content: str) -> dict:
    tid = str(template_id or "").strip()
    if tid.endswith(".md"):
        tid = tid[:-3]
    if not _SAFE_NAME_RE.match(tid):
        raise workspace.SandboxError("模板 ID 僅允許英數字、底線與連字號：%s" % template_id)
    udir = ensure_seeded(library_dir)
    path = udir / (tid + ".md")
    text = str(content or "")
    if not text.strip():
        raise workspace.SandboxError("模板內容不能空白。")
    project.write_atomic(str(path), text.rstrip() + "\n")
    return _parse_template_file(path, is_builtin=(BUILTIN_DIR / path.name).is_file())


def delete_template(library_dir: str, template_id: str) -> dict:
    tid = str(template_id or "").strip()
    if tid.endswith(".md"):
        tid = tid[:-3]
    if not _SAFE_NAME_RE.match(tid):
        raise workspace.SandboxError("無效的模板名稱：%s" % template_id)
    udir = ensure_seeded(library_dir)
    p = udir / (tid + ".md")
    if p.is_file():
        os.remove(str(p))
    return {"ok": True, "id": tid}
