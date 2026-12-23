"""語料版本資訊：供 /api/rag/embedding-info 回報資料版本，讓 eval run 可對帳。

背景：比較兩個 embedding 模型時，若兩側語料快照不同，會誤判命中率差距。
此模組提供以下對帳欄位：

- get_faq_data_commit(): FAQ_data/ git clone 的 HEAD commit（語料上游版本）。
  只在啟用 auto-update（設定 REPO_URL）的 instance 存在；無 clone 時回 None。
  注意 commit 可能與實際資料脫鉤（auto-update 停用後 CSV 可被手動改動），
  故僅代表「上次同步的上游版本」。
- get_data_updated_at(): vector_database.bin 的 mtime（「這個索引何時建的」）。
  檔案層級、所有 instance 都有，是 commit 脫鉤時的 fallback／交叉對帳欄位。
- get_index_built_from_commit(): index sidecar 記錄的建置來源 commit
  （「這個索引是用哪版語料建的」）。與 get_faq_data_commit() 的
  「現在的 clone HEAD」不一致即代表索引落後語料，eval 工具可直接判讀，
  不必再從 mtime 與 commit 同步時間人工推斷。

端點是同步 handler、每次請求都會呼叫，因此 commit 直接讀 .git/HEAD 與 ref 檔
（兩個 <100 bytes 的檔案），不 spawn `git rev-parse` 子行程，也就不需要
「在 auto_update 完成時刷新」的快取失效機制。

.git 的內容一律當不可信的檔案系統輸入處理（端點經前端 proxy 對外可見，而
FAQ_data 是 volume 掛載、可被容器外改動）：HEAD、loose ref、packed-refs 的
路徑全部經 _contained_path 做 realpath containment（'..' traversal 或 symlink
指出 .git 外一律拒絕），symbolic ref 另過組件白名單；所有檔案讀取前先確認是
regular file（避免 FIFO 等 special file 卡住請求）、設讀取量上限；內容非
UTF-8 時回 None，而非讓例外冒到端點變 500。packed-refs fallback 僅在 loose
ref 確定不存在（FileNotFoundError）時觸發，「無法判定存在與否」不算不存在。
"""

import json
import os
import re
import stat
from datetime import datetime
from typing import Optional

# 與 auto_update.py / utils/update_data.py 的 DATA_DIR 慣例一致（相對於 cwd）。
FAQ_DATA_DIR = "FAQ_data"

# SHA-1 為 40 碼、SHA-256 repo 為 64 碼 hex；不符者視為損壞內容不回傳。
# 結尾錨點用 \Z 而非 $：$ 會容忍尾隨換行（re 語意），而 sidecar 的值來自
# JSON 內部、不經 _read_text 的 strip，"<hash>\n" 會原樣通過並回傳含換行的字串。
_COMMIT_HASH_PATTERN = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")

# symbolic ref 組件的保守白名單：不得以 '.' 開頭（git check-ref-format 本身
# 就禁止，順帶杜絕 '.'/'..' traversal 與空組件），字元排除 '\' 與 ':'——
# Windows 上 os.path.join 遇到帶磁碟機字母的組件會整段重設路徑
# （join("d:\\x", "c:y") → "c:y"）。罕見但合法的 ref 名被拒時回 None，
# 屬 fail-safe 方向；FAQ_data 實務上永遠是 refs/heads/main。
_REF_COMPONENT_PATTERN = re.compile(r"^[A-Za-z0-9_@+][A-Za-z0-9._@+-]*$")

# HEAD / loose ref 僅數十 bytes；packed-refs 與 ref 數成正比，FAQ_data 只有
# 個位數 refs。上限防止路徑誤指向大檔時整檔吃進記憶體。
_MAX_READ_CHARS = 1 << 20


def _read_text(path: str) -> Optional[str]:
    """讀取小型文字檔並去除首尾空白；讀不到、非 regular file、非 UTF-8 回 None。

    open 前先 stat 確認檔案型別：對 FIFO 等 special file 做 open/read 會阻塞，
    而這裡位在同步 handler 的請求路徑上，卡住的是 threadpool worker。
    stat 與 open 之間理論上有 TOCTOU 空窗，但能在本機 race .git 目錄的攻擊者
    已有更直接的手段，不在此模組的威脅模型內。
    """
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            return None
        with open(path, encoding="utf-8") as f:
            return f.read(_MAX_READ_CHARS).strip()
    except (OSError, UnicodeDecodeError):
        return None


def _contained_path(root: str, *parts: str) -> Optional[str]:
    """組出 root 下的路徑並確認解析後（含 symlink）仍在 root 內；否則回 None。

    HEAD、loose ref、packed-refs 一律經此檢查：檔案本身或中繼目錄
    （如 refs/heads）是指向 root 外的 symlink 時拒絕。root 本身若是
    symlink，以其解析後的位置為 containment 基準。realpath/normcase 對
    異常路徑（非法字元、內嵌 NUL）可能拋例外，一律視為不安全回 None。
    「驗證後、open 前」的 symlink 置換（TOCTOU）不在防護範圍——能在本機
    race .git 目錄的攻擊者已有更直接的手段（見 _read_text 的註記）。
    """
    try:
        path = os.path.join(root, *parts)
        real_root = os.path.normcase(os.path.realpath(root))
        real_path = os.path.normcase(os.path.realpath(path))
        if not real_path.startswith(real_root + os.sep):
            return None
        return path
    except (OSError, ValueError):
        return None


