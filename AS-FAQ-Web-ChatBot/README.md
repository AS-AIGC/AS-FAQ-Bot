# AS-FAQ-Web-ChatBot

---

## 介紹 / Introduction (AS-FAQ-Web-ChatBot)

**繁體中文**  

本項目 **AS-FAQ-Web-ChatBot** 是 **AS-FAQ-RAG** 的前端聊天介面，並包含呼叫後端 API 的功能。  
AS-FAQ-RAG 是一個基於 RAG（Retrieval-Augmented Generation）技術的 FAQ 系統。它結合了前端網頁和後端 API，提供了一個解決方案來自動回應常見問題。前端網頁 **AS-FAQ-Web-ChatBot** 提供了使用者友善的介面，而後端 API **AS-FAQ-RAG** 負責處理數據檢索和產生答案。

**English**  

This project (**AS-FAQ-Web-ChatBot**) is the front-end chat interface for **AS-FAQ-RAG** and includes the functionality to call the back-end API.  
AS-FAQ-RAG is an FAQ system based on RAG (Retrieval-Augmented Generation) technology. It combines a front-end web interface with a back-end API to provide automated responses to frequently asked questions. The front-end web interface, **AS-FAQ-Web-ChatBot**, offers a user-friendly interface, while the back-end API, **AS-FAQ-RAG**, handles data retrieval and answer generation.

---

## 安裝 / Installation

**繁體中文**  

以下提供兩種安裝方式：使用原始碼或使用 Docker Compose。

**English**  

Below are two methods of installation: using the source code or using Docker Compose.

---

### 使用原始碼安裝 / Installing with Source Code

#### 環境需求 / Prerequisites

- **node** v20+
- **npm** 10+

**繁體中文**  

1. 進入專案目錄
    ```bash
    cd AS-FAQ-Web-ChatBot
    ```

2. 安裝前端套件
    ```bash
    npm install
    ```

3. 執行 tailwindcss (即時編譯前端 CSS)
    ```bash
    npm run watch
    ```

4. 編輯 `.env.example` 文件，根據需要修改
    ```bash
    cp .env.example .env
    vim .env
    ```

5. 啟動 node server
    ```bash
    node server.js
    ```

6. 開啟瀏覽器，並輸入網址：http://localhost:3000

**English**  

1. Enter the project directory:
    ```bash
    cd AS-FAQ-Web-ChatBot
    ```

2. Install front-end dependencies:
    ```bash
    npm install
    ```

3. Run tailwindcss for real-time CSS compilation:
    ```bash
    npm run watch
    ```

4. Copy and edit `.env.example` as needed:
    ```bash
    cp .env.example .env
    vim .env
    ```

5. Start the Node server:
    ```bash
    node server.js
    ```

6. Open your browser at: http://localhost:3000

---

### Docker compose 安裝 / Docker Compose Installation

**繁體中文**  

1. 進入專案目錄
    ```bash
    cd AS-FAQ-Web-ChatBot
    ```

2. 編輯 `.env.example` 文件，根據需要修改
    ```bash
    cp .env.example .env
    vim .env
    ```

3. 建立 log 資料夾，並把權限給容器內的使用者（UID 1000）。使用 Docker Desktop（Windows / macOS）可略過
    ```bash
    mkdir -p logs && sudo chown 1000:1000 logs
    ```

4. 使用 Docker Compose 啟動服務
    ```bash
    docker compose up -d
    ```
    
    > **需要 Proxy？** 如在需要代理的環境中 build image，請加上 proxy override file：
    > ```bash
    > docker compose -f docker-compose.yml -f docker-compose.proxy.yml up -d --build
    > ```

5. 開啟瀏覽器，並輸入網址：http://localhost:3080

**English**  

1. Enter the project directory:
    ```bash
    cd AS-FAQ-Web-ChatBot
    ```

2. Copy and edit `.env.example` as needed:
    ```bash
    cp .env.example .env
    vim .env
    ```

3. Create the log folder and give it to the container user (UID 1000). Skip this on Docker Desktop (Windows / macOS):
    ```bash
    mkdir -p logs && sudo chown 1000:1000 logs
    ```

