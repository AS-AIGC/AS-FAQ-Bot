from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from typing import AsyncGenerator, NamedTuple, Optional
import json
import logging
import os
import re
import time
from utils.respond import SearchQASystem, CONFIG, LLMProvider
from utils.analytics import get_analytics_service
from utils.data_version import (get_faq_data_commit, get_data_updated_at,
                                get_index_built_from_commit)

CORS_ALLOWED_ORIGINS = os.getenv("CORS_ALLOWED_ORIGINS", "*")

app = FastAPI()

# Configure logging
logging.basicConfig(
    level=logging.ERROR,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Add CORS middleware
cors_origins = [
    o.strip() for o in CORS_ALLOWED_ORIGINS.split(",") if o.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins or ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Initialize the Search and QA System
qa_system = SearchQASystem()

# Initialize Analytics Service
analytics_service = None


@app.on_event("startup")
async def startup_event():
    """Initialize services on startup."""
    global analytics_service
    analytics_service = get_analytics_service()


class RequestParams(NamedTuple):
    query: str
    chat_history: list
    session_id: Optional[str]
    source: str
    scope: str


# scope 僅允許安全字元，長度上限 64：首字元限英數，其後可含英數/底線/連字號。
# 首字元刻意排除 - _（以及全程排除的 = + @）——這四個是 Google Sheets / CSV 公式
# 注入的觸發字元；只要不讓值「以」它們開頭，USER_ENTERED 寫入時就不會被當公式求值。
# 合法 scope key（its / its-1 / dgbas）皆以英數開頭,不受影響。
_SCOPE_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")


def _sanitize_scope(raw) -> str:
    """Validate the embedding-site scope tag, returning "" if invalid.

    /ask is directly reachable and may bypass the frontend proxy whitelist, so
    the backend must validate independently: scope is written to Google Sheets
    with value_input_option="USER_ENTERED", and an unvalidated value beginning
    with = / + / - / @ would be interpreted as a spreadsheet formula (formula
    injection). Length capping alone does not prevent this — char-set matters.
    """
    s = str(raw or "").strip()
    return s if _SCOPE_PATTERN.match(s) else ""


def _extract_request_params(data: dict) -> RequestParams:
    """Extract common parameters from request JSON body."""
    return RequestParams(
        query=data.get("question", ""),
        chat_history=data.get("chat_history", []),
        session_id=data.get("session_id"),
        source=data.get("source", "unknown"),
        # scope: embedding-site/department tag for analytics. v1 does NOT use it
        # to filter retrieval (all sites answer from the full corpus); it is only
        # recorded for per-site usage analytics. Validated against a safe char
        # whitelist (see _sanitize_scope) since /ask is directly reachable.
        # Empty when absent (full-page site, Telegram) for backward compat.
        scope=_sanitize_scope(data.get("scope", "")),
    )


def _detect_answer_language(text: str) -> str:
    """Detect if answer text contains Chinese characters."""
    if any('\u4e00' <= c <= '\u9fff' for c in text):
        return "zh"
    return "en"


async def _log_analytics(
    query: str,
    answer: str,
    language: str,
    session_id: str | None,
    chat_history: list,
    response_time: float,
    sources: list,
    token_usage: dict,
    status: str,
    source: str,
    scope: str = "",
) -> None:
    """Log query analytics if analytics service is available."""
    if not analytics_service:
        return
    try:
        model_name = qa_system.get_current_model_name()
        await analytics_service.log_query(
            query=query,
            answer=answer,
            language=language,
            model_name=model_name,
            session_id=session_id or "N/A",
            chat_history=chat_history,
            response_time=response_time,
            sources=sources,
            input_tokens=token_usage.get("input_tokens", 0),
            output_tokens=token_usage.get("output_tokens", 0),
            status=status,
            source=source,
            scope=scope,
        )
    except Exception as analytics_error:
        logger.warning(f"Failed to log analytics: {analytics_error}")


async def generate_response(
    query: str,
    chat_history: list[dict],
    session_id: str = None,
    source: str = "unknown",
    scope: str = "",
) -> AsyncGenerator[str, None]:
    """
    Async generator function that returns complete response at once.

    Args:
        query: User's question.
        chat_history: Conversation history (context caching).
        session_id: Optional session ID for tracking user conversations.

    Yields:
        Complete response as JSON.
    """
    start_time = time.time()
    answer = ""
    sources = []
    token_usage = {"input_tokens": 0, "output_tokens": 0}
    status = "success"
    language = "unknown"

    # Save original chat_history before it gets modified by search_and_answer
    original_chat_history = chat_history.copy()

    try:
        answer, sources, token_usage = await qa_system.search_and_answer(query, chat_history)
        language = _detect_answer_language(answer)
        payload = {"answer": answer, "sources": sources, "chat_history": chat_history}
        # Agentic RAG：附加可選 meta 欄位（vanilla 路徑為 None，不附加）
        meta = getattr(qa_system, "last_agentic_meta", None)
        if isinstance(meta, dict):
            payload["meta"] = meta
        yield json.dumps(payload)

    except Exception as e:
        logger.error("An error occurred: %s", str(e))
        status = "error"
        answer = "An internal error has occurred!"
        yield json.dumps({"error": answer})
        raise HTTPException(status_code=500, detail="Internal Server Error")

    finally:
        response_time = time.time() - start_time
        await _log_analytics(
            query, answer, language, session_id, original_chat_history,
            response_time, sources, token_usage, status, source, scope,
        )


async def stream_response(
    query: str,
    chat_history: list[dict],
    session_id: str = None,
    source: str = "unknown",
    scope: str = "",
) -> AsyncGenerator[str, None]:
    """
    Async generator function for token-by-token streaming response using SSE format.

    Args:
        query: User's question.
        chat_history: Conversation history (context caching).
        session_id: Optional session ID for tracking user conversations.

    Yields:
        SSE formatted chunks of the generated response.
    """
    start_time = time.time()
    full_answer = ""
    sources = []
    token_usage = {"input_tokens": 0, "output_tokens": 0}
    status = "success"
    language = "unknown"

    # Save original chat_history before it gets modified
    original_chat_history = chat_history.copy()

    try:
        async for data in qa_system.search_and_answer_stream(query, chat_history):
            if data["type"] == "status":
                yield f"data: {json.dumps({'type': 'status', 'zh': data['zh'], 'en': data['en']})}\n\n"
            elif data["type"] == "sources":
                sources = data["content"]
                yield f"data: {json.dumps({'type': 'sources', 'sources': data['content']})}\n\n"
            elif data["type"] == "chunk":
                yield f"data: {json.dumps({'type': 'chunk', 'content': data['content']})}\n\n"
            elif data["type"] == "done":
                full_answer = data["answer"]
                token_usage = data.get("token_usage", {"input_tokens": 0, "output_tokens": 0})
                done_payload = {
                    'type': 'done',
                    'answer': data['answer'],
                    'chat_history': data['chat_history'],
                    'token_usage': token_usage,
                }
                # Agentic RAG：done 事件附實際引用的 sources（analytics 以此為準）與 meta
                if isinstance(data.get("sources"), list):
                    sources = data["sources"]
                    done_payload["sources"] = data["sources"]
                if isinstance(data.get("meta"), dict):
                    done_payload["meta"] = data["meta"]
                yield f"data: {json.dumps(done_payload)}\n\n"
            elif data["type"] == "error":
                status = "error"
                yield f"data: {json.dumps({'type': 'error', 'content': data['content']})}\n\n"
    except Exception as e:
        logger.error("An error occurred during streaming: %s", str(e))
        status = "error"
        full_answer = "An internal error has occurred!"
        yield f"data: {json.dumps({'type': 'error', 'content': 'An internal error has occurred!'})}\n\n"
        return

    finally:
        response_time = time.time() - start_time
        if full_answer:
            language = _detect_answer_language(full_answer)
        await _log_analytics(
            query, full_answer, language, session_id, original_chat_history,
            response_time, sources, token_usage, status, source, scope,
        )


@app.post("/ask")
async def ask_question(request: Request):
    """
    API endpoint to handle user questions (returns complete response).

    Args:
        request: HTTP request object containing the user's question.

    Returns:
        StreamingResponse: Response containing the answer and sources.
    """
    data = await request.json()
    query, chat_history, session_id, source, scope = _extract_request_params(data)

    if not query:
        return {"error": "Question not provided"}

    return StreamingResponse(
        generate_response(query, chat_history, session_id, source, scope),
        media_type="application/json",
    )


@app.post("/ask/stream")
async def ask_question_stream(request: Request):
    """
    API endpoint for token-by-token streaming responses using SSE.

    Args:
        request: HTTP request object containing the user's question.

    Returns:
        StreamingResponse: SSE formatted stream with chunks, sources, and completion signal.

    Response format (SSE):
        - type: "sources" - Contains relevant source documents
        - type: "chunk" - Contains a text chunk of the answer
        - type: "done" - Signals completion with full answer and updated chat_history
        - type: "error" - Contains error message if any
    """
    data = await request.json()
    query, chat_history, session_id, source, scope = _extract_request_params(data)

    if not query:
        return {"error": "Question not provided"}

    return StreamingResponse(
        stream_response(query, chat_history, session_id, source, scope),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
        },
    )


@app.get("/health")
def health_check():
    """
    服務健康狀態，供 CI smoke test、容器 healthcheck 與人工排查使用。

    初始化在背景執行緒進行，FastAPI 起來不代表系統可用；其他 metadata 端點
    （如 /api/rag/llm-info）只讀 CONFIG，初始化死掉也回 200，看不出異常。

    Returns:
        - 200 {"status": "ok"}            初始化完成，可正常回答
        - 200 {"status": "initializing"}  初始化進行中（首次建索引/下載模型可達數分鐘）
        - 503 {"status": "error"}
          初始化已失敗且不會自行恢復（如 gated 模型未設 HF_TOKEN）。
          沒有這個狀態時，這類失敗只會讓每題回「資料庫載入中」，
          從外部看與慢速建索引無法區分。
          失敗原因（init_error）只寫入服務端 log（uvicorn 終端 /
          docker compose logs api），不放進 response body——原始例外
          可能含內部路徑等細節，不該暴露給任何能連到此埠的人。
    """
    if getattr(qa_system, "init_error", None):
        return JSONResponse(
            status_code=503,
            content={"status": "error", "initialized": False},
        )
    if not qa_system.is_initialized:
        return {"status": "initializing", "initialized": False}
    return {"status": "ok", "initialized": True}


@app.get("/api/rag/embedding-info")
def get_embedding_info():
    """
    API endpoint to get the current embedding model information.

    除模型名外，一併回報語料版本（faq_data_commit / data_updated_at），
    讓 eval run header 自動帶上可對帳的資料版本——兩側語料快照不同時，
    命中率差距才不會被誤判為 embedding 能力差異。
    index_built_from_commit 進一步回報「這個索引是用哪版語料建的」
    （讀 index sidecar）：與 faq_data_commit 不一致＝索引落後語料（重建中），
    消費端可直接判讀，不必從 mtime 推斷。
    欄位為 additive，既有消費者（如前端純透傳 proxy）不受影響。

    Returns:
        dict: embedding_model 模型名；
              faq_data_commit FAQ_data clone 的 HEAD hash（無 clone 為 null）；
              index_built_from_commit 索引建置當時的 clone HEAD
              （無 sidecar、舊 sidecar 或不可考為 null）；
              data_updated_at 向量資料庫檔案 mtime（ISO 8601，不存在為 null）。
    """
    return {
        "embedding_model": CONFIG["VECTOR_MODEL"],
        "faq_data_commit": get_faq_data_commit(),
        "index_built_from_commit": get_index_built_from_commit(CONFIG["VECTOR_DB_PATH"]),
        "data_updated_at": get_data_updated_at(CONFIG["VECTOR_DB_PATH"]),
    }


@app.get("/api/rag/llm-info")
def get_llm_info():
    """
    API endpoint to get the current LLM provider information.

    Returns:
        dict: A dictionary containing the LLM provider name.
    """
    return {"llm_provider": CONFIG["DEFAULT_LLM_PROVIDER"].value}


@app.get("/api/rag/agentic-info")
def get_agentic_info():
    """
    API endpoint to get the current Agentic RAG configuration.

    Returns:
        dict: Agentic RAG settings (mode, iteration limits, fast LLM info).
    """
    return {
        "agentic_mode": CONFIG["AGENTIC_MODE"],
        "max_retrieval_iterations": CONFIG["MAX_RETRIEVAL_ITERATIONS"],
        "max_fanout_queries": CONFIG["MAX_FANOUT_QUERIES"],
        "max_context_chunks": CONFIG["MAX_CONTEXT_CHUNKS"],
        "fast_llm_provider": CONFIG["FAST_LLM_PROVIDER"] or CONFIG["DEFAULT_LLM_PROVIDER"].value,
        "fast_llm_model": CONFIG["FAST_LLM_MODEL"] or None,
    }
