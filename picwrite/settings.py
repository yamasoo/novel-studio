"""設定讀寫與金鑰管理：picwrite.config.json（不進版控），沒有就退回 config.example.json。

金鑰優先順序（與 novel-studio / ntrans 完全對齊）：
  環境變數 -> 專案根目錄 .env -> 系統金鑰庫（keyring service 'novel-studio'）-> secrets.json
絕不將金鑰寫入 picwrite.config.json。
"""
import json
import os
import re
from pathlib import Path

WRITABLE = ("providers", "default_provider", "llama", "tagger", "writing")
KEYRING_SERVICE = "novel-studio"
_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def load(path=None, root=None):
    if not path and not root:
        raise ValueError("settings.load() 需要 path 或 root")
    candidates = []
    if path:
        candidates.append(Path(path))
    if root:
        r = Path(root)
        candidates.extend([
            r / "picwrite.config.json",
            r / "picwrite" / "config.example.json",
        ])
    candidates.append(Path(__file__).resolve().parent / "config.example.json")
    for cand in candidates:
        if cand.is_file():
            data = json.loads(cand.read_text(encoding="utf-8"))
            data["_path"] = str(cand)
            return data
    raise FileNotFoundError("找不到 picwrite.config.json 或 config.example.json")


def save(data, path=None, root=None):
    if not isinstance(data, dict):
        raise ValueError("設定必須是物件")
    target = Path(path) if path else Path(root) / "picwrite.config.json"
    current = {}
    if target.is_file():
        current = json.loads(target.read_text(encoding="utf-8"))
    else:
        ex = Path(__file__).resolve().parent / "config.example.json"
        if ex.is_file():
            current = json.loads(ex.read_text(encoding="utf-8"))

    merged = {k: v for k, v in current.items() if not str(k).startswith("_")}
    extra = sorted(k for k in data if k not in WRITABLE)
    if extra:
        raise ValueError("不允許寫入這些設定鍵：%s" % "、".join(extra))
    for key, value in data.items():
        old = merged.get(key)
        merged[key] = {**old, **value} if isinstance(old, dict) and isinstance(value, dict) else value
    _validate(merged)

    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file():
        target.with_name(target.name + ".bak").write_bytes(target.read_bytes())
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, target)
    merged["_path"] = str(target)
    return merged


def _validate(cfg):
    provs = cfg.get("providers")
    if provs is not None:
        if not isinstance(provs, list) or not all(isinstance(p, dict) for p in provs):
            raise ValueError("providers 必須是物件陣列")
        ids = []
        for p in provs:
            pid = str(p.get("id") or "").strip()
            if not pid:
                raise ValueError("每個 provider 都要有 id")
            if pid in ids:
                raise ValueError("provider id 重複：%s" % pid)
            ids.append(pid)
            if not str(p.get("base_url") or "").strip():
                raise ValueError("provider %s 缺少 base_url" % pid)
        default = str(cfg.get("default_provider") or "").strip()
        if default and ids and default not in ids:
            raise ValueError("default_provider「%s」不在 providers 裡" % default)
    for key in ("llama", "tagger", "writing"):
        if key in cfg and not isinstance(cfg[key], dict):
            raise ValueError("%s 必須是物件" % key)


def load_dotenv(root):
    out = {}
    if not root:
        return out
    env_file = Path(root) / ".env"
    if not env_file.is_file():
        return out
    try:
        for raw_line in env_file.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
                v = v[1:-1]
            if k:
                out[k] = v
    except OSError:
        return {}
    return out


def save_dotenv_key(root, env_name, secret):
    if not root:
        raise ValueError("缺少專案根目錄")
    env_name = str(env_name or "").strip()
    if not _ENV_NAME_RE.match(env_name):
        raise ValueError("無效的環境變數名稱：%s" % env_name)
    secret = str(secret or "").strip()
    if not secret:
        raise ValueError("金鑰不能空白")
    if "\n" in secret or "\r" in secret:
        raise ValueError("金鑰不能包含換行字元")
    p = Path(root) / ".env"
    lines = p.read_text(encoding="utf-8-sig").splitlines() if p.is_file() else []
    encoded = json.dumps(secret, ensure_ascii=False) if any(ch in secret for ch in (" ", "#", '"', "'")) else secret
    new_line = "%s=%s" % (env_name, encoded)
    out = []
    replaced = False
    for raw in lines:
        stripped = raw.strip()
        check = stripped[7:].strip() if stripped.startswith("export ") else stripped
        if check and not check.startswith("#") and "=" in check:
            k = check.split("=", 1)[0].strip()
            if k == env_name:
                if not replaced:
                    out.append(new_line)
                    replaced = True
                continue
        out.append(raw)
    if not replaced:
        out.append(new_line)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text("\n".join(out) + "\n", encoding="utf-8")
    os.replace(tmp, p)
    return str(p)


