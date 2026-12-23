# API 說明文件

本文件為現有 API 端點提供說明。

## 端點

### 1. 提出問題

- **端點:** `POST /ask`
- **說明:** 此端點接收使用者的問題，並以串流方式回傳答案及相關來源。
- **請求主體 (Request Body):**
  ```json
  {
    "question": "你的問題"
  }
  ```
- **回應 (Responses):**
  - `200 OK`: 以串流方式回傳 JSON 回應。串流將產生 JSON 物件。
    - **成功物件:**
      ```json
      {"answer": "問題的答案。", "sources": ["source1", "source2"]}
      ```
    - **錯誤物件:**
      ```json
      {"error": "發生內部錯誤！"}
      ```
  - `400 Bad Request`: 如果請求主體中未提供問題。
    ```json
    {"error": "Question not provided"}
    ```
  - `500 Internal Server Error`: 如果伺服器發生錯誤。

### 2. 獲取嵌入模型資訊

- **端點:** `GET /api/rag/embedding-info`
- **說明:** 獲取當前使用的嵌入模型名稱與語料版本資訊（供 eval 對帳資料版本）。
- **回應 (Responses):**
  - `200 OK`:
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

### 3. 獲取大型語言模型 (LLM) 供應商資訊

- **端點:** `GET /api/rag/llm-info`
- **說明:** 獲取當前使用的大型語言模型 (LLM) 供應商名稱。
- **回應 (Responses):**
  - `200 OK`:
    ```json
    {
      "llm_provider": "provider-name"
    }
    ``` 