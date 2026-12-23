"""
Agentic RAG prompt 載入與共用格式化工具

從 config/prompts/prompts.yaml 載入 agentic prompt，
載入失敗時使用內建簡化版 fallback（與 utils/respond.py 的慣例一致）。
"""

import logging
from typing import Dict, List

import yaml

from agents.schemas import RetrievedChunk

logger = logging.getLogger(__name__)

_FALLBACK_PROMPTS = {
    "TRIAGE_PROMPT": (
        "分析使用者輸入並只輸出 JSON。對話歷史：{previous_chat}\n使用者輸入：{query}\n"
        "可用分類：{category_list}\n"
        '輸出：{{"language": "zh-TW 或 en", "intent": "faq | chitchat | out_of_scope", '
        '"standalone_query": "改寫成獨立問題", "categories": [], "search_queries": [], "is_complex": false}}'
    ),
    "QUERY_DECOMPOSE_PROMPT": (
        "把複合問題拆解成最多 {max_fanout} 個子問題並只輸出 JSON。問題：{standalone_query}\n"
        '輸出：{{"sub_questions": [{{"question": "...", "queries": ["..."]}}]}}'
    ),
    "SUFFICIENCY_PROMPT": (
        "判斷檢索資料是否足以回答問題並只輸出 JSON。問題：{standalone_query}\n子問題：{sub_questions}\n"
        "資料：{numbered_chunks}\n已用過的查詢：{used_queries}\n"
        '輸出：{{"sufficient": true, "answerable_sub_questions": [], "missing_information": [], '
        '"suggested_queries": [], "reason": ""}}'
    ),
    "SYNTHESIS_PROMPT": (
        "你是中央研究院的 FAQ 助理。只能根據參考資料回答，引用時標注編號如 [1]，"
        "資料中沒有的資訊請明說「目前資料庫中沒有這部分資訊」。已知缺少：{missing_information}，承辦窗口：{contacts}。\n"
        "對話歷史：{previous_chat}\n參考資料：{numbered_chunks}\n問題：{standalone_query}，以 {lang} 回覆"
    ),
    "SYNTHESIS_PROMPT_EN": (
        "You are the Academia Sinica FAQ assistant. Answer only from the reference materials, "
        "cite with numbers like [1], and say \"this information is not currently in our database\" for anything missing. "
        "Known missing: {missing_information}. Contacts: {contacts}.\n"
        "Previous chat: {previous_chat}\nReference materials: {numbered_chunks}\nQuestion: {standalone_query}, respond in {lang}"
    ),
    "DIRECT_REPLY_PROMPT": (
        "你是中央研究院的 FAQ 助理。使用者的輸入是{intent_desc}，請以 {lang} 簡短友善地回覆，"
        "並提醒使用者你可以回答中研院行政、資訊服務、人事等常見問題。\n"
        "對話歷史：{previous_chat}\n使用者輸入：{query}"
    ),
    "META_REPLY_PROMPT": (
        "你是中央研究院的 FAQ 助理。使用者在詢問你們先前的對話內容，"
        "請只依據對話歷史如實回答，沒有的資訊請誠實說明，以 {lang} 回覆。\n"
        "對話歷史：{previous_chat}\n使用者輸入：{query}"
    ),
}

try:
    with open("config/prompts/prompts.yaml", 'r', encoding='utf-8') as f:
        _prompts = yaml.safe_load(f) or {}
except Exception as e:
    logger.error(f"Error loading agentic prompts from YAML: {e}")
    _prompts = {}

TRIAGE_PROMPT = _prompts.get("TRIAGE_PROMPT", _FALLBACK_PROMPTS["TRIAGE_PROMPT"])
QUERY_DECOMPOSE_PROMPT = _prompts.get("QUERY_DECOMPOSE_PROMPT", _FALLBACK_PROMPTS["QUERY_DECOMPOSE_PROMPT"])
SUFFICIENCY_PROMPT = _prompts.get("SUFFICIENCY_PROMPT", _FALLBACK_PROMPTS["SUFFICIENCY_PROMPT"])
SYNTHESIS_PROMPT = _prompts.get("SYNTHESIS_PROMPT", _FALLBACK_PROMPTS["SYNTHESIS_PROMPT"])
SYNTHESIS_PROMPT_EN = _prompts.get("SYNTHESIS_PROMPT_EN", _FALLBACK_PROMPTS["SYNTHESIS_PROMPT_EN"])
DIRECT_REPLY_PROMPT = _prompts.get("DIRECT_REPLY_PROMPT", _FALLBACK_PROMPTS["DIRECT_REPLY_PROMPT"])
META_REPLY_PROMPT = _prompts.get("META_REPLY_PROMPT", _FALLBACK_PROMPTS["META_REPLY_PROMPT"])


def format_chat_history(history: List[Dict]) -> str:
    """把 chat_history 格式化成 prompt 用的文字（與 vanilla _format_prompt 相同格式）"""
    return "\n".join(f"User: {h['User']}\nAssistant: {h['Assistant']}" for h in history)


def format_numbered_chunks(chunks: List[RetrievedChunk]) -> str:
    """把 chunk 以 [1]、[2] 編號列出，供 sufficiency 判斷與 synthesis 引用標註"""
    blocks = []
    for i, chunk in enumerate(chunks, start=1):
        blocks.append(
            f"[{i}] title: {chunk.title}\n"
            f"category: {chunk.category}\n"
            f"context: {chunk.context}\n"
            f"url: {chunk.url}\n"
            f"contact: {chunk.contact}"
        )
    return "\n\n".join(blocks)
