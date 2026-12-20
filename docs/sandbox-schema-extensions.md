# 場景沙盒（Scene Sandbox）與主區 v3 欄位擴充對照紀錄

本文件記錄「場景沙盒」為了支援 **空間拓撲、資訊認知隔離、危機倒數時鐘、多角推演與分支重演** 所新增的欄位與檔案，供日後評估是否回併至 `novel-studio` 主區 v3 規範（`studio/fmkeys.py`、`studio/jsonkeys.py`、`studio/trackjson.py`、`studio/layout.py`）。

---

## 一、完全沿用主區 v3 的相容欄位（無須修改主區）

| 實體 / 檔案 | 沿用的主區鍵名 |
| :--- | :--- |
| `characters/*.md` | `type: character`、`name`、`aliases`、`role`、`tags`、`status`、`first_appearance`、`last_appearance` |
| `factions/*.md` | `type: faction`、`name`、`tags`、`status` |
| `map/locations/*.md` | `type: world`、`name`、`category`（預設 `geography-climate`）、`tags`、`status` |
| `tracking/relations.json` | `schema_version: 3`、`table: "relations"`、`columns`、`items`（`who`、`toward`、`attitude` 等） |
| `tracking/timeline.json` | `schema_version: 3`、`table: "timeline"`、`columns`、`items`（與主區 `tracking/timeline.md` 同源） |

---

## 二、場景沙盒新增、主區尚未定義的 KEY 清單

| 檔案 / 實體 | 新增 KEY | 型別 / 範例 | 用途說明 | 日後回併主區建議 |
| :--- | :--- | :--- | :--- | :--- |
| `world.json` | `genres` | `string[]`（`military` / `scifi` / `fantasy`） | 啟用可混搭題材模組與對應護欄 | 可考慮加入 `book.json` 作為選填欄位 |
| `world.json` | `calendar` | `string`（例：`宇宙曆`） | 自訂曆法名稱 | 可選填於 `book.json` |
| `world.json` | `current_time` | `string`（例：`796年3月`） | 當前沙盒推演時間點 | 與 `state-card.md` 連動 |
| `world.json` | `source_book_id` | `string` | 綁定的主區書籍 ID（橋接匯入／匯出用） | 僅沙盒需要 |
| `characters/*.md` | `faction_id` | `string` | 角色所屬勢力 ID | 建議納入主區 `fmkeys.py` |
| `characters/*.md` | `location_id` | `string` | 角色當前所在地理節點 ID | 建議納入主區角色狀態卡 |
| `characters/*.md` | `agenda` | `string` | 角色當下私心目標／短期意圖 | 建議納入主區角色卡或狀態卡 |
| `characters/*.md` | `bottom_line` | `string` | 角色絕不妥協的底線 | 可與既有 `body` 內段落互通 |
| `characters/*.md` | `voice_anchor` | `string` | 2～3 句典型台詞／語氣錨點 | 建議納入主區角色卡以穩住多角對話 |
| `characters/*.md` | `ext` | `object` | 題材擴充槽（軍階／艦隊職階／義體／職業階位／信仰） | 建議採統一 `ext` 擴充命名空間 |
| `factions/*.md` | `parent_faction` | `string` | 上層勢力 ID（支援子派系／艦隊） | 建議納入主區 `faction` frontmatter |
| `factions/*.md` | `leader_id` | `string` | 勢力首領角色 ID | 建議納入主區 `faction` frontmatter |
| `factions/*.md` | `controlled_locations` | `string[]` | 控制的地理節點 ID 清單 | 軍事／政治線推薦 |
| `factions/*.md` | `resources` | `string` | 資源／戰力／財力簡述 | 可選填 |
| `factions/*.md` | `ext` | `object` | 題材擴充槽（動員力／科技世代／魔導評級等） | 同 `characters` |
| `map/graph.json` | `nodes` | `object[]`（`id, name, pos, owner_faction, traits, description`） | 地理節點、視覺化座標與環境屬性 | 建議未來主區新增 `bible/map.json` |
| `map/graph.json` | `routes` | `object[]`（`from, to, travel_time, comm_delay, is_supply_line, conditions`） | 航道／官道／傳送陣、耗時、通訊延遲、補給線標記 | 同上 |
| `tracking/knowledge.json` | `items` | `object[]`（`id, truth, public_text, holders[{char_id, belief, known_at, source}]`） | 區分真相／公開／個人秘密與誤判（防全知 NPC 穿幫） | 可與主區 `reader-knowledge` 互補（主區管讀者，沙盒管角色） |
| `tracking/assets.json` | `items` | `object[]`（`id, name, kind, holder_id, location_id, strength, upkeep, ext`） | 兵符、艦隊、軍團、神器歸屬追蹤 | 可選填 |
| `tracking/clocks.json` | `items` | `object[]`（`id, title, progress, max, tick_rule, trigger, scope`） | 危機倒數時鐘（TRPG Clocks） | 建議未來主區卷層／自動流程可參考 |
| `tracking/schedules.json` | `items` | `object[]`（`id, when, actor_id, action, location_id, status`） | 未來預計發生的排程表 | 可與 `timeline` 互補（過去 vs. 預計） |
| `scenes/runs/<run_id>.json` | `parent_id`, `branch_point`, `scene_brief`, `prompt_config`, `turns`, `delta_draft` | `object` | 沙盒推演紀錄、分支來源、自訂 Prompt、狀態變更草案 | 僅沙盒需要 |

---

## 三、相容性承諾

- 主區匯入時：缺少的沙盒欄位一律補預設值，不改動主區任何檔案。
- 匯出回主區時：預設寫入主區 `outline/drafts/` 或 `candidates/`，且輸出內容保留主區相容的 Markdown 結構與 YAML frontmatter，**絕不直接修改 `manuscript/`**。
