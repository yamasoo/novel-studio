# -*- coding: utf-8 -*-
"""應用程式顯式上下文（AppContext）與可回收資源鎖管理器（ResourceLockManager）。

讓各 `studio/routers/*.py` 透過公開介面存取設定、任務執行器、流程管理器與共用輔助函式，
不再直接存取 `app.py` 私有成員（如 `_guard_book`、`_guard_pipeline`、`_book_list`、`_restart`）；
同時保留動態委派至 `app` 模組的特性，確保既有測試 monkeypatch `app.CONFIG` / `app.RUNNER` 完全相容。
"""
import threading
import weakref


class _LockBox:
    """可被 WeakValueDictionary 弱參考且相容 threading.Lock 介面的輕量鎖。"""
    __slots__ = ("_lock", "__weakref__")

    def __init__(self):
        self._lock = threading.Lock()

    def acquire(self, blocking=True, timeout=-1):
        return self._lock.acquire(blocking) if timeout == -1 else self._lock.acquire(blocking, timeout)

    def release(self):
        return self._lock.release()

    def locked(self):
        return self._lock.locked()

    def __enter__(self):
        self._lock.acquire()
        return self

    def __exit__(self, *args):
        self._lock.release()


class ResourceLockManager:
    """依資源鍵（例如 book:<id>、shared、ntrans:<id>、picwrite:<id>）發放非阻塞鎖。

    使用 WeakValueDictionary：沒有任何呼叫端持有該鎖時會自動回收，避免長期執行後鎖表無限膨脹。
    """

    def __init__(self):
        self._guard = threading.Lock()
        self._locks = weakref.WeakValueDictionary()

    def get(self, key):
        with self._guard:
            box = self._locks.get(key)
            if box is None:
                box = _LockBox()
                self._locks[key] = box
            return box

    def __len__(self):
        with self._guard:
            return len(self._locks)


class AppContext:
    """顯式路由上下文：提供乾淨公開方法，並在以模組模式建立時動態對應 `app` 全域狀態。"""

    def __init__(self, app_mod):
        self._mod = app_mod

    @classmethod
    def from_module(cls, app_mod):
        return cls(app_mod)

    # ── 公開輔助方法（取代原本直接存取 _APP._* 私有成員） ──
    def book_list(self):
        return self._mod._book_list()

    def guard_book(self, book_id):
        return self._mod._guard_book(book_id)

    def guard_pipeline(self, book_id):
        return self._mod._guard_pipeline(book_id)

    def request_restart(self):
        self._mod._restart["requested"] = True

    def request_update(self):
        self._mod._restart["update"] = True
        self._mod._restart["requested"] = True

    # ── 常用屬性與方法的顯式委派（動態讀取 _mod，支援測試 monkeypatch） ──
    @property
    def CONFIG(self):
        return self._mod.CONFIG

    @property
    def RUNNER(self):
        return self._mod.RUNNER

    @property
    def PIPES(self):
        return self._mod.PIPES

    @property
    def FORGE_QUEUE(self):
        return self._mod.FORGE_QUEUE

    @property
    def SERVER(self):
        return self._mod.SERVER

    @property
    def HERE(self):
        return self._mod.HERE

    @property
    def PLUGIN_DIR(self):
        return self._mod.PLUGIN_DIR

    @property
    def CONFIG_PATH(self):
        return self._mod.CONFIG_PATH

    @property
    def VERSION(self):
        return self._mod.VERSION

    @property
    def check_text(self):
        return self._mod.check_text

    def __getattr__(self, name):
        return getattr(self._mod, name)
