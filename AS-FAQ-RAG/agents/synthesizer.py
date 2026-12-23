"""
⑤ Synthesizer（有依據、可稽核的最終生成）

使用主 LLM 生成附引用編號 [n] 的 grounded 答案：
- chunk 以 [1]、[2] 編號提供，沿用「最相關放最後」的 lost-in-the-middle 緩解
- 資料不足時誠實說明，並附 Sufficiency 給的 missing_information 與承辦窗口
- 引用後處理：sources 只回傳實際被引用的 chunk；
  答案完全沒有引用標註時 fallback 回傳全部 chunk（行為不劣於現況）
- chitchat / out_of_scope 由 direct_reply 直接回覆（跳過整個檢索流程）
"""

import logging
import re
from typing import Dict, List, Optional, Tuple

from agents.prompts import (
    DIRECT_REPLY_PROMPT,
    META_REPLY_PROMPT,
    SYNTHESIS_PROMPT,
    SYNTHESIS_PROMPT_EN,
    format_chat_history,
    format_numbered_chunks,
)
from agents.schemas import RetrievedChunk, SufficiencyVerdict, TriageResult

logger = logging.getLogger(__name__)

# 支援單一與合併寫法：[7]、[2, 3, 4, 7]、[2、3]
_CITATION_RE = re.compile(r"\[(\d+(?:\s*[,、]\s*\d+)*)\]")

_INTENT_DESC = {
    "chitchat": {"zh": "寒暄或閒聊", "en": "a greeting or casual chat"},
    "out_of_scope": {"zh": "與中央研究院業務無關的問題", "en": "a question unrelated to Academia Sinica"},
}


def extract_citation_numbers(answer: str) -> List[int]:
    """從答案抽出所有 [n] / [n, m] 引用編號（去重、由小到大）"""
    numbers = set()
    for group in _CITATION_RE.findall(answer):
        for part in re.split(r"[,、]", group):
            numbers.add(int(part.strip()))
    return sorted(numbers)


def renumber_citations(answer: str, presented_chunks: List[RetrievedChunk]) -> Tuple[str, List[tuple]]:
    """
    把答案中的有效引用編號依「首次出現順序」重編為從 1 開始
    （prompt 中的 chunk 編號是位置序，只引用一筆時可能出現孤伶伶的 [8]）。
    合併寫法 [2, 3] 一併改寫為單編號格式 [1][2]；超出範圍的編號保留原樣（不入對照表）。

    Returns:
        (重編後答案, [(新編號, chunk)])；無有效引用時回傳 (原答案, [])
    """
    mapping: Dict[int, int] = {}
    for match in _CITATION_RE.finditer(answer):
        for part in re.split(r"[,、]", match.group(1)):
            old = int(part.strip())
            if 1 <= old <= len(presented_chunks) and old not in mapping:
                mapping[old] = len(mapping) + 1
    if not mapping:
        return answer, []

    def _rewrite(match):
        parts = [int(p.strip()) for p in re.split(r"[,、]", match.group(1))]
        return "".join(f"[{mapping.get(p, p)}]" for p in parts)

    new_answer = _CITATION_RE.sub(_rewrite, answer)
    cited = [
        (new, presented_chunks[old - 1])
        for old, new in sorted(mapping.items(), key=lambda kv: kv[1])
    ]
    return new_answer, cited


def _footer_from_cited(cited: List[tuple], zh: bool) -> str:
    """依 (編號, chunk) 清單組出「參考資料」對照表"""
    heading = "參考資料" if zh else "References"
    lines = [f"\n\n---\n**{heading}**\n"]
    for n, chunk in cited:
        title = chunk.title or chunk.url
        if chunk.url:
            lines.append(f"- [{n}] [{title}]({chunk.url})")
        else:
            lines.append(f"- [{n}] {title}")
    return "\n".join(lines)


