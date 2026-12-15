/* 總覽頁（轉移計畫 §8.2.5）：從 app.js 的 viewOverview（原 628-697，含區塊標頭 627）與 alertHtml（原 706-719）搬過來。
   註冊兩個 PAGES key：
     "b/:book"          → #/b/<book>（無子路徑）與尾斜線都畫總覽；有殘餘段（沒登記的頁）時畫 404（不再回舊 route()）。
                          留著這個 key 是因為 matchPage 取最長命中：刪掉它，#/b/<book> 會直接掉到 not_found。
     "b/:book/overview" → #/b/<book>/overview。
   renderPipe／pipeModal／setBookLang／splitFM／docView／spinoffDialog 仍是 app.js 全域（PIPE 那批才搬）。 */
(function () {
  "use strict";

  const { h } = FE;
  const { fmtNum, unitCh, statusBadgeNode, bookPath } = nsShared;

  function alertNode(a) {
    let btn = null;
    if (a.chapter) {
      btn = h("button", {
        class: "sm",
        onclick: () => FE.go(bookPath("/ch/" + a.chapter + "?tab=" + (a.tab || "candidate"))),
      }, a.tab === "revision" ? "確認" : "審閱");
    } else if (a.action === "recoveries") {
      btn = h("button", { class: "sm", onclick: () => FE.go(bookPath("/jobs")) }, "查看");
    } else if (a.action === "stale") {
      btn = h("button", { class: "sm", onclick: () => FE.go(bookPath("/outline")) }, "查看");
    } else if (a.action === "orphans") {
      btn = h("button", { class: "sm", onclick: () => FE.go(bookPath("/chapters")) }, "查看");
    } else if (a.action === "sync_tracking") {
      btn = h("button", { class: "sm", onclick: () => Panel.run("sync_tracking", {}) }, "補齊");
    } else if (a.action === "rewriteback") {
      btn = h("button", {
        class: "sm",
        onclick: async () => {
          const ok = await FE.confirm(FE.t(`重跑第${a.chapter_no}章的回寫追蹤？會依正文重新整理這章的摘要、伏筆、時間線、角色狀態等。`));
          if (ok) Panel.run("accept", { chapter: a.chapter_no, path: a.path || "" });
        },
      }, "重跑回寫");
    } else if (a.action === "reverse") {
      btn = h("button", { class: "sm primary", onclick: () => FE.go(bookPath("/reverse")) }, "前往");
    } else if (a.kind === "懸念久未回收") {
      btn = h("button", { class: "sm", onclick: () => FE.go(bookPath("/tracking?t=reader")) }, "查看");
    } else if (a.kind === "設定草稿") {
      btn = h("button", { class: "sm", onclick: () => FE.go(bookPath("/bible?t=drafts")) }, "查看");
    } else if ((a.kind || "").startsWith("伏筆")) {
      btn = h("button", { class: "sm", onclick: () => FE.go(bookPath("/tracking")) }, "查看");
    }
    const more = a.details && a.details.length > 1
      ? h("details", { class: "small", style: "margin-top:4px" },
        h("summary", {}, `展開 ${a.details.length} 項`),
        a.details.map((x) => h("div", {}, x)))
      : null;
    return h("div", { class: "alert " + a.level },
      h("span", { class: "k" }, a.kind),
      h("span", { class: "t" }, a.text, more),
      btn);
  }

  // 開書進度的步驟條：完成的加 ✓、進行中的用 ●、其餘用 ─；每步都可點擊回頭檢視或重跑（F8＋無障礙）。
  const STEP_NO = ["①", "②", "③", "④", "⑤", "⑥", "⑦", "⑧", "⑨", "⑩"];
  const STEP_JUMP = {
    setup: () => Panel.openForm("setup_new", {}),
    concept: () => FE.go(bookPath("/outline")),
    master: () => FE.go(bookPath("/outline")),
    volume: () => FE.go(bookPath("/outline")),
    settings: () => FE.go(bookPath("/bible")),
    cards: () => FE.go(bookPath("/chapters")),
  };

  function stepsBar(steps) {
    if (!steps || !steps.length) return null;
    const kids = [];
    steps.forEach((s, i) => {
      if (i) kids.push(h("span", { class: "muted small", "aria-hidden": "true" }, "───"));
      const go = STEP_JUMP[s.id];
      const onActivate = go ? () => go() : null;
      const attrs = {
        class: (s.current ? "badge" : "muted small") + (onActivate ? " click" : ""),
        ...(onActivate ? {
          role: "button",
          tabindex: "0",
          style: "cursor:pointer",
          onclick: onActivate,
          onkeydown: (ev) => {
            if (ev.key === "Enter" || ev.key === " ") {
              ev.preventDefault();
              onActivate();
            }
          },
        } : {}),
      };
      kids.push(h("span", attrs,
        STEP_NO[i] || String(i + 1), " ", s.label, " ", s.done ? "✓" : (s.current ? "●" : "─")));
    });
    return h("div", { class: "row", style: "margin-top:6px" }, kids);
  }

  // 六步之後的「卷層轉折」與待審閱／待採用動作：這些 id 會把 primary 從 page-head 搶到下一步卡。
  // 單純「寫第 N 章」不算轉折：舊書的寫文 primary 留在 page-head，行為與改版前一樣。
  const VOLUME_STEPS = ["volume_end", "volume_next", "cards", "review_candidate", "volume_adopt", "settings_promote"];

  // 「開始{0}」是太泛用的範本（會套到書的內容），所以不加語言檔；改成：繁中照舊，
  // 其他語言用專用鍵的前後綴（標 skip），中間的步驟名照一般規則翻（精確鍵或「第{0}卷卷綱」這類範本）。
  function stepLabel(ns) {
    if (ns.cta || ns.action === "write") return ns.cta || ns.label;
    const lang = FE.i18n && FE.i18n.lang;
    if (!lang || lang === "zh-TW") return `開始${ns.label}`;
    const [pre, post = ""] = FE.t("開始{0}（下一步按鈕）").split("{0}");
    return h("span", {},
      pre ? h("span", { "data-i18n-skip": "" }, pre) : null,
      h("span", {}, ns.label),
      post ? h("span", { "data-i18n-skip": "" }, post) : null);
  }

  function stepGo(ns) {
    return ns.go ? () => FE.go(bookPath(ns.go)) : () => Panel.openForm(ns.action, ns.prefill || {});
  }

  // 「下一步」卡：新書（還沒寫正文）與進入卷層之後，這顆 #ov-next 是頁面上唯一的 primary；
  // 其他舊書的 primary 仍然留在 page-head，所以這裡降為次要。
  function nextStepCard(ns, isPrimary, ov) {
    if (!ns) return null;
    const st = (ov && ov.initial_setup) || null;
    const extra = [];
    if (ns.id === "settings" && st) {
      extra.push(h("button", { onclick: () => Panel.openForm("promote_drafts", {}) },
        `草稿轉正式（${st.drafts} 份草稿）`));
      extra.push(h("button", { onclick: () => FE.go(bookPath("/bible")) }, "去設定集看看"));
    } else if (ns.id === "settings_promote" && st) {
      extra.push(h("button", { onclick: () => FE.go(bookPath("/bible?t=drafts")) }, "去設定集看看"));
    }
    const now = (ns.id === "settings" || ns.id === "settings_promote") && st
      ? `現在：角色 ${st.characters} 個、勢力 ${st.factions} 個、世界觀 ${st.worlds} 個正式檔（門檻：角色 ≥ ${st.min_characters}，且勢力或世界觀 ≥ 1）。`
      : null;
    return FE.section(`下一步：${ns.label}`, { color: "accent", id: "ns-ov-next" },
      h("p", { class: "muted small", style: "margin:0" }, ns.desc || ""),
      now ? h("p", { class: "muted small", style: "margin:0" }, now) : null,
      h("div", { class: "row" },
        h("button", {
          id: "ov-next",
          class: isPrimary ? "primary" : null,
          onclick: stepGo(ns),
        }, stepLabel(ns)),
        extra));
  }

  // 卷層狀態卡：第幾卷、範圍、已寫幾章、還缺幾章章綱，加上「這一卷用自動跑」與「反推補這一卷」。
  // 只在有正式卷綱時出現（單卷書沒有界線，畫出來只是雜訊）。
  function volumeCard(ov) {
    const v = ov && ov.volume;
    if (!v || v.mode !== "卷綱") return null;
    const title = FE.t(`第${v.no}卷`) + (v.name ? "《" + v.name + "》" : "");   // 只翻「第N卷」；卷名是書的內容
    const bits = [`第${v.lo}–${v.hi}章`,
      `已寫 ${v.written}/${v.total} 章`,
      `章綱 ${v.planned}/${v.total} 章`];
    if (v.missing_cards) bits.push(`還缺 ${v.missing_cards} 章章綱`);
    if (v.full) bits.push("這一卷寫滿了");
    const from = Math.max(v.lo, (ov.next && ov.next.no) || v.lo);
    return FE.section(title, {
      color: "info", id: "ns-ov-volume", sub: v.rel || "", attrs: { id: "ov-volume" },
    },
      h("p", { class: "muted small", style: "margin:0" }, bits.map((b) => FE.t(b)).join("　·　")),   // 每段各自翻譯再接（接起來的整句對不到翻譯鍵）
      h("div", { class: "row" },
        !v.full
          ? h("button", { onclick: () => pipeModal(from, v.hi) }, "這一卷剩下的用自動跑")
          : null,
        v.written
          ? h("button", { onclick: () => FE.go(bookPath("/reverse?upto=" + v.hi)) }, "從正文反推設定（補這一卷）")
          : null,
        h("button", { onclick: () => FE.go(bookPath("/drift?from=" + v.lo + "&to=" + v.hi)) }, "卷末體檢")));
  }

  // 資料夾還不是小說專案（沒有 CLAUDE.md）：依 ov.setup.state 分「訪談進行中／訪談中斷／真的不是小說專案」三態。
  async function renderNonBook(ctx, ov) {
    const draftPath = LAYOUT.SPINOFF_DRAFTS + "/" + LAYOUT.SPINOFF_SKELETON_MD;
    let hasDraft = false;
    try {
      await FE.api(B("/file?path=" + encodeURIComponent(draftPath)), { signal: ctx.signal });
      hasDraft = true;
    } catch (e) {
      if (e && e.name === "AbortError") throw e;
    }

    const setup = (ov && ov.setup) || {};
    const state = setup.state || "none";

    const draftBody = h("div", { id: "ov-draft-body" });
    const draftCard = h("div", { class: "card", id: "ov-draft-card", style: "display:none" },
      h("div", { class: "card-title" },
        h("h2", {}, "參考書骨架草稿"),
        h("span", { class: "muted small" }, draftPath)),
      h("p", { class: "muted small" }, "這是模型依參考書產生的草稿，還不是這本書的設定；不會自動套用。"),
      draftBody);
    const draftBtn = h("button", {
      id: "ov-draft",
      onclick: () => {
        draftCard.style.display = "";
        draftBtn.disabled = true;
        docView(draftBody, draftPath);
      },
    }, "查看參考書骨架草稿");

    let title, desc, note = null, buttons;
    if (state === "interviewing") {
      title = "開書訪談正在進行";
      desc = `題目在右側面板，點選項就好。已經回答 ${setup.answered || 0} 題。`;
      if (setup.provider_type === "claude_code") {
        note = h("p", { class: "muted small" },
          "這個模式沒有選項按鈕，建議切到 API 執行者；也可以直接在下方回覆框用文字回答。");
      }
      buttons = [
        h("button", { class: "primary", onclick: () => Panel.toggle(true) }, "打開右側面板"),
        h("button", {
          onclick: async () => {
            const ok = await FE.confirm("重新開始訪談會蓋掉目前答過的題目，要繼續嗎？");
            if (!ok) return;
            try {
              await FE.api(B("/setup-answers/clear"), { method: "POST", body: {} });
              Panel.openForm("setup_new");
            } catch (e) { FE.fail(e); }
          },
        }, "重新開始訪談"),
      ];
    } else if (state === "interrupted") {
      title = "開書訪談還沒完成";
      const answered = Number(setup.answered) || 0;
      desc = "訪談開始過但沒有做完，所以還沒產生 CLAUDE.md。把剩下的問題答完就會有進度與資料。"
        + (answered ? `已答 ${answered} 題會沿用、不重問。` : "");
      buttons = [h("button", { class: "primary", onclick: () => Panel.openForm("setup_new") }, "繼續開書訪談")];
    } else {
      title = "這個資料夾還不是小說專案";
      desc = "還沒有 CLAUDE.md。開書訪談完成後，這裡就會出現進度與資料。";
      buttons = [
        h("button", { class: "primary", onclick: () => Panel.openForm("setup_new") }, "開始開書訪談"),
        h("button", { id: "ov-spin", onclick: () => spinoffDialog() }, "用參考書產生故事骨架"),
        h("button", { onclick: () => FE.go("#/import") }, "匯入舊稿 →"),
        hasDraft ? draftBtn : null,
      ];
    }

    // 標題下的小字要說實話：訪談正在跑的時候不能寫「還不是小說專案」
    const subText = state === "interviewing" ? "開書訪談進行中"
      : state === "interrupted" ? "開書訪談還沒完成" : "這個資料夾還不是小說專案";
    ctx.view(
      h("div", { class: "page-head" },
        h("div", {}, h("h1", {}, S.book), h("div", { class: "sub" }, subText))),
      h("div", { class: "card" },
        h("h2", {}, title),
        h("p", {}, desc),
        note,
        h("div", { class: "row" }, buttons)),
      hasDraft ? draftCard : null);
  }

  async function render(ctx) {
    const ov = await FE.api(B("/overview"), { signal: ctx.signal });
    if (!S.books.length) S.books = (await FE.api("/api/books", { signal: ctx.signal })).books;
    if (!ov.is_book) return renderNonBook(ctx, ov);

    const sc = ov.status_count, total = Math.max(ov.chapters, 1);
    const seg = (n, cls) => (n ? h("div", { class: cls, style: "width:" + (n / total) * 100 + "%" }) : null);
    S.bookLang = ov.lang || S.bookLang;
    const [, stateBody] = splitFM(ov.state_card || "");
    const next = ov.next;
    // 還沒有正文的新書，以及六步完成後的卷層：頁面上唯一的 primary 由「下一步」卡決定，
    // page-head 那排一律降為次要。
    const newBook = (ov.written || 0) === 0;
    const stepsUndone = !!(ov.steps && ov.steps.some((s) => !s.done));
    // 開書階段＝新書且六步尚未完成：頁首右側的寫作按鈕先收起，primary 交給「下一步」卡。
    const opening = newBook && stepsUndone;
    const volStep = VOLUME_STEPS.indexOf(ov.next_step && ov.next_step.id) >= 0;
    const showNext = newBook || volStep;
    // 整章自動流程的進度條由 app.js 的 renderPipe 畫進 .pipe-box（換頁後不要再畫到新頁上）。
    setTimeout(() => { if (ctx.active()) renderPipe(); }, 0);

    const langSel = h("select", {
      id: "book-lang",
      onchange: (ev) => setBookLang(ev.target.value),
      value: ov.lang || "zh-TW",
    },
      h("option", { value: "zh-TW" }, "繁體中文"),
      h("option", { value: "en" }, "English"),
      h("option", { value: "ja" }, "日本語"));

    const stateText = stateBody.trim();
    const stateEl = stateText
      ? FE.md.render(stateBody)
      : h("div", { class: "md" }, h("span", { class: "muted" }, "還沒有狀態卡。寫完第一章後會自動產生。"));
    stateEl.setAttribute("lang", ov.lang || "zh-TW");

    const statsCards = [
      h("div", { class: "card stat" }, h("div", { class: "num" }, ov.written), h("div", { class: "lbl" }, "已寫章數")),
      h("div", { class: "card stat" }, h("div", { class: "num" }, fmtNum(ov.chars)), h("div", { class: "lbl" }, ov.unit === "words" ? "正文詞數" : "正文字數")),
      h("div", { class: "card stat" }, h("div", { class: "num" }, ov.chapters), h("div", { class: "lbl" }, "已規劃章數（含章綱）")),
      h("div", { class: "card stat" }, h("div", { class: "num" }, next.no),
        h("div", { class: "lbl" }, "下一章 ", next.has_card ? statusBadgeNode(next.card_status) : h("span", { class: "badge b-bad" }, "沒有章綱"))),
    ];
    const nextEl = showNext ? nextStepCard(ov.next_step, true, ov) : null;
    const volEl = volumeCard(ov);
    const topSection = (nextEl || volEl)
      ? h("div", { class: "ov-hero" },
        h("div", { class: "ov-hero-main" }, nextEl, volEl),
        h("div", { class: "ov-stats-2x2" }, statsCards))
      : h("div", { class: "grid g4" }, statsCards);

    const hasCandForNext = (ov.alerts || []).some((a) => a.kind === "候選稿" && Number(a.chapter) === Number(next.no));
    const openWriteNext = async () => {
      if (hasCandForNext) {
        const ok = await FE.confirm(FE.t("第{0}章已有候選稿，重寫會覆蓋現有候選稿，要繼續嗎？", next.no));
        if (!ok) return;
      }
      Panel.openForm("write", { from: next.no, to: next.no });
    };

    ctx.view(
      h("div", { class: "page-head" },
        h("div", {},
          h("h1", {}, S.book),
          h("div", { class: "sub" }, ov.hook || ""),
          h("div", { class: "sub small" }, h("label", {}, "寫作語言：", langSel)),
          // 新書，或六步尚未完成的書（例如匯入舊稿）都要看得到開書進度；六步都完成且已有正文才收起
          (newBook || stepsUndone) ? stepsBar(ov.steps) : null),
        opening ? null : h("div", { class: "row" },
          next.has_card
            ? h("button", { class: showNext ? null : "primary", onclick: openWriteNext },
              FE.t(`寫第${next.no}章`) + (next.title ? "《" + next.title + "》" : ""))   // 只翻「寫第N章」；章名是書的內容
            : h("button", { class: showNext ? null : "primary", onclick: () => Panel.openForm("chapter_cards", { from: next.no, to: next.no + 9 }) },
              `排第${next.no}–${next.no + 9}章的章綱`),
          h("button", { onclick: () => pipeModal(next.no) }, "⚡ 整章自動"),
          h("button", { onclick: () => turboModal(next.no) }, "🚀 超速文本"),
          h("button", { onclick: () => Panel.openForm("review", { from: Math.max(1, ov.latest - 4), to: Math.max(1, ov.latest) }) }, "審查最近章節"),
          h("button", { onclick: () => FE.go(bookPath("/drift")) }, "卷末體檢"))),
      topSection,
      h("div", { class: "pipe-box" }),
      FE.section("章綱進度", {
        color: "ok", id: "ns-ov-progress",
        badge: h("a", { href: bookPath("/chapters") }, "看全部章節 →"),
      },
        h("div", { class: "progress" },
          seg(sc["已寫"], "c-written"), seg(sc["已確認"], "c-confirmed"), seg(sc["草稿"], "c-draft"), seg(sc["無章綱"], "c-none")),
        h("div", { class: "legend" },
          h("span", {}, h("i", { class: "c-written" }), `已寫 ${sc["已寫"] || 0}`),
          h("span", {}, h("i", { class: "c-confirmed" }), `章綱已確認 ${sc["已確認"] || 0}`),
          h("span", {}, h("i", { class: "c-draft" }), `章綱草稿 ${sc["草稿"] || 0}`),
          sc["無章綱"] ? h("span", {}, h("i", { class: "c-none" }), `有正文無章綱 ${sc["無章綱"]}`) : null)),
      h("div", { class: "grid g2", style: "margin-top:14px" },
        FE.section("需要注意", {
          color: ov.alerts.length ? "warn" : "ok", id: "ns-ov-alerts",
          badge: h("span", { class: "badge" }, String(ov.alerts.length)),
        },
          h("div", { class: "ov-scroll" },
            ov.alerts.length ? ov.alerts.map(alertNode) : h("div", { class: "muted" }, "一切正常。"))),
        FE.section("狀態卡", {
          color: "info", id: "ns-ov-state", class: "state",
          badge: h("a", { href: bookPath("/tracking?t=state") }, "開啟 →"),
        },
          h("div", { class: "ov-scroll" }, stateEl))),
      ov.recent.length
        ? FE.section("最近章節", { color: "neutral", id: "ns-ov-recent", sub: String(ov.recent.length) },
          h("table", {}, ov.recent.map((c) => h("tr", {
            class: "click",
            onclick: () => FE.go(bookPath("/ch/" + c.no)),
          },
            h("td", {}, `第${c.no}章`),
            h("td", {}, c.title),
            h("td", { class: "num" }, `${fmtNum(c.chars)} ${unitCh(ov.unit)}`)))))
        : null);
  }

  // #/b/<book>：0 個殘餘段就是總覽。有殘餘段（沒有登記的頁）或書不存在時只畫 404，不再呼叫舊 route()。
  // 不能直接刪掉這個 key：matchPage 是「最長的 key 勝出」，刪了 #/b/<book> 反而會落到 not_found。
  // 這裡的節點刻意與 fekit core.js 的 notFoundView 一致（div.empty「找不到這個頁面。回首頁」）。
  const notFound = () => h("div", { class: "empty" }, "找不到這個頁面。", " ", h("a", { href: "#/" }, "回首頁"));

  // 書不在 S.books 裡就先重抓一次目錄再判斷（外建目錄的情況），免得上來就對不存在的書發請求
  async function knownBook(id) {
    if (!id) return false;
    if ((S.books || []).some((b) => b.id === id)) return true;
    try { S.books = (await FE.api("/api/books")).books; } catch (e) { /* 目錄讀不到就當作不認識 */ }
    return (S.books || []).some((b) => b.id === id);
  }

  // 不用 nsPage 的 book 選項：它會在 handler 之前就 setBook（對不存在的書會讓面板去輪詢一個 404 的任務端點）。
  nsPage("b/:book", "overview", {}, async (ctx) => {
    const id = ctx.params.book;
    const known = await knownBook(id);
    if (known) await setBook(id);
    else await setBook(null, true);
    if (ctx.args.length || !known) { ctx.view(notFound()); return; }
    await render(ctx);
  });
  nsPage("b/:book/overview", "overview", { book: true }, render);
})();
