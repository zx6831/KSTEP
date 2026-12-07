from copy import deepcopy
from datetime import datetime
import pytest
from ai_quant_factors.bitget.account_analysis_data import recorded_performance,project_daily


def stamp(day):return int(datetime.fromisoformat(day+'T12:00:00+08:00').timestamp()*1000)


def sample():
    history={day:dict(equity=value,equity_raw=str(value),sample_time=day+'T23:59:00+08:00',
                     sample_unrealized=0.,sample_unrealized_raw='0',first_unrealized=0.)
             for day,value in [('2026-12-01',103.24307939),('2026-12-02',3.24307939),
                               ('2026-12-03',3.24307939),('2026-12-04',103.74307939)]}
    history['2026-12-04'].update(sample_unrealized=.5,sample_unrealized_raw='0.5')
    zero=dict(realized=0.,fees=0.,trades=0,turnover=0.,funding_fee=0.,daily_settled_change=0.)
    trades={day:dict(zero) for day in history}
    trades['2026-12-01'].update(realized=3.24307939,trades=1,turnover=10.,daily_settled_change=3.24307939)
    flows=[dict(category='OTHER',id='out',coin='USDT',type='TRANSFER_OUT',amount='100',ts=str(stamp('2026-12-02'))),
           dict(category='OTHER',id='in',coin='USDT',type='TRANSFER_IN',amount='100',ts=str(stamp('2026-12-04')))]
    return history,trades,flows


def calculate(history,trades,flows,flow_status='READY',trade_status='READY'):
    daily,summary,_=recorded_performance(history,cash_flows=flows,cash_flow_status=flow_status,
        coverage_start_ms=0,trade_daily=trades,trade_history_status=trade_status)
    projected,_=project_daily(daily,100,real=True)
    return daily,projected,summary


def test_confirmed_idle_days_have_a_continuous_chart_without_fabricating_returns():
    history,trades,flows=sample();frozen=deepcopy(history)
    daily,curve,summary=calculate(history,trades,flows)
    for day in ['2026-12-02','2026-12-03']:
        assert daily[day]['cumulative_return_percent'] is None
        assert curve[day].get('curve_status')=='flat_carry'
        assert curve[day]['curve_return_percent']==pytest.approx(curve['2026-12-01']['cumulative_return_percent'])
        assert curve[day]['curve_drawdown_percent']==curve['2026-12-01']['drawdown_percent']
        assert curve[day]['curve_source_date']=='2026-12-01'
        assert curve[day]['daily_account_pnl']==0
    assert curve['2026-12-04']['curve_status']=='observed'
    assert curve['2026-12-04']['curve_return_percent']==summary['return_percent']
    assert history==frozen


@pytest.mark.parametrize('case',['unknown_flows','unknown_trades','missing_day','has_trade','has_unrealized','settled_change'])
def test_unknown_or_non_idle_days_remain_gaps(case):
    history,trades,flows=sample();kwargs={}
    if case=='unknown_flows':kwargs['flow_status']='UNKNOWN'
    if case=='unknown_trades':kwargs['trade_status']='UNKNOWN'
    if case=='missing_day':history.pop('2026-12-02');trades.pop('2026-12-02')
    if case=='has_trade':trades['2026-12-02'].update(trades=1,turnover=10.)
    if case=='has_unrealized':history['2026-12-02'].update(sample_unrealized=.1,sample_unrealized_raw='0.1')
    if case=='settled_change':trades['2026-12-02'].update(funding_fee=.01,daily_settled_change=.01)
    _,curve,_=calculate(history,trades,flows,**kwargs)
    target='2026-12-03' if case=='missing_day' else '2026-12-02'
    assert curve[target].get('curve_return_percent') is None
    assert curve[target].get('curve_status')!='flat_carry'
