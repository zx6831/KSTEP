"""Paged, read-only chart history from this client's existing public archives."""
from contextlib import closing
import inspect
import json
import math
from pathlib import Path
import sqlite3
import threading
import time

from PySide6 import QtCore

from .gateway import api_symbol
from .market_storage import archive_path as storage_archive_path

PERIODS = {'1m': 60, '5m': 300, '15m': 900, '30m': 1800,
           '1h': 3600, '4h': 14400, '1d': 86400}


class ChartHistory:
    def __init__(self, paths, *, data_root=None, research_root=None):
        self.data_root = Path(data_root).resolve() if data_root is not None else None
        self.research_root = Path(research_root).resolve() if research_root is not None else None
        if isinstance(paths, dict):
            self.paths_by_symbol = {
                api_symbol(k): [Path(p).resolve() for p in v]
                for k, v in paths.items()
            }
            self.paths = list(self.paths_by_symbol.get('BTCUSDT', ()))
        else:
            self.paths_by_symbol = None
            self.paths = [Path(path).resolve() for path in paths]

    def _paths_for(self, symbol):
        sym = api_symbol(symbol)
        if self.paths_by_symbol is not None:
            result = [(p, True) for p in self.paths_by_symbol.get(sym, ())]
        elif sym == 'BTCUSDT':
            result = [(p, True) for p in self.paths]
        else:
            result = []
        if self.research_root is not None and sym != 'BTCUSDT':
            research = self.research_root / 'symbols' / sym / 'history.sqlite'
            if all(p != research for p, _ in result):
                result.append((research, False))
        if self.data_root is not None:
            canonical = storage_archive_path(sym, self.data_root).resolve()
            if all(p != canonical for p, _ in result):
                result.append((canonical, False))
        if result or self.paths_by_symbol is not None or sym == 'BTCUSDT':
            return result
        matched = []
        for path in self.paths:
            if not path.is_file():
                continue
            try:
                with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
                    db.execute('PRAGMA query_only=ON')
                    has_meta = db.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='metadata'"
                    ).fetchone()
                    if has_meta:
                        meta = dict(db.execute('SELECT key,value FROM metadata').fetchall())
                        if meta.get('symbol') == sym:
                            matched.append((path, False))
            except (sqlite3.Error, OSError):
                continue
        return matched

    def read(self, period, before=None, limit=512, symbol='BTCUSDT'):
        sym = api_symbol(symbol)
        if period not in PERIODS or type(limit) is not int or not 1 <= limit <= 2048:
            raise ValueError('K线分页参数无效')
        if before is not None and (isinstance(before, bool)
                or not isinstance(before, (float, int)) or not math.isfinite(before)
                or before <= 0):
            raise ValueError('K线时间游标无效')
        step = PERIODS[period] * 1000
        offset = 8 * 3600 * 1000 if period == '1d' else 0
        now = int(time.time() * 1000)
        end = min(round(before * 1000) if before is not None else now, now)
        end = (end + offset) // step * step - offset
        rows, available, cursors, older = {}, False, [], False
        # Earlier paths have priority for overlapping candles, as in local research.
        for path, explicitly_mapped in reversed(self._paths_for(sym)):
            if not path.is_file():
                continue
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
                db.execute('PRAGMA query_only=ON')
                has_meta = db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='metadata'"
                ).fetchone()
                if has_meta:
                    meta = dict(db.execute('SELECT key,value FROM metadata').fetchall())
                    if meta.get('symbol') != sym:
                        continue
                    if meta.get('category') and meta['category'] != 'USDT-FUTURES':
                        continue
                elif sym != 'BTCUSDT' and not explicitly_mapped:
                    continue
                available = True
                last = db.execute('SELECT timestamp_ms FROM candles WHERE timestamp_ms<? '
                                  'ORDER BY timestamp_ms DESC LIMIT 1', (end,)).fetchone()
                if last is None:
                    continue
                upper = min(end, (last[0] + offset) // step * step - offset + step)
                lower = max(0, upper - (limit + 1) * step)
                query = '''WITH buckets AS (
                    SELECT ((timestamp_ms+?)/?)*?-? AS bucket, * FROM candles
                    WHERE timestamp_ms>=? AND timestamp_ms<?
                ), complete AS (
                    SELECT bucket,min(timestamp_ms) AS first,max(timestamp_ms) AS last,
                           max(high) AS high,min(low) AS low,sum(base_volume) AS volume
                    FROM buckets GROUP BY bucket
                    HAVING count(*)=? AND max(timestamp_ms)-min(timestamp_ms)=?
                ) SELECT c.bucket,o.open,c.high,c.low,z.close,c.volume
                    FROM complete c JOIN candles o ON o.timestamp_ms=c.first
                    JOIN candles z ON z.timestamp_ms=c.last
                    ORDER BY c.bucket DESC LIMIT ?'''
                page = db.execute(query, (offset, step, step, offset, lower, upper,
                                         step // 60000, step - 60000, limit)).fetchall()
                for stamp, opening, high, low, close, volume in page:
                    rows[stamp] = dict(time=stamp / 1000, open=opening, high=high,
                                       low=low, close=close, volume=volume)
                cursor = min((row[0] for row in page), default=lower)
                cursors.append(cursor)
                older = older or db.execute('SELECT 1 FROM candles WHERE timestamp_ms<? LIMIT 1',
                                             (cursor,)).fetchone() is not None
        bars = [rows[key] for key in sorted(rows)][-limit:]
        cursor = bars[0]['time'] if bars else min(cursors, default=end) / 1000
        return dict(symbol=sym, period=period, bars=bars, next_before=cursor,
                    exhausted=not older, available=available)


class ExchangeBackedHistory:
    """Fill only requested chart windows; the research archives stay read-only."""
    _init_guard = threading.Lock()
    _init_locks = {}

    @classmethod
    def _path_lock(cls, path):
        key = Path(path).resolve()
        with cls._init_guard:
            lock = cls._init_locks.get(key)
            if lock is None:
                lock = threading.Lock()
                cls._init_locks[key] = lock
            return lock

    def __init__(self, paths, cache_path, source, stop, *, data_root=None, research_root=None):
        self.local = ChartHistory(paths, data_root=data_root, research_root=research_root)
        self.cache_path = Path(cache_path).resolve()
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.source, self.stop = source, stop
        with self._path_lock(self.cache_path):
            deadline = time.monotonic() + 5.0
            while True:
                try:
                    with closing(sqlite3.connect(self.cache_path, timeout=10)) as db:
                        db.execute('PRAGMA busy_timeout=10000')
                        mode = db.execute('PRAGMA journal_mode').fetchone()
                        if not mode or str(mode[0]).lower() != 'wal':
                            db.execute('PRAGMA journal_mode=WAL')
                        db.execute('BEGIN IMMEDIATE')
                        try:
                            cols = [row[1] for row in db.execute('PRAGMA table_info(chart_candles)').fetchall()]
                            if cols and 'symbol' not in cols:
                                db.execute('ALTER TABLE chart_candles RENAME TO chart_candles_legacy')
                                db.execute('''CREATE TABLE chart_candles(
                                    symbol TEXT NOT NULL, period TEXT NOT NULL, timestamp_ms INTEGER NOT NULL,
                                    open REAL, high REAL, low REAL, close REAL, volume REAL,
                                    source TEXT, verified_at REAL,
                                    PRIMARY KEY(symbol,period,timestamp_ms))''')
                                db.execute('''INSERT INTO chart_candles(symbol,period,timestamp_ms,open,high,low,close,volume,source,verified_at)
                                    SELECT 'BTCUSDT',period,timestamp_ms,open,high,low,close,volume,source,verified_at
                                    FROM chart_candles_legacy''')
                                db.execute('DROP TABLE chart_candles_legacy')
                            elif not cols:
                                db.execute('''CREATE TABLE IF NOT EXISTS chart_candles(
                                    symbol TEXT NOT NULL, period TEXT NOT NULL, timestamp_ms INTEGER NOT NULL,
                                    open REAL, high REAL, low REAL, close REAL, volume REAL,
                                    source TEXT, verified_at REAL,
                                    PRIMARY KEY(symbol,period,timestamp_ms))''')
                            db.execute('COMMIT')
                        except Exception:
                            db.execute('ROLLBACK')
                            raise
                    break
                except sqlite3.OperationalError as exc:
                    if 'locked' not in str(exc).lower() or time.monotonic() >= deadline:
                        raise
                    time.sleep(0.05)

    def _cached(self, period, start, end, symbol='BTCUSDT'):
        sym = api_symbol(symbol)
        with closing(sqlite3.connect(self.cache_path, timeout=10)) as db:
            rows = db.execute('SELECT timestamp_ms,open,high,low,close,volume FROM chart_candles '
                              'WHERE symbol=? AND period=? AND timestamp_ms>=? AND timestamp_ms<?',
                              (sym, period, start, end)).fetchall()
        return {stamp:dict(time=stamp/1000, open=o, high=h, low=low, close=c, volume=v)
                for stamp,o,h,low,c,v in rows}

    def _save(self, period, rows, symbol='BTCUSDT'):
        from .client_chart_exchange import checked_stop
        checked_stop(self.stop)
        sym = api_symbol(symbol)
        with closing(sqlite3.connect(self.cache_path, timeout=10)) as db:
            db.executemany('INSERT OR REPLACE INTO chart_candles VALUES(?,?,?,?,?,?,?,?,?,?)',
                [(sym,period,round(row['time']*1000),row['open'],row['high'],row['low'],
                  row['close'],row['volume'],f'bitget-public:{sym}.USDT-FUTURES',time.time())
                 for row in rows])
            db.commit()

    def _fetch_source(self, period, left, right, symbol):
        sig = inspect.signature(self.source.fetch)
        accepts_symbol = 'symbol' in sig.parameters or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        )
        if accepts_symbol:
            rows = self.source.fetch(period, left, right, stop=self.stop, symbol=symbol)
        elif symbol == 'BTCUSDT':
            rows = self.source.fetch(period, left, right, stop=self.stop)
        else:
            raise ValueError('当前公共图表源仅支持 BTCUSDT')
        for row in rows:
            if isinstance(row, dict) and row.get('symbol') and api_symbol(str(row['symbol'])) != symbol:
                raise ValueError('交易所返回图表合约不匹配')
        return rows

    def read(self, period, before=None, limit=512, symbol='BTCUSDT'):
        sym = api_symbol(symbol)
        # Local reader validates the same public request contract before any I/O.
        local = self.local.read(period, before, limit, symbol=sym)
        from .client_chart_exchange import checked_stop
        checked_stop(self.stop)
        step = PERIODS[period]*1000
        offset = 8*3600*1000 if period == '1d' else 0
        end = round(before*1000) if before is not None else self.source.closed_end(period, stop=self.stop)
        end = min(end, int(time.time()*1000))
        end = (end+offset)//step*step-offset
        start = max(0, end-limit*step)
        bars = {round(bar['time']*1000):bar for bar in local['bars']
                if start <= round(bar['time']*1000) < end}
        bars.update(self._cached(period, start, end, symbol=sym))
        # Native intervals avoid downloading hundreds of thousands of 1m bars for 1d MA99.
        chunk = min(100, 90*86400*1000//step)
        error = None
        for left in range(start, end, chunk*step):
            right = min(end, left+chunk*step)
            if all(stamp in bars for stamp in range(left, right, step)):
                continue
            try:
                from .client_chart_exchange import checked_stop
                checked_stop(self.stop)
                rows = self._fetch_source(period, left, right, sym)
                valid = {round(row['time']*1000):row for row in rows
                         if left <= round(row['time']*1000) < right}
                self._save(period, list(valid.values()), symbol=sym)
                bars.update(valid)
                if any(stamp not in bars for stamp in range(left, right, step)):
                    raise ValueError('交易所未返回完整图表区间')
            except Exception:
                error = '交易所历史暂未补齐，点击重试'
                break
        result = dict(symbol=sym, period=period, bars=[bars[key] for key in sorted(bars)],
                      next_before=start/1000, exhausted=False, available=bool(bars),
                      complete=error is None, source='local+bitget-public')
        if error:
            result['error'] = error
        return result


class ChartPages(QtCore.QObject):
    ready = QtCore.Signal(str)
    _completed = QtCore.Signal(str)

    def __init__(self, paths, parent=None, *, cache_path=None, source=None, data_root=None, research_root=None):
        super().__init__(parent)
        self.stop = threading.Event()
        if cache_path is None:
            self.history = ChartHistory(paths, data_root=data_root, research_root=research_root)
        else:
            from .client_chart_exchange import BitgetChartSource
            self.history = ExchangeBackedHistory(
                paths, cache_path, source or BitgetChartSource(), self.stop,
                data_root=data_root, research_root=research_root
            )
        self.pending = set()
        self.closed = False
        self.lock = threading.Lock()
        self._completed.connect(self._publish, QtCore.Qt.ConnectionType.QueuedConnection)

    def request(self, raw):
        data = json.loads(raw)
        identity = data.get('request_id')
        period = data.get('period')
        symbol = api_symbol(data.get('symbol') or 'BTCUSDT')
        if not isinstance(identity, str) or not 1 <= len(identity) <= 80:
            raise ValueError('K线分页请求标识无效')
        if period not in PERIODS:
            raise ValueError('K线周期无效')
        key = (symbol, period)
        with self.lock:
            if self.closed or key in self.pending:
                return
            self.pending.add(key)

        def work():
            try:
                result = self.history.read(period, data.get('before'), data.get('limit', 512), symbol=symbol)
            except Exception:
                result = dict(symbol=symbol, period=period, bars=[], error='历史K线暂时不可用，请重试')
            result['request_id'] = identity
            result.setdefault('symbol', symbol)
            with self.lock:
                self.pending.discard(key)
                closed = self.closed
            if not closed:
                try:
                    self._completed.emit(json.dumps(result, separators=(',', ':'), allow_nan=False))
                except RuntimeError:
                    pass

        threading.Thread(target=work, name='client-chart-history', daemon=True).start()

    @QtCore.Slot(str)
    def _publish(self, payload):
        if not self.closed:
            self.ready.emit(payload)

    def close(self):
        self.stop.set()
        with self.lock:
            self.closed = True