def _resolve_ref_path(git_dir: str, ref: str) -> Optional[str]:
    """把 symbolic ref 轉成 git_dir 內的 loose ref 路徑；不合法或不安全回 None。

    ref 值來自 .git/HEAD 的檔案內容，不假設它符合 git 的 ref 格式保證：
    先做結構檢查（必須位於 refs/ 下）與組件白名單（擋 '..'、空組件、
    磁碟機字母、反斜線），再交給 _contained_path 做 realpath containment
    ——組件全數合法時，loose ref 檔本身仍可能是指向 .git 外的 symlink。
    """
    parts = ref.split("/")
    if len(parts) < 2 or parts[0] != "refs":
        return None
    if not all(_REF_COMPONENT_PATTERN.match(p) for p in parts):
        return None
    return _contained_path(git_dir, *parts)


def _lookup_packed_ref(git_dir: str, ref: str) -> Optional[str]:
    """在 .git/packed-refs 中查 ref 的 commit hash（git gc 後 loose ref 會被收進來）。"""
    packed_path = _contained_path(git_dir, "packed-refs")
    if packed_path is None:
        return None
    content = _read_text(packed_path)
    if content is None:
        return None
    for line in content.splitlines():
        line = line.strip()
        # '#' 為 header、'^' 為前一行 tag 的 peeled hash，皆非 ref 本體
        if not line or line.startswith(("#", "^")):
            continue
        parts = line.split(None, 1)
        if len(parts) == 2 and parts[1] == ref:
            return parts[0]
    return None


def get_faq_data_commit(repo_dir: str = FAQ_DATA_DIR) -> Optional[str]:
    """回傳 FAQ_data git clone 的 HEAD commit hash；無 clone 或讀取失敗回 None。

    不 spawn git 子行程：HEAD 若是 symbolic ref（`ref: refs/heads/main`）就追到
    ref 檔（loose ref 不存在時退到 packed-refs）；detached HEAD 則直接是 hash。
    任何異常（非法 ref、traversal／symlink 指出 .git 外、非 UTF-8、非 hex hash）
    一律回 None，不拋例外。
    """
    git_dir = os.path.join(repo_dir, ".git")
    head_path = _contained_path(git_dir, "HEAD")
    if head_path is None:
        return None
    head = _read_text(head_path)
    if head is None:
        return None
    if head.startswith("ref: "):
        ref = head[len("ref: "):].strip()
        ref_path = _resolve_ref_path(git_dir, ref)
        if ref_path is None:
            return None
        commit = _read_text(ref_path)
        if commit is None:
            # 只有 loose ref「確定不存在」（FileNotFoundError）才退 packed-refs
            # （git gc 後的常態，也是 git 自身的優先序語意）。「存在但不可讀/
            # 無效」（非 UTF-8、special file、dangling symlink）或「存在與否
            # 無法判定」（權限等其他 OSError）都不退——os.path.lexists 會把
            # 後者誤報為不存在，故用顯式 lstat。packed 條目可能過期，對帳
            # 欄位回過期 hash 比回 null 危害大：null 會促使人工查證，錯的
            # hash 會直接餵進 eval 結論。
            try:
                os.lstat(ref_path)
            except FileNotFoundError:
                commit = _lookup_packed_ref(git_dir, ref)
            except OSError:
                return None
            else:
                return None
    else:
        commit = head
    if commit and _COMMIT_HASH_PATTERN.match(commit):
        return commit
    return None


def get_index_built_from_commit(vector_db_path: str) -> Optional[str]:
    """回傳 index sidecar 記錄的建置來源 commit；無 sidecar、無欄位或內容不合法回 None。

    sidecar 為 {vector_db_path}.meta.json（命名慣例須與 respond.SearchQASystem
    ._meta_path 一致），索引重建時由 _write_index_meta 寫入 built_from_commit
    （重建當下的 FAQ_data HEAD；無 clone 時為 null）。舊 sidecar 無此欄位、
    legacy 補寫的 sidecar（建置來源不可考，明確記 null）都回 None——additive
    向後相容，null 一律表示「未知」。

    sidecar 位於 volume 掛載的 data/，內容同樣當不可信輸入：_read_text 已擋
    non-regular file／超大檔／非 UTF-8，這裡再擋 JSON 損壞、深度巢狀、
    頂層非 dict、欄位型別不符、非 hex hash——全部回 None，不讓例外冒到端點。
    """
    content = _read_text(vector_db_path + ".meta.json")
    if content is None:
        return None
    try:
        meta = json.loads(content)
    except (ValueError, RecursionError):
        # RecursionError 非 ValueError 子類：深度巢狀 JSON（如數萬個 '['，
        # 在 _read_text 的 1 MiB 上限內就能做到）會打爆 json.loads 的遞迴，
        # 漏接會讓每次 embedding-info 請求 500。
        return None
    if not isinstance(meta, dict):
        return None
    commit = meta.get("built_from_commit")
    if isinstance(commit, str) and _COMMIT_HASH_PATTERN.match(commit):
        return commit
    return None


def get_data_updated_at(path: str) -> Optional[str]:
    """回傳檔案 mtime 的 ISO 8601 字串（含本地時區偏移）；讀不到或轉換失敗回 None。

    以 vector_database.bin 的 mtime 為「資料庫更新時間」：索引重建（首次啟動、
    auto-update、模型切換觸發 rebuild）都會原子替換該檔，mtime 即建置完成時間。
    fromtimestamp 也要包住：損壞的檔案系統時間戳（NTFS 極端值、負值）會拋
    OverflowError/ValueError/OSError（依平台而異），不能讓它冒到端點變 500。
    """
    try:
        mtime = os.path.getmtime(path)
        return datetime.fromtimestamp(mtime).astimezone().isoformat()
    except (OSError, OverflowError, ValueError):
        return None
