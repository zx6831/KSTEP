"""Official UTA response semantics; fake clients only."""
import time
from types import SimpleNamespace
import pytest
from ai_quant_factors.bitget.server import real_account as module


def test_explicit_empty_assets_means_zero_usdt_not_unknown():
    from ai_quant_factors.bitget.server.real_account import account_view
    result=account_view(dict(accountEquity='0',effEquity='0',assets=[]))
    assert result['available']==0 and result['cash']==0
    assert result['available_source']=='omitted_zero_balance'
    assert account_view(dict(accountEquity='7'))['available'] is None
    assert account_view(dict(accountEquity='7',assets=[dict(coin='USDT',balance='7')]))['available'] is None
    result=account_view(dict(accountEquity='700',assets=[dict(coin='BTC',balance='.01',available='.01')]))
    assert result['available']==0 and result['equity']==700


def test_official_position_fields_and_category_are_preserved():
    from ai_quant_factors.bitget.server.real_account import position_views
    rows=position_views([dict(category='USDT-FUTURES',symbol='BTCUSDT',posSide='long',marginMode='isolated',
        total='.002',available='.001',avgPrice='65000',positionBalance='13',mmr='.005',leverage='10',unrealisedPnl='2',
        curRealisedPnl='1.25',totalFunding='-0.025',openFeeTotal='-0.1',closeFeeTotal='0',profitRate='0.01448',marginCoin='USDT',
        createdTime='1750141421721')])
    assert [rows[0][field] for field in ('pnl', 'realized_gross', 'realized_pnl', 'funding_fee', 'open_fee', 'close_fee', 'fee_total', 'margin_coin')] == [
        2, 1.25, 1.125, -.025, -.1, 0, -.1, 'USDT']
    assert len(rows)==1
    p=rows[0]
    assert p['entry']==65000 and p['margin']==13 and p['mmr']==.005
    assert p['qty']==.002 and p['available']==.001 and p['category']=='USDT-FUTURES'
    assert p['profit_rate']==.01448 and p['profit_rate_percent']==1.448 and p['profit_rate_source']=='profitRate'
    assert p['created_ms'] == 1750141421721
    with pytest.raises(ValueError):position_views([dict(symbol='BTCUSDT',total='NaN')])


def test_usd_and_usdt_equity_are_distinct_not_rounding_hacks():
    a=module.account_view(dict(accountEquity='4.99',usdtEquity='5',assets=[dict(coin='USDT',available='5')]))
    assert a['equity']==4.99 and a['currency']=='USD'
    assert a['display_equity']==5 and a['display_currency']=='USDT' and a['available']==5


def test_order_time_is_creation_time_not_cancel_update_or_backfill_time():
    o=module.order_views([dict(orderId='fake',symbol='BTCUSDT',orderStatus='cancelled',createdTime='1000',updatedTime='2000')])[0]
    assert o['time']=='1970-01-01T00:00:01+00:00' and o['updated_time']=='1970-01-01T00:00:02+00:00'
    o=module.order_views([dict(orderId='fake',symbol='BTCUSDT',orderStatus='cancelled',updatedTime='2000')])[0]
    assert o['time'] is None


def test_funding_is_separate_readonly_route():
    from ai_quant_factors.bitget.private import BitgetPrivateClient
    client=object.__new__(BitgetPrivateClient);seen=[]
    client.request=lambda *a,**k:seen.append((a,k)) or []
    assert client.get_funding_assets()==[]
    assert seen==[(('GET','/api/v3/account/funding-assets'),{})]
    assert '/api/v3/account/funding-assets' in module.READ_PATHS


def test_financial_record_query_is_get_only_and_uses_uta_pagination_fields():
    from ai_quant_factors.bitget.private import BitgetPrivateClient
    client=object.__new__(BitgetPrivateClient);seen=[]
    client.request=lambda *a,**k:seen.append((a,k)) or {"list":[],"cursor":"next"}
    assert client.get_financial_records('USDT-FUTURES',100,200,'previous')=={"list":[],"cursor":"next"}
    assert seen==[(('GET','/api/v3/account/financial-records'),
                   {"params":{"category":"USDT-FUTURES","startTime":"100","endTime":"200",
                              "limit":"100","cursor":"previous"}})]
    assert '/api/v3/account/financial-records' in module.READ_PATHS


def test_funding_query_cannot_enable_writes_or_redirects():
    calls=[]
    class Transport:
        def request(self,*a,**kw):calls.append((a,kw));return SimpleNamespace(status_code=200)
        def close(self):pass
    session=module.ReadOnlySession(Transport(),[])
    session.request('GET','https://api.bitget.com/api/v3/account/funding-assets')
    session.request('GET','https://api.bitget.com/api/v3/account/financial-records?category=USDT-FUTURES')
    assert calls[-1][1]['allow_redirects'] is False
    with pytest.raises(RuntimeError):session.request('POST','https://api.bitget.com/api/v3/account/transfer')
    with pytest.raises(RuntimeError):session.request('GET','https://evil.example/api/v3/account/funding-assets')
    assert len(calls)==2


