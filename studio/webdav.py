# -*- coding: utf-8 -*-
"""WebDAV（Koofr／InfiniCLOUD 等）推送模組：將匯出的 EPUB／TXT 以固定檔名覆蓋上傳，
讓手機閱讀軟體（如阅读 APP / Legado）能直接追更最新連載。

安全設計：
- 應用程式密碼透過 studio/providers.py 存入系統金鑰庫（Windows 認證管理員，service="novel-studio"，
  key="webdav_password"，與各 LLM API 金鑰完全獨立不衝突），不寫入書籍資料夾或 config.json。
- 傳輸強制 HTTPS（本機 127.0.0.1 / localhost 測試除外）。
"""
import base64
import os
import re
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request

from . import export as export_mod
from . import providers

SECRET_KEY = "webdav_password"
DEFAULT_URL = "https://app.koofr.net/dav/Koofr"
DEFAULT_FOLDER = "books"
_BAD_CHARS = re.compile(r'[\\/:*?"<>|\r\n\t]+')


class WebDAVError(Exception):
    pass


def normalize_folder(folder):
    raw = str(folder or "").replace("\\", "/").strip()
    parts = [p.strip() for p in raw.split("/") if p.strip() and p.strip() not in (".", "..")]
    return "/".join(parts)


def normalize_cfg(raw):
    d = raw if isinstance(raw, dict) else {}
    url = str(d.get("url") or DEFAULT_URL).strip().rstrip("/")
    username = str(d.get("username") or "").strip()
    folder = normalize_folder(d.get("folder") if "folder" in d else DEFAULT_FOLDER)
    auto_sync = bool(d.get("auto_sync"))
    auto_fmt = str(d.get("auto_format") or "epub").strip().lower()
    if auto_fmt not in ("epub", "txt"):
        auto_fmt = "epub"
    return {
        "url": url,
        "username": username,
        "folder": folder,
        "auto_sync": auto_sync,
        "auto_format": auto_fmt,
    }


def get_password(home):
    pw = providers._kr_get(SECRET_KEY)
    if pw:
        return pw
    pw = str(providers.load_secrets(home).get(SECRET_KEY) or "")
    if pw:
        return pw
    return os.environ.get("WEBDAV_PASSWORD", "")


def save_password(home, password):
    return providers.save_secret(home, SECRET_KEY, str(password or "").strip())


def public_cfg(home, cfg):
    wd = normalize_cfg((cfg or {}).get("webdav"))
    pw = get_password(home)
    return {
        **wd,
        "has_password": bool(pw),
        "store": providers.store_name(),
    }


def _validate_url(url):
    u = str(url or "").strip().rstrip("/")
    if not u:
        raise WebDAVError("請填寫 WebDAV 網址（例如 https://app.koofr.net/dav/Koofr）")
    parsed = urllib.parse.urlsplit(u)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" and host not in ("127.0.0.1", "localhost", "::1"):
        raise WebDAVError("基於安全性，WebDAV 網址必須使用 https:// 加密連線")
    return u


def _auth_header(username, password):
    token = base64.b64encode(("%s:%s" % (username, password)).encode("utf-8")).decode("ascii")
    return "Basic " + token


def _join_url(base_url, *segments):
    base = base_url.rstrip("/")
    enc = []
    for seg in segments:
        for part in str(seg or "").replace("\\", "/").split("/"):
            if part:
                enc.append(urllib.parse.quote(part, safe=""))
    return base + ("/" + "/".join(enc) if enc else "")


def _origin_of(url):
    p = urllib.parse.urlparse(url)
    scheme = (p.scheme or "").lower()
    host = (p.hostname or "").lower()
    port = p.port or (443 if scheme == "https" else (80 if scheme == "http" else None))
    return (scheme, host, port)


