# 小說工作台（Novel Studio）開發者與 AI 協同規範

> 這份文件是為 Gemini 及 AI 程式碼助理編寫的專案指導規範（繁體中文版）。
> 在本專案中進行任何架構設計、程式碼修改、測試或維護前，請務必先詳細閱讀並嚴格遵守本規範。

---

## 一、 專案核心定位與設計哲學

**小說工作台（Novel Studio）** 是一個在**本機端（Localhost）執行**的長篇連載小說 AI 輔助寫作工作台。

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

---

## 三、 書籍檔案結構標準（v3.0.0 規範）

從 v3.0.0 起，書籍結構全面改為**英文固定路徑**，內部固定欄位採用英文 ID，正文與顯示名稱則依書籍語言定義：

```text
<書籍資料夾>/
├── book.json                 # 書籍元資料（format_version: 3, title, lang, created_at）
├── bible/                    # 設定集
│   ├── characters/           # 角色設定檔（*.md）
│   ├── factions/             # 勢力設定檔（*.md）
│   ├── world/                # 世界觀主題設定（*.md）
│   ├── drafts/               # 設定草稿（草稿轉正式前暫存處）
│   ├── chapter-structure/    # 本書使用的章節結構節拍表
│   ├── story-core.md         # 故事核心
│   ├── style.md              # 文風檔（含本機文字指標）
│   ├── author-preferences.md # 作者偏好與禁用詞
│   ├── glossary.md           # 名詞表（表格形式，機器快照管理）
│   └── continuation-contract.md # 續寫合約
├── outline/                  # 大綱與章綱
│   ├── book-outline.md       # 全書大綱
│   ├── volumes/              # 卷綱（vol-01.md, vol-02.md...）
│   ├── chapters/             # 正式章綱（ch-0001.md, ch-0002.md...）
│   ├── chapters/_reverse/    # 正文反推產生的對照章綱（唯讀，不覆蓋正式章綱）
│   └── drafts/               # 卷綱更新草稿
├── manuscript/               # 正文定稿（ch-0001.md...，第一行 # 標題為章名）
├── candidates/               # 候選稿（ch-0001.md...）
├── tracking/                 # 追蹤資料（MD 表格與 JSON 雙向同步）
│   ├── status-card.md/.json       # 全書當前狀態卡
│   ├── threads.md/.json           # 伏筆追蹤表
│   ├── timeline.md/.json          # 時間線
│   ├── reader-knowledge.md/.json  # 讀者認知帳本（懸念、誤認、已知）
│   ├── relationships.md/.json     # 角色關係表（單向紀錄、歷史追蹤）
│   ├── character-states/          # 逐章角色狀態卡
│   └── chapter-summary/           # 逐章情節摘要
└── .studio/                  # 工作台紀錄（備份、任務紀錄、索引，不進版本庫）
```

---

## 四、 整本書產出流程（三層地圖架構）

工作台將長篇小說創作拆解為三層地圖，總覽介面永遠提供單一且明確的「下一步（Primary Action）」：

### 1. 開書層（六步完成即可起寫）
1. **① 開書訪談**：建立書籍，產生專案合約公約。
2. **② 故事核心**：`bible/story-core.md` 內文達標（≥ 120 字）。
3. **③ 全書大綱**：`outline/book-outline.md` 骨架成型（≥ 500 字）。
4. **④ 第一卷卷綱**：`outline/volumes/vol-01.md` 規劃完成（≥ 120 字）。
5. **⑤ 前 10 章章綱**：`outline/chapters/` 建立至少 10 章（或已排滿第一卷範圍）。
6. **⑥ 初始設定**：`bible/characters/` 正式檔 ≥ 3，且勢力或世界觀 ≥ 1（草稿轉正式後才算完成）。

### 2. 卷層循環（每一卷重複推展）
1. **排本卷章綱**：一次規劃 10–12 章。
2. **寫作本卷**：
   - **手動五動作**：寫章節（候選）→ 去 AI 味 → 審查意見 → 逐段修訂 → 採用定稿。
   - **⚡ 整章自動流程**：依序自動跑完上述步驟，遇到嚴重度「必須修」或「文風偏離」時自動停步等待人工介入。
3. **卷末體檢**：寫滿該卷時，下一步自動切換為「卷末體檢」，偵測正文與卷綱的偏離度及未收伏筆。
4. **正文反推補設定**：卷末反推該卷內容，更新角色最新狀態、新增名詞與追蹤表，避免設定脫節。
5. **開啟下一卷**：產生下一卷卷綱，循環進入下一輪排綱與寫作。

### 3. 收尾層
- 全書完結後之最終反推定稿、EPUB 3 / TXT 排版匯出、封面與插畫生成（Forge Neo / ComfyUI）。

---

## 五、 程式碼架構與模組分工

- **後端主入口 (`app.py`)**：
  FastAPI 服務，提供 RESTful API，透過 `LocalGuard` 與權杖限制僅允許 127.0.0.1 本機連線。
- **書籍管理與檔案存取 (`studio/project.py`, `studio/paths.py`)**：
  處理書籍目錄偵測、安全路徑校驗（`safe_path`）、原子寫入與章節掃描。
- **模型調度與任務執行 (`studio/runner.py`, `studio/providers.py`, `studio/actions.py`)**：
  管理背景任務工作緒（支援閒置 10 分鐘回收與 30 分鐘超時防卡死）；支援依階段（寫作/規劃/審查/結構化）切換推理思考強度。
- **動態上下文引擎 (`studio/context.py`)**：
  在 Token 限制內動態組合提示詞。名詞表、時間線、伏筆超過 3000 token 時，自動依本章出場角色與章綱情節進行檢索式過濾。
- **反推採用核心 (`studio/reverse.py`)**：
  負責反推草稿的比對與採用。章綱僅落入唯讀對照目錄；名詞表採用快照全覆蓋防護；大綱與設定支援逐段合併比對。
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