4. Start the service with Docker Compose:
    ```bash
    docker compose up -d
    ```
    
    > **Need a proxy?** If building images behind a proxy, use the proxy override file:
    > ```bash
    > docker compose -f docker-compose.yml -f docker-compose.proxy.yml up -d --build
    > ```

5. Open your browser at: http://localhost:3080

---

### Docker compose 同時安裝 Web 及 API / Installing Web & API Together with Docker Compose

**繁體中文**  

假設您的目錄架構如下：

```plain text
YOUR-DIR/
├── docker-compose.yml
├── AS-FAQ-RAG/
│   ├── Dockerfile
│   ├── .env
│   └── ...（其他檔案）
└── AS-FAQ-Web-ChatBot/
    ├── Dockerfile
    ├── .env
    └── ...（其他檔案）
```

1. 在第一層目錄建立 `docker-compose.yml`
    
    ```yaml
    services:
        api:
            build: ./AS-FAQ-RAG
            ports:
            - "4000:8000"
            environment:
            - TZ=Asia/Taipei
            env_file:
            - ./AS-FAQ-RAG/.env
            volumes:
            - ./AS-FAQ-RAG/hf_cache:/app/hf_cache
            - ./AS-FAQ-RAG/data:/app/data
            - ./AS-FAQ-RAG/FAQ_data:/app/FAQ_data
            restart: always

        web:
            build: ./AS-FAQ-Web-ChatBot
            ports:
            - "3080:3000"
            environment:
            - TZ=Asia/Taipei
            env_file:
            - ./AS-FAQ-Web-ChatBot/.env
            restart: always
    
    ```
    
2. 進入專案目錄，編輯 `.env.example` 文件，根據需要修改
    
    ```bash
    cp .env.example .env
    vim .env
    
    ```
    
    `BACKEND_URL` 要設成 `http://api:8000`（compose 內的服務名稱）。
    
3. 設定 **AS-FAQ-RAG** 的部分請參考相關專案（包含建立 `data`、`hf_cache`、`FAQ_data` 資料夾與權限）
4. 使用 Docker Compose 啟動服務
    
    ```bash
    docker compose up -d
    
    ```
    
    > **需要 Proxy？** 加上 proxy override file：
    > ```bash
    > docker compose -f docker-compose.yml -f docker-compose.proxy.yml up -d --build
    > ```

