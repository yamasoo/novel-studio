/* 章節頁（轉移計畫 §8.2.4）：從 app.js 的 viewChapters 搬過來（原本 723-743，含區塊標頭 722）。
   Panel.openForm 是面板門面；pipeModal／renderPipe 還在 app.js（跟 PIPE 一起在單章那批才搬），這裡直接呼叫全域。
   列用 h("tr",{onclick})，不留 inline onclick。 */
(function () {
  "use strict";

  const { h } = FE;
  const { fmtNum, unitCh, unitOfBook, statusBadgeNode } = nsShared;

  function chapterRow(c, wu, selected, onToggle) {
    const chk = h("input", {
      type: "checkbox",
      checked: selected.has(c.no),
      onchange: (e) => onToggle(c.no, e.target.checked),
    });
    return h("tr", {
      class: "click",
      onclick: () => FE.go(FE.hash("b", S.book, "ch", c.no)),
    },
      h("td", {
        style: "width:34px;text-align:center",
        onclick: (e) => e.stopPropagation(),
      }, chk),
      h("td", {}, `第${c.no}章`),
      h("td", {}, c.title),
      h("td", { class: "muted" }, c.func),
      h("td", {}, c.card_file
        ? statusBadgeNode(c.card_status || "草稿")
        : h("span", { class: "badge b-bad" }, "無")),
      h("td", { class: "num" }, c.text_file ? fmtNum(c.chars) : h("span", { class: "muted" }, "—")),
      h("td", {}, c.candidate_file
        ? h("span", { class: "badge b-accent" }, `待審 ${fmtNum(c.candidate_chars)} ${unitCh(wu)}`)
        : null));
  }

  async function render(ctx) {
    const chs = await FE.api(B("/chapters"), { signal: ctx.signal });
    const wu = unitOfBook();
    const nextNo = chs.length ? Math.max(...chs.map((c) => c.no)) + 1 : 1;
    const byNo = Object.fromEntries(chs.map((c) => [c.no, c]));
    const selected = new Set();
    let busy = false;
    let stopped = false;
    let curJobId = null;

    const statusHost = h("div", { id: "ch-batch-status" });
    const countLabel = h("span", { class: "small muted" }, "已選 0 章");
    const masterChk = h("input", { type: "checkbox", title: "全選／取消全選" });

    const btnAccept = h("button", { class: "ok sm", type: "button", disabled: true }, "採用");
    const btnReject = h("button", { class: "sm", type: "button", disabled: true }, "退回重寫");
    const btnDeslop = h("button", { class: "sm", type: "button", disabled: true }, "去 AI 味");
    const btnDiscard = h("button", { class: "sm danger", type: "button", disabled: true }, "捨棄");
    const btnPickCand = h("button", { class: "sm", type: "button" }, "全選候選稿");
    const btnClear = h("button", { class: "sm", type: "button", disabled: true }, "清除");
    const tbody = h("tbody", {});

    function selectedList() {
      return [...selected].sort((a, b) => a - b).map((no) => byNo[no]).filter(Boolean);
    }

    function syncBar() {
      const n = selected.size;
      const list = selectedList();
      const candCount = list.filter((c) => c.candidate_file).length;
      const readableCount = list.filter((c) => c.candidate_file || c.text_file).length;
      countLabel.textContent = n ? `已選 ${n} 章（候選稿 ${candCount}）` : "已選 0 章";
      masterChk.checked = chs.length > 0 && n === chs.length;
      masterChk.indeterminate = n > 0 && n < chs.length;
      btnAccept.disabled = busy || candCount === 0;
      btnReject.disabled = busy || candCount === 0;
      btnDeslop.disabled = busy || readableCount === 0;
      btnDiscard.disabled = busy || candCount === 0;
      btnClear.disabled = busy || n === 0;
      btnPickCand.disabled = busy || !chs.some((c) => c.candidate_file);
    }

    function drawRows() {
      tbody.replaceChildren(...chs.map((c) => chapterRow(c, wu, selected, (no, checked) => {
        if (checked) selected.add(no);
        else selected.delete(no);
        syncBar();
      })));
      syncBar();
    }

    masterChk.onchange = () => {
      if (masterChk.checked) chs.forEach((c) => selected.add(c.no));
      else selected.clear();
      drawRows();
    };
    btnPickCand.onclick = () => {
      selected.clear();
      chs.forEach((c) => { if (c.candidate_file) selected.add(c.no); });
      drawRows();
    };
    btnClear.onclick = () => {
      selected.clear();
      drawRows();
    };

    function showProgress(idx, total, label) {
      statusHost.replaceChildren(h("div", { class: "alert info", style: "margin:8px 0" },
        h("span", { class: "k" }, `${idx}/${total}`),
        h("span", { class: "t" }, label),
        h("button", {
          class: "sm danger",
          type: "button",
          onclick: async () => {
            stopped = true;
            if (curJobId) {
              try { await FE.api("/api/jobs/" + enc(curJobId) + "/cancel", { method: "POST" }); } catch (e) { /* ignore */ }
            }
          },
        }, "停止")));
    }

    async function runBatch(targets, label, fn) {
      busy = true;
      stopped = false;
      curJobId = null;
      syncBar();
      let ok = 0, bad = 0;
      try {
        for (let i = 0; i < targets.length; i++) {
          if (stopped) break;
          const c = targets[i];
          showProgress(i + 1, targets.length, `${label}：第${c.no}章 ${c.title || ""}…`);
          try {
            const st = await fn(c);
            if (st === "cancelled") { stopped = true; break; }
            if (st === "ok") ok++;
            else bad++;
          } catch (e) {
            bad++;
          }
          curJobId = null;
        }
      } finally {
        busy = false;
        curJobId = null;
        statusHost.replaceChildren();
        syncBar();
      }
      const msg = stopped
        ? `已停止批次${label}（完成 ${ok} 章${bad ? `、失敗 ${bad} 章` : ""}）`
        : `批次${label}完成：成功 ${ok} 章${bad ? `、失敗 ${bad} 章` : ""}`;
      FE.toast(msg, bad ? "err" : undefined);
      FE.route();
    }

    btnAccept.onclick = async () => {
      const targets = selectedList().filter((c) => c.candidate_file);
      if (!targets.length) return FE.toast("勾選的章節中沒有待審候選稿", "err");
      const nos = targets.map((c) => `第${c.no}章`).join("、");
      const prov = stepProv("accept");
      if (!(await FE.confirm(`確定批次採用 ${targets.length} 章（${nos}）？候選稿會依序移入正文並回寫追蹤資料。`))) return;
      await runBatch(targets, "採用", async (c) => {
        const r = await FE.api(B("/candidate/" + c.no + "/accept?provider=" + enc(prov)), { method: "POST" });
        if (r && r.job) {
          curJobId = r.job.id;
          Panel.attach(r.job);
          const j = await waitJob(r.job.id);
          if (j.status === "cancelled") return "cancelled";
          return j.status === "done" ? "ok" : "err";
        }
        return "ok";
      });
    };

    btnReject.onclick = () => {
      const targets = selectedList().filter((c) => c.candidate_file);
      if (!targets.length) return FE.toast("勾選的章節中沒有待審候選稿", "err");
      const nos = targets.map((c) => `第${c.no}章`).join("、");
      const noteArea = h("textarea", { rows: "5", placeholder: "輸入統一的退回改寫意見（將依序套用到勾選的每一章候選稿）" });
      const provSel = h("select", {});
      provSel.replaceChildren(...provOptions(stepProv("write") || Panel.prov()));
      FE.modal({
        title: `批次退回重寫（${targets.length} 章）`,
        body: [
          h("p", { class: "small muted" }, `對象：${nos}`),
          h("label", { class: "f" }, h("span", {}, "執行者"), provSel),
          h("label", { class: "f" }, h("span", {}, "要怎麼改？寫得越具體越好"), noteArea),
        ],
        foot: (done) => [
          h("button", { class: "btn", type: "button", onclick: () => done(false) }, "取消"),
          h("button", {
            class: "btn btn-primary", type: "button",
            onclick: async () => {
              const note = noteArea.value;
              const provider = provSel.value;
              done(true);
              await runBatch(targets, "退回重寫", async (c) => {
                const r = await FE.api(B("/candidate/" + c.no + "/reject"), {
                  method: "POST", body: { note, provider },
                });
                if (r && r.job) {
                  curJobId = r.job.id;
                  Panel.attach(r.job);
                  const j = await waitJob(r.job.id);
                  if (j.status === "cancelled") return "cancelled";
                  return j.status === "done" ? "ok" : "err";
                }
                return "ok";
              });
            },
          }, "開始批次退回重寫"),
        ],
      });
    };

    btnDeslop.onclick = () => {
      const targets = selectedList().filter((c) => c.candidate_file || c.text_file);
      if (!targets.length) return FE.toast("勾選的章節中沒有正文或候選稿", "err");
      const nos = targets.map((c) => `第${c.no}章${c.candidate_file ? "（候選）" : "（正文）"}`).join("、");
      const provSel = h("select", {});
      provSel.replaceChildren(...provOptions(stepProv("deslop") || Panel.prov()));
      FE.modal({
        title: `批次去 AI 味（${targets.length} 章）`,
        body: [
          h("p", { class: "small muted" }, `將依序對勾選章節產生去 AI 味修訂對照（有候選稿優先對候選稿，否則對正文）：${nos}`),
          h("label", { class: "f" }, h("span", {}, "執行者"), provSel),
        ],
        foot: (done) => [
          h("button", { class: "btn", type: "button", onclick: () => done(false) }, "取消"),
          h("button", {
            class: "btn btn-primary", type: "button",
            onclick: async () => {
              const provider = provSel.value;
              done(true);
              await runBatch(targets, "去 AI 味", async (c) => {
                const job = await FE.api(B("/jobs"), {
                  method: "POST",
                  body: { action: "deslop", params: { chapter: c.no, candidate: Boolean(c.candidate_file) }, provider },
                });
                curJobId = job.id;
                Panel.attach(job);
                const j = await waitJob(job.id);
                if (j.status === "cancelled") return "cancelled";
                return j.status === "done" ? "ok" : "err";
              });
            },
          }, "開始批次去 AI 味"),
        ],
      });
    };

    btnDiscard.onclick = async () => {
      const targets = selectedList().filter((c) => c.candidate_file);
      if (!targets.length) return FE.toast("勾選的章節中沒有待審候選稿", "err");
      const nos = targets.map((c) => `第${c.no}章`).join("、");
      if (!(await FE.confirm(`確定捨棄 ${targets.length} 章的候選稿（${nos}）？（會移到 .studio/backup，不會永久刪除）`))) return;
      await runBatch(targets, "捨棄", async (c) => {
        await FE.api(B("/candidate/" + c.no + "/discard"), { method: "POST" });
        return "ok";
      });
    };

    drawRows();
    // 整章自動流程的進度條由 app.js 的 renderPipe 畫進 .pipe-box（換頁後不要再畫到新頁上）。
    setTimeout(() => { if (ctx.active()) renderPipe(); }, 0);

    ctx.view(
      h("div", { class: "page-head" },
        h("div", {},
          h("h1", {}, "章節"),
          h("div", { class: "sub" }, `共 ${chs.length} 章　·　點一列開啟`)),
        h("div", { class: "row" },
          chs.some((c) => c.text_file || c.candidate_file)
            ? h("button", { onclick: () => window.nsBookReader && window.nsBookReader.open({ chs }) }, "📖 書籍閱讀")
            : null,
          h("button", { onclick: () => Panel.openForm("chapter_cards", { from: nextNo, to: nextNo + 9 }) }, "排接下來 10 章"),
          h("button", { onclick: () => pipeModal() }, "⚡ 整章自動"),
          h("button", { onclick: () => turboModal() }, "🚀 超速文本"),
          h("button", { class: "primary", onclick: () => Panel.openForm("write", { from: nextNo, to: nextNo }) }, `寫第${nextNo}章`))),
      h("div", { class: "pipe-box" }),
      h("div", { class: "card" },
        chs.length
          ? [
            h("div", { class: "row", style: "margin-bottom:10px;flex-wrap:wrap;gap:6px;align-items:center" },
              countLabel,
              btnPickCand,
              btnClear,
              h("span", { class: "grow" }),
              btnAccept,
              btnReject,
              btnDeslop,
              btnDiscard),
            statusHost,
            h("div", { class: "table-wrap" },
              h("table", {},
                h("thead", {}, h("tr", {},
                  h("th", { style: "width:34px;text-align:center" }, masterChk),
                  h("th", { "data-i18n-skip": "" }, nsShared.tx("章", "章（表頭）")),   // 單獨的「章」是範圍表單的片段（日文譯「章まで」）
                  h("th", {}, "章名"),
                  h("th", {}, "功能"),
                  h("th", {}, "章綱"),
                  h("th", { style: "text-align:right" }, wu === "words" ? "正文詞數" : "正文字數"),
                  h("th", {}, "候選稿"))),
                tbody)),
          ]
          : h("div", { class: "empty" },
            h("div", { class: "big" }, "☰"),
            "還沒有任何章綱或正文。",
            h("br"),
            h("button", { class: "primary", style: "margin-top:10px", onclick: () => Panel.openForm("chapter_cards", { from: 1, to: 10 }) }, "排第一批章綱"))));
  }

  nsPage("b/:book/chapters", "chapters", { book: true }, render);
})();
