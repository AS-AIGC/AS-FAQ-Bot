# API 說明文件

本文件說明 AS-FAQ-RAG 的所有 API 端點。原始碼安裝的預設埠是 `8000`，Docker compose 是 `4000`。

## 問答

### 請求欄位

`POST /ask` 與 `POST /ask/stream` 使用相同的 JSON 請求主體：

| 欄位 | 必填 | 說明 |
|------|------|------|
| `question` | 是 | 使用者的問題 |
| `chat_history` | 否 | 先前的對話，格式為 `[{"User": "...", "Assistant": "..."}]`。把上一次回應的 `chat_history` 原樣帶回即可延續對話 |
| `session_id` | 否 | 對話識別碼，只用於使用紀錄 |
| `source` | 否 | 互動管道（例如 `web`、`telegram`），只用於使用紀錄 |
| `scope` | 否 | 嵌入站台標記，只用於使用紀錄。限英數、`_`、`-`，需以英數開頭，最長 64 字元；不合法時視為空白 |

沒有提供 `question` 時，兩個端點都回傳 `200` 與 `{"error": "Question not provided"}`。

### 1. 提出問題（一次回傳完整答案）

- **端點:** `POST /ask`
- **回應:** `200 OK`，JSON 物件。
  ```json
  {
    "answer": "問題的答案。",
    "sources": ["source1", "source2"],
    "chat_history": [{"User": "你的問題", "Assistant": "問題的答案。"}]
  }
  ```
  - 啟用 Agentic RAG 時，可能多一個 `meta` 物件。
  - 處理時發生錯誤：`{"error": "An internal error has occurred!"}`。因為回應已經開始送出，HTTP 狀態碼仍可能是 `200`，請以有沒有 `error` 欄位判斷。

### 2. 提出問題（串流）

- **端點:** `POST /ask/stream`
- **回應:** `200 OK`，`text/event-stream`（SSE）。每個事件是一行 `data: {JSON}`，以 `type` 區分：

  | `type` | 其他欄位 | 說明 |
  |--------|----------|------|
  | `status` | `zh`、`en` | 目前的處理步驟，可顯示給使用者 |
  | `sources` | `sources` | 找到的參考資料 |
  | `chunk` | `content` | 一小段答案，依序接起來 |
  | `done` | `answer`、`chat_history`、`token_usage` | 完整答案。啟用 Agentic RAG 時可能多 `sources`（實際引用的資料）與 `meta` |
  | `error` | `content` | 錯誤訊息 |

## 狀態與設定

### 3. 健康狀態

- **端點:** `GET /health`
- **回應:**

  | HTTP | 內容 | 意思 |
  |------|------|------|
  | `200` | `{"status": "ok", "initialized": true}` | 可以正常回答 |
  | `200` | `{"status": "initializing", "initialized": false}` | 正在下載模型或建立索引，第一次可能要數分鐘 |
  | `503` | `{"status": "error", "initialized": false}` | 初始化失敗，不會自己恢復。原因只寫在服務端 log |

### 4. 獲取嵌入模型資訊

- **端點:** `GET /api/rag/embedding-info`
- **說明:** 獲取當前使用的嵌入模型名稱與語料版本資訊（供 eval 對帳資料版本）。
- **回應:** `200 OK`
  ```json
  {
    "embedding_model": "model-name",
    "faq_data_commit": "3c4dcf8...",
    "index_built_from_commit": "3c4dcf8...",
    "data_updated_at": "2026-07-01T10:10:00+08:00"
  }
  ```
  - `faq_data_commit`: `FAQ_data/` git clone 的 HEAD commit hash（語料上游版本）。無 clone 時為 `null`（clone 通常僅存在於啟用 auto-update 的 instance）。clone 存在但 auto-update 已停用時，仍回報「上次同步的上游 commit」，可能與實際 CSV 內容脫鉤——請以 `data_updated_at` 交叉對帳。
  - `index_built_from_commit`: 向量索引**建置當時**的 FAQ_data clone HEAD（讀 index sidecar）。與 `faq_data_commit` 不一致＝索引落後語料（例如重建進行中）。`null` 表示未知：無 sidecar、舊版 sidecar 無此欄位、或建置來源不可考（legacy index）。
  - `data_updated_at`: 向量資料庫檔案（`vector_database.bin`）的 mtime，ISO 8601 含時區。檔案尚未建立時為 `null`。

### 5. 獲取大型語言模型 (LLM) 供應商資訊

- **端點:** `GET /api/rag/llm-info`
- **回應:** `200 OK`
  ```json
  {"llm_provider": "provider-name"}
  ```

### 6. 獲取 Agentic RAG 設定

- **端點:** `GET /api/rag/agentic-info`
- **回應:** `200 OK`
  ```json
  {
    "agentic_mode": false,
    "max_retrieval_iterations": 2,
    "max_fanout_queries": 4,
    "max_context_chunks": 8,
    "fast_llm_provider": "ollama",
    "fast_llm_model": null
  }
  ```
