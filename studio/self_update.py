# -*- coding: utf-8 -*-
"""UI 一鍵更新檢查、安裝模式偵測與更新狀態輔助。

刻意不與既有的 `studio/upcheck.py`（角色提前登場／久別重逢檢查）撞名。
"""
import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request

from studio import project
from studio.version import VERSION

REPO = "yamasoo/novel-studio"
GITHUB_API = "https://api.github.com/repos/" + REPO
CACHE_REL = os.path.join(".studio", "update_cache.json")
REQUEST_REL = os.path.join(".studio", "update_request.json")
LOG_REL = os.path.join(".studio", "update.log")
CACHE_TTL_SECONDS = 6 * 3600
VALID_CHANNELS = ("stable", "dev")
DEFAULT_CHANNEL = "stable"


def normalize_channel(ch):
    s = str(ch or "").strip().lower()
    return s if s in VALID_CHANNELS else DEFAULT_CHANNEL


def is_git_repo(root):
    """是否同時具備 .git 資料夾與可用的 git 指令。"""
    return os.path.isdir(os.path.join(root, ".git")) and bool(shutil.which("git"))


def _run_git(root, args, timeout=5):
    try:
        proc = subprocess.run(
            ["git"] + list(args),
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()
    except (OSError, subprocess.SubprocessError):
        return 1, "", ""


def current_commit(root):
    if not is_git_repo(root):
        return ""
    code, out, _ = _run_git(root, ["rev-parse", "--short=7", "HEAD"])
    return out if code == 0 else ""


def current_branch(root):
    if not is_git_repo(root):
        return ""
    code, out, _ = _run_git(root, ["rev-parse", "--abbrev-ref", "HEAD"])
    return out if code == 0 else ""


def git_dirty_files(root):
    """回傳 git status --porcelain 的變更清單（空串列代表工作區乾淨）。"""
    if not is_git_repo(root):
        return []
    code, out, _ = _run_git(root, ["status", "--porcelain"])
    if code != 0 or not out:
        return []
    return [line for line in out.splitlines() if line.strip()]


def parse_semver(text):
    """解析 'v3.3.0' 或 '3.3.0' 為 (3, 3, 0)；無法解析回傳 None。"""
    m = re.match(r"^\s*v?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?\s*$", str(text or ""))
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def is_newer_version(latest, current=VERSION):
    lv = parse_semver(latest)
    cv = parse_semver(current)
    if lv is None or cv is None:
        return False
    return lv > cv


def _read_cache(root):
    p = os.path.join(root, CACHE_REL)
    if not os.path.isfile(p):
        return {}
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_cache(root, cache):
    p = os.path.join(root, CACHE_REL)
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        project.write_atomic(p, json.dumps(cache, ensure_ascii=False, indent=2))
    except OSError:
        pass


def _github_get_json(url, timeout=6):
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "NovelStudio/%s" % VERSION,
    }
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
    if token.strip():
        headers["Authorization"] = "Bearer " + token.strip()
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    return json.loads(raw)


def _git_ls_remote_fallback(root, channel):
    """GitHub API 遇 403（速率限制）時，在 Git 模式下改用 git ls-remote 查詢最新版本／commit。"""
    if not is_git_repo(root):
        return None
    if channel == "dev":
        code, out, _ = _run_git(root, ["ls-remote", "origin", "refs/heads/dev"], timeout=10)
        if code == 0 and out:
            sha = out.split()[0].strip()[:7]
            if sha:
                return {"latest_commit": sha, "release_name": "dev @ " + sha}
        return None
    code, out, _ = _run_git(root, ["ls-remote", "--tags", "--refs", "origin", "v*"], timeout=10)
    if code == 0 and out:
        tags = []
        for line in out.splitlines():
            parts = line.split()
            if len(parts) < 2 or "refs/tags/" not in parts[1]:
                continue
            tag = parts[1].split("refs/tags/", 1)[1].strip()
            sv = parse_semver(tag)
            if sv:
                tags.append((sv, tag.lstrip("v"), tag))
        if tags:
            tags.sort(key=lambda x: x[0], reverse=True)
            _, ver, tag = tags[0]
            return {"latest_version": ver, "release_name": tag}
    return None


