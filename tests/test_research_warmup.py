"""Research must initialize from pre-start bars without scoring/trading them."""
from datetime import datetime, timedelta, timezone
import pytest

from vnpy_ctastrategy.template import CtaTemplate

from ai_quant_factors.bitget.local_research_worker import backtest


class WarmupDependentStrategy(CtaTemplate):
    warmup_days = 1
    parameters = ['warmup_days']

    def on_init(self):
        self.initialized_bars = 0
        self.load_bar(self.warmup_days)

    def on_start(self):
        self.ready = self.initialized_bars == 1440

    def on_bar(self, bar):
        if not self.trading:
            self.initialized_bars += 1
        elif self.ready and not self.pos:
            self.buy(bar.close_price + 1, 1)


def test_local_backtest_uses_prestart_history_for_initialization_only(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    start = datetime(2026, 11, 9, tzinfo=timezone(timedelta(hours=8)))
    bars = [dict(time=(start + timedelta(minutes=i)).timestamp(), open=100,
                 high=101, low=99, close=100, volume=1, turnover=100)
            for i in range(-1440, 10)]
    spec = dict(vt_symbol='BTCUSDT.GLOBAL', interval='1m', start=start.isoformat(),
                end=(start + timedelta(minutes=10)).isoformat(), rate=0,
                slippage=0, size=1, pricetick=.1, capital=10000, parameters={})
    result = backtest(spec, bars, WarmupDependentStrategy, lambda text: None)
    assert result['trades'], 'Initialization history was lost: strategy cannot trade'
    assert result['history_count'] == 10
    assert all(datetime.fromisoformat(t['time']) >= start for t in result['trades'])
    assert all(b['time'] >= start.timestamp() for b in result['bars'])
    assert result['initialization'][0]['end_ms']==int(start.timestamp()*1000)


def test_incomplete_warmup_is_explicit_failure_not_zero_trade_success(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    spec=dict(vt_symbol='BTCUSDT.GLOBAL',interval='1m',start='2026-11-09T00:00:00',
              end='2026-11-10T00:00:00',rate=0,slippage=0,size=1,pricetick=.1,capital=10000,parameters={})
    with pytest.raises(ValueError,match='预热历史不完整'):
        backtest(spec,[],WarmupDependentStrategy,lambda text:None)


def test_optimizer_plans_maximum_warmup_before_freezing():
    from ai_quant_factors.bitget.local_research_worker import initialization_plan
    spec=dict(vt_symbol='BTCUSDT.GLOBAL',interval='1m',start='2026-11-09T00:00:00',
              end='2026-11-10T00:00:00',rate=0,slippage=0,size=1,pricetick=.1,capital=10000,
              parameters=dict(warmup_days=1),optimization=dict(parameters=dict(warmup_days=[1,2])))
    assert initialization_plan(spec,WarmupDependentStrategy)==[dict(days=2,interval='1m')]
