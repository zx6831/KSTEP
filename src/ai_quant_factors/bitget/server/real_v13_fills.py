"""Read confirmed hosted V13 orders from the executor's journal."""

import json
import sqlite3
from contextlib import closing
from decimal import Decimal, InvalidOperation
from threading import Lock


def positive(value):
    try:
        number = Decimal(str(value))
        return number if number.is_finite() and number > 0 else None
    except InvalidOperation:
        return None


def confirmed_fills(rows):
    pending = None
    fills = {}
    for kind, at, document in rows:
        data = json.loads(document)
        if kind == 'submitting':
            pending = data['pending']
            continue
        if kind in {'rejected', 'stopped_before_send'}:
            pending = None
            continue
        oid = data.get('client_oid')
        if not pending or oid != pending['payload']['clientOid']:
            continue
        intent, pending = pending, None
        if kind != 'filled' or oid in fills:
            continue
        order = intent['payload']
        previous, target = intent['previous'], intent['target']
        quantity = positive(data.get('qty'))
        if not quantity or quantity != positive(order['qty']) or previous == target:
            continue
        price = positive(data.get('avg_price'))
        fills[oid] = dict(id=oid, order_id=data.get('order_id'), confirmed_at=at, symbol=order['symbol'],
                          mode=order['marginMode'], side=order['posSide'], close=abs(target) < abs(previous),
                          quantity=float(quantity), price=float(price) if price is not None else None)
    return list(fills.values())


def fill_log(fill, *, strategy='V13'):
    action = ('平' if fill['close'] else '开') + ('多' if fill['side'] == 'long' else '空')
    price = f" @ {fill['price']:g} USDT" if fill['price'] is not None else ''
    unit = str(fill.get('symbol') or 'BTCUSDT').removesuffix('USDT') or 'UNIT'
    return dict(time=fill['confirmed_at'], strategy=strategy, level='INFO', source='BITGET',
                message=f"[{strategy}] {action}成交 · {fill['symbol']} · {fill['quantity']:g} {unit}{price}"
                        f" · 委托号 {fill['order_id'] or fill['id']}",
                id=f'real_{strategy.lower()}_fill:' + fill['id'], provenance=f'real_{strategy.lower()}_fill')


class RealV13FillHistory:
    def __init__(self, root, *, strategy='v13'):
        self.path = (root / f'real_{strategy}.sqlite').resolve()
        self.lock = Lock()
        self.version = None
        self.fills = []

    def read(self, account):
        if not account or not self.path.is_file():
            return None
        stat = self.path.stat()
        with self.lock, closing(sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True, timeout=.3)) as db:
            db.execute('BEGIN')
            row = db.execute('SELECT document FROM state WHERE id=1').fetchone()
            state = json.loads(row[0]) if row else {}
            if state.get('binding', {}).get('account_id') != account or state.get('live') is not True:
                return None
            last = db.execute("SELECT id FROM events WHERE kind='filled' ORDER BY id DESC LIMIT 1").fetchone()
            version = account, stat.st_dev, stat.st_ino, last
            if self.version != version:
                rows = db.execute("SELECT kind,at,document FROM events WHERE id<=? AND kind IN "
                                  "('submitting','filled','cancelled_no_fill','rejected','stopped_before_send') "
                                  "ORDER BY id", last).fetchall() if last else []
                self.fills = confirmed_fills(rows)
                self.version = version
            return self.fills
