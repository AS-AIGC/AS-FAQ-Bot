"""
Search and QA System
This module implements a vector search-based QA system using FAISS for similarity search,
combined with multiple LLM providers for text generation and translation.
"""

import yaml

try:
    with open("config/prompts/prompts.yaml", 'r', encoding='utf-8') as f:
        prompts = yaml.safe_load(f)
    SYSTEM_PROMPT = prompts["SYSTEM_PROMPT"]
    TRANSLATION_PROMPT = prompts["TRANSLATION_PROMPT"]
    LANGUAGE_DETECTION_PROMPT = prompts["LANGUAGE_DETECTION_PROMPT"]
    QA_PROMPT = prompts["QA_PROMPT"]
    QA_PROMPT_EN = prompts["QA_PROMPT_EN"]
except Exception as e:
    print(f"Error loading prompts from YAML: {e}")
    SYSTEM_PROMPT = "You are a helpful assistant."
    TRANSLATION_PROMPT = "Translate to English: {text}"
    LANGUAGE_DETECTION_PROMPT = "Task: Detect the language of the following text: {query} If the text is Chinese, reply '台灣繁體中文'. If the text is in any other language, reply 'english'. Only reply with the language code."
    QA_PROMPT = "對話歷史：{previous_chat} 這是和這個問題可能相關的背景知識: {context} 使用者的問題: {query}，以 {lang} 回覆"
    QA_PROMPT_EN = "Conversation History: {previous_chat} Background Knowledge: {context} USER's QUESTION: {query} , response in {lang}"

try:
    with open("config/prompts/hyde.yaml", 'r', encoding='utf-8') as f:
        hyde_config = yaml.safe_load(f)
    HYDE_PROMPT = hyde_config["HYDE_PROMPT"]
    HYDE_PROMPT_EN = hyde_config["HYDE_PROMPT_EN"]
    HYDE_STATUS_MESSAGES = hyde_config["STATUS_MESSAGES"]
except Exception as e:
    print(f"Error loading HyDE prompts from YAML: {e}")
    HYDE_PROMPT = "根據以下問題，撰寫一段可能的答案段落（約50-100字）。問題：{query}\n假設性答案："
    HYDE_PROMPT_EN = "Based on the following question, write a short hypothetical answer paragraph (about 50-100 words). Question: {query}\nHypothetical answer:"
    HYDE_STATUS_MESSAGES = {
        "analyzing": {"zh": "正在分析您的問題", "en": "Analyzing your question"},
        "generating_hypothesis": {"zh": "正在生成假設答案以最佳化搜尋", "en": "Generating hypothetical answer to optimize search"},
        "searching": {"zh": "正在搜尋相關知識", "en": "Searching for relevant knowledge"},
        "generating": {"zh": "正在生成回答", "en": "Generating response"},
        "no_results": {"zh": "未找到高度相關的結果，嘗試以一般知識回答", "en": "No highly relevant results found, attempting to answer with general knowledge"},
    }

import contextlib
import functools
import os
from dataclasses import dataclass
from dotenv import load_dotenv
import csv
import logging
from typing import List, Dict, Tuple, Optional
from enum import Enum
import json
import shutil
import tempfile
from google import genai
from google.genai import types
import openai
from groq import Groq
import httpx
from sentence_transformers import SentenceTransformer, CrossEncoder
import faiss
import numpy as np
import asyncio
import concurrent.futures
import contextvars
import threading
import time

from utils.data_version import get_faq_data_commit
from utils.lang import detect_language_by_rule


def _clean_contact(value) -> str:
    """承辦窗口欄位正規化：None / NaN / 空白 / `N/A` 一律回空字串。"""
    text = "" if value is None else str(value).strip()
    return "" if text.upper() in ("", "N/A", "NAN") else text


@dataclass
class _DbState:
    """Holds vector DB data and index as a single unit for atomic swap."""
    data: list
    index: object  # faiss.Index or None (Optional[faiss.Index] not importable at type-check time)


# Global Configuration
class LLMProvider(Enum):
    GEMINI = "gemini"
    OPENAI = "openai"
    OLLAMA = "ollama"
    GROQ = "groq"
    WEBUI = "webui"

# 從字串轉換成 LLMProvider 枚舉的函數
def get_llm_provider(provider_str: str) -> LLMProvider:
    """
    根據環境變數中的字串值轉換成 LLMProvider 枚舉
    
    Args:
        provider_str: 提供者名稱字串
        
    Returns:
        LLMProvider 枚舉值
    """
    provider_map = {
        "gemini": LLMProvider.GEMINI,
        "openai": LLMProvider.OPENAI,
        "ollama": LLMProvider.OLLAMA,
        "groq": LLMProvider.GROQ,
        "webui": LLMProvider.WEBUI,
    }
    
    return provider_map.get(provider_str.lower(), LLMProvider.OLLAMA)

# Global Variables
load_dotenv(dotenv_path=os.path.join(os.getcwd(), ".env"))
CONFIG = {
    # File Paths
    "CSV_PATH": os.getenv("CSV_PATH", "combined_context_en.csv"),
    "VECTOR_DB_PATH": os.getenv("VECTOR_DB_PATH", "vector_database.bin"),
    
    # Default Provider - 從環境變數讀取，預設為 Ollama
    "DEFAULT_LLM_PROVIDER": get_llm_provider(os.getenv("DEFAULT_LLM_PROVIDER", "ollama")),
    
    # API Keys and Endpoints
    "GOOGLE_API_KEY": os.getenv("GOOGLE_API_KEY", ""),
    "OPENAI_API_KEY": os.getenv("OPENAI_API_KEY", ""),
    "GROQ_API_KEY": os.getenv("GROQ_API_KEY", ""),
    "WEBUI_API_KEY": os.getenv("WEBUI_API_KEY", ""),
    "OLLAMA_BASE_URL": os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
    "WEBUI_BASE_URL": os.getenv("WEBUI_BASE_URL", "http://localhost:8000"),
    # OpenAI 相容端點（如 vLLM）：留空時 SDK 用官方 https://api.openai.com/v1
    "OPENAI_BASE_URL": os.getenv("OPENAI_BASE_URL", ""),
    
    # Model Configuration
    "GEMINI_MODEL": os.getenv("GEMINI_MODEL", "gemini-2.0-flash-001"),
    "OPENAI_MODEL": os.getenv("OPENAI_MODEL", "gpt-4-turbo-preview"),
    "GROQ_MODEL": os.getenv("GROQ_MODEL","mixtral-8x7b-32768"),
    "OLLAMA_MODEL": os.getenv("OLLAMA_MODEL", "llama3.2-vision:latest"),
    "WEBUI_MODEL": os.getenv("WEBUI_MODEL", "llama3.2-vision:latest"),
    
    # Vector Search Configuration
    "VECTOR_MODEL": os.getenv("VECTOR_MODEL", "multi-qa-mpnet-base-dot-v1"),
    # Embedding prompt 策略：不同 embedding 家族用不同的 query/document 前綴慣例。
    #   e5    — E5 家族：查詢加 "query: "、文件加 "passage: " 前綴（現行行為）
    #   gemma — EmbeddingGemma 家族（含 TAIDE 微調版）：用 sentence-transformers>=5
    #           的 encode_query / encode_document（模型自帶 prompt，不可手動加 e5 前綴）
    #   none  — 不加任何前綴
    #   auto（預設）— 依 VECTOR_MODEL 名稱推斷：含 "gemma"→gemma，其餘→e5
    #           （維持現狀：e5 與其他模型過去皆套用 e5 前綴）
    # 無法辨識的值一律當 auto 處理，並在啟動時記一筆 warning（見下方驗證）。
    # strip：CI variable 貼上時可能帶前後空白，"none " 若不修剪會靜默落入 auto 推斷。
    "EMBEDDING_PROMPT_STYLE": os.getenv("EMBEDDING_PROMPT_STYLE", "auto").strip().lower(),
    "TOP_K_RESULTS": int(os.getenv("TOP_K_RESULTS", "5")),

    # chat history 最多要傳入最近幾輪的對話歷史紀錄到 Prompt
    "MAX_HISTORY_ROUND": int(os.getenv("MAX_HISTORY_ROUND", "2")),
    
    # Debug Mode
    "DEBUG_MODE": os.getenv("DEBUG_MODE", "false").lower() == "true",

    # LLM Request Timeout (seconds) - applies to httpx calls (Ollama, WebUI)
    "LLM_REQUEST_TIMEOUT": int(os.getenv("LLM_REQUEST_TIMEOUT", "120")),

    # HyDE Configuration
    "ENABLE_HYDE": os.getenv("ENABLE_HYDE", "true").lower() == "true",

    # Reranker Configuration
    "ENABLE_RERANKER": os.getenv("ENABLE_RERANKER", "true").lower() == "true",
    "RERANKER_MODEL": os.getenv("RERANKER_MODEL", "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"),
    # Reranker score threshold: results below this are filtered before passing to LLM.
    # Cross-Encoder scores are raw logits (unbounded).
    # Default -2.1: benchmark-validated with mmarco-mMiniLMv2-L12-H384-v1 (40% irrelevant filtered, 0 false negatives).
    # Re-benchmark if switching reranker models.
    "RERANKER_THRESHOLD": float(os.getenv("RERANKER_THRESHOLD", "-2.1")),

    # ===== Agentic RAG =====
    # 總開關：false 時完全走現行 vanilla 流程（灰度上線 / A-B 測試用）
    "AGENTIC_MODE": os.getenv("AGENTIC_MODE", "false").lower() == "true",
    # 檢索迭代上限（含第一輪；FAQ 場景建議 2，最大不要超過 3）
    "MAX_RETRIEVAL_ITERATIONS": int(os.getenv("MAX_RETRIEVAL_ITERATIONS", "2")),
    # 每輪扇出查詢數上限 / 進入 prompt 的 chunk 總數上限
    "MAX_FANOUT_QUERIES": int(os.getenv("MAX_FANOUT_QUERIES", "4")),
    "MAX_CONTEXT_CHUNKS": int(os.getenv("MAX_CONTEXT_CHUNKS", "8")),
    # 輔助 agent（triage / rewrite / sufficiency）用的快速模型；
    # 未設定時 fallback 用 DEFAULT_LLM_PROVIDER / 該 provider 預設模型
    "FAST_LLM_PROVIDER": os.getenv("FAST_LLM_PROVIDER", ""),
    "FAST_LLM_MODEL": os.getenv("FAST_LLM_MODEL", ""),
}

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# 合法的 embedding prompt 策略。EMBEDDING_PROMPT_STYLE 只在啟動時從環境讀一次，
# 故在此驗證一次即可：無法辨識的值（如 typo "gemna"）會靜默退回 auto 推斷，
# 對非 gemma 模型就是 e5，設定者不會發現自己打錯字，因此啟動時明確警告。
_VALID_PROMPT_STYLES = ("auto", "e5", "gemma", "none")
if CONFIG["EMBEDDING_PROMPT_STYLE"] not in _VALID_PROMPT_STYLES:
    logger.warning(
        "無法辨識的 EMBEDDING_PROMPT_STYLE=%r（合法值：%s）；將以 auto 推斷處理",
        CONFIG["EMBEDDING_PROMPT_STYLE"], "/".join(_VALID_PROMPT_STYLES),
    )

