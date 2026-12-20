/* 場景沙盒（Scene Sandbox）前端頁面：
 * 路由：
 *   #/sandbox       沙盒世界列表與建立
 *   #/sandbox/:id   四分頁沙盒工作台（世界圖譜與資產 / 人物與秘密 / 時間軸與時鐘 / 場景沙盒房）
 * 嚴格使用 FE.h 構建 DOM，絕不使用 innerHTML。
 */
(function () {
  "use strict";

  const { h, toast, fail, modal } = FE;
  const API = "/api/sandbox";
  const GENRE_LABELS = {
    scifi: "科幻／太空歌劇",
    fantasy: "奇幻／異世界／西幻",
    xianxia: "仙俠／玄幻／武俠",
    urban: "現代都市／職場",
    mystery: "懸疑／推理／驚悚",
    romance: "戀愛／情感／輕小說",
    military: "歷史／軍事／權謀",
    dark: "暗黑／成人／官能向",
  };

  function actionModal({ title, body, okLabel, onOk, wide }) {
    return modal({
      title,
      body,
      wide: Boolean(wide),
      foot: (close) => [
        h("button", { class: "btn", type: "button", onclick: () => close(false) }, "取消"),
        h("button", {
          class: "btn primary",
          type: "button",
          onclick: async () => {
            try {
              const ok = await onOk();
              if (ok !== false) close(true);
            } catch (err) {
              fail(err);
            }
          },
        }, okLabel || "確定"),
      ],
    });
  }

  let healthCache = null;
  async function ensureHealth() {
    if (!healthCache) healthCache = await FE.api(API + "/health");
    return healthCache;
  }

  function confirmDeleteWorld(w, onDeleted) {
    const wid = w.id;
    const wtitle = w.title || wid;
    actionModal({
      title: "刪除沙盒世界（第 1／2 次確認）",
      body: h("div", { class: "sb-col" },
        h("p", { style: "margin:0" }, "即將永久刪除沙盒世界「" + wtitle + "」（ID：" + wid + "）及其底下的所有推演場次、圖譜、角色、快照與知識庫。"),
        h("small", { style: "color:var(--muted)" }, "注意：此操作不會刪除主書庫中的任何原始書本檔案。")),
      okLabel: "下一步：最終確認",
      onOk: () => {
        setTimeout(() => {
          const confirmIn = h("input", { class: "input", placeholder: "請輸入世界 ID：" + wid });
          actionModal({
            title: "最終確認：永久刪除「" + wtitle + "」",
            body: h("div", { class: "sb-col" },
              h("p", { style: "margin:0;color:#b42318" }, "此動作無法復原。請輸入下方的世界 ID 以確認刪除："),
              h("code", { style: "padding:4px 8px;background:var(--bg-soft);border-radius:4px;align-self:flex-start" }, wid),
              confirmIn),
            okLabel: "永久刪除這個世界",
            onOk: async () => {
              if (confirmIn.value.trim() !== wid) {
                toast("輸入的世界 ID 不相符，已取消刪除", "warn");
                return false;
              }
              await FE.api(API + "/worlds/" + encodeURIComponent(wid), { method: "DELETE" });
              toast("已刪除沙盒世界：" + wtitle, "ok");
              if (typeof onDeleted === "function") await onDeleted();
              return true;
            },
          });
        }, 0);
        return true;
      },
    });
  }

  /* ── 移植自 chat-studio 的尾端選項自動偵測（點擊直接送出 / ✎ 帶入輸入框修改） ── */
  function cleanOptionText(raw) {
    return String(raw || "")
      .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
      .replace(/[*_`~]+/g, "")
      .replace(/\s+/g, " ")
      .trim();
  }

  function extractQuickOptions(md) {
    const stripped = String(md || "").replace(/```[\s\S]*?```/g, "\n");
    const rawLines = stripped.split(/\r?\n/);
    const lines = [];
    for (let i = 0; i < rawLines.length; i += 1) {
      const t = rawLines[i].trim();
      if (t) lines.push(t);
    }
    if (lines.length < 2) return [];

    const CIRCLED = "①②③④⑤⑥";
    const ZH_NUM = "一二三四五六";
    const parseLine = (line) => {
      const s = line.replace(/^[>\-*•+\s]+/, "").trim();
      let m = s.match(/^(?:#{1,4}\s*)?(?:[*_【\[]+)?(選項|方案|路線|方向|分支|選擇)\s*([A-Fa-f1-6一二三四五六])(?:[*_】\]]+)?\s*[:：\-—.、\s]\s*(.+)$/);
      if (m) {
        const rawIdx = m[2].toUpperCase();
        let ord = -1;
        if (/^[1-6]$/.test(rawIdx)) ord = Number(rawIdx);
        else if (/^[A-F]$/.test(rawIdx)) ord = rawIdx.charCodeAt(0) - 64;
        else if (ZH_NUM.includes(rawIdx)) ord = ZH_NUM.indexOf(rawIdx) + 1;
        if (ord > 0) return { kind: "labeled", ord, key: m[1] + rawIdx, label: cleanOptionText(m[3]) };
      }
      m = s.match(/^(?:[*_]+)?[（(【\[]?\s*([A-F])\s*[）)】\]\.、:：\)](?:[*_]+)?\s+(.+)$/);
      if (m) return { kind: "letter", ord: m[1].charCodeAt(0) - 64, key: m[1], label: cleanOptionText(m[2]) };
      m = s.match(/^(?:[*_]+)?([①②③④⑤⑥])(?:[*_]+)?\s*[:：、.\s]?\s*(.+)$/);
      if (m) return { kind: "circled", ord: CIRCLED.indexOf(m[1]) + 1, key: m[1], label: cleanOptionText(m[2]) };
      m = s.match(/^(?:[*_]+)?[（(【\[]?\s*([1-6])\s*[）)】\]\.、:：\)](?:[*_]+)?\s+(.+)$/);
      if (m) return { kind: "num", ord: Number(m[1]), key: m[1], label: cleanOptionText(m[2]) };
      return null;
    };

    const startIdx = Math.max(0, lines.length - 32);
    const hits = [];
    for (let i = startIdx; i < lines.length; i += 1) {
      const p = parseLine(lines[i]);
      if (p && p.label && p.label.length >= 2) hits.push(Object.assign({ idx: i }, p));
    }
    if (hits.length >= 2) {
      const last = hits[hits.length - 1];
      if (lines.length - 1 - last.idx <= 6) {
        const group = [last];
        for (let j = hits.length - 2; j >= 0; j -= 1) {
          const cur = hits[j];
          const next = group[0];
          if (cur.kind !== next.kind) continue;
          if (cur.ord === next.ord - 1 && next.idx - cur.idx <= 5) group.unshift(cur);
          if (group[0].ord === 1) break;
        }
        if (group.length >= 2 && group.length <= 6 && group[0].ord === 1) {
          let ok = true;
          if (group[0].kind === "num") {
            const nearEnd = (lines.length - 1 - group[group.length - 1].idx) <= 4;
            const ctx = lines.slice(Math.max(0, group[0].idx - 3), group[0].idx)
              .concat(lines.slice(group[group.length - 1].idx + 1));
            const hasHint = /[？?]|選擇|哪個|哪一|方案|路線|走向|接下來|下一步|你想|你要|請問|怎麼做|決定/.test(ctx.join(" "));
            const avgLen = group.reduce((a, x) => a + x.label.length, 0) / group.length;
            if ((!nearEnd && !hasHint) || (!hasHint && avgLen > 90)) ok = false;
          }
          if (ok) {
            return group.map((it) => ({
              key: it.key,
              label: it.label,
              short: it.label.length > 56 ? it.label.slice(0, 54) + "…" : it.label,
              sendText: "我選 " + it.key + "：" + it.label,
            }));
          }
        }
      }
    }

    const bracketHits = [];
    let curGroup = "";
    for (let i = startIdx; i < lines.length; i += 1) {
      const raw = lines[i];
      const grp = raw.match(/^(?:#{1,4}\s+|\*\*)([^*\n]{1,24}?)(?:\*\*)?\s*$/);
      if (grp && !/[【\[]/.test(raw) && !/^[>\-*•+]\s+/.test(raw)) {
        curGroup = cleanOptionText(grp[1]);
        continue;
      }
      const bm = raw.match(/^(?:[>\-*•+]+\s+)?(?:[*_]+)?【([^】]{1,40})】(?:[*_]+)?(?:\s*[:：\-—]\s*(.+))?$/);
      if (bm) {
        const title = cleanOptionText(bm[1]);
        const detail = cleanOptionText(bm[2] || "");
        if (!title || /^(自由輸入|自行輸入|自訂)$/.test(title)) continue;
        const full = detail ? (title + "：" + detail) : title;
        bracketHits.push({
          idx: i,
          key: curGroup ? curGroup.replace(/\s+/g, "").slice(0, 6) : "▶",
          label: full,
          short: full.length > 56 ? full.slice(0, 54) + "…" : full,
          sendText: "【" + title + "】" + (detail ? " " + detail : ""),
        });
      }
    }
    if (bracketHits.length >= 2 && bracketHits.length <= 12) {
      const lastB = bracketHits[bracketHits.length - 1];
      if (lines.length - 1 - lastB.idx <= 6) return bracketHits;
    }
    return [];
  }

  function quickOptionsBox(options, onSend, onFill, disabled) {
    if (!options || !options.length) return null;
    return h("div", { class: "sb-quick-opts" },
      h("small", { class: "sb-quick-opts-title" }, "偵測到可選走向（點選直接推演，點 ✎ 可帶入輸入框修改）："),
      h("div", { class: "sb-quick-opts-list" },
        ...options.map((opt) => h("div", { class: "sb-quick-opt" },
          h("button", {
            class: "sb-quick-opt-btn",
            type: "button",
            disabled: Boolean(disabled),
            title: opt.label,
            onclick: () => { if (!disabled) onSend(opt.sendText); },
          }, h("span", { class: "sb-quick-opt-key" }, opt.key), " ", opt.short),
          h("button", {
            class: "btn sm sb-quick-opt-edit",
            type: "button",
            disabled: Boolean(disabled),
            title: "帶入輸入框修改後再送出",
            onclick: () => { if (!disabled) onFill(opt.sendText); },
          }, "✎")))));
  }

  function svgEl(tag, attrs, children) {
    const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
    Object.entries(attrs || {}).forEach(([k, v]) => el.setAttribute(k, String(v)));
    (children || []).forEach((c) => { if (c) el.appendChild(c); });
    return el;
  }

  function renderNodeGraph(graph) {
    const nodes = (graph && graph.nodes) || [];
    const routes = (graph && graph.routes) || [];
    const byId = {};
    nodes.forEach((n) => { byId[n.id] = n; });
    const lines = routes.map((r) => {
      const a = byId[r.from];
      const b = byId[r.to];
      if (!a || !b) return null;
      return svgEl("line", {
        x1: a.pos.x, y1: a.pos.y, x2: b.pos.x, y2: b.pos.y,
        stroke: r.is_supply_line ? "#8a3b2e" : "#888",
        "stroke-width": r.is_supply_line ? 3 : 2,
        "stroke-dasharray": r.is_supply_line ? "none" : "5,4",
      });
    });
    const circles = nodes.map((n) => svgEl("g", {}, [
      svgEl("circle", { cx: n.pos.x, cy: n.pos.y, r: 16, fill: "#fff", stroke: "#8a3b2e", "stroke-width": 2.5 }),
      svgEl("text", { x: n.pos.x, y: n.pos.y + 30, "text-anchor": "middle", "font-size": 12, fill: "#222" },
        [document.createTextNode(n.name || n.id)]),
    ]));
    return h("div", { class: "sb-map-box" },
      svgEl("svg", { viewBox: "0 0 800 340" }, [...lines, ...circles]));
  }

  /* ── 列表頁：#/sandbox ── */
  async function renderList(root) {
    root.replaceChildren(h("div", { class: "card" }, "載入場景沙盒中…"));
    try {
      const [info, data] = await Promise.all([ensureHealth(), FE.api(API + "/worlds")]);
      const worlds = data.worlds || [];

      const openCreateModal = () => {
        const titleInput = h("input", { class: "input", placeholder: "例如：銀河邊境危機、王都暗流" });
        const calInput = h("input", { class: "input", value: "宇宙曆" });
        const timeInput = h("input", { class: "input", value: "796年4月" });
        const selected = new Set(["military"]);
        const genreBtns = Object.keys(info.genres || GENRE_LABELS).map((k) => {
          const btn = h("button", {
            type: "button",
            class: "btn sm" + (selected.has(k) ? " primary" : ""),
            onclick: () => {
              if (selected.has(k) && selected.size > 1) selected.delete(k);
              else selected.add(k);
              btn.className = "btn sm" + (selected.has(k) ? " primary" : "");
            },
          }, GENRE_LABELS[k] || k);
          return btn;
        });

        const body = h("div", { class: "sb-col" },
          h("label", {}, "世界名稱"), titleInput,
          h("label", {}, "混搭題材模組（至少選一類）"), h("div", { class: "sb-row", style: "flex-wrap:wrap;gap:6px;" }, ...genreBtns),
          h("label", {}, "曆法名稱"), calInput,
          h("label", {}, "初始時間"), timeInput,
        );
        actionModal({
          title: "建立新沙盒世界",
          body,
          okLabel: "建立",
          onOk: async () => {
            const title = titleInput.value.trim();
            if (!title) { toast("請輸入世界名稱", "warn"); return false; }
            const res = await FE.api(API + "/worlds", {
              method: "POST",
              body: { title, genres: Array.from(selected), calendar: calInput.value.trim(), current_time: timeInput.value.trim() },
            });
            location.hash = "#/sandbox/" + encodeURIComponent(res.world.id);
            return true;
          },
        });
      };

      const cards = worlds.map((w) => h("div", {
        class: "card sb-world-card",
        onclick: () => { location.hash = "#/sandbox/" + encodeURIComponent(w.id); },
      },
      h("div", { class: "sb-row", style: "justify-content:space-between;align-items:flex-start" },
        h("strong", {}, w.title),
        h("button", {
          class: "btn sm",
          type: "button",
          style: "color:#b42318",
          onclick: (e) => {
            e.stopPropagation();
            confirmDeleteWorld(w, () => renderList(root));
          },
        }, "刪除")),
      h("div", { class: "sb-badges" },
        ...(w.genres || []).map((g) => h("span", { class: "sb-badge" }, GENRE_LABELS[g] || g)),
        w.source_book_id ? h("span", { class: "sb-badge sb-badge-muted" }, "連結：" + w.source_book_id) : null),
      h("small", { style: "color:var(--muted)" }, (w.calendar || "") + " " + (w.current_time || ""))));

      root.replaceChildren(
        h("div", { class: "sb-wrap" },
          h("div", { class: "sb-header" },
            h("div", {},
              h("h2", { style: "margin:0" }, "場景沙盒"),
              h("small", { style: "color:var(--muted)" }, "以世界圖譜、情報隔離與可調式 Prompt 進行人物驅動推演（支援多題材混搭）")),
            h("button", { class: "btn primary", type: "button", onclick: openCreateModal }, "＋ 建立新世界")),
          worlds.length
            ? h("div", { class: "sb-grid-worlds" }, ...cards)
            : h("div", { class: "card" }, "尚未建立任何沙盒世界。點右上角「＋ 建立新世界」開始，或建立後從主區書本一鍵唯讀匯入設定集。")));
    } catch (err) {
      fail(err);
    }
  }

  /* ── 單一世界工作台：#/sandbox/:id ── */
  async function renderWorld(root, worldId, initialRunId) {
    root.replaceChildren(h("div", { class: "card" }, "載入世界資料中…"));
    let tab = initialRunId ? "room" : "map";
    let world = null;
    let info = null;
    let books = [];
    let mdTemplates = [];
    let kbState = { items: [], cs_kbs: [] };
    let selectedTplId = "military_council";
    let activeRun = null;
    let promptOpen = false;
    let zenMode = false;
    let generating = false;
    let pendingPrompt = "";
    let lastGenError = "";
    let genStartMs = 0;
    let genTimer = null;
    const genElapsedEls = new Set();
    const fmtElapsed = () => Math.max(0, Math.floor((Date.now() - genStartMs) / 1000)) + "s";
    const stopGenTimer = () => {
      if (genTimer) { clearInterval(genTimer); genTimer = null; }
      genElapsedEls.clear();
    };
    const startGenTimer = () => {
      stopGenTimer();
      genStartMs = Date.now();
      genTimer = setInterval(() => {
        const txt = "已等待 " + fmtElapsed();
        genElapsedEls.forEach((el) => {
          if (el && el.isConnected) el.textContent = txt;
          else genElapsedEls.delete(el);
        });
      }, 1000);
    };
    let fontSize = (() => {
      try {
        const v = Number(localStorage.getItem("sb_font_size") || 16);
        return Number.isFinite(v) ? Math.max(14, Math.min(24, v)) : 16;
      } catch (_e) {
        return 16;
      }
    })();
    const setFontSize = (next) => {
      fontSize = Math.max(14, Math.min(24, Number(next) || 16));
      try { localStorage.setItem("sb_font_size", String(fontSize)); } catch (_e) {}
      refresh();
    };
    const onZenKey = (e) => {
      if (e.key === "Escape" && zenMode) {
        zenMode = false;
        refresh();
      }
    };
    let promptDraft = {
      scene_preset: "council_debate",
      pov: "third_multi",
      rating: "dramatic",
      option_mode: "interactive",
      system_prompt_mode: "append",
      pure_prose: false,
      hidden_stats: false,
      provider_id: "",
      custom_system: "",
    };

    async function reloadWorld() {
      world = await FE.api(API + "/worlds/" + encodeURIComponent(worldId));
    }

    async function reloadTemplates() {
      const res = await FE.api(API + "/templates");
      mdTemplates = res.templates || [];
      if (mdTemplates.length && !mdTemplates.some((t) => t.id === selectedTplId)) {
        selectedTplId = mdTemplates[0].id;
      }
    }

    async function reloadKb() {
      try {
        kbState = await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/kb");
      } catch (_e) {
        kbState = { items: [], cs_kbs: [] };
      }
    }

    function openTemplateEditorModal(tpl) {
      const isNew = !tpl;
      const idIn = h("input", {
        class: "input",
        value: isNew ? "" : tpl.id,
        disabled: !isNew,
        placeholder: "英文檔名 ID（例：cyberpunk_heist）",
      });
      const defaultRaw = "---\nname: 新場景模板\ncategory: 自訂\ngenres: [military, scifi, fantasy]\ndescription: 自訂場景推演規則。\n---\n\n請在此輸入你的場景指導 Prompt…\n";
      const textIn = h("textarea", { class: "input", rows: 14, style: "font-family:ui-monospace,monospace;font-size:13px" }, isNew ? defaultRaw : (tpl.raw || ""));
      actionModal({
        title: isNew ? "新增 Markdown Prompt 模板（.md）" : ("編輯模板：" + tpl.filename),
        wide: true,
        body: h("div", { class: "sb-col" },
          h("small", { style: "color:var(--muted)" }, "實際存檔位置：<書庫>/_sandbox/_templates/*.md，也可直接用外部編輯器開啟修改。"),
          h("label", {}, "模板 ID（檔名）"), idIn,
          h("label", {}, "Markdown 內容（含 YAML 檔頭）"), textIn),
        okLabel: "儲存模板",
        onOk: async () => {
          const tid = (idIn.value || "").trim().replace(/\.md$/i, "");
          if (!tid) { toast("請輸入模板 ID", "warn"); return false; }
          const saved = await FE.api(API + "/templates/" + encodeURIComponent(tid), {
            method: "PUT", body: { raw: textIn.value },
          });
          selectedTplId = saved.template.id;
          promptDraft.custom_system = saved.template.body || saved.template.raw || "";
          await reloadTemplates();
          toast("已儲存模板：" + saved.template.filename, "ok");
          refresh();
          return true;
        },
      });
    }

    async function refresh() {
      const m = world.meta || {};
      const tabDefs = [
        ["map", "世界圖譜與資產"],
        ["chars", "人物與秘密"],
        ["time", "時間軸與時鐘"],
        ["room", "場景沙盒房"],
      ];

      const header = h("div", { class: "sb-header" },
        h("div", { class: "sb-col", style: "gap:4px" },
          h("div", { class: "sb-row" },
            h("a", { href: "#/sandbox", class: "btn sm" }, "← 返回世界列表"),
            h("h2", { style: "margin:0" }, m.title || worldId),
            ...(m.genres || []).map((g) => h("span", { class: "sb-badge" }, GENRE_LABELS[g] || g))),
          h("small", { style: "color:var(--muted)" }, (m.calendar || "") + " " + (m.current_time || "") + (m.source_book_id ? " ｜ 來源書：" + m.source_book_id : ""))),
        h("div", { class: "sb-row" },
          h("button", {
            class: "btn sm", type: "button",
            onclick: async () => {
              const snap = await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/snapshots", { method: "POST", body: {} });
              toast("已建立快照：" + snap.snapshot.label, "ok");
              await reloadWorld();
            },
          }, "建立快照"),
          h("button", {
            class: "btn sm", type: "button",
            onclick: () => {
              if (!books.length) { toast("書庫中找不到可匯入的主區書本", "warn"); return; }
              const sel = h("select", { class: "input" }, ...books.map((b) => h("option", { value: b.id }, b.title + " (" + b.id + ")")));
              actionModal({
                title: "從主區書本唯讀匯入設定集",
                body: h("div", { class: "sb-col" },
                  h("small", {}, "只會讀取該書的角色、勢力、地點與關係／時間線，不會修改主區任何檔案。"),
                  sel),
                okLabel: "開始匯入",
                onOk: async () => {
                  const res = await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/import-book", {
                    method: "POST", body: { book_id: sel.value },
                  });
                  const s = res.summary || {};
                  toast("已匯入：角色 " + s.characters + "、勢力 " + s.factions + "、節點 " + s.nodes, "ok");
                  await reloadWorld();
                  refresh();
                  return true;
                },
              });
            },
          }, "從主區匯入"),
          h("button", {
            class: "btn sm", type: "button",
            style: "color:#b42318",
            onclick: () => confirmDeleteWorld(
              { id: worldId, title: (world.meta && world.meta.title) || worldId },
              () => { location.hash = "#/sandbox"; },
            ),
          }, "刪除世界")));

      const tabsBar = h("div", { class: "sb-tabs" },
        ...tabDefs.map(([k, lbl]) => h("button", {
          type: "button",
          class: "sb-tab" + (tab === k ? " active" : ""),
          onclick: () => { tab = k; refresh(); },
        }, lbl)));

      let bodyEl;
      if (tab === "map") bodyEl = buildMapTab();
      else if (tab === "chars") bodyEl = buildCharsTab();
      else if (tab === "time") bodyEl = buildTimeTab();
      else bodyEl = buildRoomTab();

      root.replaceChildren(h("div", { class: "sb-wrap" }, header, tabsBar, bodyEl));
    }

    function buildMapTab() {
      const graph = world.graph || { nodes: [], routes: [] };
      const rulesBox = h("textarea", { class: "input", rows: 5 }, world.rules || "");
      const styleBox = h("textarea", { class: "input", rows: 6, placeholder: "留空則沿用場景預設／視角／前情模仿；或從主書庫匯入／套用共用文風。" }, world.style || "");
      const sharedStyleSel = h("select", { class: "input" }, h("option", { value: "" }, "載入共用文風中…"));
      FE.api(API + "/shared-styles").then((res) => {
        const items = (res && res.items) || [];
        sharedStyleSel.replaceChildren(
          h("option", { value: "" }, items.length ? "（選擇共用文風庫）" : "（共用文風庫尚無檔案）"),
          ...items.map((name) => h("option", { value: name }, name))
        );
      }).catch(() => {
        sharedStyleSel.replaceChildren(h("option", { value: "" }, "（無法讀取共用文風庫）"));
      });
      const nodeName = h("input", { class: "input", placeholder: "新地點名稱（例：伊澤爾隆要塞）" });
      const nodeTraits = h("input", { class: "input", placeholder: "特性標籤（逗號分隔，例：要塞,禁魔,補給樞紐）" });
      const fromSel = h("select", { class: "input" }, ...(graph.nodes || []).map((n) => h("option", { value: n.id }, n.name || n.id)));
      const toSel = h("select", { class: "input" }, ...(graph.nodes || []).map((n) => h("option", { value: n.id }, n.name || n.id)));
      const travelIn = h("input", { class: "input", value: "3日", placeholder: "耗時" });
      const supplyChk = h("input", { type: "checkbox" });

      // AI 生成世界圖譜與資產（可選搭配知識庫）
      const aiPremise = h("textarea", { class: "input", rows: 2, placeholder: "輸入世界構想或關鍵詞（例：銀河邊境兩大帝國對峙、補給要塞與星際航道；或留空直接依掛載知識庫萃取）" });
      const useKbChk = h("input", { type: "checkbox", checked: (kbState.items || []).length > 0 });
      const kbSrcSel = h("select", { class: "input" },
        h("option", { value: "world:" }, "本沙盒世界知識庫（" + (kbState.items || []).length + "）"),
        ...books.map((b) => h("option", { value: "book:" + b.id }, "主區書本 KB：" + b.title)));
      const provs = (info && info.providers) || [];
      const genProvSel = h("select", { class: "input" },
        h("option", { value: "" }, "預設可用模型"),
        ...provs.map((p) => h("option", { value: p.id, selected: promptDraft.provider_id === p.id }, p.name || p.id)));

      // 知識庫管理（重用 studio.kb）
      const kbNameIn = h("input", { class: "input", placeholder: "新知識庫名稱（例：世界觀設定集）" });
      const kbItems = kbState.items || [];
      const kbCard = h("div", { class: "card sb-col" },
        h("strong", {}, "掛載知識庫（KB）"),
        h("small", { style: "color:var(--muted)" }, "可在本沙盒建立獨立知識庫並上傳 .md／.txt 設定檔，AI 生成圖譜與人物時會自動檢索引用；也可直接借用主區書本的知識庫。"),
        h("div", { class: "sb-row" },
          kbNameIn,
          h("button", {
            class: "btn sm primary", type: "button",
            onclick: async () => {
              if (!kbNameIn.value.trim()) { toast("請輸入知識庫名稱", "warn"); return; }
              await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/kb", {
                method: "POST", body: { name: kbNameIn.value.trim() },
              });
              await reloadKb();
              toast("已建立沙盒知識庫", "ok");
              refresh();
            },
          }, "＋ 建立知識庫")),
        kbItems.length ? h("div", { class: "sb-list" }, ...kbItems.map((k) => {
          const fileIn = h("input", { type: "file", accept: ".md,.txt,.json,.csv", style: "display:none" });
          fileIn.addEventListener("change", async () => {
            const f = fileIn.files && fileIn.files[0];
            if (!f) return;
            try {
              const buf = await f.arrayBuffer();
              const resp = await fetch(API + "/worlds/" + encodeURIComponent(worldId) + "/kb/" + encodeURIComponent(k.id) + "/upload", {
                method: "POST",
                headers: { "X-Filename": encodeURIComponent(f.name) },
                body: buf,
              });
              if (!resp.ok) throw new Error(await resp.text());
              toast("已上傳：" + f.name + "，正在建立索引…", "info");
              await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/kb/" + encodeURIComponent(k.id) + "/index", { method: "POST", body: {} });
              await reloadKb();
              toast("知識庫索引更新完成", "ok");
              refresh();
            } catch (err) {
              fail(err);
            }
          });
          return h("div", { class: "sb-item" },
            h("div", { class: "sb-row", style: "justify-content:space-between" },
              h("strong", {}, (k.name || k.id) + "（" + (k.doc_count || (k.files || []).length || 0) + " 檔）"),
              h("div", { class: "sb-row" },
                fileIn,
                h("button", { class: "btn sm", type: "button", onclick: () => fileIn.click() }, "上傳 .md/.txt"),
                h("button", {
                  class: "btn sm", type: "button",
                  onclick: async () => {
                    toast("重建索引中…", "info");
                    await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/kb/" + encodeURIComponent(k.id) + "/index", { method: "POST", body: { full: true } });
                    await reloadKb();
                    toast("索引完成", "ok");
                    refresh();
                  },
                }, "重建索引"),
                h("button", {
                  class: "btn sm", type: "button",
                  onclick: async () => {
                    await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/kb/" + encodeURIComponent(k.id), { method: "DELETE" });
                    await reloadKb();
                    refresh();
                  },
                }, "刪除"))));
        })) : h("small", { style: "color:var(--muted)" }, "尚未建立本世界知識庫。"));

      const aiWorldCard = h("div", { class: "card sb-col" },
        h("strong", {}, "AI 產生世界圖譜與資產"),
        aiPremise,
        h("div", { class: "sb-row" },
          genProvSel,
          h("label", { class: "sb-row", style: "gap:4px" }, useKbChk, "檢索知識庫"),
          kbSrcSel,
          h("button", {
            class: "btn sm primary", type: "button",
            onclick: async () => {
              try {
                const rawSrc = kbSrcSel.value || "world:";
                const [kb_source, book_id] = rawSrc.split(":");
                toast("AI 正在生成世界圖譜與勢力…", "info");
                const res = await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/ai-generate-world", {
                  method: "POST",
                  body: {
                    premise: aiPremise.value.trim(),
                    use_kb: useKbChk.checked,
                    kb_source: kb_source || "world",
                    book_id: book_id || "",
                    provider_id: genProvSel.value || "",
                    apply: true,
                  },
                });
                toast("已生成：節點 " + res.nodes + "、路線 " + res.routes + "、勢力 " + res.factions + "、時鐘 " + res.clocks, "ok");
                await reloadWorld();
                refresh();
              } catch (err) {
                fail(err);
              }
            },
          }, "AI 生成並套用")));

      return h("div", { class: "sb-col", style: "gap:12px" },
        aiWorldCard,
        h("div", { class: "card sb-col" },
          h("strong", {}, "地理／星際節點拓撲圖"),
          renderNodeGraph(graph),
          h("div", { class: "sb-row" },
            nodeName, nodeTraits,
            h("button", {
              class: "btn sm primary", type: "button",
              onclick: async () => {
                if (!nodeName.value.trim()) return;
                const nodes = (graph.nodes || []).slice();
                const idx = nodes.length;
                nodes.push({
                  id: "loc-" + (idx + 1) + "-" + Date.now().toString(36).slice(-3),
                  name: nodeName.value.trim(),
                  pos: { x: 100 + (idx % 4) * 180, y: 80 + (idx % 3) * 90 },
                  traits: nodeTraits.value.split(/[,，]/).map((s) => s.trim()).filter(Boolean),
                });
                await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/graph", { method: "PUT", body: { nodes, routes: graph.routes || [] } });
                await reloadWorld();
                refresh();
              },
            }, "新增節點")),
          (graph.nodes || []).length >= 2 ? h("div", { class: "sb-row" },
            h("small", {}, "連線："), fromSel, h("span", {}, "↔"), toSel, travelIn,
            h("label", { class: "sb-row", style: "gap:4px" }, supplyChk, "補給線"),
            h("button", {
              class: "btn sm", type: "button",
              onclick: async () => {
                if (fromSel.value === toSel.value) return;
                const routes = (graph.routes || []).slice();
                routes.push({ from: fromSel.value, to: toSel.value, travel_time: travelIn.value.trim() || "1日", is_supply_line: supplyChk.checked });
                await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/graph", { method: "PUT", body: { nodes: graph.nodes || [], routes } });
                await reloadWorld();
                refresh();
              },
            }, "新增路線")) : null),
        kbCard,
        h("div", { class: "card sb-col" },
          h("strong", {}, "世界硬規則（rules.md）"),
          rulesBox,
          h("div", { class: "sb-row" },
            h("button", {
              class: "btn sm primary", type: "button",
              onclick: async () => {
                await FE.api(API + "/worlds/" + encodeURIComponent(worldId), { method: "PUT", body: { rules: rulesBox.value } });
                world.rules = rulesBox.value;
                toast("已儲存世界硬規則", "ok");
              },
            }, "儲存規則"))),
        h("div", { class: "card sb-col" },
          h("strong", {}, "本書文風（style.md）"),
          h("div", { class: "sb-row", style: "gap:8px;flex-wrap:wrap;" },
            sharedStyleSel,
            h("button", {
              class: "btn sm", type: "button",
              onclick: async () => {
                const name = sharedStyleSel.value;
                if (!name) { toast("請先選擇要套用的共用文風", "warn"); return; }
                const res = await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/style/apply-shared", { method: "POST", body: { name } });
                world.style = (res && res.style) || "";
                styleBox.value = world.style;
                toast("已套用共用文風「" + name + "」", "ok");
              },
            }, "套用共用文風")),
          styleBox,
          h("div", { class: "sb-row" },
            h("button", {
              class: "btn sm primary", type: "button",
              onclick: async () => {
                await FE.api(API + "/worlds/" + encodeURIComponent(worldId), { method: "PUT", body: { style: styleBox.value } });
                world.style = styleBox.value;
                toast("已儲存本書文風", "ok");
              },
            }, "儲存文風"))));
    }

    function buildCharsTab() {
      const chars = world.characters || [];
      const knowledge = (world.knowledge && world.knowledge.items) || [];
      const cName = h("input", { class: "input", placeholder: "角色姓名" });
      const cFaction = h("input", { class: "input", placeholder: "陣營 ID（選填）" });
      const cAgenda = h("input", { class: "input", placeholder: "當前目標／利益（Agenda）" });
      const cBottom = h("input", { class: "input", placeholder: "絕對底線（Bottom Line）" });
      const cVoice = h("input", { class: "input", placeholder: "語氣錨點（說話習慣）" });
      const kFact = h("input", { class: "input sb-grow", placeholder: "秘密情報內容" });
      const kWho = h("input", { class: "input", placeholder: "知情角色 ID（逗號分隔）" });

      const aiCharPremise = h("input", { class: "input sb-grow", placeholder: "補充需求（例：雙陣營主帥與諜報官，或留空依圖譜／知識庫自動生成）" });
      const useCharKbChk = h("input", { type: "checkbox", checked: (kbState.items || []).length > 0 });
      const kbCharSrcSel = h("select", { class: "input" },
        h("option", { value: "world:" }, "本沙盒知識庫（" + (kbState.items || []).length + "）"),
        ...books.map((b) => h("option", { value: "book:" + b.id }, "主區書本 KB：" + b.title)));

      const aiCharCard = h("div", { class: "card sb-col" },
        h("strong", {}, "AI 產生／從知識庫萃取人物與秘密"),
        h("div", { class: "sb-row" },
          aiCharPremise,
          h("label", { class: "sb-row", style: "gap:4px" }, useCharKbChk, "檢索知識庫"),
          kbCharSrcSel,
          h("button", {
            class: "btn sm primary", type: "button",
            onclick: async () => {
              try {
                const rawSrc = kbCharSrcSel.value || "world:";
                const [kb_source, book_id] = rawSrc.split(":");
                toast("AI 正在生成人物、關係與秘密情報…", "info");
                const res = await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/ai-generate-characters", {
                  method: "POST",
                  body: {
                    premise: aiCharPremise.value.trim(),
                    use_kb: useCharKbChk.checked,
                    kb_source: kb_source || "world",
                    book_id: book_id || "",
                    provider_id: promptDraft.provider_id || "",
                    apply: true,
                  },
                });
                toast("已新增：角色 " + res.characters + "、關係 " + res.relations + "、秘密 " + res.secrets, "ok");
                await reloadWorld();
                refresh();
              } catch (err) {
                fail(err);
              }
            },
          }, "AI 生成並套用")));

      return h("div", { class: "sb-col", style: "gap:12px" },
        aiCharCard,
        h("div", { class: "sb-split" },
          h("div", { class: "card sb-col" },
            h("strong", {}, "新增角色卡"),
            cName, cFaction, cAgenda, cBottom, cVoice,
            h("button", {
              class: "btn sm primary", type: "button",
              onclick: async () => {
                if (!cName.value.trim()) { toast("請填角色姓名", "warn"); return; }
                await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/characters", {
                  method: "POST",
                  body: { name: cName.value.trim(), faction_id: cFaction.value.trim(), agenda: cAgenda.value.trim(), bottom_line: cBottom.value.trim(), voice_anchor: cVoice.value.trim() },
                });
                await reloadWorld();
                refresh();
              },
            }, "新增角色"),
            h("hr", { style: "border:none;border-top:1px solid var(--line);width:100%;margin:6px 0" }),
            h("strong", {}, "登記情報（情報隔離）"),
            kFact, kWho,
            h("button", {
              class: "btn sm", type: "button",
              onclick: async () => {
                if (!kFact.value.trim()) return;
                const items = knowledge.slice();
                items.push({ fact: kFact.value.trim(), known_by: kWho.value.split(/[,，]/).map((s) => s.trim()).filter(Boolean) });
                await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/tracking/knowledge", { method: "PUT", body: { items } });
                await reloadWorld();
                refresh();
              },
            }, "加入情報")),
          h("div", { class: "sb-col" },
            h("div", { class: "card sb-col" },
              h("strong", {}, "角色清單（" + chars.length + "）"),
              chars.length ? h("div", { class: "sb-list" }, ...chars.map((c) => h("div", { class: "sb-item" },
                h("div", { class: "sb-row", style: "justify-content:space-between" },
                  h("strong", {}, c.name + "（" + c.id + "）"),
                  h("span", { class: "sb-badge sb-badge-muted" }, c.faction_id || "無陣營")),
                c.agenda ? h("small", {}, "目標：" + c.agenda) : null,
                c.bottom_line ? h("small", {}, "底線：" + c.bottom_line) : null,
                c.voice_anchor ? h("small", { style: "color:var(--muted)" }, "語氣：" + c.voice_anchor) : null)))
                : h("small", { style: "color:var(--muted)" }, "尚無角色，請使用上方 AI 生成、左側新增，或由主區匯入。")),
            h("div", { class: "card sb-col" },
              h("strong", {}, "情報隔離追蹤表（" + knowledge.length + "）"),
              knowledge.length ? h("div", { class: "sb-list" }, ...knowledge.map((it) => h("div", { class: "sb-item" },
                h("span", {}, it.fact),
                h("small", { style: "color:var(--muted)" }, "知情者：" + ((it.known_by || []).join("、") || "公開")))))
                : h("small", { style: "color:var(--muted)" }, "尚未登記秘密情報。")))));
    }

    function buildTimeTab() {
      const tl = (world.timeline && world.timeline.items) || [];
      const clocks = (world.clocks && world.clocks.items) || [];
      const clkTitle = h("input", { class: "input", placeholder: "危機時鐘標題（例：貴族叛亂倒數）" });
      const clkMax = h("input", { class: "input", type: "number", value: "4", min: "2", max: "12", style: "width:70px" });
      const clkTrig = h("input", { class: "input", placeholder: "滿格觸發後果" });

      return h("div", { class: "sb-col", style: "gap:12px" },
        h("div", { class: "card sb-col" },
          h("strong", {}, "危機時鐘（Clocks）"),
          h("div", { class: "sb-row" }, clkTitle, clkMax, clkTrig,
            h("button", {
              class: "btn sm primary", type: "button",
              onclick: async () => {
                if (!clkTitle.value.trim()) return;
                const items = clocks.slice();
                items.push({ title: clkTitle.value.trim(), progress: 0, max: Number(clkMax.value || 4), trigger: clkTrig.value.trim() });
                await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/tracking/clocks", { method: "PUT", body: { items } });
                await reloadWorld();
                refresh();
              },
            }, "新增時鐘")),
          clocks.length ? h("div", { class: "sb-list" }, ...clocks.map((c, idx) => h("div", { class: "sb-item" },
            h("div", { class: "sb-row", style: "justify-content:space-between" },
              h("strong", {}, c.title + "（" + c.progress + "/" + c.max + "）"),
              h("div", { class: "sb-row" },
                h("button", {
                  class: "btn sm", type: "button",
                  onclick: async () => {
                    const items = clocks.slice();
                    items[idx] = Object.assign({}, c, { progress: Math.max(0, c.progress - 1) });
                    await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/tracking/clocks", { method: "PUT", body: { items } });
                    await reloadWorld(); refresh();
                  },
                }, "-1"),
                h("button", {
                  class: "btn sm", type: "button",
                  onclick: async () => {
                    const items = clocks.slice();
                    items[idx] = Object.assign({}, c, { progress: Math.min(c.max, c.progress + 1) });
                    await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/tracking/clocks", { method: "PUT", body: { items } });
                    await reloadWorld(); refresh();
                  },
                }, "+1"))),
            h("div", { class: "sb-clock-bar" },
              ...Array.from({ length: c.max }, (_, s) => h("span", { class: "sb-clock-seg" + (s < c.progress ? " on" : "") }))),
            c.trigger ? h("small", { style: "color:var(--muted)" }, "滿格觸發：" + c.trigger) : null)))
            : h("small", { style: "color:var(--muted)" }, "尚無危機時鐘。")),
        h("div", { class: "card sb-col" },
          h("strong", {}, "年表／事件時間線（" + tl.length + "）"),
          tl.length ? h("div", { class: "sb-list" }, ...tl.map((e) => h("div", { class: "sb-item" },
            h("strong", {}, (e.story_time || "?") + "｜" + (e.actual_event || "")),
            e.related_characters ? h("small", { style: "color:var(--muted)" }, "相關：" + e.related_characters) : null)))
            : h("small", { style: "color:var(--muted)" }, "尚無時間線事件。")));
    }

    function buildRoomTab() {
      const runs = world.runs || [];
      const nodes = (world.graph && world.graph.nodes) || [];
      const chars = world.characters || [];
      const pOpts = (info && info.prompts) || { scenes: {}, povs: {}, ratings: {} };
      const provs = (info && info.providers) || [];

      const openNewRun = () => {
        const titleIn = h("input", { class: "input", placeholder: "場次名稱（例：亞姆立札前夕軍議）" });
        const locSel = h("select", { class: "input" }, h("option", { value: "" }, "（不指定地點）"), ...nodes.map((n) => h("option", { value: n.id }, n.name || n.id)));
        const briefIn = h("textarea", { class: "input", rows: 3, placeholder: "初始情境描述（目前局勢、衝突焦點；改寫模式可填寫改寫方向）" });
        const picked = new Set();
        const charChips = chars.map((c) => {
          const btn = h("button", {
            type: "button", class: "btn sm",
            onclick: () => {
              if (picked.has(c.id)) picked.delete(c.id);
              else picked.add(c.id);
              btn.className = "btn sm" + (picked.has(c.id) ? " primary" : "");
            },
          }, c.name || c.id);
          return btn;
        });

        // 選填：從主書庫唯讀載入單章作為起點（後續推演 / 改寫分歧）
        const defaultBookId = (world.meta && world.meta.source_book_id) || "";
        const srcBookSel = h("select", { class: "input" },
          h("option", { value: "" }, "（不載入單章，從空白開場）"),
          ...books.map((b) => h("option", { value: b.id, selected: b.id === defaultBookId }, b.title + " (" + b.id + ")")));
        const srcChapSel = h("select", { class: "input", disabled: true },
          h("option", { value: "" }, "請先選擇書本"));
        const srcModeSel = h("select", { class: "input" },
          h("option", { value: "continue" }, "後續推演（續寫：將章尾脈絡帶入初始情境）"),
          h("option", { value: "rewrite" }, "改寫／分歧（If：將原章節放進參考回合）"));
        const srcHint = h("small", { style: "color:var(--muted)" }, "唯讀讀取主區書本，不會更動任何原檔。");
        let chapterList = [];

        const loadChaptersForBook = async (bid) => {
          chapterList = [];
          srcChapSel.replaceChildren(h("option", { value: "" }, bid ? "讀取章節清單中…" : "請先選擇書本"));
          srcChapSel.disabled = true;
          if (!bid) return;
          try {
            const res = await FE.api(API + "/books/" + encodeURIComponent(bid) + "/chapters");
            chapterList = res.chapters || [];
            if (!chapterList.length) {
              srcChapSel.replaceChildren(h("option", { value: "" }, "（此書尚無單章 .md）"));
              return;
            }
            srcChapSel.replaceChildren(
              h("option", { value: "" }, "（請選擇要載入的單章）"),
              ...chapterList.map((ch, i) => h("option", { value: String(i) },
                "[" + ch.zone_label + "] " + ch.title + "（" + ch.chars + " 字）")));
            srcChapSel.disabled = false;
          } catch (err) {
            srcChapSel.replaceChildren(h("option", { value: "" }, "讀取失敗"));
            fail(err);
          }
        };

        srcBookSel.addEventListener("change", () => loadChaptersForBook(srcBookSel.value));
        srcChapSel.addEventListener("change", () => {
          const idx = srcChapSel.value;
          const ch = idx !== "" ? chapterList[Number(idx)] : null;
          if (ch) {
            if (!titleIn.value.trim()) {
              titleIn.value = (srcModeSel.value === "rewrite" ? "改寫｜" : "續演｜") + ch.title;
            }
            srcHint.textContent = "已選 [" + ch.zone_label + "] " + ch.rel_file + "（約 " + ch.chars + " 字；唯讀讀取，續寫模式自動保留最後 4,000 字）";
          } else {
            srcHint.textContent = "唯讀讀取主區書本，不會更動任何原檔。";
          }
        });
        if (defaultBookId && books.some((b) => b.id === defaultBookId)) {
          loadChaptersForBook(defaultBookId);
        }

        const chapterBox = books.length ? h("div", { class: "sb-item", style: "gap:6px;padding:10px" },
          h("strong", { style: "font-size:13px" }, "從主書庫載入單章起點（選填・唯讀）"),
          srcBookSel,
          srcChapSel,
          srcModeSel,
          srcHint) : null;

        actionModal({
          title: "開啟新沙盒推演場次",
          wide: true,
          body: h("div", { class: "sb-col" },
            chapterBox,
            h("label", {}, "場次名稱"), titleIn,
            h("label", {}, "發生地點"), locSel,
            h("label", {}, "在場角色"), h("div", { class: "sb-row" }, ...(charChips.length ? charChips : [h("small", {}, "尚無角色")])),
            h("label", {}, "初始情境／改寫方向"), briefIn),
          okLabel: "開房",
          onOk: async () => {
            let sceneBrief = briefIn.value.trim();
            let initTurns = [];
            let sourceChapter = null;
            const bid = srcBookSel.value;
            const cIdx = srcChapSel.value;
            if (bid && cIdx !== "" && chapterList[Number(cIdx)]) {
              const ch = chapterList[Number(cIdx)];
              const mode = srcModeSel.value || "continue";
              const tailLimit = mode === "continue" ? 4000 : 0;
              const loaded = await FE.api(
                API + "/books/" + encodeURIComponent(bid)
                + "/chapter?zone=" + encodeURIComponent(ch.zone)
                + "&file=" + encodeURIComponent(ch.rel_file)
                + (tailLimit ? ("&tail=" + tailLimit) : ""),
              );
              sourceChapter = {
                book_id: bid,
                zone: loaded.zone,
                rel_file: loaded.rel_file,
                title: loaded.title,
                mode,
              };
              const runPromptCfg = Object.assign({}, promptDraft);
              if (mode === "continue") {
                const header = "【接續單章（唯讀載入）】" + loaded.title + "（" + loaded.zone_label + "／" + loaded.rel_file + "）\n以下為前情內容，請直接接續章尾展開後續推演：\n\n" + loaded.text;
                sceneBrief = sceneBrief ? (header + "\n\n【補充指示】\n" + sceneBrief) : header;
                const tplCont = mdTemplates.find((t) => t.id === "chapter_continue");
                if (tplCont) {
                  selectedTplId = tplCont.id;
                  runPromptCfg.custom_system = tplCont.body || tplCont.raw || "";
                }
                if (!runPromptCfg.option_mode || runPromptCfg.option_mode === "none") {
                  runPromptCfg.option_mode = "interactive";
                }
              } else {
                const note = sceneBrief || "請依照後續導演指示改寫或重演此章節，輸出結果不會更動主書庫正文。";
                sceneBrief = "【改寫／分歧模式】來源單章：" + loaded.title + "（" + loaded.zone_label + "／" + loaded.rel_file + "）\n目標：" + note;
                initTurns = [{
                  role: "user",
                  speaker: "原章節參考（唯讀）",
                  content: "【" + loaded.title + "】\n\n" + loaded.text,
                }];
                const tplRw = mdTemplates.find((t) => t.id === "chapter_rewrite");
                if (tplRw) {
                  selectedTplId = tplRw.id;
                  runPromptCfg.custom_system = tplRw.body || tplRw.raw || "";
                }
                runPromptCfg.option_mode = "none";
              }
              promptDraft = Object.assign({}, runPromptCfg);
            }
            const res = await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/runs", {
              method: "POST",
              body: {
                title: titleIn.value.trim() || "未命名場景",
                location_id: locSel.value,
                participants: Array.from(picked),
                scene_brief: sceneBrief,
                source_chapter: sourceChapter,
                turns: initTurns,
                prompt_config: Object.assign({}, promptDraft),
              },
            });
            activeRun = res.run;
            await reloadWorld();
            refresh();
            return true;
          },
        });
      };

      const runList = h("div", { class: "card sb-col" },
        h("div", { class: "sb-row", style: "justify-content:space-between" },
          h("strong", {}, "推演場次"),
          h("button", { class: "btn sm primary", type: "button", onclick: openNewRun }, "＋ 開新場")),
        runs.length ? h("div", { class: "sb-list" }, ...runs.map((r) => h("div", {
          class: "sb-item" + (activeRun && activeRun.id === r.id ? " active" : ""),
          style: "cursor:pointer",
          onclick: async () => {
            const res = await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/runs/" + encodeURIComponent(r.id));
            activeRun = res.run;
            if (activeRun.prompt_config) promptDraft = Object.assign({}, promptDraft, activeRun.prompt_config);
            refresh();
          },
        },
        h("div", { class: "sb-row", style: "justify-content:space-between;align-items:flex-start;gap:4px" },
          h("strong", { style: "min-width:0;overflow-wrap:anywhere" }, r.title),
          h("button", {
            class: "btn sm",
            type: "button",
            style: "color:#b42318;flex:0 0 auto;padding:2px 6px;font-size:11px",
            onclick: (e) => {
              e.stopPropagation();
              actionModal({
                title: "刪除推演場次",
                body: h("p", { style: "margin:0" }, "確定要刪除場次「" + (r.title || r.id) + "」嗎？此動作無法復原。"),
                okLabel: "確認刪除",
                onOk: async () => {
                  await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/runs/" + encodeURIComponent(r.id), { method: "DELETE" });
                  if (activeRun && activeRun.id === r.id) activeRun = null;
                  toast("已刪除場次：" + (r.title || r.id), "ok");
                  await reloadWorld();
                  refresh();
                  return true;
                },
              });
            },
          }, "刪除")),
        h("small", { style: "color:var(--muted)" }, (r.parent_id ? "分岐 ｜ " : "") + r.turn_count + " 則訊息"))))
          : h("small", { style: "color:var(--muted)" }, "點右上角「＋ 開新場」開始推演。"));

      if (!activeRun) {
        return h("div", { class: "sb-split" }, runList,
          h("div", { class: "card" }, "請選擇左側推演場次，或建立新場次。"));
      }

      const turns = activeRun.turns || [];
      const inputBox = h("textarea", {
        class: "input", rows: 3,
        disabled: generating,
        placeholder: generating
          ? "正在等候模型回傳推演內容…"
          : (turns.length
            ? "輸入導演指令或角色行動…（Ctrl+Enter 送出）"
            : "選填：可留空直接點「開始第一回合」自動開場，或輸入你想指定的開場指示（Ctrl+Enter 送出）"),
      });
      const sendTurn = async (text) => {
        if (generating) return;
        const msg = String(text !== undefined ? text : inputBox.value).trim();
        if (!msg && turns.length > 0) return;
        inputBox.value = "";
        lastGenError = "";
        generating = true;
        pendingPrompt = msg;
        startGenTimer();
        refresh();
        try {
          const res = await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/runs/" + encodeURIComponent(activeRun.id) + "/turn", {
            method: "POST",
            body: { input: msg, prompt_config: promptDraft, provider_id: promptDraft.provider_id || "" },
          });
          activeRun = res.run;
          await reloadWorld();
        } catch (err) {
          lastGenError = (err && (err.message || String(err))) || "推演失敗，請稍後再試";
          fail(err);
        } finally {
          generating = false;
          pendingPrompt = "";
          stopGenTimer();
          refresh();
        }
      };

      inputBox.addEventListener("keydown", (e) => {
        if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); sendTurn(); }
      });

      const sceneSel = h("select", { class: "input", onchange: (e) => { promptDraft.scene_preset = e.target.value; } },
        ...Object.entries(pOpts.scenes || {}).map(([k, v]) => h("option", { value: k, selected: promptDraft.scene_preset === k }, v.label || k)));
      const povSel = h("select", { class: "input", onchange: (e) => { promptDraft.pov = e.target.value; } },
        ...Object.entries(pOpts.povs || {}).map(([k, v]) => h("option", { value: k, selected: promptDraft.pov === k }, v)));
      const ratingSel = h("select", { class: "input", onchange: (e) => { promptDraft.rating = e.target.value; } },
        ...Object.entries(pOpts.ratings || {}).map(([k, v]) => h("option", { value: k, selected: promptDraft.rating === k }, v)));
      const provSel = h("select", { class: "input", onchange: (e) => { promptDraft.provider_id = e.target.value; } },
        h("option", { value: "" }, "預設可用模型"),
        ...provs.map((p) => h("option", { value: p.id, selected: promptDraft.provider_id === p.id }, p.name || p.id)));
      const optModes = Object.assign({}, pOpts.option_modes || {
        simple: { label: "精簡 3 選（1. / 2. / 3.）" },
        interactive: { label: "互動遊戲分類選項（【劇情／情感／宏觀／微觀】＋777/999/000）" },
        none: { label: "不附加選項（純敘事）" },
      });
      for (const tpl of mdTemplates) {
        const tid = String(tpl.id || "");
        if (tid.startsWith("options_") && tid.length > 8) {
          const key = tid.slice(8).trim().toLowerCase();
          if (key && key !== "none" && !optModes[key]) {
            optModes[key] = { label: (tpl.name || key) + "（" + tid + ".md）" };
          }
        }
      }
      const optModeSel = h("select", { class: "input", onchange: (e) => { promptDraft.option_mode = e.target.value; } },
        ...Object.entries(optModes).map(([k, v]) => h("option", { value: k, selected: (promptDraft.option_mode || "interactive") === k }, v.label || k)));
      const sysModeSel = h("select", { class: "input", onchange: (e) => { promptDraft.system_prompt_mode = e.target.value; } },
        h("option", { value: "append", selected: (promptDraft.system_prompt_mode || "append") === "append" }, "追加於沙盒規則後方"),
        h("option", { value: "replace", selected: promptDraft.system_prompt_mode === "replace" }, "完全覆寫沙盒主 Prompt"));
      const pureProseChk = h("input", { type: "checkbox", checked: Boolean(promptDraft.pure_prose), onchange: (e) => { promptDraft.pure_prose = e.target.checked; } });
      const hiddenStatsChk = h("input", { type: "checkbox", checked: Boolean(promptDraft.hidden_stats), onchange: (e) => { promptDraft.hidden_stats = e.target.checked; } });
      const customPromptIn = h("textarea", {
        class: "input", rows: 2, placeholder: "自訂場景／導演 Prompt 覆寫（比照圖文短篇，可微調語氣與限制）",
        value: promptDraft.custom_system || "",
        oninput: (e) => { promptDraft.custom_system = e.target.value; },
      });

      let loadingCard = null;
      if (generating) {
        const curProvObj = provs.find((p) => p.id === promptDraft.provider_id);
        const elapsedSpan = h("span", { class: "sb-loading-elapsed" }, "已等待 " + fmtElapsed());
        genElapsedEls.add(elapsedSpan);
        loadingCard = h("div", { class: "sb-msg assistant sb-msg-loading" },
          h("div", { class: "sb-msg-head" },
            h("span", {}, "沙盒推演" + (curProvObj ? " · " + (curProvObj.name || curProvObj.id) : "")),
            elapsedSpan),
          h("div", { class: "sb-loading-row" },
            h("span", { class: "sb-spinner" }),
            h("strong", {}, turns.length ? "沙盒推演中，正在生成下一段劇情…" : "正在展開第一回合開場…")),
          h("div", { class: "sb-skel-lines" },
            h("div", { class: "sb-skel-line w90" }),
            h("div", { class: "sb-skel-line w75" }),
            h("div", { class: "sb-skel-line w55" })));
        requestAnimationFrame(() => {
          if (loadingCard && loadingCard.scrollIntoView) {
            loadingCard.scrollIntoView({ behavior: "smooth", block: "end" });
          }
        });
      }

      const pendingUserCard = (generating && pendingPrompt) ? h("div", { class: "sb-msg user sb-msg-pending" },
        h("div", { class: "sb-msg-head" }, h("span", {}, "導演指令（傳送中…）")),
        h("div", { class: "sb-msg-body" }, pendingPrompt)) : null;

      const srcCh = activeRun.source_chapter && typeof activeRun.source_chapter === "object" ? activeRun.source_chapter : null;
      const hasAiTurn = turns.some((t) => t.role === "assistant");
      const starterChipsBox = (!hasAiTurn && !generating && srcCh) ? (() => {
        const isRw = srcCh.mode === "rewrite";
        const presets = isRw ? [
          { key: "潤飾", label: "保留主幹，潤飾對白自然度與五感細節", sendText: "請以上方原章節為底稿，保留劇情主幹與關鍵事實，重點潤飾對白自然度、人物語氣差異與五感細節，直接輸出完整改寫正文。" },
          { key: "節奏", label: "拉快節奏、刪掉重複與冗贅描寫", sendText: "請改寫上方原章節，拉快敘事節奏、刪去重複或冗贅的解釋句，強化動作與對話張力，直接輸出完整改寫正文。" },
          { key: "視角", label: "改換敘事視角重寫本章", sendText: "請以目前設定的敘事視角重新演繹上方原章節，忠實保留時間點與已知情報限制，直接輸出完整改寫正文。" },
          { key: "衝突", label: "提高衝突與心理拉扯張力", sendText: "請改寫上方原章節，強化在場角色的利益衝突、言外之意與心理拉扯，不要讓對話太快和解，直接輸出完整改寫正文。" },
          { key: "分歧", label: "保留前段，改寫後半段走向（If 分歧）", sendText: "請保留上方原章節前半段鋪陳，在關鍵轉折點改寫為不同的決定與後果（If 分歧），直接輸出完整改寫正文。" },
        ] : [
          { key: "續寫", label: "直接接續章尾往下推演", sendText: "請直接無縫接續原章節末尾的語氣、時間點與人物狀態，展開下一段推演。" },
          { key: "衝突", label: "時間推進、切入新的衝突或意外", sendText: "請接續原章節結尾並略微推進時間，引入一個符合世界規則的新衝突、突發消息或外部變數。" },
          { key: "暗線", label: "先切到配角視角或暗線反應", sendText: "請接續原章節結尾，暫時聚焦在場配角或遠方關聯勢力的隱藏盤算與反應（嚴守情報隔離）。" },
          { key: "五感", label: "放慢節奏，細寫對話與餘韻", sendText: "請接續原章節結尾，放慢節奏細寫環境氛圍、五感細節與角色之間未說破的對話張力。" },
        ];
        return h("div", { class: "sb-quick-opts" },
          h("small", { class: "sb-quick-opts-title" },
            (isRw ? "已載入原章節（改寫模式）" : "已載入章尾脈絡（續寫模式）")
            + "：" + (srcCh.title || srcCh.rel_file) + " — 可直接點選開局（點 ✎ 帶入修改）："),
          h("div", { class: "sb-quick-opts-list" },
            ...presets.map((opt) => h("div", { class: "sb-quick-opt" },
              h("button", {
                class: "sb-quick-opt-btn",
                type: "button",
                onclick: () => sendTurn(opt.sendText),
              }, h("span", { class: "sb-quick-opt-key" }, opt.key), " ", opt.label),
              h("button", {
                class: "btn sm sb-quick-opt-edit",
                type: "button",
                title: "帶入輸入框修改後再送出",
                onclick: () => { inputBox.value = opt.sendText; inputBox.focus(); },
              }, "✎")))));
      })() : null;

      const chatLog = h("div", { class: "sb-chat-log" },
        ...(turns.length ? turns.map((t, idx) => {
          const isLastAi = t.role === "assistant" && idx === turns.length - 1;
          const qOpts = isLastAi ? quickOptionsBox(extractQuickOptions(t.content), (txt) => sendTurn(txt), (txt) => { inputBox.value = txt; inputBox.focus(); }, generating) : null;
          return h("div", { class: "sb-msg " + (t.role === "assistant" ? "assistant" : "user") },
            h("div", { class: "sb-msg-head" },
              h("span", {}, (t.speaker || t.role) + (t.model ? " · " + t.model : "") + (t.seconds ? " · " + t.seconds + "s" : "")),
              h("button", {
                class: "btn sm", type: "button",
                disabled: generating,
                onclick: async () => {
                  try {
                    const res = await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/runs/" + encodeURIComponent(activeRun.id) + "/fork", {
                      method: "POST", body: { turn_index: idx },
                    });
                    activeRun = res.run;
                    toast("已從第 " + (idx + 1) + " 則開啟分岐場次", "ok");
                    await reloadWorld(); refresh();
                  } catch (err) {
                    fail(err);
                  }
                },
              }, "從這裡分岐")),
            h("div", { class: "sb-msg-body" }, t.content),
            qOpts);
        }) : (generating ? [] : [
          h("div", { class: "sb-row", style: "justify-content:space-between;align-items:center" },
            h("small", { style: "color:var(--muted)" }, "尚未開始對話，可直接按右側按鈕依目前設定展開第一回合。"),
            h("button", { class: "btn sm primary", type: "button", onclick: () => sendTurn("") }, "▶ 開始第一回合（開場推演）")),
        ])),
        starterChipsBox,
        pendingUserCard,
        loadingCard);

      const deltaPanel = activeRun.delta_draft ? h("div", { class: "sb-delta-box" },
        h("strong", {}, "待審核狀態變動草稿（Delta Draft）"),
        h("pre", { class: "sb-delta-pre" }, JSON.stringify(activeRun.delta_draft, null, 2)),
        h("div", { class: "sb-row" },
          h("button", {
            class: "btn sm primary", type: "button",
            onclick: async () => {
              try {
                const res = await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/runs/" + encodeURIComponent(activeRun.id) + "/apply-delta", { method: "POST", body: {} });
                world = res.world;
                activeRun.delta_draft = null;
                toast("已確認並套用狀態變動至世界正本", "ok");
                refresh();
              } catch (err) {
                fail(err);
              }
            },
          }, "確認套用"),
          h("button", {
            class: "btn sm", type: "button",
            onclick: () => { activeRun.delta_draft = null; refresh(); },
          }, "略過"))) : null;

      const tplSel = h("select", {
        class: "input",
        onchange: (e) => {
          selectedTplId = e.target.value;
          const found = mdTemplates.find((t) => t.id === selectedTplId);
          if (found) {
            promptDraft.custom_system = found.body || found.raw || "";
            customPromptIn.value = promptDraft.custom_system;
          }
        },
      }, ...mdTemplates.map((t) => h("option", { value: t.id, selected: t.id === selectedTplId }, "[" + (t.category || "模板") + "] " + t.name + " (" + t.filename + ")")));

      const curTpl = mdTemplates.find((t) => t.id === selectedTplId);
      const curProv = provs.find((p) => p.id === promptDraft.provider_id);
      const curOptLbl = (optModes[promptDraft.option_mode || "interactive"] || {}).label || "互動";
      const promptBar = h("div", { class: "sb-prompt-bar" },
        h("div", { class: "sb-prompt-summary" },
          h("span", { class: "sb-badge sb-badge-muted" }, curTpl ? curTpl.name : selectedTplId),
          h("span", { class: "sb-badge sb-badge-muted" }, curProv ? (curProv.name || curProv.id) : "預設模型"),
          h("span", { class: "sb-badge sb-badge-muted" }, curOptLbl.split("（")[0])),
        h("button", {
          class: "btn sm" + (promptOpen ? " primary" : ""),
          type: "button",
          onclick: () => { promptOpen = !promptOpen; refresh(); },
        }, promptOpen ? "收合 Prompt 設定" : "展開 Prompt 設定"));

      const promptCard = h("div", { class: "card sb-col sb-prompt-drawer" },
        h("div", { class: "sb-row", style: "justify-content:space-between" },
          h("strong", {}, "推演 Prompt 與 .md 模板"),
          h("div", { class: "sb-row" },
            h("button", {
              class: "btn sm", type: "button",
              onclick: () => {
                const found = mdTemplates.find((t) => t.id === selectedTplId);
                if (!found) { toast("找不到所選模板", "warn"); return; }
                openTemplateEditorModal(found);
              },
            }, "檢視／編輯模板 (.md)"),
            h("button", {
              class: "btn sm", type: "button",
              onclick: () => openTemplateEditorModal(null),
            }, "＋ 新增模板"),
            h("button", {
              class: "btn sm primary", type: "button",
              onclick: async () => {
                const res = await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/runs/" + encodeURIComponent(activeRun.id) + "/prompt-preview", {
                  method: "POST", body: { prompt_config: promptDraft },
                });
                modal({
                  title: "組裝後 System Prompt 預覽（實際送給模型）",
                  wide: true,
                  body: h("pre", { style: "white-space:pre-wrap;font-size:12px;max-height:60vh;overflow:auto" }, res.system_prompt),
                  foot: (close) => h("button", { class: "btn primary", type: "button", onclick: () => close() }, "關閉"),
                });
              },
            }, "預覽 System Prompt"))),
        h("div", { class: "sb-row" },
          h("small", {}, "模板（.md）："), tplSel,
          h("button", {
            class: "btn sm", type: "button",
            onclick: () => {
              const found = mdTemplates.find((t) => t.id === selectedTplId);
              if (found) {
                promptDraft.custom_system = found.body || found.raw || "";
                customPromptIn.value = promptDraft.custom_system;
                toast("已套用模板：" + found.name, "ok");
              }
            },
          }, "套用模板內容")),
        h("div", { class: "sb-row" },
          h("small", {}, "模型："), provSel,
          h("small", {}, "視角："), povSel,
          h("small", {}, "選項："), optModeSel,
          h("button", {
            class: "btn sm", type: "button",
            onclick: () => {
              const mode = promptDraft.option_mode || "interactive";
              if (mode === "none") { toast("目前選擇「不附加選項」", "info"); return; }
              const tid = "options_" + mode;
              const found = mdTemplates.find((t) => t.id === tid);
              if (!found) { toast("找不到選項模板：" + tid + ".md", "warn"); return; }
              openTemplateEditorModal(found);
            },
          }, "編輯選項 Prompt (.md)")),
        h("div", { class: "sb-row" },
          h("label", { class: "sb-row", style: "gap:4px" }, pureProseChk, "正文純敘事（禁條列／標題）"),
          h("label", { class: "sb-row", style: "gap:4px" }, hiddenStatsChk, "後台隱藏數值追蹤"),
          h("small", {}, "模式："), sysModeSel),
        customPromptIn);

      const fontCtrl = h("div", { class: "sb-font-ctrl" },
        h("button", { class: "btn sm", type: "button", title: "縮小字級", onclick: () => setFontSize(fontSize - 1) }, "A-"),
        h("span", { class: "sb-font-val" }, fontSize + "px"),
        h("button", { class: "btn sm", type: "button", title: "放大字級", onclick: () => setFontSize(fontSize + 1) }, "A+"));

      const deltaBtn = h("button", {
        class: "btn sm", type: "button",
        onclick: async () => {
          try {
            toast("正在整理變動草稿…", "info");
            const res = await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/runs/" + encodeURIComponent(activeRun.id) + "/extract-delta", {
              method: "POST", body: { provider_id: promptDraft.provider_id || "" },
            });
            activeRun.delta_draft = res.delta_draft;
            refresh();
          } catch (err) {
            fail(err);
          }
        },
      }, "整理變動 (Delta)");

      const exportBtn = h("button", {
        class: "btn sm", type: "button",
        onclick: () => {
          if (!books.length) { toast("找不到目標主區書本", "warn"); return; }
          const defBook = (srcCh && srcCh.book_id) || (world.meta && world.meta.source_book_id) || "";
          const defMode = (srcCh && srcCh.mode === "rewrite") ? "latest" : "full";
          const defZone = (srcCh && srcCh.mode === "rewrite") ? "candidates" : "drafts";
          const selBook = h("select", { class: "input" }, ...books.map((b) => h("option", { value: b.id, selected: b.id === defBook }, b.title + " (" + b.id + ")")));
          const selZone = h("select", { class: "input" },
            h("option", { value: "candidates", selected: defZone === "candidates" }, "候選稿區（candidates/，建議用於改寫比對）"),
            h("option", { value: "drafts", selected: defZone === "drafts" }, "卷草稿區（outline/drafts/）"));
          const selExportMode = h("select", { class: "input" },
            h("option", { value: "latest", selected: defMode === "latest" }, "僅匯出最後一則定稿正文（乾淨改稿，不含對話紀錄）"),
            h("option", { value: "full", selected: defMode === "full" }, "匯出完整推演對話紀錄（含情境與 Delta 草稿）"));
          const originNote = srcCh
            ? h("small", { style: "color:var(--muted)" }, "匯出檔頭將自動記錄溯源欄位 origin_chapter：" + srcCh.zone + "/" + srcCh.rel_file + "（不會覆寫正文 manuscript/）。")
            : h("small", { style: "color:var(--muted)" }, "僅寫入候選稿區或卷草稿區，不會更動正文 manuscript/。");
          const exportHelpBtn = h("button", {
            class: "btn sm",
            type: "button",
            title: "匯出運作說明",
            style: "padding:0 6px;font-weight:700",
            onclick: () => modal({
              title: "[?] 匯出至主區運作說明",
              body: h("div", { class: "sb-col", style: "gap:8px;font-size:13px;line-height:1.6" },
                h("p", { style: "margin:0" }, "1. 匯出檔名固定為 sandbox-*.md（或 sandbox-revise-*.md），會安全存進目標書本的 candidates/ 或 outline/drafts/，絕不會直接覆寫 manuscript/ 正文。"),
                h("p", { style: "margin:0" }, "2. 因為主書庫是用章節編號（例如 ch-0001.md）配對候選稿分頁，所以 sandbox-*.md 不會自動出現在該章的「候選稿」分頁，也不會觸發原本的「採用」按鈕。"),
                h("p", { style: "margin:0" }, "3. 若想把結果送回原章節，匯出後請用沙盒房工具列的「比對／回寫」（改寫模式，整章預覽 diff 後備份替換）或「附加到原章末尾」（續寫模式，自動備份後接在章尾）。")),
              foot: (close) => h("button", { class: "btn primary", type: "button", onclick: () => close() }, "了解了"),
            }),
          }, "[?]");
          actionModal({
            title: "匯出場次至主區（不碰正文 manuscript/）",
            body: h("div", { class: "sb-col" },
              h("div", { class: "sb-row", style: "justify-content:space-between;align-items:center" },
                h("small", { style: "color:var(--muted)" }, "另存為 sandbox-*.md，不自動掛載至主區章節候選分頁"),
                exportHelpBtn),
              h("label", {}, "目標書本"), selBook,
              h("label", {}, "匯出位置"), selZone,
              h("label", {}, "匯出內容"), selExportMode,
              originNote),
            okLabel: "匯出",
            onOk: async () => {
              const res = await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/runs/" + encodeURIComponent(activeRun.id) + "/export-book", {
                method: "POST",
                body: { book_id: selBook.value, zone: selZone.value, export_mode: selExportMode.value },
              });
              toast("已匯出至 " + res.rel_path, "ok");
              return true;
            },
          });
        },
      }, "匯出至主區");

      const isContinueMode = Boolean(srcCh && srcCh.mode === "continue");
      const compareBtn = (srcCh && srcCh.book_id) ? h("button", {
        class: "btn sm", type: "button",
        onclick: async () => {
          try {
            const bid = srcCh.book_id;
            const res = await FE.api(API + "/books/" + encodeURIComponent(bid) + "/sandbox-candidates");
            const items = (res.items || []).filter((it) => !it.origin_chapter || it.origin_chapter === (srcCh.zone + "/" + srcCh.rel_file));
            if (!items.length) {
              toast("尚未找到對應此章節的沙盒匯出稿，請先按「匯出至主區」", "info");
              return;
            }
            const selCand = h("select", { class: "input" },
              ...items.map((it, i) => h("option", { value: String(i) },
                "[" + it.zone_label + "] " + it.rel_file + "（" + it.chars + " 字）")));
            const diffPre = h("pre", { class: "sb-delta-pre", style: "max-height:45vh;overflow:auto" },
              isContinueMode ? "選擇匯出稿後將顯示續寫內容預覽…" : "選擇候選稿後將顯示與原章節差異…");
            const loadPreview = async () => {
              const it = items[Number(selCand.value) || 0];
              if (!it) return;
              diffPre.textContent = "載入預覽中…";
              if (isContinueMode) {
                const loaded = await FE.api(
                  API + "/books/" + encodeURIComponent(bid)
                  + "/chapter?zone=" + encodeURIComponent(it.zone)
                  + "&file=" + encodeURIComponent(it.rel_file),
                );
                diffPre.textContent = "【將附加在原章節末尾，共 " + loaded.chars + " 字】\n\n" + loaded.text;
              } else {
                const d = await FE.api(API + "/books/" + encodeURIComponent(bid) + "/candidates/diff", {
                  method: "POST",
                  body: {
                    origin_zone: srcCh.zone,
                    origin_file: srcCh.rel_file,
                    cand_zone: it.zone,
                    cand_file: it.rel_file,
                  },
                });
                diffPre.textContent = d.changed
                  ? ("原稿 " + d.origin_chars + " 字 → 候選稿 " + d.candidate_chars + " 字\n\n" + d.diff)
                  : "內容與原章節相同，沒有差異。";
              }
            };
            selCand.addEventListener("change", loadPreview);
            loadPreview();
            actionModal({
              title: (isContinueMode ? "附加續寫到原章末尾（" : "比對並套用回原章節（") + srcCh.zone + "/" + srcCh.rel_file + "）",
              wide: true,
              body: h("div", { class: "sb-col" },
                h("small", { style: "color:var(--muted)" },
                  isContinueMode
                    ? "續寫模式不會覆寫原有內容，只會接在章尾；寫入前仍會自動備份原章節至 candidates/_backup/。"
                    : "套用前系統會自動將原章節備份至 candidates/_backup/，並保留原章節 YAML 檔頭。"),
                selCand,
                diffPre),
              okLabel: isContinueMode ? "確認備份並附加到原章末尾" : "確認備份並套用回原章",
              onOk: async () => {
                const it = items[Number(selCand.value) || 0];
                if (!it) return false;
                const applied = await FE.api(API + "/books/" + encodeURIComponent(bid) + "/candidates/apply", {
                  method: "POST",
                  body: {
                    origin_zone: srcCh.zone,
                    origin_file: srcCh.rel_file,
                    cand_zone: it.zone,
                    cand_file: it.rel_file,
                    mode: isContinueMode ? "append" : "replace",
                  },
                });
                toast(
                  (isContinueMode ? "已附加到 " : "已套用回 ")
                  + applied.applied_to
                  + "（原稿已備份至 " + applied.backup_path + "）",
                  "ok",
                );
                return true;
              },
            });
          } catch (err) {
            fail(err);
          }
        },
      }, isContinueMode ? "附加到原章末尾" : "比對／回寫") : null;

      const pixivBtn = h("button", {
        class: "btn sm", type: "button",
        disabled: generating || !hasAiTurn,
        title: "重用 picwrite 工具產生標題、簡介、日文標籤與封面 Danbooru 標籤",
        onclick: async () => {
          try {
            toast("正在產生標籤與封面 Prompt…", "info");
            const res = await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/runs/" + encodeURIComponent(activeRun.id) + "/pixiv-meta", {
              method: "POST", body: { provider_id: promptDraft.provider_id || "" },
            });
            const copyBtn = (label, text) => h("button", {
              class: "btn sm", type: "button",
              onclick: async () => {
                try { await navigator.clipboard.writeText(text); toast("已複製" + label, "ok"); }
                catch (_e) { toast("複製失敗，請手動選取", "warn"); }
              },
            }, "複製" + label);
            const titleIn = h("input", { class: "input", value: res.title || "", readonly: true });
            const capIn = h("textarea", { class: "input", rows: 3, readonly: true }, res.caption || "");
            const jpTagsStr = (res.jp_tags || []).join(" ");
            const jpIn = h("textarea", { class: "input", rows: 2, readonly: true }, jpTagsStr);
            const booruIn = h("textarea", { class: "input", rows: 4, readonly: true, style: "font-family:ui-monospace,monospace;font-size:12px" }, res.cover_prompt || "");
            modal({
              title: "Pixiv 標籤與封面圖 Prompt（整合 picwrite）",
              wide: true,
              body: h("div", { class: "sb-col" },
                h("div", { class: "sb-row", style: "justify-content:space-between" }, h("label", {}, "建議標題"), copyBtn("標題", res.title || "")),
                titleIn,
                h("div", { class: "sb-row", style: "justify-content:space-between" }, h("label", {}, "作品簡介"), copyBtn("簡介", res.caption || "")),
                capIn,
                h("div", { class: "sb-row", style: "justify-content:space-between" }, h("label", {}, "日文標籤（JP Tags）"), copyBtn("日文標籤", jpTagsStr)),
                jpIn,
                h("div", { class: "sb-row", style: "justify-content:space-between" }, h("label", {}, "封面 Danbooru 標籤（已淨化去重）"), copyBtn("封面 Prompt", res.cover_prompt || "")),
                booruIn),
              foot: (close) => h("button", { class: "btn primary", type: "button", onclick: () => close() }, "關閉"),
            });
          } catch (err) {
            fail(err);
          }
        },
      }, "標籤／封面");

      const epubBtn = h("button", {
        class: "btn sm", type: "button",
        disabled: generating || !hasAiTurn,
        title: "重用 picwrite EPUB 3 匯出器下載電子書",
        onclick: () => {
          const url = API + "/worlds/" + encodeURIComponent(worldId) + "/runs/" + encodeURIComponent(activeRun.id) + "/export-epub";
          const a = h("a", { href: url, download: "" });
          document.body.appendChild(a);
          a.click();
          a.remove();
        },
      }, "EPUB");

      const zenBtn = h("button", {
        class: "btn sm" + (zenMode ? " primary" : ""),
        type: "button",
        onclick: () => { zenMode = !zenMode; refresh(); },
      }, zenMode ? "退出專注模式 (Esc)" : "專注推演");

      const sendBtn = h("button", {
        class: "btn primary",
        type: "button",
        disabled: generating,
        onclick: () => sendTurn(),
      }, generating
        ? h("span", { class: "sb-row", style: "gap:6px;align-items:center" },
            h("span", { class: "sb-spinner sb-spinner-light" }),
            "推演中…")
        : (turns.length ? "送出推演" : "▶ 開始第一回合"));

      const progressBar = generating ? h("div", { class: "sb-progress-bar", role: "progressbar" }) : null;
      const errorBox = lastGenError ? h("div", { class: "sb-error-box" },
        h("div", {}, h("strong", {}, "推演失敗："), lastGenError),
        h("button", {
          class: "btn sm", type: "button",
          onclick: () => { lastGenError = ""; refresh(); },
        }, "關閉")) : null;

      chatLog.style.setProperty("--sb-font-size", fontSize + "px");

      const toolbarBtns = h("div", { class: "sb-row" }, fontCtrl, deltaBtn, pixivBtn, epubBtn, exportBtn, compareBtn, zenBtn);

      window.removeEventListener("keydown", onZenKey);
      if (zenMode) {
        window.addEventListener("keydown", onZenKey);
        return h("div", { class: "sb-zen" },
          h("div", { class: "sb-zen-head" },
            h("strong", {}, activeRun.title),
            toolbarBtns),
          progressBar,
          h("div", { class: "sb-zen-scroll" },
            promptBar,
            promptOpen ? promptCard : null,
            chatLog,
            errorBox,
            deltaPanel),
          h("div", { class: "sb-zen-foot" },
            h("div", { class: "sb-zen-foot-inner" },
              inputBox,
              h("div", { class: "sb-row", style: "justify-content:flex-end" }, sendBtn))));
      }

      return h("div", { class: "sb-split" },
        h("div", { class: "sb-col" }, runList),
        h("div", { class: "sb-col", style: "gap:12px" },
          promptBar,
          promptOpen ? promptCard : null,
          h("div", { class: "card sb-col sb-room-card" },
            h("div", { class: "sb-room-toolbar" },
              h("strong", {}, activeRun.title),
              toolbarBtns),
            progressBar,
            chatLog,
            errorBox,
            deltaPanel,
            inputBox,
            h("div", { class: "sb-row", style: "justify-content:flex-end" }, sendBtn))));
    }

    try {
      const [hInfo, bData] = await Promise.all([ensureHealth(), FE.api(API + "/books")]);
      info = hInfo;
      books = bData.books || [];
      await Promise.all([reloadWorld(), reloadTemplates(), reloadKb()]);
      if (initialRunId) {
        try {
          const rRes = await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/runs/" + encodeURIComponent(initialRunId));
          activeRun = rRes.run;
          if (activeRun && activeRun.prompt_config) {
            promptDraft = Object.assign({}, promptDraft, activeRun.prompt_config);
          }
          tab = "room";
        } catch (_e) {
          /* 找不到指定場次時維持在沙盒列表 */
        }
      }
      refresh();
    } catch (err) {
      fail(err);
    }
  }

  FE.PAGES.sandbox = async function (ctx) {
    const root = h("div", { class: "sb-wrap" });
    ctx.view(root);
    await renderList(root);
  };
  FE.PAGES["sandbox/:id"] = async function (ctx) {
    const wid = decodeURIComponent((ctx && ctx.params && ctx.params.id) || "");
    if (!wid) { FE.go("#/sandbox"); return; }
    const rid = decodeURIComponent((ctx && ctx.query && ctx.query.run) || "");
    const root = h("div", { class: "sb-wrap" });
    ctx.view(root);
    await renderWorld(root, wid, rid);
  };
})();
