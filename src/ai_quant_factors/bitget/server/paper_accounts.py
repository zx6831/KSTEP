"""Persistent PAPER owners and account-scoped routing over isolated core processes."""
from __future__ import annotations

from collections import OrderedDict
from contextlib import closing
from copy import deepcopy
import json
import math
from pathlib import Path
import sqlite3
import socket
from threading import Event, RLock, Thread
import time
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

import httpx
from fastapi import HTTPException

from ..gateway import api_symbol
from ..paper_accounts import SHARED_MARKET_FIELDS, project_account


CORE_FRESH_SECONDS = 20.0
_SNAPSHOT_CLOCK_FIELDS = {'generated_at', 'snapshot_seq'}
_SYMBOL_MARKET_FIELDS = ('charts', 'bars', 'mini', 'ticker', 'asks', 'bids', 'symbols')


def _share_snapshot(previous, incoming):
    changed = previous.keys() != incoming.keys()
    for key, value in incoming.items():
        if key in _SNAPSHOT_CLOCK_FIELDS or key == 'paper_snapshots':
            continue
        if key in previous and (previous[key] is value or previous[key] == value):
            incoming[key] = previous[key]
        else:
            changed = True
    return changed


def _is_fresh(snapshot, now):
    return 0 <= now - snapshot.get('generated_at', 0) < CORE_FRESH_SECONDS


def _core_catalog_tickers(snapshot):
    symbol = str(snapshot.get('symbol') or 'BTCUSDT').upper()
    tickers = {str(sym).upper(): ticker for sym, ticker in (snapshot.get('tickers') or {}).items()
               if isinstance(ticker, dict)}
    ticker = snapshot.get('ticker') or {}
    if snapshot.get('market_fresh') and ticker.get('last') is not None:
        tickers[symbol] = {**tickers.get(symbol, {}), **ticker, 'fresh': True}
    return {sym: dict(quote, fresh=True) for sym, quote in tickers.items()
            if quote.get('last') is not None
            and quote.get('fresh', sym == symbol and snapshot.get('market_fresh'))}


def _deduplicate_market_fields(snapshot, owners, *, shared_catalog=False):
    for data in owners.values():
        for field in SHARED_MARKET_FIELDS:
            if field in snapshot and field in data and (
                    (field == 'symbols' and shared_catalog)
                    or data[field] is snapshot[field] or data[field] == snapshot[field]):
                del data[field]