def _gated_model_hint(model_name: str, error: Exception) -> Optional[str]:
    """判斷模型載入失敗是否為 gated/授權問題，是則回傳可行動的錯誤訊息。

    HuggingFace 對 gated/private 模型未帶（或帶了無效）token 時會拋
    GatedRepoError / RepositoryNotFoundError，或被 transformers 包成 OSError
    （訊息含 gated / 401 / 403 / authenticated 等字樣）。只留原始 exception 的話，
    運維端看不出是缺 HF_TOKEN，故在此比對整條 exception chain 的類名與訊息，
    命中就換成指名 HF_TOKEN 的錯誤。比不出來時回傳 None（維持原始錯誤）。
    """
    markers = (
        "gated", "401", "403", "unauthorized", "authenticated", "restricted",
    )
    chain = []
    cur: Optional[BaseException] = error
    while cur is not None and cur not in chain:
        chain.append(cur)
        cur = cur.__cause__ or cur.__context__
    text = " ".join(f"{type(x).__name__} {x}" for x in chain).lower()
    if not any(m in text for m in markers):
        return None
    if os.getenv("HF_TOKEN"):
        return (
            f"無法載入模型 {model_name}：HF_TOKEN 無效、過期，或該帳號尚未在 "
            f"HuggingFace 模型頁面接受此 gated 模型的授權。請確認 token 權限"
            f"（read）與授權狀態後重啟。原始錯誤：{error}"
        )
    return (
        f"無法載入模型 {model_name}：這是 gated 模型但未設定 HF_TOKEN。"
        f"請先至 HuggingFace 模型頁面接受授權，於 "
        f"https://huggingface.co/settings/tokens 取得 read token，"
        f"設定 HF_TOKEN 環境變數（CI 用 masked variable）後重啟。原始錯誤：{error}"
    )


# 全域 embedding model 及 lock
_GLOBAL_ST_MODEL = None
_GLOBAL_ST_MODEL_LOCK = threading.Lock()

_GLOBAL_RERANKER = None
_GLOBAL_RERANKER_LOCK = threading.Lock()
_RERANKER_INIT_FAILED = False

# 最近一次 agentic 請求的 meta：用 ContextVar 做 per-request（per-task）隔離，
# 避免併發請求在共享的 SearchQASystem 單例上互踩
_AGENTIC_META: "contextvars.ContextVar[Optional[Dict]]" = contextvars.ContextVar(
    "last_agentic_meta", default=None
)

# 各 provider 對應的 CONFIG 模型設定鍵
_PROVIDER_MODEL_KEYS = {
    LLMProvider.GEMINI: "GEMINI_MODEL",
    LLMProvider.OPENAI: "OPENAI_MODEL",
    LLMProvider.GROQ: "GROQ_MODEL",
    LLMProvider.OLLAMA: "OLLAMA_MODEL",
    LLMProvider.WEBUI: "WEBUI_MODEL",
}


#: 這一次請求專屬的 token 用量收集槽。值是 {LLMService: usage_dict}，或 None
#: 表示沒有人在收集（維持舊行為）。
_TOKEN_USAGE_SLOT = contextvars.ContextVar(
    "llm_token_usage_slot", default=None)


@contextlib.contextmanager
def token_usage_slot():
    """在這個區塊內，`LLMService.last_token_usage` 變成**呼叫端專屬**的。

    要解決的問題：`last_token_usage` 是實例欄位，而 `LLMService` 是共用的
    singleton。兩個併發請求同時生成時，後完成的
    那個會把欄位覆寫掉，於是先完成的那個讀到別人的數字——或讀到
    `generate_response_stream()` 開頭那次歸零的 `{0, 0}`。

    為什麼 ContextVar 有效：ContextVar 的**寫入**不會往上傳給呼叫端，但這裡
    存的是一個**可變容器**，context 複製時複製的是同一個 dict 物件的參照，
    所以被呼叫端往裡面寫、呼叫端就讀得到。跨 event loop 也成立——
    `asyncio.run_coroutine_threadsafe()` 內部走 `call_soon_threadsafe()`，而
    `Handle.__init__` 在 `context is None` 時會 `contextvars.copy_context()`，
    複製的是**呼叫端那條 thread 當下**的 context。

    以實例為 key 而不是單一 dict：agentic 路徑會交替使用主 LLM 與 fast LLM，
    兩者是不同實例，各自的用量必須分開累加。

    用法——**在區塊內**透過 service 讀，不要直接碰這個槽::

        with token_usage_slot():
            answer = await llm.generate_response(prompt)
            usage = dict(llm.last_token_usage or {})

    沒有開槽時 `last_token_usage` 退回原本的實例欄位行為，所以既有呼叫端
    一行都不必改。

    ⚠ **`_isolated_token_usage_stream` 的槽不保證在 generator 結束時解除。**
    async generator 沒有自己的 context，wrapper 裡的 `set()` 實際寫進**消費端
    task 的** context，而配對的 `reset()` 只在 generator 被消費到底才執行。
    消費端中途 `break`／拋例外／client 斷線時，那個 request task 之後整段時間
    `_TOKEN_USAGE_SLOT` 都還綁在已結束請求的 dict 上（稍後 GC 觸發的
    `aclose()` 落在別的 context，就是下面那個被吞掉的 `ValueError`）。

    這**不影響隔離**——一個請求就是一個 task，task 的 context 是獨立副本，
    殘留的槽跟著那個 task 一起消失，不會被下一個請求看到。但它確實讓
    「出了區塊就退回共用欄位」在該情境下不成立：如果之後有人在 `api.py` 的
    `finally`（analytics 就在那裡）加一行讀 `llm_service.last_token_usage`，
    會拿到殘留槽的值或 `{}`，不是共用欄位。**那裡要用的是 `done` 事件帶回來的
    `token_usage`，不要改成讀這個屬性。**
    """
    slot = {}
    token = _TOKEN_USAGE_SLOT.set(slot)
    try:
        yield slot
    finally:
        try:
            _TOKEN_USAGE_SLOT.reset(token)
        except ValueError:
            # 被丟棄的 async generator 可能在別的 context 裡才被 GC 收掉，
            # 那時 token 不屬於當下的 context。這種情況沒有東西需要還原
            # （那個 context 本來就要消失），吞掉即可，不要讓它變成噪音。
            pass


def _isolated_token_usage(fn):
    """讓這個 coroutine 內的 token 用量與其他併發請求隔離。

    放成 decorator 而不是在方法內包一層 `with`：邊界宣告就在進入點，讀的人
    一眼看得到「這裡是一個請求的起點」，而且不必把整個方法重新縮排。
    """
    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        with token_usage_slot():
            return await fn(*args, **kwargs)
    return wrapper


def _isolated_token_usage_stream(fn):
    """`_isolated_token_usage` 的 async generator 版本。

    `with` 跨越 yield 保持進入狀態，故整個串流期間都在同一個槽內。
    """
    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        with token_usage_slot():
            async for item in fn(*args, **kwargs):
                yield item
    return wrapper


#: 這一次請求專屬的步驟計時收集器：依序放 (步驟名稱, 秒數)，或 None 表示
#: 沒有人在收集（文字版就是這樣，什麼都不記）。
_STEP_TIMINGS = contextvars.ContextVar("step_timings", default=None)


@contextlib.contextmanager
def step_timings():
    """在這個區塊內，檢索把每一步花幾秒記進回傳的 list。

    用來觀察一次查詢各步驟花的時間。每一筆是 `(步驟名稱, 秒數)`，照發生順序排。

    隔離的做法與 `token_usage_slot()` 相同——槽裡放**可變容器**，context
    複製時複製的是同一個 list 的參照，所以跨 `asyncio.to_thread` 與跨
    event loop 寫進去的，呼叫端都讀得到；
    兩個請求各自開槽，各記各的。同樣的限制也適用：寫入端要在同一個 context
    系譜內，`loop.run_in_executor()` **不**複製 context，丟過去的步驟不會被記到
    （詳見 `LLMService.last_token_usage` 的說明）。

    用法::

        with step_timings() as steps:
            texts = qa._search_relevant_texts(query)
        # steps == [("embed", 0.08), ("faiss", 0.0), ("rerank", 0.61)]
    """
    steps = []
    token = _STEP_TIMINGS.set(steps)
    try:
        yield steps
    finally:
        try:
            _STEP_TIMINGS.reset(token)
        except ValueError:
            # 同 token_usage_slot()：開在 async generator 裡、generator 被丟棄
            # 後在別的 context 才收掉時，token 不屬於當下的 context，吞掉即可。
            pass