def check_update(root, channel=DEFAULT_CHANNEL, force=False, now=None):
    """檢查 GitHub 最新版本（stable）或 dev 最新 commit（dev）。

    結果快取在 `.studio/update_cache.json`（預設 6 小時）。
    非 Git 安裝環境自動以 stable 通道檢查 Release Zipball。
    """
    now = time.time() if now is None else float(now)
    git_mode = is_git_repo(root)
    req_ch = normalize_channel(channel)
    eff_ch = req_ch if git_mode else "stable"
    cur_sha = current_commit(root)
    cur_branch = current_branch(root)
    dirty = git_dirty_files(root)

    cache = _read_cache(root)
    entry = cache.get(eff_ch) if isinstance(cache.get(eff_ch), dict) else None
    if not force and entry and (now - float(entry.get("checked_at") or 0)) < CACHE_TTL_SECONDS:
        out = dict(entry)
        out.update(
            current_version=VERSION,
            current_commit=cur_sha,
            current_branch=cur_branch,
            git_mode=git_mode,
            mode="git" if git_mode else "zip",
            channel=eff_ch,
            requested_channel=req_ch,
            dirty=bool(dirty),
            dirty_count=len(dirty),
            dirty_files=dirty[:10],
            cached=True,
        )
        # 重新比對一次（防止剛更新完還吃到舊快取）
        if eff_ch == "stable":
            out["has_update"] = is_newer_version(out.get("latest_version"), VERSION)
        else:
            latest_sha = str(out.get("latest_commit") or "")
            out["has_update"] = bool(latest_sha and cur_sha and not latest_sha.startswith(cur_sha) and not cur_sha.startswith(latest_sha))
        return out

    base = {
        "current_version": VERSION,
        "current_commit": cur_sha,
        "current_branch": cur_branch,
        "git_mode": git_mode,
        "mode": "git" if git_mode else "zip",
        "channel": eff_ch,
        "requested_channel": req_ch,
        "dirty": bool(dirty),
        "dirty_count": len(dirty),
        "dirty_files": dirty[:10],
        "checked_at": now,
        "cached": False,
        "has_update": False,
        "latest_version": "",
        "latest_commit": "",
        "release_name": "",
        "changelog": "",
        "published_at": "",
        "html_url": "",
        "zipball_url": "",
        "error": "",
    }

    try:
        if eff_ch == "stable":
            data = _github_get_json(GITHUB_API + "/releases/latest")
            tag = str(data.get("tag_name") or "").strip()
            ver = tag[1:] if tag.startswith("v") else tag
            base.update(
                latest_version=ver,
                release_name=str(data.get("name") or tag).strip(),
                changelog=str(data.get("body") or "").strip(),
                published_at=str(data.get("published_at") or "").strip(),
                html_url=str(data.get("html_url") or "").strip(),
                zipball_url=str(data.get("zipball_url") or "").strip(),
                has_update=is_newer_version(ver, VERSION),
            )
        else:
            data = _github_get_json(GITHUB_API + "/commits/dev")
            sha = str(data.get("sha") or "").strip()
            short_sha = sha[:7]
            commit_obj = data.get("commit") or {}
            msg = str(commit_obj.get("message") or "").strip()
            author_obj = commit_obj.get("committer") or commit_obj.get("author") or {}
            base.update(
                latest_commit=short_sha,
                release_name="dev @ " + short_sha,
                changelog=msg,
                published_at=str(author_obj.get("date") or "").strip(),
                html_url=str(data.get("html_url") or "").strip(),
                has_update=bool(short_sha and cur_sha and short_sha != cur_sha),
            )
    except urllib.error.HTTPError as e:
        if e.code == 403 and git_mode:
            fb = _git_ls_remote_fallback(root, eff_ch)
            if fb:
                base.update(fb)
                if eff_ch == "stable":
                    base["has_update"] = is_newer_version(base.get("latest_version"), VERSION)
                else:
                    latest_sha = str(base.get("latest_commit") or "")
                    base["has_update"] = bool(latest_sha and cur_sha and latest_sha != cur_sha)
                base["error"] = ""
            else:
                remaining = e.headers.get("X-RateLimit-Remaining") if e.headers else None
                base["error"] = (
                    "GitHub API 已達速率限制（HTTP 403），請稍後再試或設定 GITHUB_TOKEN。"
                    if remaining == "0" else "GitHub 回應錯誤（HTTP 403）"
                )
        else:
            remaining = e.headers.get("X-RateLimit-Remaining") if e.headers else None
            base["error"] = (
                "GitHub API 已達速率限制（HTTP 403），請稍後再試或設定 GITHUB_TOKEN。"
                if (e.code == 403 and remaining == "0") else "GitHub 回應錯誤（HTTP %d）" % e.code
            )
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        base["error"] = "無法連線至 GitHub 檢查更新：%s" % e

    # 沒錯誤才寫入快取，避免暫時斷線卡住 6 小時
    if not base["error"]:
        cache[eff_ch] = {
            k: base[k]
            for k in ("checked_at", "latest_version", "latest_commit", "release_name",
                      "changelog", "published_at", "html_url", "zipball_url")
        }
        _write_cache(root, cache)
    return base


def write_update_request(root, channel="stable", mode="git"):
    p = os.path.join(root, REQUEST_REL)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    payload = {
        "channel": normalize_channel(channel),
        "mode": "git" if mode == "git" else "zip",
        "from_version": VERSION,
        "requested_at": time.time(),
    }
    project.write_atomic(p, json.dumps(payload, ensure_ascii=False, indent=2))
    return p


def read_update_log_tail(root, max_lines=80):
    p = os.path.join(root, LOG_REL)
    if not os.path.isfile(p):
        return ""
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        return "".join(lines[-max_lines:])
    except OSError:
        return ""
