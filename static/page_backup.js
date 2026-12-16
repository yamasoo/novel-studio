/* 備份與還原（Block 1）：.studio/backup 的清單、與現檔的 diff、還原（還原前先再備份現檔）。
   - 清單：GET /backups → {items:[{name, tag, at, size, kind, src, guess, candidates, restorable}], folders}
   - 差異：GET /backups/detail?name= → {text, target, blocks}
   - 還原：POST /backups/restore {name, target}（target 省略＝用索引／唯一同名檔推定的目標） */
(function () {
  "use strict";
  const { h } = FE;
  const enc = encodeURIComponent;
  const { fmtTime } = nsShared;

  function fmtSize(n) {
    const v = Number(n) || 0;
    if (v >= 1024 * 1024) return (v / 1024 / 1024).toFixed(1) + " MB";
    if (v >= 1024) return Math.round(v / 1024) + " KB";
    return v + " B";
  }

  function atText(at, mtime) {
    const t = at ? at * 1000 : (mtime || 0) * 1000;
    return t ? fmtTime(t) : "—";
  }

  async function showDetail(item, signal) {
    try {
      const d = await FE.api(B("/backups/detail?name=" + enc(item.name)), { signal });
      FE.modal({
        title: `${FE.t("備份內容")}：${item.name}`,
        wide: true,
        body: [
          h("p", { class: "muted small" }, d.target
            ? `${FE.t("還原目標")}：${d.target}`
            : FE.t("這份備份目前對不到書內檔案；還原時要指定目標檔。")),
          d.kind === "md" || d.kind === "txt"
            ? h("div", { style: "max-height:60vh;overflow:auto" },
              NSRevision.diffView(d.blocks || [], FE.t("目前檔案"), FE.t("這份備份")))
            : h("pre", { style: "max-height:60vh;overflow:auto;white-space:pre-wrap" }, d.text || ""),
        ],
        foot: (done) => [h("button", { class: "btn", type: "button", onclick: () => done(true) }, FE.t("關閉"))],
      });
    } catch (e) { FE.fail(e); }
  }

  async function doRestore(item, target, signal) {
    const where = target || item.guess || item.src || "";
    const msg = where
      ? FE.t("還原「{0}」到 {1}？（還原前會先把目前的檔案再備份一次）", item.name, where)
      : FE.t("還原「{0}」？（還原前會先把目前的檔案再備份一次）", item.name);
    if (!(await FE.confirm(msg))) return;
    try {
      const r = await FE.api(B("/backups/restore"), { method: "POST", body: { name: item.name, target: target || "" }, signal });
      FE.toast(FE.t("已還原到 {0}（還原前的版本已備份）", r.target), "ok");
      await FE.route();
    } catch (e) { FE.fail(e); }
  }

  function askTarget(item, signal) {
    const input = h("input", { type: "text", placeholder: FE.t("書內相對路徑，例如 bible/story-core.md") });
    const go = h("button", { class: "btn btn-primary", type: "button" }, FE.t("還原"));
    const close = FE.modal({
      title: `${FE.t("指定還原目標")}：${item.name}`,
      body: [
        h("p", { class: "muted small" }, FE.t("這份舊備份沒有索引、也對不到唯一同名檔。請填書內的相對路徑（例如 bible/story-core.md）。")),
        item.candidates && item.candidates.length
          ? h("p", { class: "muted small" }, FE.t("檔名相符的候選") + "：" + item.candidates.join("、"))
          : null,
        h("label", { class: "f" }, h("span", {}, FE.t("目標路徑")), input),
      ],
      foot: () => [h("span", { class: "grow" }),
        h("button", { class: "btn", type: "button", onclick: () => close() }, FE.t("取消")), go],
    });
    go.onclick = () => {
      const target = (input.value || "").trim();
      if (!target) { FE.toast(FE.t("請先填目標路徑"), "err"); return; }
      close();
      doRestore(item, target, signal);
    };
  }

  function backupRow(item, signal) {
    const where = item.src || item.guess || (item.candidates && item.candidates.length ? item.candidates.join("、") : "");
    const btnRestore = item.restorable
      ? h("button", { class: "sm ok", onclick: () => doRestore(item, "", signal) }, FE.t("還原"))
      : h("button", { class: "sm", onclick: () => askTarget(item, signal) }, FE.t("還原到…"));
    return h("tr", {},
      h("td", { class: "small", style: "white-space:nowrap" }, atText(item.at, item.mtime)),
      h("td", {}, h("code", {}, item.name), h("div", { class: "muted small" },
        (item.tag ? `${FE.t("標籤")}：${item.tag}　` : "") + fmtSize(item.size))),
      h("td", { class: "small" }, where || h("span", { class: "muted" }, FE.t("對不到書內檔案"))),
      h("td", { style: "white-space:nowrap" },
        h("button", { class: "sm", onclick: () => showDetail(item, signal) }, FE.t("看差異")), " ", btnRestore));
  }

  async function render(ctx) {
    const signal = ctx.signal;
    const data = await FE.api(B("/backups"), { signal });
    const all = data.items || [];
    const folders = data.folders || [];
    let q = "";
    const listEl = h("div", {});
    const count = h("span", { class: "badge" }, String(all.length));
    const draw = () => {
      const rows = all.filter((x) => {
        if (!q) return true;
        return [x.name, x.tag, x.src, x.guess, (x.candidates || []).join(" ")].join(" ").toLowerCase().includes(q);
      });
      count.textContent = String(rows.length);
      listEl.replaceChildren(rows.length
        ? h("table", {},
          h("thead", {}, h("tr", {},
            h("th", {}, FE.t("時間")), h("th", {}, FE.t("備份檔")), h("th", {}, FE.t("原檔")), h("th", {}, ""))),
          h("tbody", {}, rows.map((x) => backupRow(x, signal))))
        : h("div", { class: "empty" }, all.length ? FE.t("沒有符合篩選的備份。") : FE.t("還沒有任何備份。")));
    };
    const filter = h("input", {
      type: "search", "data-i18n-skip": "",
      "aria-label": FE.t("篩選備份"),
      placeholder: FE.t("篩選：檔名、標籤或原檔路徑"),
      oninput: (e) => { q = (e.target.value || "").trim().toLowerCase(); draw(); },
    });
    ctx.view(
      h("div", { class: "page-head" },
        h("div", {}, h("h1", {}, FE.t("備份與還原")),
          h("div", { class: "sub" }, FE.t("每次覆蓋或刪除前的舊版都在 .studio/backup/。這裡可以看差異、還原（還原前會先把目前的檔案再備份一次）。")))),
      FE.section(FE.t("備份"), { color: "info", id: "ns-backup-list", badge: count },
        h("div", { class: "row", style: "margin-bottom:8px" }, filter),
        listEl,
        folders.length
          ? h("div", { class: "muted small", style: "margin-top:8px" },
            FE.t("另外有 {0} 個資料夾型備份（插圖、反推重置等），目前只列出檔案備份：", folders.length) + folders.join("、"))
          : null,
        h("div", { class: "muted small", style: "margin-top:8px" },
          FE.t("新備份會記下原始檔路徑（索引 .studio/backup/index.json）；舊備份沒有索引時，用檔名比對書內同名檔，對不到就由你指定目標。"))));
    draw();
  }

  nsPage("b/:book/backup", "backup", { book: true }, render);
})();
