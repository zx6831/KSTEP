"""Read-only CTA projection of the independently hosted V13 instance."""

import json
import math
import re
import sqlite3
import subprocess
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path

from ..gateway import native_symbol
from ..margin import optional_number
from ..strategy_catalog import normalized_strategy_symbol
from .real_v13_control import read as read_control

BEIJING = timezone(timedelta(hours=8))
_DYNAMIC_STRATEGY_RE = re.compile(r'^[a-z0-9_]+$')
_IGNORED_SQLITE_NAMES = {'minute_probe', 'management', 'financial'}


def discover_hosted_strategies(root):
    root_path = Path(root)
    found = []
    for default_name in ('v13', 'v14'):
        if (root_path / f'real_{default_name}.sqlite').is_file():
            found.append(default_name)
    extras = []
    for path in sorted(root_path.glob('real_*.sqlite')):
        stem = path.stem.removeprefix('real_')
        if stem in {'v13', 'v14'} or stem in _IGNORED_SQLITE_NAMES or stem.endswith(('_shadow', '_worker', '_monitor')):
            continue
        if _DYNAMIC_STRATEGY_RE.fullmatch(stem):
            extras.append(stem)
    return found + extras


def _safe_symbol(raw):
    return normalized_strategy_symbol('BTCUSDT' if raw is None else raw)


@lru_cache(maxsize=32)
def service_status(_time_bucket, strategy='v13'):
    try:
        result = subprocess.run(
            ['systemctl', 'show', f'quant-real-{strategy}.service', '--property=ActiveState,SubState'],
            check=True, capture_output=True, text=True, timeout=1,
        )
    except (OSError, subprocess.SubprocessError):
        return 'unknown'
    props = dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)
    if props.get('ActiveState') == 'active' and props.get('SubState') == 'running':
        return 'running'
    return 'stopped' if props.get('ActiveState') in {'inactive', 'failed'} else 'unknown'


def actual_position(account, now, symbol='BTCUSDT'):
    if (account.get('status') not in {'READY', 'SYNCING'}
            or not isinstance(account.get('received_at'), (float, int))
            or not 0 <= now - account['received_at'] < 15):
        return None
    positions = account.get('positions')
    if positions == []:
        return 0.0
    if not isinstance(positions, list):
        return None
    matched = [r for r in positions if r.get('symbol') == symbol and r.get('category') == 'USDT-FUTURES']
    if not matched:
        return 0.0
    if len(matched) != 1:
        return None
    row = matched[0]
    side = row.get('side')
    qty = row.get('qty')
    if ((row.get('mode'), row.get('leverage')) != ('crossed', 3) or side not in {'long', 'short'}
            or not isinstance(qty, (int, float)) or not math.isfinite(qty) or qty <= 0):
        return None
    return qty if side == 'long' else -qty


def position_pnl(account, position, symbol='BTCUSDT'):
    if position is None:
        return {}
    if position == 0:
        return {'floating': 0.0}
    row = next(
        (r for r in (account.get('positions') or []) if r.get('symbol') == symbol and r.get('category') == 'USDT-FUTURES'),
        None,
    )
    if row is None or row.get('margin_coin') != 'USDT':
        return {}
    realized = optional_number(row.get('realized_pnl'))
    floating = optional_number(row.get('pnl'))
    return {'realized': realized, 'floating': floating,
            'total': realized + floating if realized is not None and floating is not None else None}


