import os
import json
import pytest
import asyncio
import threading
from unittest.mock import patch, MagicMock, mock_open, AsyncMock
import numpy as np
import faiss
import utils.respond as respond_module
from utils.respond import SearchQASystem, LLMProvider, CONFIG, _DbState
from utils.respond import step_timings, timed_step

# 測試 SearchQASystem 類別，包括資料載入、模型初始化、向量資料庫設置、相關文本搜尋和問答功能。


class SyncThread:
    """替代 threading.Thread，讓背景初始化同步執行，避免測試中的競爭條件"""
    def __init__(self, target=None, **kwargs):
        self.target = target
    def start(self):
        if self.target:
            self.target()
    daemon = True


class TestSearchQASystem:
    """SearchQASystem 的單元測試"""

    def setup_method(self):
        """每個測試前重置 singleton"""
        respond_module._GLOBAL_ST_MODEL = None
        respond_module._GLOBAL_RERANKER = None
        respond_module._RERANKER_INIT_FAILED = False

    @pytest.fixture(autouse=True)
    def _no_real_fs_writes(self):
        """本 class 的測試全面 mock faiss/open；新的原子寫入助手會碰真實檔案系統，
        在此 no-op 掉以免單元測試留下殘留檔。真正的原子換檔 / sidecar 行為由
        TestVectorDbRebuildDetection 以真實 faiss + tmp_path 驗證。"""
        with patch.object(SearchQASystem, '_atomic_write_index'), \
             patch.object(SearchQASystem, '_write_index_meta'):
            yield

    @pytest.fixture(autouse=True)
    def _pin_embedding_prompt_style(self):
        """本 class 的測試全都假設 e5 前綴行為（query:/passage:），且 mock 的 index
        是 e5 建立。EMBEDDING_PROMPT_STYLE 預設為 auto，會依執行環境 .env 的 VECTOR_MODEL
        推斷（gemma 模型 → gemma dispatch），使測試結果隨環境飄移、甚至在 setup 觸發
        非預期重建。故在此固定為 e5，讓 dispatch 與 rebuild 偵測與環境無關。
        需驗 gemma 行為的測試可自行以巢狀 patch.dict 覆寫。"""
        with patch.dict('utils.respond.CONFIG', {'EMBEDDING_PROMPT_STYLE': 'e5'}):
            yield

    @patch('utils.respond.threading.Thread', SyncThread)
    @patch('utils.respond.CrossEncoder')
    @patch('utils.respond.SentenceTransformer')
    @patch('utils.respond.faiss')
    @patch('utils.respond.open', new_callable=mock_open, read_data='category,title,context,url,contact,en_title,en_context\nTest,標題,內容,http://example.com,test@example.com,Title,Content')
    @patch('utils.respond.LLMService')
    @patch('utils.respond.os.path.exists')
    def setup_search_qa_system(self, mock_exists, mock_llm_service, mock_file, mock_faiss, mock_st, mock_ce,
                            csv_path="tests/test.csv", vector_db_path="tests/test.bin", llm_provider=LLMProvider.OLLAMA):
        """設置 SearchQASystem 測試環境"""
        # 模擬文件存在檢查
        mock_exists.return_value = True

        # 模擬 SentenceTransformer
        mock_st_instance = MagicMock()
        mock_st_instance.encode.return_value = np.array([[0.1, 0.2, 0.3, 0.4, 0.5]])
        mock_st_instance.get_sentence_embedding_dimension.return_value = 5
        mock_st.return_value = mock_st_instance

        # 模擬 FAISS（使用 Inner Product + cosine similarity 分數）
        mock_index = MagicMock()
        mock_index.search.return_value = (np.array([[0.8, 0.7, 0.5]]), np.array([[0, 1, 2]]))
        mock_index.metric_type = 0
        mock_index.ntotal = 1  # 與預設 1 筆 CSV 資料一致，避免觸發筆數不符重建
        mock_index.d = 5       # 與目前模型維度一致，避免觸發 legacy 維度不符重建
        mock_faiss.read_index.return_value = mock_index
        mock_faiss.METRIC_INNER_PRODUCT = 0

        # 模擬 CrossEncoder reranker
        mock_ce_instance = MagicMock()
        mock_ce_instance.predict.return_value = np.array([0.9, 0.8, 0.7])
        mock_ce.return_value = mock_ce_instance

        # 模擬 LLMService 並使用 AsyncMock 模擬異步 generate_response
        mock_llm_instance = MagicMock()
        mock_llm_instance.generate_response = AsyncMock()
        mock_llm_instance.last_token_usage = {"input_tokens": 10, "output_tokens": 20}
        mock_llm_service.return_value = mock_llm_instance

        # 創建系統（SyncThread 確保初始化同步完成）
        system = SearchQASystem(
            csv_path=csv_path,
            vector_db_path=vector_db_path,
            llm_provider=llm_provider
        )

        return system, mock_st_instance, mock_index, mock_llm_instance

    def test_load_data(self):
        """測試載入數據"""
        system, _, _, _ = self.setup_search_qa_system()
        assert len(system._db.data) == 1
        assert system._db.data[0]['title'] == '標題'
        assert system._db.data[0]['context'] == '內容'
        assert system._db.data[0]['url'] == 'http://example.com'

    def test_load_data_from_csv_returns_list(self):
        """_load_data_from_csv 回傳 list，不修改 self.data"""
        system, _, _, _ = self.setup_search_qa_system()
        csv_content = 'category,title,context,url,contact\nTest,新標題,新內容,http://new.com,new@test.com'
        original_data = system._db.data

        with patch('utils.respond.open', new_callable=mock_open, read_data=csv_content):
            result = system._load_data_from_csv()

        assert isinstance(result, list)
        assert len(result) == 1
        assert result[0]['title'] == '新標題'
        assert result[0]['context'] == '新內容'
        # self._db.data 不應被修改
        assert system._db.data is original_data

    def test_load_data_from_csv_file_not_found(self):
        """_load_data_from_csv 找不到檔案時應 raise FileNotFoundError"""
        system, _, _, _ = self.setup_search_qa_system()

        with patch('utils.respond.open', side_effect=FileNotFoundError):
            with pytest.raises(FileNotFoundError):
                system._load_data_from_csv()

    def test_load_data_from_csv_skips_empty_and_na_context(self):
        """_load_data_from_csv 應跳過 context 為空/空白/N/A 的 row，只載入 context 有內容的 row"""
        system, _, _, _ = self.setup_search_qa_system()
        # Four rows:
        #  1) context = "N/A"                → skipped
        #  2) context = ""                   → skipped
        #  3) context = "   " (whitespace)   → skipped
        #  4) context = "有效內容"           → kept
        csv_content = (
            'category,title,context,url,contact\n'
            'A,專利要點,N/A,http://a.com,a@test.com\n'
            'B,空內容,,http://b.com,b@test.com\n'
            'C,空白內容,   ,http://c.com,c@test.com\n'
            'D,有效條目,有效內容,http://d.com,d@test.com\n'
        )

        with patch('utils.respond.open', new_callable=mock_open, read_data=csv_content):
            result = system._load_data_from_csv()

        assert len(result) == 1
        assert result[0]['title'] == '有效條目'
        assert result[0]['context'] == '有效內容'

    def test_load_data_from_csv_skips_na_case_insensitive(self):
        """_load_data_from_csv 對 N/A 大小寫不敏感，且忽略前後空白"""
        system, _, _, _ = self.setup_search_qa_system()
        csv_content = (
            'category,title,context,url,contact\n'
            'A,t1,n/a,u,c\n'
            'B,t2, N/A ,u,c\n'
            'C,t3,N/a,u,c\n'
            'D,t4,實際內容,u,c\n'
        )

        with patch('utils.respond.open', new_callable=mock_open, read_data=csv_content):
            result = system._load_data_from_csv()

        assert len(result) == 1
        assert result[0]['title'] == 't4'

    def test_build_index_returns_faiss_index(self):
        """_build_index 回傳 FAISS index，不修改 self.index"""
        system, mock_st, mock_index, _ = self.setup_search_qa_system()
        original_index = system._db.index
        data = [{'title': '標題', 'context': '內容'}]

        with patch('utils.respond.faiss') as mock_faiss:
            mock_new_index = MagicMock()
            mock_faiss.IndexFlatIP.return_value = mock_new_index
            mock_faiss.normalize_L2 = MagicMock()
            system.st_model.encode.return_value = np.array([[0.1, 0.2, 0.3]])

            result = system._build_index(data)

        mock_faiss.IndexFlatIP.assert_called_once()
        mock_faiss.normalize_L2.assert_called_once()
        assert result is mock_new_index
        # self._db.index 不應被修改
        assert system._db.index is original_index

    def test_build_index_empty_data_raises(self):
        """_build_index 收到空資料時明確 raise，避免 embeddings.shape[1] 拋出難解 IndexError"""
        system, _, _, _ = self.setup_search_qa_system()
        with pytest.raises(ValueError):
            system._build_index([])

    def test_update_vector_database_atomic_swap(self):
        """_update_vector_database 用 atomic swap 切換 data/index，失敗時不修改現有狀態"""
        system, _, mock_index, _ = self.setup_search_qa_system()

        new_csv = 'category,title,context,url,contact\nTest,更新標題,更新內容,http://updated.com,u@test.com'
        with patch('utils.respond.open', new_callable=mock_open, read_data=new_csv):
            with patch('utils.respond.faiss') as mock_faiss:
                mock_new_index = MagicMock()
                mock_faiss.IndexFlatIP.return_value = mock_new_index
                mock_faiss.normalize_L2 = MagicMock()
                mock_faiss.write_index = MagicMock()
                mock_faiss.METRIC_INNER_PRODUCT = 0
                system.st_model.encode.return_value = np.array([[0.1, 0.2, 0.3]])
                with patch('utils.respond.os.path.getmtime', return_value=9999.0):
                    system._update_vector_database()

        # data 和 index 都應已切換為新版本（單一 _DbState 物件）
        assert len(system._db.data) == 1
        assert system._db.data[0]['title'] == '更新標題'
        assert system._db.index is mock_new_index
        assert system.last_db_modified_time == 9999.0

    def test_update_vector_database_no_change_on_error(self):
        """_update_vector_database CSV 讀取失敗時，data/index 維持原狀"""
        system, _, _, _ = self.setup_search_qa_system()
        original_db = system._db

        with patch('utils.respond.open', side_effect=FileNotFoundError):
            system._update_vector_database()

        assert system._db is original_db

    def test_initialize_models(self):
        """測試初始化模型"""
        system, mock_st_instance, _, _ = self.setup_search_qa_system()
        assert system.st_model == mock_st_instance

    @patch('utils.respond.threading.Thread', SyncThread)
    @patch('utils.respond.os.path.exists')
    def test_setup_vector_database_new(self, mock_exists):
        """測試設置向量數據庫 - 創建新的（使用 IndexFlatIP + normalize）"""
        mock_exists.return_value = False
        with patch('utils.respond.open', new_callable=mock_open, read_data='category,title,context,url,contact,en_title,en_context\nTest,標題,內容,http://example.com,test@example.com,Title,Content'):
            with patch('utils.respond.SentenceTransformer') as mock_st:
                with patch('utils.respond.faiss') as mock_faiss:
                    with patch('utils.respond.LLMService'):
                        with patch('utils.respond.CrossEncoder'):
                            # 模擬 SentenceTransformer
                            mock_st_instance = MagicMock()
                            mock_st_instance.encode.return_value = np.array([[0.1, 0.2, 0.3, 0.4, 0.5]])
                            mock_st.return_value = mock_st_instance

                            # 創建系統
                            system = SearchQASystem(
                                csv_path="test.csv",
                                vector_db_path="test.bin",
                                llm_provider=LLMProvider.OLLAMA
                            )

                            # 驗證使用 cosine similarity（IndexFlatIP + normalize）並原子寫入
                            mock_faiss.IndexFlatIP.assert_called_once()
                            mock_faiss.normalize_L2.assert_called()
                            system._atomic_write_index.assert_called_once()

    @patch('utils.respond.os.path.exists')
    def test_search_relevant_texts(self, mock_exists):
        """測試搜索相關文本"""
        mock_exists.return_value = True
        system, _, mock_index, _ = self.setup_search_qa_system()

        # 添加測試數據
        system._db = _DbState(data=[
            {'title': '標題1', 'context': '內容1', 'url': 'http://example.com/1'},
            {'title': '標題2', 'context': '內容2', 'url': 'http://example.com/2'},
            {'title': '標題3', 'context': '內容3', 'url': 'http://example.com/3'}
        ], index=system._db.index)

        # 測試搜索（E5 模型需要 "query: " prefix；e5 策略由 _pin_embedding_prompt_style 固定）
        results = system._search_relevant_texts("測試查詢")

        # 驗證結果
        assert len(results) == 3
        system.st_model.encode.assert_called_with(["query: 測試查詢"])
        mock_index.search.assert_called_once()

    @patch('utils.respond.os.path.exists')
    def test_reranker_threshold_filters_all(self, mock_exists):
        """reranker 分數全低於 RERANKER_THRESHOLD 時，回傳空列表"""
        mock_exists.return_value = True
        system, _, mock_index, _ = self.setup_search_qa_system()

        system._db = _DbState(data=[
            {'title': '標題1', 'context': '內容1', 'url': 'http://example.com/1'},
            {'title': '標題2', 'context': '內容2', 'url': 'http://example.com/2'},
            {'title': '標題3', 'context': '內容3', 'url': 'http://example.com/3'}
        ], index=system._db.index)

        # reranker 回傳全低於 threshold（-2.1）的分數
        system.reranker.predict.return_value = np.array([-5.0, -4.0, -3.0])

        results = system._search_relevant_texts("今天天氣如何")

        assert results == []

    @patch('utils.respond.os.path.exists')
    def test_reranker_threshold_partial_filter(self, mock_exists):
        """reranker 分數部分低於 RERANKER_THRESHOLD 時，只保留通過的結果"""
        mock_exists.return_value = True
        system, _, mock_index, _ = self.setup_search_qa_system()

        system._db = _DbState(data=[
            {'title': '標題1', 'context': '內容1', 'url': 'http://example.com/1'},
            {'title': '標題2', 'context': '內容2', 'url': 'http://example.com/2'},
            {'title': '標題3', 'context': '內容3', 'url': 'http://example.com/3'}
        ], index=system._db.index)

        # 第一筆通過，後兩筆低於 threshold（-2.1）
        system.reranker.predict.return_value = np.array([1.0, -3.0, -4.0])

        results = system._search_relevant_texts("測試查詢")

        assert len(results) == 1

    @patch('utils.respond.os.path.exists')
    def test_reranker_single_candidate_below_threshold(self, mock_exists):
        """單一候選結果低於 RERANKER_THRESHOLD 時，仍應被過濾回傳空列表"""
        mock_exists.return_value = True
        system, _, mock_index, _ = self.setup_search_qa_system()

        system._db = _DbState(data=[
            {'title': '標題1', 'context': '內容1', 'url': 'http://example.com/1'},
        ], index=system._db.index)

        mock_index.search.return_value = (np.array([[0.5]]), np.array([[0]]))
        system.reranker.predict.return_value = np.array([-5.0])

        results = system._search_relevant_texts("今天天氣如何")

        assert results == []

    @patch('utils.respond.os.path.exists')
    def test_reranker_single_candidate_above_threshold(self, mock_exists):
        """單一候選結果高於 RERANKER_THRESHOLD 時，應正常回傳"""
        mock_exists.return_value = True
        system, _, mock_index, _ = self.setup_search_qa_system()

        system._db = _DbState(data=[
            {'title': '標題1', 'context': '內容1', 'url': 'http://example.com/1'},
        ], index=system._db.index)

        mock_index.search.return_value = (np.array([[0.8]]), np.array([[0]]))
        system.reranker.predict.return_value = np.array([1.5])

        results = system._search_relevant_texts("測試查詢")

        assert len(results) == 1

    # ----- 計時收集（step_timings）-----

    def _system_with_three_docs(self):
        system, _, _, _ = self.setup_search_qa_system()
        system._db = _DbState(data=[
            {'title': '標題1', 'context': '內容1', 'url': 'http://example.com/1'},
            {'title': '標題2', 'context': '內容2', 'url': 'http://example.com/2'},
            {'title': '標題3', 'context': '內容3', 'url': 'http://example.com/3'}
        ], index=system._db.index)
        return system

    @patch('utils.respond.os.path.exists', return_value=True)
    def test_step_timings_records_embed_faiss_rerank(self, _):
        """有收集器時，一次檢索依序記下轉向量、FAISS、重排序三步的秒數"""
        system = self._system_with_three_docs()

        with step_timings() as steps:
            system._search_relevant_texts("測試查詢")

        assert [name for name, _ in steps] == ["embed", "faiss", "rerank"]
        assert all(isinstance(s, float) and s >= 0 for _, s in steps)

    @patch('utils.respond.os.path.exists', return_value=True)
    def test_step_timings_without_reranker_has_no_rerank_step(self, _):
        """reranker 關閉時沒有重排序這一步"""
        system = self._system_with_three_docs()
        system.reranker = None

        with step_timings() as steps:
            system._search_relevant_texts("測試查詢")

        assert [name for name, _ in steps] == ["embed", "faiss"]

    @patch('utils.respond.os.path.exists', return_value=True)
    def test_step_timings_recorded_when_nothing_passes_threshold(self, _):
        """查無（候選全部沒過門檻）時，三步照樣有記到"""
        system = self._system_with_three_docs()
        system.reranker.predict.return_value = np.array([-5.0, -4.0, -3.0])

        with step_timings() as steps:
            results = system._search_relevant_texts("今天天氣如何")

        assert results == []
        assert [name for name, _ in steps] == ["embed", "faiss", "rerank"]

    @patch('utils.respond.os.path.exists', return_value=True)
    def test_step_timings_hyde_dual_retrieval_counts_one_embed_step(self, _):
        """HyDE 雙向檢索編碼兩次，仍算一步「轉向量」（兩次都算在裡面）"""
        system = self._system_with_three_docs()

        with step_timings() as steps:
            system._search_relevant_texts("如何申請", hyde_text="假設性答案")

        assert system.st_model.encode.call_count == 2
        assert [name for name, _ in steps] == ["embed", "faiss", "rerank"]

    @patch('utils.respond.os.path.exists', return_value=True)
    def test_step_timings_concurrent_requests_do_not_mix(self, _):
        """兩個同時進行的請求（各在自己的 thread 上檢索），各記各的"""
        system = self._system_with_three_docs()

        # 兩邊都卡在 encode 等對方到齊，保證兩次檢索真的重疊
        both_inside = threading.Barrier(2, timeout=5)
        vector = np.array([[0.1, 0.2, 0.3, 0.4, 0.5]])

        def encode(_texts):
            both_inside.wait()
            return vector
        system.st_model.encode.side_effect = encode

        async def one_request(query):
            with step_timings() as steps:
                await asyncio.to_thread(system._search_relevant_texts, query)
            return steps

        async def main():
            return await asyncio.gather(one_request("甲"), one_request("乙"))

        loop = asyncio.get_event_loop()
        first, second = loop.run_until_complete(main())
        assert first is not second
        assert [name for name, _ in first] == ["embed", "faiss", "rerank"]
        assert [name for name, _ in second] == ["embed", "faiss", "rerank"]

    @patch('utils.respond.os.path.exists', return_value=True)
    def test_step_timings_absent_records_nothing(self, _):
        """沒有收集器時（文字版），檢索結果照舊，計時是 no-op 也不會出錯"""
        system = self._system_with_three_docs()

        results = system._search_relevant_texts("測試查詢")

        assert len(results) == 3
        with timed_step("embed"):
            pass   # 沒有收集者時是 no-op

    # ----- 選用的重排序參數（rerank_candidates / rerank_max_chars）-----

    def _system_with_seven_docs(self):
        """七份文件、FAISS 照要求的 k 回前 k 筆，reranker 照收到幾筆回幾個分數。"""
        system, _, mock_index, _ = self.setup_search_qa_system()
        system._db = _DbState(data=[
            {'title': f'標題{i}', 'context': '內容' * 20, 'url': f'http://example.com/{i}'}
            for i in range(7)
        ], index=system._db.index)

        def search(vectors, k):
            k = min(k, 7)
            return (np.array([[0.9 - 0.1 * i for i in range(k)]]),
                    np.array([list(range(k))]))
        mock_index.search.side_effect = search
        system.reranker.predict.side_effect = (
            lambda pairs: np.array([1.0 - 0.1 * i for i in range(len(pairs))]))
        return system, mock_index

    @patch('utils.respond.os.path.exists', return_value=True)
    def test_no_rerank_params_keeps_text_path_behavior(self, _):
        """不帶選用參數：FAISS 取 top-k + 2 筆、重排序拿完整文字"""
        system, mock_index = self._system_with_seven_docs()

        results = system._search_relevant_texts("測試查詢")

        assert mock_index.search.call_args[0][1] == CONFIG["TOP_K_RESULTS"] + 2
        pairs = system.reranker.predict.call_args[0][0]
        assert len(pairs) == min(CONFIG["TOP_K_RESULTS"] + 2, 7)
        assert pairs[0][1] == "標題0\n" + "內容" * 20
        assert len(results) == min(CONFIG["TOP_K_RESULTS"], 7)

    @patch('utils.respond.os.path.exists', return_value=True)
    def test_rerank_candidates_sets_how_many_get_reranked(self, _):
        """帶 rerank_candidates：重排序收到的候選筆數照設定走"""
        system, mock_index = self._system_with_seven_docs()

        system._search_relevant_texts("測試查詢", rerank_candidates=3)

        assert mock_index.search.call_args[0][1] == 3
        assert len(system.reranker.predict.call_args[0][0]) == 3

    @patch('utils.respond.os.path.exists', return_value=True)
    def test_rerank_max_chars_truncates_only_reranker_input(self, _):
        """帶 rerank_max_chars：送進重排序的每筆最多那麼長，回傳的文件仍是完整的"""
        system, _ = self._system_with_seven_docs()

        results = system._search_relevant_texts("測試查詢", rerank_max_chars=10)

        pairs = system.reranker.predict.call_args[0][0]
        assert all(len(text) == 10 for _, text in pairs)
        assert pairs[0][1] == ("標題0\n" + "內容" * 20)[:10]
        assert all("內容" * 20 in r for r in results)

    @patch('utils.respond.os.path.exists', return_value=True)
    def test_with_contact_adds_contact_of_matched_row(self, _):
        """帶 with_contact：每筆多一段命中那一列的承辦窗口；
        不帶時，字串與以前一樣沒有 Contact 段"""
        system, _ = self._system_with_seven_docs()
        rows = [dict(r) for r in system._db.data]
        rows[0]['contact'] = '王小明 2633'
        rows[1]['contact'] = 'N/A'
        system._db = _DbState(data=rows, index=system._db.index)

        with_contact = system._search_relevant_texts("測試查詢", with_contact=True)
        text = system._search_relevant_texts("測試查詢")

        # 結果是「最相關的放最後」：最後一筆是標題0
        assert with_contact[-1].endswith("## Contact \n\n王小明 2633")
        assert with_contact[-2].endswith("## Contact \n\n")
        assert all("## Contact" not in r for r in text)

    @patch('utils.respond.os.path.exists', return_value=True)
    def test_threshold_still_empties_results_with_rerank_params(self, _):
        """帶選用參數時，門檻照樣能讓結果變成空的（查無）"""
        system, _ = self._system_with_seven_docs()
        system.reranker.predict.side_effect = (
            lambda pairs: np.array([-5.0] * len(pairs)))

        results = system._search_relevant_texts(
            "今天天氣如何", rerank_candidates=4, rerank_max_chars=10)

        assert results == []

    @patch('utils.respond.threading.Thread', SyncThread)
    @patch('utils.respond.os.path.exists')
    def test_reranker_init_failure_not_retried(self, mock_exists):
        """reranker 初始化失敗後，後續呼叫不應重複嘗試"""
        mock_exists.return_value = True
        with patch('utils.respond.open', new_callable=mock_open,
                   read_data='category,title,context,url,contact\nTest,標題,內容,http://example.com,test'):
            with patch('utils.respond.SentenceTransformer') as mock_st:
                with patch('utils.respond.faiss') as mock_faiss:
                    with patch('utils.respond.CrossEncoder') as mock_ce:
                        with patch('utils.respond.LLMService'):
                            mock_st_instance = MagicMock()
                            mock_st_instance.encode.return_value = np.array([[0.1, 0.2, 0.3]])
                            mock_st.return_value = mock_st_instance

                            mock_index = MagicMock()
                            mock_index.search.return_value = (
                                np.array([[0.9, 0.8]]), np.array([[0, 1]])
                            )
                            mock_index.metric_type = 0
                            mock_index.ntotal = 1
                            mock_faiss.read_index.return_value = mock_index
                            mock_faiss.METRIC_INNER_PRODUCT = 0

                            mock_ce.side_effect = Exception("Model download failed")

                            system1 = SearchQASystem(
                                csv_path="test.csv",
                                vector_db_path="test.bin",
                                llm_provider=LLMProvider.OLLAMA
                            )
                            assert system1.reranker is None
                            assert mock_ce.call_count == 1

                            system2 = SearchQASystem(
                                csv_path="test.csv",
                                vector_db_path="test.bin",
                                llm_provider=LLMProvider.OLLAMA
                            )
                            assert system2.reranker is None
                            assert mock_ce.call_count == 1

    @patch('utils.respond.threading.Thread', SyncThread)
    @patch('utils.respond.os.path.exists')
    def test_reranker_disabled(self, mock_exists):
        """ENABLE_RERANKER=false 時不載入 reranker，搜尋仍正常運作"""
        mock_exists.return_value = True
        with patch.dict('utils.respond.CONFIG', {'ENABLE_RERANKER': False,
                                                  'RERANKER_THRESHOLD': -2.1}):
            with patch('utils.respond.open', new_callable=mock_open,
                       read_data='category,title,context,url,contact\nTest,標題,內容,http://example.com,test'):
                with patch('utils.respond.SentenceTransformer') as mock_st:
                    with patch('utils.respond.faiss') as mock_faiss:
                        with patch('utils.respond.CrossEncoder') as mock_ce:
                            with patch('utils.respond.LLMService'):
                                mock_st_instance = MagicMock()
                                mock_st_instance.encode.return_value = np.array([[0.1, 0.2, 0.3]])
                                mock_st.return_value = mock_st_instance

                                mock_index = MagicMock()
                                mock_index.search.return_value = (
                                    np.array([[0.9, 0.8]]), np.array([[0, 1]])
                                )
                                mock_index.metric_type = 0
                                mock_index.ntotal = 1
                                mock_faiss.read_index.return_value = mock_index
                                mock_faiss.METRIC_INNER_PRODUCT = 0

                                system = SearchQASystem(
                                    csv_path="test.csv",
                                    vector_db_path="test.bin",
                                    llm_provider=LLMProvider.OLLAMA
                                )

                                # reranker 不應被初始化
                                assert system.reranker is None
                                mock_ce.assert_not_called()

    @patch('utils.respond.threading.Thread', SyncThread)
    @patch('utils.respond.os.path.exists')
    def test_old_l2_index_triggers_rebuild(self, mock_exists):
        """舊的 L2 index（metric_type != INNER_PRODUCT）應自動重建"""
        mock_exists.return_value = True
        with patch('utils.respond.open', new_callable=mock_open,
                   read_data='category,title,context,url,contact\nTest,標題,內容,http://example.com,test'):
            with patch('utils.respond.SentenceTransformer') as mock_st:
                with patch('utils.respond.faiss') as mock_faiss:
                    with patch('utils.respond.CrossEncoder'):
                        with patch('utils.respond.LLMService'):
                            mock_st_instance = MagicMock()
                            mock_st_instance.encode.return_value = np.array([[0.1, 0.2, 0.3]])
                            mock_st.return_value = mock_st_instance

                            # 模擬舊的 L2 index（metric_type=1，非 INNER_PRODUCT=0）
                            mock_old_index = MagicMock()
                            mock_old_index.metric_type = 1
                            mock_faiss.read_index.return_value = mock_old_index
                            mock_faiss.METRIC_INNER_PRODUCT = 0

                            system = SearchQASystem(
                                csv_path="test.csv",
                                vector_db_path="test.bin",
                                llm_provider=LLMProvider.OLLAMA
                            )

                            # 應重建為 IndexFlatIP 並原子寫入
                            mock_faiss.IndexFlatIP.assert_called_once()
                            system._atomic_write_index.assert_called_once()

    @patch('utils.respond.threading.Thread', SyncThread)
    @patch('utils.respond.os.path.exists')
    def test_index_count_mismatch_triggers_rebuild(self, mock_exists):
        """磁碟 index 筆數與資料筆數不一致（例如過濾規則變動後的舊 index）應自動重建，避免 data/index 錯位"""
        mock_exists.return_value = True
        with patch('utils.respond.open', new_callable=mock_open,
                   read_data='category,title,context,url,contact\nTest,標題,內容,http://example.com,test'):
            with patch('utils.respond.SentenceTransformer') as mock_st:
                with patch('utils.respond.faiss') as mock_faiss:
                    with patch('utils.respond.CrossEncoder'):
                        with patch('utils.respond.LLMService'):
                            mock_st_instance = MagicMock()
                            mock_st_instance.encode.return_value = np.array([[0.1, 0.2, 0.3]])
                            mock_st.return_value = mock_st_instance

                            # IP index 但 ntotal=5，與 CSV 的 1 筆資料不一致 → 應重建
                            mock_stale_index = MagicMock()
                            mock_stale_index.metric_type = 0
                            mock_stale_index.ntotal = 5
                            mock_faiss.read_index.return_value = mock_stale_index
                            mock_faiss.METRIC_INNER_PRODUCT = 0

                            system = SearchQASystem(
                                csv_path="test.csv",
                                vector_db_path="test.bin",
                                llm_provider=LLMProvider.OLLAMA
                            )

                            mock_faiss.IndexFlatIP.assert_called_once()
                            system._atomic_write_index.assert_called_once()

    @patch('utils.respond.os.path.exists')
    @patch('utils.respond.faiss')
    def test_reload_db_if_updated_aborts_on_count_mismatch(self, mock_faiss, mock_exists):
        """reload 時 CSV 與 index 筆數不一致應放棄 swap，維持現有一致狀態"""
        mock_exists.return_value = True
        system, _, _, _ = self.setup_search_qa_system()

        original_db = system._db
        original_mtime = system.last_db_modified_time

        system._check_db_updated = MagicMock(return_value=True)
        # 新資料 1 筆，但 index ntotal=3 → 不一致
        system._load_data_from_csv = MagicMock(return_value=[{"title": "t", "context": "c"}])
        mock_index = MagicMock()
        mock_index.ntotal = 3
        mock_faiss.read_index.return_value = mock_index

        with patch('utils.respond.os.path.getmtime', return_value=999):
            system._reload_db_if_updated()

        # swap 應被放棄：_db 與 mtime 維持原值
        assert system._db is original_db
        assert system.last_db_modified_time == original_mtime

    @patch('utils.respond.os.path.exists')
    @patch('utils.respond.faiss')
    def test_reload_db_if_updated_skips_reread_on_persistent_mismatch(self, mock_faiss, mock_exists):
        """同一個不符的 mtime 第二次不應重讀 CSV/index（避免 hot path 每查詢重複 I/O）"""
        mock_exists.return_value = True
        system, _, _, _ = self.setup_search_qa_system()

        system._check_db_updated = MagicMock(return_value=True)
        system._load_data_from_csv = MagicMock(return_value=[{"title": "t", "context": "c"}])
        mock_index = MagicMock()
        mock_index.ntotal = 3  # 與資料 1 筆不符
        mock_faiss.read_index.return_value = mock_index

        with patch('utils.respond.os.path.getmtime', return_value=999):
            system._reload_db_if_updated()  # 第一次：偵測不符並記住 mtime=999
            system._reload_db_if_updated()  # 第二次：同 mtime，應直接跳過

        # 兩次呼叫只應重讀一次（第二次被記憶化跳過）
        assert system._load_data_from_csv.call_count == 1
        assert mock_faiss.read_index.call_count == 1

    @patch('utils.respond.os.path.exists')
    def test_format_prompt(self, mock_exists):
        """測試格式化提示"""
        mock_exists.return_value = True
        system, _, _, _ = self.setup_search_qa_system()

        loop = asyncio.get_event_loop()
        prompt = loop.run_until_complete(system._format_prompt(
            "測試問題",
            ["文本1", "文本2"],
            [{"User": "之前的問題", "Assistant": "之前的回答"}],
            "台灣繁體中文"
        ))

        assert "測試問題" in prompt
        assert "文本1" in prompt
        assert "文本2" in prompt

    @patch('utils.respond.os.path.exists')
    def test_detect_language_fallback_on_error(self, mock_exists):
        """測試語言偵測失敗時 fallback 回傳 'english'，不會回傳 None"""
        mock_exists.return_value = True
        system, _, _, mock_llm = self.setup_search_qa_system()

        # 模擬 LLM 語言偵測拋出異常
        mock_llm.generate_response = AsyncMock(side_effect=Exception("LLM 連線失敗"))

        loop = asyncio.get_event_loop()
        result = loop.run_until_complete(system.detect_language("測試文字"))

        # 應該 fallback 回傳 "english"，而非 None
        assert result == "english"

    @patch('utils.respond.os.path.exists')
    def test_search_and_answer(self, mock_exists):
        """測試搜索和回答流程"""
        mock_exists.return_value = True
        system, _, _, mock_llm = self.setup_search_qa_system()

        # 設置語言檢測和生成回答的返回值
        mock_llm.generate_response.side_effect = ["台灣繁體中文", "模擬回答"]
        # 避免實際搜尋數據，直接返回模擬結果列表
        system._search_relevant_texts = MagicMock(return_value=["文本A", "文本B", "文本C"])
        # HyDE 停用（避免影響 LLM call 數量）
        system._should_use_hyde = MagicMock(return_value=False)
        # 修正：強制設為已初始化，避免回傳『資料庫載入中，請稍後再試。』
        system.is_initialized = True

        # 測試搜索和回答
        loop = asyncio.get_event_loop()
        answer, sources, token_usage = loop.run_until_complete(system.search_and_answer("測試問題", []))

        # 驗證結果
        assert answer == "模擬回答"
        assert len(sources) == 3  # 使用模擬的相關文本列表
        assert mock_llm.generate_response.call_count == 2  # 語言檢測和生成回答
        assert "input_tokens" in token_usage
        assert "output_tokens" in token_usage

    @patch('utils.respond.os.path.exists')
    def test_search_runs_off_event_loop_thread(self, mock_exists):
        """vanilla 檢索經 asyncio.to_thread 在工作執行緒執行，不阻塞 event loop"""
        import threading
        mock_exists.return_value = True
        system, _, _, mock_llm = self.setup_search_qa_system()
        mock_llm.generate_response.side_effect = ["台灣繁體中文", "模擬回答"]
        system._should_use_hyde = MagicMock(return_value=False)
        system.is_initialized = True

        seen = {}

        def rec_search(query, hyde_text=None):
            seen["thread"] = threading.get_ident()
            return ["文本A"]

        system._search_relevant_texts = MagicMock(side_effect=rec_search)

        async def run():
            loop_thread = threading.get_ident()
            await system.search_and_answer("測試問題", [])
            return loop_thread

        loop = asyncio.get_event_loop()
        loop_thread = loop.run_until_complete(run())
        assert seen["thread"] != loop_thread

    @patch('utils.respond.os.path.exists')
    def test_off_thread_search_keeps_step_timings(self, mock_exists):
        """移到工作執行緒的檢索，timed_step 仍要記進呼叫端的 step_timings()。

        `loop.run_in_executor()` 不複製 contextvars，丟過去的 timed_step 會
        靜靜地什麼都不記；必須用
        `asyncio.to_thread`。串流與非串流兩條 vanilla 路徑都要驗。
        """
        from utils.respond import step_timings, timed_step
        mock_exists.return_value = True
        system, _, _, mock_llm = self.setup_search_qa_system()
        system._should_use_hyde = MagicMock(return_value=False)
        system.is_initialized = True

        def rec_search(query, hyde_text=None):
            with timed_step("embed"):
                pass
            return ["文本A"]

        system._search_relevant_texts = MagicMock(side_effect=rec_search)

        async def run_plain():
            mock_llm.generate_response.side_effect = ["台灣繁體中文", "模擬回答"]
            with step_timings() as steps:
                await system.search_and_answer("測試問題", [])
            return steps

        async def run_stream():
            mock_llm.generate_response.side_effect = ["台灣繁體中文"]
            with step_timings() as steps:
                async for _ in system.search_and_answer_stream("測試問題", []):
                    pass
            return steps

        loop = asyncio.get_event_loop()
        for run in (run_plain, run_stream):
            steps = loop.run_until_complete(run())
            # cpu_gate 是 run_retrieval 記的閘門排隊時間，embed 是檢索裡的 timed_step
            assert [name for name, _ in steps] == ["cpu_gate", "embed"], run.__name__

    @patch('utils.respond.os.path.exists')
    def test_search_exception_propagates(self, mock_exists):
        """工作執行緒中檢索拋例外時，經 await 傳回呼叫端（行為與同步版一致）"""
        mock_exists.return_value = True
        system, _, _, mock_llm = self.setup_search_qa_system()
        mock_llm.generate_response.side_effect = ["台灣繁體中文", "模擬回答"]
        system._should_use_hyde = MagicMock(return_value=False)
        system.is_initialized = True
        system._search_relevant_texts = MagicMock(
            side_effect=RuntimeError("encode failed（模擬 gemma 不相容 raise）")
        )

        loop = asyncio.get_event_loop()
        with pytest.raises(RuntimeError, match="encode failed"):
            loop.run_until_complete(system.search_and_answer("測試問題", []))

    @patch('utils.respond.os.path.exists')
    def test_get_uninitialized_message_chinese(self, mock_exists):
        """測試未初始化時回傳中文訊息"""
        mock_exists.return_value = True
        system, _, _, _ = self.setup_search_qa_system()
        system.is_initialized = False

        assert system._get_uninitialized_message("台灣繁體中文") == "資料庫載入中，請稍後再試。"
        assert system._get_uninitialized_message("zh-TW") == "資料庫載入中，請稍後再試。"

    @patch('utils.respond.os.path.exists')
    def test_get_uninitialized_message_english(self, mock_exists):
        """測試未初始化時回傳英文訊息"""
        mock_exists.return_value = True
        system, _, _, _ = self.setup_search_qa_system()
        system.is_initialized = False

        msg = system._get_uninitialized_message("english")
        assert msg == "The database is currently loading. Please try again later."

    @patch('utils.respond.os.path.exists')
    def test_get_uninitialized_message_when_initialized(self, mock_exists):
        """測試已初始化時回傳 None"""
        mock_exists.return_value = True
        system, _, _, _ = self.setup_search_qa_system()
        system.is_initialized = True

        assert system._get_uninitialized_message("english") is None

    @patch('utils.respond.os.path.exists')
    def test_get_uninitialized_message_init_failed(self, mock_exists):
        """初始化已失敗時訊息要與「載入中」區分——缺 HF_TOKEN 這類永久性失敗
        若仍回「載入中」，看起來就像首次建索引很慢，無法察覺"""
        mock_exists.return_value = True
        system, _, _, _ = self.setup_search_qa_system()
        system.is_initialized = False
        system.init_error = "boom"

        assert system._get_uninitialized_message("台灣繁體中文") == "系統初始化失敗，請聯絡管理員。"
        assert system._get_uninitialized_message("zh-TW") == "系統初始化失敗，請聯絡管理員。"
        assert system._get_uninitialized_message("english") == (
            "System initialization failed. Please contact the administrator."
        )

    @patch('utils.respond.os.path.exists')
    def test_init_error_recorded_on_failure(self, mock_exists):
        """_initialize_system 失敗時記錄 init_error；成功時維持 None"""
        mock_exists.return_value = True
        system, _, _, _ = self.setup_search_qa_system()
        # setup 中同步初始化已成功
        assert system.init_error is None

        system.is_initialized = False
        system._load_data = MagicMock(side_effect=Exception("模型下載失敗"))
        system._initialize_system()

        assert system.is_initialized is False
        assert system.init_error == "模型下載失敗"

    @patch('utils.respond.os.path.exists')
    @patch('utils.respond.faiss')
    def test_reload_db_if_updated_reloads(self, mock_faiss, mock_exists):
        """測試 DB 更新後重新載入（atomic swap：data + index 一次切換）"""
        mock_exists.return_value = True
        system, _, _, _ = self.setup_search_qa_system()

        system._check_db_updated = MagicMock(return_value=True)
        new_data = [{"title": "t", "context": "c"}]
        system._load_data_from_csv = MagicMock(return_value=new_data)

        mock_index = MagicMock()
        mock_index.ntotal = len(new_data)  # 與 new_data 筆數一致，才會完成 atomic swap
        mock_faiss.read_index.return_value = mock_index

        with patch('utils.respond.os.path.getmtime', return_value=999):
            system._reload_db_if_updated()

        system._load_data_from_csv.assert_called_once()
        mock_faiss.read_index.assert_called()
        # 驗證 atomic swap：_db 同時更新 data 和 index
        assert system._db.data == new_data
        assert system._db.index is mock_index

    @patch('utils.respond.os.path.exists')
    def test_reload_db_if_updated_noop(self, mock_exists):
        """測試 DB 未更新時不做任何操作"""
        mock_exists.return_value = True
        system, _, _, _ = self.setup_search_qa_system()

        system._check_db_updated = MagicMock(return_value=False)
        system._load_data_from_csv = MagicMock()

        system._reload_db_if_updated()

        system._load_data_from_csv.assert_not_called()

    # ── HyDE 相關測試 ──────────────────────────────────────────────────────────

    @patch('utils.respond.os.path.exists')
    def test_should_use_hyde_short_query(self, mock_exists):
        """短查詢（≤10字元）應啟用 HyDE"""
        mock_exists.return_value = True
        system, _, _, _ = self.setup_search_qa_system()
        with patch.dict('utils.respond.CONFIG', {'ENABLE_HYDE': True}):
            assert system._should_use_hyde("VPN") is True
            assert system._should_use_hyde("如何申請") is True

    @patch('utils.respond.os.path.exists')
    def test_should_use_hyde_long_query(self, mock_exists):
        """長且明確的查詢不應啟用 HyDE（含「如何」/「怎麼」的長查詢也不應觸發）"""
        mock_exists.return_value = True
        system, _, _, _ = self.setup_search_qa_system()
        with patch.dict('utils.respond.CONFIG', {'ENABLE_HYDE': True}):
            assert system._should_use_hyde("中央研究院資訊科學研究所的聯絡電話是多少") is False
            # 「如何」、「怎麼」出現在長查詢中不應誤觸發
            assert system._should_use_hyde("中央研究院資訊科學研究所如何申請院內帳號") is False
            assert system._should_use_hyde("怎麼查詢院內圖書館的開放時間") is False

    @patch('utils.respond.os.path.exists')
    def test_should_use_hyde_colloquial(self, mock_exists):
        """包含口語詞的查詢應啟用 HyDE"""
        mock_exists.return_value = True
        system, _, _, _ = self.setup_search_qa_system()
        with patch.dict('utils.respond.CONFIG', {'ENABLE_HYDE': True}):
            assert system._should_use_hyde("請問怎麼申請院內帳號？") is True

    @patch('utils.respond.os.path.exists')
    def test_should_use_hyde_disabled(self, mock_exists):
        """ENABLE_HYDE=False 時永遠回傳 False"""
        mock_exists.return_value = True
        system, _, _, _ = self.setup_search_qa_system()
        with patch.dict('utils.respond.CONFIG', {'ENABLE_HYDE': False}):
            assert system._should_use_hyde("VPN") is False
            assert system._should_use_hyde("請問") is False

    @patch('utils.respond.os.path.exists')
    def test_should_use_hyde_english_always_true(self, mock_exists):
        """英文查詢一律啟用 HyDE（跨語言落差）"""
        mock_exists.return_value = True
        system, _, _, _ = self.setup_search_qa_system()
        with patch.dict('utils.respond.CONFIG', {'ENABLE_HYDE': True}):
            assert system._should_use_hyde("apply leave", lang="english") is True
            assert system._should_use_hyde("How to apply for an account in Academia Sinica", lang="english") is True
            # 中文長查詢不應觸發
            assert system._should_use_hyde("中央研究院資訊科學研究所的聯絡電話是多少", lang="台灣繁體中文") is False

    @patch('utils.respond.os.path.exists')
    def test_search_relevant_texts_with_hyde(self, mock_exists):
        """傳入 hyde_text 時應做雙向檢索（query + passage），reranker 仍用原始 query"""
        mock_exists.return_value = True
        system, mock_st, mock_index, _ = self.setup_search_qa_system()
        system._db = _DbState(data=[
            {'title': '標題1', 'context': '內容1', 'url': 'http://example.com/1'},
            {'title': '標題2', 'context': '內容2', 'url': 'http://example.com/2'},
            {'title': '標題3', 'context': '內容3', 'url': 'http://example.com/3'}
        ], index=system._db.index)

        # 雙向檢索：FAISS 對 2 個向量各回傳 3 個候選
        mock_index.search.return_value = (
            np.array([[0.8, 0.7, 0.5], [0.85, 0.6, 0.4]]),
            np.array([[0, 1, 2], [0, 1, 2]]),
        )
        mock_st.encode.return_value = np.array([[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]])

        hyde_text = "這是假設性答案，包含院內帳號申請相關資訊"
        system._search_relevant_texts("如何申請", hyde_text=hyde_text)

        # 驗證雙向檢索：query 與 HyDE 文字分別以 query / document role 編碼
        # （為支援 EmbeddingGemma 的 encode_query/encode_document，改為兩次呼叫；
        # e5 策略下等價於原本的 "query: " 與 "passage: " 前綴）
        all_encode_calls = [c[0][0] for c in mock_st.encode.call_args_list]
        assert ["query: 如何申請"] in all_encode_calls
        assert [f"passage: {hyde_text}"] in all_encode_calls
        assert len(all_encode_calls) == 2

        # 驗證 reranker pairs 使用原始 query（不是 hyde_text）
        reranker_pairs = system.reranker.predict.call_args[0][0]
        for pair in reranker_pairs:
            assert pair[0] == "如何申請"

    @patch('utils.respond.os.path.exists')
    def test_dual_retrieval_recovers_from_hyde_drift(self, mock_exists):
        """HyDE 漂移時，原始 query 檢索仍能把正解帶進候選池"""
        mock_exists.return_value = True
        system, mock_st, mock_index, _ = self.setup_search_qa_system()
        system._db = _DbState(data=[
            {'title': 'VPN', 'context': 'VPN 連線服務', 'url': 'http://vpn'},
            {'title': '技術移轉', 'context': '技術移轉說明', 'url': 'http://tech'},
            {'title': '宿舍網路', 'context': '宿舍網路說明', 'url': 'http://dorm'},
            {'title': '憑證註冊', 'context': '憑證註冊說明', 'url': 'http://cert'},
        ], index=system._db.index)

        # 模擬 HyDE 漂移：HyDE 檢索命中 [1, 2, 3]（無 VPN），原始 query 命中 [0, 1]（有 VPN）
        mock_index.search.return_value = (
            np.array([[0.9, 0.8, 0.7], [0.85, 0.75, 0.0]]),
            np.array([[1, 2, 3], [0, 1, -1]]),
        )
        mock_st.encode.return_value = np.array([[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]])
        # Reranker 把 VPN 文件 (idx=0) 排最前面
        system.reranker.predict.return_value = np.array([2.0, -1.0, -1.5, -1.8])

        results = system._search_relevant_texts("如何申請VPN？", hyde_text="假設性答案")

        # VPN 文件應該出現在結果中（即使 HyDE 沒命中它）
        assert any("VPN" in r for r in results)

        # Reranker 收到的候選應包含 VPN（idx=0），即 4 個去重後候選
        reranker_pairs = system.reranker.predict.call_args[0][0]
        candidate_texts = [p[1] for p in reranker_pairs]
        assert any("VPN" in t for t in candidate_texts)
        # 去重：[1, 2, 3] ∪ [0, 1] = {0, 1, 2, 3}，共 4 筆（忽略 -1）
        assert len(reranker_pairs) == 4

    @patch('utils.respond.os.path.exists')
    def test_token_accumulation_with_hyde(self, mock_exists):
        """HyDE 的 token 用量應被累加到最終回傳的 token_usage"""
        mock_exists.return_value = True
        system, _, _, mock_llm = self.setup_search_qa_system()

        # 每次 LLM 呼叫回傳不同的 token 用量
        call_count = 0

        async def mock_generate(prompt):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                mock_llm.last_token_usage = {"input_tokens": 5, "output_tokens": 3}
                return "台灣繁體中文"
            elif call_count == 2:
                mock_llm.last_token_usage = {"input_tokens": 20, "output_tokens": 50}
                return "這是假設性答案"
            else:
                mock_llm.last_token_usage = {"input_tokens": 100, "output_tokens": 200}
                return "最終回答"

        mock_llm.generate_response = mock_generate
        system._search_relevant_texts = MagicMock(return_value=["文本A"])
        system._should_use_hyde = MagicMock(return_value=True)
        system.is_initialized = True

        loop = asyncio.get_event_loop()
        _, _, token_usage = loop.run_until_complete(system.search_and_answer("VPN", []))

        # 三次呼叫的 token 總和：(5+20+100, 3+50+200)
        assert token_usage["input_tokens"] == 125
        assert token_usage["output_tokens"] == 253

    @patch('utils.respond.os.path.exists')
    def test_search_and_answer_stream_emits_status(self, mock_exists):
        """search_and_answer_stream 應在各階段 yield status 事件"""
        mock_exists.return_value = True
        system, _, _, mock_llm = self.setup_search_qa_system()

        mock_llm.generate_response.side_effect = ["台灣繁體中文", "模擬回答"]
        system._search_relevant_texts = MagicMock(return_value=["文本A"])
        system._should_use_hyde = MagicMock(return_value=False)
        system.is_initialized = True

        async def mock_stream(prompt):
            yield "回答內容"
        mock_llm.generate_response_stream = mock_stream

        async def collect():
            events = []
            async for event in system.search_and_answer_stream("測試問題", []):
                events.append(event)
            return events

        loop = asyncio.get_event_loop()
        events = loop.run_until_complete(collect())

        event_types = [e["type"] for e in events]
        assert "status" in event_types
        assert "sources" in event_types
        assert "chunk" in event_types
        assert "done" in event_types
        # 驗證 status event 包含雙語欄位
        status_events = [e for e in events if e["type"] == "status"]
        for se in status_events:
            assert "zh" in se and "en" in se

    @patch('utils.respond.os.path.exists')
    def test_search_and_answer_stream_with_hyde_emits_hypothesis_status(self, mock_exists):
        """HyDE 觸發時應 yield generating_hypothesis status"""
        mock_exists.return_value = True
        system, _, _, mock_llm = self.setup_search_qa_system()

        mock_llm.generate_response.side_effect = ["台灣繁體中文", "假設答案", "最終回答"]
        system._search_relevant_texts = MagicMock(return_value=["文本A"])
        system._should_use_hyde = MagicMock(return_value=True)
        system.is_initialized = True

        async def mock_stream(prompt):
            yield "回答"
        mock_llm.generate_response_stream = mock_stream

        async def collect():
            events = []
            async for event in system.search_and_answer_stream("VPN", []):
                events.append(event)
            return events

        loop = asyncio.get_event_loop()
        events = loop.run_until_complete(collect())

        status_zhs = [e["zh"] for e in events if e["type"] == "status"]
        assert any("假設答案" in c or "最佳化" in c for c in status_zhs)

    @patch('utils.respond.os.path.exists')
    def test_search_relevant_texts_hyde_fallback_uses_query_prefix(self, mock_exists):
        """HyDE 生成失敗（None）時，_search_relevant_texts 應只用 query: prefix，不做雙向檢索"""
        mock_exists.return_value = True
        system, mock_st, mock_index, _ = self.setup_search_qa_system()
        system._db = _DbState(data=[
            {'title': '標題1', 'context': '內容1', 'url': 'http://example.com/1'},
        ], index=system._db.index)
        mock_index.search.return_value = (np.array([[0.8]]), np.array([[0]]))

        # hyde_text=None 模擬 _generate_hypothetical_answer 失敗後的 fallback
        system._search_relevant_texts("VPN", hyde_text=None)

        # 應只傳入 query: prefix（無 passage:；e5 策略由 _pin_embedding_prompt_style 固定）
        mock_st.encode.assert_called_with(["query: VPN"])


