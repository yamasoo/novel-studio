# 小說工作台（Novel Studio）開發者與 AI 協同規範

> 這份文件是為 Gemini 及 AI 程式碼助理編寫的專案指導規範（繁體中文版）。
> 在本專案中進行任何架構設計、程式碼修改、測試或維護前，請務必先詳細閱讀並嚴格遵守本規範。

---

## 一、 專案核心定位與設計哲學

**小說工作台（Novel Studio）** 是一個在**本機端（loopback：127.0.0.1／localhost／::1）執行**的長篇連載小說 AI 輔助寫作工作台，不提供 `0.0.0.0` 或區網 LAN 對外。

### 1. 人機分工原則
- **人類使用者**：掌握絕對決策權。決定故事走向、挑選草稿版本、核可設定與修訂；所有「要不要進正文」的動作皆需人工確認。
- **AI 執行端**：單次聚焦單一任務（單章撰寫、去 AI 味、逐段審查、大綱長設定、正文反推設定等）。讀取使用者磁碟上的真實檔案，不進行黑箱或未授權的操作。
- **工作台核心**：負責檔案結構管理、上下文組裝排程、雙向資料同步、多語系防護以及安全備份隔離。

### 2. 資料所有權與純文字標準
- 所有稿件與設定集均為本機純文字（Markdown + YAML frontmatter + JSON），儲存在使用者指定的書庫目錄下，不綁定任何雲端資料庫或外部服務。
- 換電腦只需複製整個書籍資料夾；可無縫配合 Git 或任何檔案同步工具。

---

## 二、 開發紅線與安全防護（最高優先級）

在執行任何操作時，以下紅線**絕對不可違反**：

1. **嚴禁刪除或清空使用者的書庫目錄與 `.studio/` 資料夾**：
   - 書籍目錄下的 `.studio/` 儲存著**備份（backup）、任務紀錄（jobs）、索引快取以及反推草稿進度**，是核心資產，**絕對不是暫存資料夾**！
   - 清理磁碟空間時僅能刪除純暫存快取，嚴禁整包刪除 `.studio/`。
2. **嚴格去識別化（隱私保護）**：
   - 嚴禁將本機絕對路徑（如 `C:\Users\<使用者名稱>\...`）、使用者本名、使用者未公開作品的書名、角色名寫入 Git Commit Message、PR 說明或任何公開技術文件。
3. **強制原子寫檔與自動備份**：
   - 所有實體檔案的寫入與覆寫必須透過 `project.write_atomic` 執行。
   - 任何涉及覆蓋或刪除現有檔案的操作（如反推採用、修訂套用、大綱同步），必須先調用 `tracking.backup()` 備份至 `.studio/backup/`（系統各組檔案保留最新 30 份）。
4. **正文與追蹤資料絕對隔離（候選稿機制）**：
   - AI 生成章節時，產出稿件必須存放於 `candidates/`（候選稿），**嚴禁直接寫入 `manuscript/`**。
   - 使用者在介面按下「採用」定稿前，`manuscript/` 正文一個字都不會改動，追蹤資料（狀態卡、角色狀態、伏筆等）也絕對不會被回寫。
5. **繁體中文與用語護欄**：
   - 繁中書籍在寫入檔案前，必須經過 `studio/textguard.py` 檢查，將簡體字轉為繁體、替換為台灣常見用語與全形標點。
   - 當模型產出出現大段簡體字（連續超過 20 字）時，**不得強行機械轉繁**，需提示使用者重新生成該步驟。
6. **本機網路邊界**：
   - 服務只綁 loopback（127.0.0.1／localhost／[::1]）；不支援 `0.0.0.0` 綁定或 LAN 對外。`allowed_hosts` 只允許本機 Host，不再作為對外開關。
   - 所有請求由 fekit 的 `LocalGuard` 驗 Host；變更端點另驗 `Sec-Fetch-Site`／`Origin`／`X-FE-Token`。
7. **Claude Code 權限與環境**：
   - 預設 `permission_mode: default`、`allowed_tools: ["Skill"]`；未授權 Bash 時啟動參數加 `--disallowedTools Bash`。舊設定中的 `acceptEdits`／Bash 授權會一次性收緊，API 要開放 Bash 必須明確帶 `allow_bash_explicit`。
   - 子程序環境變數只走白名單 `_claude_env()`（路徑、語系、代理、`CLAUDE_*` 與 Anthropic／Bedrock／Vertex ADC 相關變數）；憑證只支援本機 `~/.aws` 與 ADC，不把其他環境金鑰傳給子程序。
8. **備份與還原**：
   - 覆蓋既有檔案前一律先備份到 `.studio/backup/`（每組保留最新 30 份），並由 `.studio/backup/index.json` 記錄原檔。
   - 備份頁可看備份與現行檔案的逐段 diff 並還原；還原前會先把目前的目標檔再備份一次。

---

## 三、 書籍檔案結構標準（v3.0.0 規範）

從 v3.0.0 起，書籍結構全面改為**英文固定路徑**，內部固定欄位採用英文 ID，正文與顯示名稱則依書籍語言定義：