class AccountRegistry:
    def __init__(self, root, *, first_port=None):
        self.root = Path(root).resolve()
        self.path = self.root / 'paper_accounts.sqlite'
        self._wal_path = self.path.with_name(self.path.name + '-wal')
        self._lock = RLock()
        self.first_port = first_port
        initial = None
        ledger = self.root / '.vntrader/paper_equity.json'
        if ledger.is_file():
            try:
                initial = float(json.loads(ledger.read_text(encoding='utf-8'))['initial_balance'])
            except (OSError, ValueError, KeyError, TypeError):
                pass
        with closing(self.db()) as db, db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS accounts(
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, balance REAL,
                    port INTEGER UNIQUE, request_id TEXT UNIQUE, created REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
            ''')
            db.execute("INSERT OR IGNORE INTO accounts VALUES('SIM','模拟账户1',?,NULL,NULL,0)", (initial,))
            db.execute("INSERT OR IGNORE INTO meta VALUES('server_id',?)", (uuid4().hex,))
            db.execute("INSERT OR IGNORE INTO meta VALUES('view_epoch',?)", (uuid4().hex,))
            db.commit()
            meta = dict(db.execute('SELECT key,value FROM meta'))
            self._server_id = meta['server_id']
            self._primary_epoch_key = meta.get('primary_epoch')
            self._view_epoch = meta['view_epoch']
            self._read_accounts(db, self._db_stamp())

    def db(self):
        return sqlite3.connect(self.path, timeout=3)

    def _db_stamp(self):
        stamp = []
        for path in (self.path, self._wal_path):
            try:
                info = path.stat()
            except FileNotFoundError:
                stamp.append(None)
            else:
                stamp.append((info.st_ino, info.st_mtime_ns, info.st_size))
        return tuple(stamp)

    def _read_accounts(self, db, stamp):
        fields = ('id', 'name', 'initial_balance', 'port', 'created_at')
        self._accounts = {row[0]: dict(zip(fields, row)) for row in
                          db.execute('SELECT id,name,balance,port,created FROM accounts ORDER BY created,id')}
        self._accounts_stamp = stamp

    def _refresh_accounts(self):
        stamp = self._db_stamp()
        if stamp != self._accounts_stamp:
            with closing(self.db()) as db:
                self._read_accounts(db, stamp)

    def record_primary_capital(self):
        with self._lock:
            if self.get('SIM')['initial_balance'] is not None:
                return
            try:
                ledger = self.root / '.vntrader/paper_equity.json'
                capital = float(json.loads(ledger.read_text(encoding='utf-8'))['initial_balance'])
                if not math.isfinite(capital) or capital <= 0:
                    return
                with closing(self.db()) as db, db:
                    db.execute("UPDATE accounts SET balance=? WHERE id='SIM' AND balance IS NULL", (capital,))
                self._accounts_stamp = None
            except (OSError, ValueError, KeyError, TypeError):
                pass

    @property
    def server_id(self):
        return self._server_id

    def view_epoch(self, primary=None):
        with self._lock:
            if primary is None:
                return self._view_epoch
            key = json.dumps([primary.get(k) for k in ('server_id', 'engine_epoch', 'engine_generation')])
            if key != self._primary_epoch_key:
                with closing(self.db()) as db, db:
                    db.execute('BEGIN IMMEDIATE')
                    old = db.execute("SELECT value FROM meta WHERE key='primary_epoch'").fetchone()
                    if old is None or old[0] != key:
                        db.execute("INSERT OR REPLACE INTO meta VALUES('primary_epoch',?)", (key,))
                        if old is not None:
                            db.execute("UPDATE meta SET value=? WHERE key='view_epoch'", (uuid4().hex,))
                    epoch = db.execute("SELECT value FROM meta WHERE key='view_epoch'").fetchone()[0]
                self._primary_epoch_key, self._view_epoch = key, epoch
            return self._view_epoch

    def list(self):
        with self._lock:
            self._refresh_accounts()
            return [row.copy() for row in self._accounts.values()]

    def get(self, account_id):
        with self._lock:
            self._refresh_accounts()
            result = self._accounts.get(account_id) if isinstance(account_id, str) else None
            if result is None:
                raise ValueError('模拟账户不存在')
            return result.copy()

    def account_root(self, account_id):
        self.get(account_id)
        if account_id == 'SIM':
            return self.root
        path = (self.root / 'paper_accounts' / account_id).resolve()
        if path.parent != (self.root / 'paper_accounts').resolve():
            raise ValueError('模拟账户数据路径无效')
        return path

    def create(self, name, balance, request_id):
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 40:
            raise ValueError('账户名称须为1至40个字符')
        if isinstance(balance, bool) or not isinstance(balance, (int, float)) or not math.isfinite(balance) or not 0 < balance <= 1e9:
            raise ValueError('初始余额须为大于0且不超过10亿的有限数值')
        if not isinstance(request_id, str) or not 8 <= len(request_id) <= 80:
            raise ValueError('创建账户请求编号无效')
        name = name.strip()
        with self._lock, closing(self.db()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            previous = db.execute('SELECT id,name,balance FROM accounts WHERE request_id=?', (request_id,)).fetchone()
            if previous:
                if previous[1:] != (name, balance):
                    raise ValueError('同一请求编号不能创建不同账户')
                account_id = previous[0]
            else:
                count = db.execute('SELECT count(*) FROM accounts').fetchone()[0]
                if count >= 16:
                    raise ValueError('最多支持16个独立模拟账户')
                account_id = 'SIM_' + str(count + 1)
                if self.first_port is None:
                    with socket.socket() as listener:
                        listener.bind(('127.0.0.1', 0))
                        port = listener.getsockname()[1]
                else:
                    port = self.first_port + count - 1
                db.execute('INSERT INTO accounts VALUES(?,?,?,?,?,?)',
                    (account_id, name, balance, port, request_id, time.time()))
            db.commit()
            self._read_accounts(db, self._db_stamp())
            return self._accounts[account_id].copy()


class AccountHub:
    """A public identity, independent readers, and explicit owner per request.

    Existing cores keep their private SIM protocol. Only this routing module
    translates public account/epoch context; the isolated ledgers never merge.
    """
    def __init__(self, primary, registry, source_root, *, endpoint_factory=None, start_workers=True, public_feed=None):
        self.primary, self.registry, self.source_root = primary, registry, source_root
        self.factory = endpoint_factory or self._endpoint
        self.start_workers = start_workers
        self.public_feed = public_feed
        self.lock = RLock()
        self.stop = Event()
        self.epoch = registry.view_epoch()
        self.primary_epoch = None
        self.serial = 0
        self.clients, self.readers, self.threads = {}, {}, {}
        self.cache, self.errors = {}, {}
        self._content_versions = {}
        self._snapshot_fingerprint = None
        self._last_snapshot = None
        self._symbol_snapshots = OrderedDict()
        self.refresh_accounts()

    def _endpoint(self, row):
        from .readonly_bridge import ReadOnlyBridge
        root = self.registry.account_root(row['id'])
        token = (root / 'core_token').read_text(encoding='utf-8').strip()
        client = httpx.Client(base_url=f"http://127.0.0.1:{row['port']}", timeout=5, trust_env=False)
        self.clients[row['id']] = client

        def request(method, path, body=None):
            try:
                response = client.request(method, path, json=body, headers={'Authorization': 'Bearer ' + token})
                result = response.json()
            except (httpx.HTTPError, ValueError):
                raise HTTPException(503, '此模拟账户核心暂不可达') from None
            if response.status_code >= 400:
                raise HTTPException(response.status_code, result.get('detail', '此账户拒绝操作'))
            return result
        upstream = request
        if self.public_feed is not None:
            from .public_market import PublicMarketOverlay
            upstream = PublicMarketOverlay(request, self.public_feed, include_default_catalog=False)
        return ReadOnlyBridge(upstream, root, self.source_root)

    def refresh_accounts(self, rows=None):
        with self.lock:
            for row in self.registry.list() if rows is None else rows:
                account_id = row['id']
                if account_id not in self.readers:
                    try:
                        self.readers[account_id] = self.primary if account_id == 'SIM' else self.factory(row)
                    except (OSError, ValueError):
                        self.errors[account_id] = '正在启动独立账户核心'
                        continue
                if self.start_workers and account_id not in self.threads:
                    thread = Thread(target=self._poll, args=(account_id,), name='paper-view-' + account_id, daemon=True)
                    self.threads[account_id] = thread
                    thread.start()

    def _poll(self, account_id):
        while not self.stop.is_set():
            self.poll_once(account_id)
            self.stop.wait(.25)

    def poll_once(self, account_id):
        try:
            data = self.readers[account_id]('GET', '/v1/snapshot')
            if not data.get('engine_epoch') or data.get('environment') != 'PAPER':
                raise ValueError('账户核心尚未就绪')
            with self.lock:
                if account_id == 'SIM':
                    self.registry.record_primary_capital()
                    key = (data['server_id'], data['engine_epoch'])
                    self.epoch = self.registry.view_epoch(data)
                    self.primary_epoch = key
                stored = dict(data)
                if self.public_feed is not None and self.public_feed.active:
                    # Keep a single shared catalog at top-level snapshot() instead of deep-copying per account.
                    stored['symbols'] = []
                if _share_snapshot(self.cache.get(account_id, {}), stored):
                    self._content_versions[account_id] = self._content_versions.get(account_id, 0) + 1
                self.cache[account_id] = stored
                self.errors.pop(account_id, None)
        except (HTTPException, OSError, ValueError):
            with self.lock:
                self.errors[account_id] = '此账户核心暂不可达；其他账户继续运行'

    def snapshot(self):
        with self.lock:
            rows = self.registry.list()
            self.refresh_accounts(rows)
            if not self.cache:
                raise HTTPException(503, '模拟账户正在初始化')
            now = time.time()
            availability = {row['id']: row['id'] not in self.errors and
                            _is_fresh(self.cache.get(row['id'], {}), now) for row in rows}
            feed_active = self.public_feed is not None and self.public_feed.active
            catalog_version = self.public_feed.catalog_version if feed_active else None
            fresh_market_owner = next((aid for aid, available in availability.items() if available), None)
            if availability.get('SIM'):
                fresh_market_owner = 'SIM'
            core_tickers = (_core_catalog_tickers(self.cache[fresh_market_owner])
                            if feed_active and fresh_market_owner else {})
            fingerprint = (self.epoch, tuple(tuple(row.items()) for row in rows),
                           tuple(self._content_versions.items()), tuple(availability.items()),
                           tuple(sorted(self.errors.items())), feed_active, catalog_version, core_tickers)
            previous = self._last_snapshot
            if (previous is not None and fingerprint == self._snapshot_fingerprint
                    and 0 <= now - previous['generated_at'] < 2
                    and all(not available or _is_fresh(previous['paper_snapshots'][account_id], now)
                            for account_id, available in availability.items())):
                return previous
            snapshots, catalog = {}, []
            for row in rows:
                account_id = row['id']
                cached = self.cache.get(account_id)
                data = dict(cached) if cached is not None else dict(protocol_version=1, environment='PAPER',
                    generated_at=0, market_fresh=False, runtime_state='STARTING', strategies=[], templates=[],
                    positions=[], orders=[], fills=[], logs=[], account={}, positionsKnown=False)
                data.setdefault('charts', {})
                data.setdefault('ticker', {})
                data.setdefault('tickers', {})
                data.setdefault('symbols', [])
                data.setdefault('form', {'enabled': False})
                for field in ('marks', 'asks', 'bids', 'bars', 'mini', 'jobs'):
                    data.setdefault(field, [])
                if not isinstance(data.get('data_overview'), dict):
                    data['data_overview'] = {}
                data.setdefault('route', 'PAPER')
                data.setdefault('guard', ['PAPER', account_id])
                available = availability[account_id]
                if not available:
                    data.update(market_fresh=False, runtime_state='UNAVAILABLE')
                data['account_id'] = account_id
                data['account_name'] = row['name']
                data['paper_epoch'] = data.get('engine_epoch')
                data.pop('real_account', None)
                snapshots[account_id] = data
                summary = data.get('account') or {}
                catalog.append(dict(id=account_id, name=row['name'], initial_balance=row['initial_balance'],
                    status='ready' if available else 'unavailable', equity=summary.get('equity'),
                    balance=summary.get('balance', summary.get('cash')), pnl=summary.get('pnl'),
                    strategies=[dict(name=s['name'], trading=s['variables'].get('trading', False))
                                for s in data.get('strategies', [])], error=self.errors.get(account_id, '')))
            result = dict(snapshots['SIM'])
            market_owner = 'SIM'
            if not availability['SIM']:
                market_owner = fresh_market_owner or ('SIM' if 'SIM' in self.cache else next(iter(self.cache)))
            if market_owner != 'SIM':
                result.update({field: snapshots[market_owner][field] for field in SHARED_MARKET_FIELDS
                               if field in snapshots[market_owner]})
            if feed_active:
                extra = {str(result.get('symbol') or 'BTCUSDT').upper()}
                for aid_snap in snapshots.values():
                    for p in aid_snap.get('positions') or []:
                        if isinstance(p, dict) and p.get('symbol'):
                            extra.add(str(p['symbol']).upper())
                for p in (self.cache.get('SIM', {}).get('real_account') or {}).get('positions') or []:
                    if isinstance(p, dict) and p.get('symbol'):
                        extra.add(str(p['symbol']).upper())
                sym_catalog = self.public_feed.build_symbols_catalog(extra_symbols=extra, core_tickers=core_tickers)
                if sym_catalog:
                    result['symbols'] = sym_catalog
            _deduplicate_market_fields(result, snapshots, shared_catalog=feed_active)
            self.serial += 1
            result.update(server_id=self.registry.server_id, engine_epoch=self.epoch, engine_generation=1,
                snapshot_seq=self.serial, generated_at=now, protocol_version=1,
                real_account=self.cache.get('SIM', {}).get('real_account', {}),
                paper_accounts=catalog, paper_accounts_version=len(catalog), paper_snapshots=snapshots)
            result['capabilities'] = {**(result.get('capabilities') or {}), 'paper_multi_account': True}
            self._snapshot_fingerprint = fingerprint
            self._last_snapshot = result
            return result

    def _legacy_symbol_snapshot(self, symbol, base):
        snap = self.public_feed.overlay_snapshot(base, requested_symbol=symbol, include_catalog=False)
        if snap.get('symbol') != symbol:
            return None
        owners = {}
        for aid, owner in base['paper_snapshots'].items():
            data = dict(owner, symbol=symbol, active_symbol=symbol, _overlay_symbol=True)
            for field in _SYMBOL_MARKET_FIELDS:
                data.pop(field, None)
            for field in ('tickers', 'instrument_specs'):
                if field in data and symbol in (snap.get(field) or {}):
                    data[field] = dict(data[field], **{symbol: snap[field][symbol]})
            data['market_fresh'] = bool(owner.get('market_fresh') and
                                        (snap.get('ticker') or {}).get('fresh', snap.get('market_fresh')))
            form = snap['form']
            data['form'] = {**(owner.get('form') or {}), 'symbol': symbol, 'enabled': False}
            for field in ('price', 'quantityStep'):
                if field in form:
                    data['form'][field] = form[field]
            owners[aid] = data
        now = time.time()
        if base.get('market_fresh') and _is_fresh(base, now):
            snap['generated_at'] = now
        _deduplicate_market_fields(snap, owners, shared_catalog=True)
        snap['paper_snapshots'] = owners
        return self._emit_symbol_snapshot((symbol, None), snap)

    def _emit_symbol_snapshot(self, key, result):
        with self.lock:
            now = time.time()
            owners = result.get('paper_snapshots', {})
            freshness = (_is_fresh(result, now), tuple((owner, _is_fresh(snapshot, now))
                                                      for owner, snapshot in owners.items()))
            cached = self._symbol_snapshots.get(key)
            if cached is not None:
                emitted_at, previous_freshness, previous = cached
                self._symbol_snapshots.move_to_end(key)
                old_owners = previous.get('paper_snapshots', {})
                changed = _share_snapshot(previous, result) or old_owners.keys() != owners.keys()
                for owner, snapshot in owners.items():
                    changed = _share_snapshot(old_owners.get(owner, {}), snapshot) or changed
                if (not changed and freshness == previous_freshness and 0 <= now - emitted_at < 2
                        and (not freshness[0] or _is_fresh(previous, now))
                        and all(not fresh or _is_fresh(old_owners[owner], now) for owner, fresh in freshness[1])):
                    return previous
            self.serial += 1
            result['snapshot_seq'] = self.serial
            for snapshot in owners.values():
                if 'snapshot_seq' in snapshot:
                    snapshot['snapshot_seq'] = self.serial
            self._symbol_snapshots[key] = (now, freshness, result)
            if len(self._symbol_snapshots) > 32:
                self._symbol_snapshots.popitem(last=False)
            return result

    def _context(self, body):
        if not isinstance(body, dict):
            raise HTTPException(400, '请求必须为JSON对象')
        if body.get('server_id') != self.registry.server_id or body.get('engine_epoch') != self.epoch:
            raise HTTPException(409, '后台运行代次已变化，请重新同步')

    def __call__(self, method, path, body=None):
        parsed = urlsplit(path)
        query = parse_qs(parsed.query)
        account_arg = query.get('paper_account', [None])[0]
        symbol_arg = query.get('symbol', [None])[0]
        path = parsed.path
        if method == 'GET' and path == '/v1/snapshot':
            if symbol_arg:
                upstream = getattr(self.primary, 'upstream', self.primary)
                if (account_arg is None and self.public_feed is not None and self.public_feed.active
                        and getattr(upstream, '_core_is_legacy_single', False)):
                    try:
                        clean_sym = api_symbol(symbol_arg)
                    except ValueError:
                        raise HTTPException(400, '不支持的合约代码') from None
                    base = self.snapshot()
                    core_sym = str(base.get('symbol') or 'BTCUSDT').upper()
                    if clean_sym != core_sym and not base.get('_multi_symbol_core'):
                        snap = self._legacy_symbol_snapshot(clean_sym, base)
                        if snap is not None:
                            return snap
                target_account = account_arg or 'SIM'
                try:
                    account_row = self.registry.get(target_account)
                except ValueError as exc:
                    raise HTTPException(404, str(exc)) from None
                self.refresh_accounts()
                if target_account not in self.readers:
                    raise HTTPException(503, '此模拟账户核心暂不可达')
                snap = dict(self.readers[target_account]('GET', '/v1/snapshot?' + urlencode({'symbol': symbol_arg})))
                paper_epoch = snap.get('engine_epoch')
                base = self.snapshot()
                snap['account_id'] = target_account
                snap['account_name'] = account_row['name']
                snap['paper_epoch'] = paper_epoch
                if target_account != 'SIM':
                    snap.pop('real_account', None)
                for key in ('server_id', 'engine_epoch', 'engine_generation', 'snapshot_seq',
                            'protocol_version', 'paper_accounts', 'paper_accounts_version'):
                    if key in base:
                        snap[key] = base[key]
                if target_account == 'SIM' and 'real_account' in base:
                    snap['real_account'] = base['real_account']
                if account_arg is None and 'paper_snapshots' in base:
                    snaps = {}
                    dedup_symbols = self.public_feed is not None and self.public_feed.active
                    for row in self.registry.list():
                        aid = row['id']
                        if aid == target_account:
                            head = dict(snap)
                            head.pop('paper_snapshots', None)
                            head.pop('real_account', None)
                            snaps[aid] = head
                            continue
                        base_other = base['paper_snapshots'].get(aid, {})
                        if aid not in self.readers:
                            snaps[aid] = dict(
                                protocol_version=1, environment='PAPER', account_id=aid, account_name=row['name'],
                                paper_epoch=base_other.get('paper_epoch'), generated_at=0, market_fresh=False,
                                runtime_state='UNAVAILABLE', symbol=snap.get('symbol'), symbols=list(snap.get('symbols', [])),
                                tickers={}, strategies=[], templates=[], positions=[], orders=[], fills=[], logs=[],
                                account={}, positionsKnown=False, charts={}, ticker={}, form={'symbol': snap.get('symbol'), 'enabled': False},
                                marks=[], asks=[], bids=[], bars=[], mini=[], jobs=[], data_overview={},
                                route='PAPER', guard=['PAPER', aid],
                            )
                            continue
                        try:
                            other = dict(self.readers[aid]('GET', '/v1/snapshot?' + urlencode({'symbol': symbol_arg})))
                            other['paper_epoch'] = other.get('engine_epoch')
                            other['account_id'] = aid
                            other['account_name'] = row['name']
                            other.pop('real_account', None)
                            for key in ('server_id', 'engine_epoch', 'engine_generation', 'snapshot_seq',
                                        'protocol_version', 'paper_accounts', 'paper_accounts_version'):
                                if key in base:
                                    other[key] = base[key]
                            snaps[aid] = other
                        except (HTTPException, OSError, ValueError):
                            snaps[aid] = dict(
                                protocol_version=1, environment='PAPER', account_id=aid, account_name=row['name'],
                                paper_epoch=base_other.get('paper_epoch'), generated_at=0, market_fresh=False,
                                runtime_state='UNAVAILABLE', symbol=snap.get('symbol'), symbols=list(snap.get('symbols', [])),
                                tickers={}, strategies=[], templates=[], positions=[], orders=[], fills=[], logs=[],
                                account={}, positionsKnown=False, charts={}, ticker={}, form={'symbol': snap.get('symbol'), 'enabled': False},
                                marks=[], asks=[], bids=[], bars=[], mini=[], jobs=[], data_overview={},
                                route='PAPER', guard=['PAPER', aid],
                            )
                    _deduplicate_market_fields(snap, snaps, shared_catalog=dedup_symbols)
                    snap['paper_snapshots'] = snaps
                snap['capabilities'] = {**(snap.get('capabilities') or {}), 'paper_multi_account': True}
                return self._emit_symbol_snapshot((snap.get('symbol'), account_arg), snap)
            result = self.snapshot()
            try:
                return project_account(result, account_arg) if account_arg else result
            except ValueError as exc:
                raise HTTPException(404, str(exc)) from None
        real = bool(isinstance(body, dict) and (body.get('view') == 'REAL' or str(body.get('action', '')).startswith('real.')))
        account_id = 'SIM' if real else (body.get('account_id') if isinstance(body, dict) else account_arg) or 'SIM'
        try:
            self.registry.get(account_id)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from None
        if account_arg and account_arg != account_id:
            raise HTTPException(403, '账户路径与请求身份不匹配')
        self.refresh_accounts()
        # Refresh the default observation before checking the public epoch so
        # legacy requests cannot survive a default-core restart without a token.
        if account_id == 'SIM':
            self.poll_once('SIM')
        if method == 'POST':
            self._context(body)
        with self.lock:
            state = self.cache.get(account_id, {})
            available = account_id not in self.errors and _is_fresh(state, time.time())
        if not available or account_id not in self.readers:
            raise HTTPException(503, '此账户尚未就绪，其他账户不受影响')
        if method == 'POST' and not real:
            if body.get('account_id') != account_id:
                raise HTTPException(403, '请求缺少明确的模拟账户身份')
            if (body.get('environment'), body.get('view', 'PAPER')) != ('PAPER', 'PAPER'):
                raise HTTPException(403, '独立模拟账户仅接受PAPER上下文')
            if body.get('paper_epoch') != state['engine_epoch'] and (account_id != 'SIM' or 'paper_epoch' in body):
                raise HTTPException(409, '此模拟账户已重启，请重新同步后操作')
        action = body.get('action', '') if isinstance(body, dict) else ''
        if action == 'paper.account.create':
            if real or path != '/v1/commands':
                raise HTTPException(403, '创建模拟账户路径无效')
            expires = body.get('expires_at')
            if isinstance(expires, bool) or not isinstance(expires, (int, float)) or not time.time() < expires <= time.time() + 120:
                raise HTTPException(403, '创建账户请求已过期')
            try:
                created = self.registry.create(body.get('name'), body.get('balance', 100), body.get('request_id'))
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from None
            return dict(account=created, context=self._public_context(body, account_id))
        forwarded = deepcopy(body)
        if isinstance(forwarded, dict):
            forwarded.update(server_id=state['server_id'], engine_epoch=state['engine_epoch'])
            if not real:
                forwarded['account_id'] = 'SIM'
                if path == '/v1/commands':
                    forwarded['_paper_public'] = {key: body.get(key) for key in (
                        'server_id', 'engine_epoch', 'account_id', 'paper_epoch') if key in body}
        result = deepcopy(self.readers[account_id](method, path, forwarded))
        if isinstance(result, dict) and result.get('state') in {'succeeded', 'failed'} and path.startswith('/v1/commands'):
            self.poll_once(account_id)
        if isinstance(result, dict):
            if not real and result.get('environment') == 'PAPER' and result.get('account_id') == 'SIM':
                result['account_id'] = account_id
            if 'context' in result:
                result['context'].update(self._public_context(body, account_id, real=real))
            if isinstance(result.get('request'), dict):
                saved = result['request'].pop('_paper_public', None)
                if saved:
                    result['request'].update(saved)
        return result

    def _public_context(self, body, account_id, *, real=False):
        return dict(server_id=self.registry.server_id, engine_epoch=self.epoch,
                    account_id=body.get('account_id') if real else account_id,
                    environment=body.get('view',body.get('environment','PAPER')) if real else 'PAPER', request_id=body.get('request_id'),
                    **({'paper_epoch': body['paper_epoch']} if not real and 'paper_epoch' in body else {}))

    def close(self):
        self.stop.set()
        for thread in self.threads.values():
            thread.join(timeout=6)
        for reader in self.readers.values():
            reader.close()
        for client in self.clients.values():
            client.close()
