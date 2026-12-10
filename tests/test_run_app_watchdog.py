import subprocess
from unittest.mock import MagicMock, patch

import run_app


def test_check_streamlit_health_ok_and_bypasses_proxy():
    mock_resp = MagicMock()
    mock_resp.status = 200
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = False

    mock_opener = MagicMock()
    mock_opener.open.return_value = mock_resp

    with patch("run_app.urllib.request.ProxyHandler") as ph, patch(
        "run_app.urllib.request.build_opener", return_value=mock_opener
    ):
        assert run_app._check_streamlit_health(8501, timeout=2.0) is True
        ph.assert_called_once_with({})
        mock_opener.open.assert_called_once_with("http://127.0.0.1:8501/_stcore/health", timeout=2.0)


def test_check_streamlit_health_returns_false_on_error():
    mock_opener = MagicMock()
    mock_opener.open.side_effect = TimeoutError("timed out")
    with patch("run_app.urllib.request.build_opener", return_value=mock_opener):
        assert run_app._check_streamlit_health(8501, timeout=1.0) is False


def test_terminate_proc_kills_on_timeout():
    proc = MagicMock()
    proc.poll.return_value = None
    proc.wait.side_effect = [subprocess.TimeoutExpired(cmd="st", timeout=5.0), 0]
    run_app._terminate_proc(proc, grace_sec=0.1)
    proc.terminate.assert_called_once()
    proc.kill.assert_called_once()


def test_health_watchdog_startup_grace_and_three_strikes():
    # Within startup grace (<90s): never checks or kills
    kill, last_chk, strikes = run_app._should_kill_unhealthy(
        now=50.0, started_at=0.0, last_check_at=0.0, strikes=0, health_fn=lambda: False
    )
    assert (kill, strikes) == (False, 0)

    # Strike 1 at t=100
    kill, last_chk, strikes = run_app._should_kill_unhealthy(
        now=100.0, started_at=0.0, last_check_at=0.0, strikes=0, health_fn=lambda: False
    )
    assert (kill, last_chk, strikes) == (False, 100.0, 1)

    # Within 60s interval (t=130): skipped
    kill, last_chk, strikes = run_app._should_kill_unhealthy(
        now=130.0, started_at=0.0, last_check_at=100.0, strikes=1, health_fn=lambda: False
    )
    assert (kill, last_chk, strikes) == (False, 100.0, 1)

    # Strike 2 at t=160
    kill, last_chk, strikes = run_app._should_kill_unhealthy(
        now=160.0, started_at=0.0, last_check_at=100.0, strikes=1, health_fn=lambda: False
    )
    assert (kill, last_chk, strikes) == (False, 160.0, 2)

    # Healthy resets strikes to 0
    kill, last_chk, strikes = run_app._should_kill_unhealthy(
        now=220.0, started_at=0.0, last_check_at=160.0, strikes=2, health_fn=lambda: True
    )
    assert (kill, last_chk, strikes) == (False, 220.0, 0)

    # 3rd consecutive failure triggers kill+restart
    kill, last_chk, strikes = run_app._should_kill_unhealthy(
        now=280.0, started_at=0.0, last_check_at=220.0, strikes=2, health_fn=lambda: False
    )
    assert (kill, last_chk, strikes) == (True, 280.0, 3)


def test_compute_restart_delay_backoff():
    ts = [100.0, 120.0, 140.0]
    assert run_app._compute_restart_delay(ts, now=150.0) == run_app._RESTART_BACKOFF_NORMAL_SEC
    ts = [100.0, 110.0, 120.0, 130.0, 140.0]
    assert run_app._compute_restart_delay(ts, now=150.0) == run_app._RESTART_BACKOFF_RAPID_SEC
    # Old timestamps expire outside 300s window
    assert run_app._compute_restart_delay(ts, now=600.0) == run_app._RESTART_BACKOFF_NORMAL_SEC
    assert ts == []