def test_reader_queries_all_categories_and_keeps_funding_out_of_margin(tmp_path,monkeypatch):
    categories=[]
    class Client:
        key='fake-only'
        def __init__(self,*a):pass
        def get_account_assets(self):return dict(accountEquity='0',assets=[])
        def get_account_settings(self):return dict(accountMode='unified',assetMode='multi_assets',holdMode='hedge_mode')
        def get_account_info(self):return dict(parentId='123',permType='read-and-write',permissions=['uta_trade','uta_mgt'])
        def get_funding_assets(self):return [dict(coin='USDT',available='20',balance='20',frozen='0')]
        def get_positions(self,category):categories.append(category);return dict(list=None)
        def get_unfilled_orders(self,category):return dict(list=[])
        def get_fills(self,category):
            return dict(list=[
                dict(execId="open", symbol="BTCUSDT", tradeSide="open", side="sell",
                     execPrice="62000", execQty=".001", execPnl="999", createdTime="1750141421721",
                     feeDetail=[dict(feeCoin="USDT", fee=".0372")]),
                dict(execId="close", symbol="BTCUSDT", tradeSide="close_short", side="buy",
                     execPrice="61000", execQty=".001", execPnl="1", createdTime="1750141421722",
                     feeDetail=[dict(feeCoin="BGB", fee=".01")])])
        def close(self):pass
    monkeypatch.setattr(module,'ReadOnlyClient',Client)
    monkeypatch.setattr(module.RealAccountReader,'_credentials',lambda *a:('fake','fake','fake'))
    reader=module.RealAccountReader(tmp_path,tmp_path)
    try:
        reader.connect('secret_manager');end=time.monotonic()+3
        while time.monotonic()<end and reader.snapshot()['status']!='READY':time.sleep(.01)
        s=reader.snapshot()
        assert s['status']=='READY' and s['account']['available']==0
        assert s['funding_account']['usdt_available']==20
        assert s['account_identity']['is_subaccount'] is True
        assert s["fills"][0]["realized"] is None
        assert s["fills"][0]["opening"] is True
        assert s["fills"][0]["fee_details"] == [{"coin": "USDT", "amount": .0372}]
        assert s["fills"][1]["realized"] == 1
        assert set(categories)=={'USDT-FUTURES','USDC-FUTURES','COIN-FUTURES'}
        assert set(s['positions_by_category'])==set(categories)
    finally:reader.close()



def test_history_query_is_get_only_and_paginates_deduplicated_rows():
    from ai_quant_factors.bitget.private import BitgetPrivateClient
    client=object.__new__(BitgetPrivateClient);seen=[]
    client.request=lambda *a,**k:seen.append((a,k)) or {"list":[]}
    client.get_position_history("USDT-FUTURES",100,200,"next")
    assert seen[0][0]==("GET","/api/v3/position/history-position")
    assert seen[0][1]["params"]["cursor"]=="next"
    class Pages:
        def get_position_history(self,category,start,end,cursor):
            if category!="USDT-FUTURES":return {"list":[]}
            row=dict(positionId="p",marginCoin="USDT",updatedTime="150",netProfit="1.2")
            return {"list":[row],"cursor":"next" if cursor is None else None}
    rows=module.position_history_rows(Pages(),100,200)
    assert len(rows)==1 and rows[0]["netProfit"]=="1.2"
    assert "/api/v3/position/history-position" in module.READ_PATHS


def test_fill_history_queries_complete_ninety_day_window_with_cursor_pages():
    class Pages:
        def __init__(self):
            self.calls = []

        def get_fills(self, category, start, end, cursor):
            assert category == "USDT-FUTURES"
            assert start < end and end - start <= 30 * 86400000
            self.calls.append((start, end, cursor))
            if cursor is None:
                return {"list": [dict(execId=f"{start}-a", createdTime=str(start + 10))], "cursor": "next"}
            return {"list": [dict(execId=f"{start}-b", createdTime=str(start + 20))], "cursor": None}

    client = Pages()
    rows = module.fill_history_rows(client, 100, 100 + 90 * 86400000)
    assert len(rows) == 6
    assert len(client.calls) == 6
    assert [call[2] for call in client.calls] == [None, "next"] * 3
    assert [client.calls[index][0] for index in (0, 2, 4)] == [100, 100 + 30 * 86400000, 100 + 60 * 86400000]


