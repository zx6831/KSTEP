from PySide6 import QtWidgets
from ai_quant_factors.bitget.appearance import colors
from ai_quant_factors.bitget.terminal_design import apply_terminal_theme


def test_dynamic_secondary_status_styles_follow_current_theme():
    app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    controller=apply_terminal_theme(app,'light')
    label=QtWidgets.QLabel('账户同步正常');label.show();app.processEvents()
    label.setStyleSheet('color:#62C4AD;background:#343D48;')
    app.processEvents()
    assert colors('light')['up'].lower() in label.styleSheet().lower()
    assert '#343d48' not in label.styleSheet().lower()
    controller.apply('dark',persist=False)
    assert colors('dark')['up'].lower() in label.styleSheet().lower()
    label.setStyleSheet('color:#EB8794;')
    app.processEvents()
    assert colors('dark')['down'].lower() in label.styleSheet().lower()
    controller.apply('light',persist=False);label.close()


def test_existing_plot_axes_and_background_change_without_recreating_plot():
    import pyqtgraph as pg
    app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    controller=apply_terminal_theme(app,'light')
    chart=pg.GraphicsLayoutWidget();plot=chart.addPlot();curve=plot.plot([1,2,3]);chart.show()
    controller.apply('dark',persist=False);app.processEvents()
    assert chart.backgroundBrush().color().name()==colors('dark')['bg'].lower()
    assert plot.getAxis('left').textPen().color().name()==colors('dark')['secondary'].lower()
    assert curve in plot.listDataItems()
    controller.apply('light',persist=False);app.processEvents()
    assert chart.backgroundBrush().color().name()==colors('light')['bg'].lower()
    assert curve in plot.listDataItems()
    chart.close()
