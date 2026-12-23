# Migration Guide: Sidebar Layout (v1.x → v2.0)

本版推出全新的「左 1/3 說明 + 右 2/3 聊天」前端佈局，取代先前「左側靜態說明 + 右下角懸浮聊天泡泡」。如果你 fork 了本專案並做過客製化，請依本指引整合。

## 主要改動

- **佈局重寫**：`src/index.html` 根結構改為 `<main class="flex lg:flex-row">`，左側 `<aside id="info-pane">` 放說明、右側 `<section id="chat-pane">` 放聊天視窗。
- **移除懸浮泡泡**：刪除 `#chat-bubble`（泡泡按鈕）、`#size-toggle`（縮放）、`#close-popup`（關閉）三個 DOM 元素。
- **RWD**：桌面（≥1024px）並排；手機/平板（<1024px）垂直堆疊，說明區預設收合（`#info-toggle` 按鈕展開）。
- **說明文字 i18n 化**：`能做什麼` / `注意事項` 等文案從 `index.html` 硬寫改為讀 `src/js/lang.json` 的新 key。
- **新增檔案**：`src/js/info-toggle.js`（手機收合控制）。
- **主題切換按鈕**移入聊天標題列（原本固定在右上角）。

## 下游客製化影響表

| 客製化點 | 衝突風險 | 重新套用方式 |
|---------|---------|-------------|
| 顏色 / 主題（CSS、Tailwind） | 無 | 沿用既有 color class / `#764c88` |
| Logo / 圖片（`src/img/`） | 無 | 既有檔案路徑不變 |
| `server.js` 修改 | 無 | 完全未動 |
| `chatbot.js` 邏輯客製 | 極低 | 只新增 `if(el.length)` 守衛與 `data-i18n` 處理區塊，既有聊天/SSE/驗證邏輯未變 |
| `index.html` 結構 / 新增區塊 | **高** | 佈局根本性改變，需按新結構重新放置 |
| `index.html` 文案修改 | **高** | 改為讀 `lang.json`；請把客製文字改放到對應 i18n key |
| `lang.json` 客製翻譯 | 低 | 舊 key 未改，只新增 `aboutTitle`、`capabilitiesTitle`、`capabilities`、`noticesTitle`、`notices` |
| `tailwind.config.js` | 無 | 移除已停用的 `spacing.chat-sm` / `chat-md`（sidebar 改版後 `w-chat-*` 不再使用） |
| `src/css/chatbot.css`、`tos.css` | 無 | 未改動 |
| `src/css/index.css` | 低 | 只移除 `@media` container padding 規則、新增 `html, body { height: 100% }` |

## 新增的 i18n key

在 `src/js/lang.json` 的 `zh-TW` 和 `en` 兩個物件各新增：

```json
"aboutTitle": "關於 AS 萬事通",
"capabilitiesTitle": "能做什麼",
"capabilities": ["...", "..."],
"noticesTitle": "注意事項",
"notices": ["...", "..."]
```

`capabilities` 和 `notices` 為字串陣列，**允許包含 HTML 標籤**（如 `<strong>`、`<a>`），由 `chatbot.js` 以 `DOMPurify.sanitize` 淨化後渲染為 `<li>`。

## 建議的合併流程

```bash
# 1. 把自己的客製化 commit 到獨立 branch
git checkout -b my-customization

# 2. 拉新版
git fetch origin
git merge origin/main      # 或 rebase，依團隊習慣

# 3. 預期會有衝突的檔案
#    - src/index.html
#    - src/js/lang.json
#    - src/css/index.css（若你改過）

# 4. 解 index.html 衝突
#    優先採用新版結構（sidebar layout），
#    再把你的客製文案 / 新增區塊搬到對應位置：
#    - 客製文字 → 放進 lang.json 的對應 key
#    - 新增區塊 → 看屬於說明類（放 #info-content 內）
#      還是聊天類（放 #chat-pane 內）

# 5. 解 lang.json 衝突
#    新 key（aboutTitle 等）保留公版內容；你的客製 key 保留不動

# 6. 重新產生 tailwind-output.css
npm run watch
# 或
# （Tailwind v4 起改用 @tailwindcss/cli，且沒有 tailwind.config.js）
npx @tailwindcss/cli -i ./src/css/tailwind-input.css \
                     -o ./src/css/tailwind-output.css \
                     --minify

# 7. 測試：桌面、手機寬度（瀏覽器 DevTools 切 375px）、語系切換、聊天功能
```

## 新舊 HTML 結構對照

### 舊版（泡泡模式）
```html
<body>
    <button id="theme-toggle" class="fixed top-4 right-4 ...">...</button>
    <div class="container mx-auto p-4">
        <!-- 左側說明：title.svg、welcome.svg、能做什麼、注意事項 -->
    </div>
    <div id="chat-widget-container" class="fixed bottom-20 right-8">
        <div id="chat-bubble">...</div>
        <div id="chat-popup" class="absolute ... w-chat-md ...">
            <div id="chat-header">
                <button id="size-toggle">...</button>
                <button id="lang-toggle">...</button>
                <button id="close-popup">...</button>
            </div>
            <div id="chat-messages">...</div>
            <div id="chat-input-container">...</div>
        </div>
    </div>
</body>
```

### 新版（Sidebar 模式）
```html
<body class="bg-base-100">
    <main class="flex flex-col lg:flex-row min-h-screen lg:h-screen">
        <aside id="info-pane" class="w-full lg:w-1/3 ...">
            <button id="info-toggle" class="lg:hidden ...">...</button>
            <div id="info-content" class="hidden lg:block ...">
                <!-- 標題、data-i18n* 容器 -->
            </div>
        </aside>
        <section id="chat-pane" class="flex-1 lg:w-2/3 ...">
            <div id="chat-popup" class="flex-1 ...">
                <div id="chat-header">
                    <button id="lang-toggle">...</button>
                    <button id="theme-toggle">...</button>
                </div>
                <div id="chat-messages">...</div>
                <div id="chat-input-container">...</div>
            </div>
        </section>
    </main>
</body>
```

## 驗證清單

合併後請至少驗證下列項目：

- [ ] 桌面版（≥1024px）：左右兩欄並排，比例約 1:2
- [ ] 手機版（<1024px）：上下堆疊，說明區預設收合，點擊可展開/收合
- [ ] 語系切換（中/英）：說明標題、清單、聊天 UI 字串同步切換
- [ ] 深色/淺色主題切換：顏色對比正常
- [ ] 聊天功能：預設問題、手動輸入、SSE 串流、錯誤訊息
- [ ] 連結 target="_blank"：資料庫頁面、TOS 連結

有問題請開 issue 或 PR 討論。