def test_daily_trade_metrics_use_fill_pnl_fee_sign_and_funding_records():
    from datetime import datetime

    from ai_quant_factors.bitget.server.real_account import daily_trade_metrics

    def ms(value):
        return int(datetime.fromisoformat(value).timestamp() * 1000)

    fills = [
        dict(execId="open", category="USDT-FUTURES", createdTime=str(ms("2026-11-20T10:00:00+08:00")),
             tradeSide="open", execPnl="999", execValue="100", feeDetail=[dict(feeCoin="USDT", fee="0.01")]),
        dict(execId="close", category="USDT-FUTURES", createdTime=str(ms("2026-11-20T23:59:00+08:00")),
             tradeSide="close_short", execPnl="2.5", execValue="90", feeDetail=[dict(feeCoin="USDT", fee="0.03")]),
        dict(execId="rebate", category="USDT-FUTURES", createdTime=str(ms("2026-11-20T23:59:30+08:00")),
             tradeSide="close_long", execPnl="-1", execValue="12", feeDetail=[dict(feeCoin="USDT", fee="-0.005")]),
    ]
    flows = [
        dict(id="fund-out", category="USDT-FUTURES", coin="USDT", type="CONTRACT_MAIN_SETTLE_FEE_USER_OUT",
             amount="0.02", ts=str(ms("2026-11-20T23:58:00+08:00"))),
        dict(id="fund-in", category="USDT-FUTURES", coin="USDT", type="MARGIN_SETTLE_FEE_USER_IN",
             amount="0.005", ts=str(ms("2026-11-20T23:58:30+08:00"))),
    ]
    days = daily_trade_metrics(fills, flows, coverage_start_ms=ms("2026-11-19T00:00:00+08:00"),
                               end_ms=ms("2026-11-21T12:00:00+08:00"), fills_complete=True,
                               funding_complete=True)
    day = days["2026-11-20"]
    assert day == dict(realized=1.5, fees=.035, trades=3,
                       turnover=202., funding_fee=-.015,
                       daily_settled_change=1.45)
    assert days["2026-11-21"]["trades"] == 0
    assert days["2026-11-21"]["daily_settled_change"] == 0


def test_daily_trade_metrics_leave_non_usdt_fees_unknown():
    from datetime import datetime
    from ai_quant_factors.bitget.server.real_account import daily_trade_metrics

    start = int(datetime.fromisoformat("2026-11-20T00:00:00+08:00").timestamp() * 1000)
    days = daily_trade_metrics([dict(execId="x", category="USDT-FUTURES", createdTime=str(start), tradeSide="open",
                                     execValue="10", feeDetail=[dict(feeCoin="BGB", fee="0.01")])], [],
                               coverage_start_ms=start, end_ms=start + 86400000,
                               fills_complete=True, funding_complete=True)
    assert days["2026-11-20"]["fees"] is None
    assert days["2026-11-20"]["daily_settled_change"] is None


def test_exact_ninety_day_windows_never_issue_equal_start_and_end():
    class Empty:
        def __init__(self): self.calls=[]
        def get_financial_records(self,category,start,end,cursor):
            assert start<end and end-start<=30*86400000
            self.calls.append((category,start,end));return {"list":[]}
        get_position_history=get_financial_records
    for fn,categories in ((module.financial_record_rows,6),(module.position_history_rows,3)):
        client=Empty()
        assert fn(client,1000,1000+90*86400000)==[]
        assert len(client.calls)==3*categories
        assert max(end for _,_,end in client.calls)==1000+90*86400000


def test_remote_and_native_position_adapters_share_fields_and_preserve_action_ids():
    from types import SimpleNamespace
    from ai_quant_factors.bitget.gateway import BitgetGateway
    from ai_quant_factors.bitget.margin_ui import position_cells
    from ai_quant_factors.bitget.position_data import native_position_view
    from ai_quant_factors.bitget.server.real_account import position_views

    raw = dict(symbol="ETHUSDT", category="USDT-FUTURES", marginMode="crossed", posSide="net",
               total="1", avgPrice="2000", markPrice="2012", marginCoin="USDT")
    for pnl in ({}, {"unrealizedPnl": "12"}):
        row = dict(raw, **pnl)
        remote, = position_views([row])
        position = BitgetGateway._position_from_row(SimpleNamespace(gateway_name="BITGET",server="REAL"), row)
        local = native_position_view(position)
        assert {k:v for k,v in remote.items() if k not in {"id", "owner"}} == {
            k:v for k,v in local.items() if k != "id"}
        assert local["id"] == position.vt_positionid and local["id"] != remote["id"]
        assert local["side"] == "long"
        assert local["mark_price"] == 2012
        assert local["pnl"] == (12 if pnl else None)
        assert position_cells(position)[6] == ("12.00" if pnl else "—")


def test_current_real_position_rows_distinguish_empty_null_and_expiry():
    from ai_quant_factors.bitget.position_data import real_position_rows, real_position_valid_until

    real = dict(account_id="REAL_fixture",status="READY",received_at=100,positions=[])
    snapshot = dict(server_id="server",generated_at=101,real_account=real)
    assert real_position_valid_until(real) == 115
    assert real_position_rows(snapshot, 101) == []
    assert real_position_rows(snapshot, 100) is None
    assert real_position_rows(dict(snapshot, generated_at=160), 160) is None
    assert real_position_rows(dict(snapshot, real_account=dict(real,positions_valid_until=None)), 101) is None
    assert real_position_rows(dict(snapshot, real_account=dict(real,positions=None)), 101) is None
    assert real_position_rows(dict(snapshot, real_account=dict(real,received_at=102)), 101) is None
