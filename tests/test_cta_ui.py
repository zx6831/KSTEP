from types import SimpleNamespace

from ai_quant_factors.bitget.cta_ui import (
    PARAMETER_HELP,
    STRATEGY_TEMPLATE_HELP,
    current_route_text,
    parameter_help,
    strategy_removal_block_reason,
    strategy_state,
    strategy_template_help,
)


def test_strategy_state_explains_all_vnpy_lifecycle_states():
    stopped = strategy_state({"inited": False, "trading": False})
    ready = strategy_state({"inited": True, "trading": False})
    running = strategy_state({"inited": True, "trading": True})

    assert stopped.text == "未初始化"
    assert "先初始化" in stopped.detail
    assert ready.text == "已就绪，未启动"
    assert "不会发出新委托" in ready.detail
    assert running.text == "托管运行中"
    assert "允许发出委托" in running.detail


def test_strategy_state_does_not_report_blocked_strategy_as_order_capable():
    state = strategy_state({
        "inited": True,
        "trading": True,
        "restart_blocked": True,
        "adapter_status": "恢复仓位不一致，交易闭锁",
    })

    assert state.text == "托管中，下单闭锁"
    assert "禁止发出新委托" in state.detail

    live_permission = strategy_state({
        "inited": True,
        "trading": True,
        "execution_blocked": True,
        "adapter_status": "Bitget实盘路由已启用，但策略allow_live=false，委托被阻止",
    })
    assert live_permission.text == "托管中，下单闭锁"


def test_strategy_removal_requires_stopped_and_flat():
    assert strategy_removal_block_reason({"variables": {"trading": True, "pos": 0}})
    assert strategy_removal_block_reason({"variables": {"trading": False, "pos": 0.01}})
    assert strategy_removal_block_reason({"variables": {"trading": False, "pos": "?"}})
    assert strategy_removal_block_reason({"variables": {"trading": False, "pos": 0}}) is None


def test_global_route_badge_uses_live_gateway_when_no_strategy_is_selected():
    engine = SimpleNamespace(
        get_gateway=lambda name: SimpleNamespace(live_trading_enabled=True),
    )
    assert current_route_text(engine) == "BITGET 实盘"


def test_parameter_catalog_covers_every_current_strategy_field():
    current_fields = {
        "strategy_name", "vt_symbol", "atr_length", "atr_ma_length",
        "rsi_length", "rsi_entry", "trailing_percent", "fixed_size",
        "fast_window", "slow_window", "boll_window", "boll_dev",
        "cci_window", "cci_level", "atr_window", "sl_multiplier",
        "one_side_cost", "warmup_days", "order_slippage_bps",
        "quantity_step", "max_equity_fraction", "allow_live", "k1", "k2",
        "kk_length", "kk_dev", "rsi_window", "rsi_level", "rsi_signal",
        "hold_seconds", "flat_seconds", "order_timeout_seconds",
        "cancel_ack_timeout_seconds", "crossing_bps", "max_round_trips",
        "stop_buffer_pct", "max_risk_pct", "entry_slippage_pct",
        "window_5m", "warmup_5m", "center_max_distance_5m",
        "resonance_minutes", "execution_scope", "source_market",
        "entry_window", "exit_window", "test_trigger",
    }
    assert current_fields <= PARAMETER_HELP.keys()
    for name in current_fields:
        title, description = parameter_help(name, 1)
        assert title
        assert len(description) >= 12


def test_template_catalog_explains_every_current_strategy_class():
    current_classes = {
        "AtrRsiStrategy", "BitgetSmaStrategy", "BollChannelStrategy",
        "BtcMtfNoEma60mReplayStrategy", "BtcUsdtV8CalmarStrategy",
        "DoubleMaStrategy", "DualThrustStrategy", "KingKeltnerStrategy",
        "MultiSignalStrategy", "MultiTimeframeStrategy",
        "PaperHeartbeatStrategy", "TestStrategy", "TianGongWord1BtcStrategy",
        "TianGongWord1Tpe160FrozenStrategy", "TurtleSignalStrategy",
    }
    assert current_classes <= STRATEGY_TEMPLATE_HELP.keys()
    for class_name in current_classes:
        title, description = strategy_template_help(class_name)
        assert title != class_name
        assert len(description) >= 12


