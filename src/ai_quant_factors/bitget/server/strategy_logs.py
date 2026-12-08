"""Durable read-only projections of existing logs/receipts, outside the core."""
from datetime import datetime, timezone
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import threading
import time

from ..strategy_catalog import normalized_strategy_symbol


HEADER = re.compile(r'^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+) \| (\w+)\s*\| ([^|]+) \| (.*)$')


def timestamp(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
        # Hosted native logger uses the server's local wall clock (UTC in production).
        return value.timestamp()
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    raise ValueError('日志时间无效')


class StrategyLogStore:
    def __init__(self, root):
        self.root = Path(root)
        self.lock = threading.RLock()
        self.last_sync = 0.
        self._write_version = 0
        self._head_pages = {}
        self.db = sqlite3.connect(self.root / 'cta_logs.sqlite', check_same_thread=False)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA synchronous=NORMAL')
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS logs(
                id INTEGER PRIMARY KEY, identity TEXT UNIQUE NOT NULL,
                environment TEXT NOT NULL, account TEXT NOT NULL, strategy TEXT NOT NULL,
                time REAL NOT NULL, level TEXT NOT NULL, source TEXT NOT NULL,
                message TEXT NOT NULL, provenance TEXT NOT NULL, symbol TEXT DEFAULT '');
            CREATE INDEX IF NOT EXISTS log_scope ON logs(environment,account,time DESC,id DESC);
            CREATE TABLE IF NOT EXISTS cursors(name TEXT PRIMARY KEY,value TEXT NOT NULL);
        ''')
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            if 'symbol' not in {row[1] for row in self.db.execute('PRAGMA table_info(logs)')}:
                self.db.execute("ALTER TABLE logs ADD COLUMN symbol TEXT DEFAULT ''")
                self.db.execute("DELETE FROM cursors WHERE name='paper_fills' OR name LIKE 'v13_fills:%'")
        self._data_version = self.db.execute('PRAGMA data_version').fetchone()[0]

    def _cursor(self, name, default=None):
        row = self.db.execute('SELECT value FROM cursors WHERE name=?', (name,)).fetchone()
        return json.loads(row[0]) if row else default

    def _save_cursor(self, name, value):
        self.db.execute('INSERT INTO cursors VALUES(?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value '
                        'WHERE cursors.value!=excluded.value', (name, json.dumps(value)))

    def _write_log(self, statement, args):
        if self.db.execute(statement, args).rowcount:
            self._write_version += 1
            self._head_pages.clear()

    def _add(self, environment, account, row, identity=None, provenance='snapshot', *, symbols=None):
        message = str(row.get('message') or '')
        if not message:
            return
        when = timestamp(row['time'])
        strategy = str(row.get('strategy') or '')
        match = re.match(r'^\[([^\]]+)\]', message)
        if not strategy and match:
            strategy = match[1]
        symbol = normalized_strategy_symbol(row.get('symbol') or row.get('vt_symbol'))
        symbol = symbol or (symbols or {}).get(strategy, '')
        source = str(row.get('source') or '')
        level = str(row.get('level') or 'INFO')
        key = identity or hashlib.sha256(json.dumps([when, source, message, strategy],
            ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
        key = f'{environment}:{account}:{key}'
        self._write_log(
            "INSERT INTO logs(identity,environment,account,strategy,time,level,source,message,provenance,symbol) "
            "VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(identity) DO UPDATE SET "
            "symbol=excluded.symbol, message=CASE WHEN logs.provenance='paper_fill_receipt' "
            "THEN excluded.message ELSE logs.message END WHERE logs.symbol='' AND excluded.symbol!=''",
            (key, environment, account, strategy, when, level, source, message, provenance, symbol),
        )
        return key

    def _native_logs(self, symbols):
        for path in sorted((self.root / '.vntrader/log').glob('vt_*.log')):
            stat = path.stat()
            key = 'native:' + path.name
            old = self._cursor(key, {})
            generation = [stat.st_dev, stat.st_ino]
            offset = old.get('offset', 0) if old.get('generation') == generation else 0
            if stat.st_size < offset:
                offset = 0
            last_identity = old.get('last_identity') if offset else None
            if stat.st_size == offset:
                continue
            # Keep incomplete final UTF-8 lines for the next read. Bounded work per poll.
            with path.open('rb') as stream:
                stream.seek(offset)
                chunk = stream.read(1024 * 1024)
            end = chunk.rfind(b'\n') + 1
            for raw in chunk[:end].splitlines(keepends=True):
                line = raw.decode('utf-8', errors='replace').rstrip('\r\n')
                match = HEADER.match(line)
                if match:
                    stamp, level, source, message = match.groups()
                    identity = 'native:' + path.name + ':' + str(generation) + ':' + str(offset) + ':' + hashlib.sha256(raw).hexdigest()
                    last_identity = self._add('PAPER', 'SIM', dict(time=datetime.fromisoformat(stamp).replace(tzinfo=timezone.utc).timestamp(), level=level, source=source.strip(),
                        message=message), identity=identity, provenance='native_log', symbols=symbols)
                    self._write_log('UPDATE logs SET message=? WHERE identity=? AND message!=?', (message, last_identity, message))
                elif last_identity:
                    self._write_log("UPDATE logs SET message=message||char(10)||? WHERE identity=?", (line, last_identity))
                offset += len(raw)
            self._save_cursor(key, dict(generation=generation, offset=offset, last_identity=last_identity))

    def _paper_fills(self):
        path = self.root / '.vntrader/paper_equity.json'
        if not path.exists():
            return
        stat = path.stat()
        version = [stat.st_mtime_ns, stat.st_size]
        if self._cursor('paper_fills') == version:
            return
        ledger = json.loads(path.read_text(encoding='utf-8'))
        for fill in ledger.get('fills', []):
            side = fill.get('position_side')
            buy = fill.get('direction') in {'多', 'Long', 'long'}
            action = ('开多' if buy else '平多') if side == 'long' else (
                ('平空' if buy else '开空') if side == 'short' else ('买入' if buy else '卖出'))
            symbol = normalized_strategy_symbol(fill.get('symbol'))
            size = f"{fill['volume']:g} {symbol.removesuffix('USDT')}".strip()
            self._add('PAPER', 'SIM', dict(time=fill['time'], source='PAPER成交', symbol=symbol,
                strategy=str(fill.get('strategy_owner', '')).removeprefix('CtaStrategy_'),
                message=f"{action}成交 · {size} @ {fill['price']:g} · 成交号 {fill['tradeid']}"),
                identity='fill:' + fill['tradeid'], provenance='paper_fill_receipt')
        self._save_cursor('paper_fills', version)

    def _commands(self, symbols):
        path = self.root / 'control.sqlite'
        if not path.exists():
            return
        after = self._cursor('commands', [0, ''])
        with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=1) as db:
            rows = db.execute('SELECT id,request,state,result,updated FROM commands WHERE updated>? OR (updated=? AND id>?) ORDER BY updated,id LIMIT 1000', (after[0], after[0], after[1])).fetchall()
        for identity, request, state, result, updated in rows:
            request, result = json.loads(request), json.loads(result)
            if state in {'succeeded', 'failed', 'unknown'} and str(request.get('action', '')).startswith('strategy.'):
                self._add('PAPER', 'SIM', dict(time=updated, source='托管操作',
                    strategy=request.get('strategy_id', ''), symbol=request.get('symbol'), level='INFO' if state == 'succeeded' else 'ERROR',
                    message=f"{request['action']} · {state} · {result.get('message', '')}"),
                    identity='command:' + identity + ':' + state, provenance='command_receipt', symbols=symbols)
            after = [updated, identity]
        self._save_cursor('commands', after)

    def _probe(self, account):
        path = self.root / 'real_minute_probe.sqlite'
        if not path.exists():
            return
        key = 'probe:' + account
        after = self._cursor(key, 0)
        with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=1) as db:
            rows = db.execute('SELECT e.id,e.document,r.document FROM events e LEFT JOIN runs r ON e.run_id=r.id WHERE e.id>? ORDER BY e.id LIMIT 1000', (after,)).fetchall()
        for identity, doc, run in rows:
            e = json.loads(doc)
            run_state = json.loads(run) if run else {}
            owner = e.get('account_id') or run_state.get('account_id')
            after = identity
            if owner != account:
                continue
            self._add('REAL', account, dict(time=e['time'], source='BITGET', strategy=e['strategy'],
                symbol=e.get('symbol') or (run_state.get('parameters') or {}).get('symbol'),
                level='ERROR' if e['kind'] in {'blocked', 'case_rejected'} else 'INFO',
                message=e['kind'] + ' · ' + str(e.get('message') or e.get('error') or e.get('phase') or e.get('case') or '')),
                identity='probe:' + str(identity), provenance='real_probe_event')
        self._save_cursor(key, after)

    @staticmethod
    def _strategy_symbols(rows):
        return {
            name: normalized_strategy_symbol(row.get('symbol') or row.get('vt_symbol'))
            for row in rows if (name := row.get('name') or row.get('strategy_name'))
        }

    def sync(self, snapshot, *, force=False, v13_logs=()):
        with self.lock:
            if not force and time.monotonic() - self.last_sync < 1:
                return
            with self.db:
                paper_symbols = self._strategy_symbols(snapshot.get('strategies') or [])
                self._native_logs(paper_symbols)
                self._paper_fills()
                self._commands(paper_symbols)
                if not any((self.root / '.vntrader/log').glob('vt_*.log')):
                    for row in snapshot.get('logs', []):
                        self._add('PAPER', 'SIM', row, symbols=paper_symbols)
                real = snapshot.get('real_account', {})
                account = real.get('account_id')
                if account:
                    self._probe(account)
                    real_symbols = self._strategy_symbols([*(real.get('strategies') or []),
                                                          *(real.get('hosted_strategies') or [])])
                    for row in real.get('logs', []):
                        # Probe events already have authoritative durable event identities.
                        if row.get('strategy') != 'real_minute_order_probe' and not str(row.get('provenance', '')).endswith('_fill'):
                            self._add('REAL', account, row, symbols=real_symbols)
                    if v13_logs:
                        key = 'v13_fills:' + account
                        version = [len(v13_logs), v13_logs[-1]['id']]
                        if self._cursor(key) != version:
                            for row in v13_logs:
                                self._add('REAL', account, row, identity=row['id'], provenance=row.get('provenance', 'real_v13_fill'), symbols=real_symbols)
                            self._save_cursor(key, version)
            self.last_sync = time.monotonic()

    def page(self, environment, account, *, before=None, limit=200, strategy=None, symbol=None):
        if type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError('日志分页数量必须在1至500之间')
        clause = 'environment=? AND account=?'
        args = [environment, account]
        if before is not None:
            if not isinstance(before, dict) or set(before) != {'time', 'sequence'} or type(before['sequence']) is not int:
                raise ValueError('日志分页游标无效')
            if before['sequence'] < 1:raise ValueError('日志分页游标无效')
            when = timestamp(before['time'])
            clause += ' AND (time<? OR (time=? AND id<?))'
            args += [when, when, before['sequence']]
        if strategy is not None:
            if not isinstance(strategy, str):
                raise ValueError('策略名称无效')
            clause += ' AND strategy=?'
            args.append(strategy)
        if symbol is not None:
            symbol = normalized_strategy_symbol(symbol)
            if not symbol:
                raise ValueError('日志合约无效')
            clause += ' AND symbol=?'
            args.append(symbol)
        with self.lock:
            key = None
            if before is None and strategy is None and symbol is None:
                version = self.db.execute('PRAGMA data_version').fetchone()[0]
                if version != self._data_version:
                    self._data_version = version
                    self._head_pages.clear()
                key = (self._write_version, environment, account, limit)
                if key in self._head_pages:
                    return deepcopy(self._head_pages[key])
            rows = self.db.execute('SELECT id,time,strategy,level,source,message,provenance,symbol FROM logs WHERE '
                + clause + ' ORDER BY time DESC,id DESC LIMIT ?', (*args, limit + 1)).fetchall()
            logs = [dict(id=f'{environment}:{account}:{r[0]}', time=r[1], strategy=r[2], level=r[3], source=r[4],
                message=r[5], provenance=r[6], symbol=r[7], cursor=dict(time=r[1], sequence=r[0])) for r in rows[:limit]]
            result = dict(logs=logs, has_more=len(rows) > limit, next_cursor=logs[-1]['cursor'] if logs else None)
            if key is not None:
                if len(self._head_pages) >= 32:
                    self._head_pages.clear()
                self._head_pages[key] = result
                return deepcopy(result)
            return result

    def close(self):
        with self.lock:
            self.db.close()