5. 開啟瀏覽器，並輸入網址：[http://localhost:3080](http://localhost:3080/)

**English**

Assume your directory structure is as follows:

```
YOUR-DIR/
├── docker-compose.yml
├── AS-FAQ-RAG/
│   ├── Dockerfile
│   ├── .env
│   └── ... (other files)
└── AS-FAQ-Web-ChatBot/
    ├── Dockerfile
    ├── .env
    └── ... (other files)

```

1. Create a file named `docker-compose.yml` in the top-level directory:
    
    ```yaml
    services:
        api:
            build: ./AS-FAQ-RAG
            ports:
            - "4000:8000"
            environment:
            - TZ=Asia/Taipei
            env_file:
            - ./AS-FAQ-RAG/.env
            volumes:
            - ./AS-FAQ-RAG/hf_cache:/app/hf_cache
            - ./AS-FAQ-RAG/data:/app/data
            - ./AS-FAQ-RAG/FAQ_data:/app/FAQ_data
            restart: always

        web:
            build: ./AS-FAQ-Web-ChatBot
            ports:
            - "3080:3000"
            environment:
            - TZ=Asia/Taipei
            env_file:
            - ./AS-FAQ-Web-ChatBot/.env
            restart: always
    
    ```
    
2. Go into the project directory, copy and edit the `.env.example` file as needed:
    
    ```bash
    cp .env.example .env
    vim .env
    
    ```
    
    Set `BACKEND_URL` to `http://api:8000` (the service name inside compose).
    
3. Refer to the **AS-FAQ-RAG** project for its specific configuration, including creating the `data`, `hf_cache` and `FAQ_data` folders with the right permissions.
4. Start the services using Docker Compose:
    
    ```bash
    docker compose up -d
    
    ```
    
    > **Need a proxy?** Use the proxy override file:
    > ```bash
    > docker compose -f docker-compose.yml -f docker-compose.proxy.yml up -d --build
    > ```

5. Open your browser at: [http://localhost:3080](http://localhost:3080/)

---

### 更新 Docker compose | Updating Docker Compose
### 繁體中文
1. 停止容器
    
    ```
    sudo docker compose down
    ```
    
2. 更新程式碼 (git)
    
    ```
    git pull
    ```
    
3. 建立新映像
    
    ```
    sudo docker compose build --no-cache
    ```
    
    > **需要 Proxy？** 加上 proxy override file：
    > ```
    > sudo docker compose -f docker-compose.yml -f docker-compose.proxy.yml build --no-cache
    > ```

4. 啟動容器
    
    ```
    sudo docker compose up -d
    ```

### English
1. Stop the containers:
    
    ```
    sudo docker compose down
    ```
2. Update the code (git):
    
    ```
    git pull
    ```
3. Build new images:
    
    ```
    sudo docker compose build --no-cache
    ```
    
    > **Need a proxy?** Use the proxy override file:
    > ```
    > sudo docker compose -f docker-compose.yml -f docker-compose.proxy.yml build --no-cache
    > ```

4. Start the containers:
    
    ```
    sudo docker compose up -d
    ```
---

## Telegram Bot 設定 / Telegram Bot Setup

**繁體中文**

本專案內建 Telegram Bot 功能，讓使用者可以透過 Telegram 與 AS萬事通對話。Bot 會呼叫後端 API 的 `/ask/stream` 端點，提供與網頁版相同的 RAG 問答體驗。

### 建立 Bot

1. 在 Telegram 中搜尋 [@BotFather](https://t.me/BotFather) 並開始對話
2. 發送 `/newbot`，依照指示設定：
   - **顯示名稱**（可包含中文）：例如 `AS萬事通`
   - **Username**（僅英數與底線，需以 `bot` 結尾）：例如 `AS_FAQ_bot`
3. BotFather 會回覆一組 **Bot Token**，格式如 `123456789:ABCdefGHIjklMNOpqrsTUVwxyz`

### 環境變數設定

在 `.env` 中設定以下變數：

```bash
# Telegram Bot Token（從 @BotFather 取得，設定後 Bot 會自動啟動）
TELEGRAM_BOT_TOKEN=your-telegram-bot-token

# 串流訊息更新間隔（秒），避免觸發 Telegram 速率限制（預設 1.0）
# TELEGRAM_STREAM_INTERVAL=1.0

# Bot 端保留的最大對話輪數（預設 20）
# TELEGRAM_MAX_HISTORY_ROUNDS=20
```

> 只要設定 `TELEGRAM_BOT_TOKEN`，Bot 會在 `node server.js` 啟動時自動運行。
> 若未設定此變數，Bot 不會啟動，對現有功能無任何影響。

### Bot 指令

| 指令 | 說明 |
|------|------|
| `/start` | 顯示歡迎訊息與功能介紹 |
| `/help` | 使用說明（私訊 vs 群組模式） |
| `/suggest` | 顯示預設問題，點擊即可直接詢問 |
| `/clear` | 清除對話記錄，重新開始 |
| `/lang` | 切換語言（zh-TW / en） |

### 功能特性

- **即時串流回應**：Bot 會即時更新訊息，顯示生成中的內容（附 ⏳ 指示符）
- **對話記憶**：Bot 記住最近的對話內容，支援多輪問答
- **參考來源**：回答結束後自動附上相關來源連結
- **私訊模式**：直接傳送問題即可，Bot 會回應所有訊息
- **群組模式**：需要 @提及 Bot 或回覆 Bot 的訊息才會回應
- **長訊息分段**：超過 Telegram 4096 字元限制時自動分段發送

### BotFather 管理

常用 BotFather 指令：

| 指令 | 說明 |
|------|------|
| `/mybots` | 管理已建立的 Bot |
| `/setname` | 修改 Bot 顯示名稱 |
| `/setdescription` | 修改 Bot 說明文字 |
| `/setabouttext` | 修改 Bot 簡介 |
| `/setuserpic` | 設定 Bot 頭像 |
| `/setcommands` | 設定 Bot 指令選單 |
| `/setowner` | 轉移 Bot 控制權給其他管理員 |

> **控制權轉移**：若需要將 Bot 移交給其他管理員，可使用 `/setowner` 指令。
> 轉移後原擁有者將失去管理權限，請確認後再操作。

**English**

This project includes a built-in Telegram Bot that allows users to interact with AS萬事通 via Telegram. The Bot calls the backend API's `/ask/stream` endpoint, providing the same RAG-powered Q&A experience as the web interface.

### Creating the Bot

1. Search for [@BotFather](https://t.me/BotFather) on Telegram and start a conversation
2. Send `/newbot` and follow the instructions:
   - **Display name** (supports CJK characters): e.g., `AS萬事通`
   - **Username** (alphanumeric and underscores only, must end with `bot`): e.g., `AS_FAQ_bot`
3. BotFather will reply with a **Bot Token** in the format `123456789:ABCdefGHIjklMNOpqrsTUVwxyz`

### Environment Variables

Set the following variables in `.env`:

```bash
# Telegram Bot Token (obtained from @BotFather; bot auto-starts when set)
TELEGRAM_BOT_TOKEN=your-telegram-bot-token

# Stream message update interval in seconds to avoid Telegram rate limits (default: 1.0)
# TELEGRAM_STREAM_INTERVAL=1.0

# Maximum conversation rounds retained by the bot (default: 20)
# TELEGRAM_MAX_HISTORY_ROUNDS=20
```

> Simply set `TELEGRAM_BOT_TOKEN` and the bot will start automatically with `node server.js`.
> If this variable is not set, the bot will not start, with zero impact on existing functionality.

### Bot Commands

| Command | Description |
|---------|-------------|
| `/start` | Show welcome message and feature overview |
| `/help` | Usage instructions (private vs group mode) |
| `/suggest` | Show suggested questions — tap to ask |
| `/clear` | Clear conversation history and start fresh |
| `/lang` | Switch language (zh-TW / en) |

### Features

- **Real-time streaming**: The bot updates messages in real-time as content is generated (with ⏳ indicator)
- **Conversation memory**: The bot remembers recent exchanges for multi-turn Q&A
- **Source references**: Relevant source links are appended after each answer
- **Private chat**: Send questions directly — the bot responds to all messages
- **Group chat**: The bot only responds when @mentioned or when replying to one of its messages
- **Long message splitting**: Messages exceeding Telegram's 4096-character limit are automatically split

### BotFather Management

Common BotFather commands:

| Command | Description |
|---------|-------------|
| `/mybots` | Manage your bots |
| `/setname` | Change the bot's display name |
| `/setdescription` | Change the bot's description |
| `/setabouttext` | Change the bot's about text |
| `/setuserpic` | Set the bot's profile picture |
| `/setcommands` | Set the bot's command menu |
| `/setowner` | Transfer bot ownership to another admin |

> **Ownership Transfer**: Use `/setowner` to transfer bot control to another administrator.
> The original owner will lose management access after the transfer — proceed with caution.

---

## 編輯使用條款及個資政策網頁 / Editing Terms of Service & Privacy Policy Pages

**繁體中文**

將使用條款 (`tos.html`) 與個資政策 (`privacy.html`) 放在與 `index.html` 同一層目錄，或修改 `index.html` 中 `#tos-link` 的 `href` 指向現有的網頁連結。連結的語言錨點（`#zh-tw` / `#en`）由 `src/js/chatbot.js` 的 `updateLanguage` 依當前語言動態設定。

**English**

Place the Terms of Service (`tos.html`) file in the same directory as `index.html`, or modify the `href` of `#tos-link` in `index.html` to point to an existing URL. The language anchor (`#zh-tw` / `#en`) is set dynamically by `updateLanguage` in `src/js/chatbot.js` based on the current language.


---

## Acknowledgements

**繁體中文**  

本專案的原始版本為 [墜昆霖](https://github.com/jhuei0831) 先生於中央研究院資訊服務處服務時完成撰寫 (2025/01)，特此致謝。

**English**  

The original version of this project was authored by Mr. [Kun-Ling Zui](https://github.com/jhuei0831) during his service at the Department of Information Technology Services of Academia Sinica (2025/01). We would like to express our gratitude.

