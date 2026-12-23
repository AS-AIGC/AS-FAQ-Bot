# AS-FAQ-RAG

---

## 介紹 | Introduction

### 繁體中文

本項目是 **AS-FAQ-RAG** 的後端 API。  
AS-FAQ-RAG是一個基於 RAG（Retrieval-Augmented Generation）技術的 FAQ 系統。它結合了前端網頁和後端 API，提供了一個解決方案來處理常見問題的自動回答。前端網頁 **AS-FAQ-Web-ChatBot** 提供了使用者友善的界面，而後端 API **AS-FAQ-RAG** 負責處理數據檢索和生成回答。

### English

This project is the back-end API for AS-FAQ-RAG.  
AS-FAQ-RAG is an FAQ system based on RAG (Retrieval-Augmented Generation) technology. It combines a front-end web interface and a back-end API to provide a solution for automatically answering frequently asked questions. The front-end web page, AS-FAQ-Web-ChatBot, offers a user-friendly interface, while the back-end API, AS-FAQ-RAG, handles data retrieval and generates responses.

---

## 安裝 | Installation

**繁體中文**  

1. 下載程式碼或複製專案：`git clone https://github.com/AS-AIGC/AS-FAQ-Bot.git && cd AS-FAQ-Bot`  
2. 可以選擇使用原始碼安裝或是 Docker compose 的方式執行  

**English**  

1. Download or clone the repository: `git clone https://github.com/AS-AIGC/AS-FAQ-Bot.git && cd AS-FAQ-Bot`  
2. You can choose to run it via source code installation or Docker Compose  

---

### 使用原始碼安裝 | Installing with Source Code

環境需求 | Prerequisites: **Python 3.10+**（Docker 映像使用 3.11 | the Docker image uses 3.11）

#### 繁體中文

1. 進入專案目錄
    
    ```bash
    cd AS-FAQ-RAG
    
    ```
    
2. 建立虛擬環境
    
    ```bash
    python3 -m venv venv
    source venv/bin/activate  # Windows 使用 `venv\Scripts\activate`
    
    ```
    
3. 安裝套件
    
    ```bash
    pip install -r requirements.txt
    
    ```
    