def hosted_v13(root, account, *, report_read_failure=False, strategy='v13'):
    account_id = account.get('account_id')
    path = root / f'real_{strategy}.sqlite'
    if not account_id or not path.is_file():
        return None
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=.15)) as db:
            row = db.execute('SELECT document FROM state WHERE id=1').fetchone()
        state = json.loads(row[0]) if row else {}
        binding = state.get('binding', {})
        if binding.get('account_id') != account_id or state.get('live') is not True:
            return None
        decision = state.get('last_decision') or {}
        boundary = decision.get('boundary')
        last_close = datetime.fromtimestamp(boundary, BEIJING).strftime('%Y-%m-%d %H:%M:%S') if boundary else '—'
        target_lots = decision.get('target_lots')
        runtime = state['runtime']
        step = Decimal(str(runtime.get('step_size') or .0001))
        if not step.is_finite() or step <= 0:
            return None
        target = float(target_lots * step) if isinstance(target_lots, int) else '—'
        confirmed_position = runtime['core_qty'] + runtime['tactical_qty']
    except (OSError, sqlite3.Error):
        if report_read_failure:
            raise
        return None
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, InvalidOperation):
        return None

    sym = _safe_symbol(binding.get('symbol'))
    if not sym:
        return None
    status = (service_status(int(time.monotonic() // 5)) if strategy == 'v13'
              else service_status(int(time.monotonic() // 5), strategy))
    position = actual_position(account, time.time()) if sym == 'BTCUSDT' else actual_position(account, time.time(), symbol=sym)
    if position is not None and not math.isclose(position, confirmed_position, rel_tol=0, abs_tol=1e-9):
        position = None
    pending = bool(state.get('pending'))
    fault = bool(state.get('fault'))
    earn_op = state.get('earn_op') or {}
    earn_blocked = bool(earn_op)
    reason = decision.get('reason') or '—'
    control = read_control(root) if strategy == 'v13' else read_control(root, strategy=strategy)
    management = ''
    can_start = can_stop = False
    if control and status == 'running':
        applied = state.get('control_revision', 0) == control['revision']
        if control['desired'] == 'stopped':
            management = ('stopping' if not applied or pending or fault or earn_blocked or confirmed_position else 'stopped')
        elif not applied:
            management = 'starting'
        elif not state.get('can_open'):
            management = 'paused'
        else:
            management = 'running'
        can_start = management in {'stopped', 'paused', 'stopping'} and applied and not (pending or fault or earn_blocked) and position is not None
        can_stop = control['desired'] == 'running'
    is_v14 = strategy == 'v14' or runtime.get('schema') == 14
    class_name = binding.get('class_name') or ('BtcUsdtV14DualCoreStrategy' if is_v14 else 'BtcUsdtV13StrictStrategy')
    return {
        'name': strategy.upper(),
        'symbol': f'{native_symbol(sym)}.GLOBAL',
        'className': class_name,
        'read_only': True,
        'position_pnl': (position_pnl(account, position) if sym == 'BTCUSDT' else position_pnl(account, position, symbol=sym)) if not (pending or fault) else {},
        'control': {'revision': control['revision'], 'start': can_start, 'stop': can_stop,
                    'status': management} if control else None,
        'decision_when': datetime.fromtimestamp(boundary, BEIJING).isoformat() if boundary else '',
        'parameters': {'本金上限 (USDT)': binding.get('capital_usdt'), '全仓杠杆': 3,
                       '止损判断': '15 分钟收盘'},
        'variables': {
            'inited': True, 'trading': status == 'running' and management != 'stopped', 'pos': position,
            'service_status': status, 'opening_paused': not state.get('can_open') or earn_blocked,
            'execution_blocked': pending or fault or earn_blocked or position is None,
            'has_active_order': pending,
            'earn_redemption_status': earn_op.get('phase', 'idle'),
            'earn_pending_redemption_usdt': earn_op.get('amount', '0') if earn_op else '0',
            'target_pos': target,
            'last_bar_time': last_close, 'last_bar_close': decision.get('price', '—'),
            'last_reason': '维持仓位' if reason == 'hold' else reason,
            'bound_gateway_name': 'BITGET',
            **({'core1_qty': runtime.get('core1_qty'), 'core2_qty': runtime.get('core2_qty'),
                'tactical_qty': runtime.get('tactical_qty'), 'second_used': runtime.get('second_used')}
               if is_v14 or 'V14' in class_name else {}),
        },
    }
