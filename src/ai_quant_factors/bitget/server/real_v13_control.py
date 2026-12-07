"""Account-bound control requests consumed by the sole V13 executor."""

import json
import sqlite3
import time
from contextlib import closing

TABLE = """CREATE TABLE IF NOT EXISTS control (
    id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL,
    desired TEXT NOT NULL CHECK(desired IN ('running','stopped')),
    request_id TEXT NOT NULL, requested_at REAL NOT NULL
)"""


def initialize(db, desired='running'):
    with db:
        db.execute(TABLE)
        db.execute("INSERT OR IGNORE INTO control VALUES (1,0,?,'',0)", (desired,))


def fetch(db):
    row = db.execute('SELECT revision,desired,request_id,requested_at FROM control WHERE id=1').fetchone()
    return dict(zip(('revision', 'desired', 'request_id', 'requested_at'), row, strict=True)) if row else None


def read(root, *, strategy='v13'):
    path = root / f'real_{strategy}.sqlite'
    if not path.is_file():
        return None
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=.2)) as db:
            return fetch(db)
    except sqlite3.OperationalError:
        return None


def change(root, account_id, verb, revision, request_id, *, strategy='v13'):
    if verb not in {'start', 'stop'} or type(revision) is not int or revision < 0:
        raise ValueError('托管控制参数无效')
    if not isinstance(request_id, str) or not 8 <= len(request_id) <= 64:
        raise ValueError('托管控制请求编号无效')
    desired = 'running' if verb == 'start' else 'stopped'
    path = (root / f'real_{strategy}.sqlite').resolve()
    with closing(sqlite3.connect(path.as_uri() + '?mode=rw', uri=True, timeout=2, isolation_level='IMMEDIATE')) as db, db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT document FROM state WHERE id=1').fetchone()
        state = json.loads(row[0]) if row else {}
        if state.get('binding', {}).get('account_id') != account_id or state.get('live') is not True:
            raise ValueError('实盘 V13 账户未匹配')
        current = fetch(db)
        if not current:
            raise ValueError('实盘 V13 托管控制尚未就绪')
        if current['request_id'] == request_id:
            if current['desired'] != desired:
                raise ValueError('托管控制请求身份冲突')
            return current
        if current['revision'] != revision:
            raise ValueError('托管状态已变化，请刷新后再操作')
        if verb == 'start' and (state.get('pending') or state.get('fault') or state.get('earn_op')):
            raise ValueError('请先核对实盘 V13 的未决委托、理财赎回或故障')
        if verb == 'start' and current['desired'] == 'stopped' and state.get('control_revision', 0) != revision:
            raise ValueError('等待实盘 V13 确认停止请求')
        if current['desired'] == desired and (verb == 'stop' or state.get('can_open')):
            return current
        db.execute('UPDATE control SET revision=?,desired=?,request_id=?,requested_at=? WHERE id=1',
                   (revision + 1, desired, request_id, time.time()))
        return fetch(db)
