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
  const GENRE_LABELS = { military: "歷史／軍事", scifi: "科幻", fantasy: "奇幻" };

  let healthCache = null;
  async function ensureHealth() {
    if (!healthCache) healthCache = await FE.api(API + "/health");
    return healthCache;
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

  function quickOptionsBox(options, onSend, onFill) {
    if (!options || !options.length) return null;
    return h("div", { class: "sb-quick-opts" },
      h("small", { class: "sb-quick-opts-title" }, "偵測到可選走向（點選直接推演，點 ✎ 可帶入輸入框修改）："),
      h("div", { class: "sb-quick-opts-list" },
        ...options.map((opt) => h("div", { class: "sb-quick-opt" },
          h("button", {
            class: "sb-quick-opt-btn",
            type: "button",
            title: opt.label,
            onclick: () => onSend(opt.sendText),
          }, h("span", { class: "sb-quick-opt-key" }, opt.key), " ", opt.short),
          h("button", {
            class: "sb-quick-opt-edit",
            type: "button",
            title: "帶入輸入框修改後再送出",
            onclick: () => onFill(opt.sendText),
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
          h("label", {}, "混搭題材模組（至少選一類）"), h("div", { class: "sb-row" }, ...genreBtns),
          h("label", {}, "曆法名稱"), calInput,
          h("label", {}, "初始時間"), timeInput,
        );
        modal({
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
      h("strong", {}, w.title),
      h("div", { class: "sb-badges" },
        ...(w.genres || []).map((g) => h("span", { class: "sb-badge" }, GENRE_LABELS[g] || g)),
        w.source_book_id ? h("span", { class: "sb-badge sb-badge-muted" }, "連結：" + w.source_book_id) : null),
      h("small", { style: "color:var(--muted)" }, (w.calendar || "") + " " + (w.current_time || ""))));

      root.replaceChildren(
        h("div", { class: "sb-wrap" },
          h("div", { class: "sb-header" },
            h("div", {},
              h("h2", { style: "margin:0" }, "場景沙盒"),
              h("small", { style: "color:var(--muted)" }, "以世界圖譜、情報隔離與可調式 Prompt 進行人物驅動推演（歷史／軍事・科幻・奇幻可混搭）")),
            h("button", { class: "btn primary", type: "button", onclick: openCreateModal }, "＋ 建立新世界")),
          worlds.length
            ? h("div", { class: "sb-grid-worlds" }, ...cards)
            : h("div", { class: "card" }, "尚未建立任何沙盒世界。點右上角「＋ 建立新世界」開始，或建立後從主區書本一鍵唯讀匯入設定集。")));
    } catch (err) {
      fail(err);
    }
  }

  /* ── 單一世界工作台：#/sandbox/:id ── */
  async function renderWorld(root, worldId) {
    root.replaceChildren(h("div", { class: "card" }, "載入世界資料中…"));
    let tab = "map";
    let world = null;
    let info = null;
    let books = [];
    let activeRun = null;
    let promptDraft = { scene_preset: "council_debate", pov: "third_multi", rating: "dramatic", suggest_options: true, provider_id: "", custom_system: "" };

    async function reloadWorld() {
      world = await FE.api(API + "/worlds/" + encodeURIComponent(worldId));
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
              modal({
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
          }, "從主區匯入")));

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
      const nodeName = h("input", { class: "input", placeholder: "新地點名稱（例：伊澤爾隆要塞）" });
      const nodeTraits = h("input", { class: "input", placeholder: "特性標籤（逗號分隔，例：要塞,禁魔,補給樞紐）" });
      const fromSel = h("select", { class: "input" }, ...(graph.nodes || []).map((n) => h("option", { value: n.id }, n.name || n.id)));
      const toSel = h("select", { class: "input" }, ...(graph.nodes || []).map((n) => h("option", { value: n.id }, n.name || n.id)));
      const travelIn = h("input", { class: "input", value: "3日", placeholder: "耗時" });
      const supplyChk = h("input", { type: "checkbox" });

      return h("div", { class: "sb-col", style: "gap:12px" },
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
            }, "儲存規則"))));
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

      return h("div", { class: "sb-split" },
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
              : h("small", { style: "color:var(--muted)" }, "尚無角色，請從左側新增或由主區匯入。")),
          h("div", { class: "card sb-col" },
            h("strong", {}, "情報隔離追蹤表（" + knowledge.length + "）"),
            knowledge.length ? h("div", { class: "sb-list" }, ...knowledge.map((it) => h("div", { class: "sb-item" },
              h("span", {}, it.fact),
              h("small", { style: "color:var(--muted)" }, "知情者：" + ((it.known_by || []).join("、") || "公開")))))
              : h("small", { style: "color:var(--muted)" }, "尚未登記秘密情報。"))));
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
        const briefIn = h("textarea", { class: "input", rows: 3, placeholder: "初始情境描述（目前局勢、衝突焦點）" });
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
        modal({
          title: "開啟新沙盒推演場次",
          body: h("div", { class: "sb-col" },
            h("label", {}, "場次名稱"), titleIn,
            h("label", {}, "發生地點"), locSel,
            h("label", {}, "在場角色"), h("div", { class: "sb-row" }, ...(charChips.length ? charChips : [h("small", {}, "尚無角色")])),
            h("label", {}, "初始情境"), briefIn),
          okLabel: "開房",
          onOk: async () => {
            const res = await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/runs", {
              method: "POST",
              body: {
                title: titleIn.value.trim() || "未命名場景",
                location_id: locSel.value,
                participants: Array.from(picked),
                scene_brief: briefIn.value.trim(),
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
        h("strong", {}, r.title),
        h("small", { style: "color:var(--muted)" }, (r.parent_id ? "分岐 ｜ " : "") + r.turn_count + " 則訊息"))))
          : h("small", { style: "color:var(--muted)" }, "點右上角「＋ 開新場」開始推演。"));

      if (!activeRun) {
        return h("div", { class: "sb-split" }, runList,
          h("div", { class: "card" }, "請選擇左側推演場次，或建立新場次。"));
      }

      const inputBox = h("textarea", { class: "input", rows: 3, placeholder: "輸入導演指令或角色行動…（Ctrl+Enter 送出）" });
      const sendTurn = async (text) => {
        const msg = String(text !== undefined ? text : inputBox.value).trim();
        if (!msg) return;
        inputBox.value = "";
        try {
          toast("沙盒推演中…", "info");
          const res = await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/runs/" + encodeURIComponent(activeRun.id) + "/turn", {
            method: "POST",
            body: { input: msg, prompt_config: promptDraft, provider_id: promptDraft.provider_id || "" },
          });
          activeRun = res.run;
          await reloadWorld();
          refresh();
        } catch (err) {
          fail(err);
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
      const optChk = h("input", { type: "checkbox", checked: promptDraft.suggest_options !== false, onchange: (e) => { promptDraft.suggest_options = e.target.checked; } });
      const customPromptIn = h("textarea", {
        class: "input", rows: 2, placeholder: "自訂場景／導演 Prompt 覆寫（比照圖文短篇，可微調語氣與限制）",
        value: promptDraft.custom_system || "",
        oninput: (e) => { promptDraft.custom_system = e.target.value; },
      });

      const turns = activeRun.turns || [];
      const chatLog = h("div", { class: "sb-chat-log" },
        ...(turns.length ? turns.map((t, idx) => {
          const isLastAi = t.role === "assistant" && idx === turns.length - 1;
          const qOpts = isLastAi ? quickOptionsBox(extractQuickOptions(t.content), (txt) => sendTurn(txt), (txt) => { inputBox.value = txt; inputBox.focus(); }) : null;
          return h("div", { class: "sb-msg " + (t.role === "assistant" ? "assistant" : "user") },
            h("div", { class: "sb-msg-head" },
              h("span", {}, (t.speaker || t.role) + (t.model ? " · " + t.model : "") + (t.seconds ? " · " + t.seconds + "s" : "")),
              h("button", {
                class: "btn sm", type: "button",
                onclick: async () => {
                  const res = await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/runs/" + encodeURIComponent(activeRun.id) + "/fork", {
                    method: "POST", body: { turn_index: idx },
                  });
                  activeRun = res.run;
                  toast("已從第 " + (idx + 1) + " 則開啟分岐場次", "ok");
                  await reloadWorld(); refresh();
                },
              }, "從這裡分岐")),
            h("div", { class: "sb-msg-body" }, t.content),
            qOpts);
        }) : [h("small", { style: "color:var(--muted)" }, "尚未開始對話，在下方輸入指令啟動第一回合。")]));

      const deltaPanel = activeRun.delta_draft ? h("div", { class: "sb-delta-box" },
        h("strong", {}, "待審核狀態變動草稿（Delta Draft）"),
        h("pre", { class: "sb-delta-pre" }, JSON.stringify(activeRun.delta_draft, null, 2)),
        h("div", { class: "sb-row" },
          h("button", {
            class: "btn sm primary", type: "button",
            onclick: async () => {
              const res = await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/runs/" + encodeURIComponent(activeRun.id) + "/apply-delta", { method: "POST", body: {} });
              world = res.world;
              activeRun.delta_draft = null;
              toast("已確認並套用狀態變動至世界正本", "ok");
              refresh();
            },
          }, "確認套用"),
          h("button", {
            class: "btn sm", type: "button",
            onclick: () => { activeRun.delta_draft = null; refresh(); },
          }, "略過"))) : null;

      return h("div", { class: "sb-split" },
        h("div", { class: "sb-col" },
          runList,
          h("details", { class: "card", open: false },
            h("summary", { style: "cursor:pointer;font-weight:600" }, "Prompt 與模型設定"),
            h("div", { class: "sb-col", style: "margin-top:8px" },
              h("small", {}, "模型供應商"), provSel,
              h("small", {}, "場景模式"), sceneSel,
              h("small", {}, "敘事視角"), povSel,
              h("small", {}, "創作尺度"), ratingSel,
              h("label", { class: "sb-row", style: "gap:4px" }, optChk, "尾端自動產生 3 個可點選走向"),
              h("small", {}, "自訂補充 Prompt"), customPromptIn,
              h("button", {
                class: "btn sm", type: "button",
                onclick: async () => {
                  const res = await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/runs/" + encodeURIComponent(activeRun.id) + "/prompt-preview", {
                    method: "POST", body: { prompt_config: promptDraft },
                  });
                  modal({ title: "組裝後 System Prompt 預覽", body: h("pre", { style: "white-space:pre-wrap;font-size:12px;max-height:60vh;overflow:auto" }, res.system_prompt) });
                },
              }, "預覽 System Prompt")))),
        h("div", { class: "card sb-col" },
          h("div", { class: "sb-row", style: "justify-content:space-between" },
            h("strong", {}, activeRun.title),
            h("div", { class: "sb-row" },
              h("button", {
                class: "btn sm", type: "button",
                onclick: async () => {
                  toast("正在整理變動草稿…", "info");
                  const res = await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/runs/" + encodeURIComponent(activeRun.id) + "/extract-delta", {
                    method: "POST", body: { provider_id: promptDraft.provider_id || "" },
                  });
                  activeRun.delta_draft = res.delta_draft;
                  refresh();
                },
              }, "整理變動 (Delta)"),
              h("button", {
                class: "btn sm", type: "button",
                onclick: () => {
                  if (!books.length) { toast("找不到目標主區書本", "warn"); return; }
                  const selBook = h("select", { class: "input" }, ...books.map((b) => h("option", { value: b.id }, b.title + " (" + b.id + ")")));
                  const selZone = h("select", { class: "input" },
                    h("option", { value: "drafts" }, "卷草稿區（outline/drafts/）"),
                    h("option", { value: "candidates" }, "候選稿區（candidates/）"));
                  modal({
                    title: "匯出場次至主區（不碰正文 manuscript/）",
                    body: h("div", { class: "sb-col" }, selBook, selZone),
                    okLabel: "匯出",
                    onOk: async () => {
                      const res = await FE.api(API + "/worlds/" + encodeURIComponent(worldId) + "/runs/" + encodeURIComponent(activeRun.id) + "/export-book", {
                        method: "POST", body: { book_id: selBook.value, zone: selZone.value },
                      });
                      toast("已匯出至 " + res.rel_path, "ok");
                      return true;
                    },
                  });
                },
              }, "匯出至主區"))),
          chatLog,
          deltaPanel,
          inputBox,
          h("div", { class: "sb-row", style: "justify-content:flex-end" },
            h("button", { class: "btn primary", type: "button", onclick: () => sendTurn() }, "送出推演"))));
    }

    try {
      const [hInfo, bData] = await Promise.all([ensureHealth(), FE.api(API + "/books")]);
      info = hInfo;
      books = bData.books || [];
      await reloadWorld();
      refresh();
    } catch (err) {
      fail(err);
    }
  }

  FE.route("sandbox", (root) => renderList(root));
  FE.route("sandbox/:id", (root, params) => renderWorld(root, params.id));
})();
