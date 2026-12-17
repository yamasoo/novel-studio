/* 追蹤頁（轉移計畫 §8.2.16）：從 app.js 搬 viewTracking（原 783-929）＋ dueCh（原 773-780）。
   nsPage("b/:book/tracking","tracking",{book:true},render)；參數取 ctx.query.t。
   七個分頁（伏筆／時間線／讀者認知／角色關係／角色狀態／狀態卡／名詞表）照舊；表格全部改成節點（tableNode）。
   關係圖改用 FE.graph（Cytoscape）自畫：資料轉換、章的滑桿、配角篩選、詳細資料都在這支（舊 static/relgraph.js 已刪）。
   REL_VIEW／REL_NOTE 從 app.js 的全域改成這支的模組變數；角色卡與狀態卡用全域 docView（傳自己建的節點）；
   原生 confirm 全改 FE.confirm；重新載入一律 FE.route()（舊版是遞迴呼叫 viewTracking）。 */
(function () {
  "use strict";

  const { h } = FE;
  const { statusBadgeNode } = nsShared;
  const enc = encodeURIComponent;

  let REL_VIEW = "table";   // 角色關係：表格 / 關係圖
  let REL_NOTE = "";        // 「從角色檔建立」的說明，顯示在草稿上面

  // 伏筆「預計回收」→ 章號（規則同 project.due_chapter：「起推進」「呼應」「第二幕」「未排定」不算回收章）
  function dueCh(s) {
    const m = String(s || "").match(/^\s*第\s*(\d+)\s*(?:章)?(?:\s*[～~\-–至到]\s*第?\s*(\d+))?\s*章([\s\S]*)$/);
    if (!m) return null;
    const rest = m[3].trim();
    if (/^(起|開始|呼應|推進|再|埋|提及)/.test(rest)) return null;
    const n = parseInt(m[2] || m[1], 10);
    return /^(前後|左右)/.test(rest) ? n + 2 : n;
  }

  // ---------------------------------------------------------------- 伏筆列的一鍵操作
  // 直接改 tracking/foreshadowing.md：先用既有的 GET /file 拿 mtime，再 PUT /file 存回（後端會同步 .json）。
  // 只換目標列的那一格，其他列與表格前後文字原樣。
  const FS_COLS = {
    id: ["編號", "ID", "番号", "id"],
    planned_payoff: ["預計回收", "Planned payoff", "回収予定", "planned_payoff"],
    status: ["狀態", "Status", "状態", "status"],
  };

  // 「預計回收」→ 章號（中文「第N章」與英文「Ch. N」都認；「起推進」「呼應」不算）
  function payoffNo(s) {
    const t = String(s || "").trim();
    let m = t.match(/^第\s*(\d+)\s*(?:章)?(?:\s*[～~\-–至到]\s*第?\s*(\d+))?\s*章([\s\S]*)$/);
    if (m) {
      if (/^(起|開始|呼應|推進|再|埋|提及)/.test(m[3].trim())) return null;
      return parseInt(m[2] || m[1], 10);
    }
    m = t.match(/^(?:ch(?:apter)?\.?|ch-)\s*(\d+)(?:\s*[-–~]\s*(?:ch\.?\s*)?(\d+))?([\s\S]*)$/i);
    if (m) {
      if (/^(advance|advancing|echo|mention|from)/i.test(m[3].trim())) return null;
      return parseInt(m[2] || m[1], 10);
    }
    return null;
  }
  const fsChapterLabel = (n) => (bookLang() === "en" ? "Ch. " + n : "第" + n + "章");
  const fsDropped = () => ({ en: "dropped", ja: "破棄" }[bookLang()] || "廢棄");

  // 找到檔案裡第一張表；回傳 { lines, start, end, headers, cells(line) }
  function firstMdTable(text) {
    const lines = text.split("\n");
    const cells = (line) => line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((s) => s.trim());
    for (let i = 0; i < lines.length - 1; i++) {
      if (!lines[i].trim().startsWith("|") || !/^\s*\|[\s:\-|]+\|\s*$/.test(lines[i + 1])) continue;
      let j = i + 2;
      while (j < lines.length && lines[j].trim().startsWith("|")) j++;
      return { lines, start: i + 2, end: j, headers: cells(lines[i]), cells };
    }
    return null;
  }
  function colOf(headers, labels) {
    const want = labels.map((x) => x.toLowerCase());
    return headers.findIndex((h) => want.includes(String(h).trim().toLowerCase()));
  }
  // 只改 id 那一列、key 那一格；找不到回 null
  function setFsCell(text, id, key, value) {
    const t = firstMdTable(text);
    if (!t) return null;
    const ic = colOf(t.headers, FS_COLS.id), vc = colOf(t.headers, FS_COLS[key]);
    if (ic < 0 || vc < 0) return null;
    for (let i = t.start; i < t.end; i++) {
      const parts = t.cells(t.lines[i]);
      if (parts[ic] !== String(id)) continue;
      parts[vc] = value;
      t.lines[i] = "| " + parts.join(" | ") + " |";
      return t.lines.join("\n");
    }
    return null;
  }
  async function writeFsCell(id, key, value, signal) {
    const f = await FE.api(B("/file?path=" + enc(LAYOUT.FORESHADOWING)), { signal });
    const text = setFsCell(f.text, id, key, value);
    if (text == null) throw new Error("找不到這條伏筆或表格欄位；請直接編輯伏筆表。");
    await FE.api(B("/file"), { method: "PUT", body: { path: LAYOUT.FORESHADOWING, text, mtime: f.mtime }, signal });
  }

  // headers：表頭字串（列以表頭為鍵），或後端 tables.columns() 的 {key, label}（列以英文鍵為鍵、表頭顯示 label）
  function tableNode(id, headers, rows, opts) {
    const o = opts || {};
    const rowClass = o.rowClass || (() => "");
    const keyOf = (x) => (typeof x === "object" ? x.key : x);
    const labelOf = (x) => (typeof x === "object" ? x.label : x);
    const cell = o.cell || ((r, x) => r[keyOf(x)]);
    return h("div", { class: "table-wrap" },
      h("table", id ? { id } : {},
        h("thead", {}, h("tr", {}, headers.map((x) => h("th", {}, labelOf(x))))),
        h("tbody", {}, rows.map((r) => h("tr", { class: rowClass(r) },
          headers.map((x) => h("td", {}, cell(r, x))))))));
  }

  // ---------------------------------------------------------------- 角色關係圖（FE.graph）
  const MAIN_ROLES = ["主角", "主要配角"];   // 「顯示配角與反派」沒勾時只看得到這些
  const chNo = (s) => { const m = String(s || "").match(/\d+/); return m ? parseInt(m[0], 10) : 0; };
  const bareName = (id) => String(id == null ? "" : id).replace(/^[cf]:/, "");

  // 舊 relgraph 的章節規則：起始章 <= n，而且沒有結束章、或結束章 > n。
  function activeAt(data, n) {
    const ended = String((data && data.end) || "").trim();
    return chNo(data && data.start) <= n && (!ended || chNo(ended) > n);
  }

  let relGraph = null;   // 目前掛著的圖。FE 沒有 unmount 勾子，用 fe-route 事件收掉上一張。
  window.addEventListener("fe-route", () => {
    if (!relGraph) return;
    try { relGraph.destroy(); } catch (e) { /* 已經拆掉了 */ }
    relGraph = null;
  });

  const graphHint = (text) => h("div", { class: "muted", style: "padding:24px" }, text);

  // relations_graph → FE.graph：勢力是框，角色放進自己所屬勢力的框，關係列是帶箭頭的線。
  function graphData(g) {
    const nodes = g.nodes || [], rows = g.rows || [];
    const byName = {}; nodes.forEach((x) => { byName[x.name] = x; });
    const chars = nodes.filter((x) => x.kind === "角色");
    const facs = nodes.filter((x) => x.kind === "勢力");
    const facNames = new Set(facs.map((x) => x.name));
    const isFac = (name) => !!byName[name] && byName[name].kind === "勢力";
    const idOf = (name) => (isFac(name) ? "f:" : "c:") + name;
    // 角色對自己所屬（含 also）的勢力：靠框的位置表示，不畫線（舊版 own()）。
    const mine = (c, fac) => !!c && !!fac && c.kind === "角色" && fac.kind === "勢力"
      && (c.faction === fac.name || (c.also || []).includes(fac.name));
    const own = (r) => mine(byName[r.who], byName[r.toward]) || mine(byName[r.toward], byName[r.who]);

    const out = facs.map((x) => ({ id: idOf(x.name), label: x.name, box: true, data: { kind: "勢力" } }));
    chars.forEach((c) => out.push({
      id: idOf(c.name), label: c.name,
      group: facNames.has(c.faction) ? "f:" + c.faction : undefined,
      data: { kind: "角色", role: c.role || "" },
    }));
    const edges = [];
    rows.forEach((r) => {
      const a = byName[r.who], b = byName[r.toward];
      if (!a || !b || r.who === r.toward || own(r)) return;
      edges.push({
        id: "e" + edges.length, source: idOf(r.who), target: idOf(r.toward), label: r.relationship || "",
        data: { start: r.start_chapter, end: r.end_chapter, a: r.who, b: r.toward },
      });
    });
    return { nodes: out, edges, rows, byName, chars, facs, idOf, own };
  }

  // 掛一張關係圖：控制列（章節滑桿、配角篩選、回到中心、重新排列）＋圖＋詳細資料。
  async function mountGraph(card, d) {
    if (!d.relations_graph) {
      card.replaceChildren(graphHint("後端還沒送出關係圖資料——工作台程式是更新前啟動的，請關掉工作台（命令列視窗）後重新啟動，再回到這一頁。"));
      return;
    }
    if (!FE.graph) {
      card.replaceChildren(graphHint("關係圖的程式檔沒載入，請按 Ctrl+F5 強制重新整理。"));
      return;
    }
    const m = graphData(d.relations_graph);
    const latest = Math.max(parseInt(d.relations_graph.latest, 10) || 0, 0);
    const st = { n: latest, all: false };

    const nEl = h("b", { id: "rel-n" }, String(latest));
    const slider = h("input", { type: "range", id: "rel-chapter", min: "0", max: String(Math.max(latest, 1)), value: String(latest) });
    const allBox = h("input", { type: "checkbox", id: "rel-all" });
    const fitBtn = h("button", { class: "sm", type: "button", id: "rel-fit" }, "回到中心");
    const relayoutBtn = h("button", { class: "sm", type: "button", id: "rel-relayout" }, "重新排列");
    const statEl = h("div", { class: "muted small", id: "rel-stat", style: "margin-top:6px" });
    const detEl = h("div", { class: "small", id: "rel-detail", style: "margin-top:10px" });
    const canvas = h("div", { id: "rel-graph", style: "margin-top:8px;border:1px solid var(--line);border-radius:12px;overflow:hidden" });

    function renderDetail(id) {
      const nd = id ? m.byName[bareName(id)] : null;
      if (!nd) {
        detEl.replaceChildren(h("div", { class: "muted small" },
          `點圖上的人或勢力，這裡會列出他在第 ${st.n} 章的所有關係。滾輪縮放、拖背景移動。`));
        return;
      }
      const out = m.rows.filter((r) => r.who === nd.name), inn = m.rows.filter((r) => r.toward === nd.name);
      const line = (r, to) => h("div", { style: "padding:4px 0;border-bottom:1px dashed var(--line)" },
        h("b", {}, to ? r.toward : r.who), "　", r.relationship || "—",
        r.attitude ? h("span", { class: "badge", style: "margin-left:6px" }, r.attitude) : null,
        h("div", { class: "muted small" },
          [r.start_chapter ? `${r.start_chapter}起` : "", r.end_chapter ? `到${r.end_chapter}` : "目前有效", r.reason || ""]
            .filter(Boolean).join("　")));
      detEl.replaceChildren(
        h("div", { style: "font-size:15px;margin-bottom:2px" },
          h("b", {}, nd.name), "　",
          h("span", { class: "muted" }, nd.kind === "勢力" ? "勢力" : (nd.role || "角色"))),
        nd.kind === "角色"
          ? h("div", { class: "muted small" }, `所屬：${nd.faction || "無"}${(nd.also || []).length ? `（也在 ${nd.also.join("、")}）` : ""}`)
          : h("div", { class: "muted small" }, `成員：${(nd.members || []).join("、") || "無"}`),
        h("div", { style: "margin:10px 0 2px;font-weight:600;color:var(--ink-2)" }, `他對別人（${out.length}）`),
        out.length ? h("div", {}, out.map((r) => line(r, true))) : h("div", { class: "muted small" }, "沒有紀錄"),
        h("div", { style: "margin:10px 0 2px;font-weight:600;color:var(--ink-2)" }, `別人對他（${inn.length}）`),
        inn.length ? h("div", {}, inn.map((r) => line(r, false))) : h("div", { class: "muted small" }, "沒有紀錄"));
    }

    let handle = null;

    // 重算哪些節點／線該出現：角色看 role，勢力看有沒有看得到的成員或關係，線再看章節。
    function refresh(refit) {
      if (!handle) return;
      const visChars = m.chars.filter((c) => st.all || MAIN_ROLES.includes(c.role));
      const visSet = new Set(visChars.map((c) => c.name));
      const facVis = new Set(m.facs.filter((f) => visChars.some((c) => c.faction === f.name)).map((f) => f.name));
      m.rows.forEach((r) => {   // 沒有成員的勢力：只要和看得到的角色或勢力有關係就顯示
        const a = m.byName[r.who], b = m.byName[r.toward];
        if (!a || !b || !activeAt({ start: r.start_chapter, end: r.end_chapter }, st.n)) return;
        if (a.kind === "勢力" && (visSet.has(b.name) || facVis.has(b.name))) facVis.add(a.name);
        if (b.kind === "勢力" && (visSet.has(a.name) || facVis.has(a.name))) facVis.add(b.name);
      });
      const inGraph = (name) => visSet.has(name) || facVis.has(name);
      const hidden = new Set(m.chars.filter((c) => !visSet.has(c.name)).map((c) => m.idOf(c.name)));
      m.facs.forEach((f) => { if (!facVis.has(f.name)) hidden.add(m.idOf(f.name)); });
      handle.hide((item) => {
        if (item.type === "node") return hidden.has(item.id);
        return !activeAt(item.data, st.n) || !inGraph(item.data.a) || !inGraph(item.data.b);
      });
      const on = m.edges.filter((e) => activeAt(e.data, st.n) && inGraph(e.data.a) && inGraph(e.data.b));
      const away = m.rows.filter((r) => !m.own(r) && r.who !== r.toward && m.byName[r.who] && m.byName[r.toward]
        && activeAt({ start: r.start_chapter, end: r.end_chapter }, st.n) && !(inGraph(r.who) && inGraph(r.toward))).length;
      statEl.textContent = `${visChars.length} 個角色 · ${facVis.size} 個勢力 · ${on.length} 條關係 · 第 ${st.n} 章${away > 0 ? ` · 另有 ${away} 條涉及未顯示的角色` : ""}`;
      nEl.textContent = String(st.n);
      if (refit) handle.fit();
    }

    slider.oninput = () => { st.n = parseInt(slider.value, 10) || 0; refresh(false); };
    allBox.onchange = () => { st.all = allBox.checked; refresh(true); };
    fitBtn.onclick = () => { if (handle) handle.fit(); };
    relayoutBtn.onclick = () => { if (handle) handle.relayout(); };

    card.replaceChildren(
      h("div", { class: "row", style: "margin-bottom:4px" },
        h("label", { class: "cb", style: "margin:0" }, "看到第 ", nEl, " 章", slider),
        h("label", { class: "cb", style: "margin:0" }, allBox, " 顯示配角與反派"),
        h("span", { class: "grow" }),
        fitBtn, relayoutBtn),
      canvas, statEl, detEl);
    renderDetail(null);

    try {
      await FE.graph.load();
    } catch (e) {
      canvas.replaceWith(graphHint(`關係圖載不起來：${(e && e.message) || e}　請按 Ctrl+F5 重新整理。`));
      return;
    }
    if (!canvas.isConnected) return;   // 載入期間已經換頁
    try {
      handle = FE.graph.mount(canvas, {
        nodes: m.nodes, edges: m.edges, height: 520, label: "角色關係圖",
        on_select: (item) => { renderDetail(item && item.type === "node" ? item.id : null); },
      });
    } catch (e) {
      canvas.replaceWith(graphHint(`關係圖畫不出來：${(e && e.message) || e}　請按 Ctrl+F5 重新整理。`));
      return;
    }
    relGraph = handle;
    refresh(false);
  }

  async function render(ctx) {
    const signal = ctx.signal;
    const t = ctx.query.t || "foreshadow";
    const d = await FE.api(B("/tracking"), { signal });
    const latest = d.latest || 0;
    const chn = (s) => { const m = String(s || "").match(/(\d+)/); return m ? parseInt(m[1], 10) : null; };

    const tabs = [["foreshadow", "伏筆"], ["timeline", "時間線"], ["reader", "讀者認知"], ["relations", "角色關係"], ["chars", "角色狀態"], ["state", "狀態卡"], ["glossary", "名詞表"]];
    const tabsNode = h("div", { class: "tabs" }, tabs.map(([k, l]) => h("button", {
      class: "tab" + (k === t ? " active" : ""),
      onclick: () => FE.go("#/b/" + enc(S.book) + "/tracking?t=" + k),
    }, l)));
    const head = h("div", { class: "page-head" },
      h("div", {},
        h("h1", {}, "伏筆與時間線"),
        h("div", { class: "sub" }, `這裡是「已經發生的事實」，寫完章節後由 Claude 回寫。目前寫到第 ${latest} 章。`)),
      h("div", { class: "row" }, h("button", { class: "ai", onclick: () => Panel.openForm("review_all") }, "✨ 伏筆與角色健康檢查")));

    let body = null;
    let docEl = null;
    const after = [];   // 畫完之後才綁的事件

    if (t === "foreshadow") {
      const rows = d.foreshadow.rows;
      const fd = d.foreshadow_draft;
      const parts = [];
      const fsTable = (x, id) => tableNode(id, x.columns, x.rows, {
        rowClass: (r) => (["已回收", "廢棄"].includes(r.status) ? "dim done" : ""),
        cell: (r, c) => (c.key === "status" ? statusBadgeNode(r.status) : r[c.key]),
      });
      if (fd && fd.rows.length) {
        const adoptBtn = h("button", { class: "sm primary", id: "fs-adopt" }, "採用草稿");
        const discardBtn = h("button", { class: "sm danger", id: "fs-discard" }, "捨棄");
        parts.push(FE.section(`草稿（${fd.rows.length} 列，尚未生效）`, {
          color: "warn", id: "ns-trk-fs-draft",
          badge: h("span", { class: "row", style: "gap:6px" },
            adoptBtn,
            h("button", { class: "sm", onclick: () => openCharState(LAYOUT.FORESHADOWING_DRAFT) }, "編輯草稿"),
            discardBtn),
        },
          h("div", { class: "muted small" },
            "AI 比對的結果（拿後面的時間線與章節摘要逐條看還沒回收的伏筆；比對的逐條理由在草稿最後，按「編輯草稿」可以看）。請檢查引文與章號；採用後會取代現在的伏筆總表（舊的會先備份）。"),
          fsTable(fd, "fs-draft")));
        after.push(() => {
          adoptBtn.onclick = async () => {
            if (!(await FE.confirm("採用這份草稿？伏筆總表會換成草稿的內容（舊的會先備份）。"))) return;
            try {
              await FE.api(B("/tracking/foreshadow/adopt"), { method: "POST", signal });
              FE.toast("已採用伏筆總表");
              FE.route();
            } catch (e) { FE.fail(e); }
          };
          discardBtn.onclick = async () => {
            if (!(await FE.confirm("捨棄這份草稿？（會移到 .studio/backup）"))) return;
            try {
              await FE.api(B("/tracking/foreshadow/discard"), { method: "POST", signal });
              FE.route();
            } catch (e) { FE.fail(e); }
          };
        });
      }
      if (!rows.length) {
        parts.push(h("div", { class: "card empty" }, h("div", { class: "big" }, "⟲"), "還沒有伏筆紀錄。寫完章節後 Claude 會自動登記。"));
      } else {
        const hideBox = h("input", { type: "checkbox", id: "hide-done", checked: true });
        const fsOps = (r) => {
          if (["已回收", "廢棄"].includes(r.status)) return h("span", { class: "muted small" }, "已結束");
          const postpone = async () => {
            const n = payoffNo(r.planned_payoff);
            const next = n ? n + 10 : latest + 1 + 20;   // 沒寫就填「下一章再加 20 章」
            const from = n ? String(r.planned_payoff || "") : "尚未排定";
            if (!(await FE.confirm(`把 ${r.id} 的預計回收往後延？\n${from} → ${fsChapterLabel(next)}\n（伏筆沒有「延後」狀態，改的是「預計回收」欄）`))) return;
            try {
              await writeFsCell(r.id, "planned_payoff", fsChapterLabel(next), signal);
              FE.toast(`已延後 ${r.id}：預計回收 ${fsChapterLabel(next)}（伏筆沒有「延後」狀態，已往後挪 10 章）`, "ok");
              FE.route();
            } catch (e) { FE.fail(e); }
          };
          const drop = async () => {
            if (!(await FE.confirm(`把 ${r.id}「${r.content || ""}」標成「廢棄」？\n之後不再提醒這條伏筆，需要時仍可改回來。`))) return;
            try {
              await writeFsCell(r.id, "status", fsDropped(), signal);
              FE.toast(`已把 ${r.id} 標成廢棄`, "ok");
              FE.route();
            } catch (e) { FE.fail(e); }
          };
          return h("span", { class: "row", style: "gap:4px" },
            h("button", { class: "sm", type: "button", onclick: postpone }, "延後"),
            h("button", { class: "sm danger", type: "button", onclick: drop }, "廢棄"));
        };
        // 列是英文鍵（studio/tables.py），表頭用 columns 的 label
        const table = tableNode("fs-table", d.foreshadow.columns.concat([{ key: "__ops", label: "操作" }]), rows, {
          rowClass: (r) => {
            const done = ["已回收", "廢棄"].includes(r.status);
            const last = chn(r.last_seen) || chn(r.planted_in);
            const due = dueCh(r.planned_payoff);
            const stale = !done && ((["高", "中"].includes(r.priority) && last && latest - last > d.stale_foreshadow) || (due && latest > due));
            return (done ? "dim done " : "") + (stale ? "hl" : "");
          },
          cell: (r, x) => (x.key === "status" ? statusBadgeNode(r.status)
            : x.key === "__ops" ? fsOps(r) : r[x.key]),
        });
        parts.push(FE.section("伏筆", {
          color: "warn", id: "ns-trk-fs",
          badge: h("span", { class: "row", style: "gap:6px" },
            h("span", { class: "badge" }, String(rows.length)),
            h("button", {
              class: "sm",
              onclick: () => Panel.run("foreshadow_reconcile", {}),
              title: "拿後面的時間線與章節摘要逐條比對還沒回收的伏筆，結果存成草稿（按「採用草稿」才會生效）",
            }, "比對回收")),
        },
          h("div", { class: "row" },
            h("label", { class: "cb", style: "margin:0" }, hideBox, " 隱藏已回收／廢棄"),
            h("span", { class: "grow" }),
            h("span", { class: "muted small" },
              `黃底：重要度中以上、超過 ${d.stale_foreshadow} 章沒出現，或已過預計回收章（「預計回收」要寫成「第N章」才算；「起推進」「呼應」不算）`)),
          table));
        after.push(() => {
          const apply = () => table.querySelectorAll("tr.done").forEach((tr) => { tr.style.display = hideBox.checked ? "none" : ""; });
          hideBox.onchange = apply;
          apply();
        });
      }
      body = parts.length === 1 ? parts[0] : h("div", {}, parts);
    } else if (t === "timeline") {
      const rows = d.timeline.rows;
      body = rows.length
        ? FE.section("時間線", {
          color: "info", id: "ns-trk-tl",
          badge: h("span", { class: "badge" }, String(rows.length)),
        },
          h("div", { class: "muted small" }, "「讀者目前知道」是寫作時的資訊邊界；揭示章為「未揭示」的列以黃底標示。"),
          tableNode(null, d.timeline.columns, rows, { rowClass: (r) => (/未/.test(r.revealed_in || "") ? "hl" : "") }))
        : h("div", { class: "card empty" }, "還沒有時間線。");
    } else if (t === "reader") {
      const rd = d.reader_draft, rl = d.reader;
      // 列是英文鍵（studio/tables.py），表頭用 columns 的 label
      const isOpen = (r) => r.type !== "已知" && !(chn(r.resolved_in) && chn(r.resolved_in) <= latest);
      const readerTable = (x, id) => tableNode(id, x.columns, x.rows, {
        rowClass: (r) => (isOpen(r) ? "" : "dim done"),
        cell: (r, c) => (c.key === "type"
          ? h("span", { class: "badge " + (r.type === "誤認" ? "b-warn" : r.type === "懸念" ? "b-ok" : "") }, r.type)
          : r[c.key]),
      });
      const intro = h("div", { class: "muted small", style: "margin-bottom:8px" },
        "讀者讀到目前的認知：", h("b", {}, "懸念"), "是讀者在等答案的問題，", h("b", {}, "誤認"), "是讀者誤以為的事，",
        h("b", {}, "已知"), "是讀者知道、但劇中角色未必知道的事。寫稿時只帶和本章有關的；還沒回收的不會被提前說破。「作者真相」選填。");
      const parts = [];
      if (rd.rows.length) {
        const adoptBtn = h("button", { class: "sm primary", id: "rp-adopt" }, "採用草稿");
        const discardBtn = h("button", { class: "sm danger", id: "rp-discard" }, "捨棄");
        parts.push(FE.section(`草稿（${rd.rows.length} 條，尚未生效）`, {
          color: "warn", id: "ns-trk-reader-draft",
          badge: h("span", { class: "row", style: "gap:6px" },
            adoptBtn,
            h("button", {
              class: "sm",
              onclick: () => Panel.run("reader_reconcile", {}),
              title: "拿後面的時間線與章節摘要比對，找出已經揭曉、部分揭曉、重複的條目",
            }, "比對回收"),
            h("button", { class: "sm", onclick: () => openCharState(LAYOUT.READER_KNOWLEDGE_DRAFT) }, "編輯草稿"),
            discardBtn),
        },
          h("div", { class: "muted small" },
            `AI 產生的結果（從時間線轉換，或回收比對；比對的逐條理由在草稿最後，按「編輯草稿」可以看）。請檢查：有沒有把你的底牌寫成讀者已經在懷疑的懸念、有沒有漏掉你刻意埋的誤導、回收章對不對。${rl.rows.length ? "採用後會取代現在的帳本（舊的會先備份）。" : ""}`),
          readerTable(rd, "rp-draft")));
        after.push(() => {
          adoptBtn.onclick = async () => {
            if (!(await FE.confirm("採用這份草稿？之後寫稿、審查、回寫都會用它。"))) return;
            try {
              await FE.api(B("/tracking/reader/adopt"), { method: "POST", signal });
              FE.toast("已採用讀者認知帳本");
              FE.route();
            } catch (e) { FE.fail(e); }
          };
          discardBtn.onclick = async () => {
            if (!(await FE.confirm("捨棄這份草稿？（會移到 .studio/backup）"))) return;
            try {
              await FE.api(B("/tracking/reader/discard"), { method: "POST", signal });
              FE.route();
            } catch (e) { FE.fail(e); }
          };
        });
      }
      if (rl.rows.length) {
        const hideBox = h("input", { type: "checkbox", id: "hide-done", checked: true });
        const card = FE.section("讀者認知", {
          color: "accent", id: "ns-trk-reader",
          badge: h("span", { class: "badge" }, String(rl.rows.length)),
        },
          h("div", { class: "row" },
            h("label", { class: "cb", style: "margin:0" }, hideBox, " 隱藏已回收與已知"),
            h("span", { class: "grow" }),
            rd.rows.length ? null : h("button", {
              class: "sm",
              onclick: () => Panel.run("reader_reconcile", {}),
              title: "拿後面的時間線與章節摘要比對，找出已經揭曉、部分揭曉、重複的條目；結果存成草稿",
            }, "比對回收"),
            h("button", { class: "sm", onclick: () => openCharState(LAYOUT.READER_KNOWLEDGE) }, "編輯")),
          intro,
          readerTable(rl, "fs-table"));
        parts.push(card);
        after.push(() => {
          const apply = () => card.querySelectorAll("tr.done").forEach((tr) => { tr.style.display = hideBox.checked ? "none" : ""; });
          hideBox.onchange = apply;
          apply();
        });
      } else if (!rd.rows.length) {
        parts.push(h("div", { class: "card empty" },
          h("div", { class: "big" }, "?"),
          "還沒有讀者認知帳本。",
          h("br"),
          "新書寫完章節後會自動登記；已經寫了很多章的書，可以先從時間線轉換一份草稿，確認後再採用。",
          d.timeline.rows.length
            ? h("div", { style: "margin-top:12px" }, h("button", {
              class: "primary",
              onclick: () => Panel.run("reader_init", {}),
            }, `從時間線建立（AI 轉換，${d.timeline.rows.length} 列）`))
            : null));
      }
      docEl = h("div", { id: "doc", style: "margin-top:14px" });
      body = h("div", {}, parts, docEl);
    } else if (t === "relations") {
      const rd = d.relations_draft, rl = d.relations;
      // 列是英文鍵（studio/tables.py），表頭用 columns 的 label
      const cols = (x) => x.columns.filter((c) => c.key !== "id");
      const relTable = (x, id) => tableNode(id, cols(x), x.rows, {
        rowClass: (r) => (r.end_chapter ? "dim done" : ""),
      });
      const intro = h("div", { class: "muted small", style: "margin-bottom:8px" },
        "誰對誰的關係，一個方向一列（A 對 B、B 對 A 分開記）。關係改變時，舊的那列會填上「結束章」、另開一列，所以歷史都留著；淡色的列是已經結束的舊關係。寫稿時只帶在場角色之間、目前有效的關係。");
      const buildBtn = (label) => h("button", {
        class: "sm rl-build",
        title: "把各角色檔「## 關係」裡的「對象：描述」整理成表格草稿。不用模型、不花 token；確認後才會生效。",
        onclick: async (ev) => {
          const b = ev.target;
          b.disabled = true;
          try {
            const r = await FE.api(B("/tracking/relations/build"), { method: "POST", signal });
            REL_NOTE = r.message || "";
            FE.route();
          } catch (e) { FE.fail(e); b.disabled = false; }
        },
      }, label);
      const parts = [];
      if (rd.rows.length) {
        const adoptBtn = h("button", { class: "sm primary", id: "rl-adopt" }, "採用草稿");
        const discardBtn = h("button", { class: "sm danger", id: "rl-discard" }, "捨棄");
        const noteNode = REL_NOTE ? FE.md.render(REL_NOTE) : null;
        if (noteNode) { noteNode.classList.add("small"); noteNode.style.marginBottom = "8px"; }
        parts.push(FE.section(`草稿（${rd.rows.length} 列，尚未生效）`, {
          color: "warn", id: "ns-trk-rel-draft",
          badge: h("span", { class: "row", style: "gap:6px" },
            adoptBtn,
            h("button", { class: "sm", onclick: () => openCharState(LAYOUT.RELATIONS_DRAFT) }, "編輯草稿"),
            discardBtn),
        },
          noteNode,
          h("div", { class: "muted small" },
            `從角色檔的「## 關係」整理出來的，「關係」欄是角色檔那句描述原文。請檢查：對象有沒有認錯人、方向對不對、要不要把描述拆成「關係」和「態度」。${rl.rows.length ? "採用後會取代現在的關係表（舊的會先備份）。" : ""}`),
          relTable(rd, "rl-draft")));
        after.push(() => {
          adoptBtn.onclick = async () => {
            if (!(await FE.confirm("採用這份草稿？之後寫稿、審查、回寫都會用它。"))) return;
            try {
              await FE.api(B("/tracking/relations/adopt"), { method: "POST", signal });
              REL_NOTE = "";
              FE.toast("已採用角色關係表");
              FE.route();
            } catch (e) { FE.fail(e); }
          };
          discardBtn.onclick = async () => {
            if (!(await FE.confirm("捨棄這份草稿？（會移到 .studio/backup）"))) return;
            try {
              await FE.api(B("/tracking/relations/discard"), { method: "POST", signal });
              REL_NOTE = "";
              FE.route();
            } catch (e) { FE.fail(e); }
          };
        });
      }
      if (rl.rows.length) {
        parts.push(h("div", { class: "row", style: "margin-bottom:10px" },
          h("div", { class: "seg compact" },
            [["table", " 表格"], ["graph", " 關係圖（依勢力分組）"]].map(([v, label]) => h("label", {},
              h("input", {
                type: "radio", name: "rel-view", value: v, checked: REL_VIEW === v,
                onchange: () => { REL_VIEW = v; FE.route(); },
              }),
              h("span", {}, label))))));
      }
      if (rl.rows.length && REL_VIEW === "graph") {
        const card = h("div", { class: "card" });
        parts.push(card);
        after.push(() => {
          mountGraph(card, d).catch((e) => {
            card.replaceChildren(graphHint(`關係圖出錯：${(e && e.message) || e}　請按 Ctrl+F5 重新整理。`));
          });
        });
      } else if (rl.rows.length) {
        const hideBox = h("input", { type: "checkbox", id: "hide-done", checked: true });
        const filterInput = h("input", { type: "text", id: "rl-filter", placeholder: "篩選角色或關鍵字", style: "max-width:200px;margin-left:10px" });
        const card = FE.section("角色關係", {
          color: "info", id: "ns-trk-rel",
          badge: h("span", { class: "badge" }, String(rl.rows.length)),
        },
          h("div", { class: "row" },
            h("label", { class: "cb", style: "margin:0" }, hideBox, " 只看目前有效"),
            filterInput,
            h("span", { class: "grow" }),
            rd.rows.length ? null : buildBtn("從角色檔補關係草稿"),
            h("button", { class: "sm", onclick: () => openCharState(LAYOUT.RELATIONS) }, "編輯")),
          intro,
          relTable(rl, "fs-table"));
        parts.push(card);
        after.push(() => {
          const apply = () => {
            const q = filterInput.value.trim(), hide = hideBox.checked;
            card.querySelectorAll("#fs-table tbody tr").forEach((tr) => {
              tr.style.display = ((hide && tr.classList.contains("done")) || (q && !tr.textContent.includes(q))) ? "none" : "";
            });
          };
          hideBox.onchange = apply;
          filterInput.oninput = apply;
          apply();
        });
      } else if (!rd.rows.length) {
        parts.push(h("div", { class: "card empty" },
          h("div", { class: "big" }, "⇄"),
          "還沒有角色關係表。",
          h("br"),
          "新書寫到前幾章時會自動登記；已經寫了很多章的書，可以從角色檔的「## 關係」轉換一份草稿，確認後再採用。",
          h("div", { style: "margin-top:12px" }, buildBtn("從角色檔建立草稿"))));
      }
      docEl = h("div", { id: "doc", style: "margin-top:14px" });
      body = h("div", {}, parts, docEl);
    } else if (t === "chars") {
      body = d.characters.length
        ? h("div", {},
          h("div", { class: "grid g3" }, d.characters.map((c) => {
            const last = chn(c.last), gap = last ? latest - last : null;
            return h("div", {
              class: "card item", style: "cursor:pointer",
              onclick: () => openCharState(c.file),
            },
              h("div", { class: "row" },
                h("span", { class: "nm", style: "font-size:15px" }, c.name),
                h("span", { class: "grow" }),
                gap !== null && gap > 15 ? h("span", { class: "badge b-warn" }, `${gap} 章未登場`) : null),
              h("div", { class: "muted small" }, `最後登場：${c.last || "—"}　·　更新至：${c.updated_to || "—"}`));
          })),
          h("div", { id: "doc", style: "margin-top:14px" }))
        : h("div", { class: "card empty" }, "還沒有角色狀態。");
    } else if (t === "state") {
      docEl = h("div", { id: "doc" });
      body = docEl;
    } else if (t === "glossary") {
      const g = d.glossary;
      body = g.rows.length
        ? FE.section("名詞表", {
          color: "ok", id: "ns-trk-glossary",
          sub: `${g.rows.length} 條`,
          badge: h("span", { class: "row", style: "gap:6px" },
            h("button", {
              class: "sm",
              onclick: () => Panel.run("glossary_org", {}),
              title: "AI 重新分類（地點、組織、物品、技術、制度……），把地點、船艦、武器等寫成設定集的主題檔，合併重複的勢力；名詞表留作索引。結果先存成草稿",
            }, "整理進設定集"),
            h("button", {
              class: "sm",
              onclick: () => FE.go("#/b/" + enc(S.book) + "/bible?t=core&f=" + enc(LAYOUT.GLOSSARY)),
            }, "編輯名詞表")),
        },
          tableNode(null, g.columns, g.rows))
        : h("div", { class: "card empty" }, "名詞表是空的。");
    }

    ctx.view(head, tabsNode, body);
    after.forEach((fn) => fn());
    if (t === "state" && docEl) await docView(docEl, LAYOUT.STATE_CARD, { signal });
  }

  nsPage("b/:book/tracking", "tracking", { book: true }, render);
})();
