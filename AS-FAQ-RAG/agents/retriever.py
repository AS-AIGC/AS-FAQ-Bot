"""
③ Retriever（搜尋扇出 + Cross-corpus category 過濾 + RRF 合併）

純程式邏輯，無 LLM 呼叫：
1. 多查詢扇出：每個查詢各取 top-k 候選，以 RRF（Reciprocal Rank Fusion）合併排序
2. Category 過濾：維持單一 index，依 Triage 的 categories 做 metadata 後過濾，
   不足額時以全庫結果補滿（路由錯誤只影響排序，不影響可達性）
3. Cross-Encoder reranker 以「原始問題」（非檢索查詢）重排，沿用 RERANKER_THRESHOLD 過濾
4. 回傳結構化 RetrievedChunk（相關性由高到低；synthesizer 再做最相關放最後的反轉）
"""

import logging
from typing import Dict, FrozenSet, List

import faiss

from agents.schemas import RetrievedChunk
from utils.respond import CONFIG

logger = logging.getLogger(__name__)

# RRF 標準常數：rank 越前面貢獻越大，60 為原論文建議值
_RRF_K = 60

# 候選池比 MAX_CONTEXT_CHUNKS 多出的名額；category 過濾時這些名額
# 保留給全庫最佳結果，確保路由錯誤只影響排序、不影響可達性
_POOL_HEADROOM = 4


class AgenticRetriever:
    """搜尋扇出 retriever：共用 SearchQASystem 的 embedding model、FAISS index 與 reranker"""

    def __init__(self, qa_system):
        self.qa = qa_system

    def fanout(
        self,
        queries: List[str],
        categories: List[str],
        rerank_query: str,
        exclude_ids: FrozenSet[int] = frozenset(),
    ) -> List[RetrievedChunk]:
        """
        多查詢扇出檢索

        Args:
            queries: 檢索查詢清單（上限 MAX_FANOUT_QUERIES）
            categories: Triage 路由出的分類（空 = 全庫搜尋）
            rerank_query: reranker 評分用的原始問題（standalone_query）
            exclude_ids: 已取得的 chunk doc_id（迭代第二輪起排除，只回傳新增項）

        Returns:
            新增的 RetrievedChunk 清單，相關性由高到低，上限 MAX_CONTEXT_CHUNKS
        """
        qa = self.qa
        if qa.st_model is None:
            qa._initialize_models()

        # snapshot：確保整個搜尋過程使用同一份 data/index
        db = qa._db
        if db.index is None or not db.data:
            return []

        queries = [q.strip() for q in queries if q and q.strip()]
        queries = queries[:CONFIG["MAX_FANOUT_QUERIES"]]
        if not queries:
            return []

        # 每個查詢取較多候選（top_k * 3），讓 category 過濾後仍有足夠的池
        search_k = min(CONFIG["TOP_K_RESULTS"] * 3, len(db.data))

        query_vectors = qa._encode_texts(queries, role="query")
        query_vectors = query_vectors.astype('float32')
        faiss.normalize_L2(query_vectors)
        _, indices = db.index.search(query_vectors, search_k)

        # RRF 合併所有查詢的候選
        rrf_scores: Dict[int, float] = {}
        first_query: Dict[int, str] = {}
        for qi in range(indices.shape[0]):
            for rank in range(indices.shape[1]):
                idx = int(indices[qi][rank])
                if idx < 0:
                    continue
                rrf_scores[idx] = rrf_scores.get(idx, 0.0) + 1.0 / (_RRF_K + rank + 1)
                first_query.setdefault(idx, queries[qi])

        ranked = sorted(rrf_scores.items(), key=lambda x: x[1], reverse=True)
        ranked = [item for item in ranked if item[0] not in exclude_ids]

        # 候選池上限：rerank 成本可控，又比單查詢的 top_k+2 寬
        pool_size = CONFIG["MAX_CONTEXT_CHUNKS"] + _POOL_HEADROOM

        # category 過濾：相符者優先進入候選池，但至多佔 MAX_CONTEXT_CHUNKS 名額，
        # 剩餘名額保留給全庫最佳結果、由 reranker 以原始問題決勝——
        # 否則相符者塞滿池子時，正確文件會在 rerank 前就被擠掉（可達性被破壞）
        if categories:
            category_set = set(categories)
            matched = [item for item in ranked if db.data[item[0]].get("category") in category_set]
            others = [item for item in ranked if db.data[item[0]].get("category") not in category_set]
            matched_cap = CONFIG["MAX_CONTEXT_CHUNKS"]
            ranked = matched[:matched_cap] + others + matched[matched_cap:]

        candidates = ranked[:pool_size]
        if not candidates:
            return []

        if qa.reranker is not None:
            pairs = [
                [rerank_query, f"{db.data[idx]['title']}\n{db.data[idx]['context']}"]
                for idx, _ in candidates
            ]
            rerank_scores = qa.reranker.predict(pairs)
            reranked = sorted(
                zip(rerank_scores, [idx for idx, _ in candidates]),
                reverse=True,
            )
            threshold = CONFIG["RERANKER_THRESHOLD"]
            selected = [
                (float(score), idx)
                for score, idx in reranked[:CONFIG["MAX_CONTEXT_CHUNKS"]]
                if score >= threshold
            ]
        else:
            selected = [
                (float(score), idx)
                for idx, score in candidates[:CONFIG["MAX_CONTEXT_CHUNKS"]]
            ]

        chunks = []
        for score, idx in selected:
            row = db.data[idx]
            chunks.append(RetrievedChunk(
                doc_id=idx,
                title=row.get("title", ""),
                context=row.get("context", ""),
                url=row.get("url", ""),
                category=row.get("category", ""),
                contact=row.get("contact", ""),
                score=score,
                query_source=first_query.get(idx, ""),
            ))

        if qa.debug:
            logger.info(f"Fanout queries: {queries}, categories: {categories}, retrieved {len(chunks)} chunks")

        return chunks
