"""Stateful trigger history UI behavior; no network or execution engine."""
from types import SimpleNamespace

import pytest
from PySide6 import QtWidgets

from ai_quant_factors.bitget.cta_trigger_monitor import V13, CtaTriggerMonitor


@pytest.fixture
def monitor():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    cta = SimpleNamespace(builtin_only=True, load_trigger_progress=lambda *a: None,
                          session=SimpleNamespace(snapshot={"server_id": "s", "engine_epoch": "e",
                                                            "real_account": {"account_id": "a"}}))
    widget = CtaTriggerMonitor(cta)
    widget.set_strategy("V13", V13, None)
    yield widget
    widget.timer.stop()
    widget.close()
    widget.deleteLater()
    app.processEvents()


def accept(widget, points, *, instance="test"):
    widget._accept((widget.revision, None, None, {
        "instance": instance, "points": points, "status": "ready", "message": "",
        "source": "real", "latest_decision": points[-1]["time"] if points else None,
    }, ""))


def point():
    return {"time": 1_795_024_800, "score": 42.5, "source": "real", "trade": "",
            "action": "维持仓位", "price": 63072.1, "condition": "等待退出阈值"}


def test_first_failure_is_an_actionable_empty_state(monitor):
    monitor._accept((monitor.revision, None, None, None, "状态陈旧，正在重新同步"))
    assert monitor.chart_stack.currentWidget() is monitor.empty_page
    assert monitor.empty_title.text() == "触发进度暂不可用"
    assert "状态陈旧" in monitor.empty_description.text()
    assert not monitor.retry_button.isHidden() and monitor.retry_button.isEnabled()
    assert monitor.status.text() == ""
    assert not monitor.latest_button.isEnabled()


def test_refresh_failure_keeps_curve_then_success_clears_warning(monitor):
    row = point()
    accept(monitor, [row])
    monitor._accept((monitor.revision, None, None, None, "连接中断"))
    assert monitor.chart_stack.currentWidget() is monitor.plot
    assert monitor.plot.points == [row]
    assert "已保留上次记录" in monitor.status.text()
    assert monitor.status.property("failed") is True
    accept(monitor, [dict(row, score=50)])
    assert monitor.status.property("failed") is False
    assert "50.0%" in monitor.summary.text()
    assert "63,072.1 USDT" in monitor.decision.text()


def test_account_switch_clears_previous_accounts_curve_and_decision(monitor):
    accept(monitor, [point()])
    monitor.cta.session.snapshot["real_account"] = {"account_id": "b"}
    monitor.set_strategy("V13", V13, None)
    assert monitor.rows == {} and monitor.plot.points == []
    assert monitor.decision.text() == ""
    assert monitor.chart_stack.currentWidget() is monitor.empty_page
    assert not monitor.latest_button.isEnabled()


def test_latest_control_restores_latest_decision_range(monitor):
    row = point()
    accept(monitor, [dict(row, time=row["time"]-900), row])
    monitor.plot.view.translateBy(x=-7200)
    monitor.latest_button.click()
    left, right = monitor.plot.view.viewRange()[0]
    assert right == pytest.approx(row["time"] + 450)
    assert right-left == pytest.approx(3600)


def test_background_retry_on_empty_trigger_history_never_flashes_skeleton(monitor):
    import threading
    import time

    release = threading.Event()

    def load_progress(name, before=None):
        release.wait(3)
        return {"instance": "i1", "points": [], "status": "waiting", "message": "等待首个决策",
                "source": "real", "latest_decision": None}

    monitor.cta.load_trigger_progress = load_progress
    monitor.active = True
    try:
        # Initial load before any response shows skeleton once.
        monitor.load(force=True)
        assert not monitor.loading_cover.isHidden()
        release.set()
        deadline = time.monotonic() + 3
        while monitor.busy and time.monotonic() < deadline:
            QtWidgets.QApplication.instance().processEvents()
            time.sleep(.01)
        assert monitor.has_loaded is True
        assert monitor.loading_cover.isHidden()

        # Subsequent background poll while still empty (waiting) must NOT flash skeleton or disable button.
        release.clear()
        monitor.requested_at = 0
        monitor.load(force=False)
        assert monitor.busy
        assert monitor.loading_cover.isHidden()
        assert monitor.refresh_button.isEnabled()
        release.set()
        deadline = time.monotonic() + 3
        while monitor.busy and time.monotonic() < deadline:
            QtWidgets.QApplication.instance().processEvents()
            time.sleep(.01)
        assert monitor.loading_cover.isHidden()
    finally:
        release.set()


def test_cooldown_shows_reason_and_estimated_duration_then_clears(monitor):
    row = dict(point(), score=0, action="开多", condition="方向趋势", cooldown={
        "remaining_bars": 279, "remaining_seconds": 251100,
        "eligible_at": point()["time"] + 251100,
    })
    accept(monitor, [row])
    assert "冷却中" in monitor.summary.text()
    assert "0.0%" not in monitor.summary.text()
    assert monitor.progress_bar.isHidden()
    assert "2天21小时45分钟" in monitor.updated.text()
    assert "预计" in monitor.updated.text()
    assert "主仓冷却" in monitor.decision.text()
    accept(monitor, [point()])
    assert "42.5%" in monitor.summary.text()
    assert "冷却" not in monitor.updated.text()
    assert not monitor.progress_bar.isHidden()
