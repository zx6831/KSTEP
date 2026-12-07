from threading import Event

from PySide6 import QtCore, QtWidgets

from ai_quant_factors.bitget.appearance import colors
from ai_quant_factors.bitget.client_loading import ClientLoadingOverlay
from ai_quant_factors.bitget.loading_skeleton import LoadingSkeleton
from ai_quant_factors.bitget.remote_client import native_wait


def test_skeleton_covers_web_surface_in_both_themes(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    main = QtWidgets.QMainWindow()
    view = QtWidgets.QWidget()
    view.setStyleSheet("background: #ff0000")
    main.setCentralWidget(view)
    overlay = ClientLoadingOverlay(view)
    original = app.property("terminalTheme")
    try:
        main.resize(1100, 740)
        main.show()
        app.processEvents()
        assert overlay.parentWidget() is main and overlay.geometry() == view.geometry()
        assert main.childAt(6, 6) is overlay
        assert overlay._animation.isActive()
        assert overlay.brush(colors()).gradient() is not None
        for theme in ("light", "dark"):
            app.setProperty("terminalTheme", theme)
            overlay.set_stage("正在同步行情与图表", "等待图表")
            app.processEvents()
            image = main.grab().toImage()
            assert image.pixelColor(5, 5).name().upper() == colors(theme)["bg"].upper()
        overlay._animation.stop()
        image = overlay.grab().toImage()
        overlay.set_stage("正在加载工作台", "连接已建立")
        assert overlay.accessibleName() == "正在加载工作台"
        assert overlay.grab().toImage() == image
        overlay.finish()
        app.processEvents()
        assert main.childAt(6, 6) is view
        assert not overlay._animation.isActive()
    finally:
        app.setProperty("terminalTheme", original)
        main.close()


def test_chart_mode_skeleton_differs_from_terminal_skeleton(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    main = QtWidgets.QMainWindow()
    view = QtWidgets.QWidget()
    main.setCentralWidget(view)
    overlay = ClientLoadingOverlay(view, mode="terminal")
    original = app.property("terminalTheme")
    try:
        main.resize(1100, 740)
        main.show()
        app.processEvents()
        overlay._animation.stop()
        for theme in ("light", "dark"):
            app.setProperty("terminalTheme", theme)
            overlay.set_mode("terminal")
            app.processEvents()
            terminal_image = overlay.grab().toImage()
            overlay.set_mode("chart")
            app.processEvents()
            chart_image = overlay.grab().toImage()
            assert chart_image != terminal_image
            assert chart_image.pixelColor(5, 5).name().upper() == colors(theme)["bg"].upper()
    finally:
        app.setProperty("terminalTheme", original)
        main.close()


def test_remote_operation_uses_progress_dialog(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    inspected = Event()
    observed = []

    @native_wait
    def operation():
        return inspected.wait(2)

    def inspect_dialog():
        dialog = app.activeModalWidget()
        if isinstance(dialog, QtWidgets.QProgressDialog):
            observed.append((dialog.minimum(), dialog.maximum(), dialog.findChildren(LoadingSkeleton)))
        inspected.set()

    QtCore.QTimer.singleShot(0, inspect_dialog)
    assert operation()
    assert observed == [(0, 0, [])]