def test_cta_redesigned_workbench_components_and_state_visuals(monkeypatch):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets
    from vnpy.event import Event, EventEngine
    from ai_quant_factors.bitget.cta_ui import BitgetCtaManager, StrategyTemplateDialog
    from ai_quant_factors.bitget.terminal_design import apply_terminal_theme

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    controller = apply_terminal_theme(app, "light")
    cta = SimpleNamespace(
        init_engine=lambda: None,
        get_all_strategy_class_names=lambda: ["BtcUsdtV13StrictStrategy", "DoubleMaStrategy"],
        init_all_strategies=lambda: None,
        start_all_strategies=lambda: None,
        stop_all_strategies=lambda: None,
    )
    engine = SimpleNamespace(
        get_engine=lambda name: cta,
        get_contract=lambda symbol: SimpleNamespace(gateway_name="PAPER"),
        get_gateway=lambda name: None,
    )
    manager = BitgetCtaManager(engine, EventEngine())
    try:
        manager.process_strategy_event(Event("eCtaStrategy", {
            "strategy_name": "v13_live",
            "vt_symbol": "BITGET_USDT-FUTURES_BTCUSDT.GLOBAL",
            "class_name": "BtcUsdtV13StrictStrategy",
            "parameters": {"warmup_days": 90, "allow_live": False},
            "variables": {"inited": True, "trading": True, "pos": -0.0006, "history_ready": True},
        }))
        manager.process_strategy_event(Event("eCtaStrategy", {
            "strategy_name": "v8_blocked",
            "vt_symbol": "BITGET_USDT-FUTURES_BTCUSDT.GLOBAL",
            "class_name": "DoubleMaStrategy",
            "parameters": {"fast_window": 5, "slow_window": 20},
            "variables": {
                "inited": True, "trading": True, "pos": 0.0,
                "execution_blocked": True, "adapter_status": "策略allow_live=false，委托被阻止",
            },
        }))
        app.processEvents()

        # Healthy running strategy hides alert banner and populates Chinese param/var views
        assert manager.alert_banner.isHidden()
        param_view = manager.parameter_monitors["v13_live"]
        assert param_view.table.rowCount() == 2
        assert param_view.table.item(0, 0).text() == "预热历史天数"
        assert param_view.table.item(0, 1).text() == "warmup_days"

        var_view = manager.variable_monitors["v13_live"]
        assert var_view.table.rowCount() >= 4

        # Switching to blocked strategy activates crimson alert banner with diagnostic text
        manager.strategy_tree.setCurrentItem(manager._find_item("v8_blocked"))
        app.processEvents()
        assert not manager.alert_banner.isHidden()
        assert manager.alert_banner.property("ctaAlertTone") == "blocked"
        assert "allow_live=false" in manager.alert_banner.detail_label.text()

        # Sidebar status filter hides non-matching strategies without deleting items
        manager._set_sidebar_filter("idle")
        assert manager._find_item("v13_live").isHidden()
        manager._set_sidebar_filter("all")
        assert not manager._find_item("v13_live").isHidden()

        # Theme switch works cleanly without errors
        controller.apply("dark", persist=False)
        controller.apply("light", persist=False)
        app.processEvents()

        # Template dialog keeps visual list and class_combo synchronized
        dialog = StrategyTemplateDialog(["BtcUsdtV13StrictStrategy", "DoubleMaStrategy"], manager)
        dialog.class_combo.setCurrentIndex(1)
        assert dialog.selected_class_name() == "DoubleMaStrategy"
        assert dialog.template_list.currentRow() == 1
        dialog.template_list.setCurrentRow(0)
        assert dialog.selected_class_name() == "BtcUsdtV13StrictStrategy"
        dialog.close()
    finally:
        manager.close()
        manager.deleteLater()
        app.processEvents()


def test_cta_workbench_init_spawns_no_stray_top_level_windows():
    from PySide6 import QtCore, QtWidgets
    from vnpy.event import Event, EventEngine
    from vnpy_ctastrategy.base import EVENT_CTA_STRATEGY
    from ai_quant_factors.bitget.cta_ui import BitgetCtaManager

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    popups: list[tuple[str, str]] = []

    class _ShowSpy(QtCore.QObject):
        def eventFilter(self, obj, event):
            if (
                event.type() == QtCore.QEvent.Type.Show
                and isinstance(obj, QtWidgets.QWidget)
                and obj.isWindow()
            ):
                popups.append((type(obj).__name__, obj.objectName()))
            return False

    spy = _ShowSpy()
    app.installEventFilter(spy)
    try:
        for real_mode in (False, True):
            ee = EventEngine()

            class _FakeCta:
                builtin_only = real_mode

                def __init__(self):
                    if real_mode:
                        self.session = SimpleNamespace(snapshot={})

                def init_engine(self): pass
                def get_all_strategy_class_names(self): return ["DemoStrategy"]
                def init_all_strategies(self): pass
                def start_all_strategies(self): pass
                def stop_all_strategies(self): pass
                def export_records(self): pass
                def get_log_history(self): return []
                def load_log_history(self, before=None): return {"logs": []}
                def get_trade_history(self, *args, **kwargs): return []

            cta = _FakeCta()
            main = SimpleNamespace(
                get_engine=lambda name: cta,
                get_gateway=lambda name: SimpleNamespace(live_trading_enabled=real_mode),
                get_contract=lambda s: None,
                get_all_trades=lambda: [],
                get_all_ticks=lambda: [],
            )
            manager = BitgetCtaManager(main, ee)
            manager.process_strategy_event(Event(EVENT_CTA_STRATEGY, {
                "strategy_name": "s1",
                "class_name": "DemoStrategy",
                "vt_symbol": "BITGET_USDT-FUTURES_BTCUSDT.GLOBAL",
                "parameters": {"fast_window": 10},
                "variables": {"inited": True, "trading": True, "pos": 0.01},
            }))
            app.processEvents()
            manager.close()
            manager.deleteLater()
            app.processEvents()
    finally:
        app.removeEventFilter(spy)

    assert popups == []
