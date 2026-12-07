"""Bound remote research before it can compete with the hosted event loop."""
from datetime import datetime,timedelta,timezone
import csv
import io
import sys

MAX_BARS=20000


def validate_research_job(spec):
    if not isinstance(spec,dict):raise ValueError('研究任务参数必须是对象')
    kind=spec.get('kind')
    if kind=='optimization' and int(spec.get('max_workers') or 1)!=1:
        raise ValueError('托管服务器优化仅允许1个研究worker；大规模优化请使用本机研究')
    if kind=='data.import':
        rows=csv.reader(io.StringIO(str(spec.get('csv',''))))
        next(rows,None)
        if any(index>=MAX_BARS for index,_ in enumerate(rows)):
            raise ValueError('托管服务器单次导入最多20000根K线，请分批导入')
    if kind not in {'backtest','optimization','data.query','data.download'}:return
    now=datetime.now(timezone.utc)
    def date(value):
        parsed=datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone(timedelta(hours=8)))
    start=date(spec.get('start',now-timedelta(days=2)))
    end=date(spec.get('end',now))
    step=3600 if spec.get('interval')=='1h' else 60
    if (end-start).total_seconds()>MAX_BARS*step:
        raise ValueError('托管服务器单次研究最多20000根K线；请缩小区间或使用本机研究/分批同步，数据不会被截断')


def apply_worker_limits():
    if sys.platform!='linux':return
    import resource
    # Enforced in the fresh worker before numpy/DB imports; inherited by pools.
    limit=1536*1024*1024
    _,hard=resource.getrlimit(resource.RLIMIT_AS)
    if hard!=resource.RLIM_INFINITY:limit=min(limit,hard)
    resource.setrlimit(resource.RLIMIT_AS,(limit,limit))
