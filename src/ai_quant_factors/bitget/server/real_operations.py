"""Serialize human REAL writes across API instances and operation types."""
from functools import wraps
import sqlite3
import time
import json
from contextlib import ExitStack,contextmanager
from contextvars import ContextVar
from ..margin_management import ManagementJournal
from ..private import OPENING_WRITE_GUARD

_probe_run=ContextVar('authorized_real_probe_run',default=None)
_probe_can_send=ContextVar('authorized_real_probe_can_send',default=None)


@contextmanager
def probe_authorization(run_id,can_send=None):
    token=_probe_run.set(run_id)
    guard=_probe_can_send.set(can_send)
    transport=OPENING_WRITE_GUARD.set(can_send)
    try:yield
    finally:OPENING_WRITE_GUARD.reset(transport);_probe_can_send.reset(guard);_probe_run.reset(token)


def opening_write_allowed():
    guard=_probe_can_send.get()
    return guard is None or bool(guard())


def serialized_write(method):
    @wraps(method)
    def call(self,identity,*args,**kwargs):
        # OS locks are released on process exit; unresolved durable reservations
        # remain blocking after a crash, including across different journals.
        with ExitStack() as stack:
            deadline=time.monotonic()+5
            while True:
                try:
                    stack.enter_context(ManagementJournal(self.root/'real_financial.json').lock());break
                except RuntimeError:
                    if time.monotonic()>=deadline:raise ValueError('另一笔实盘操作正在处理，请稍后核对') from None
                    time.sleep(.02)
            probe=self.root/'real_minute_probe.sqlite'
            if probe.exists():
                with sqlite3.connect('file:'+probe.as_posix()+'?mode=ro',uri=True) as db:
                    row=db.execute('SELECT document FROM state WHERE id=1').fetchone()
                run=json.loads(row[0]) if row else {}
                owns=run.get('status') in {'running','stopping','recovery_required'} or run.get('active')
                if owns and _probe_run.get()!=run.get('run_id') and method.__name__!='cancel':raise ValueError('实盘测试策略正在使用账户，请先停止测试再手动操作')
            for name in ('manual_orders.sqlite','account_transfers.sqlite','real_management.sqlite'):
                path=self.root/name
                if not path.exists():continue
                with sqlite3.connect('file:'+path.as_posix()+'?mode=ro',uri=True) as db:
                    pending=db.execute("SELECT id FROM tickets WHERE phase IN ('submitting','unknown','confirming','cancel_requested','cancel_unknown')").fetchall()
                if any(name!=self.JOURNAL or row[0]!=identity for row in pending):raise ValueError('上一笔实盘操作结果尚未确认，请先核对原操作')
            from .real_v13_view import discover_hosted_strategies
            for strategy in discover_hosted_strategies(self.root):
                path = self.root / f'real_{strategy}.sqlite'
                if not path.is_file():
                    continue
                with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True) as db:
                    row = db.execute('SELECT document FROM state WHERE id=1').fetchone()
                if row and (json.loads(row[0]).get('pending') or json.loads(row[0]).get('earn_op')):
                    raise ValueError(f'{strategy.upper()} 实盘委托或理财资金操作未核对，请先处理原订单/赎回记录')
            return method(self,identity,*args,**kwargs)
    return call
