from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_public_gui_entry_uses_configured_backend():
    assert {p.name for p in ROOT.glob('start*.bat')} == {'start_kstep.bat', 'start_local_workbench.bat'}
    entry = (ROOT / 'start_kstep.bat').read_text(encoding='utf-8')
    assert 'scripts\\run_configured_gui.py' in entry


def test_window_title_does_not_duplicate_brand_name():
    import ctypes
    import sys
    from PySide6 import QtWidgets
    from ai_quant_factors.bitget.branding import PRODUCT_NAME, set_app_brand, window_title

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    set_app_brand(app)
    win = QtWidgets.QMainWindow()
    expected = window_title('CTA 回测')
    win.setWindowTitle(expected)
    assert app.applicationDisplayName() == ''
    assert win.windowTitle() == expected
    assert expected.count(PRODUCT_NAME) == 1
    if sys.platform == 'win32':
        hwnd = int(win.winId())
        buf = ctypes.create_unicode_buffer(512)
        ctypes.windll.user32.GetWindowTextW(hwnd, buf, 512)
        assert buf.value == expected
        assert buf.value.count(PRODUCT_NAME) == 1
    win.close()