```text
<書籍資料夾>/
├── book.json                 # 書籍元資料（schema_version, title, lang, created）
├── bible/                    # 設定集
│   ├── characters/           # 角色設定檔（*.md）
│   ├── factions/             # 勢力設定檔（*.md）
│   ├── world/                # 世界觀主題設定（*.md）
│   ├── drafts/               # 設定草稿（草稿轉正式前暫存處）
│   ├── structure/            # 本書使用的章節結構節拍表
│   ├── story-core.md         # 故事核心
│   ├── style.md              # 文風檔（含本機文字指標）
│   ├── author-prefs.md       # 作者偏好與禁用詞
│   ├── glossary.md           # 名詞表（表格形式，機器快照管理）
│   └── continuation-contract.md # 續寫合約
├── outline/                  # 大綱與章綱
│   ├── book.md               # 全書大綱
│   ├── volumes/              # 卷綱（vol-01.md, vol-02.md...）
│   ├── chapters/             # 正式章綱（ch-0001.md, ch-0002.md...）
│   ├── chapters/_reverse/    # 舊版反推對照章綱（唯讀；現行反推也寫入正式章綱）
│   └── drafts/               # 卷綱更新草稿
├── manuscript/               # 正文定稿（ch-0001.md...，第一行 # 標題為章名）
├── candidates/               # 候選稿（ch-0001.md...）
├── tracking/                 # 追蹤資料（MD 表格與 JSON 雙向同步）
│   ├── state-card.md              # 全書當前狀態卡
│   ├── foreshadowing.md/.json     # 伏筆追蹤表
│   ├── timeline.md/.json          # 時間線
│   ├── reader-knowledge.md/.json  # 讀者認知帳本（懸念、誤認、已知）
│   ├── relations.md/.json         # 角色關係表（單向紀錄、歷史追蹤）
│   ├── characters/                # 逐章角色狀態卡
│   └── summaries/                 # 逐章情節摘要
└── .studio/                  # 工作台紀錄（backup/、setup-progress.json、revisions/、jobs 等，不進版本庫）
```

---

## 四、 整本書產出流程（三層地圖架構）

工作台將長篇小說創作拆解為三層地圖，總覽介面永遠提供單一且明確的「下一步（Primary Action）」：

### 1. 開書層（六步完成即可起寫）
1. **① 開書訪談**：建立書籍，產生專案合約公約；中斷續答會重用 `.studio/setup-answers.json` 的答案。
2. **② 故事核心**：`bible/story-core.md` 完成。
3. **③ 全書大綱**：`outline/book.md` 完成。
4. **④ 第一卷卷綱**：`outline/volumes/vol-01.md` 完成。
5. **⑤ 初始設定**：`bible/characters/` 正式檔 ≥ 3，且勢力或世界觀 ≥ 1（草稿轉正式後才算完成）。
6. **⑥ 前 10 章章綱**：`outline/chapters/` 建立至少 10 章（或已排滿第一卷範圍）。

> 完成判定（1A／2A）：故事核心、全書大綱、卷綱以程式寫入的明確 `status: approved`／`locked`（實質內容 ≥ 10 字）與 `.studio/setup-progress.json` 為主，進度單調不倒退；`status: draft` 不算完成。字數門檻（故事核心 120、全書大綱 500、卷綱 120）只留給沒有 status 的舊檔。初始設定以正式檔（非 draft、非空）計算。

### 2. 卷層循環（每一卷重複推展）
1. **排本卷章綱**：第一卷與無前卷時預設 10 章；續卷沿用上一卷實際章數；卷號用阿拉伯數字。批次排章綱預設略過既有章綱、只補缺；章綱狀態由程式強制 `draft` → 作者核可 `approved` → 正文寫入 `written`。
2. **寫作本卷**：
   - **手動五動作**：寫章節（候選）→ 去 AI 味 → 審查意見 → 逐段修訂 → 採用定稿。
   - **⚡ 整章自動流程**：依序自動跑完上述步驟，遇到嚴重度「必須修」或「文風偏離」時自動停步等待人工介入。
3. **卷末體檢**：寫滿該卷時，下一步自動切換為「卷末體檢」，偵測正文與卷綱的偏離度及未收伏筆。
4. **正文反推補設定**：卷末反推該卷內容。四組（設定／大綱／章綱／追蹤）預設 `merge`：既有檔只補缺、不覆蓋，無則新建正式檔（章綱也寫入正式 `outline/chapters/`），覆蓋前先備份。
5. **開啟下一卷**：產生下一卷卷綱，循環進入下一輪排綱與寫作。

### 3. 收尾層
- 全書完結後之最終反推定稿、EPUB 3 / TXT 排版匯出、封面與插畫生成（Forge Neo / ComfyUI）。

---

## 五、 程式碼架構與模組分工

- **後端主入口 (`app.py`)**：
   FastAPI 服務，提供 RESTful API，只綁／只接受本機 loopback（127.0.0.1／localhost／::1），透過 fekit 的 `LocalGuard` 驗 Host、變更端點驗 `Sec-Fetch-Site`／`Origin`／`X-FE-Token`；不提供 `0.0.0.0`／LAN 對外。
