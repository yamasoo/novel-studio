/* 設定頁（轉移計畫 §8.2.13）：從 app.js 的 viewSettings（原 1385-1638）搬過來。
   nsPage("settings","settings",{clearBook:true},render)——舊 route() 對 settings 就是 setBook(null, true)。
   留誰誰走的判定（grep 依據見回報）：本頁用到的 top-level 名稱全部是別頁／Panel／boot 也在用的，
   所以都留在 app.js，這裡直接呼叫：provOptions／provChoices／provName／stepProv／STEP_OF_ACTION／AI_STEP_LABELS
   （Panel.openForm、Panel.renderProv、pipeModal、boot.js）、attachPicker（書架、插圖頁）、
   renderIllSettings（插圖頁）、restartServer（window.restartServer 匯出）、readFiles／bookOptions（共用庫、匯入頁）。
   沒有「只有設定頁在用」的 top-level 名稱，所以這一頁沒有帶走任何 helper。
   provOptions／bookOptions 已是節點版，直接用（不碰 innerHTML）。 */
(function () {
  "use strict";

  const { h } = FE;
  const enc = encodeURIComponent;

  const EFFORT_LABEL = { off: "關閉", low: "低", medium: "中", high: "高", max: "最高" };
  const PERM_OPTIONS = [
    ["default", "default：需要權限的動作會被拒絕"],
    ["acceptEdits", "acceptEdits：可自動讀寫書目錄內的檔案（建議）"],
    ["bypassPermissions", "bypassPermissions：全部放行（風險較高）"],
  ];

  async function render(ctx) {
    const signal = ctx.signal;
    const r = await FE.api("/api/config", { signal });
    const RM = await FE.api("/api/reasoning", { signal }).catch(() => ({}));
    S.config = r.config;
    S.claudeFound = r.claude_found;
    S.keyStatus = r.key_status;
    const c = r.config;

    // ── 服務 ──
    const portInput = h("input", { type: "number", id: "c-port", value: String(r.port), min: "1024", max: "65535" });
    const restartBtn = h("button", { id: "c-restart", disabled: !r.can_restart }, "重新啟動服務");
    const chSel = h("select", { id: "c-update-channel", style: "max-width:260px" },
      [
        ["stable", "穩定版（Releases）"],
        ["dev", "測試版（dev 分支）"],
      ].map(([v, lbl]) => h("option", { value: v, selected: (c.update_channel || "stable") === v }, lbl)));
    const checkUpBtn = h("button", {
      type: "button",
      id: "c-check-update",
      onclick: () => { if (window.NSUpdate) NSUpdate.openModal(chSel.value); },
    }, "檢查更新");

    // ── 書庫 ──
    const libInput = h("input", { type: "text", id: "c-lib", value: c.library || "" });

    // ── Claude Code ──
    const cmdInput = h("input", { type: "text", id: "c-cmd", value: c.claude_cmd || "", placeholder: "例如 C:\\Users\\你\\.local\\bin\\claude.exe" });
    const modelInput = h("input", { type: "text", id: "c-model", value: c.model || "", placeholder: "例如 opus、sonnet" });
    const permSel = h("select", { id: "c-perm" },
      PERM_OPTIONS.map(([v, l]) => h("option", { value: v, selected: c.permission_mode === v }, l)));
    const dirsArea = h("textarea", { id: "c-dirs", rows: "2" }, (c.add_dirs || []).join(String.fromCharCode(10)));
    const toolsArea = h("textarea", { id: "c-tools", rows: "5" }, (c.allowed_tools || []).join(String.fromCharCode(10)));

    // ── AI 執行者 ──
    const defProvSel = h("select", { id: "c-defprov" }, provOptions(c.default_provider));
    const keyStoreBox = h("div", { id: "key-store", style: "margin-bottom:10px" });
    const provList = h("div", { id: "prov-list" });
    const provAddBtn = h("button", { class: "sm", id: "prov-add" }, "＋ 新增 OpenAI 相容服務");

    // ── 寫稿品質 ──
    const reconBox = h("input", { type: "checkbox", id: "c-recon", checked: c.reconcile_before_write !== false });
    const goalBox = h("input", { type: "checkbox", id: "c-goal", checked: c.goal_check_after_write !== false });
    const styleRetryBox = h("input", { type: "checkbox", id: "c-styleretry", checked: c.style_retry !== false });
    const styleRetryChunkedBox = h("input", { type: "checkbox", id: "c-styleretry-chunked", checked: !!c.style_retry_chunked });
    const wppcSel = h("select", { id: "c-wppc", style: "max-width:260px" },
      [
        ["0", "一次寫整章（預設）"],
        ["1", "每次 1 個情節點"],
        ["2", "每次 2 個情節點"],
        ["4", "每次 4 個情節點"],
        ["8", "每次 8 個情節點"],
      ].map(([v, lbl]) => h("option", { value: v, selected: String(c.write_points_per_call || 0) === v }, lbl)));
    const cpcSel = h("select", { id: "c-cpc", style: "max-width:260px" },
      [
        ["0", "自動（依最大輸出）"],
        ["2", "每批 2 章"],
        ["3", "每批 3 章"],
        ["4", "每批 4 章"],
        ["6", "每批 6 章"],
        ["8", "每批 8 章"],
      ].map(([v, lbl]) => h("option", { value: v, selected: String(c.cards_per_call || 0) === v }, lbl)));

    // ── 整章自動流程 ──
    const psevBoxes = ["必須修", "建議修", "提醒"].map((x) => h("label", { class: "cb" },
      h("input", { type: "checkbox", value: x, checked: (c.pipeline_severities || ["必須修", "建議修"]).includes(x) }),
      " " + x));
    const pmodeRadios = [
      ["stop", "寫一章停一章", c.pipeline_mode !== "continue"],
      ["continue", "連續寫到最後一章", c.pipeline_mode === "continue"],
    ].map(([v, label, checked]) => h("label", {},
      h("input", { type: "radio", name: "c-pmode", value: v, checked }),
      h("span", {}, label)));
    const pscheckBox = h("input", { type: "checkbox", id: "c-pscheck", checked: c.pipeline_style_check !== false });
    const pcoldBox = h("input", { type: "checkbox", id: "c-pcold", checked: !!c.pipeline_cold_read });
    const apeInput = h("input", { type: "number", id: "c-ape", min: "0", value: String(c.autopilot_every != null ? c.autopilot_every : 0) });
    const apsmInput = h("input", { type: "number", id: "c-apsm", min: "1", value: String(c.autopilot_stop_must != null ? c.autopilot_stop_must : 1) });
    const apssInput = h("input", { type: "number", step: "0.1", id: "c-apss", min: "1", value: String(c.autopilot_stop_style != null ? c.autopilot_stop_style : 2.4) });
    const pprovGrid = h("div", { class: "grid g4", id: "c-pprov" },
      AI_STEP_LABELS.map(([k, l]) => h("label", { class: "f" },
        h("span", {}, l),
        h("select", { "data-step": k },
          h("option", { value: "" }, "跟流程的執行者"),
          provOptions((c.pipeline_providers || {})[k])))));

    // ── 插圖設定 ──
    const illCard = h("div", { id: "ill-settings" });

    // ── 警示 ──
    const sfInput = h("input", { type: "number", id: "c-sf", value: String(c.stale_foreshadow) });
    const scInput = h("input", { type: "number", id: "c-sc", value: String(c.stale_character) });

    const saveBtn = h("button", { class: "primary", id: "c-save" }, "儲存設定");

    const TABS = [
      ["general", "一般與書庫"],
      ["ai", "雲端與 AI 連線"],
      ["runtime", "本機引擎與模型庫"],
      ["writing", "寫稿與自動流程"],
      ["illust", "插圖後端"],
      ["translate", "翻譯設定"],
    ];
    let curTab = FE.store.get("settings.tab", "general");
    if (!TABS.some(([id]) => id === curTab)) curTab = "general";

    const tabGeneral = h("div", { class: "tab-pane" + (curTab === "general" ? "" : " hidden"), "data-tp": "general" },
      FE.section("服務", { color: "ok", id: "ns-set-service", sub: location.origin },
        h("div", { class: "row", style: "align-items:flex-end" },
          h("label", { class: "f", style: "margin:0;width:160px" }, h("span", {}, "連接埠"), portInput),
          h("span", { class: "grow muted small" },
            "目前網址 ", h("code", {}, location.origin),
            (r.port !== r.running_port && r.running_port)
              ? ["　", h("span", { class: "badge b-warn" }, `已改成 ${r.port}，重新啟動後生效`)]
              : null),
          restartBtn),
        h("div", { class: "muted small", style: "margin-top:8px" },
          "改了連接埠、更新了工作台的程式檔，或服務怪怪的時候用。有任務在執行時無法重新啟動。",
          r.can_restart ? null : [h("br"), "目前的啟動方式不支援自動重新啟動，請關閉黑色視窗後重新執行 start.bat。"]),
        h("div", { class: "row", style: "align-items:flex-end;margin-top:12px" },
          h("label", { class: "f", style: "margin:0;width:260px" }, h("span", {}, "更新通道"), chSel),
          checkUpBtn)),
      FE.section("書庫", { color: "accent", id: "ns-set-library", sub: c.library || "" },
        h("label", { class: "f" }, h("span", {}, "書庫資料夾（每本書是裡面的一個子資料夾）"), libInput),
        h("div", { class: "muted small" }, r.library_exists ? "✓ 資料夾存在" : "✗ 資料夾不存在，儲存時會自動建立")),
      FE.section("警示", { color: "warn", id: "ns-set-alerts", collapsed: true },
        h("div", { class: "grid g2" },
          h("label", { class: "f" }, h("span", {}, "伏筆幾章沒出現就提醒"), sfInput),
          h("label", { class: "f" }, h("span", {}, "角色幾章沒登場就提醒"), scInput))));

    const tabAi = h("div", { class: "tab-pane" + (curTab === "ai" ? "" : " hidden"), "data-tp": "ai" },
      FE.section("AI 執行者", { color: "accent", id: "ns-set-ai-provs" },
        h("div", { class: "muted small", style: "margin-bottom:4px" },
          "Claude Code 用你的訂閱，會自己讀寫檔案，所有功能都能用。其他模型（Google Gemini、DeepSeek、本機 llama.cpp 等）由工作台組裝資料再送出，所有按鈕都能用，結果由工作台檢查後寫檔。"),
        h("label", { class: "f" }, h("span", {}, "預設執行者"), defProvSel),
        keyStoreBox,
        provList,
        h("div", {}, provAddBtn)),
      FE.section("Claude Code 執行者", { color: "info", id: "ns-set-claude", collapsed: !r.claude_found },
        h("div", { class: "kv", style: "margin-bottom:4px" },
          h("span", { class: "k" }, "偵測結果"),
          h("span", {}, r.claude_found
            ? [h("span", { class: "badge b-ok" }, "找到"), " ", h("code", {}, r.claude_found)]
            : h("span", { class: "badge b-bad" }, "找不到 claude 指令"))),
        h("label", { class: "f" }, h("span", {}, "claude 執行檔路徑（留空＝自動尋找）"), cmdInput),
        h("label", { class: "f" }, h("span", {}, "模型（留空＝Claude Code 預設）"), modelInput),
        h("label", { class: "f" }, h("span", {}, "權限模式"), permSel),
        h("label", { class: "f" }, h("span", {}, "額外允許讀取的資料夾（一行一個）"), dirsArea),
        h("div", { class: "muted small", style: "margin:-6px 0 4px" },
          "novel-* skills 已內建在工作台的 ", h("code", {}, "plugin"), " 資料夾，會自動載入，不用填。這裡只放你想讓 Claude 額外讀取的資料夾（例如參考資料）。"),
        h("label", { class: "f" }, h("span", {}, "額外允許的工具（一行一個）"), toolsArea),
        h("div", { class: "muted small" }, "預設允許 skill、python 檢查腳本與 git。Claude 會在書目錄裡執行，看不到書目錄以外的東西。")));

    const tabWriting = h("div", { class: "tab-pane" + (curTab === "writing" ? "" : " hidden"), "data-tp": "writing" },
      FE.section("寫稿品質（非 Claude 模型）", { color: "ok", id: "ns-set-quality" },
        h("label", { class: "cb" }, reconBox, " 寫章節前先做定稿對帳（多一次小呼叫，比對章綱事件和已定稿事實）", FE.helpTip("reconcile_before_write")),
        h("label", { class: "cb" }, goalBox, " 寫完候選稿後自動核對章綱（逐項附原文引句，由程式驗證）", FE.helpTip("goal_check_after_write")),
        h("label", { class: "cb" }, styleRetryBox, " 寫稿／去 AI 味後文風偏離門檻時自動重寫一次（重寫縮水逾兩成會自動保留原稿）", FE.helpTip("style_retry")),
        h("label", { class: "cb" }, styleRetryChunkedBox, " 分段寫作時也啟用文風重寫（預設略過，避免單次重寫壓縮篇幅）", FE.helpTip("style_retry_chunked")),
        h("label", { class: "f" }, h("span", {}, "每次寫幾個情節點（僅產候選稿）", FE.helpTip("write_points_per_call")), wppcSel),
        h("label", { class: "f" }, h("span", {}, "排章綱每批最多幾章（防截斷）", FE.helpTip("cards_per_call")), cpcSel),
        h("div", { class: "muted small" }, "用 Claude Code 寫稿時，對帳與核對寫在 novel-write skill 的流程裡；章節頁的「核對章綱」按鈕兩種執行者都能用。")),
      FE.section("整章自動流程", { color: "accent", id: "ns-set-pipeline" },
        h("div", { class: "muted small" },
          "章綱 → 寫章節（候選稿）→ 章綱核對 → 去 AI 味 → 文風檢查 → 審查意見 → 自動勾選 → 依勾選意見修訂 → 全部套用 → 定稿並回寫追蹤。7 個步驟各呼叫一次 AI；文風檢查、自動勾選、全部套用是本機計算，不呼叫模型。"),
        h("div", { class: "f" }, h("span", {}, "自動勾選哪些等級的審查意見")),
        h("div", { class: "row", id: "c-psev" }, psevBoxes),
        h("div", { class: "f" }, h("span", {}, "預設跑法")),
        h("div", { class: "seg compact", id: "c-pmode" }, pmodeRadios),
        h("div", { class: "muted small" }, "章綱核對發現沒寫到的情節點，會一併交給修訂。開始時也可以臨時改這兩項。"),
        h("label", { class: "cb" }, pscheckBox, " 文風檢查（本機計算，不花錢；關掉就跳過這一步）"),
        h("label", { class: "cb", title: "落差會列成「建議修」，要勾選這個等級才會交給修訂。" }, pcoldBox, " 審查後加跑冷讀審稿（每章多 2 次 AI 呼叫；開始時也可以臨時改）"),
        h("div", { class: "f" }, h("span", {}, "自動駕駛：每幾章停下來檢查一次（0＝不檢查）", FE.helpTip("autopilot"))),
        h("div", { class: "grid g3" },
          h("label", { class: "f" }, h("span", {}, "每幾章檢查"), apeInput),
          h("label", { class: "f" }, h("span", {}, "必須修幾項就停"), apsmInput),
          h("label", { class: "f" }, h("span", {}, "文風偏離幾倍就停"), apssInput)),
        h("div", { class: "muted small" }, "連續寫才有效。檢查點會看這幾章有沒有「必須修」與文風偏離，不及格就停在那一章等人（漂移線索只記錄、不停）。成本：每次檢查都是本機計算，不花錢。")),
      FE.section(h("span", {}, "各步驟的執行者（面板上對應的按鈕也預設用這裡的分配）", FE.helpTip("pipeline_providers")), { color: "warn", id: "ns-set-step-provs", collapsed: true },
        pprovGrid,
        h("div", { class: "muted small" }, "建議：寫章節、去 AI 味、修訂用寫作品質最好的模型；審查可以換另一個模型交叉檢查；定稿回寫追蹤會改寫時間線與伏筆，不建議交給小型本機模型。指定的執行者連不上時，流程會停在那一步。")));

    const runtimeHost = h("div", { id: "runtime-settings" });
    const tabRuntime = h("div", { class: "tab-pane" + (curTab === "runtime" ? "" : " hidden"), "data-tp": "runtime" }, runtimeHost);
    const tabIllust = h("div", { class: "tab-pane" + (curTab === "illust" ? "" : " hidden"), "data-tp": "illust" }, illCard);
    const transCard = h("div", { id: "ntrans-settings" });
    const tabTranslate = h("div", { class: "tab-pane" + (curTab === "translate" ? "" : " hidden"), "data-tp": "translate" }, transCard);
    const panes = [tabGeneral, tabAi, tabRuntime, tabWriting, tabIllust, tabTranslate];
    const tabBtns = TABS.map(([id, label]) => {
      const btn = h("button", { class: "tab" + (curTab === id ? " active" : ""), "data-tid": id }, label);
      btn.onclick = () => {
        curTab = id;
        FE.store.set("settings.tab", id);
        tabBtns.forEach((b) => b.classList.toggle("active", b.dataset.tid === id));
        panes.forEach((p) => p.classList.toggle("hidden", p.dataset.tp !== id));
      };
      return btn;
    });

    ctx.view(
      h("div", { class: "page-head sticky-head" },
        h("div", {}, h("h1", {}, "設定"), h("div", { class: "sub" }, `小說工作台 v${r.version || ""}`)),
        h("div", { class: "row" }, saveBtn)),
      h("div", { class: "tabs" }, tabBtns),
      tabGeneral, tabAi, tabRuntime, tabWriting, tabIllust, tabTranslate);

    renderIllSettings(illCard).catch(FE.fail);
    if (window.renderRuntimeSettings) window.renderRuntimeSettings(runtimeHost).catch(FE.fail);
    if (window.renderNtransSettings) window.renderNtransSettings(transCard).catch(FE.fail);
    attachPicker(libInput, { mode: "dir", title: "選擇書庫資料夾" });
    attachPicker(cmdInput, { mode: "file", title: "選擇 claude 執行檔" });
    attachPicker(dirsArea, { mode: "dir", title: "加入允許讀取的資料夾" }, true);

    const provs = JSON.parse(JSON.stringify((c.providers || []).filter((p) => p.type !== "claude_code")));
    const keys = {};
    const expandedProvs = new Set();

    function provCard(p, i) {
      const open = expandedProvs.has(p.id);
      const field = (label, input) => h("label", { class: "f" }, h("span", {}, label), input);
      const keyHint = S.keyStatus && S.keyStatus[p.id] ? h("span", { class: "badge " + (S.keyStatus[p.id].startsWith("secrets.json") ? "b-warn" : "b-ok") }, S.keyStatus[p.id]) : null;
      const keyInput = h("input", {
        type: "password", "data-key": "1", value: keys[p.id] || "",
        placeholder: S.keyStatus && S.keyStatus[p.id] ? "留空＝不變更" : "本機服務可留空",
      });
      const modelInput2 = h("input", { type: "text", "data-k": "model", value: p.model || "", list: "ml-" + i, placeholder: "按「測試連線」可以選" });
      const cjkInput = h("input", { type: "number", step: "0.05", min: "0.2", max: "3", "data-k": "cjk_token_ratio", value: p.cjk_token_ratio || "", placeholder: "自動", style: "flex:1" });
      const calibBtn = h("button", { class: "sm", "data-a": "calib", title: "llama.cpp 用 /tokenize 實際算" }, "校正");

      const isLocalLlama = p.id === "llamacpp";
      const localBanner = isLocalLlama
        ? h("div", { class: "row", style: "margin-bottom:10px;padding:8px 10px;border:1px solid var(--line);border-radius:8px;background:var(--accent-soft, rgba(108,140,255,0.08));justify-content:space-between;flex-wrap:wrap;gap:8px" },
            h("span", { class: "small" }, "此卡片僅供「長篇小說寫作」設定本機連線網址與上下文／輸出預算；實際載入哪顆 .gguf 模型請統一在「本機引擎與模型庫」選擇，寫稿時會自動啟動／熱切換。"),
            h("button", {
              class: "btn sm",
              type: "button",
              onclick: () => {
                curTab = "runtime";
                FE.store.set("settings.tab", "runtime");
                tabBtns.forEach((b) => b.classList.toggle("active", b.dataset.tid === "runtime"));
                panes.forEach((pn) => pn.classList.toggle("hidden", pn.dataset.tp !== "runtime"));
              },
            }, "前往本機引擎與模型庫選模型 →")
          )
        : null;

      const body = h("div", { class: "prov-body" + (open ? "" : " hidden"), style: "margin-top:10px" },
        localBanner,
        h("div", { class: "grid g2" },
          field("顯示名稱", h("input", { type: "text", "data-k": "name", value: p.name || "" })),
          field("網址（Base URL）", h("input", { type: "text", "data-k": "base_url", value: p.base_url || "", placeholder: "https://api.deepseek.com 或 http://127.0.0.1:8080/v1" })),
          field(isLocalLlama ? "模型別名（選填；實際 .gguf 由本機模型庫決定）" : "模型名稱", h("div", {}, modelInput2, h("datalist", { id: "ml-" + i }))),
          h("label", { class: "f" }, h("span", {}, "API 金鑰 ", keyHint), keyInput),
          field("或用環境變數名稱", h("input", { type: "text", "data-k": "key_env", value: p.key_env || "", placeholder: "例如 DEEPSEEK_API_KEY" })),
          field(["上下文長度（tokens）", FE.helpTip("context_tokens")], h("input", { type: "number", "data-k": "context_tokens", value: p.context_tokens == null ? "" : String(p.context_tokens) })),
          field(["最大輸出（tokens）", FE.helpTip("max_output")], h("input", { type: "number", "data-k": "max_output", value: p.max_output == null ? "" : String(p.max_output) })),
          field(["每個中文字約幾 token（估算上下文用；空白＝自動：DeepSeek 0.6、其他 1.2）", FE.helpTip("cjk_token_ratio")], h("div", { class: "row" }, cjkInput, p.type === "gemini" ? null : calibBtn)),
          field("溫度", h("input", { type: "number", step: "0.1", "data-k": "temperature", value: p.temperature == null ? "" : String(p.temperature) })),
          field("輸入價格（每百萬 tokens，美元，選填）", h("input", { type: "number", step: "0.01", "data-k": "price_in", value: String(p.price_in || 0) })),
          field("輸出價格（每百萬 tokens，美元，選填）", h("input", { type: "number", step: "0.01", "data-k": "price_out", value: String(p.price_out || 0) })),
          field(["上下文模式", FE.helpTip("context_mode")], h("select", { "data-k": "context_mode" },
            h("option", { value: "standard", selected: (p.context_mode || "standard") !== "compact" }, "標準（雲端預設）"),
            h("option", { value: "compact", selected: p.context_mode === "compact" }, "精簡（本機推薦：提早過濾追蹤表、略過寫作技法）")))));

      if (p.id !== "llamacpp") {
        const modelsBox = h("div", { "data-mchips": "", class: "small", style: "margin-top:6px" });
        const addmBtn = h("button", { class: "sm", "data-a": "addm" }, "新增模型");
        const rows = (p.models || []).map((m, j) => h("div", { class: "row", style: "gap:6px;margin-top:6px;flex-wrap:wrap" },
          h("input", { type: "text", "data-m": String(j), "data-mk": "id", value: m.id || "", placeholder: "模型代號", list: "ml-" + i, style: "width:190px" }),
          h("input", { type: "text", "data-m": String(j), "data-mk": "name", value: m.name || "", placeholder: "顯示名稱（選填）", style: "width:130px" }),
          h("input", { type: "number", "data-m": String(j), "data-mk": "context_tokens", value: m.context_tokens || "", placeholder: "上下文長度", style: "width:110px" }),
          h("input", { type: "number", "data-m": String(j), "data-mk": "max_output", value: m.max_output || "", placeholder: "最大輸出", style: "width:100px" }),
          h("input", { type: "number", step: "0.01", "data-m": String(j), "data-mk": "price_in", value: m.price_in || "", placeholder: "輸入價格", style: "width:90px" }),
          h("input", { type: "number", step: "0.01", "data-m": String(j), "data-mk": "price_out", value: m.price_out || "", placeholder: "輸出價格", style: "width:90px" }),
          h("input", { type: "number", step: "0.05", "data-m": String(j), "data-mk": "cjk_token_ratio", value: m.cjk_token_ratio || "", placeholder: "中文 token 比例", style: "width:120px" }),
          h("button", { class: "sm danger", "data-mdel": String(j), title: "移除這個模型" }, "✕")));
        body.append(
          h("div", { class: "reason-box" },
            h("div", { class: "row", style: "margin-bottom:4px" },
              h("b", { class: "small" }, "可用模型"),
              h("span", { class: "muted small" },
                `預設模型是上面的「模型名稱」。這裡加上其他模型後，各處的執行者選單就能選「${p.name || p.id} · 模型」；金鑰共用，空白的欄位沿用上面的設定。`),
              h("span", { class: "grow" }),
              addmBtn),
            (p.models || []).length
              ? h("div", { class: "row muted small", style: "gap:6px;margin-top:4px;flex-wrap:wrap" },
                h("span", { style: "width:190px" }, "模型代號"),
                h("span", { style: "width:130px" }, "顯示名稱"),
                h("span", { style: "width:110px" }, "上下文長度"),
                h("span", { style: "width:100px" }, "最大輸出"),
                h("span", { style: "width:90px" }, "輸入價格"),
                h("span", { style: "width:90px" }, "輸出價格"),
                h("span", { style: "width:120px" }, "每個中文字幾 token"))
              : null,
            rows.length ? rows : h("div", { class: "muted small" }, "還沒有其他模型。按「測試連線／抓模型清單」後，可以從清單點選加入。"),
            modelsBox));
      }

      body.append(
        h("label", { class: "cb" }, h("input", { type: "checkbox", "data-k": "json_mode", checked: p.json_mode !== false }), " 支援 JSON 模式（response_format）"));
      if (p.type === "gemini") {
        body.append(
          h("label", { class: "cb" }, h("input", { type: "checkbox", "data-k": "safety_relax", checked: p.safety_relax !== false }), " 安全過濾調至最寬鬆（BLOCK_NONE，減少小說情節被誤擋）"));
      }
      body.append(
        h("div", { class: "reason-box" },
          h("div", { class: "row", style: "margin-bottom:6px" },
            h("b", { class: "small" }, "思考強度", FE.helpTip("reasoning_stages")),
            h("span", { class: "muted small" }, "推理模型的思考也算在輸出 token 裡；整理 JSON 這類格式任務通常可以關閉。")),
          h("label", { class: "f" }, h("span", {}, "控制方式", FE.helpTip("reasoning_adapter")), h("select", { "data-r": "adapter" },
            Object.entries(RM.adapters || {}).map(([k, v]) => h("option", { value: k, selected: ((p.reasoning || {}).adapter || "none") === k }, v)))),
          h("div", { class: "grid g4" },
            Object.entries(RM.stages || {}).map(([st, lbl]) => h("label", { class: "f" },
              h("span", {}, lbl),
              h("select", { "data-r": st },
                (RM.efforts || []).map((e) => h("option", { value: e, selected: ((p.reasoning || {})[st] || "") === e }, EFFORT_LABEL[e]))))))),
        h("div", { class: "prov-reason" },
          h("div", { class: "row", style: "margin-bottom:6px" },
            h("b", { class: "small" }, "各階段溫度", FE.helpTip("stage_temperatures")),
            h("span", { class: "muted small" }, "留空沿用上方預設溫度；寫稿可偏高（0.8～1.0），審查與結構化 JSON 建議偏低（0.1～0.3）。")),
          h("div", { class: "grid g4" },
            Object.entries(RM.stages || {}).map(([st, lbl]) => h("label", { class: "f" },
              h("span", {}, lbl),
              h("input", {
                type: "number", step: "0.05", min: "0", max: "2", "data-st": st,
                placeholder: `沿用（${p.temperature != null ? p.temperature : 0.8}）`,
                value: ((p.stage_temperatures || {})[st] != null && (p.stage_temperatures || {})[st] !== "") ? String(p.stage_temperatures[st]) : "",
              }))))),
        h("label", { class: "f" }, h("span", {}, "額外參數（JSON，會合併進請求，選填）"),
          h("textarea", { "data-k": "extra", rows: "2", placeholder: '例如 {"top_p": 0.95}' },
            p.extra && Object.keys(p.extra).length ? JSON.stringify(p.extra) : "")));

      const card = h("div", { class: "prov-card", "data-i": String(i) },
        h("div", { class: "row prov-head", "data-a": "toggle-head" },
          h("b", {}, p.name || p.id),
          h("span", { class: "badge" }, p.id),
          p.model ? h("span", { class: "badge" }, p.model) : null,
          keyHint,
          h("span", { class: "grow" }),
          h("button", { class: "sm", "data-a": "test" }, "測試連線／抓模型清單"),
          h("button", { class: "sm ghost", "data-a": "toggle" }, open ? "收起" : "展開設定"),
          h("button", { class: "sm danger", "data-a": "del" }, "刪除")),
        body,
        h("div", { class: "small muted", "data-msg": "", style: "margin-top:4px" }));

      return card;
    }

    function renderProvs() {
      provList.replaceChildren(...(provs.length
        ? provs.map((p, i) => provCard(p, i))
        : [h("div", { class: "muted small", style: "margin-bottom:8px" }, "沒有其他服務。")]));

      // 重新綁事件（每次重畫都重綁，和舊版一樣）
      provList.querySelectorAll(".prov-card").forEach((card) => {
        const i = +card.dataset.i;
        card.querySelectorAll("[data-k]").forEach((inp) => {
          inp.oninput = inp.onchange = () => {
            const k = inp.dataset.k;
            provs[i][k] = inp.type === "checkbox" ? inp.checked : inp.value;
          };
        });
        card.querySelector("[data-key]").oninput = (ev) => { keys[provs[i].id] = ev.target.value; };
        card.querySelectorAll("[data-mk]").forEach((inp) => {
          inp.oninput = () => {
            const m = provs[i].models[+inp.dataset.m];
            m[inp.dataset.mk] = inp.value.trim();
          };
        });
        card.querySelectorAll("[data-mdel]").forEach((b) => {
          b.onclick = () => { provs[i].models.splice(+b.dataset.mdel, 1); renderProvs(); };
        });
        if (card.querySelector('[data-a="addm"]')) {
          card.querySelector('[data-a="addm"]').onclick = () => {
            provs[i].models = provs[i].models || [];
            provs[i].models.push({ id: "" });
            renderProvs();
          };
        }
        const chips = (models) => {
          const box = card.querySelector("[data-mchips]");
          if (!box) return;
          const have = new Set([provs[i].model, ...(provs[i].models || []).map((m) => m.id)]);
          const left = models.filter((m) => !have.has(m));
          box.replaceChildren(...(left.length
            ? [h("span", { class: "muted" }, "點一下加入："),
              ...left.map((m) => h("button", {
                class: "sm ghost", "data-addm": m,
                onclick: () => { provs[i].models = provs[i].models || []; provs[i].models.push({ id: m }); renderProvs(); },
              }, "＋ " + m))]
            : []));
        };
        if (provs[i]._fetched) chips(provs[i]._fetched);
        card.querySelectorAll("[data-r]").forEach((sel) => {
          sel.onchange = () => {
            provs[i].reasoning = Object.assign({}, provs[i].reasoning || {}, { [sel.dataset.r]: sel.value });
          };
        });
        card.querySelectorAll("[data-st]").forEach((inp) => {
          const syncSt = () => {
            const cur = Object.assign({}, provs[i].stage_temperatures || {});
            const v = inp.value.trim();
            if (v === "") delete cur[inp.dataset.st];
            else cur[inp.dataset.st] = parseFloat(v);
            provs[i].stage_temperatures = cur;
          };
          inp.oninput = syncSt;
          inp.onchange = syncSt;
        });
        const calibEl = card.querySelector('[data-a="calib"]');
        if (calibEl) calibEl.onclick = async () => {
          const msg = card.querySelector("[data-msg]");
          msg.textContent = "校正中……";
          try {
            await saveProvs();
            const rr = await FE.api("/api/providers/" + enc(provs[i].id) + "/calibrate", { method: "POST", signal });
            provs[i].cjk_token_ratio = rr.ratio;
            card.querySelector('[data-k="cjk_token_ratio"]').value = rr.ratio;
            await saveProvs();
            msg.replaceChildren(h("span", { class: "badge b-ok" }, "已校正"), ` 每個中文字約 ${rr.ratio} token，已儲存`);
          } catch (e) {
            msg.replaceChildren(h("span", { class: "badge b-bad" }, "無法校正"), " " + (e.message || String(e)));
          }
        };
        const toggleCard = () => {
          const id = provs[i].id;
          if (expandedProvs.has(id)) expandedProvs.delete(id);
          else expandedProvs.add(id);
          const nowOpen = expandedProvs.has(id);
          card.querySelector(".prov-body").classList.toggle("hidden", !nowOpen);
          card.querySelector('[data-a="toggle"]').textContent = FE.t(nowOpen ? "收起" : "展開設定");
        };
        card.querySelector('[data-a="toggle"]').onclick = (ev) => { ev.stopPropagation(); toggleCard(); };
        card.querySelector('[data-a="toggle-head"]').onclick = (ev) => {
          if (ev.target.closest("button")) return;
          toggleCard();
        };
        card.querySelector('[data-a="del"]').onclick = async () => {
          if (await FE.confirm("刪除這個服務設定？")) { provs.splice(i, 1); renderProvs(); }
        };
        card.querySelector('[data-a="test"]').onclick = async () => {
          const msg = card.querySelector("[data-msg]");
          msg.textContent = "連線中……";
          try {
            await saveProvs();
            const rr = await FE.api("/api/providers/" + enc(provs[i].id) + "/models", { method: "POST", signal });
            card.querySelector("#ml-" + i).replaceChildren(...rr.models.map((m) => h("option", { value: m })));
            msg.replaceChildren(h("span", { class: "badge b-ok" }, "連線成功"), ` 可用模型：${rr.models.map((m) => m).join("、") || "（伺服器沒有列出）"}`);
            provs[i]._fetched = rr.models;
            chips(rr.models);
            if (!provs[i].model && rr.models.length === 1) {
              provs[i].model = rr.models[0];
              card.querySelector('[data-k="model"]').value = rr.models[0];
            }
          } catch (e) {
            msg.replaceChildren(h("span", { class: "badge b-bad" }, "失敗"), " " + (e.message || String(e)));
          }
        };
      });
    }

    function renderKeyStore() {
      if (r.key_store) {
        if (r.secrets_pending) {
          const migrateBtn = h("button", { class: "sm primary", id: "key-mig" }, `搬進${r.key_store}`);
          migrateBtn.onclick = async () => {
            try {
              const m = await FE.api("/api/secrets/migrate", { method: "POST", signal });
              Object.assign(r, m);
              S.keyStatus = m.key_status;
              FE.toast(m.left ? `搬了 ${m.moved} 個，還有 ${m.left} 個沒搬成功` : `已搬進${m.key_store}，secrets.json 已刪除`, m.left ? "err" : undefined);
              renderKeyStore();
              renderProvs();
            } catch (e) { FE.fail(e); }
          };
          keyStoreBox.replaceChildren(h("div", { class: "alert warn" },
            h("span", { class: "k" }, "金鑰"),
            h("span", { class: "t" },
              `secrets.json 裡還有 ${r.secrets_pending} 個 API 金鑰。搬進${r.key_store}後，由系統加密並綁定你的登入帳號，專案資料夾裡就不會留金鑰檔。`),
            migrateBtn));
        } else {
          keyStoreBox.replaceChildren(h("div", { class: "muted small" },
            `新輸入的 API 金鑰會存進${r.key_store}（由系統加密，綁定你的登入帳號），不放在專案資料夾。`));
        }
      } else {
        keyStoreBox.replaceChildren(h("div", { class: "muted small" },
          "這台電腦沒有可用的系統金鑰庫，API 金鑰存在工作台資料夾的 secrets.json（不會進 git）。"));
      }
    }

    const saveProvs = async () => {
      const rr = await FE.api("/api/providers", { method: "POST", body: { providers: provs, keys }, signal });
      S.config = rr.config;
      S.keyStatus = rr.key_status;
      Object.keys(keys).forEach((k) => delete keys[k]);
      Panel.renderProv();
      return rr;
    };

    renderProvs();
    renderKeyStore();

    provAddBtn.onclick = () => {
      let n = 1;
      while (provs.find((p) => p.id === "custom" + n)) n++;
      const nid = "custom" + n;
      provs.push({
        id: nid, type: "openai", name: `自訂服務 ${n}`, base_url: "", model: "", key_env: "",
        context_tokens: 32768, max_output: 4096, temperature: 0.8, json_mode: true, price_in: 0, price_out: 0, extra: {},
      });
      expandedProvs.add(nid);
      renderProvs();
    };

    restartBtn.onclick = async () => {
      const newPort = parseInt(portInput.value, 10);
      if (newPort && newPort !== r.port) {
        try { await FE.api("/api/config", { method: "POST", body: { port: newPort }, signal }); }
        catch (e) { return FE.fail(e); }
      }
      restartServer();
    };

    saveBtn.onclick = async () => {
      try {
        await saveProvs();
        if (typeof illCard._saveIllSettings === "function") await illCard._saveIllSettings();
        const r2 = await FE.api("/api/config", {
          method: "POST",
          signal,
          body: {
            default_provider: defProvSel.value,
            library: libInput.value.trim(), claude_cmd: cmdInput.value.trim(), model: modelInput.value.trim(),
            permission_mode: permSel.value,
            allowed_tools: toolsArea.value.split(String.fromCharCode(10)).map((s) => s.trim()).filter(Boolean),
            add_dirs: dirsArea.value.split(String.fromCharCode(10)).map((s) => s.trim()).filter(Boolean),
            reconcile_before_write: reconBox.checked, goal_check_after_write: goalBox.checked,
            style_retry: styleRetryBox.checked, style_retry_chunked: styleRetryChunkedBox.checked,
            write_points_per_call: parseInt(wppcSel.value, 10) || 0,
            cards_per_call: parseInt(cpcSel.value, 10) || 0,
            pipeline_severities: Array.from(document.querySelectorAll("#c-psev input:checked")).map((x) => x.value),
            pipeline_mode: document.querySelector('input[name="c-pmode"]:checked').value,
            pipeline_style_check: pscheckBox.checked,
            pipeline_cold_read: pcoldBox.checked,
            autopilot_every: parseInt(apeInput.value, 10) || 0,
            autopilot_stop_must: parseInt(apsmInput.value, 10) || 1,
            autopilot_stop_style: parseFloat(apssInput.value) || 2.4,
            pipeline_providers: Object.fromEntries(Array.from(document.querySelectorAll("#c-pprov select")).map((x) => [x.dataset.step, x.value])),
            stale_foreshadow: Math.max(1, parseInt(sfInput.value, 10) || 20), stale_character: Math.max(1, parseInt(scInput.value, 10) || 15), create_library: true,
            port: parseInt(portInput.value, 10) || r.port,
            update_channel: chSel.value,
          },
        });
        S.config = r2.config;
        S.claudeFound = r2.claude_found;
        S.keyStatus = r2.key_status;
        S.books = (await FE.api("/api/books", { signal })).books;
        Panel.renderProv();
        Panel.renderActions();
        FE.toast(r2.removed_bash ? "已儲存（基於安全預設，已略過 Bash 工具授權）" : "已儲存");
        await FE.route();
      } catch (e) { FE.fail(e); }
    };
  }

  nsPage("settings", "settings", { clearBook: true }, render);
})();