@contextlib.contextmanager
def timed_step(name: str):
    """把區塊花的秒數記成一步；沒有 `step_timings()` 在收集時什麼都不做。

    例外照樣往外拋，但這一步仍會記下（記的是失敗前花了多久）。
    """
    steps = _STEP_TIMINGS.get()
    if steps is None:
        yield
        return
    start = time.perf_counter()
    try:
        yield
    finally:
        steps.append((name, time.perf_counter() - start))


def record_step(name: str, seconds: float) -> None:
    """直接記一步已經量好的秒數；沒有 `step_timings()` 在收集時什麼都不做。

    給起點與終點不在同一段程式的步驟用，`timed_step` 包不住它們——例如
    CPU 閘門排隊從呼叫端送出算起、到 RAG loop 上拿到閘門為止。
    """
    steps = _STEP_TIMINGS.get()
    if steps is not None:
        steps.append((name, seconds))


# ===== 檢索的 CPU 閘門（全行程共用）=====
# embedding encode／FAISS search／Cross-Encoder rerank 用的是共用的 singleton
# 模型：`SentenceTransformer.encode()` 沒有保證多執行緒安全（HF fast tokenizer
# 被兩條執行緒同時用會丟 "Already borrowed"），而且它們是 CPU-bound，並行跑
# 不會增加吞吐，只會讓每個人都變慢、每個 torch／OpenMP 運算各開滿執行緒互搶。
# 所以同時只跑一件——vanilla 與 agentic fanout **全部**走這裡。
#
# 做法是**全行程共用、只有一條 worker 的 executor**：
# - asyncio 的 Semaphore 綁在單一 event loop 上；executor 是執行緒層級的，
#   哪條 loop 都能送進來。
# - 排隊發生在 executor 的佇列裡，**不佔任何執行緒**。不要改成「在預設
#   executor 的執行緒裡等一把 threading 鎖」：排隊的每一件都會佔住一條預設
#   executor 的執行緒，人一多，同一條 loop 上的 analytics 等全部跟著排隊。
# - 呼叫端被取消（SSE 斷線）時，還沒開始跑的工作會直接從佇列
#   移除，不會白跑一次檢索、拖慢下一個人。已經在跑的那一件無法中斷。
#
# ⚠ `loop.run_in_executor` 本身**不複製** contextvars（這是它跟 asyncio.to_thread
# 的差別），所以這裡明確用 `contextvars.copy_context().run` 包起來——檢索裡的
# timed_step（step_timings）與 token 槽才記得到呼叫端。別處要丟執行緒請用
# asyncio.to_thread 或這個函式，不要直接用 run_in_executor。
_RETRIEVAL_EXECUTOR = concurrent.futures.ThreadPoolExecutor(
    max_workers=1, thread_name_prefix="retrieval")


async def run_retrieval(fn, *args, _gate_since: Optional[float] = None,
                        **kwargs):
    """在全行程共用的單一檢索執行緒上跑一段檢索，同時只跑一件。

    有人在收集計時（`step_timings()`）時記一步 `cpu_gate`：從 `_gate_since`
    （沒給就是呼叫這裡的時刻）算到輪到它開始跑為止。
    """
    since = time.perf_counter() if _gate_since is None else _gate_since
    ctx = contextvars.copy_context()

    def _call():
        record_step("cpu_gate", time.perf_counter() - since)
        return fn(*args, **kwargs)

    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_RETRIEVAL_EXECUTOR, ctx.run, _call)


class LLMService:
    """Service class for handling different LLM providers"""

    def __init__(self, provider: LLMProvider, model: Optional[str] = None):
        """
        Initialize LLM service with specified provider

        Args:
            provider: The LLM provider to use
            model: Optional model name override; falls back to the provider's
                   CONFIG default when not given (lets main/fast LLM instances
                   share this class with different models)
        """
        self.provider = provider
        self.model_override = model
        self.last_token_usage = {"input_tokens": 0, "output_tokens": 0}
        self._setup_provider()

    @property
    def last_token_usage(self) -> dict:
        """最後一次生成的 token 用量。

        有 `token_usage_slot()` 在作用中時回**該請求自己**那一筆；沒有的話
        退回實例欄位（舊行為）。開了槽而這次沒拿到用量時回 `{}`——那是誠實的
        答案，比回上一個請求的殘值好。

        ⚠ **有槽時刻意不退回 `_last_token_usage`**，所以「寫入端看不到槽」會
        靜默變成 0 token 而不是報錯。寫入端必須跟讀取端在**同一個 context 系譜**
        內，這一點在跨 Task 與跨 event loop 都自動成立（兩者都會複製 context），
        但有一個例外：

            asyncio.to_thread(fn)              ✅ 複製 context
            loop.run_in_executor(ex, fn)       ❌ **不**複製 context

        若用 `run_in_executor` 把 provider SDK 的同步呼叫丟出去，寫入只會落在
        實例欄位，於是每個請求的 analytics token 全部變 0，而且沒有任何 log 或
        例外。要丟執行緒請用 `asyncio.to_thread`。
        """
        slot = _TOKEN_USAGE_SLOT.get()
        if slot is None:
            return self._last_token_usage
        return slot.get(self, {})

    @last_token_usage.setter
    def last_token_usage(self, value: dict) -> None:
        # 兩邊都寫：實例欄位維持沒開槽時的行為，槽提供併發隔離。
        self._last_token_usage = value
        slot = _TOKEN_USAGE_SLOT.get()
        if slot is not None:
            slot[self] = value

    @property
    def model(self) -> str:
        """Resolve model name at call time so runtime CONFIG changes still apply."""
        return self.model_override or CONFIG[_PROVIDER_MODEL_KEYS[self.provider]]
    
    def _setup_provider(self):
        """Setup the selected LLM provider"""
        if self.provider == LLMProvider.GEMINI:
            if not CONFIG["GOOGLE_API_KEY"]:
                raise ValueError("GOOGLE_API_KEY not set")
            self.gemini_client = genai.Client(api_key=CONFIG["GOOGLE_API_KEY"])
            
        elif self.provider == LLMProvider.OPENAI:
            base_url = CONFIG["OPENAI_BASE_URL"] or None
            # 自架 OpenAI 相容端點（如 vLLM）不驗證金鑰，但 SDK 要求 api_key 非空：
            # 有 base_url 時自動補 dummy；僅打官方端點（無 base_url）才強制要金鑰
            api_key = CONFIG["OPENAI_API_KEY"] or ("EMPTY" if base_url else "")
            if not api_key:
                raise ValueError("OPENAI_API_KEY not set")
            self.client = openai.OpenAI(api_key=api_key, base_url=base_url)
            
        elif self.provider == LLMProvider.GROQ:
            if not CONFIG["GROQ_API_KEY"]:
                raise ValueError("GROQ_API_KEY not set")
            self.client = Groq(api_key=CONFIG["GROQ_API_KEY"])
    
    async def generate_response(self, prompt: str) -> str:
        """
        Generate response using the selected LLM provider

        Args:
            prompt: The input prompt

        Returns:
            Generated response text
        """
        try:
            # 每次呼叫進入時重置，與 generate_response_stream 對稱。
            # 各 provider 僅在 `if usage:` 為真時才寫入 last_token_usage；若某次
            # 呼叫未回 usage（如 429 分支直接回字串、或 provider 未附 usage），
            # 不重置會殘留上一次呼叫的值，導致 generate_json 累加時重複計數。
            self.last_token_usage = {"input_tokens": 0, "output_tokens": 0}

            if self.provider == LLMProvider.GEMINI:
                response = self.gemini_client.models.generate_content(
                    model=self.model,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=SYSTEM_PROMPT
                    )
                )
                usage = getattr(response, 'usage_metadata', None)
                if usage:
                    self.last_token_usage = {
                        "input_tokens": getattr(usage, 'prompt_token_count', 0) or 0,
                        "output_tokens": getattr(usage, 'candidates_token_count', 0) or 0,
                    }
                return response.text

            elif self.provider == LLMProvider.OPENAI:
                response = self.client.chat.completions.create(
                    model=self.model,
                    messages=[
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": prompt}
                    ]
                )
                usage = getattr(response, 'usage', None)
                if usage:
                    self.last_token_usage = {
                        "input_tokens": getattr(usage, 'prompt_tokens', 0) or 0,
                        "output_tokens": getattr(usage, 'completion_tokens', 0) or 0,
                    }
                return response.choices[0].message.content

            elif self.provider == LLMProvider.OLLAMA:
                async with httpx.AsyncClient() as client:
                    response = await client.post(
                        f"{CONFIG['OLLAMA_BASE_URL']}/api/generate",
                        json={
                            "model": self.model,
                            "prompt": prompt,
                            "system": SYSTEM_PROMPT,
                            "stream": False,
                            "options": {
                                "num_ctx": 10000
                            }
                        },
                        timeout=CONFIG["LLM_REQUEST_TIMEOUT"]
                    )
                    result = response.json()
                    self.last_token_usage = {
                        "input_tokens": result.get("prompt_eval_count", 0) or 0,
                        "output_tokens": result.get("eval_count", 0) or 0,
                    }
                    return result["response"]

            elif self.provider == LLMProvider.WEBUI:
                openai_payload = {
                    "model": self.model,
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": prompt}
                    ],
                    "stream": False,
                    "params": {
                        "num_ctx": 10000
                    }
                }
                async with httpx.AsyncClient() as client:
                    response = await client.post(
                        f"{CONFIG['WEBUI_BASE_URL']}/api/chat/completions",
                        headers={"Authorization": f"Bearer {CONFIG['WEBUI_API_KEY']}"},
                        json=openai_payload,
                        timeout=CONFIG["LLM_REQUEST_TIMEOUT"]
                    )
                    result = response.json()
                    usage = result.get("usage", {})
                    if usage:
                        self.last_token_usage = {
                            "input_tokens": usage.get("prompt_tokens", 0) or 0,
                            "output_tokens": usage.get("completion_tokens", 0) or 0,
                        }
                    return result["choices"][0]["message"]["content"]

            elif self.provider == LLMProvider.GROQ:
                response = self.client.chat.completions.create(
                    model=self.model,
                    messages=[
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": prompt}
                    ]
                )
                usage = getattr(response, 'usage', None)
                if usage:
                    self.last_token_usage = {
                        "input_tokens": getattr(usage, 'prompt_tokens', 0) or 0,
                        "output_tokens": getattr(usage, 'completion_tokens', 0) or 0,
                    }
                return response.choices[0].message.content

        except Exception as e:
            logger.error(f"Error generating response with {self.provider}: {str(e)}")
            # Include "429 Resource has been exhausted (e.g. check quota)" return error message
            if "429" in str(e):
                return "🔄 系統目前請求過多，暫時無法回應。請稍後重試，感謝您的耐心等待！"
            raise

    async def generate_response_stream(self, prompt: str):
        """
        Generate streaming response using the selected LLM provider

        Args:
            prompt: The input prompt

        Yields:
            Chunks of generated response text
        """
        try:
            self.last_token_usage = {"input_tokens": 0, "output_tokens": 0}

            if self.provider == LLMProvider.GEMINI:
                for chunk in self.gemini_client.models.generate_content_stream(
                    model=self.model,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=SYSTEM_PROMPT
                    )
                ):
                    if chunk.text:
                        yield chunk.text
                        await asyncio.sleep(0)
                    usage = getattr(chunk, 'usage_metadata', None)
                    if usage:
                        self.last_token_usage = {
                            "input_tokens": getattr(usage, 'prompt_token_count', 0) or 0,
                            "output_tokens": getattr(usage, 'candidates_token_count', 0) or 0,
                        }

            elif self.provider == LLMProvider.OPENAI:
                response = self.client.chat.completions.create(
                    model=self.model,
                    messages=[
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": prompt}
                    ],
                    stream=True,
                    stream_options={"include_usage": True}
                )
                for chunk in response:
                    if chunk.choices and chunk.choices[0].delta.content:
                        yield chunk.choices[0].delta.content
                        await asyncio.sleep(0)
                    if hasattr(chunk, 'usage') and chunk.usage:
                        self.last_token_usage = {
                            "input_tokens": getattr(chunk.usage, 'prompt_tokens', 0) or 0,
                            "output_tokens": getattr(chunk.usage, 'completion_tokens', 0) or 0,
                        }

            elif self.provider == LLMProvider.OLLAMA:
                async with httpx.AsyncClient() as client:
                    async with client.stream(
                        "POST",
                        f"{CONFIG['OLLAMA_BASE_URL']}/api/generate",
                        json={
                            "model": self.model,
                            "prompt": prompt,
                            "system": SYSTEM_PROMPT,
                            "stream": True,
                            "options": {
                                "num_ctx": 10000
                            }
                        },
                        timeout=CONFIG["LLM_REQUEST_TIMEOUT"]
                    ) as response:
                        async for line in response.aiter_lines():
                            if line:
                                data = json.loads(line)
                                if "response" in data:
                                    yield data["response"]
                                if data.get("done"):
                                    self.last_token_usage = {
                                        "input_tokens": data.get("prompt_eval_count", 0) or 0,
                                        "output_tokens": data.get("eval_count", 0) or 0,
                                    }

            elif self.provider == LLMProvider.WEBUI:
                openai_payload = {
                    "model": self.model,
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": prompt}
                    ],
                    "stream": True,
                    "params": {
                        "num_ctx": 10000
                    }
                }
                async with httpx.AsyncClient() as client:
                    async with client.stream(
                        "POST",
                        f"{CONFIG['WEBUI_BASE_URL']}/api/chat/completions",
                        headers={"Authorization": f"Bearer {CONFIG['WEBUI_API_KEY']}"},
                        json=openai_payload,
                        timeout=CONFIG["LLM_REQUEST_TIMEOUT"]
                    ) as response:
                        async for line in response.aiter_lines():
                            if line:
                                if line.startswith("data: "):
                                    line = line[6:]
                                if line == "[DONE]":
                                    break
                                try:
                                    data = json.loads(line)
                                    if "choices" in data and data["choices"]:
                                        delta = data["choices"][0].get("delta") or {}
                                        if "content" in delta:
                                            yield delta["content"]
                                    usage = data.get("usage")
                                    if usage:
                                        self.last_token_usage = {
                                            "input_tokens": usage.get("prompt_tokens", 0) or 0,
                                            "output_tokens": usage.get("completion_tokens", 0) or 0,
                                        }
                                except json.JSONDecodeError:
                                    continue

            elif self.provider == LLMProvider.GROQ:
                response = self.client.chat.completions.create(
                    model=self.model,
                    messages=[
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": prompt}
                    ],
                    stream=True,
                    stream_options={"include_usage": True}
                )
                for chunk in response:
                    if chunk.choices and chunk.choices[0].delta.content:
                        yield chunk.choices[0].delta.content
                        await asyncio.sleep(0)
                    if hasattr(chunk, 'usage') and chunk.usage:
                        self.last_token_usage = {
                            "input_tokens": getattr(chunk.usage, 'prompt_tokens', 0) or 0,
                            "output_tokens": getattr(chunk.usage, 'completion_tokens', 0) or 0,
                        }

        except Exception as e:
            logger.error(f"Error generating streaming response with {self.provider}: {str(e)}")
            if "429" in str(e):
                yield "🔄 系統目前請求過多，暫時無法回應。請稍後重試，感謝您的耐心等待！"
            else:
                raise