class _SameOriginRedirectHandler(urllib.request.HTTPRedirectHandler):
    """拒絕 WebDAV 3xx 跨源重新導向，防止 Basic Authorization 外洩。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        if _origin_of(req.full_url) != _origin_of(target):
            raise urllib.error.HTTPError(target, code, "拒絕跨源重新導向（防止帳密外洩）", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, target)


def _request(url, method, username, password, data=None, headers=None, timeout=30):
    hdrs = {"Authorization": _auth_header(username, password)}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    opener = urllib.request.build_opener(_SameOriginRedirectHandler())
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, resp.read(4096)
    except urllib.error.HTTPError as e:
        code = e.code
        try:
            body = e.read(512).decode("utf-8", errors="replace")
        except Exception:
            body = ""
        return code, body
    except OSError as e:
        raise WebDAVError("無法連線到 WebDAV 伺服器：%s" % e)


def ensure_dir(base_url, username, password, folder, timeout=20):
    folder = normalize_folder(folder)
    if not folder:
        return
    cur = []
    for part in folder.split("/"):
        cur.append(part)
        target = _join_url(base_url, *cur)
        code, _ = _request(target, "MKCOL", username, password, timeout=timeout)
        if code in (200, 201, 204, 301, 302, 405):
            continue
        if code in (401, 403):
            raise WebDAVError("WebDAV 驗證失敗（HTTP %d），請檢查帳號與應用程式密碼" % code)
        if code == 409:
            # 部分伺服器對已存在目錄回 409，改用 PROPFIND 確認
            c2, _ = _request(target, "PROPFIND", username, password, headers={"Depth": "0"}, timeout=timeout)
            if 200 <= c2 < 300:
                continue
        raise WebDAVError("建立遠端資料夾 %s 失敗（HTTP %d）" % ("/".join(cur), code))


def test_connection(base_url, username, password, folder="", timeout=15):
    u = _validate_url(base_url)
    if not username or not password:
        raise WebDAVError("請填寫帳號與應用程式密碼")
    code, _ = _request(u, "PROPFIND", username, password, headers={"Depth": "0"}, timeout=timeout)
    if code in (401, 403):
        raise WebDAVError("驗證失敗（HTTP %d）：請確認帳號與 Koofr 應用程式密碼是否正確" % code)
    if code >= 400 and code != 405:
        raise WebDAVError("WebDAV 伺服器回應 HTTP %d" % code)
    if folder:
        ensure_dir(u, username, password, folder, timeout=timeout)
    return {"ok": True, "remote_dir": normalize_folder(folder) or "/"}


def fixed_remote_name(book_dir, fmt, title=""):
    raw = str(title or "").strip() or export_mod.book_title(book_dir) or os.path.basename(os.path.abspath(book_dir))
    safe = _BAD_CHARS.sub("_", raw).strip(" .") or "novel"
    ext = ".epub" if str(fmt or "epub").lower() == "epub" else ".txt"
    return safe + ext


def upload_file(base_url, username, password, folder, remote_name, local_path, timeout=120):
    u = _validate_url(base_url)
    if not username or not password:
        raise WebDAVError("尚未設定 WebDAV 帳號或應用程式密碼")
    if not os.path.isfile(local_path):
        raise WebDAVError("找不到要上傳的檔案：%s" % local_path)
    folder = normalize_folder(folder)
    if folder:
        ensure_dir(u, username, password, folder, timeout=min(timeout, 25))
    target = _join_url(u, folder, remote_name)
    with open(local_path, "rb") as f:
        payload = f.read()
    ctype = "application/epub+zip" if remote_name.lower().endswith(".epub") else "text/plain; charset=utf-8"
    code, _ = _request(target, "PUT", username, password, data=payload,
                       headers={"Content-Type": ctype}, timeout=timeout)
    if code in (401, 403):
        raise WebDAVError("上傳驗證失敗（HTTP %d），請檢查應用程式密碼" % code)
    if not (200 <= code < 300):
        raise WebDAVError("上傳失敗（HTTP %d）" % code)
    remote_rel = (folder + "/" + remote_name) if folder else remote_name
    return {"ok": True, "remote_path": remote_rel, "size": len(payload)}


def push_export(home, cfg, book_dir, export_res, title="", fmt=None):
    if export_res["file"].lower().endswith(".html"):      # 遠端用固定檔名，推簡報會蓋掉小說檔
        raise WebDAVError("提案簡報不能推送到 WebDAV，請改用下載")
    wd = normalize_cfg((cfg or {}).get("webdav"))
    pw = get_password(home)
    local_path = export_mod.export_path(book_dir, export_res["file"])
    use_fmt = fmt or ("epub" if export_res["file"].lower().endswith(".epub") else "txt")
    remote_name = fixed_remote_name(book_dir, use_fmt, title=title)
    return upload_file(wd["url"], wd["username"], pw, wd["folder"], remote_name, local_path)


def auto_sync_book_async(home, cfg, book_dir):
    """若已開啟「定稿自動同步到 WebDAV」，在背景執行緒重新匯出並覆蓋上傳（不阻塞主流程）。"""
    wd = normalize_cfg((cfg or {}).get("webdav"))
    if not wd.get("auto_sync") or not wd.get("url") or not wd.get("username"):
        return False
    pw = get_password(home)
    if not pw:
        return False

    def _run():
        try:
            prefs = export_mod.meta(book_dir).get("prefs") or {}
            opts = {
                "format": wd["auto_format"],
                "items": ["text"],
                "title": prefs.get("title") or "",
                "author": prefs.get("author") or "",
                "title_style": prefs.get("title_style") or "auto",
                "para_style": prefs.get("para_style") or "blank",
                "encoding": prefs.get("encoding") or "utf-8",
                "vertical": bool(prefs.get("vertical")),
                "use_cover": prefs.get("use_cover", True),
                "include_illust": prefs.get("include_illust", True),
            }
            res = export_mod.export(book_dir, opts)
            push_export(home, cfg, book_dir, res, title=opts["title"], fmt=wd["auto_format"])
        except Exception as e:
            print("[novel-studio] WebDAV 自動同步失敗：%s" % e, file=sys.stderr, flush=True)

    threading.Thread(target=_run, name="webdav-auto-sync", daemon=True).start()
    return True