4. 將 `.env.example` 檔案複製並重新命名為 `.env`，並編輯 `.env`：
    
    ```bash
    cp .env.example .env
    vim .env
    
    ```
    
    至少要設定 `DEFAULT_LLM_PROVIDER`（要用哪個 AI 服務），以及該服務的金鑰與模型。預設的 `ollama` 需先安裝 [Ollama](https://ollama.com) 並執行 `ollama pull gemma2:2b`。
    
    `REPO_URL` 為資料彙整程式 (`update_data.py`) 使用，如果沒有要用到資料彙整的功能可以不填。
    
5. 匯入 QA 資料
    
    參考 `combined_context_en.csv.example` 格式編輯 QA 資料，
    
    並另存為 `combined_context_en.csv`
    
    ```bash
    cp combined_context_en.csv.example combined_context_en.csv
    cp config/prompts/prompts.yaml.example config/prompts/prompts.yaml
    
    ```
    
6. 啟動 AS-FAQ-RAG API，請使用以下命令：
    
    ```bash
    uvicorn api:app --reload --host 0.0.0.0 --port 8000
    
    ```
    
    （port 8000 可自行修改為其他埠）
    
> [!TIP]
> 若是正式環境請移除 `--reload` 標籤，以避免 CPU 占用過高。

> [!TIP]
> 也可以改用 `./start.sh --port=8000`（Windows：`start.bat --port=8000`）啟動：除了啟動 API，還會在背景監看初始化結果，初始化失敗（例如 gated 模型未設定 `HF_TOKEN`）時直接在終端機印出醒目警告。直接執行 `uvicorn` 則沒有這個監看，需自行查詢 `/health`。

7. **初次啟動**需等待 `vector_database.bin` 建立，可隨時查詢 `http://localhost:8000/health` 確認狀態：`initializing`（建立中）、`ok`（就緒）、`error`（初始化失敗，HTTP 503；原因見服務端終端或 log，`/health` 不回傳原始錯誤內容）。

### English

1. Navigate to the project directory:
    
    ```bash
    cd AS-FAQ-RAG
    
    ```
    
2. Create a virtual environment:
    
    ```bash
    python3 -m venv venv
    source venv/bin/activate  # On Windows use `venv\Scripts\activate`
    
    ```
    
3. Install the required packages:
    
    ```bash
    pip install -r requirements.txt
    
    ```
    
4. Copy the `.env.example` file, rename it to `.env`, and edit the `.env` file:
    
    ```bash
    cp .env.example .env
    vim .env
    
    ```
    
    At minimum, set `DEFAULT_LLM_PROVIDER` (which AI service to use) plus that service's API key and model. The default, `ollama`, needs [Ollama](https://ollama.com) installed and `ollama pull gemma2:2b`.
    
    `REPO_URL` is used by the data aggregation script (`update_data.py`). Leave it as is if you do not need data aggregation.
    
5. Import QA data
    
    Refer to `combined_context_en.csv.example` for the QA data format,
    
    then save your edited file as `combined_context_en.csv`:
    
    ```bash
    cp combined_context_en.csv.example combined_context_en.csv
    cp config/prompts/prompts.yaml.example config/prompts/prompts.yaml
    
    ```
    
6. Start the AS-FAQ-RAG API using the following command:
    
    ```bash
    uvicorn api:app --reload --host 0.0.0.0 --port 8000
    
    ```
    
    (You can modify port 8000 to another port if needed.)
    
> [!TIP]
> For a production environment, remove the `--reload` flag to prevent high CPU usage.

> [!TIP]
> Alternatively, start via `./start.sh --port=8000` (Windows: `start.bat --port=8000`): besides launching the API, it watches initialization in the background and prints a prominent terminal warning if initialization fails (e.g. a gated model without `HF_TOKEN`). Running `uvicorn` directly skips this watcher — probe `/health` yourself.

7. On first startup, wait for `vector_database.bin` to be created. You can check `http://localhost:8000/health` at any time: `initializing` (building), `ok` (ready), or `error` (initialization failed; HTTP 503 — the reason is in the server terminal/logs; `/health` does not return the raw error).

---

### Docker compose 安裝 | Docker Compose Installation

### 繁體中文

1. 進入專案目錄，將 `.env.example` 檔案複製並重新命名為 `.env`，並編輯 `.env`：
    
    ```bash
    cd AS-FAQ-RAG
    cp .env.example .env
    vim .env
    
    ```
    
    至少要設定 `DEFAULT_LLM_PROVIDER`（要用哪個 AI 服務），以及該服務的金鑰與模型。預設的 `ollama` 需先安裝 [Ollama](https://ollama.com) 並執行 `ollama pull gemma2:2b`。
    
    > 在容器裡，`localhost` 是容器自己。Ollama 裝在同一台主機時，`OLLAMA_BASE_URL` 要改成主機位址：Docker Desktop 用 `http://host.docker.internal:11434`；Linux 用主機 IP，並以 `OLLAMA_HOST=0.0.0.0` 啟動 Ollama。
    
    > 建議取消 `CSV_PATH` 與 `VECTOR_DB_PATH` 的註解。這樣 QA 資料和索引會放在主機的 `data/`，重建容器時不必重新建索引。
    
    `REPO_URL` 為資料彙整程式 (`update_data.py`) 使用，如果沒有要用到資料彙整的功能可以不填。
    
2. 匯入 QA 資料
    
    參考 `combined_context_en.csv.example` 格式編輯 QA 資料，
    
    並另存為 `combined_context_en.csv`
    
    ```bash
    cp combined_context_en.csv.example combined_context_en.csv
    cp config/prompts/prompts.yaml.example config/prompts/prompts.yaml
    
    ```
    
    若上一步取消了 `CSV_PATH` 的註解，CSV 要放在 `data/`：`mkdir -p data && cp combined_context_en.csv.example data/combined_context_en.csv`

3. 確保 start.sh 腳本有執行權限，並建立掛載用的資料夾，把權限給容器內的使用者（UID 1000）
    
    ```bash
    chmod +x start.sh
    mkdir -p data hf_cache FAQ_data
    sudo chown -R 1000:1000 data hf_cache FAQ_data
    ```
    
    > 使用 Docker Desktop（Windows / macOS）可略過 `chown`。沒做這步時，容器會因為寫不進 `hf_cache` 而初始化失敗。
    
4. 啟動
    
    ```bash
    sudo docker compose up -d
    
    ```
    
    > **需要 Proxy？** 如在需要代理的環境中 build image，請加上 proxy override file：
    > ```bash
    > sudo docker compose -f docker-compose.yml -f docker-compose.proxy.yml up -d --build
    > ```

5. 初次啟動需等待 `vector_database.bin` 建立。可用 `sudo docker compose ps` 查看容器健康狀態：`(healthy)` 表示就緒；`(unhealthy)` 表示初始化失敗（例如 gated 模型未設定 `HF_TOKEN`），可用 `sudo docker compose logs api` 查看原因（`curl http://localhost:4000/health` 只回報狀態，不含原因）。

### English

1. Enter the project directory, then copy `.env.example` to `.env` and edit the `.env` file:
    
    ```bash
    cd AS-FAQ-RAG
    cp .env.example .env
    vim .env
    
    ```
    
    At minimum, set `DEFAULT_LLM_PROVIDER` (which AI service to use) plus that service's API key and model. The default, `ollama`, needs [Ollama](https://ollama.com) installed and `ollama pull gemma2:2b`.
    
    > Inside a container, `localhost` is the container itself. If Ollama runs on the same host, point `OLLAMA_BASE_URL` at the host: `http://host.docker.internal:11434` on Docker Desktop, or the host IP on Linux with Ollama started using `OLLAMA_HOST=0.0.0.0`.
    
    > We recommend uncommenting `CSV_PATH` and `VECTOR_DB_PATH`. The QA data and index then live in `data/` on the host, so recreating the container does not rebuild the index.
    
    `REPO_URL` is used by the data aggregation script (`update_data.py`). Leave it as is if you do not need data aggregation.
    
2. Import QA data
    
    Refer to `combined_context_en.csv.example` for the QA data format,

    then save your edited file as `combined_context_en.csv`:
    
    ```bash
    cp combined_context_en.csv.example combined_context_en.csv
    cp config/prompts/prompts.yaml.example config/prompts/prompts.yaml
    
    ```
    
    If you uncommented `CSV_PATH` in the previous step, put the CSV in `data/`: `mkdir -p data && cp combined_context_en.csv.example data/combined_context_en.csv`
    
3. Ensure the start.sh script has execution permissions, then create the mounted folders and give them to the container user (UID 1000)
    
    ```bash
    chmod +x start.sh
    mkdir -p data hf_cache FAQ_data
    sudo chown -R 1000:1000 data hf_cache FAQ_data
    ```
    
    > On Docker Desktop (Windows / macOS) you can skip `chown`. Without this step, initialization fails because the container cannot write to `hf_cache`.
    
4. Start the service:
    
    ```bash
    sudo docker compose up -d
    
    ```
    
    > **Need a proxy?** If building images behind a proxy, use the proxy override file:
    > ```bash
    > sudo docker compose -f docker-compose.yml -f docker-compose.proxy.yml up -d --build
    > ```

5. On first startup, wait for `vector_database.bin` to be created. Use `sudo docker compose ps` to check container health: `(healthy)` means ready; `(unhealthy)` means initialization failed (e.g. a gated model without `HF_TOKEN`) — see `sudo docker compose logs api` for the reason (`curl http://localhost:4000/health` reports only the status, not the reason).

---

### Docker compose 同時安裝 Web 及 API | Docker Compose to Install Both Web and API

### 繁體中文

目錄架構：

```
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
    
2. 移動至 `AS-FAQ-RAG/` 將 `.env.example` 檔案複製並重新命名為 `.env`，並編輯 `.env`：
    
    ```bash
    cd AS-FAQ-RAG
    cp .env.example .env
    vim .env
    
    ```
    
    至少要設定 `DEFAULT_LLM_PROVIDER`（要用哪個 AI 服務），以及該服務的金鑰與模型。預設的 `ollama` 需先安裝 [Ollama](https://ollama.com) 並執行 `ollama pull gemma2:2b`。
    
    > 在容器裡，`localhost` 是容器自己。Ollama 裝在同一台主機時，`OLLAMA_BASE_URL` 要改成主機位址：Docker Desktop 用 `http://host.docker.internal:11434`；Linux 用主機 IP，並以 `OLLAMA_HOST=0.0.0.0` 啟動 Ollama。
    
    > 建議取消 `CSV_PATH` 與 `VECTOR_DB_PATH` 的註解。這樣 QA 資料和索引會放在主機的 `data/`，重建容器時不必重新建索引。
    
    `REPO_URL` 為資料彙整程式 (`update_data.py`) 使用，如果沒有要用到資料彙整的功能可以不填。
    
3. 匯入 QA 資料
    
    參考 `combined_context_en.csv.example` 格式編輯 QA 資料，
    
    並另存為 `combined_context_en.csv`
    
    ```bash
    cp combined_context_en.csv.example combined_context_en.csv
    cp config/prompts/prompts.yaml.example config/prompts/prompts.yaml
    
    ```
    
    若上一步取消了 `CSV_PATH` 的註解，CSV 要放在 `data/`：`mkdir -p data && cp combined_context_en.csv.example data/combined_context_en.csv`
    
4. 設定 `AS-FAQ-Web-ChatBot` 的方式請參考[它的 README](../AS-FAQ-Web-ChatBot/README.md)。前端 `.env` 的 `BACKEND_URL` 要設成 `http://api:8000`（compose 內的服務名稱）。
5. 兩個專案都設定好後，回到第一層啟動容器：
    
    ```bash
    cd ..
    mkdir -p AS-FAQ-RAG/data AS-FAQ-RAG/hf_cache AS-FAQ-RAG/FAQ_data
    sudo chown -R 1000:1000 AS-FAQ-RAG/data AS-FAQ-RAG/hf_cache AS-FAQ-RAG/FAQ_data
    sudo docker compose up -d --build
    
    ```
    
    > **需要 Proxy？** 先帶著 proxy 建立映像，再啟動：
    > ```bash
    > sudo docker compose build --build-arg http_proxy=http://your-proxy:port --build-arg https_proxy=http://your-proxy:port
    > sudo docker compose up -d
    > ```
    

### English

Directory structure:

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

1. Create a `docker-compose.yml` file in the top-level directory:
    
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
    
2. Go to `AS-FAQ-RAG/`, copy `.env.example` to `.env`, and edit the file:
    
    ```bash
    cd AS-FAQ-RAG
    cp .env.example .env
    vim .env
    
    ```
    
    At minimum, set `DEFAULT_LLM_PROVIDER` (which AI service to use) plus that service's API key and model. The default, `ollama`, needs [Ollama](https://ollama.com) installed and `ollama pull gemma2:2b`.
    
    > Inside a container, `localhost` is the container itself. If Ollama runs on the same host, point `OLLAMA_BASE_URL` at the host: `http://host.docker.internal:11434` on Docker Desktop, or the host IP on Linux with Ollama started using `OLLAMA_HOST=0.0.0.0`.
    
    > We recommend uncommenting `CSV_PATH` and `VECTOR_DB_PATH`. The QA data and index then live in `data/` on the host, so recreating the container does not rebuild the index.
    
    `REPO_URL` is used by the data aggregation script (`update_data.py`). Leave it as is if you do not need data aggregation.
    
3. Import QA data
    
    Refer to `combined_context_en.csv.example` for the QA data format,
    
    then save your edited file as `combined_context_en.csv`:
    
    ```bash
    cp combined_context_en.csv.example combined_context_en.csv
    cp config/prompts/prompts.yaml.example config/prompts/prompts.yaml
    
    ```
    
    If you uncommented `CSV_PATH` in the previous step, put the CSV in `data/`: `mkdir -p data && cp combined_context_en.csv.example data/combined_context_en.csv`
    
4. For instructions on setting up `AS-FAQ-Web-ChatBot`, see [its README](../AS-FAQ-Web-ChatBot/README.md). Set `BACKEND_URL` in the front-end `.env` to `http://api:8000` (the service name inside compose).
5. Once both projects are configured, go back to the top-level directory and start the containers:
    
    ```bash
    cd ..
    mkdir -p AS-FAQ-RAG/data AS-FAQ-RAG/hf_cache AS-FAQ-RAG/FAQ_data
    sudo chown -R 1000:1000 AS-FAQ-RAG/data AS-FAQ-RAG/hf_cache AS-FAQ-RAG/FAQ_data
    sudo docker compose up -d --build
    
    ```
    
    > **Need a proxy?** Build the images with the proxy first, then start:
    > ```bash
    > sudo docker compose build --build-arg http_proxy=http://your-proxy:port --build-arg https_proxy=http://your-proxy:port
    > sudo docker compose up -d
    > ```
    

---

### 更新 Docker compose | Updating Docker Compose
### 繁體中文

> 從 1.3.0 或更早的版本升級時，請先完成上面「Docker compose 安裝」的第 1～3 步（新的 `.env` 項目、`prompts.yaml`、資料夾權限），否則容器會啟動失敗。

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

> When upgrading from 1.3.0 or earlier, first complete steps 1–3 of "Docker Compose Installation" above (new `.env` settings, `prompts.yaml`, folder ownership). Otherwise the container fails to start.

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

## 匯入 QA 資料 | Importing QA Data

### 繁體中文

參考 `combined_context_en.csv.example` 格式編輯 QA 資料，

必須包含：

- `title`: 標題
- `context`: 中文內容
- `url`: 來源 URL

### 資料彙整程式

單獨執行 `update_data.py` 可以下載 `REPO_URL` 的 repo，並將其中的 CSV 合併為 `combined_context_en.csv`（會覆蓋現有檔案）。

先在 `.env` 設定 `REPO_URL`。該 repo 的 `main` 分支要有 `data/source/*.csv`，可直接用 `https://github.com/AS-AIGC/AS-FAQ-Bot.git`。接著在 `AS-FAQ-RAG/` 目錄執行（不要 `cd utils`，否則讀不到 `.env`）：

```bash
python utils/update_data.py

```

完成後請依「更新資料庫」重建索引。

個別 CSV 格式參考：[AS-FAQ-Bot](https://github.com/AS-AIGC/AS-FAQ-Bot/tree/main/data/source)

### English

Refer to `combined_context_en.csv.example` for the QA data format. It must contain:

- `title`: Title
- `context`: Content in Chinese
- `url`: Source URL

### Data Aggregation Script

You can run `update_data.py` separately to download the repository in `REPO_URL` and merge its CSV files into `combined_context_en.csv` (this overwrites the existing file).

Set `REPO_URL` in `.env` first. The repository's `main` branch must contain `data/source/*.csv`; you can use `https://github.com/AS-AIGC/AS-FAQ-Bot.git`. Then run it from the `AS-FAQ-RAG/` directory (not from `utils/`, or `.env` is not found):

```bash
python utils/update_data.py

```

Then rebuild the index as described in "Updating the Database".

For individual CSV format, please refer to [AS-FAQ-Bot](https://github.com/AS-AIGC/AS-FAQ-Bot/tree/main/data/source).

---

## 啟用或停用自動更新 | Enable or Disable Auto Update

**繁體中文**  
啟用後，每小時檢查一次 `REPO_URL` 的 repo，有更新就重新合併 CSV 並重建索引。需先設定 `REPO_URL`。

本專案支援兩種方式控制自動更新功能：

1. **啟動參數**  
   - 啟用自動更新：  
     ```bash
     ./start.sh --auto-update
     ```

2. **環境變數**  
   - 在啟動前設定 `ENABLE_AUTO_UPDATE_ENV=1` 可啟用自動更新：  
     ```bash
     ENABLE_AUTO_UPDATE_ENV=1 ./start.sh
     ```
   - 若未設定參數且未設定環境變數，則預設不啟用自動更新。

> 註：任一種方式有啟用，就會啟用。

> 註：Docker 只要在 `.env` 設定 `ENABLE_AUTO_UPDATE_ENV=1`，再執行 `sudo docker compose up -d`。原始碼安裝時 `start.sh` 不會讀 `.env`，請用上面的方式。

### English
When enabled, the repository in `REPO_URL` is checked every hour; if it changed, the CSV files are merged again and the index is rebuilt. Set `REPO_URL` first.

This project supports two ways to control the auto update feature:

1. **Command-line Argument**  
   - Enable auto update:  
     ```bash
     ./start.sh --auto-update
     ```

2. **Environment Variable**  
   - Set `ENABLE_AUTO_UPDATE_ENV=1` before starting to enable auto update:  
     ```bash
     ENABLE_AUTO_UPDATE_ENV=1 ./start.sh
     ```
   - If neither argument nor environment variable is set, auto update is disabled by default.

> Note: Auto update is enabled if either one is set.

> Note: With Docker, set `ENABLE_AUTO_UPDATE_ENV=1` in `.env` and run `sudo docker compose up -d`. With a source install, `start.sh` does not read `.env`, so use one of the ways above.

---

## 自訂埠號 | Custom Port

**繁體中文**  
您可以使用 `--port=<埠號>` 參數來自訂 API 服務的埠號：

```bash
# 使用自訂埠號 3000
./start.sh --port=3000

# 同時啟用自動更新和自訂埠號
./start.sh --auto-update --port=3000
```

**Windows 使用者**可以使用 `start.bat`：

```batch
REM 使用自訂埠號 3000
start.bat --port=3000

REM 同時啟用自動更新和自訂埠號
start.bat --auto-update --port=3000
```

### English
You can use the `--port=<port>` parameter to customize the API service port:

```bash
# Use custom port 3000
./start.sh --port=3000

# Enable auto update and custom port
./start.sh --auto-update --port=3000
```

**Windows users** can use `start.bat`:

```batch
REM Use custom port 3000
start.bat --port=3000

REM Enable auto update and custom port
start.bat --auto-update --port=3000
```
---

## 更新資料庫 | Updating the Database

### 繁體中文

**原始碼安裝**

1. 關閉程式
2. 更新 `combined_context_en.csv`
3. 刪除 `vector_database.bin`
4. 再次啟動 API 程式，索引會自動重建

**Docker（CSV 與索引放在 `data/`）**

1. 更新 `data/combined_context_en.csv`
2. 執行：
    ```bash
    sudo docker compose down
    sudo rm data/vector_database.bin
    sudo docker compose up -d
    ```

**Docker（沒有設定 `CSV_PATH`、`VECTOR_DB_PATH`）**

CSV 是包在映像裡的，更新 `combined_context_en.csv` 後要重新 build：`sudo docker compose up -d --build`

### English

**Source install**

1. Stop the program
2. Update `combined_context_en.csv`
3. Delete `vector_database.bin`
4. Start the API again; the index is rebuilt automatically

**Docker (CSV and index in `data/`)**

1. Update `data/combined_context_en.csv`
2. Run:
    ```bash
    sudo docker compose down
    sudo rm data/vector_database.bin
    sudo docker compose up -d
    ```

**Docker (without `CSV_PATH` and `VECTOR_DB_PATH`)**

The CSV is baked into the image, so rebuild after updating `combined_context_en.csv`: `sudo docker compose up -d --build`

---

## RAG 設定 | RAG Configuration

### 繁體中文

可透過 `.env` 設定 RAG 參數（如 `TOP_K_RESULTS`、`MAX_HISTORY_ROUND`）。

若要修改系統使用的提示詞，請編輯 `config/prompts/prompts.yaml`（由 `prompts.yaml.example` 複製；檔案不存在時會使用程式內建的簡化版）。這個檔案包含用於不同任務的提示詞，例如回答問題、翻譯文本和檢測語言。Docker 部署時此檔案包在映像裡，修改後要執行 `sudo docker compose up -d --build`。

### English

You can configure RAG parameters via `.env` (e.g., `TOP_K_RESULTS`, `MAX_HISTORY_ROUND`).

To modify the prompts used by the system, edit `config/prompts/prompts.yaml` (copied from `prompts.yaml.example`; simplified built-in prompts are used when it is missing). This file contains the prompts used for different tasks, such as answering questions, translating text, and detecting languages. With Docker the file is baked into the image, so run `sudo docker compose up -d --build` after editing it.

---

## Agentic RAG（選用）| Agentic RAG (Optional)

### 繁體中文

本系統內建可選的 **Agentic RAG** 多代理檢索流程，預設**停用**。在 `.env` 設定 `AGENTIC_MODE=true` 即可啟用（適合灰度上線 / A-B 測試；停用時系統走原有流程，行為完全不變）。

啟用後的查詢流程：

1. **分診（Triage）**：單次快速 LLM 呼叫，同時完成語言偵測、意圖分類、資料分類路由，並結合對話歷史將問題改寫為獨立問題
2. **查詢分解**：複合問題拆解為多個子問題與檢索查詢
3. **扇出檢索**：多查詢同時檢索，以 RRF（Reciprocal Rank Fusion）合併排序，再經 Cross-Encoder 重排
4. **充分性判斷**：審查檢索資料是否足以回答問題；不足時帶著建議查詢自動進入下一輪檢索（輪數受 `MAX_RETRIEVAL_ITERATIONS` 限制）
5. **依據生成**：答案附 `[n]` 引用標註，結尾自動產生「參考資料」對照清單；資料庫沒有的資訊會誠實說明並提供承辦窗口

寒暄、與業務無關、或詢問對話本身（如「我之前問了哪些問題」）的輸入會跳過檢索直接回覆。任一環節失效（如 LLM 輸出無法解析）都會自動退化為原有行為，不會讓請求失敗。

`.env` 相關設定：

```bash
# 總開關（預設 false）
AGENTIC_MODE=true
# 檢索迭代上限（含第一輪，建議 2）
MAX_RETRIEVAL_ITERATIONS=2
# 每輪扇出查詢數上限
MAX_FANOUT_QUERIES=4
# 進入 prompt 的 chunk 總數上限
MAX_CONTEXT_CHUNKS=8
# 輔助 agent（分診/分解/充分性判斷）用的快速模型（未設定時沿用 DEFAULT_LLM_PROVIDER）
FAST_LLM_PROVIDER=gemini
FAST_LLM_MODEL=gemini-3.5-flash-lite
```

- 可透過 `GET /api/rag/agentic-info` 查詢目前的 Agentic RAG 設定
- Agentic 專用提示詞位於 `config/prompts/prompts.yaml`（`TRIAGE_PROMPT`、`SUFFICIENCY_PROMPT`、`SYNTHESIS_PROMPT` 等）

### English

This system includes an optional **Agentic RAG** multi-agent retrieval pipeline, **disabled by default**. Set `AGENTIC_MODE=true` in `.env` to enable it (suitable for canary rollout / A-B testing; when disabled, the system uses the original flow with identical behavior).

Query flow when enabled:

1. **Triage**: a single fast-LLM call that performs language detection, intent classification, and category routing, and rewrites the question into a standalone query using conversation history
2. **Query decomposition**: complex questions are split into sub-questions and search queries
3. **Fanout retrieval**: multiple queries are searched in parallel, merged with RRF (Reciprocal Rank Fusion), then reranked by a Cross-Encoder
4. **Sufficiency check**: reviews whether the retrieved materials can answer the question; if not, suggested queries automatically drive another retrieval round (bounded by `MAX_RETRIEVAL_ITERATIONS`)
5. **Grounded synthesis**: answers include `[n]` citation markers with an auto-generated reference list at the end; missing information is honestly stated along with the responsible contact office

Greetings, off-topic inputs, and questions about the conversation itself (e.g., "what did I ask before?") skip retrieval and are answered directly. If any agent fails (e.g., unparseable LLM output), the system automatically degrades to the original behavior — requests never fail because of agentic components.

Related `.env` settings:

```bash
# Master switch (default: false)
AGENTIC_MODE=true
# Max retrieval iterations, including the first round (recommended: 2)
MAX_RETRIEVAL_ITERATIONS=2
# Max fanout queries per round
MAX_FANOUT_QUERIES=4
# Max total chunks passed into the LLM prompt
MAX_CONTEXT_CHUNKS=8
# Fast model for auxiliary agents (triage/decompose/sufficiency); falls back to DEFAULT_LLM_PROVIDER if unset
FAST_LLM_PROVIDER=gemini
FAST_LLM_MODEL=gemini-3.5-flash-lite
```

- Use `GET /api/rag/agentic-info` to inspect the current Agentic RAG configuration
- Agentic-specific prompts live in `config/prompts/prompts.yaml` (`TRIAGE_PROMPT`, `SUFFICIENCY_PROMPT`, `SYNTHESIS_PROMPT`, etc.)

---

## 使用紀錄分析設定 (選用) | Analytics Setup (Optional)

### 繁體中文

本系統支援將使用紀錄自動記錄到 Google Sheets，方便追蹤和分析 API 使用情況。此功能預設為**停用**，需要手動啟用。

紀錄會依月份自動分隔到不同的工作表（sheet tab），工作表名稱格式為 `YYYY-MM`（例如 `2026-03`）。最新月份的工作表會自動排在最左邊，舊月份依序往右排列。每月第一筆紀錄寫入時會自動建立該月的工作表，並套用標準格式（欄位標題、凍結標頭列、自訂欄寬、固定列高 21px、篩選器）。

#### 記錄欄位

每次查詢會記錄以下 15 個欄位：
- 時間戳記
- 問題
- 回答
- 語言
- 模型名稱
- Session ID（前端提供，用於追蹤對話；若未提供則記錄 "N/A"）
- 對話歷史（JSON 格式，記錄之前的對話內容，不包含本次問答）
- 回應時間(秒)
- 來源內容
- 來源數量
- 狀態
- Input Tokens（LLM 輸入 token 數量）
- Output Tokens（LLM 輸出 token 數量）
- 互動管道（web / telegram，記錄使用者透過哪個管道互動）
- 嵌入站台（泡泡 widget 的 `data-scope`；一般網頁與 Telegram 為空白）

#### 設定步驟

##### 1. 建立 Google Cloud Project

1. 前往 [Google Cloud Console](https://console.cloud.google.com/)
2. 點擊「新增專案」
3. 輸入專案名稱（例如：`AS-FAQ-Analytics`）
4. **重要**：如果您有組織帳號，請選擇組織作為位置（避免個人離職影響服務）
5. 點擊「建立」

##### 2. 啟用 Google Sheets API

1. 在左側選單選擇「API 和服務」→「程式庫」
2. 搜尋「Google Sheets API」
3. 點擊並「啟用」
4. 同樣啟用「Google Drive API」

##### 3. 建立 Service Account

1. 前往「API 和服務」→「憑證」
2. 點擊「建立憑證」→「服務帳戶」
3. 填寫資訊：
   - 服務帳戶名稱：`AS-FAQ-Logger`
   - 服務帳戶 ID：自動產生
   - 說明：用於記錄 FAQ 系統使用紀錄
4. 點擊「建立並繼續」
5. 角色可以不設定（使用 Sheet 層級權限）
6. 點擊「完成」

##### 4. 下載憑證 JSON

1. 在「憑證」頁面找到剛建立的服務帳戶
2. 點擊服務帳戶的 email（格式：`xxx@xxx.iam.gserviceaccount.com`）
3. 切換到「金鑰」分頁
4. 點擊「新增金鑰」→「建立新的金鑰」
5. 選擇「JSON」格式
6. 下載 JSON 檔案並妥善保存

⚠️ **重要**：請勿將此 JSON 檔案上傳到 Git 或公開位置！

##### 5. 建立 Google Sheet

1. 前往 [Google Sheets](https://sheets.google.com/)
2. 建立新試算表
3. 命名試算表（例如：`AS-FAQ 使用紀錄`）
4. 欄位標題會在每月工作表建立時自動寫入，**不需要手動設定**

##### 6. 分享 Sheet 給 Service Account

1. 點擊右上角「共用」按鈕
2. 從下載的 JSON 檔案中找到 `client_email` 欄位值
   - 格式類似：`as-faq-logger@your-project.iam.gserviceaccount.com`
3. 將此 email 貼到共用對話框中
4. 給予「編輯者」權限
5. **取消勾選**「通知使用者」（Service Account 無法收信）
6. 點擊「共用」

##### 7. 取得 Sheet ID

從 Google Sheet 的網址中複製 Sheet ID：
```
https://docs.google.com/spreadsheets/d/{這裡就是SHEET_ID}/edit
```

##### 8. 設定環境變數

編輯 `.env` 檔案，加入以下設定：

```bash
# 啟用 Analytics
ENABLE_ANALYTICS=true

# Service Account 憑證（將整個 JSON 檔案內容轉成單行字串）
GOOGLE_CREDENTIALS_JSON='{"type":"service_account","project_id":"your-project-id",...完整JSON內容...}'

# Google Sheet ID
GOOGLE_SHEET_ID=你的Sheet_ID
```

**如何轉換 JSON 為單行字串：**
- Linux/Mac: `cat credentials.json | jq -c`
- 或手動移除所有換行符號

##### 9. 重新啟動 API

```bash
# CLI
uvicorn api:app --reload --host 0.0.0.0 --port 8000

# Docker（`restart` 不會重新讀取 .env，請用 up -d | `restart` does not reload .env)
sudo docker compose up -d
```

##### 10. 測試

發送一個測試請求到 `/ask` endpoint，檢查 Google Sheet 是否出現新的一列資料。

#### 停用 Analytics

若要停用，只需在 `.env` 中設定：
```bash
ENABLE_ANALYTICS=false
```

---

### English

This system supports automatic logging of usage records to Google Sheets for tracking and analysis. This feature is **disabled by default** and must be manually enabled.

Logs are automatically separated into monthly worksheets (sheet tabs) named `YYYY-MM` (e.g., `2026-03`). The most recent month's worksheet is always positioned as the leftmost tab, with older months to the right. A new worksheet is automatically created on the first log entry of each month, with standard formatting applied (column headers, frozen header row, custom column widths, fixed row height 21px, basic filter).

#### Recorded Fields

Each query records 15 fields:
- Timestamp
- Query
- Answer
- Language
- Model Name
- Session ID (provided by frontend for tracking conversations; "N/A" if not provided)
- Chat History (JSON format, containing previous conversation exchanges, excludes current query/answer)
- Response Time (seconds)
- Source Content
- Source Count
- Status
- Input Tokens (LLM input token count)
- Output Tokens (LLM output token count)
- Channel (web / telegram, records which channel the user interacted through)
- Embedding site (`data-scope` of the chat widget; empty for the full page and Telegram)

#### Setup Steps

##### 1. Create Google Cloud Project

1. Go to [Google Cloud Console](https://console.cloud.google.com/)
2. Click "New Project"
3. Enter project name (e.g., `AS-FAQ-Analytics`)
4. **Important**: If you have an organization account, select organization as location (prevents issues from staff turnover)
5. Click "Create"

##### 2. Enable Google Sheets API

1. Select "APIs & Services" → "Library" from the left menu
2. Search for "Google Sheets API"
3. Click and "Enable"
4. Also enable "Google Drive API"

##### 3. Create Service Account

1. Go to "APIs & Services" → "Credentials"
2. Click "Create Credentials" → "Service Account"
3. Fill in the information:
   - Service account name: `AS-FAQ-Logger`
   - Service account ID: auto-generated
   - Description: For logging FAQ system usage
4. Click "Create and Continue"
5. Role can be left unset (using Sheet-level permissions)
6. Click "Done"

##### 4. Download Credentials JSON

1. Find the newly created service account in the "Credentials" page
2. Click the service account email (format: `xxx@xxx.iam.gserviceaccount.com`)
3. Switch to "Keys" tab
4. Click "Add Key" → "Create new key"
5. Select "JSON" format
6. Download the JSON file and store it securely

⚠️ **Important**: Do NOT upload this JSON file to Git or any public location!

##### 5. Create Google Sheet

1. Go to [Google Sheets](https://sheets.google.com/)
2. Create a new spreadsheet
3. Name the spreadsheet (e.g., `AS-FAQ Usage Logs`)
4. Column headers are automatically created when each monthly worksheet is generated — **no manual setup needed**

##### 6. Share Sheet with Service Account

1. Click "Share" button in the top right
2. Find the `client_email` field value from the downloaded JSON file
   - Format: `as-faq-logger@your-project.iam.gserviceaccount.com`
3. Paste this email into the share dialog
4. Grant "Editor" permission
5. **Uncheck** "Notify people" (Service Accounts cannot receive emails)
6. Click "Share"

##### 7. Get Sheet ID

Copy the Sheet ID from your Google Sheet URL:
```
https://docs.google.com/spreadsheets/d/{THIS_IS_THE_SHEET_ID}/edit
```

##### 8. Configure Environment Variables

Edit the `.env` file and add:

```bash
# Enable Analytics
ENABLE_ANALYTICS=true

# Service Account credentials (convert entire JSON file to single-line string)
GOOGLE_CREDENTIALS_JSON='{"type":"service_account","project_id":"your-project-id",...full JSON content...}'

# Google Sheet ID
GOOGLE_SHEET_ID=your_sheet_id
```

**How to convert JSON to single-line string:**
- Linux/Mac: `cat credentials.json | jq -c`
- Or manually remove all line breaks

##### 9. Restart API

```bash
# CLI
uvicorn api:app --reload --host 0.0.0.0 --port 8000

# Docker（`restart` 不會重新讀取 .env，請用 up -d | `restart` does not reload .env)
sudo docker compose up -d
```

##### 10. Test

Send a test request to the `/ask` endpoint and check if a new row appears in your Google Sheet.

#### Disable Analytics

To disable, simply set in `.env`:
```bash
ENABLE_ANALYTICS=false
```

---

## 使用 | Usage

### 繁體中文

可以透過 Postman 或 curl 等開發工具連線到 API：

```bash
curl --location 'http://127.0.0.1:8000/ask' \
--header 'Content-Type: application/json' \
--data '{
   "question": "請問如何申請VPN?"
}'

# Streaming (SSE)
curl --location 'http://127.0.0.1:8000/ask/stream' \
--header 'Content-Type: application/json' \
--data '{
   "question": "請問如何申請VPN?"
}'

```

### English

You can use Postman, curl, or similar tools to connect to the API:

```bash
curl --location 'http://127.0.0.1:8000/ask' \
--header 'Content-Type: application/json' \
--data '{
   "question": "How do I apply for a VPN?"
}'

# Streaming (SSE)
curl --location 'http://127.0.0.1:8000/ask/stream' \
--header 'Content-Type: application/json' \
--data '{
   "question": "How do I apply for a VPN?"
}'

```

---

## 預設 Port | Default Port

- **使用原始碼安裝 | Installing with Source Code**: 8000
- **Docker compose**: 4000（上面的範例網址請把 8000 改成 4000 | use 4000 instead of 8000 in the examples above）

所有端點的說明見 [api.md](api.md) | See [api.md](api.md) for all endpoints

---

## Acknowledgements

**繁體中文**  

本專案的原始版本為 [彭康軒](https://github.com/MKE0108) 先生於中央研究院資訊科學所擔任研究助理時完成撰寫 (2024/10)，特此致謝。

**English**  

The original version of this project was authored by Mr. [Kang-Syuan Peng](https://github.com/MKE0108) during his internship as a research assistant the Institute of Information Science, Academia Sinica (2024/10). We would like to express our gratitude.
