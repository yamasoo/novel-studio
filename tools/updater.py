# -*- coding: utf-8 -*-
"""Novel Studio 外部更新腳本（僅使用 Python 標準庫）。

由 start.bat / start.sh 在主程式以 Exit Code 42 結束後呼叫：
  1. 依 .studio/update_request.json（或 --channel）決定 stable / dev 通道。
  2. Git 模式：檢查工作區乾淨後執行 git fetch + git pull --ff-only。
  3. Zip 模式：下載最新 GitHub Release zipball，依排除清單安全覆蓋（絕不碰 .studio/、.env、.venv、設定檔）。
  4. 比對 requirements.txt SHA-256，有變動才呼叫 pip install。
  5. 所有紀錄附加寫入 .studio/update.log。
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = "yamasoo/novel-studio"
GITHUB_API = "https://api.github.com/repos/" + REPO
REQUEST_PATH = os.path.join(ROOT, ".studio", "update_request.json")
LOG_PATH = os.path.join(ROOT, ".studio", "update.log")
REQ_FILE = os.path.join(ROOT, "requirements.txt")

# Zipball 覆蓋時嚴格排除的頂層目錄與檔名（避免覆蓋環境、金鑰、設定與 .studio/ 備份）
EXCLUDE_TOP_DIRS = {".git", ".venv", "venv", ".studio", "models", "__pycache__", ".pytest_cache", ".ruff_cache", ".cache"}
EXCLUDE_FILES = {"config.json", "secrets.json", "llama_hub.json", "ntrans.config.json", "picwrite.config.json"}
EXCLUDE_SUFFIXES = (".bak", ".pyc")


def log(msg):
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    line = "[%s] %s" % (ts, msg)
    print(line, flush=True)
    try:
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def sha256_file(path):
    if not os.path.isfile(path):
        return ""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def is_git_repo():
    return os.path.isdir(os.path.join(ROOT, ".git")) and bool(shutil.which("git"))


def run_cmd(args, cwd=ROOT):
    log("$ " + " ".join(args))
    proc = subprocess.run(
        args,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.stdout.strip():
        for line in proc.stdout.strip().splitlines():
            log("  " + line)
    if proc.stderr.strip():
        for line in proc.stderr.strip().splitlines():
            log("  " + line)
    return proc.returncode, proc.stdout, proc.stderr


def load_request():
    if not os.path.isfile(REQUEST_PATH):
        return {}
    try:
        with open(REQUEST_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def remove_request():
    try:
        if os.path.isfile(REQUEST_PATH):
            os.remove(REQUEST_PATH)
    except OSError:
        pass


def should_exclude(rel_parts):
    if not rel_parts:
        return True
    top = rel_parts[0]
    if top in EXCLUDE_TOP_DIRS:
        return True
    if top == ".env" or top.startswith(".env."):
        return True
    if len(rel_parts) == 1 and top in EXCLUDE_FILES:
        return True
    if any(p == "__pycache__" for p in rel_parts):
        return True
    if rel_parts[-1].endswith(EXCLUDE_SUFFIXES):
        return True
    return False


def update_via_git(channel):
    branch = "dev" if channel == "dev" else "main"
    code, out, _ = run_cmd(["git", "status", "--porcelain"])
    if code != 0:
        log("ERROR: git status failed.")
        return False
    if out.strip():
        log("ERROR: Local uncommitted changes detected. Aborting update to protect your files.")
        return False
    code, _, _ = run_cmd(["git", "fetch", "origin", branch])
    if code != 0:
        log("ERROR: git fetch origin %s failed." % branch)
        return False
    code, _, _ = run_cmd(["git", "pull", "--ff-only", "origin", branch])
    if code != 0:
        log("ERROR: git pull --ff-only origin %s failed. Manual merge may be required." % branch)
        return False
    return True


def _download_file(url, dst_path):
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "NovelStudio-Updater",
        },
    )
    with urllib.request.urlopen(req, timeout=60) as resp, open(dst_path, "wb") as out:
        shutil.copyfileobj(resp, out)


def update_via_zip():
    log("Fetching latest release metadata from GitHub...")
    req = urllib.request.Request(
        GITHUB_API + "/releases/latest",
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "NovelStudio-Updater",
        },
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        meta = json.loads(resp.read().decode("utf-8", errors="replace"))
    zip_url = str(meta.get("zipball_url") or "").strip()
    tag = str(meta.get("tag_name") or "").strip()
    if not zip_url:
        log("ERROR: No zipball_url found in latest release metadata.")
        return False
    log("Downloading release %s..." % (tag or "latest"))

    with tempfile.TemporaryDirectory(prefix="ns_update_") as tmpdir:
        zip_path = os.path.join(tmpdir, "release.zip")
        _download_file(zip_url, zip_path)
        extract_dir = os.path.join(tmpdir, "extracted")
        os.makedirs(extract_dir, exist_ok=True)
        with zipfile.ZipFile(zip_path, "r") as zf:
            # 防止 zip-slip 路徑穿越
            base_abs = os.path.abspath(extract_dir)
            for member in zf.infolist():
                target = os.path.abspath(os.path.join(extract_dir, member.filename))
                if not target.startswith(base_abs + os.sep) and target != base_abs:
                    log("ERROR: Unsafe path in archive: %s" % member.filename)
                    return False
            zf.extractall(extract_dir)

        entries = [os.path.join(extract_dir, n) for n in os.listdir(extract_dir)]
        src_root = entries[0] if len(entries) == 1 and os.path.isdir(entries[0]) else extract_dir

        copied = 0
        skipped = 0
        root_abs = os.path.abspath(ROOT)
        for cur, dirs, files in os.walk(src_root):
            rel_dir = os.path.relpath(cur, src_root)
            rel_parts = [] if rel_dir == "." else rel_dir.replace("\\", "/").split("/")
            if rel_parts and should_exclude(rel_parts):
                dirs[:] = []
                skipped += len(files)
                continue
            dirs[:] = [d for d in dirs if not should_exclude(rel_parts + [d])]
            for fname in files:
                parts = rel_parts + [fname]
                if should_exclude(parts):
                    skipped += 1
                    continue
                src_f = os.path.join(cur, fname)
                dst_f = os.path.abspath(os.path.join(ROOT, *parts))
                if not dst_f.startswith(root_abs + os.sep):
                    continue
                os.makedirs(os.path.dirname(dst_f), exist_ok=True)
                tmp_dst = dst_f + ".ns_tmp"
                shutil.copy2(src_f, tmp_dst)
                os.replace(tmp_dst, dst_f)
                copied += 1
        log("Zipball update applied: %d file(s) updated, %d excluded." % (copied, skipped))
    return True


def sync_requirements(before_hash):
    after_hash = sha256_file(REQ_FILE)
    if after_hash == before_hash:
        log("requirements.txt unchanged; skipping pip install.")
        return True
    log("requirements.txt changed; running pip install -r requirements.txt...")
    code, _, _ = run_cmd([sys.executable, "-m", "pip", "install", "-r", REQ_FILE])
    if code != 0:
        log("ERROR: pip install failed.")
        return False
    # 同步更新 start.bat / start.sh 的 requirements.installed 標記
    venv_dir = os.path.dirname(os.path.dirname(sys.executable))
    stamp = os.path.join(venv_dir, "requirements.installed")
    if os.path.isdir(venv_dir) and os.path.isfile(REQ_FILE):
        try:
            shutil.copyfile(REQ_FILE, stamp)
        except OSError:
            pass
    return True


def main():
    parser = argparse.ArgumentParser(description="Novel Studio updater")
    parser.add_argument("--channel", choices=("stable", "dev"), default="")
    args = parser.parse_args()

    req = load_request()
    channel = args.channel or str(req.get("channel") or "stable").strip().lower()
    if channel not in ("stable", "dev"):
        channel = "stable"

    use_git = is_git_repo()
    log("=== Novel Studio updater started (mode=%s, channel=%s) ===" % ("git" if use_git else "zip", channel))

    before_hash = sha256_file(REQ_FILE)
    try:
        ok = update_via_git(channel) if use_git else update_via_zip()
        if not ok:
            log("=== Updater failed. See %s ===" % LOG_PATH)
            return 1
        if not sync_requirements(before_hash):
            log("=== Updater failed during pip install. See %s ===" % LOG_PATH)
            return 1
    except Exception as e:
        log("ERROR: Unexpected exception: %s" % e)
        log("=== Updater failed. See %s ===" % LOG_PATH)
        return 1
    finally:
        remove_request()

    log("=== Update completed successfully. Restarting app.py... ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