- **書籍管理與檔案存取 (`studio/project.py`, `studio/paths.py`)**：
  處理書籍目錄偵測、安全路徑校驗（`safe_path`）、原子寫入與章節掃描。
- **模型調度與任務執行 (`studio/runner.py`, `studio/providers.py`, `studio/actions.py`)**：
  管理背景任務工作緒（支援閒置 10 分鐘回收與 30 分鐘超時防卡死）；支援依階段（寫作/規劃/審查/結構化）切換推理思考強度。
- **動態上下文引擎 (`studio/context.py`)**：
  在 Token 限制內動態組合提示詞。名詞表、時間線、伏筆超過 3000 token 時，自動依本章出場角色與章綱情節進行檢索式過濾。
- **反推採用核心 (`studio/reverse.py`)**：
  負責反推草稿的比對與採用。四組（設定／大綱／章綱／追蹤）預設 `merge`：既有檔只補空白欄位、段落或列（表格逐列統合），不同內容收在檔尾請核對；目標不存在則新建正式檔，章綱也寫入正式 `outline/chapters/`。`replace` 先備份再取代（設定／大綱寫 `status: canon`、章綱寫 `written`），`keep` 不動。舊版 `outline/chapters/_reverse/` 僅作唯讀對照。
- **章綱與上游狀態 (`studio/cards.py`、`studio/upstream.py`)**：
  章綱狀態機 `draft → approved → written` 由程式強制（修訂套用後回到 `draft`）；不在任何正式卷綱範圍內的章綱是孤兒章綱，可移到備份。開書鏈五層（故事核心 → 全書大綱 → 卷綱 → 初始設定 → 章綱）以 `upstream_hash` 比對，上游變了只顯示橘色 stale 提示、不阻擋也不自動改檔；「維持現狀」會把目前雜湊記成新基準。
- **文件修訂、備份、草稿轉正式 (`studio/revision.py`、`studio/backups.py`、`studio/promote.py`)**：
  章綱／卷綱／故事核心／全書大綱／設定集文件（名詞表除外）可產生修訂草稿，逐段 diff 後套用（套用前備份、更新上游雜湊）。`.studio/backup/index.json` 供備份頁列清單、diff 與還原（還原前再備份）。草稿轉正式是程式搬移、不呼叫 AI：依 type 搬到正式資料夾並寫 `status: canon`，同名不覆蓋、列為衝突。
- **前端介面 (`static/`)**：
  - 基於 `vendor/fekit/` 模組體系，拆分於 `static/page_*.js`（如 `page_overview.js`, `page_chapter.js` 等）。
  - **嚴格規範**：全面採用 DOM 節點方式構建（`FE.h`, `FE.modal`, `FE.toast`），**嚴禁使用字串拼接 HTML 或直接調用 `innerHTML`**。
  - 介面字串以繁體中文作為 i18n 翻譯鍵值，透過 `FE.t()` 進行本地化顯示。

---

## 六、 常用開發、驗證與測試指令

每次修改程式碼或提示詞後，必須在本機或專案環境執行相應驗證指令：

```powershell
# 1. 執行單元測試（CI 必跑項目）
python -m unittest discover -s tests -p "test_*.py"

# 2. 多語言提示詞與變數稽核（必須完全通過）
python tools/check_i18n.py

# 3. 語系對齊與外掛結構檢查（必須 FAIL 0、WARN 0）
python tools/check_parity.py --strict

# 4. 提示詞語言防滲透檢查（確保英文、日文書不送出中文句子）
python tools/prompt_lang_audit.py

# 5. 書籍回歸測試（假 Provider 冒煙測試，約 1 分鐘，不耗費 Token）
python tools/book_eval.py

# 6. 書籍格式 v3 遷移乾跑檢查
python tools/migrate_v3.py <書籍路徑> --dry-run
```

---

## 七、 Git 分支與版本發布慣例

- **分支原則**：
  - `dev`：日常功能開發與整合分支，所有新改動先入此分支。
  - `main`：穩定正式發布分支。
- **發布流程與防衝突鐵律**：
  - 由 `dev` 以 **Squash Merge** 合併至 `main`。
  - **開工／推送前必查（防 Squash Merge 歷史分岔）**：在 `dev` 推送（`git push`）或開 PR 前，必須先執行 `git fetch origin main` 比對 `origin/main` 是否已因前次 Squash Merge 前進；若有分岔，先執行 `git rebase origin/main`（自動略過已合併的舊 commit）再推送，絕不把重複 commit 送進 PR 造成合併衝突。
  - **合併完成後立即三方對齊**：GitHub 按下 Squash Merge 後，必須立刻將本機 `main`、`dev` 與遠端 `origin/dev` 全部對齊至最新 `origin/main`：
    ```powershell
    git fetch origin main
    git checkout main && git reset --hard origin/main
    git checkout dev && git reset --hard origin/main
    git push --force-with-lease origin dev
    ```
  - 嚴格遵守去識別化，不讓任何本機敏感字樣出現在 Git 歷史中。