class CitationStreamRewriter:
    """
    串流引用編號即時重編器（方案 A）。

    逐 chunk 接收 LLM 輸出，遇到 "[" 暫扣文字直到能判斷是否為引用標註：
    - 是（中括號內只有數字、逗號、頓號）→ 依首次出現順序重編為 [1] 起跳後放行，
      合併寫法 [2, 3] 改寫為單編號格式 [2][3]，超出範圍編號保留原樣
    - 不是（如 markdown 連結 [文字](url)）→ 原樣放行
    使用者從串流一開始就只看到重編後的編號，不會有 done 重新渲染時的編號閃動。
    處理 "[" 與 "]" 被切在不同 chunk 的邊界情況。
    """

    # 暫扣上限：超過仍未閉合就視為非引用直接放行，避免長文被卡住
    MAX_PENDING = 32

    _CITATION_INNER_RE = re.compile(r"\d+(?:\s*[,、]\s*\d+)*")
    _PARTIAL_INNER_RE = re.compile(r"[\d,、\s]*")

    def __init__(self, num_chunks: int):
        self.num_chunks = num_chunks
        self.mapping: Dict[int, int] = {}   # 原始編號 → 新編號（首次出現順序）
        self._pending = ""                  # 自最後一個未判定 "[" 起的暫扣文字

    def feed(self, text: str) -> str:
        """接收新 chunk，回傳可立即放行的（已重編）文字"""
        buf = self._pending + text
        self._pending = ""
        out = []
        i = 0
        while i < len(buf):
            ch = buf[i]
            if ch != "[":
                out.append(ch)
                i += 1
                continue
            j = buf.find("]", i + 1)
            if j == -1:
                inner = buf[i + 1:]
                # 尚未閉合：內容仍可能是引用 → 暫扣等下一個 chunk；否則放行 "[" 繼續掃
                if len(inner) <= self.MAX_PENDING and self._PARTIAL_INNER_RE.fullmatch(inner):
                    self._pending = buf[i:]
                    break
                out.append(ch)
                i += 1
                continue
            inner = buf[i + 1:j]
            if self._CITATION_INNER_RE.fullmatch(inner):
                out.append(self._rewrite_group(inner))
                i = j + 1
            else:
                # 非引用：只放行 "["，其餘重新掃描（內文可能還有引用）
                out.append(ch)
                i += 1
        return "".join(out)

    def flush(self) -> str:
        """串流結束：放行殘留的暫扣文字（未閉合的 "[..." 原樣輸出）"""
        out = self._pending
        self._pending = ""
        return out

    def _rewrite_group(self, inner: str) -> str:
        rewritten = []
        for part in re.split(r"[,、]", inner):
            old = int(part.strip())
            if 1 <= old <= self.num_chunks:
                if old not in self.mapping:
                    self.mapping[old] = len(self.mapping) + 1
                rewritten.append(f"[{self.mapping[old]}]")
            else:
                rewritten.append(f"[{old}]")
        return "".join(rewritten)

    def cited_chunks(self, presented_chunks: List[RetrievedChunk]) -> List[tuple]:
        """回傳實際被引用的 (新編號, chunk)，依新編號排序"""
        return [
            (new, presented_chunks[old - 1])
            for old, new in sorted(self.mapping.items(), key=lambda kv: kv[1])
        ]


def finalize_answer(answer: str, presented_chunks: List[RetrievedChunk], zh: bool) -> Tuple[str, List[str], str]:
    """
    答案後處理：引用編號重編（從 1 開始）→ 附「參考資料」對照表。

    Returns:
        (最終答案, cited_sources, footer)：
        - cited_sources 只含實際被引用的 chunk（legacy markdown 格式）；
          答案完全沒有引用標註（模型不配合）時 fallback 回傳全部 chunk
        - footer 供串流模式補發 chunk 用（無引用時為空字串）
    """
    new_answer, cited = renumber_citations(answer, presented_chunks)
    if not cited:
        return answer, [c.to_legacy_source() for c in presented_chunks], ""
    footer = _footer_from_cited(cited, zh)
    return new_answer + footer, [chunk.to_legacy_source() for _, chunk in cited], footer


def finalize_streamed_answer(
    rewriter: CitationStreamRewriter,
    presented_chunks: List[RetrievedChunk],
    zh: bool,
) -> Tuple[List[str], str]:
    """
    串流結束後依 rewriter 累積的引用對應組出後處理結果
    （正文已由 rewriter 即時重編，不需再改寫）。

    Returns:
        (cited_sources, footer)：無任何引用時 sources fallback 全部 chunk、footer 為空字串
    """
    cited = rewriter.cited_chunks(presented_chunks)
    if not cited:
        return [c.to_legacy_source() for c in presented_chunks], ""
    return [chunk.to_legacy_source() for _, chunk in cited], _footer_from_cited(cited, zh)


