"""utils/data_version.py 的單元測試（語料版本對帳欄位）"""

import json
import os
from datetime import datetime

import pytest

from utils.data_version import (get_faq_data_commit, get_data_updated_at,
                                get_index_built_from_commit)

FAKE_HASH = "3c4dcf8" + "0" * 33  # 40 碼 hex


def _make_git_dir(tmp_path):
    git_dir = tmp_path / "FAQ_data" / ".git"
    git_dir.mkdir(parents=True)
    return git_dir


class TestGetFaqDataCommit:
    def test_no_clone_returns_none(self, tmp_path):
        """無 FAQ_data clone（未啟用 auto-update）須回 None 不報錯"""
        assert get_faq_data_commit(str(tmp_path / "FAQ_data")) is None

    def test_symbolic_ref_loose(self, tmp_path):
        """HEAD 為 symbolic ref、loose ref 檔存在（clone 後的常態）"""
        git_dir = _make_git_dir(tmp_path)
        (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (git_dir / "refs" / "heads").mkdir(parents=True)
        (git_dir / "refs" / "heads" / "main").write_text(FAKE_HASH + "\n", encoding="utf-8")

        assert get_faq_data_commit(str(tmp_path / "FAQ_data")) == FAKE_HASH

    def test_symbolic_ref_packed(self, tmp_path):
        """loose ref 不存在時退到 packed-refs（git gc 後的狀態）"""
        git_dir = _make_git_dir(tmp_path)
        (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (git_dir / "packed-refs").write_text(
            "# pack-refs with: peeled fully-peeled sorted\n"
            f"{'b' * 40} refs/heads/other\n"
            f"{FAKE_HASH} refs/heads/main\n"
            f"^{'c' * 40}\n",
            encoding="utf-8",
        )

        assert get_faq_data_commit(str(tmp_path / "FAQ_data")) == FAKE_HASH

    def test_detached_head(self, tmp_path):
        """detached HEAD：HEAD 檔直接是 commit hash"""
        git_dir = _make_git_dir(tmp_path)
        (git_dir / "HEAD").write_text(FAKE_HASH + "\n", encoding="utf-8")

        assert get_faq_data_commit(str(tmp_path / "FAQ_data")) == FAKE_HASH

    @pytest.mark.parametrize("content", [
        "not-a-hash",       # 非 hex
        "a" * 41,           # 非法長度（僅接受 40 / 64 碼）
        "",                 # 空檔
    ])
    def test_corrupt_head_returns_none(self, tmp_path, content):
        """HEAD 內容非 ref 也非合法 hash（損壞）須回 None"""
        git_dir = _make_git_dir(tmp_path)
        (git_dir / "HEAD").write_text(content + "\n", encoding="utf-8")

        assert get_faq_data_commit(str(tmp_path / "FAQ_data")) is None

    def test_dangling_ref_returns_none(self, tmp_path):
        """ref 檔與 packed-refs 都找不到時須回 None"""
        git_dir = _make_git_dir(tmp_path)
        (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

        assert get_faq_data_commit(str(tmp_path / "FAQ_data")) is None

    @pytest.mark.parametrize("ref_line", [
        "ref: ../../outside",                       # 不在 refs/ 下
        "ref: refs/heads/../../../../outside",      # '..' 組件 traversal
        "ref: refs/c:/evil",                        # 磁碟機字母（Windows join 會重設路徑）
        "ref: refs//heads",                         # 空組件
        "ref: refs/.hidden/x",                      # 組件以 '.' 開頭（git 本身禁止）
    ])
    def test_malicious_symbolic_ref_returns_none(self, tmp_path, ref_line):
        """構造過的 symbolic ref 不得讀到 .git 外的檔案"""
        git_dir = _make_git_dir(tmp_path)
        (git_dir / "HEAD").write_text(ref_line + "\n", encoding="utf-8")
        # traversal 目標放一個內容合法的 hash 檔，證明即使檔案存在也不會被讀到
        (tmp_path / "outside").write_text(FAKE_HASH, encoding="utf-8")

        assert get_faq_data_commit(str(tmp_path / "FAQ_data")) is None

    def test_symlinked_ref_outside_git_dir_returns_none(self, tmp_path):
        """loose ref 是指向 .git 外的 symlink 時須拒讀（realpath containment）"""
        git_dir = _make_git_dir(tmp_path)
        (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (git_dir / "refs" / "heads").mkdir(parents=True)
        outside = tmp_path / "outside"
        outside.write_text(FAKE_HASH, encoding="utf-8")
        try:
            os.symlink(str(outside), str(git_dir / "refs" / "heads" / "main"))
        except OSError:
            pytest.skip("此環境無法建立 symlink（Windows 需系統管理員或開發人員模式）")

        assert get_faq_data_commit(str(tmp_path / "FAQ_data")) is None

    def test_symlinked_head_outside_git_dir_returns_none(self, tmp_path):
        """HEAD 本身是指向 .git 外的 symlink 時須拒讀（containment 涵蓋 HEAD）"""
        git_dir = _make_git_dir(tmp_path)
        outside = tmp_path / "outside"
        outside.write_text(FAKE_HASH, encoding="utf-8")  # detached HEAD 形式的內容
        try:
            os.symlink(str(outside), str(git_dir / "HEAD"))
        except OSError:
            pytest.skip("此環境無法建立 symlink（Windows 需系統管理員或開發人員模式）")

        assert get_faq_data_commit(str(tmp_path / "FAQ_data")) is None

    def test_symlinked_packed_refs_outside_git_dir_returns_none(self, tmp_path):
        """packed-refs 是指向 .git 外的 symlink 時須拒讀（containment 涵蓋 packed-refs）"""
        git_dir = _make_git_dir(tmp_path)
        (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        outside = tmp_path / "outside-packed"
        outside.write_text(f"{FAKE_HASH} refs/heads/main\n", encoding="utf-8")
        try:
            os.symlink(str(outside), str(git_dir / "packed-refs"))
        except OSError:
            pytest.skip("此環境無法建立 symlink（Windows 需系統管理員或開發人員模式）")

        assert get_faq_data_commit(str(tmp_path / "FAQ_data")) is None

    def test_symlinked_ref_dir_outside_git_dir_returns_none(self, tmp_path):
        """中繼目錄（refs/heads）symlink 指向 .git 外時 realpath containment 須擋下"""
        git_dir = _make_git_dir(tmp_path)
        (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (git_dir / "refs").mkdir()
        outside_dir = tmp_path / "outside-heads"
        outside_dir.mkdir()
        (outside_dir / "main").write_text(FAKE_HASH, encoding="utf-8")
        try:
            os.symlink(
                str(outside_dir), str(git_dir / "refs" / "heads"),
                target_is_directory=True,
            )
        except OSError:
            pytest.skip("此環境無法建立 symlink（Windows 需系統管理員或開發人員模式）")

        assert get_faq_data_commit(str(tmp_path / "FAQ_data")) is None

    def test_invalid_utf8_head_returns_none(self, tmp_path):
        """HEAD 內容非 UTF-8 時須回 None，不得讓 UnicodeDecodeError 冒出（500）"""
        git_dir = _make_git_dir(tmp_path)
        (git_dir / "HEAD").write_bytes(b"\xff\xfe ref: refs/heads/main\n")

        assert get_faq_data_commit(str(tmp_path / "FAQ_data")) is None

    def test_invalid_utf8_packed_refs_returns_none(self, tmp_path):
        """packed-refs 非 UTF-8 時須回 None 而非拋例外"""
        git_dir = _make_git_dir(tmp_path)
        (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (git_dir / "packed-refs").write_bytes(b"\xff\xfe\xfa")

        assert get_faq_data_commit(str(tmp_path / "FAQ_data")) is None

    @pytest.mark.parametrize("loose_content", [
        b"\xff\xfe\xfa",    # 非 UTF-8
        b"not-a-hash\n",    # ASCII 垃圾
        b"",                # 空檔
    ])
    def test_corrupt_loose_ref_not_masked_by_stale_packed(self, tmp_path, loose_content):
        """loose ref 存在但無效時須回 None，不得退到可能過期的 packed-refs 條目

        對帳欄位回過期 hash 比回 null 危害大（會直接餵進 eval 結論），
        故 packed-refs fallback 僅限 loose ref 確定不存在時。
        """
        git_dir = _make_git_dir(tmp_path)
        (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (git_dir / "refs" / "heads").mkdir(parents=True)
        (git_dir / "refs" / "heads" / "main").write_bytes(loose_content)
        stale_hash = "d" * 40
        (git_dir / "packed-refs").write_text(
            f"{stale_hash} refs/heads/main\n", encoding="utf-8",
        )

        assert get_faq_data_commit(str(tmp_path / "FAQ_data")) is None

    def test_unreadable_loose_ref_not_masked_by_stale_packed(self, tmp_path, monkeypatch):
        """loose ref 存在與否無法判定（權限錯誤）時須回 None，不得退 packed-refs

        os.path.lexists 對任何 OSError 都回 False，會把「無法判定」誤報成
        「不存在」而誤觸 fallback——此案例鎖住顯式 lstat 僅對
        FileNotFoundError 才 fallback 的行為。
        """
        git_dir = _make_git_dir(tmp_path)
        (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (git_dir / "refs" / "heads").mkdir(parents=True)
        (git_dir / "refs" / "heads" / "main").write_text(FAKE_HASH, encoding="utf-8")
        stale_hash = "d" * 40
        (git_dir / "packed-refs").write_text(
            f"{stale_hash} refs/heads/main\n", encoding="utf-8",
        )
        ref_path = os.path.normpath(str(git_dir / "refs" / "heads" / "main"))
        real_stat, real_lstat = os.stat, os.lstat

        def _deny(real):
            def wrapper(path, *args, **kwargs):
                if os.path.normpath(str(path)) == ref_path:
                    raise PermissionError(13, "Permission denied", str(path))
                return real(path, *args, **kwargs)
            return wrapper

        monkeypatch.setattr("utils.data_version.os.stat", _deny(real_stat))
        monkeypatch.setattr("utils.data_version.os.lstat", _deny(real_lstat))

        assert get_faq_data_commit(str(tmp_path / "FAQ_data")) is None

    @pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="mkfifo 僅 POSIX 可用")
    def test_fifo_head_returns_none(self, tmp_path):
        """HEAD 是 FIFO 等 special file 時須拒讀而非阻塞請求"""
        git_dir = _make_git_dir(tmp_path)
        os.mkfifo(str(git_dir / "HEAD"))

        assert get_faq_data_commit(str(tmp_path / "FAQ_data")) is None


class TestGetDataUpdatedAt:
    def test_missing_file_returns_none(self, tmp_path):
        assert get_data_updated_at(str(tmp_path / "vector_database.bin")) is None

    def test_existing_file_returns_tz_aware_iso(self, tmp_path):
        db = tmp_path / "vector_database.bin"
        db.write_bytes(b"fake")

        result = get_data_updated_at(str(db))

        parsed = datetime.fromisoformat(result)
        assert parsed.tzinfo is not None
        # mtime 一致（fromisoformat 解析回來與檔案 mtime 相差 < 1 秒）
        assert abs(parsed.timestamp() - db.stat().st_mtime) < 1

    @pytest.mark.parametrize("bad_mtime", [1e18, -1e18])
    def test_out_of_range_mtime_returns_none(self, tmp_path, monkeypatch, bad_mtime):
        """損壞的檔案系統時間戳（極端值/負值）須回 None，不得讓例外冒出（500）"""
        db = tmp_path / "vector_database.bin"
        db.write_bytes(b"fake")
        monkeypatch.setattr(
            "utils.data_version.os.path.getmtime", lambda p: bad_mtime,
        )

        assert get_data_updated_at(str(db)) is None


class TestGetIndexBuiltFromCommit:
    """index sidecar 的 built_from_commit → 端點 index_built_from_commit"""

    def _write_sidecar(self, tmp_path, meta):
        db_path = tmp_path / "vector_database.bin"
        (tmp_path / "vector_database.bin.meta.json").write_text(
            json.dumps(meta), encoding="utf-8",
        )
        return str(db_path)

    def test_missing_sidecar_returns_none(self, tmp_path):
        """無 sidecar（index 尚未建立或中途崩潰）須回 None 不報錯"""
        assert get_index_built_from_commit(str(tmp_path / "vector_database.bin")) is None

    @pytest.mark.parametrize("commit", [FAKE_HASH, "a" * 64])
    def test_valid_commit_returned(self, tmp_path, commit):
        """sidecar 有合法 hash（40 碼 SHA-1 / 64 碼 SHA-256）時原樣回傳"""
        db_path = self._write_sidecar(
            tmp_path, {"model": "m", "built_from_commit": commit},
        )

        assert get_index_built_from_commit(db_path) == commit

    def test_field_absent_returns_none(self, tmp_path):
        """舊版 sidecar（無 built_from_commit 欄位）須回 None——additive 向後相容"""
        db_path = self._write_sidecar(
            tmp_path, {"model": "m", "dimension": 1024},
        )

        assert get_index_built_from_commit(db_path) is None

    def test_field_null_returns_none(self, tmp_path):
        """建置時無 clone / legacy 補寫（明確記 null）須回 None"""
        db_path = self._write_sidecar(
            tmp_path, {"model": "m", "built_from_commit": None},
        )

        assert get_index_built_from_commit(db_path) is None

    @pytest.mark.parametrize("bad_value", [
        "not-a-hash",       # 非 hex
        "a" * 41,           # 非法長度
        FAKE_HASH.upper(),  # 大寫（git hash 一律小寫）
        FAKE_HASH + "\n",   # 尾隨換行（$ 錨點會容忍，須用 \Z 擋下）
        12345,              # 型別不符
        [FAKE_HASH],        # 型別不符（list）
    ])
    def test_invalid_field_value_returns_none(self, tmp_path, bad_value):
        """欄位存在但內容不合法（sidecar 被改壞）須回 None，不回可疑值"""
        db_path = self._write_sidecar(
            tmp_path, {"model": "m", "built_from_commit": bad_value},
        )

        assert get_index_built_from_commit(db_path) is None

    @pytest.mark.parametrize("raw", [
        b"{not json",                    # JSON 損壞
        # 深度巢狀（json.loads 拋 RecursionError 而非 ValueError）。
        # 需給 id：預設 id 是 10 萬字元的 bytes 內容，tmp_path 以測試名
        # 建目錄會超過 Windows 路徑長度上限，測試在 setup 就掛。
        pytest.param(b"[" * 100000, id="deeply-nested"),
        b"[1, 2, 3]",                    # 頂層非 dict
        b'"just a string"',              # 頂層非 dict（字串）
        b"\xff\xfe\xfa",                 # 非 UTF-8
        b"",                             # 空檔
    ])
    def test_corrupt_sidecar_returns_none(self, tmp_path, raw):
        """sidecar 內容損壞時須回 None 而非讓例外冒到端點變 500"""
        (tmp_path / "vector_database.bin.meta.json").write_bytes(raw)

        assert get_index_built_from_commit(str(tmp_path / "vector_database.bin")) is None

    @pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="mkfifo 僅 POSIX 可用")
    def test_fifo_sidecar_returns_none(self, tmp_path):
        """sidecar 是 FIFO 等 special file 時須拒讀而非阻塞請求"""
        os.mkfifo(str(tmp_path / "vector_database.bin.meta.json"))

        assert get_index_built_from_commit(str(tmp_path / "vector_database.bin")) is None