class TestGatedModelHint:
    """gated 模型載入失敗時的可行動錯誤訊息（_gated_model_hint / _initialize_models）。

    這類失敗的危險在於：init 例外被 _initialize_system 吞掉後，服務照常啟動、
    每題回「資料庫載入中」，與首次建索引無法區分。此處驗證失敗會被辨識並
    指名 HF_TOKEN 解法。
    """

    def setup_method(self):
        respond_module._GLOBAL_ST_MODEL = None

    def test_unrelated_error_returns_none(self):
        """一般錯誤（如網路中斷）不誤判為 gated 問題，維持原始錯誤"""
        assert respond_module._gated_model_hint("m", Exception("connection reset")) is None

    def test_gated_error_without_token_names_hf_token(self):
        """缺 HF_TOKEN 時，訊息指名「未設定 HF_TOKEN」與設定步驟"""
        err = Exception("401 Client Error. Cannot access gated repo for url")
        with patch.dict(os.environ, {"HF_TOKEN": ""}):
            hint = respond_module._gated_model_hint("taide/embeddinggemma", err)
        assert hint is not None
        assert "HF_TOKEN" in hint
        assert "未設定" in hint
        assert "taide/embeddinggemma" in hint

    def test_gated_error_with_token_hints_invalid_or_unaccepted(self):
        """已設 HF_TOKEN 仍失敗：提示 token 無效或未接受授權（而非叫人設 token）"""
        err = Exception("403 Forbidden: you are not authorized to access this gated repo")
        with patch.dict(os.environ, {"HF_TOKEN": "hf_xxx"}):
            hint = respond_module._gated_model_hint("taide/embeddinggemma", err)
        assert hint is not None
        assert "無效" in hint

    def test_detects_error_in_cause_chain(self):
        """transformers 常把 hub 錯誤包成 OSError——要沿 __cause__ 鏈比對"""
        inner = Exception("401 Client Error: Unauthorized for url")
        outer = OSError("failed to load model weights")
        outer.__cause__ = inner
        with patch.dict(os.environ, {"HF_TOKEN": ""}):
            assert respond_module._gated_model_hint("m", outer) is not None

    def test_initialize_models_wraps_gated_error(self):
        """_initialize_models 遇 gated 失敗時 raise 指名 HF_TOKEN 的 RuntimeError"""
        system = SearchQASystem.__new__(SearchQASystem)
        with patch('utils.respond.SentenceTransformer',
                   side_effect=Exception("Cannot access gated repo: 401")), \
             patch.dict(os.environ, {"HF_TOKEN": ""}):
            with pytest.raises(RuntimeError, match="HF_TOKEN"):
                system._initialize_models()

    def test_initialize_models_passthrough_for_other_errors(self):
        """非 gated 失敗維持原始例外，不誤包成 HF_TOKEN 訊息"""
        system = SearchQASystem.__new__(SearchQASystem)
        with patch('utils.respond.SentenceTransformer',
                   side_effect=ValueError("bad model config")):
            with pytest.raises(ValueError, match="bad model config"):
                system._initialize_models()