class SearchQASystem:
    """Main class for the Search and QA System"""
    
    def __init__(
            self,
            csv_path: str = CONFIG["CSV_PATH"],
            vector_db_path: str = CONFIG["VECTOR_DB_PATH"],
            llm_provider: LLMProvider = CONFIG["DEFAULT_LLM_PROVIDER"],
            debug: bool = CONFIG["DEBUG_MODE"]
        ):
        """
        Initialize the Search and QA System
        
        Args:
            csv_path: Path to the CSV file containing QA data
            vector_db_path: Path for storing FAISS vector database
            llm_provider: The LLM provider to use
            debug: Whether to enable debug mode
        """
        self.csv_path = csv_path
        self.vector_db_path = vector_db_path
        self.debug = debug
        self._db = _DbState(data=[], index=None)
        self.st_model = None
        self.reranker = None
        self.llm_service = LLMService(llm_provider)
        self.last_db_modified_time = 0
        # 記住「已驗證為筆數不符」的 bin mtime，避免每次查詢都重讀 CSV/index 再 abort
        self._mismatch_reload_mtime = None
        self.is_initialized = False
        # 初始化失敗的原因（None = 尚未失敗）。初始化在背景執行緒跑，失敗只留 log
        # 的話，外界（/health、查詢回覆）無法區分「還在建索引」和「已經死了」——
        # 例如 gated 模型缺 HF_TOKEN 時服務照常啟動，每題都回「資料庫載入中」。
        self.init_error: Optional[str] = None

        # Agentic RAG：AGENTIC_MODE=true 時建立 orchestrator，失敗時退回 vanilla 路徑
        self.orchestrator = None
        if CONFIG["AGENTIC_MODE"]:
            self._initialize_orchestrator()

        init_thread = threading.Thread(target=self._initialize_system)
        init_thread.daemon = True
        init_thread.start()

    def _create_fast_llm_service(self) -> "LLMService":
        """
        建立輔助 agent（triage / rewrite / sufficiency）用的 fast LLM service。
        未設定 FAST_LLM_* 或初始化失敗時 fallback 用主 LLM service。
        """
        if not CONFIG["FAST_LLM_PROVIDER"] and not CONFIG["FAST_LLM_MODEL"]:
            return self.llm_service
        try:
            if CONFIG["FAST_LLM_PROVIDER"]:
                provider = get_llm_provider(CONFIG["FAST_LLM_PROVIDER"])
            else:
                provider = self.llm_service.provider
            return LLMService(provider, model=CONFIG["FAST_LLM_MODEL"] or None)
        except Exception as e:
            logger.warning(f"Failed to initialize fast LLM service: {e}. Using main LLM service.")
            return self.llm_service

    def _initialize_orchestrator(self) -> None:
        """初始化 Agentic RAG orchestrator（延遲 import 避免循環依賴）"""
        try:
            from agents.orchestrator import AgenticOrchestrator
            fast_llm_service = self._create_fast_llm_service()
            self.orchestrator = AgenticOrchestrator(self.llm_service, fast_llm_service, self)
            logger.info("Agentic RAG orchestrator initialized")
        except Exception as e:
            logger.error(f"Failed to initialize agentic orchestrator, falling back to vanilla: {e}")
            self.orchestrator = None

    def get_current_model_name(self) -> str:
        """
        獲取當前使用的 LLM 模型名稱

        Returns:
            str: 模型名稱，例如 "gemini-2.0-flash-001" 或 "gpt-4o"
        """
        provider = CONFIG["DEFAULT_LLM_PROVIDER"]

        if provider == LLMProvider.GEMINI:
            return CONFIG["GEMINI_MODEL"]
        elif provider == LLMProvider.OPENAI:
            return CONFIG["OPENAI_MODEL"]
        elif provider == LLMProvider.GROQ:
            return CONFIG["GROQ_MODEL"]
        elif provider == LLMProvider.OLLAMA:
            return CONFIG["OLLAMA_MODEL"]
        elif provider == LLMProvider.WEBUI:
            return CONFIG["WEBUI_MODEL"]
        else:
            return "unknown"

    def _initialize_system(self) -> None:
        """Initialize system components"""
        try:
            self._load_data()
            self._initialize_models()
            self._initialize_reranker()
            self._setup_vector_database()
            self.is_initialized = True
            logger.info("System initialization complete.")
        except Exception as e:
            self.init_error = str(e)
            logger.error(f"System initialization failed: {str(e)}")

    def _load_data(self) -> None:
        """Load data from CSV file"""
        self._db = _DbState(data=self._load_data_from_csv(), index=self._db.index)

    def _initialize_models(self) -> None:
        """Initialize required models (singleton)"""
        global _GLOBAL_ST_MODEL
        if _GLOBAL_ST_MODEL is not None:
            self.st_model = _GLOBAL_ST_MODEL
            logger.info("Reusing global Sentence Transformer model")
            return
        with _GLOBAL_ST_MODEL_LOCK:
            if _GLOBAL_ST_MODEL is None:
                try:
                    # HF_TOKEN：下載 gated 模型（如 TAIDE EmbeddingGemma）所需；
                    # 由 load_dotenv 從 .env 載入，未設定時傳 None（等同匿名下載）。
                    _GLOBAL_ST_MODEL = SentenceTransformer(
                        CONFIG["VECTOR_MODEL"], token=os.getenv("HF_TOKEN") or None
                    )
                    logger.info("Successfully initialized global Sentence Transformer model")
                except Exception as e:
                    logger.error(f"Error initializing models: {str(e)}")
                    # gated 模型缺 HF_TOKEN / token 無效時，換成指名解法的錯誤，
                    # 讓服務端 log（init_error）直接顯示原因，而非模糊的下載失敗。
                    hint = _gated_model_hint(CONFIG["VECTOR_MODEL"], e)
                    if hint:
                        raise RuntimeError(hint) from e
                    raise
            self.st_model = _GLOBAL_ST_MODEL

    def _resolve_prompt_style(self) -> str:
        """決定實際使用的 embedding prompt 策略（展開 auto）。"""
        style = CONFIG["EMBEDDING_PROMPT_STYLE"]
        if style in ("e5", "gemma", "none"):
            return style
        # auto：依模型名推斷。含 "gemma"（如 embeddinggemma / TAIDE 微調版）→ gemma；
        # 其餘一律 e5，以維持現行為（過去 e5 與其他模型皆套用 e5 前綴）。
        return "gemma" if "gemma" in CONFIG["VECTOR_MODEL"].lower() else "e5"

    def _encode_texts(self, texts: List[str], role: str):
        """依 embedding prompt 策略編碼文本（建索引與檢索共用的單一入口）。

        Args:
            texts: 待編碼字串清單。
            role: "query"（檢索查詢）或 "document"（索引文件 / HyDE 假設答案）。

        Raises:
            ValueError: role 不是 "query" 或 "document"。
            RuntimeError: gemma 策略但 sentence-transformers < 5.0。

        回傳未正規化的 embedding（float32 轉換與 L2 normalize 由呼叫端負責，
        以維持與原程式相同的處理順序）。
        """
        # 內部 API，role 打錯字要立刻炸掉：gemma 策略下 role="doc" 只會讓
        # getattr 找不到 encode_doc，靜默退化成無 prompt 編碼而難以察覺。
        if role not in ("query", "document"):
            raise ValueError(
                f"role 必須是 'query' 或 'document'，得到 {role!r}"
            )
        style = self._resolve_prompt_style()
        if style == "e5":
            prefix = "query: " if role == "query" else "passage: "
            return self.st_model.encode([f"{prefix}{t}" for t in texts])
        if style == "gemma":
            # EmbeddingGemma 家族：模型自帶 query/document prompt，需 ST>=5 的專用 API。
            # 缺這些方法代表環境未照 requirements.txt 升級（ST>=5.0）。此時不可退回
            # encode()：那會建出無 prompt 的 index，sidecar 卻記成 gemma；日後升級 ST
            # 後 sidecar 比對相符而不重建，造成查詢有 prompt、index 無 prompt 的同維度
            # 靜默劣化——正是 prompt_style sidecar 要防的情況。故直接中止並要求修環境。
            fn = getattr(self.st_model, f"encode_{role}", None)
            if not callable(fn):
                raise RuntimeError(
                    f"EMBEDDING_PROMPT_STYLE=gemma 需要 sentence-transformers>=5.0"
                    f"（缺少 encode_{role}）。請執行 pip install -r requirements.txt "
                    f"升級環境；或改用 EMBEDDING_PROMPT_STYLE=e5/none。"
                )
            return fn(texts)
        # none：不加任何前綴
        return self.st_model.encode(texts)

    def _initialize_reranker(self) -> None:
        """Initialize cross-encoder reranker model (singleton)"""
        global _GLOBAL_RERANKER, _RERANKER_INIT_FAILED
        if not CONFIG["ENABLE_RERANKER"]:
            self.reranker = None
            return
        if _GLOBAL_RERANKER is not None:
            self.reranker = _GLOBAL_RERANKER
            logger.info("Reusing global reranker model")
            return
        if _RERANKER_INIT_FAILED:
            self.reranker = None
            return
        with _GLOBAL_RERANKER_LOCK:
            if _GLOBAL_RERANKER is not None:
                self.reranker = _GLOBAL_RERANKER
                return
            if _RERANKER_INIT_FAILED:
                self.reranker = None
                return
            try:
                _GLOBAL_RERANKER = CrossEncoder(
                    CONFIG["RERANKER_MODEL"], token=os.getenv("HF_TOKEN") or None
                )
                logger.info(f"Successfully initialized reranker: {CONFIG['RERANKER_MODEL']}")
            except Exception as e:
                _RERANKER_INIT_FAILED = True
                logger.warning(f"Failed to initialize reranker: {e}. Continuing without reranking.")
            self.reranker = _GLOBAL_RERANKER

    def _setup_vector_database(self) -> None:
        """Set up or load vector database"""
        if os.path.exists(self.vector_db_path):
            try:
                loaded_index = faiss.read_index(self.vector_db_path)
                # 檢查 index 是否為 Inner Product（cosine similarity），否則自動重建
                if loaded_index.metric_type != faiss.METRIC_INNER_PRODUCT:
                    logger.info("向量資料庫使用舊的距離度量，將重新建立以使用 cosine similarity")
                    self._create_vector_database()
                    return
                # 檢查 index 筆數是否與資料筆數一致，否則 idx → data 會位置錯位（甚至 IndexError）。
                # 例如資料過濾規則變動後，磁碟上的舊 index 仍以未過濾資料建立，必須重建。
                if loaded_index.ntotal != len(self._db.data):
                    logger.info(
                        f"向量資料庫筆數({loaded_index.ntotal})與資料筆數({len(self._db.data)})"
                        f"不一致，將重新建立以避免 data/index 錯位"
                    )
                    self._create_vector_database()
                    return
                # 檢查 index 是用哪個 embedding model 建的。換模型後沿用舊 index 會
                # 造成維度不符崩潰，或同維度但不同向量空間的「靜默」垃圾檢索，故偵測到就重建。
                current_style = self._resolve_prompt_style()
                meta = self._read_index_meta(self.vector_db_path)
                if meta is not None:
                    # 有 sidecar：純字串比對模型名（不需載入模型）
                    if str(meta.get("model", "")).strip() != CONFIG["VECTOR_MODEL"].strip():
                        logger.info(
                            f"向量資料庫由模型 {meta.get('model')!r} 建立，但目前設定為 "
                            f"{CONFIG['VECTOR_MODEL']!r}，將重新建立"
                        )
                        self._create_vector_database()
                        return
                    # 同模型也要比對 embedding prompt 策略：模型相同但 query/document
                    # 前綴慣例改變（如 e5↔none，或 auto 推斷從 e5 變 gemma），會讓查詢向量
                    # 與索引文件落在不相容的編碼空間，造成同維度的靜默劣化。
                    # 缺 prompt_style 欄位的舊 sidecar 一律視為 e5（當時程式只有 e5 前綴行為）。
                    built_style = str(meta.get("prompt_style", "e5")).strip() or "e5"
                    if built_style != current_style:
                        logger.info(
                            f"向量資料庫以 embedding prompt 策略 {built_style!r} 建立，"
                            f"但目前為 {current_style!r}，將重新建立"
                        )
                        self._create_vector_database()
                        return
                else:
                    # 沒有 sidecar（legacy index）：退而用維度比對當 fallback
                    expected_dim = self._current_model_dim()
                    if expected_dim is not None and loaded_index.d != expected_dim:
                        logger.info(
                            f"向量資料庫維度({loaded_index.d})與目前模型維度({expected_dim})"
                            f"不符，將重新建立"
                        )
                        self._create_vector_database()
                        return
                    # legacy index 由舊版程式建立，一律套用 e5 前綴；若目前策略非 e5，
                    # 沿用它會造成 prompt 慣例不符的靜默劣化，故重建。
                    if current_style != "e5":
                        logger.info(
                            f"legacy 向量資料庫為 e5 prompt 策略，但目前為 {current_style!r}，"
                            f"將重新建立"
                        )
                        self._create_vector_database()
                        return
                self._db = _DbState(data=self._db.data, index=loaded_index)
                self.last_db_modified_time = os.path.getmtime(self.vector_db_path)
                logger.info(f"載入現有向量資料庫: {self.vector_db_path}")
                # legacy index 無 sidecar 但相容（維度相符）：best-effort 補寫 sidecar，
                # 讓後續啟動有完整的模型變更偵測。寫入失敗（如唯讀 volume）只記 log，
                # 絕不可把一個已成功的載入降級成失敗或不必要的重建。
                if meta is None:
                    try:
                        # legacy index 一律 e5 建立，且能走到這裡代表目前策略也是 e5
                        # （非 e5 已在上方重建），故補寫 prompt_style="e5"。
                        # built_from_commit 記 None：這個 index 是過去建的，當時的
                        # clone HEAD 已不可考，寫「現在的」HEAD 是把未知偽裝成事實
                        # ——對帳欄位錯的 hash 比 null 危害大（null 促使人工查證）。
                        self._write_index_meta(
                            self.vector_db_path,
                            model=CONFIG["VECTOR_MODEL"],
                            dimension=loaded_index.d,
                            rows=len(self._db.data),
                            metric="ip",
                            prompt_style="e5",
                            built_from_commit=None,
                        )
                        logger.info("已為 legacy 向量資料庫補寫 metadata sidecar")
                    except Exception as e:
                        logger.warning(f"無法為 legacy 向量資料庫補寫 metadata sidecar: {e}")
            except Exception as e:
                logger.error(f"載入向量資料庫失敗，將重新建立: {str(e)}")
                self._create_vector_database()
        else:
            logger.info("向量資料庫不存在，將建立新的資料庫")
            self._create_vector_database()

    def _create_vector_database(self) -> None:
        """Create new vector database with the configured embedding prompt style and cosine similarity"""
        # 確保模型已初始化
        if self.st_model is None:
            logger.info("模型尚未初始化，正在初始化模型...")
            self._initialize_models()

        # 在 encode 前取 FAQ_data HEAD：全量重建可達十餘分鐘（TAIDE 實測 ~15 分），
        # 期間 auto-update 可能又 pull 新 commit——寫 sidecar 時才取會把「比這批
        # 資料新的 commit」記成建置來源。在此取值仍與 self._db.data 的 CSV 載入
        # 時點有微小空窗，屬可接受近似（auto-update 為每小時一次）。
        built_from_commit = get_faq_data_commit()
        new_index = self._build_index(self._db.data)
        # 原子寫入：encode 失敗（_build_index 拋例外）時根本不會走到這裡，
        # 既有 .bin 不受影響；寫入過程也只動 temp，成功後才 os.replace。
        self._atomic_write_index(new_index, self.vector_db_path)
        # index 先、sidecar 後：中途崩潰只會留下「缺 sidecar」而非描述到舊/不存在的 index。
        self._write_index_meta(
            self.vector_db_path,
            model=CONFIG["VECTOR_MODEL"],
            dimension=new_index.d,
            rows=len(self._db.data),
            metric="ip",
            prompt_style=self._resolve_prompt_style(),
            built_from_commit=built_from_commit,
        )
        self._db = _DbState(data=self._db.data, index=new_index)
        logger.info("Successfully created and saved new vector database")

    @staticmethod
    def _meta_path(index_path: str) -> str:
        """Sidecar metadata 檔路徑（與 index 同目錄）。"""
        return index_path + ".meta.json"

    def _read_index_meta(self, index_path: str) -> Optional[dict]:
        """讀取 index 的 sidecar metadata。

        檔案不存在 / 讀不出 / JSON 損壞時一律回 None（視為未知），永不拋例外。
        """
        meta_path = self._meta_path(index_path)
        try:
            with open(meta_path, mode='r', encoding='utf-8') as f:
                return json.load(f)
        except (OSError, ValueError) as e:
            logger.debug(f"無法讀取向量資料庫 metadata sidecar ({meta_path}): {e}")
            return None

    def _write_index_meta(
        self, index_path: str, model: str, dimension: int, rows: int, metric: str,
        prompt_style: str, built_from_commit: Optional[str],
    ) -> None:
        """原子寫入 index 的 sidecar metadata（temp + os.replace）。

        只應在 index 檔本身寫好之後呼叫。`metric` 與 `rows` 僅供觀測，
        權威 row-count 仍是 index.ntotal；偵測用 `model`、`dimension` 與
        `prompt_style`（建索引時實際生效的 embedding prompt 策略，展開 auto 後的值）。
        `built_from_commit` 是建索引所用資料對應的 FAQ_data HEAD（
        供 embedding-info 回報 index_built_from_commit）；「不可考」時傳 None
        ——刻意設計成必填參數，逼呼叫端明確面對這個判斷，而非在這裡偷讀
        「現在的」HEAD 冒充建置來源。
        """
        meta_path = self._meta_path(index_path)
        meta = {
            "model": model,
            "dimension": int(dimension),
            "rows": int(rows),
            "metric": metric,
            "prompt_style": prompt_style,
            "built_from_commit": built_from_commit,
        }
        dir_name = os.path.dirname(os.path.abspath(meta_path))
        fd, tmp_path = tempfile.mkstemp(dir=dir_name, suffix=".meta.tmp")
        try:
            with os.fdopen(fd, mode='w', encoding='utf-8') as f:
                json.dump(meta, f, ensure_ascii=False)
            os.replace(tmp_path, meta_path)
        except BaseException:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
            raise

    def _atomic_write_index(self, index, index_path: str) -> None:
        """將 FAISS index 原子寫入 index_path。

        先寫到同目錄 temp 檔 → 把現有 index「複製」(非 rename)成 {index_path}.prev
        當備份 → os.replace temp 進正式路徑。複製而非搬移，是為了讓 index_path
        在任何時刻都指向一份有效 index：auto_update 在獨立 process 重建時，API
        process 的 _reload_db_if_updated 可能同時讀此檔；rename 先搬走會讓檔案
        短暫消失而使讀取端 FileNotFoundError。build 失敗時只動到 temp，既有檔不受影響。
        """
        dir_name = os.path.dirname(os.path.abspath(index_path))
        fd, tmp_path = tempfile.mkstemp(dir=dir_name, suffix=".bin.tmp")
        os.close(fd)  # faiss 以檔名寫入，不用 fd
        try:
            faiss.write_index(index, tmp_path)
            # best-effort 備份現有 index（複製保留正式路徑，不影響原子換檔）
            if os.path.exists(index_path):
                try:
                    shutil.copy2(index_path, index_path + ".prev")
                except OSError as e:
                    logger.warning(f"無法備份現有向量資料庫為 .prev: {e}")
            os.replace(tmp_path, index_path)
        except BaseException:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
            raise

    def _current_model_dim(self) -> Optional[int]:
        """目前 embedding model 的向量維度；無法取得時回 None。"""
        try:
            if self.st_model is None:
                self._initialize_models()
            return self.st_model.get_sentence_embedding_dimension()
        except Exception as e:
            logger.warning(f"無法取得目前 embedding model 維度: {e}")
            return None

    def _load_data_from_csv(self) -> list:
        """Load data from CSV file and return as list (without modifying self._db).

        Rows whose ``context`` is missing, empty/whitespace-only, or the literal
        string ``N/A`` (case-insensitive, ignoring surrounding whitespace) are
        skipped — such rows carry no signal for retrieval and merely displace
        useful entries from top-K results. Other empty fields (title, url,
        contact, category) are NOT a filter condition; only ``context`` is the
        signal-carrier.
        """
        try:
            skipped = 0
            data = []
            with open(self.csv_path, mode='r', encoding='utf-8') as csvfile:
                csv_reader = csv.DictReader(csvfile)
                for row in csv_reader:
                    row_dict = {key: row[key] for key in row.keys()}
                    context_value = row_dict.get('context')
                    if context_value is None:
                        skipped += 1
                        continue
                    stripped = context_value.strip()
                    if not stripped or stripped.upper() == 'N/A':
                        skipped += 1
                        continue
                    data.append(row_dict)
            logger.info(f"Successfully loaded {len(data)} records from CSV")
            if skipped:
                logger.info(
                    f"Skipped {skipped} rows with empty/N/A context during vector DB build"
                )
            return data
        except FileNotFoundError:
            logger.error(f"CSV file not found: {self.csv_path}")
            raise
        except Exception as e:
            logger.error(f"Error loading data: {str(e)}")
            raise

    def _build_index(self, data: list):
        """Build FAISS index from data (without modifying self._db)"""
        if not data:
            # 空資料代表 CSV 異常（context 欄缺失/改名，或所有 row 皆被過濾）。
            # 明確報錯而非讓 embeddings.shape[1] 拋出難解的 IndexError；呼叫端
            # （auto-update / 啟動）會因例外而保留現有 DB，不會覆蓋成空庫。
            raise ValueError(
                "No records to index — CSV has no rows with valid 'context'. "
                "Refusing to build an empty vector database."
            )
        texts = [f"{d['title']}\n{d['context']}" for d in data]
        embeddings = self._encode_texts(texts, role="document")
        embeddings = embeddings.astype('float32')
        faiss.normalize_L2(embeddings)

        dimension = embeddings.shape[1]
        index = faiss.IndexFlatIP(dimension)
        index.add(embeddings)
        return index

    def _update_vector_database(self) -> None:
        """
        從 CSV 重新產生向量資料庫，並更新索引
        使用 atomic swap 避免重建期間查詢拿到不一致的 data/index
        """
        try:
            logger.info("定時重建向量資料庫任務啟動")
            # 確保模型已初始化
            if self.st_model is None:
                logger.info("模型尚未初始化，正在初始化模型...")
                self._initialize_models()

            # 在臨時變數中準備新資料和索引。FAQ_data HEAD 在載入 CSV 時一併取，
            # 讓 built_from_commit 對應「這批資料」——encode 期間 repo 可能再被
            # pull，延後到寫 sidecar 時才取會記到過新的 commit。
            built_from_commit = get_faq_data_commit()
            new_data = self._load_data_from_csv()
            new_index = self._build_index(new_data)

            # 原子寫入磁碟（temp + os.replace + .prev 備份），index 先、sidecar 後
            self._atomic_write_index(new_index, self.vector_db_path)
            self._write_index_meta(
                self.vector_db_path,
                model=CONFIG["VECTOR_MODEL"],
                dimension=new_index.d,
                rows=len(new_data),
                metric="ip",
                prompt_style=self._resolve_prompt_style(),
                built_from_commit=built_from_commit,
            )

            # 單次賦值，真正的 atomic swap（磁碟換檔成功後才換記憶體中的 _db）
            self._db = _DbState(data=new_data, index=new_index)
            self.last_db_modified_time = os.path.getmtime(self.vector_db_path)

            logger.info("定時重建向量資料庫任務完成")
        except Exception as e:
            logger.error(f"定時重建向量資料庫任務失敗: {e}")

    def _check_db_updated(self) -> bool:
        """
        檢查向量資料庫是否已更新
        
        Returns:
            bool: 如果資料庫已更新則返回 True，否則返回 False
        """
        if not os.path.exists(self.vector_db_path):
            return False
            
        current_modified_time = os.path.getmtime(self.vector_db_path)
        if current_modified_time > self.last_db_modified_time:
            logger.info(f"檢測到向量資料庫已更新: {self.vector_db_path}")
            return True
        return False

    def _get_uninitialized_message(self, detected_lang: str) -> Optional[str]:
        """Return a not-ready message if system is uninitialized, else None."""
        if not self.is_initialized:
            # 初始化已失敗（非進行中）：回覆要與「載入中」區分，否則 gated 模型
            # 缺 HF_TOKEN 這類永久性失敗，看起來就像首次建索引很慢。
            # getattr：部分測試 patch __init__ 略過屬性初始化。
            if getattr(self, "init_error", None):
                if detected_lang in ("台灣繁體中文", "zh-TW"):
                    return "系統初始化失敗，請聯絡管理員。"
                return "System initialization failed. Please contact the administrator."
            if detected_lang in ("台灣繁體中文", "zh-TW"):
                return "資料庫載入中，請稍後再試。"
            return "The database is currently loading. Please try again later."
        return None

    def _reload_db_if_updated(self) -> None:
        """Reload vector database and data if the DB file has been updated.

        Uses atomic swap via _DbState to avoid data/index inconsistency during reload.
        """
        if not self._check_db_updated():
            return
        current_mtime = os.path.getmtime(self.vector_db_path)
        # 這個 mtime 先前已驗證為筆數不符，跳過昂貴的 CSV/index 重讀，
        # 等檔案再次變動（mtime 改變）才重試，避免在 hot path 每次查詢都重讀。
        if current_mtime == self._mismatch_reload_mtime:
            return
        try:
            new_data = self._load_data_from_csv()
            new_index = faiss.read_index(self.vector_db_path)
            # 防呆：筆數不一致代表 CSV 與 index 不同步，換進去會造成 data/index 錯位，
            # 此時放棄這次 reload，維持目前一致的狀態，並記住此 mtime 以免每查詢重讀。
            if new_index.ntotal != len(new_data):
                logger.error(
                    f"重新載入中止：向量資料庫筆數({new_index.ntotal})與資料筆數"
                    f"({len(new_data)})不一致，維持現有狀態"
                )
                self._mismatch_reload_mtime = current_mtime
                return
            self._db = _DbState(data=new_data, index=new_index)  # atomic swap
            self.last_db_modified_time = current_mtime
            self._mismatch_reload_mtime = None
            logger.info("向量資料庫已重新載入")
        except Exception as e:
            logger.error(f"重新載入向量資料庫失敗: {str(e)}")

    def _log_query_result(self, query: str, relevant_texts: list, answer: str, token_usage: dict) -> None:
        """Log query result details."""
        logger.info(f"Query: {query}")
        logger.info(f"Relevant texts: {relevant_texts}")
        logger.info(f"Answer: {answer}")
        logger.info(f"Token usage: {token_usage}")

    @property
    def last_agentic_meta(self) -> Optional[Dict]:
        """最近一次 agentic 請求的 meta（ContextVar 隔離，併發請求各自獨立）"""
        return _AGENTIC_META.get()

    async def _agentic_search_and_answer(self, query: str, chat_history: List[Dict]) -> Tuple[str, List[Dict], Dict[str, int]]:
        """Agentic 路徑：委派給 orchestrator，介面與 vanilla search_and_answer 相同"""
        _AGENTIC_META.set(None)

        uninit_msg = self._get_uninitialized_message(detect_language_by_rule(query))
        if uninit_msg:
            return uninit_msg, [], {"input_tokens": 0, "output_tokens": 0}

        self._reload_db_if_updated()

        result = await self.orchestrator.run(query, chat_history)
        _AGENTIC_META.set(result.meta)
        self._log_query_result(query, result.sources, result.answer, result.token_usage)
        return result.answer, result.sources, result.token_usage

    async def _agentic_search_and_answer_stream(self, query: str, chat_history: List[Dict]):
        """Agentic 路徑：委派給 orchestrator.run_stream，事件格式與 vanilla 相同"""
        _AGENTIC_META.set(None)

        uninit_msg = self._get_uninitialized_message(detect_language_by_rule(query))
        if uninit_msg:
            yield {"type": "chunk", "content": uninit_msg}
            yield {"type": "done", "answer": uninit_msg, "chat_history": chat_history,
                   "token_usage": {"input_tokens": 0, "output_tokens": 0}}
            return

        self._reload_db_if_updated()

        async for event in self.orchestrator.run_stream(query, chat_history):
            if event.get("type") == "done":
                _AGENTIC_META.set(event.get("meta"))
                self._log_query_result(
                    query, event.get("sources", []), event.get("answer", ""),
                    event.get("token_usage", {}),
                )
            yield event

    @_isolated_token_usage
    async def search_and_answer(self, query: str, chat_history: List[Dict]) -> Tuple[str, List[Dict], Dict[str, int]]:
        """
        Search relevant texts and generate answer

        Args:
            query: User's question

        Returns:
            tuple: (generated answer, list of relevant texts, token_usage)
        """
        # Agentic RAG 路徑（AGENTIC_MODE=true 且 orchestrator 初始化成功）
        if self.orchestrator is not None:
            return await self._agentic_search_and_answer(query, chat_history)

        total_token_usage = {"input_tokens": 0, "output_tokens": 0}

        detected_lang = await self.detect_language(query)
        self._accumulate_tokens(total_token_usage)

        uninit_msg = self._get_uninitialized_message(detected_lang)
        if uninit_msg:
            return uninit_msg, [], total_token_usage

        self._reload_db_if_updated()

        # HyDE：條件式生成假設答案
        hyde_text = None
        if self._should_use_hyde(query, detected_lang):
            hyde_text = await self._generate_hypothetical_answer(query, detected_lang)
            self._accumulate_tokens(total_token_usage)

        # 檢索為 CPU-bound（encode / index.search / reranker.predict）同步運算，
        # 移至 executor 執行以免阻塞 event loop。方法入口自取 _db 快照（見 design D2）。
        # 經全行程共用的 CPU 閘門（見 run_retrieval）：不卡 event loop、同時只跑一件。
        relevant_texts = await run_retrieval(
            self._search_relevant_texts, query, hyde_text=hyde_text)

        chat_his = chat_history[-CONFIG["MAX_HISTORY_ROUND"]:]
        answer = await self._generate_answer(query, relevant_texts, chat_his, detected_lang)
        self._accumulate_tokens(total_token_usage)

        chat_history.append({
            "User": query,
            "Assistant": answer,
        })

        self._log_query_result(query, relevant_texts, answer, total_token_usage)

        return answer, relevant_texts, total_token_usage

    async def detect_language(self, text: str):
        """
        Detect the language of the given text
        
        Args:
            text: Text to detect language
            
        Returns:
            Detected language
        """
        try:
            prompt = LANGUAGE_DETECTION_PROMPT.format(query=text)
            response = await self.llm_service.generate_response(prompt)
            return response.strip()
        except Exception as e:
            logger.error(f"Language detection error: {str(e)}")
            return "english"

    def _should_use_hyde(self, query: str, lang: str = "") -> bool:
        """
        純規則判斷是否啟用 HyDE

        Args:
            query: 使用者查詢
            lang: 偵測到的語言（若為英文則一律啟用 HyDE，因跨語言落差較大）

        Returns:
            bool: True 表示應使用 HyDE
        """
        if not CONFIG["ENABLE_HYDE"]:
            return False
        # 英文查詢一律啟用 HyDE（FAQ 內容為中文，跨語言落差天生較大）
        if lang and lang not in ("台灣繁體中文", "zh-TW"):
            return True
        query = query.strip()
        # 中文短查詢（字元數 ≤ 10）
        if len(query) <= 10:
            return True
        # 中文口語詞（句首問候語或模糊詞，非一般問句助詞）
        # 「如何」、「怎麼」不列入：這類詞常出現在明確的長查詢中（如「如何申請院內帳號」），
        # 短查詢已由 len(query) <= 10 覆蓋，不需再重複觸發
        colloquial_patterns = ["請問", "想問", "怎麼辦", "可以嗎"]
        if any(p in query for p in colloquial_patterns):
            return True
        return False

    async def _generate_hypothetical_answer(self, query: str, lang: str) -> Optional[str]:
        """
        生成假設性答案用於 HyDE 檢索

        Args:
            query: 使用者問題
            lang: 偵測到的語言

        Returns:
            假設性答案文字，若生成失敗回傳 None（caller 會改用原始 query 搜尋）
        """
        try:
            if lang == "台灣繁體中文" or lang == "zh-TW":
                prompt = HYDE_PROMPT.format(query=query)
            else:
                prompt = HYDE_PROMPT_EN.format(query=query)
            return await self.llm_service.generate_response(prompt)
        except Exception as e:
            logger.error(f"HyDE generation error: {str(e)}")
            return None  # fallback：caller 會改用原始 query 搜尋

    def _accumulate_tokens(self, total: dict) -> None:
        """將最後一次 LLM 呼叫的 token 累加到 total"""
        total["input_tokens"] += self.llm_service.last_token_usage.get("input_tokens", 0)
        total["output_tokens"] += self.llm_service.last_token_usage.get("output_tokens", 0)

    def _search_relevant_texts(self, query: str, hyde_text: Optional[str] = None,
                               rerank_candidates: Optional[int] = None,
                               rerank_max_chars: Optional[int] = None,
                               with_contact: bool = False) -> List[Dict]:
        """
        Search relevant texts with threshold filtering and optional reranking.

        Encoding goes through `_encode_texts`, which applies the configured
        embedding prompt style (`EMBEDDING_PROMPT_STYLE`) — E5 prefixes,
        EmbeddingGemma's built-in prompts, or none.

        Args:
            query: User's question
            hyde_text: Optional hypothetical answer text for HyDE retrieval.
                       When provided, dual retrieval runs: FAISS search is performed
                       with both the raw query (encoded with role="query") and the
                       HyDE answer (role="document"), candidates are merged+deduplicated,
                       and the reranker scores them with the original query.
                       This prevents HyDE drift from dropping the correct document
                       out of the candidate pool (e.g. short queries like「如何申請VPN？」
                       where LLM-generated hypotheticals may omit the acronym).
            rerank_candidates: 選用。每個查詢向量從 FAISS 取幾筆候選交給重排序；
                       None＝預設（有 reranker 時 top-k + 2）。重排序是檢索最花時間
                       的一步，少比幾筆就快一點。
            rerank_max_chars: 選用。每筆候選送進重排序時最多幾個字（標題＋內文
                       一起算）；None＝不切。只影響打分，回傳的文件仍是完整的。
                       調整以上兩個參數會改變分數分布，RERANKER_THRESHOLD
                       可能要跟著重調。
            with_contact: 選用。每筆多一段 `## Contact`（承辦窗口），取自命中的
                       那一列——事後用標題回查不行：（標題, 網址）不唯一，而且
                       auto-update 可能已換掉資料。

        Returns:
            List of relevant texts (may be empty if no results above threshold)
        """
        # 確保模型已初始化
        if self.st_model is None:
            logger.info("模型尚未初始化，正在初始化模型...")
            self._initialize_models()

        # snapshot：確保整個搜尋過程使用同一份 data/index
        db = self._db

        # 如果有 reranker，多取候選進行重排（+2 而非 *2，減少推理次數）
        search_k = CONFIG["TOP_K_RESULTS"] + 2 if self.reranker else CONFIG["TOP_K_RESULTS"]
        if self.reranker and rerank_candidates:
            search_k = rerank_candidates

        # 雙向檢索：HyDE 存在時同時用假設答案與原始 query 檢索，
        # 合併候選後交給 reranker 以原始 query 評分，避免 HyDE 漂移漏掉正解。
        # query 與 HyDE 假設答案是不同 role（前者 query、後者 document），需分別編碼。
        # 別合併成一次 batch encode：gemma 策略根本做不到（兩個 role 是不同方法），
        # 且 e5 下實測反而更慢——batch 會把短 query pad 到長假設答案的長度。
        # 數據與對照組見 CLAUDE.md「Vector Search Flow」第 4 點。
        # 計時（timed_step）只在有人開 step_timings() 時才記，文字版不受影響。
        with timed_step("embed"):
            vector_batches = [self._encode_texts([query], role="query")]
            if hyde_text:
                vector_batches.append(self._encode_texts([hyde_text], role="document"))
            query_vectors = np.vstack(vector_batches)
            query_vectors = query_vectors.astype('float32')
            faiss.normalize_L2(query_vectors)

        with timed_step("faiss"):
            scores, indices = db.index.search(query_vectors, search_k)

        # 合併所有查詢向量的候選，依分數去重（保留最高分）
        candidate_map: Dict[int, float] = {}
        for row_idx in range(indices.shape[0]):
            for i in range(indices.shape[1]):
                idx = int(indices[row_idx][i])
                if idx < 0:
                    continue
                score = float(scores[row_idx][i])
                if idx not in candidate_map or score > candidate_map[idx]:
                    candidate_map[idx] = score
        candidates = sorted(candidate_map.items(), key=lambda x: x[1], reverse=True)

        # Cross-Encoder Reranking
        if self.reranker is not None and len(candidates) >= 1:
            with timed_step("rerank"):
                candidate_texts = [
                    f"{db.data[idx]['title']}\n{db.data[idx]['context']}"
                    for idx, _ in candidates
                ]
                if rerank_max_chars:
                    candidate_texts = [t[:rerank_max_chars] for t in candidate_texts]
                pairs = [[query, text] for text in candidate_texts]
                rerank_scores = self.reranker.predict(pairs)
            reranked = sorted(
                zip(rerank_scores, [idx for idx, _ in candidates]),
                reverse=True
            )
            # Filter by reranker threshold to reduce irrelevant content passed to LLM
            threshold = CONFIG["RERANKER_THRESHOLD"]
            top_reranked = [(score, idx) for score, idx in reranked[:CONFIG["TOP_K_RESULTS"]]
                            if score >= threshold]
            if not top_reranked:
                if self.debug:
                    logger.info(
                        f"All reranked results below RERANKER_THRESHOLD ({threshold:.2f}), "
                        f"top score was {reranked[0][0]:.2f}"
                    )
                return []
            final_indices = [idx for _, idx in top_reranked]
        else:
            final_indices = [idx for idx, _ in candidates[:CONFIG["TOP_K_RESULTS"]]]

        relevant_texts = [
            f"## Title \n\n{db.data[i]['title']}\n\n## Context \n\n{db.data[i]['context']}\n\n## Source \n\n{db.data[i]['url']}"
            for i in final_indices
        ]
        if with_contact:
            relevant_texts = [
                f"{text}\n\n## Contact \n\n{_clean_contact(db.data[i].get('contact'))}"
                for text, i in zip(relevant_texts, final_indices)
            ]

        # Reverse the order of relevant texts
        relevant_texts.reverse()

        if self.debug:
            logger.info(f"Relevant texts: {relevant_texts}")

        return relevant_texts

    async def _format_prompt(self, query: str, relevant_texts: List[Dict], history: List[Dict], lang: str = "zh") -> str:
        """
        Format the prompt for the LLM
        
        Args:
            query: User's question
            relevant_texts: List of relevant texts
            lang: Language of the query
            history: Conversation history (context caching)
            
        Returns:
            Formatted prompt
        """
        chat_history_text = "\n".join([f"User: {h['User']}\nAssistant: {h['Assistant']}" for h in history])

        if lang == "台灣繁體中文" or lang == "zh-TW":
            prompt = QA_PROMPT.format(
                query=query,
                context="\n\n".join(relevant_texts),
                lang=lang,
                previous_chat=chat_history_text
            )
        else:
            prompt = QA_PROMPT_EN.format(
                query=query,
                context="\n\n".join(relevant_texts),
                lang=lang,
                previous_chat=chat_history_text
            )
        return prompt

    async def _generate_answer(self, query: str, relevant_texts: List[Dict], history: List[Dict], detected_lang: str) -> str:
        """
        Generate answer

        Args:
            query: User's question
            relevant_texts: List of relevant texts
            history: Conversation history (context caching)
            detected_lang: Detected language

        Returns:
            Generated answer
        """
        prompt = await self._format_prompt(query, relevant_texts, history, detected_lang)
        response = await self.llm_service.generate_response(prompt)
        return response

    @_isolated_token_usage_stream
    async def search_and_answer_stream(self, query: str, chat_history: List[Dict]):
        """
        Search relevant texts and generate streaming answer with dynamic status events.

        Args:
            query: User's question
            chat_history: Conversation history (context caching)

        Yields:
            dict: Contains 'status' for stage updates, 'chunk' for text chunks,
                  'sources' for source data, 'done' for completion, or 'error' for errors
        """
        # Agentic RAG 路徑（AGENTIC_MODE=true 且 orchestrator 初始化成功）
        if self.orchestrator is not None:
            async for event in self._agentic_search_and_answer_stream(query, chat_history):
                yield event
            return

        total_token_usage = {"input_tokens": 0, "output_tokens": 0}

        # Stage 1: 語言偵測（尚未知道語言，直接送雙語）
        analyzing = HYDE_STATUS_MESSAGES.get("analyzing", {})
        yield {"type": "status", "zh": analyzing.get("zh", ""), "en": analyzing.get("en", "")}
        detected_lang = await self.detect_language(query)
        self._accumulate_tokens(total_token_usage)

        # 送出雙語 status 訊息，讓前端根據介面語言選擇
        def status_msg(key: str) -> dict:
            msgs = HYDE_STATUS_MESSAGES.get(key, {})
            return {"type": "status", "zh": msgs.get("zh", ""), "en": msgs.get("en", "")}

        uninit_msg = self._get_uninitialized_message(detected_lang)
        if uninit_msg:
            yield {"type": "chunk", "content": uninit_msg}
            yield {"type": "done", "answer": uninit_msg, "chat_history": chat_history, "token_usage": total_token_usage}
            return

        self._reload_db_if_updated()

        # Stage 2 (條件式): HyDE 假設答案生成
        hyde_text = None
        if self._should_use_hyde(query, detected_lang):
            yield status_msg("generating_hypothesis")
            hyde_text = await self._generate_hypothetical_answer(query, detected_lang)
            self._accumulate_tokens(total_token_usage)

        # Stage 3: 搜尋
        yield status_msg("searching")
        # 檢索 CPU-bound 同步運算移至 executor，避免阻塞 event loop（見 design D2/D3）。
        # 經全行程共用的 CPU 閘門（見 run_retrieval）：不卡 event loop、同時只跑一件。
        relevant_texts = await run_retrieval(
            self._search_relevant_texts, query, hyde_text=hyde_text)

        # 回傳來源資料
        yield {"type": "sources", "content": relevant_texts}

        # Stage 4 (條件式): 無結果提示
        if not relevant_texts:
            yield status_msg("no_results")

        # Stage 5: 生成回答
        yield status_msg("generating")
        chat_his = chat_history[-CONFIG["MAX_HISTORY_ROUND"]:]
        prompt = await self._format_prompt(query, relevant_texts, chat_his, detected_lang)

        full_answer = ""
        async for chunk in self.llm_service.generate_response_stream(prompt):
            full_answer += chunk
            yield {"type": "chunk", "content": chunk}

        # `last_token_usage` 是 llm_service 上的共用欄位，併發請求可能互相覆寫。
        # `search_and_answer_stream` 掛了 `@_isolated_token_usage_stream`，整個
        # 串流期間都在本請求專屬的槽裡，所以這裡讀到的一定是自己那一筆。
        self._accumulate_tokens(total_token_usage)

        chat_history.append({
            "User": query,
            "Assistant": full_answer,
        })

        self._log_query_result(query, relevant_texts, full_answer, total_token_usage)

        yield {"type": "done", "answer": full_answer, "chat_history": chat_history, "token_usage": total_token_usage}
