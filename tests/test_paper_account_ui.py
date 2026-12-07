from types import SimpleNamespace

from PySide6 import QtWidgets

from test_paper_account_client import session  # noqa: F401
from ai_quant_factors.bitget.account_ui import PaperSettingsWidget
from ai_quant_factors.bitget.cta_ui import BitgetCtaManager
from ai_quant_factors.bitget.remote_client import RemoteAccount, RemoteCta


def test_cta_account_selector_replaces_owned_strategy_rows(session):  # noqa: F811
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    cta = RemoteCta(session)
    main = SimpleNamespace(get_engine=lambda _: cta, get_contract=lambda _: SimpleNamespace(gateway_name='PAPER'),
                           get_gateway=lambda _: None)
    widget = BitgetCtaManager(main, session.events)
    try:
        widget.refresh_route()
        app.processEvents()
        assert widget.paper_account_combo is None
        assert widget._find_item('SIM') is not None
        session.select_paper_account('SIM_2')
        app.processEvents()
        assert session.snapshot['account_id'] == 'SIM_2'
        assert widget._find_item('SIM') is None
        assert widget._find_item('SIM_2') is not None
        assert set(widget.strategy_data) == {'SIM_2'}
    finally:
        widget.close()
        app.processEvents()


def test_settings_opened_for_previous_account_cannot_write_new_owner(session):  # noqa: F811
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    def query(action):
        cash = session.snapshot['account']['equity']
        return dict(risk=dict(cash=cash), summary=dict(equity=cash), ledger=dict(fee_rate=.001, matching_settings={}))
    session.query = query
    service = RemoteAccount(session)
    calls = []
    service.request = calls.append
    widget = PaperSettingsWidget(SimpleNamespace(paper_account_service=service), session.events)
    try:
        assert widget.balance.value() == 123
        session.select_paper_account('SIM_2')
        widget.submit(False)
        assert not calls
        assert '已切换' in widget.status.text()
        assert widget.balance.value() == 100
        widget.submit(False)
        assert calls[0]['balance'] == 100
    finally:
        widget.close()
        app.processEvents()
