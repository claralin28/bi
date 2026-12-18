# 活動雷達 Event Radar

每天自動掃描網路上的展覽、巡迴展、快閃店、動漫展、主題咖啡廳等 **IP 相關活動**。發現新活動，或已通知的活動資訊有更新時，就寄 email 提醒，讓我們在活動「一官宣」時就能去提案合作或寄賣，不要等到開展前才知道。

> 起因：高雄皮克斯展在開展前兩天才發現，已經來不及提案。

---

## 目錄
1. [運作方式](#運作方式)
2. [第一次設定（約 20 分鐘）](#第一次設定約-20-分鐘)
3. [日常調整](#日常調整)
4. [評分規則](#評分規則)
5. [安全機制：只會寄給公司內部](#安全機制只會寄給公司內部)
6. [成本](#成本)
7. [資料來源與已知限制](#資料來源與已知限制)
8. [複製到其他地區（例如香港）](#複製到其他地區例如香港)
9. [本機開發與測試](#本機開發與測試)
10. [常見問題](#常見問題)

---

## 運作方式

```
每天 08:13（台灣時間）GitHub Actions 自動執行
        │
        ▼
① 掃描來源：新聞 RSS、文化部展覽開放資料、KKTIX、巴哈姆特 GNN
        │   （每個網站先檢查 robots.txt，不允許就跳過）
        ▼
② 第一層過濾（免費）：標題或內文要命中 IP 清單的別名
        │   （或命中主辦單位觀察名單＋活動用詞）
        ▼
③ 第二層判斷（Claude AI）：是不是台灣的實體活動？哪個 IP？日期、地點、主辦、
        │   票務、有沒有商品區？跟已知活動是不是同一個？
        ▼
④ 跨來源去重、偵測資訊變更（延期、換場地、開賣資訊）
        ▼
⑤ 評分（0–100）
        ▼
⑥ 有新活動或有更新 → 寄一封信（依分數排序）；沒有就不寄
```

- **每天最多一封信**，同一天的所有新活動和更新合併在一起
- 只要和 IP 清單相關的活動**一律寄出**，分數只影響排序
- 每筆活動附上：活動名稱、IP、日期、地點、主辦、票務、商品區、分數、**首次發現日期**、來源連結
- 資料存在 `data/tw.sqlite`，每次執行後自動 commit 回 repo，系統靠它記住哪些活動已經通知過

---

## 第一次設定（約 20 分鐘）

### 步驟 1：準備 Gmail 應用程式密碼

用來從**你自己的公司信箱**寄信給自己。

1. 公司 Google 帳號需要開啟「兩步驟驗證」
2. 前往 Google 帳戶 →「安全性」→「應用程式密碼」
3. 建立一組新密碼（名稱可填「活動雷達」），會得到 16 碼密碼

> ⚠️ 如果找不到「應用程式密碼」選項，通常是公司 Google Workspace 管理員關閉了這個功能，需要請 IT 協助開啟。

### 步驟 2：準備 Anthropic API Key

AI 判斷使用 Claude。到 Anthropic Console 建立一把 API key，建議設定每月用量上限（見[成本](#成本)）。

### 步驟 3：設定 GitHub Secrets

進入 repo →「Settings」→「Secrets and variables」→「Actions」→「New repository secret」，新增以下 4 個：

| Secret 名稱 | 內容 | 範例 |
|---|---|---|
| `ANTHROPIC_API_KEY` | 步驟 2 的 API key | `sk-ant-...` |
| `GMAIL_USER` | 寄件的公司信箱 | `you@sakasaka.com` |
| `GMAIL_APP_PASSWORD` | 步驟 1 的 16 碼密碼 | `abcd efgh ijkl mnop` |
| `RADAR_RECIPIENTS` | 收件人（多位用逗號分隔，最多 3 位） | `you@sakasaka.com` |

收件人刻意**不寫在設定檔裡**，避免信箱被 commit 進 repo。

### 步驟 4：依序跑三次，確認一切正常

進入 repo →「Actions」→「活動雷達 TW」→「Run workflow」，選擇執行模式：

1. **`check-sources`**：檢查每個資料來源能不能抓。結果會顯示 ✅（成功並列出幾筆標題）、⛔（robots.txt 不允許）或 ❌（失敗）。
   - 有 ⛔ 或 ❌ 的來源，到 `regions/tw.yaml` 把它的 `enabled` 改成 `false`，或修正網址
2. **`dry-run`**：試跑整條流程，但**不寄信**。跑完後在該次執行頁面底部的「Artifacts」下載 `email-preview-tw`，打開 HTML 就能看到信件長相
3. **`run`**：正式執行，會寄信。之後每天會自動執行

> 💡 第一次正式執行會把「目前已公開、尚未結束」的相關活動全部當成新活動寄出，信會比較長，之後就只會寄新的。

> ⚠️ GitHub 的排程只會在 repo 的**預設分支**上執行。

---

## 日常調整

所有調整都只要改 YAML 檔，不用動程式。

### IP 清單：`ip_list.yaml`

```yaml
- name: Marvel
  tier: core          # core＝核心 IP（評分最高）；related＝相關 IP
  aliases: [Marvel, 漫威, 復仇者聯盟, Avengers, 鋼鐵人]
```

- **別名越完整，越不會漏**：中英文、作品名、主要角色名都可以加
- **避免太短或太通用的別名**（例如「星」「龍」），會造成大量誤判，也會增加 AI 費用
- ⚠️ 目前 `CardFun` 只有英文名，**請補上中文名稱與產品線名稱**

### 地區設定：`regions/tw.yaml`

| 設定 | 用途 |
|---|---|
| `event_terms` | 活動用詞，例如「特展」「快閃」「期間限定」 |
| `organizers_watchlist` | 主辦單位觀察名單，新聞也會搜這些名字，常常比搜 IP 更早抓到官宣。**建議請業務同事補充** |
| `major_venues` | 主要展館；地點命中會在「規模」加分 |
| `sources` | 資料來源，可個別用 `enabled: false` 停用 |
| `llm.max_items_per_run` | 每次最多送幾筆給 AI（成本上限），超過的留到下次 |
| `email.allowed_domains` | 允許的收件網域 |

---

## 評分規則

總分 0–100，**分數只影響排序，不會讓活動被濾掉**。

| 面向 | 滿分 | 規則 |
|---|---|---|
| IP 吻合度 | 35 | 核心 IP 35／相關 IP 22／清單外 IP 10 |
| 提案時機 | 30 | 距開展 ≥60 天 **🥇 黃金提案期** 30／30–59 天 20／14–29 天 10／0–13 天 5／已開展 2／日期未知 12 |
| 規模 | 20 | 展期長短（最多 8）＋主要展館（6）＋售票（3）＋AI 判斷規模（最多 3） |
| 商品區／周邊店 | 15 | 有 15／未確認 7／沒有 0 |

規則在 `radar/scoring.py`，要調權重改那裡即可。

### 資訊更新通知
已經通知過的活動，若**開展日、結束日、地點、主辦、票務**有變動（例如延期、公布開賣日），會在下一封信的「資訊更新」區塊標出「舊值 → 新值」。為了避免新聞改寫造成誤報，**修改既有資訊**只接受結構化來源（例如文化部開放資料）或 AI 判斷為高可信度的資料。

---

## 安全機制：只會寄給公司內部

寫在程式裡的硬性限制（`radar/notify.py`），不靠設定檔自律：

- 收件人**只**從 GitHub Secret `RADAR_RECIPIENTS` 讀取，不會從任何網頁或資料來源抓信箱
- 每個收件人**和寄件人**都必須屬於 `allowed_domains`（預設 `sakasaka.com`），任一不符就**整封不寄**並報錯
- 收件人最多 3 位
- 只用收件人（To），不支援副本或密件副本
- 相關測試：`tests/test_units.py` 的 `test_recipient_guard`、`test_send_refuses_external`

---

## 成本

| 項目 | 費用 |
|---|---|
| GitHub Actions | 每天約 2–3 分鐘，在免費額度內 |
| Gmail | 免費 |
| Claude AI（Claude Opus 5.5，effort=low） | 見下方估算 |

**AI 費用估算（推估）**：每筆約 500 input＋250 output tokens（含系統提示分攤），價格 US$4／US$20 per MTok。

- 一般每日：約 10–30 筆送 AI → **約 US$3–7／月**
- 上限：每天 80 筆（`max_items_per_run`）→ 最多約 US$17／月
- 第一次執行會比較多（要判斷所有現有活動）

省錢的方法（依效果排序）：
1. 拿掉太通用的別名（減少送 AI 的筆數）
2. 調降 `max_items_per_run`
3. 把 `llm.model` 改成 `claude-sonnet-5-5`（約 Opus 的一半價格）

建議在 Anthropic Console 設定每月用量上限。

---

## 資料來源與已知限制

| 來源 | 方式 | 狀態 |
|---|---|---|
| 新聞（Google News RSS） | 每個 IP、每個觀察主辦單位各一條搜尋，搜最近 7 天 | 待第一次實跑驗證。若被 robots.txt 擋，可把 `provider` 改成 `bing` |
| 文化部藝文活動開放資料（展覽） | 官方 API，政府資料開放授權 | 待第一次實跑驗證 |
| KKTIX | Atom feed | ⚠️ feed 網址待驗證，失效就停用或換網址 |
| 巴哈姆特 GNN | 讀取新聞列表頁上的文章標題（不進入每篇文章） | ⚠️ 官方 RSS 網址未確認，暫用列表頁 |

**不做的來源**：Klook、ibon、年代、寬宏。理由是有反爬機制、網站條款限制自動存取的風險高，而且資訊通常在開賣後才上架，比官宣晚。Facebook／Instagram 粉專禁止爬取，只能等新聞轉載。

**之後可擴充**（第二階段）：華山、松菸、駁二、高雄展覽館的「最新消息」頁（可直接用 `link_list` 類型設定，不用寫程式）、Accupass。

**其他限制**
- 新聞文章不一定寫出完整日期與地點，AI 會留空，不會猜。欄位顯示「未公布」是正常的
- 被延後判斷的資料（超過 `max_items_per_run`）要等下次來源再次出現時才會補判斷；新聞搜尋最近 7 天，通常會再出現

---

## 複製到其他地區（例如香港）

程式碼各地區共用，差異都在設定檔：

1. 複製 `regions/tw.yaml` 為 `regions/hk.yaml`，修改：
   - `region: hk`、`display_name: 香港`、`timezone: Asia/Hong_Kong`、`language: zh-HK`
   - 新聞來源的 `hl: zh-HK`、`gl: HK`、`ceid: "HK:zh-Hant"`
   - `event_terms`、`organizers_watchlist`、`major_venues` 換成香港的
   - 把只適用台灣的來源（`culture_tw`、`kktix`、`gnn`）停用或換成香港來源
   - `email.subject_prefix: "[活動雷達 HK]"`
2. 如果香港的 IP 清單不同，複製 `ip_list.yaml` 為 `ip_list_hk.yaml`，並在 `hk.yaml` 設定 `ip_list: ip_list_hk.yaml`
3. 複製 `.github/workflows/event-radar-tw.yml` 為 `event-radar-hk.yml`，把裡面的 `tw`／`TW` 改成 `hk`／`HK`
4. 香港的收件人：可另設 Secret（例如 `RADAR_RECIPIENTS_HK`），並在 hk 的 workflow 把 `RADAR_RECIPIENTS` 指向它
5. 依「第一次設定」步驟 4 跑一遍 `check-sources` → `dry-run` → `run`

> 香港可能用到的官方來源：康文署文化節目開放資料（data.gov.hk，XML，每日更新）。需要另外寫一個 adapter（`radar/sources/`）。

---

## 本機開發與測試

```bash
cd event-radar
pip install -r requirements.txt
python -m pytest -q                              # 單元測試＋端到端測試（不連網、不呼叫 AI）

python -m radar check-sources --region tw        # 檢查來源（需要網路）
python -m radar run --region tw --dry-run        # 試跑，信件預覽存到 out/
```

本機試跑需要設定環境變數 `ANTHROPIC_API_KEY`；正式寄信另需 `GMAIL_USER`、`GMAIL_APP_PASSWORD`、`RADAR_RECIPIENTS`。

### 程式結構

```
event-radar/
├── regions/tw.yaml        # 地區設定（來源、關鍵字、語言、時區、寄信規則）
├── ip_list.yaml           # IP 清單
├── radar/
│   ├── sources/           # 每種來源一個 adapter
│   ├── matching.py        # 第一層：關鍵字過濾
│   ├── classify.py        # 第二層：Claude 判斷與欄位擷取
│   ├── dedupe.py          # 跨來源去重
│   ├── scoring.py         # 評分
│   ├── notify.py          # 組信、收件人檢查、寄信
│   ├── store.py           # SQLite
│   └── pipeline.py        # 主流程
├── data/tw.sqlite         # 資料庫（自動 commit）
└── tests/
```

---

## 常見問題

**Q：今天沒收到信？**
沒有新活動也沒有更新時就不會寄信，這是正常的。可以到 Actions 查看當天的執行紀錄，「掃描並寄信」步驟最後會列出每個來源的狀態和抓到的筆數。所有來源都失敗時，workflow 會顯示失敗，GitHub 會寄通知給你。

**Q：漏掉某個活動？**
最常見的原因是 IP 別名不夠完整。到 `ip_list.yaml` 補上作品名、角色名或中文譯名。

**Q：收到不相關的活動？**
通常是別名太通用。也可以查資料庫 `raw_items` 表的 `llm_result` 欄位，看 AI 的判斷理由。

**Q：想重新通知某個活動？**
用 SQLite 工具把 `events` 表該活動的 `notified_at` 清空，下次執行就會再寄一次。
