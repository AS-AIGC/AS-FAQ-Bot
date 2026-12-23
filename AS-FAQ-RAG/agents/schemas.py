"""
Agentic RAG 共用資料結構

所有 agent 之間傳遞的結構化物件定義於此，
sources 對外仍維持與 vanilla 路徑相同的 markdown 字串格式（向後相容）。
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass
class TriageResult:
    """Triage Agent 輸出：語言偵測 + 意圖分類 + 單位路由 + 脈絡改寫"""
    language: str = "zh-TW"          # zh-TW | en
    intent: str = "faq"              # faq | meta（詢問對話本身）| chitchat | out_of_scope
    standalone_query: str = ""       # 結合對話歷史改寫後的獨立問題
    categories: List[str] = field(default_factory=list)
    search_queries: List[str] = field(default_factory=list)
    is_complex: bool = False
    fallback_used: bool = False      # JSON 解析失敗時為 True（退化為 vanilla 行為）

    @property
    def is_chinese(self) -> bool:
        return self.language in ("zh-TW", "台灣繁體中文")


@dataclass
class RetrievedChunk:
    """結構化檢索結果（取代 vanilla 的純字串），供引用標註與 trace 使用"""
    doc_id: int                      # 對應 db.data 的列索引（去重用）
    title: str = ""
    context: str = ""
    url: str = ""
    category: str = ""
    contact: str = ""
    score: float = 0.0               # reranker 分數；無 reranker 時為 RRF 分數
    query_source: str = ""           # 首先命中此 chunk 的查詢字串

    def to_legacy_source(self) -> str:
        """轉成與 vanilla 路徑完全相同的 markdown 字串格式（前端相容）"""
        return f"## Title \n\n{self.title}\n\n## Context \n\n{self.context}\n\n## Source \n\n{self.url}"


@dataclass
class SufficiencyVerdict:
    """Sufficient Context Agent 輸出：足夠？缺什麼？下輪搜什麼？"""
    sufficient: bool = True
    answerable_sub_questions: List[str] = field(default_factory=list)
    missing_information: List[str] = field(default_factory=list)
    suggested_queries: List[str] = field(default_factory=list)
    reason: str = ""
    fallback_used: bool = False      # JSON 解析失敗時為 True（視為 sufficient）


@dataclass
class IterationRecord:
    """單輪檢索紀錄（trace 用）"""
    queries: List[str] = field(default_factory=list)
    added_count: int = 0


@dataclass
class AgenticTrace:
    """可稽核紀錄：每輪查詢、每輪 verdict（寫入結構化 log，不回傳前端）"""
    original_query: str = ""
    triage: Optional[TriageResult] = None
    iterations: List[IterationRecord] = field(default_factory=list)
    verdicts: List[SufficiencyVerdict] = field(default_factory=list)


@dataclass
class AgenticResult:
    """Orchestrator 最終輸出"""
    answer: str = ""
    sources: List[str] = field(default_factory=list)   # legacy markdown 字串（僅實際引用項）
    token_usage: Dict[str, int] = field(default_factory=lambda: {"input_tokens": 0, "output_tokens": 0})
    meta: Dict = field(default_factory=dict)
    trace: Optional[AgenticTrace] = None
