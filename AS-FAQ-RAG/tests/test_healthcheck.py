"""scripts/healthcheck.py 的單元測試。

CI smoke test、Docker HEALTHCHECK 與 start.sh/start.bat watcher 三條部署路徑
都依賴它的 exit code 語意（0=ok / 1=unreachable / 2=init failed / 3=initializing）
與埠解析（--port 參數 > PORT 環境變數 > 8000），此處直接驗證這兩塊，
避免改動時悄悄破壞健康訊號。
"""
import importlib.util
import io
import json
import os
import urllib.error
from unittest.mock import MagicMock, patch

import pytest

_HC_PATH = os.path.join(
    os.path.dirname(__file__), "..", "scripts", "healthcheck.py"
)
_spec = importlib.util.spec_from_file_location("healthcheck", _HC_PATH)
healthcheck = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(healthcheck)


def _fake_response(body: dict):
    """模擬 urlopen 回傳的 context manager（json.load 只需要 .read()）。"""
    m = MagicMock()
    m.__enter__.return_value = io.StringIO(json.dumps(body))
    return m


class TestPortResolution:
    """埠解析：--port 參數 > PORT 環境變數 > 8000。

    Docker HEALTHCHECK 與 start.sh 是不同行程，無法共享 shell 變數；
    若 healthcheck 寫死 8000，容器改埠後會探錯埠而永遠 unhealthy，
    故預設埠必須跟隨 PORT 環境變數（與 start.sh/start.bat 同一來源）。
    """

    def test_default_is_8000_without_env(self):
        with patch.dict(os.environ, {}, clear=True):
            assert healthcheck._default_port() == "8000"

    def test_default_follows_port_env(self):
        with patch.dict(os.environ, {"PORT": "9000"}):
            assert healthcheck._default_port() == "9000"

    def test_empty_port_env_falls_back_to_8000(self):
        """.env 留空占位（PORT=）時 compose env_file 會注入空字串——
        必須與 start.sh 的 ${PORT:-8000} 一致退回 8000，否則 uvicorn
        跑 8000、healthcheck 探 port 80 而永遠 unhealthy"""
        with patch.dict(os.environ, {"PORT": ""}):
            assert healthcheck._default_port() == "8000"

    def test_port_arg_overrides_env(self):
        """start.sh watcher 轉傳的 --port= 參數優先於環境變數"""
        with patch.dict(os.environ, {"PORT": "9000"}):
            port = healthcheck._parse_arg(
                ["--port=7000"], "port", healthcheck._default_port()
            )
        assert port == "7000"


class TestProbeExitCodes:
    """probe() 的四態映射。CI smoke test 對 2 立即失敗、對 3 續等，
    Docker --docker 模式再把 0/3→0、其餘→1，exit code 錯了整條訊號鏈都會誤判。"""

    URL = "http://localhost:8000/health"

    def test_ok_returns_0(self):
        with patch("urllib.request.urlopen",
                   return_value=_fake_response({"status": "ok"})):
            rc, _ = healthcheck.probe(self.URL)
        assert rc == 0

    def test_initializing_returns_3(self):
        with patch("urllib.request.urlopen",
                   return_value=_fake_response({"status": "initializing"})):
            rc, _ = healthcheck.probe(self.URL)
        assert rc == 3

    def test_error_503_returns_2_and_points_to_logs(self):
        """/health 對 init 失敗回 503（HTTPError），body 不含原始例外——
        訊息要導引使用者查服務端 log，而非期待 response 裡有原因"""
        err = urllib.error.HTTPError(
            self.URL, 503, "Service Unavailable", None,
            io.StringIO(json.dumps({"status": "error", "initialized": False})),
        )
        with patch("urllib.request.urlopen", side_effect=err):
            rc, msg = healthcheck.probe(self.URL)
        assert rc == 2
        assert "log" in msg

    def test_unreachable_returns_1(self):
        with patch("urllib.request.urlopen",
                   side_effect=urllib.error.URLError("connection refused")):
            rc, _ = healthcheck.probe(self.URL)
        assert rc == 1

    def test_unexpected_status_returns_1(self):
        with patch("urllib.request.urlopen",
                   return_value=_fake_response({"status": "weird"})):
            rc, _ = healthcheck.probe(self.URL)
        assert rc == 1


class TestDockerRcMapping:
    """--docker 的 exit code 映射：Docker 只認 0=healthy、1=unhealthy
    （2 為保留值），initializing 屬正常過渡（首次建索引/下載模型可達
    數分鐘）不應標 unhealthy。"""

    @pytest.mark.parametrize("rc,expected", [
        (0, 0),   # ok → healthy
        (3, 0),   # initializing → healthy（正常過渡）
        (1, 1),   # unreachable → unhealthy
        (2, 1),   # init failed → unhealthy（2 是 Docker 保留值，須映射為 1）
    ])
    def test_mapping(self, rc, expected):
        assert healthcheck._docker_rc(rc) == expected


class TestWatch:
    """watch() 只需驗證對 probe 結論的反應（輪詢細節不綁死）。"""

    @pytest.fixture(autouse=True)
    def _no_sleep(self):
        with patch.object(healthcheck.time, "sleep"):
            yield

    def test_returns_0_on_ok(self):
        with patch.object(healthcheck, "probe", return_value=(0, "status=ok")):
            assert healthcheck.watch("u", interval=1, attempts=3) == 0

    def test_returns_2_immediately_on_init_error(self):
        """初始化失敗不會自行恢復，第一次偵測到就要結束（不白等）"""
        probe_mock = MagicMock(return_value=(2, "status=error"))
        with patch.object(healthcheck, "probe", probe_mock):
            assert healthcheck.watch("u", interval=1, attempts=5) == 2
        assert probe_mock.call_count == 1

    def test_returns_3_when_still_initializing_after_attempts(self):
        with patch.object(healthcheck, "probe",
                          return_value=(3, "status=initializing")):
            assert healthcheck.watch("u", interval=1, attempts=4) == 3
