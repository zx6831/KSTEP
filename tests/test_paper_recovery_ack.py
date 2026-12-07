from copy import deepcopy
from types import SimpleNamespace

import pytest

from ai_quant_factors.bitget.server.runtime import PaperRuntime
from ai_quant_factors.bitget.server.store import ProtocolError


def runtime(owner='MANUAL'):
    r=PaperRuntime.__new__(PaperRuntime)
    r.recovery_blocked=True;r.errors={};r._fresh=lambda:True
    r.cta=SimpleNamespace(strategies={})
    r.main=SimpleNamespace(get_all_active_orders=lambda:[])
    r.accounts=SimpleNamespace(pending_fills=set(),accounting_error='')
    r.margin=SimpleNamespace(book=SimpleNamespace(state=dict(positions={'p':dict(owner=owner,qty=.001)},orders={})))
    return r


def test_ack_keeps_verified_manual_position_and_does_not_start_strategies():
    r=runtime();before=deepcopy(r.margin.book.state)
    assert '保留' in r._recovery_ack(dict(confirmed=True))
    assert not r.recovery_blocked and r.margin.book.state==before and not r.cta.strategies


@pytest.mark.parametrize('change',[
    lambda r:setattr(r,'errors',{'ledger':'broken'}),
    lambda r:setattr(r,'_fresh',lambda:False),
    lambda r:r.accounts.pending_fills.add('pending'),
    lambda r:r.margin.book.state['orders'].update(o=dict(active=True)),
    lambda r:r.cta.strategies.update(s=SimpleNamespace(trading=False,pos=1,inited=False)),
    lambda r:r.cta.strategies.update(s=SimpleNamespace(trading=True,pos=0,inited=True)),
])
def test_ack_keeps_block_when_reconciliation_is_not_safe(change):
    r=runtime();change(r)
    with pytest.raises(ProtocolError):r._recovery_ack(dict(confirmed=True))
    assert r.recovery_blocked


def test_ack_never_adopts_unknown_or_strategy_owned_position():
    for owner in ('','UNKNOWN','CtaStrategy_example'):
        r=runtime(owner)
        with pytest.raises(ProtocolError):r._recovery_ack(dict(confirmed=True))
        assert r.recovery_blocked
    with pytest.raises(ProtocolError):runtime()._recovery_ack({})


def test_nonflat_restart_ack_preserves_book_and_command_is_idempotent(tmp_path):
    from test_paper_server import RunningServer,eventually
    host=RunningServer(tmp_path)
    try:
        eventually(lambda:host.snapshot()['market_fresh'])
        snapshot=host.snapshot()
        request=host.request('strategy.create','unused')
        request.update(action='manual.order',strategy_id=None,view='PAPER',expected_version=snapshot['position_version'],
            ticket=dict(mode='crossed',type='market',operation='open',quantity='.001',side='long'))
        assert host.send(request)['state']=='succeeded'
        before=eventually(lambda:host.snapshot() if host.snapshot()['positions'] else None)
        assert before['positions'][0]['owner']=='MANUAL'
    finally:host.stop()
    host=RunningServer(tmp_path)
    try:
        eventually(lambda:host.snapshot()['market_fresh'])
        snapshot=host.snapshot();assert snapshot['recovery_blocked']
        request=host.request('strategy.create','unused')
        request.update(action='recovery.ack',strategy_id=None,view='PAPER',confirmed=True,expected_version=snapshot['position_version'])
        first=host.send(request);assert first['state']=='succeeded',first
        assert host.send(request)==first
        after=eventually(lambda:host.snapshot() if not host.snapshot()['recovery_blocked'] else None)
        for key in ('id','qty','entry','owner','leverage','margin'):
            assert after['positions'][0][key]==before['positions'][0][key]
        assert len(after['fills'])==len(before['fills'])
        assert after['runtime_state']=='READY' and not after['strategies']
    finally:host.stop()
