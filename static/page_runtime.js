/* 全站本機推論底座與 GPU/VRAM 資源中心（嚴格使用 FE.h 構建 DOM，零 innerHTML）。
 * 1. 提供 window.NSRuntime.topbarControls() 掛載於頂列（顯示當前模型＋VRAM＋一鍵釋放 VRAM）。
 * 2. 提供 #/runtime 獨立儀表板頁，並匯出 window.renderRuntimeDashboard(host) 掛載於設定頁分頁。
 */
(function () {
  "use strict";

  const { h, toast, fail, confirm: feConfirm } = FE;
  const API = "/api/runtime";

  let pillEl = null;
  let webLinkEl = null;
  let unloadBtn = null;
  let dlBadgeEl = null;
  let dlStopBtn = null;
  let activeDlJobId = null;
  let pollTimer = null;

  async function refreshTopbar() {
    if (!pillEl) return;
    try {
      const [st, jdata] = await Promise.all([
        FE.api(`${API}/status`),
        FE.api(`${API}/jobs`).catch(() => ({ jobs: [] })),
      ]);
      const ll = st.llama || {};
      const gpus = (st.gpu && st.gpu.gpus) || [];
      const g0 = gpus[0] || null;
      const vramTxt = g0 ? ` · ${g0.vram_used_gb}/${g0.vram_total_gb}G` : "";
      if (ll.ready) {
        const name = (ll.loaded_model || "已連線").replace(/\.(gguf|basalt)$/i, "");
        const shortName = name.length > 22 ? name.slice(0, 22) + "…" : name;
        const engName = ll.engine === "basalt" ? "Basalt" : "llama-server";
        pillEl.textContent = `● ${shortName}${vramTxt}`;
        pillEl.className = "btn sm";
        pillEl.style.borderColor = "var(--ok, #34c759)";
        pillEl.title = `本機 ${engName} 執行中（${ll.loaded_model || ""}），點擊開啟硬體與模型現況`;
        if (webLinkEl) {
          const webUrl = ll.port
            ? `http://${ll.host || "127.0.0.1"}:${ll.port}/`
            : String(ll.base_url || "").replace(/\/v1\/?$/i, "/");
          webLinkEl.href = webUrl || "#";
          webLinkEl.title = `在新分頁開啟本機 ${engName} 網頁介面（${webUrl}）`;
          webLinkEl.hidden = !webUrl;
        }
        if (unloadBtn) unloadBtn.hidden = false;
      } else {
        pillEl.textContent = g0 ? `○ 本機待機${vramTxt}` : "○ 本機引擎";
        pillEl.className = "btn sm";
        pillEl.style.borderColor = "";
        pillEl.title = "點擊開啟硬體與模型現況";
        if (webLinkEl) webLinkEl.hidden = true;
        if (unloadBtn) unloadBtn.hidden = true;
      }

      if (dlBadgeEl) {
        const dlJob = ((jdata && jdata.jobs) || []).find((j) => j.status === "running" || j.status === "queued");
        if (dlJob) {
          activeDlJobId = dlJob.id;
          let pctTxt = "下載中";
          if (dlJob.progress && dlJob.progress.total > 0) {
            pctTxt = `${Math.round((dlJob.progress.done / dlJob.progress.total) * 100)}%`;
          }
          dlBadgeEl.textContent = `⬇ ${pctTxt}`;
          dlBadgeEl.title = dlJob.note || dlJob.title || "模型下載中，點擊前往本機引擎與模型庫";
          dlBadgeEl.hidden = false;
          if (dlStopBtn) dlStopBtn.hidden = false;
        } else {
          if (activeDlJobId) {
            const finished = ((jdata && jdata.jobs) || []).find((j) => j.id === activeDlJobId);
            activeDlJobId = null;
            if (finished && finished.status === "done") toast(`${finished.title || "模型下載"} 完成`, "ok");
            else if (finished && finished.status === "error") toast(finished.error || "模型下載失敗", "err");
          }
          dlBadgeEl.hidden = true;
          if (dlStopBtn) dlStopBtn.hidden = true;
        }
      }
    } catch (_) {}
  }

  function topbarControls() {
    pillEl = h("button", {
      type: "button",
      class: "btn sm",
      "data-i18n-skip": "",
      onclick: () => FE.go("#/runtime"),
    }, "○ 本機引擎");
    webLinkEl = h("a", {
      class: "btn sm",
      href: "#",
      target: "_blank",
      rel: "noopener noreferrer",
      hidden: true,
      title: "在新分頁開啟本機 LLM 網頁介面",
    }, "↗ LLM 網頁");
    unloadBtn = h("button", {
      type: "button",
      class: "btn sm",
      hidden: true,
      title: "立即停止本機 llama-server 並釋放 VRAM",
      onclick: async () => {
        try {
          await FE.api(`${API}/llama/stop`, { method: "POST", body: {} });
          toast("已卸載本機模型並釋放 VRAM", "ok");
          refreshTopbar();
        } catch (err) {
          fail(err);
        }
      },
    }, "釋放 VRAM");
    dlBadgeEl = h("button", {
      type: "button",
      class: "btn sm",
      hidden: true,
      style: "border-color:var(--accent)",
      "data-i18n-skip": "",
      onclick: () => {
        FE.store.set("settings.tab", "runtime");
        FE.go("#/settings");
      },
    }, "⬇ 下載中");
    dlStopBtn = h("button", {
      type: "button",
      class: "btn sm",
      hidden: true,
      title: "暫停下載模型（保留暫存檔，下次可斷點續傳）",
      onclick: async () => {
        if (!activeDlJobId) return;
        try {
          await FE.api(`${API}/jobs/${encodeURIComponent(activeDlJobId)}/stop`, { method: "POST", body: {} });
          toast("已送出暫停下載指令（保留暫存檔，下次可續傳）", "info");
          refreshTopbar();
        } catch (err) {
          fail(err);
        }
      },
    }, "暫停下載");

    refreshTopbar();
    if (!pollTimer) pollTimer = setInterval(refreshTopbar, 4000);
    return h("div", { class: "row", style: "gap:6px" }, pillEl, webLinkEl, unloadBtn, dlBadgeEl, dlStopBtn);
  }

  async function renderRuntimeView(host, mode) {
    let st = {};
    let cfg = {};
    let models = {};
    let jobsData = { jobs: [] };
    async function loadData() {
      if (mode === "monitor") {
        st = await FE.api(`${API}/status`);
      } else {
        [cfg, models, jobsData] = await Promise.all([
          FE.api(`${API}/config`),
          FE.api(`${API}/models`),
          FE.api(`${API}/jobs`),
        ]);
      }
    }
    await loadData();
    let modelTab = "writing";

    async function reload() {
      await loadData();
      refreshTopbar();
      draw();
    }

    async function saveCfg() {
      cfg = await FE.api(`${API}/config`, { method: "PUT", body: cfg });
      toast("本機引擎設定已儲存", "ok");
      await reload();
    }

    function watchDownloadJob(jobId) {
      const tick = async () => {
        try {
          const snap = await FE.api(`${API}/jobs/${encodeURIComponent(jobId)}`);
          jobsData = { jobs: [snap] };
          draw();
          if (snap.status === "running" || snap.status === "queued") {
            setTimeout(tick, 1200);
          } else {
            if (snap.status === "done") toast(snap.title + " 完成", "ok");
            else if (snap.status === "error") toast(snap.error || "下載失敗", "err");
            await reload();
          }
        } catch (_) {}
      };
      setTimeout(tick, 800);
    }

    function draw() {
      const ll = st.llama || {};
      const gpus = (st.gpu && st.gpu.gpus) || [];
      const roles = cfg.roles || {};
      const roleLabels = st.roles || {
        writing: "長篇寫作 LLM",
        translation: "小說翻譯 LLM",
        picwrite_llm: "看圖寫作 LLM",
        vision_vlm: "看圖反推 VLM（--mmproj）",
      };
      const runningJob = ((jobsData && jobsData.jobs) || []).find((j) => j.status === "running" || j.status === "queued");

      // 1. GPU / VRAM 即時遙測
      const gpuCard = FE.section("GPU 與本機資源即時狀態", {
        color: "accent", id: "ns-rt-gpu",
        badge: h("div", { class: "row", style: "gap:6px" },
          h("button", { class: "btn sm", type: "button", onclick: () => reload().catch(fail) }, "重新整理"),
          ll.ready
            ? h("button", {
                class: "btn sm",
                type: "button",
                onclick: async () => {
                  await FE.api(`${API}/llama/stop`, { method: "POST", body: {} });
                  toast("已釋放本機 VRAM", "ok");
                  await reload();
                },
              }, "立即釋放 VRAM")
            : null
        ),
      },
        gpus.length
          ? h("div", { style: "display:flex;flex-direction:column;gap:10px" },
              gpus.map((g) =>
                h("div", { style: "padding:10px;border:1px solid var(--line);border-radius:8px" },
                  h("div", { class: "row", style: "justify-content:space-between;margin-bottom:6px" },
                    h("strong", {}, g.name),
                    h("span", { class: "muted small" },
                      `VRAM：${g.vram_used_gb} / ${g.vram_total_gb} GB（${g.vram_pct}%） · GPU 負載 ${g.util_pct}% · ${g.temp_c}°C`
                    )
                  ),
                  h("div", { style: "height:8px;border-radius:999px;background:var(--line);overflow:hidden" },
                    h("div", {
                      style: `height:100%;width:${Math.min(100, g.vram_pct)}%;background:${g.vram_pct > 85 ? "var(--err, #ef4444)" : "var(--accent)"}`,
                    })
                  )
                )
              )
            )
          : h("div", { class: "muted small" }, "未偵測到 nvidia-smi，無法顯示 NVIDIA GPU 遙測（不影響本機模型執行）。"),
        h("div", { class: "row", style: "margin-top:10px;gap:8px;flex-wrap:wrap" },
          h("span", { class: "badge" }, ll.ready ? `${ll.engine === "basalt" ? "Basalt" : "llama-server"} 執行中：${ll.loaded_model || "已連線"}` : "本機推論引擎未啟動"),
          ll.external ? h("span", { class: "badge" }, ll.external_reused ? "外部開啟（已確認直接使用）" : "外部開啟") : null,
          ll.active_role_label ? h("span", { class: "badge" }, `目前槽位：${ll.active_role_label}`) : null,
          ll.vision_active ? h("span", { class: "badge" }, "VLM 視覺投影已載入") : null,
          (ll.ready && ll.idle_remaining_seconds !== null && ll.idle_remaining_seconds !== undefined)
            ? h("span", { class: "muted small" }, `閒置自動卸載倒數：約 ${Math.ceil(ll.idle_remaining_seconds / 60)} 分鐘`)
            : null,
          st.illust_backend
            ? h("span", { class: "muted small" }, `插圖後端：${st.illust_backend}（同時開生圖與大型 LLM 請留意 16GB VRAM）`)
            : null
        ),
        (ll.ready && ll.external)
          ? h("div", { class: "row", style: "margin-top:10px;padding:10px;border:1px solid var(--accent);border-radius:8px;gap:8px;flex-wrap:wrap;align-items:center" },
              h("span", { class: "small" },
                `偵測到埠 ${ll.port || 8080} 已有外部開啟的模型「${ll.loaded_model || "已連線"}」。` +
                (ll.external_reused ? "目前已設定直接使用它。" : "可直接沿用它，避免關閉重載。")),
              h("span", { style: "flex:1" }),
              !ll.external_reused
                ? h("button", {
                    class: "btn sm primary",
                    type: "button",
                    onclick: async () => {
                      try {
                        await FE.api(`${API}/llama/start`, { method: "POST", body: { use_external: true } });
                        toast("已確認直接使用埠 " + (ll.port || 8080) + " 上的外部模型", "ok");
                        await reload();
                      } catch (err) { fail(err); }
                    },
                  }, "直接使用此模型")
                : null)
          : null,
        h("div", { class: "row", style: "margin-top:10px;gap:6px;flex-wrap:wrap" },
          Object.entries(roleLabels).map(([rk, rlbl]) =>
            h("button", {
              class: "btn sm",
              type: "button",
              onclick: async () => {
                try {
                  let forceReplace = false;
                  if (ll.ready && ll.external) {
                    const ok = await feConfirm(
                      `埠 ${ll.port || 8080} 已有外部開啟的模型「${ll.loaded_model || "未知"}」正在執行。確定要關閉它並改為啟動「${rlbl}」嗎？（按取消則保留現有模型）`,
                      { ok: "關閉並切換", cancel: "保留現有模型" }
                    );
                    if (!ok) return;
                    forceReplace = true;
                  }
                  toast(`切換本機引擎至「${rlbl}」中…`, "info");
                  await FE.api(`${API}/llama/start`, { method: "POST", body: { role: rk, force_replace: forceReplace } });
                  toast(`已啟動：${rlbl}`, "ok");
                  await reload();
                } catch (err) {
                  fail(err);
                }
              },
            }, `啟動 ${rlbl}`)
          )
        )
      );

      // 2. 統一引擎與四槽位設定
      const cfgCard = FE.section("全站本機引擎（llama-server / Basalt）設定與槽位指派", {
        color: "accent", id: "ns-rt-engine", sub: ":" + (cfg.port || 8080),
        badge: h("button", { class: "primary sm", type: "button", onclick: () => saveCfg().catch(fail) }, "儲存本機引擎設定"),
      },
        h("div", { class: "grid g2" },
          h("label", { class: "f" }, h("span", {}, "llama-server.exe 路徑（執行 .gguf 模型）"),
            h("input", { type: "text", value: cfg.server_bin || "", placeholder: "例如：D:\\llama.cpp\\llama-server.exe", oninput: (e) => { cfg.server_bin = e.target.value; } })
          ),
          h("label", { class: "f" }, h("span", {}, "basalt.exe 路徑（選填，執行 .basalt 模型）"),
            h("input", { type: "text", value: cfg.basalt_bin || "", placeholder: "例如：D:\\Basalt\\bin\\basalt.exe（留空則僅用 llama.cpp）", oninput: (e) => { cfg.basalt_bin = e.target.value; } })
          ),
          h("label", { class: "f" }, h("span", {}, "連接埠（預設 8080）"),
            h("input", { type: "number", value: String(cfg.port || 8080), oninput: (e) => { cfg.port = Number(e.target.value) || 8080; } })
          ),
          h("label", { class: "f" }, h("span", {}, "閒置自動釋放 VRAM（分鐘，0 為停用）"),
            h("input", { type: "number", min: "0", max: "120", value: String(cfg.idle_unload_minutes ?? 10), oninput: (e) => { cfg.idle_unload_minutes = Math.max(0, Number(e.target.value) || 0); } })
          ),
          h("label", { class: "row", style: "align-self:end;gap:6px;cursor:pointer;padding-bottom:8px" },
            h("input", { type: "checkbox", checked: cfg.auto_start !== false, onchange: (e) => { cfg.auto_start = e.target.checked; } }),
            h("span", {}, "各模組呼叫本機模型時自動啟動／熱切換")
          ),
          h("label", { class: "f" }, h("span", {}, "偵測到埠 8080 已有外部開啟的模型時"),
            h("select", {
              value: cfg.reuse_external || "ask",
              onchange: (e) => { cfg.reuse_external = e.target.value; },
            },
            h("option", { value: "ask", selected: (cfg.reuse_external || "ask") === "ask" }, "詢問是否直接使用（預設）"),
            h("option", { value: "always", selected: cfg.reuse_external === "always" }, "一律直接使用外部模型（不自動切換）"),
            h("option", { value: "replace", selected: cfg.reuse_external === "replace" }, "自動關閉並切換為 NS 設定的模型"))
          )
        ),
        Object.entries(roleLabels).map(([rk, rlbl]) => {
          const rc = roles[rk] || (roles[rk] = { model_path: "", mmproj_path: "", args: "" });
          const modelName = rc.model_path ? rc.model_path.split(/[\\/]/).pop() : "";
          const subText = rk === "writing" ? ((modelName ? modelName + "｜" : "") + "場景沙盒共用") : modelName;
          return FE.section(rlbl, { color: "info", id: "ns-rt-role-" + rk, collapsed: rk !== "writing", sub: subText },
            h("div", { class: "grid g2" },
              h("label", { class: "f" }, h("span", {}, "模型檔（.gguf / .basalt）"),
                h("input", { type: "text", value: rc.model_path || "", placeholder: rk === "picwrite_llm" ? "留空自動共用「長篇寫作 LLM」" : "填入 .gguf 或 .basalt 路徑，或從下方一鍵套用", oninput: (e) => { rc.model_path = e.target.value; } })
              ),
              h("label", { class: "f" }, h("span", {}, "啟動參數（.basalt 自動優先使用 basalt_config.json）"),
                h("input", { type: "text", value: rc.args || "", oninput: (e) => { rc.args = e.target.value; } })
              ),
              (rk === "vision_vlm" || rk === "writing" || rk === "picwrite_llm")
                ? h("label", { class: "f" }, h("span", {}, "視覺投影檔（mmproj .gguf，VLM 用）"),
                    h("input", { type: "text", value: rc.mmproj_path || "", placeholder: "純文字 LLM 留空即可", oninput: (e) => { rc.mmproj_path = e.target.value; } })
                  )
                : null
            )
          );
        })
      );

      // 3. 全站統一模型下載中心
      const basaltList = models.basalt_models || [];
      const modelTabs = [
        ["writing", "小說寫作 LLM"],
        ["translation", "翻譯 LLM"],
        ["vlm", "看圖反推 VLM"],
        ["wd14", "WD14 ONNX"],
        ["basalt", basaltList.length ? `Basalt (${basaltList.length})` : "Basalt 本地"],
        ["custom", "自訂掃描"],
      ];
      const filteredModels = (models.recommended || []).filter((m) => m.kind === modelTab);
      const renderLocalModelRow = (f) => {
        const isBasalt = f.engine === "basalt" || /\.basalt$/i.test(f.filename || "");
        const sizeLabel = f.size_mb >= 1024 ? `${(f.size_mb / 1024).toFixed(2)} GB` : `${f.size_mb} MB`;
        return h("div", { class: "row", style: "justify-content:space-between;padding:8px;border:1px solid var(--line);border-radius:8px;flex-wrap:wrap;gap:6px" },
          h("div", {},
            h("div", { class: "row", style: "gap:6px;flex-wrap:wrap" },
              h("strong", {}, f.filename),
              isBasalt ? h("span", { class: "badge b-ok" }, "Basalt") : h("span", { class: "badge" }, "GGUF"),
              f.has_config ? h("span", { class: "badge" }, "✓ basalt_config.json") : null
            ),
            h("div", { class: "muted small" }, `${sizeLabel} · ${f.path}`)
          ),
          h("div", { class: "row", style: "gap:6px;flex-wrap:wrap" },
            h("button", { class: "btn sm", type: "button", onclick: () => { roles.writing.model_path = f.path; saveCfg(); } }, "設為寫作"),
            h("button", { class: "btn sm", type: "button", onclick: () => { roles.picwrite_llm.model_path = f.path; saveCfg(); } }, "設為看圖寫作"),
            h("button", { class: "btn sm", type: "button", onclick: () => { roles.translation.model_path = f.path; saveCfg(); } }, "設為翻譯"),
            h("button", { class: "btn sm", type: "button", onclick: () => { roles.vision_vlm.model_path = f.path; saveCfg(); } }, "設為 VLM"),
            h("button", {
              class: "primary sm",
              type: "button",
              onclick: async () => {
                try {
                  toast(`啟動「${f.filename}」中…`, "info");
                  await FE.api(`${API}/llama/start`, { method: "POST", body: { role: "writing", model_path: f.path, force_replace: true } });
                  toast(`已啟動：${f.filename}`, "ok");
                  await reload();
                } catch (err) {
                  fail(err);
                }
              },
            }, "立即啟動")
          )
        );
      };
      const modelsCard = FE.section(`全站統一模型庫（${models.models_dir || "models/"}）`, { color: "ok", id: "ns-rt-models" },
        h("div", { class: "tabs" },
          modelTabs.map(([id, lbl]) =>
            h("button", {
              class: "tab" + (modelTab === id ? " active" : ""),
              type: "button",
              onclick: () => { modelTab = id; draw(); },
            }, lbl)
          )
        ),
        modelTab === "basalt"
          ? h("div", { style: "display:flex;flex-direction:column;gap:8px" },
              basaltList.length === 0
                ? h("div", { class: "muted small" }, "尚未掃描到 .basalt 模型檔。請於上方填入 basalt.exe 路徑並儲存，系統會自動掃描 Basalt 的 models/ 與本站 models/ 目錄。")
                : basaltList.map(renderLocalModelRow)
            )
          : modelTab === "custom"
          ? h("div", { style: "display:flex;flex-direction:column;gap:8px" },
              ((models.custom_ggufs || []).length === 0 && (models.custom_mmprojs || []).length === 0)
                ? h("div", { class: "muted small" }, "models/ 與 Basalt 目錄內目前沒有其他自訂 .gguf / .basalt 檔案。")
                : null,
              (models.custom_ggufs || []).map(renderLocalModelRow),
              (models.custom_mmprojs || []).map((f) =>
                h("div", { class: "row", style: "justify-content:space-between;padding:8px;border:1px solid var(--line);border-radius:8px" },
                  h("div", {}, h("strong", {}, f.filename), h("div", { class: "muted small" }, `mmproj · ${f.size_mb} MB`)),
                  h("button", { class: "btn sm", type: "button", onclick: () => { roles.vision_vlm.mmproj_path = f.path; saveCfg(); } }, "設為 VLM mmproj")
                )
              )
            )
          : h("div", { style: "display:flex;flex-direction:column;gap:8px" },
              filteredModels.map((m) => {
                const usedIn = [];
                const mPath = (m.paths && m.paths.model) || "";
                if (mPath) {
                  for (const [rk, rlbl] of Object.entries(roleLabels)) {
                    if (roles[rk] && roles[rk].model_path && roles[rk].model_path.toLowerCase() === mPath.toLowerCase()) {
                      usedIn.push(rlbl);
                    }
                  }
                }
                return h("div", { class: "row", style: "justify-content:space-between;padding:10px;border:1px solid var(--line);border-radius:8px;flex-wrap:wrap;gap:8px" },
                  h("div", {},
                    h("div", { class: "row", style: "gap:6px;flex-wrap:wrap" },
                      h("strong", {}, m.name),
                      usedIn.length ? h("span", { class: "badge b-ok" }, `✓ 使用中：${usedIn.join("、")}`) : null
                    ),
                    m.gpu_tier ? h("div", { class: "small", style: "margin-top:2px;color:var(--accent)" }, m.gpu_tier) : null,
                    h("div", { class: "muted small" }, `${m.tag} · ${m.vram} · 約 ${m.expected_mb} MB`),
                    m.exists
                      ? h("span", { class: "badge", style: "margin-top:4px" }, `已下載（${m.size_mb} MB）`)
                      : m.part_mb > 0
                        ? h("span", { class: "badge", style: "margin-top:4px" }, `已暫存 ${m.part_mb} MB（可續傳）`)
                        : null
                  ),
                  h("div", { class: "row", style: "gap:6px;flex-wrap:wrap" },
                    m.exists && m.kind === "writing"
                      ? [
                          h("button", { class: "primary sm", type: "button", onclick: () => { roles.writing.model_path = m.paths.model || ""; roles.picwrite_llm.model_path = m.paths.model || ""; saveCfg(); } }, "套用至寫作＋看圖"),
                          h("button", { class: "btn sm", type: "button", onclick: () => { roles.writing.model_path = m.paths.model || ""; saveCfg(); } }, "僅長篇寫作"),
                          h("button", { class: "btn sm", type: "button", onclick: () => { roles.picwrite_llm.model_path = m.paths.model || ""; saveCfg(); } }, "僅看圖寫作"),
                        ]
                      : m.exists && m.kind !== "wd14"
                        ? h("button", {
                            class: "primary sm",
                            type: "button",
                            onclick: async () => {
                              if (m.kind === "translation") roles.translation.model_path = m.paths.model || "";
                              else if (m.kind === "vlm") {
                                roles.vision_vlm.model_path = m.paths.model || "";
                                roles.vision_vlm.mmproj_path = m.paths.mmproj || "";
                              }
                              await saveCfg();
                            },
                          }, "套用至對應槽位")
                        : !m.exists
                          ? h("button", {
                              class: "primary sm",
                              type: "button",
                              onclick: async () => {
                                await FE.api(`${API}/models/download`, { method: "POST", body: { model_id: m.id } });
                                toast(`已開始下載：${m.name}（可從頂列查看進度或暫停）`, "info");
                                refreshTopbar();
                              },
                            }, m.part_mb > 0 ? "繼續下載" : "下載")
                          : null,
                    (m.exists || m.part_mb > 0)
                      ? h("button", {
                          class: "btn sm",
                          type: "button",
                          onclick: async () => {
                            if (!(await feConfirm(`確定要刪除模型「${m.name}」嗎？`))) return;
                            await FE.api(`${API}/models/${encodeURIComponent(m.id)}`, { method: "DELETE" });
                            toast("已刪除模型", "ok");
                            await reload();
                          },
                        }, "刪除")
                      : null
                  )
                );
              })
            )
      );

      // 4. 遠端與本機供應商總覽（唯讀彙整主 config.json）
      const provsCard = FE.section("全站 AI 供應商現況（共用主設定與金鑰）", {
        color: "info", id: "ns-rt-provs", sub: String((st.providers || []).length),
        badge: h("button", {
          class: "btn sm",
          type: "button",
          onclick: () => { FE.store.set("settings.tab", "ai"); FE.go("#/settings"); },
        }, "前往編輯供應商與金鑰"),
      },
        h("div", { style: "display:flex;flex-direction:column;gap:6px" },
          (st.providers || []).map((p) =>
            h("div", { class: "row", style: "justify-content:space-between;padding:8px;border:1px solid var(--line);border-radius:8px;flex-wrap:wrap" },
              h("div", { class: "row", style: "gap:8px" },
                h("strong", {}, p.name),
                h("span", { class: "badge" }, p.is_local ? "本機・不離機" : "雲端 API"),
                p.vision ? h("span", { class: "badge" }, "支援看圖") : null
              ),
              h("span", { class: "muted small" },
                `${p.model || "預設模型"} · ${p.key_ok ? "✓ 已就緒" : "✗ 尚未設定金鑰"}`
              )
            )
          )
        )
      );

      if (mode === "monitor") {
        host.replaceChildren(gpuCard, provsCard);
      } else {
        host.replaceChildren(cfgCard, modelsCard);
      }
    }

    draw();
  }

  window.NSRuntime = { topbarControls, refreshTopbar };
  window.renderRuntimeDashboard = (host) => renderRuntimeView(host, "monitor");
  window.renderRuntimeSettings = (host) => renderRuntimeView(host, "settings");

  FE.PAGES.runtime = async function (ctx) {
    const host = h("div", { style: "display:flex;flex-direction:column;gap:14px" });
    ctx.view(
      h("div", { class: "page-head" },
        h("div", {},
          h("h1", {}, "硬體與模型現況"),
          h("div", { class: "sub" }, "即時檢視 GPU VRAM、切換本機槽位、一鍵釋放顯存與全站 AI 供應商連線狀態")
        ),
        h("button", {
          class: "btn sm",
          type: "button",
          onclick: () => { FE.store.set("settings.tab", "runtime"); FE.go("#/settings"); },
        }, "前往本機引擎與模型庫設定")
      ),
      host
    );
    await renderRuntimeView(host, "monitor");
  };
})();