def delete_dotenv_key(root, env_name):
    if not root:
        return False
    env_name = str(env_name or "").strip()
    p = Path(root) / ".env"
    if not p.is_file():
        return False
    lines = p.read_text(encoding="utf-8-sig").splitlines()
    out = []
    removed = False
    for raw in lines:
        stripped = raw.strip()
        check = stripped[7:].strip() if stripped.startswith("export ") else stripped
        if check and not check.startswith("#") and "=" in check:
            k = check.split("=", 1)[0].strip()
            if k == env_name:
                removed = True
                continue
        out.append(raw)
    if removed:
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(("\n".join(out) + "\n") if out else "", encoding="utf-8")
        os.replace(tmp, p)
    return removed


def load_secrets(root):
    if not root:
        return {}
    p = Path(root) / "secrets.json"
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def keyring_get(account):
    if not account:
        return ""
    try:
        import keyring
        return keyring.get_password(KEYRING_SERVICE, str(account)) or ""
    except Exception:
        return ""


def keyring_set(account, value):
    try:
        import keyring
        if value:
            keyring.set_password(KEYRING_SERVICE, str(account), value)
        else:
            try:
                keyring.delete_password(KEYRING_SERVICE, str(account))
            except Exception:
                pass
        return True
    except Exception:
        return False


def resolve_api_key(prov, root=None):
    if not isinstance(prov, dict):
        return ""
    env_name = str(prov.get("key_env") or "").strip()
    acc = str(prov.get("key_id") or prov.get("id") or "").strip()
    if env_name:
        val = os.environ.get(env_name, "").strip()
        if val:
            return val
        dotenv = load_dotenv(root)
        val = str(dotenv.get(env_name) or "").strip()
        if val:
            return val
    for candidate in (acc, env_name):
        if candidate:
            val = keyring_get(candidate).strip()
            if val:
                return val
    if acc:
        secrets = load_secrets(root)
        val = str(secrets.get(acc) or "").strip()
        if val:
            return val
    return ""


def key_status(cfg, root=None):
    rows = []
    dotenv = load_dotenv(root)
    secrets = load_secrets(root)
    for prov in cfg.get("providers") or []:
        if not isinstance(prov, dict):
            continue
        env = str(prov.get("key_env") or "").strip()
        acc = str(prov.get("key_id") or prov.get("id") or "").strip()
        from_env = bool(env and os.environ.get(env, "").strip())
        from_dotenv = bool(env and dotenv.get(env, "").strip())
        from_keyring = bool(keyring_get(acc) or (env and keyring_get(env)))
        from_secrets = bool(acc and str(secrets.get(acc) or "").strip())
        source = (
            "env" if from_env
            else "dotenv" if from_dotenv
            else "keyring" if from_keyring
            else "secrets.json" if from_secrets
            else ""
        )
        rows.append({
            "id": prov.get("id"),
            "name": prov.get("name") or prov.get("id"),
            "key_env": env,
            "configured": bool(source),
            "source": source,
        })
    return rows


def save_api_key(env_name, value, *, root=None, account=None, storage="dotenv"):
    secret = str(value or "").strip()
    if storage == "dotenv":
        if not secret:
            return delete_dotenv_key(root, env_name)
        save_dotenv_key(root, env_name, secret)
        return True
    target_acc = str(account or env_name or "").strip()
    if not target_acc:
        raise ValueError("缺少金鑰帳號名稱")
    if not keyring_set(target_acc, secret):
        raise RuntimeError("系統金鑰庫（keyring）不可用，請改存至 .env")
    return True


def public_view(cfg, root=None):
    out = {k: v for k, v in cfg.items() if not str(k).startswith("_")}
    provs = []
    for p in cfg.get("providers") or []:
        if not isinstance(p, dict):
            continue
        item = dict(p)
        item["has_key"] = bool(resolve_api_key(p, root=root))
        provs.append(item)
    out["providers"] = provs
    out["keys"] = key_status(cfg, root=root)
    return out