class TestVectorDbRebuildDetection:
    """換 embedding model 自動偵測重建 + 原子/可回滾重建（真實 faiss + tmp_path）。

    與 TestSearchQASystem 不同：這裡不整包 mock faiss，改用真實 faiss 與真實
    暫存路徑，直接驗證磁碟上的 .bin / .meta.json / .prev 行為。st_model 仍以
    MagicMock 產生確定性 embedding，避免載入真實 SentenceTransformer。
    """

    def setup_method(self):
        respond_module._GLOBAL_ST_MODEL = None
        respond_module._GLOBAL_RERANKER = None
        respond_module._RERANKER_INIT_FAILED = False

    @pytest.fixture(autouse=True)
    def _pin_embedding_prompt_style(self):
        """這些測試以非 gemma 模型名建立 index、預期 e5 前綴行為。固定 e5 讓
        prompt-style 偵測與執行環境 .env 的 EMBEDDING_PROMPT_STYLE 無關；
        專門驗 prompt-style 變更重建的測試自行以巢狀 patch.dict 覆寫。"""
        with patch.dict('utils.respond.CONFIG', {'EMBEDDING_PROMPT_STYLE': 'e5'}):
            yield

    def _make_system(self, vector_db_path, dim, data):
        """建立只設定必要欄位的 SearchQASystem（不跑完整 _initialize_system）。"""
        with patch('utils.respond.threading.Thread', SyncThread), \
             patch.object(SearchQASystem, '_initialize_system'), \
             patch('utils.respond.LLMService'):
            system = SearchQASystem(
                csv_path="unused.csv",
                vector_db_path=str(vector_db_path),
                llm_provider=LLMProvider.OLLAMA,
            )
        system.st_model = MagicMock()
        system.st_model.encode.side_effect = (
            lambda texts: np.ones((len(texts), dim), dtype='float32')
        )
        system.st_model.get_sentence_embedding_dimension.return_value = dim
        system._db = _DbState(data=list(data), index=None)
        return system

    def test_model_change_triggers_rebuild_and_updates_sidecar(self, tmp_path):
        """換 VECTOR_MODEL 後重跑 setup → 觸發重建，sidecar 模型名更新、保留 .prev"""
        bin_path = tmp_path / "vec.bin"
        data = [{'title': 't1', 'context': 'c1'}]
        with patch.dict('utils.respond.CONFIG', {'VECTOR_MODEL': 'model-A'}):
            system = self._make_system(bin_path, dim=8, data=data)
            system._create_vector_database()
            meta = system._read_index_meta(str(bin_path))
            assert meta['model'] == 'model-A'
            assert meta['dimension'] == 8
            assert os.path.exists(bin_path)

        with patch.dict('utils.respond.CONFIG', {'VECTOR_MODEL': 'model-B'}):
            with patch.object(system, '_create_vector_database',
                              wraps=system._create_vector_database) as spy:
                system._setup_vector_database()
                spy.assert_called_once()
            assert system._read_index_meta(str(bin_path))['model'] == 'model-B'

        # 重建保留舊 index 為 .prev 備份
        assert os.path.exists(str(bin_path) + '.prev')

    def test_same_model_does_not_rebuild(self, tmp_path):
        """sidecar 模型與設定相同 → 載入，不重建"""
        bin_path = tmp_path / "vec.bin"
        with patch.dict('utils.respond.CONFIG', {'VECTOR_MODEL': 'model-A'}):
            system = self._make_system(bin_path, dim=8, data=[{'title': 't', 'context': 'c'}])
            system._create_vector_database()
            with patch.object(system, '_create_vector_database') as spy:
                system._setup_vector_database()
                spy.assert_not_called()
        assert system._db.index.ntotal == 1

    def test_legacy_no_sidecar_dim_mismatch_rebuilds(self, tmp_path):
        """legacy index（無 sidecar）維度與目前模型不符 → 重建"""
        bin_path = tmp_path / "vec.bin"
        with patch.dict('utils.respond.CONFIG', {'VECTOR_MODEL': 'model-A'}):
            system = self._make_system(bin_path, dim=8, data=[{'title': 't', 'context': 'c'}])
            system._create_vector_database()
        os.remove(str(bin_path) + '.meta.json')  # 模擬 legacy index

        # 目前模型維度改為 16，與磁碟 index 的 8 不符
        system.st_model.encode.side_effect = (
            lambda texts: np.ones((len(texts), 16), dtype='float32')
        )
        system.st_model.get_sentence_embedding_dimension.return_value = 16
        with patch.dict('utils.respond.CONFIG', {'VECTOR_MODEL': 'model-A'}):
            with patch.object(system, '_create_vector_database',
                              wraps=system._create_vector_database) as spy:
                system._setup_vector_database()
                spy.assert_called_once()
        assert system._read_index_meta(str(bin_path))['dimension'] == 16

    def test_legacy_no_sidecar_dim_match_loads_and_writes_sidecar(self, tmp_path):
        """legacy index 維度相符 → 載入（不重建）並補寫 sidecar"""
        bin_path = tmp_path / "vec.bin"
        with patch.dict('utils.respond.CONFIG', {'VECTOR_MODEL': 'model-A'}):
            system = self._make_system(bin_path, dim=8, data=[{'title': 't', 'context': 'c'}])
            system._create_vector_database()
        os.remove(str(bin_path) + '.meta.json')
        assert not os.path.exists(str(bin_path) + '.meta.json')

        with patch.dict('utils.respond.CONFIG', {'VECTOR_MODEL': 'model-A'}):
            with patch.object(system, '_create_vector_database') as spy:
                system._setup_vector_database()
                spy.assert_not_called()
        meta = system._read_index_meta(str(bin_path))
        assert meta is not None and meta['model'] == 'model-A'

    def test_rebuild_sidecar_records_built_from_commit(self, tmp_path):
        """重建時 sidecar 記錄建置當下的 FAQ_data HEAD"""
        bin_path = tmp_path / "vec.bin"
        fake_commit = "3c4dcf8" + "0" * 33
        with patch.dict('utils.respond.CONFIG', {'VECTOR_MODEL': 'model-A'}), \
             patch('utils.respond.get_faq_data_commit', return_value=fake_commit):
            system = self._make_system(bin_path, dim=8,
                                       data=[{'title': 't', 'context': 'c'}])
            system._create_vector_database()
        assert system._read_index_meta(str(bin_path))['built_from_commit'] == fake_commit

    def test_rebuild_sidecar_records_null_when_no_clone(self, tmp_path):
        """無 FAQ_data clone 的 instance：sidecar 明確記 null（端點回 null＝未知）"""
        bin_path = tmp_path / "vec.bin"
        with patch.dict('utils.respond.CONFIG', {'VECTOR_MODEL': 'model-A'}), \
             patch('utils.respond.get_faq_data_commit', return_value=None):
            system = self._make_system(bin_path, dim=8,
                                       data=[{'title': 't', 'context': 'c'}])
            system._create_vector_database()
        meta = system._read_index_meta(str(bin_path))
        assert 'built_from_commit' in meta
        assert meta['built_from_commit'] is None

    def test_update_vector_database_records_built_from_commit(self, tmp_path):
        """定時重建（auto-update 偵測到 CSV 變更的路徑）同樣更新建置來源 commit"""
        bin_path = tmp_path / "vec.bin"
        old_commit, new_commit = "a" * 40, "b" * 40
        data = [{'title': 't', 'context': 'c'}]
        with patch.dict('utils.respond.CONFIG', {'VECTOR_MODEL': 'model-A'}):
            with patch('utils.respond.get_faq_data_commit', return_value=old_commit):
                system = self._make_system(bin_path, dim=8, data=data)
                system._create_vector_database()
            assert system._read_index_meta(str(bin_path))['built_from_commit'] == old_commit

            # 語料前進一版後定時重建 → sidecar 跟著換成新 commit
            with patch('utils.respond.get_faq_data_commit', return_value=new_commit), \
                 patch.object(system, '_load_data_from_csv', return_value=data):
                system._update_vector_database()
            assert system._read_index_meta(str(bin_path))['built_from_commit'] == new_commit

    def test_legacy_backfill_records_null_not_current_head(self, tmp_path):
        """legacy index 補寫 sidecar 時 built_from_commit 須為 null，即使現在讀得到 HEAD

        該 index 建置當時的 clone HEAD 不可考——把「現在的」HEAD 寫成建置
        來源是把未知偽裝成事實，對帳欄位錯的 hash 比 null 危害大。
        """
        bin_path = tmp_path / "vec.bin"
        with patch.dict('utils.respond.CONFIG', {'VECTOR_MODEL': 'model-A'}):
            system = self._make_system(bin_path, dim=8,
                                       data=[{'title': 't', 'context': 'c'}])
            system._create_vector_database()
        os.remove(str(bin_path) + '.meta.json')  # 模擬 legacy index（無 sidecar）

        with patch.dict('utils.respond.CONFIG', {'VECTOR_MODEL': 'model-A'}), \
             patch('utils.respond.get_faq_data_commit', return_value="e" * 40):
            with patch.object(system, '_create_vector_database') as spy:
                system._setup_vector_database()
                spy.assert_not_called()  # 維度相符 → 補寫而非重建
        meta = system._read_index_meta(str(bin_path))
        assert meta is not None
        assert meta['built_from_commit'] is None
        assert system._db.index.ntotal == 1

    def test_build_failure_leaves_existing_index_untouched(self, tmp_path):
        """build 失敗（encode 拋例外）→ 既有 .bin / .meta.json 完全不變"""
        bin_path = tmp_path / "vec.bin"
        with patch.dict('utils.respond.CONFIG', {'VECTOR_MODEL': 'model-A'}):
            system = self._make_system(bin_path, dim=8, data=[{'title': 't', 'context': 'c'}])
            system._create_vector_database()
            with open(str(bin_path), 'rb') as f:
                before_bytes = f.read()
            before_meta = system._read_index_meta(str(bin_path))

            system.st_model.encode.side_effect = RuntimeError("encode boom")
            with pytest.raises(RuntimeError):
                system._create_vector_database()

        with open(str(bin_path), 'rb') as f:
            after_bytes = f.read()
        assert after_bytes == before_bytes
        assert system._read_index_meta(str(bin_path)) == before_meta

    def test_successful_rebuild_keeps_prev_backup_and_path_present(self, tmp_path):
        """成功重建：新 index 就位、舊版保留為 .prev，且換檔當下 path 不缺檔（copy-not-move）"""
        bin_path = tmp_path / "vec.bin"
        with patch.dict('utils.respond.CONFIG', {'VECTOR_MODEL': 'model-A'}):
            system = self._make_system(bin_path, dim=8, data=[{'title': 't1', 'context': 'c1'}])
            system._create_vector_database()
            assert system._db.index.ntotal == 1
            assert not os.path.exists(str(bin_path) + '.prev')  # 首次 build 還沒有備份

            # 第二次 build：資料 2 筆
            system._db = _DbState(
                data=[{'title': 't1', 'context': 'c1'}, {'title': 't2', 'context': 'c2'}],
                index=system._db.index,
            )
            real_replace = os.replace
            seen = {}

            def checking_replace(src, dst):
                if str(dst) == str(bin_path):
                    # 換檔前 path 仍須存在（copy 而非 rename）
                    seen['path_present'] = os.path.exists(str(bin_path))
                return real_replace(src, dst)

            with patch('utils.respond.os.replace', side_effect=checking_replace):
                system._create_vector_database()

        assert seen.get('path_present') is True
        assert os.path.exists(str(bin_path) + '.prev')
        assert faiss.read_index(str(bin_path)).ntotal == 2   # 新版就位
        assert faiss.read_index(str(bin_path) + '.prev').ntotal == 1  # 備份為舊版

    def test_legacy_load_sidecar_write_failure_still_loads(self, tmp_path):
        """legacy 載入時補寫 sidecar 失敗（唯讀 FS）→ 仍正常載入、不重建"""
        bin_path = tmp_path / "vec.bin"
        with patch.dict('utils.respond.CONFIG', {'VECTOR_MODEL': 'model-A'}):
            system = self._make_system(bin_path, dim=8, data=[{'title': 't', 'context': 'c'}])
            system._create_vector_database()
        os.remove(str(bin_path) + '.meta.json')

        with patch.dict('utils.respond.CONFIG', {'VECTOR_MODEL': 'model-A'}):
            with patch.object(system, '_create_vector_database') as spy:
                with patch.object(system, '_write_index_meta', side_effect=OSError("read-only fs")):
                    system._setup_vector_database()
                spy.assert_not_called()
        assert system._db.index is not None
        assert system._db.index.ntotal == 1

    def test_prompt_style_change_triggers_rebuild(self, tmp_path):
        """同模型但 EMBEDDING_PROMPT_STYLE 改變（e5→none）→ 觸發重建、sidecar 更新。

        這是本次修正的核心：舊版只比對 model，換 prompt 策略會靜默沿用不相容 index。
        用 e5→none（兩者皆走 st_model.encode，mock 可正常編碼）避免混入 gemma dispatch。
        """
        bin_path = tmp_path / "vec.bin"
        with patch.dict('utils.respond.CONFIG',
                        {'VECTOR_MODEL': 'model-A', 'EMBEDDING_PROMPT_STYLE': 'e5'}):
            system = self._make_system(bin_path, dim=8, data=[{'title': 't', 'context': 'c'}])
            system._create_vector_database()
            assert system._read_index_meta(str(bin_path))['prompt_style'] == 'e5'

        with patch.dict('utils.respond.CONFIG',
                        {'VECTOR_MODEL': 'model-A', 'EMBEDDING_PROMPT_STYLE': 'none'}):
            with patch.object(system, '_create_vector_database',
                              wraps=system._create_vector_database) as spy:
                system._setup_vector_database()
                spy.assert_called_once()
            assert system._read_index_meta(str(bin_path))['prompt_style'] == 'none'
        assert os.path.exists(str(bin_path) + '.prev')

    def test_same_prompt_style_does_not_rebuild(self, tmp_path):
        """同模型同 prompt 策略（sidecar prompt_style 與目前一致）→ 載入不重建。"""
        bin_path = tmp_path / "vec.bin"
        with patch.dict('utils.respond.CONFIG',
                        {'VECTOR_MODEL': 'model-A', 'EMBEDDING_PROMPT_STYLE': 'none'}):
            system = self._make_system(bin_path, dim=8, data=[{'title': 't', 'context': 'c'}])
            system._create_vector_database()
            with patch.object(system, '_create_vector_database') as spy:
                system._setup_vector_database()
                spy.assert_not_called()
        assert system._db.index.ntotal == 1

    def test_legacy_no_sidecar_non_e5_style_rebuilds(self, tmp_path):
        """legacy index（無 sidecar）在目前策略非 e5 時 → 重建。

        legacy index 一律 e5 建立；目前策略若為 none/gemma，沿用會造成 prompt 慣例不符。
        用 none 避免混入 gemma dispatch。
        """
        bin_path = tmp_path / "vec.bin"
        with patch.dict('utils.respond.CONFIG',
                        {'VECTOR_MODEL': 'model-A', 'EMBEDDING_PROMPT_STYLE': 'e5'}):
            system = self._make_system(bin_path, dim=8, data=[{'title': 't', 'context': 'c'}])
            system._create_vector_database()
        os.remove(str(bin_path) + '.meta.json')  # 模擬 legacy index（無 sidecar）

        with patch.dict('utils.respond.CONFIG',
                        {'VECTOR_MODEL': 'model-A', 'EMBEDDING_PROMPT_STYLE': 'none'}):
            with patch.object(system, '_create_vector_database',
                              wraps=system._create_vector_database) as spy:
                system._setup_vector_database()
                spy.assert_called_once()
            assert system._read_index_meta(str(bin_path))['prompt_style'] == 'none'

    def _strip_prompt_style_from_sidecar(self, bin_path):
        """把 sidecar 的 prompt_style 欄位移除，模擬「只記 model」的升級前 sidecar。"""
        meta_path = str(bin_path) + '.meta.json'
        with open(meta_path, encoding='utf-8') as f:
            meta = json.load(f)
        del meta['prompt_style']
        with open(meta_path, mode='w', encoding='utf-8') as f:
            json.dump(meta, f, ensure_ascii=False)

    def test_sidecar_without_prompt_style_rebuilds_when_current_not_e5(self, tmp_path):
        """遷移路徑：升級前的 sidecar 有 model 但無 prompt_style，目前策略非 e5 → 重建。

        這正是本次升級上線會走的路徑：舊 sidecar 由「只記 model」的版本寫出，
        索引實際是 e5 前綴建立；升級後若 style 已是 gemma/none，沿用會靜默劣化，必須重建。
        用 none 代表非 e5，避免混入 gemma dispatch（mock 的 encode 才能正常產生向量）。
        """
        bin_path = tmp_path / "vec.bin"
        with patch.dict('utils.respond.CONFIG',
                        {'VECTOR_MODEL': 'model-A', 'EMBEDDING_PROMPT_STYLE': 'e5'}):
            system = self._make_system(bin_path, dim=8, data=[{'title': 't', 'context': 'c'}])
            system._create_vector_database()
        self._strip_prompt_style_from_sidecar(bin_path)
        assert 'prompt_style' not in system._read_index_meta(str(bin_path))

        with patch.dict('utils.respond.CONFIG',
                        {'VECTOR_MODEL': 'model-A', 'EMBEDDING_PROMPT_STYLE': 'none'}):
            with patch.object(system, '_create_vector_database',
                              wraps=system._create_vector_database) as spy:
                system._setup_vector_database()
                spy.assert_called_once()
            # 重建後 sidecar 補上目前策略，後續啟動即可正常比對
            assert system._read_index_meta(str(bin_path))['prompt_style'] == 'none'

    def test_sidecar_without_prompt_style_loads_when_current_is_e5(self, tmp_path):
        """遷移路徑反面：舊 sidecar 無 prompt_style 但目前仍是 e5 → 預設視為 e5，不重建。

        避免升級後對一票仍用 e5 模型的部署造成不必要的全量重建。
        """
        bin_path = tmp_path / "vec.bin"
        with patch.dict('utils.respond.CONFIG',
                        {'VECTOR_MODEL': 'model-A', 'EMBEDDING_PROMPT_STYLE': 'e5'}):
            system = self._make_system(bin_path, dim=8, data=[{'title': 't', 'context': 'c'}])
            system._create_vector_database()
            self._strip_prompt_style_from_sidecar(bin_path)

            with patch.object(system, '_create_vector_database') as spy:
                system._setup_vector_database()
                spy.assert_not_called()
        assert system._db.index.ntotal == 1

    def test_resolve_prompt_style_auto_infers_from_model_name(self, tmp_path):
        """auto 策略依 VECTOR_MODEL 名稱推斷：含 gemma→gemma，其餘→e5；顯式值直接生效。"""
        bin_path = tmp_path / "vec.bin"
        system = self._make_system(bin_path, dim=8, data=[{'title': 't', 'context': 'c'}])
        with patch.dict('utils.respond.CONFIG',
                        {'EMBEDDING_PROMPT_STYLE': 'auto',
                         'VECTOR_MODEL': 'taide/embeddinggemma-GTAIDE-300m'}):
            assert system._resolve_prompt_style() == 'gemma'
        with patch.dict('utils.respond.CONFIG',
                        {'EMBEDDING_PROMPT_STYLE': 'auto',
                         'VECTOR_MODEL': 'intfloat/multilingual-e5-large'}):
            assert system._resolve_prompt_style() == 'e5'
        with patch.dict('utils.respond.CONFIG',
                        {'EMBEDDING_PROMPT_STYLE': 'none',
                         'VECTOR_MODEL': 'taide/embeddinggemma-GTAIDE-300m'}):
            assert system._resolve_prompt_style() == 'none'  # 顯式覆寫 auto 推斷

    def test_encode_texts_gemma_dispatch_uses_role_specific_api(self, tmp_path):
        """gemma 策略：改呼叫 encode_query / encode_document，不再手動加 e5 前綴。"""
        bin_path = tmp_path / "vec.bin"
        system = self._make_system(bin_path, dim=8, data=[{'title': 't', 'context': 'c'}])
        system.st_model = MagicMock()
        system.st_model.encode_query.return_value = np.ones((1, 8), dtype='float32')
        system.st_model.encode_document.return_value = np.ones((1, 8), dtype='float32')

        with patch.dict('utils.respond.CONFIG', {'EMBEDDING_PROMPT_STYLE': 'gemma'}):
            system._encode_texts(["查詢"], role="query")
            system._encode_texts(["文件"], role="document")

        system.st_model.encode_query.assert_called_once_with(["查詢"])
        system.st_model.encode_document.assert_called_once_with(["文件"])
        system.st_model.encode.assert_not_called()

    def test_encode_texts_gemma_old_st_raises(self, tmp_path):
        """gemma 策略但 sentence-transformers 過舊（無 encode_query）→ 明確報錯，不靜默降級。

        不可退回 encode()：那會建出無 prompt 的 index 卻把 sidecar 記成 gemma，
        日後升級 ST 後 sidecar 比對相符而不重建，造成查詢有 prompt、index 無 prompt
        的同維度靜默劣化。寧可中止並要求修環境。
        """
        bin_path = tmp_path / "vec.bin"
        system = self._make_system(bin_path, dim=8, data=[{'title': 't', 'context': 'c'}])
        # 用 spec 限制屬性，模擬舊版 ST 沒有 encode_query / encode_document
        system.st_model = MagicMock(spec=['encode'])

        with patch.dict('utils.respond.CONFIG', {'EMBEDDING_PROMPT_STYLE': 'gemma'}):
            with pytest.raises(RuntimeError, match="sentence-transformers>=5.0"):
                system._encode_texts(["查詢"], role="query")

        system.st_model.encode.assert_not_called()

    def test_encode_texts_rejects_unknown_role(self, tmp_path):
        """role 打錯字 → ValueError；不可讓 gemma 策略靜默退化成無 prompt 編碼。"""
        bin_path = tmp_path / "vec.bin"
        system = self._make_system(bin_path, dim=8, data=[{'title': 't', 'context': 'c'}])
        system.st_model = MagicMock()

        with pytest.raises(ValueError, match="'query' 或 'document'"):
            system._encode_texts(["文字"], role="doc")

        system.st_model.encode.assert_not_called()