class Synthesizer:
    """最終生成 agent：使用主 LLM（現行 DEFAULT_LLM_PROVIDER）"""

    def __init__(self, llm_service):
        self.llm_service = llm_service

    def build_prompt(
        self,
        triage: TriageResult,
        chunks: List[RetrievedChunk],
        verdict: Optional[SufficiencyVerdict],
        history: List[Dict],
    ) -> Tuple[str, List[RetrievedChunk]]:
        """
        組合 synthesis prompt

        Returns:
            (prompt, presented_chunks)：presented_chunks 為進入 prompt 的呈現順序
            （最相關放最後），引用編號 [n] 對應 presented_chunks[n-1]。
        """
        zh = triage.is_chinese
        # 最相關放最後（chunks 為相關性由高到低）—— lost-in-the-middle 緩解
        presented_chunks = list(reversed(chunks))

        numbered_chunks = format_numbered_chunks(presented_chunks)
        if not numbered_chunks:
            numbered_chunks = "（目前資料庫中沒有檢索到相關資料）" if zh else "(no relevant materials were retrieved)"

        missing = verdict.missing_information if verdict else []
        missing_text = "、".join(missing) if missing else ("無" if zh else "none")

        contact_pairs = self._collect_contacts(chunks)
        if not contact_pairs:
            contacts_text = "無" if zh else "none"
        elif len(contact_pairs) == 1:
            # 只有一個窗口：沒有「挑哪個」的問題，直接給窗口即可，不需附承辦項目
            contacts_text = contact_pairs[0][0]
        else:
            label = "承辦" if zh else "handles"
            contacts_text = "；".join(
                f"{contact}（{label}：{scope}）" if scope else contact
                for contact, scope in contact_pairs
            )

        template = SYNTHESIS_PROMPT if zh else SYNTHESIS_PROMPT_EN
        prompt = template.format(
            missing_information=missing_text,
            contacts=contacts_text,
            lang="台灣繁體中文" if zh else "English (US)",
            previous_chat=format_chat_history(history) or ("（無）" if zh else "(none)"),
            numbered_chunks=numbered_chunks,
            standalone_query=triage.standalone_query,
        )
        return prompt, presented_chunks

    def _collect_contacts(self, chunks: List[RetrievedChunk]) -> List[Tuple[str, str]]:
        """收集 (承辦窗口, 承辦項目) 配對（依窗口去重，最多 3 個）。

        承辦項目取首次命中該窗口之 chunk 的 title／category，讓使用者知道窗口的
        資訊來源與負責範圍，而不是只看到一串人名電話（contact 閒置欄位的延伸利用）。
        """
        seen = set()
        pairs: List[Tuple[str, str]] = []
        for chunk in chunks:
            contact = (chunk.contact or "").strip()
            if not contact or contact in seen:
                continue
            seen.add(contact)
            scope = "／".join(p for p in (chunk.title, chunk.category) if p)
            pairs.append((contact, scope))
            if len(pairs) >= 3:
                break
        return pairs

    async def run(
        self,
        triage: TriageResult,
        chunks: List[RetrievedChunk],
        verdict: Optional[SufficiencyVerdict],
        history: List[Dict],
    ) -> Tuple[str, List[str]]:
        """非串流生成，回傳 (answer 含重編引用與參考資料對照表, cited_sources)"""
        prompt, presented_chunks = self.build_prompt(triage, chunks, verdict, history)
        answer = await self.llm_service.generate_response(prompt)
        answer, sources, _ = finalize_answer(answer, presented_chunks, triage.is_chinese)
        return answer, sources

    def build_direct_reply_prompt(self, query: str, triage: TriageResult, history: List[Dict]) -> str:
        zh = triage.is_chinese
        lang = "台灣繁體中文" if zh else "English (US)"
        previous_chat = format_chat_history(history) or ("（無）" if zh else "(none)")
        # meta（詢問對話本身）用專屬 prompt，只依對話歷史如實回答
        if triage.intent == "meta":
            return META_REPLY_PROMPT.format(
                lang=lang,
                previous_chat=previous_chat,
                query=query,
            )
        desc = _INTENT_DESC.get(triage.intent, _INTENT_DESC["chitchat"])
        return DIRECT_REPLY_PROMPT.format(
            intent_desc=desc["zh"] if zh else desc["en"],
            lang=lang,
            previous_chat=previous_chat,
            query=query,
        )

    async def direct_reply(self, query: str, triage: TriageResult, history: List[Dict]) -> str:
        """meta / chitchat / out_of_scope 直接回覆（不檢索）"""
        return await self.llm_service.generate_response(self.build_direct_reply_prompt(query, triage, history))

    async def direct_reply_stream(self, query: str, triage: TriageResult, history: List[Dict]):
        """meta / chitchat / out_of_scope 直接回覆的串流版本"""
        async for chunk in self.llm_service.generate_response_stream(self.build_direct_reply_prompt(query, triage, history)):
            yield chunk
