# 小說工作台（Novel Studio）AI 協同規範

本專案為本機端（loopback）長篇小說 AI 寫作工作台（FastAPI + 純文字 Markdown/YAML/JSON）。修改前請嚴守以下規範。

## 一、開發紅線（不可違反）

1. **禁刪書庫與 `.studio/`**：`.studio/` 存放備份、任務紀錄、索引與進度，非暫存目錄，嚴禁整包刪除或清空。
2. **嚴格去識別化**：Commit、PR、公開文件嚴禁出現本機絕對路徑（如 `C:\Users\...`）、使用者本名、未公開書名或角色名。
3. **原子寫檔與自動備份**：寫檔一律用 `project.write_atomic`；覆蓋或刪除既有檔前必須呼叫 `tracking.backup()` 備份至 `.studio/backup/`（各組留最新 30 份，索引於 `index.json`；還原前亦先備份現檔）。
4. **候選稿隔離**：AI 生成章節一律寫入 `candidates/`，嚴禁直接改動 `manuscript/` 或回寫 `tracking/`；唯有使用者按下「採用」才定稿。
5. **繁中護欄**：繁中書寫檔前須過 `studio/textguard.py`（台用語與全形標點）；若模型連續產出 >20 簡體字，不得強行轉繁，須提示重生成。
6. **本機網路邊界**：服務只綁 loopback（`127.0.0.1`/`localhost`/`[::1]`），不支援 `0.0.0.0`/LAN；請求經 fekit `LocalGuard` 驗 Host，變更端點另驗 `Sec-Fetch-Site`/`Origin`/`X-FE-Token`。
7. **Claude Code 權限與環境**：預設 `permission_mode: default`、`allowed_tools: ["Skill"]`，未授權 Bash 加 `--disallowedTools Bash`（開放須帶 `allow_bash_explicit`）；子程序環境變數只走 `_claude_env()` 白名單。

## 二、架構與狀態約定

- **書籍目錄（v3 英文固定路徑）**：`book.json`、`bible/`（`characters/`、`factions/`、`world/`、`drafts/`、`story-core.md`、`style.md`、`glossary.md` 等）、`outline/`（`book.md`、`volumes/vol-XX.md`、`chapters/ch-XXXX.md`、`drafts/`）、`manuscript/`、`candidates/`、`tracking/`（MD/JSON 雙向同步）、`.studio/`。
- **狀態機與進度**：
  - 開書完成判定以程式寫入的 `status: approved`/`locked`（實質 ≥10 字）與 `.studio/setup-progress.json` 為準，單調不倒退（無 status 舊檔才看字數門檻）。
  - 章綱狀態由程式強制 `draft → approved → written`（修訂套用後回 `draft`）；上游變動以 `upstream_hash` 顯示 stale 提示、不自動改檔。
  - 正文反推四組（設定/大綱/章綱/追蹤）預設 `merge`（只補缺不覆蓋，無則建正式檔；章綱亦寫入正式 `outline/chapters/`）。
  - 草稿轉正式（`studio/promote.py`）為程式搬移、不呼叫 AI，同名不覆蓋列為衝突。
- **前端規範（`static/`）**：基於 `vendor/fekit/`，全面使用 `FE.h`、`FE.modal`、`FE.toast` 建 DOM，**嚴禁字串拼接 HTML 或 `innerHTML`**；介面文字以繁中作鍵並經 `FE.t()` 翻譯。

## 三、驗證指令

修改程式碼或提示詞後須執行（Windows 本機請用 `.venv\Scripts\python.exe`）：

```powershell
python -m pytest -q                           # 完整測試（CI 必跑）
python tools/check_i18n.py                    # 多語言提示詞與變數稽核
python tools/check_parity.py --strict         # 語系對齊與外掛檢查（須 FAIL 0、WARN 0）
python tools/prompt_lang_audit.py             # 提示詞語言防滲透（en/ja 不可漏中文）
python tools/book_eval.py                     # 假 Provider 書籍回歸冒煙測試
```

## 四、Git 分支與發布慣例

- 日常開發走 `dev`，以 **Squash Merge** 進 `main`。
- **推送／開 PR 前必查**：先 `git fetch origin main`，若 `origin/main` 已前進，先 `git rebase origin/main` 防歷史分岔衝突。
- **Squash Merge 後立即三方對齊**：
  ```powershell
  git fetch origin main
  git checkout main; git reset --hard origin/main
  git checkout dev; git reset --hard origin/main
  git push --force-with-lease origin dev
  ```
