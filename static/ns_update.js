/* Novel Studio UI 一鍵更新與更新檢查模組（全面使用 FE.h / FE.modal / FE.toast，不使用 innerHTML）。 */
(function () {
  "use strict";

  const { h } = FE;
  const POLL_INTERVAL_MS = 2000;
  const POLL_TIMEOUT_MS = 90000;

  let _lastResult = null;
  let _badgeEl = null;

  function _overlay(titleText, descText, allowClose) {
    const existing = document.getElementById("ns-update-overlay");
    if (existing) existing.remove();
    const closeBtn = allowClose
      ? h("button", { class: "btn sm", onclick: () => el.remove() }, "關閉")
      : null;
    const msgEl = h("div", { class: "small muted", style: "margin-top:8px;white-space:pre-line" }, descText || "");
    const el = h("div", {
      id: "ns-update-overlay",
      style: "position:fixed;inset:0;z-index:9999;background:rgba(15,15,20,0.72);display:flex;align-items:center;justify-content:center;padding:24px",
    },
      h("div", {
        class: "card",
        style: "max-width:440px;width:100%;padding:24px;text-align:center;box-shadow:0 16px 48px rgba(0,0,0,0.35)",
      },
        h("h3", { style: "margin:0 0 8px" }, titleText || "更新中，請勿關閉視窗"),
        msgEl,
        closeBtn ? h("div", { style: "margin-top:16px" }, closeBtn) : null));
    document.body.appendChild(el);
    return { el, msgEl };
  }

  function _updateBadge(res) {
    if (!_badgeEl) return;
    const has = !!(res && res.has_update);
    _badgeEl.hidden = !has;
    if (has) {
      const target = res.channel === "dev"
        ? (res.latest_commit || "dev")
        : ("v" + (res.latest_version || ""));
      _badgeEl.textContent = "↑ " + target;
      _badgeEl.title = FE.t("有新版本可用，點擊查看更新內容");
    }
  }

  async function check(force, opts) {
    const options = opts || {};
    const ch = options.channel || (S.config && S.config.update_channel) || "stable";
    const qs = `?channel=${encodeURIComponent(ch)}&force=${force ? "1" : "0"}`;
    try {
      const res = await FE.api("/api/system/check-update" + qs);
      _lastResult = res;
      _updateBadge(res);
      return res;
    } catch (e) {
      if (!options.silent) FE.fail(e);
      return null;
    }
  }

  async function pollUntilUpdated(prevVersion, prevCommit, ov) {
    const started = Date.now();
    let sawDown = false;
    while (Date.now() - started < POLL_TIMEOUT_MS) {
      await new Promise((r) => setTimeout(r, POLL_INTERVAL_MS));
      const elapsed = Math.round((Date.now() - started) / 1000);
      try {
        const resp = await fetch("/api/health?t=" + Date.now(), { cache: "no-store" });
        if (!resp.ok) {
          sawDown = true;
          continue;
        }
        const data = await resp.json();
        if (data && data.status === "ok") {
          const verChanged = data.version && prevVersion && data.version !== prevVersion;
          const shaChanged = data.commit && prevCommit && data.commit !== prevCommit;
          if (verChanged || shaChanged || sawDown) {
            if (ov && ov.msgEl) ov.msgEl.textContent = FE.t("更新完成，正在重新載入介面…");
            window.location.href = "/?updated=" + Date.now();
            return;
          }
          if (ov && ov.msgEl) {
            ov.msgEl.textContent = FE.t("等待伺服器重新啟動…") + ` (${elapsed}s)`;
          }
        }
      } catch (e) {
        sawDown = true;
        if (ov && ov.msgEl) {
          ov.msgEl.textContent = FE.t("正在下載與套用更新，請勿關閉終端機視窗…") + ` (${elapsed}s)`;
        }
      }
    }
    _overlay(
      "更新逾時",
      "等待伺服器重新啟動超過 90 秒。請查看終端機視窗或 .studio/update.log 確認更新狀態，完成後再手動重新整理頁面。",
      true
    );
  }

  async function startUpdate(channel, prevVersion, prevCommit) {
    const ov = _overlay("更新中，請勿關閉視窗", "正在送出更新請求並停止目前服務…", false);
    try {
      await FE.api("/api/system/update", {
        method: "POST",
        body: { channel: channel || "stable" },
      });
    } catch (e) {
      ov.el.remove();
      FE.fail(e);
      return;
    }
    await pollUntilUpdated(prevVersion, prevCommit, ov);
  }

  async function showLogModal() {
    let text = "";
    try {
      const r = await FE.api("/api/system/update-log");
      text = (r && r.log) || "";
    } catch (e) {
      FE.fail(e);
      return;
    }
    FE.modal({
      title: "更新日誌（.studio/update.log）",
      body: h("pre", {
        class: "small",
        style: "max-height:360px;overflow:auto;white-space:pre-wrap;margin:0;padding:10px;background:var(--surface-2,rgba(0,0,0,0.06));border-radius:6px",
      }, text || "目前還沒有更新日誌紀錄。"),
      actions: [{ label: "關閉" }],
    });
  }

  async function openModal(channelOverride, forceRefresh) {
    const res = await check(!!forceRefresh, { channel: channelOverride });
    if (!res) return;

    const isDev = res.channel === "dev";
    const curLabel = isDev && res.current_commit
      ? `v${res.current_version} (${res.current_commit})`
      : `v${res.current_version || ""}`;
    const latestLabel = isDev
      ? (res.latest_commit ? `dev @ ${res.latest_commit}` : "未知")
      : (res.latest_version ? `v${res.latest_version}` : "未知");

    const rows = [
      h("div", { class: "kv" }, h("span", { class: "k" }, "目前版本"), h("span", {}, curLabel)),
      h("div", { class: "kv" }, h("span", { class: "k" }, "最新版本"), h("span", {}, latestLabel)),
      h("div", { class: "kv" }, h("span", { class: "k" }, "更新通道"),
        h("span", {}, isDev ? "測試版（dev 分支）" : "穩定版（Releases）")),
      h("div", { class: "kv" }, h("span", { class: "k" }, "安裝模式"),
        h("span", {}, res.git_mode ? "Git" : "Zipball（非 Git 環境，預設穩定版）")),
    ];

    const bodyNodes = [h("div", { style: "display:flex;flex-direction:column;gap:6px" }, rows)];

    if (res.error) {
      bodyNodes.push(h("div", { class: "badge b-warn", style: "margin-top:10px" }, res.error));
    } else if (res.has_update) {
      bodyNodes.push(h("div", { class: "badge b-ok", style: "margin-top:10px" }, "發現新版本，可立即更新"));
    } else {
      bodyNodes.push(h("div", { class: "small muted", style: "margin-top:10px" }, "目前已是最新版本。"));
    }

    if (res.dirty && res.git_mode) {
      bodyNodes.push(h("div", {
        class: "small",
        style: "margin-top:10px;padding:8px 10px;border-radius:6px;background:rgba(217,119,6,0.12);color:var(--warn,#b45309)",
      }, `偵測到 ${res.dirty_count} 個未提交的本地修改，一鍵更新將會先中止以保護你的檔案。`));
    }

    if (res.changelog) {
      bodyNodes.push(
        h("div", { class: "small muted", style: "margin-top:12px;font-weight:600" }, "更新內容"),
        h("pre", {
          class: "small",
          style: "max-height:220px;overflow:auto;white-space:pre-wrap;margin:4px 0 0;padding:8px 10px;border-radius:6px;background:var(--surface-2,rgba(0,0,0,0.05))",
        }, res.changelog)
      );
    }

    if (res.html_url) {
      bodyNodes.push(h("div", { class: "small", style: "margin-top:10px" },
        h("a", { href: res.html_url, target: "_blank", rel: "noopener noreferrer" }, "在 GitHub 查看完整說明 ↗")));
    }

    const actions = [
      { label: "查看更新日誌", onClick: () => { showLogModal(); } },
      { label: "關閉" },
    ];
    if (res.has_update && !res.error) {
      actions.unshift({
        label: "立即更新",
        primary: true,
        disabled: !!(res.dirty && res.git_mode),
        onClick: () => { startUpdate(res.channel, res.current_version, res.current_commit); },
      });
    }

    FE.modal({
      title: "檢查更新",
      body: h("div", {}, bodyNodes),
      actions,
    });
  }

  function badgeButton() {
    _badgeEl = h("button", {
      id: "ns-update-badge",
      type: "button",
      class: "badge b-ok",
      hidden: true,
      style: "cursor:pointer;border:0;margin-left:auto",
      title: "有新版本可用，點擊查看更新內容",
      onclick: () => openModal(),
    }, "");
    return _badgeEl;
  }

  window.NSUpdate = {
    check,
    openModal,
    showLogModal,
    badgeButton,
    lastResult: () => _lastResult,
  };
})();
