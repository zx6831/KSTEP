"""Durable observed REAL equity, shared by server sampling and desktop history."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from math import isfinite

from .margin import optional_number
from .paper_ledger import account_time
from .real_accounting import decimal_amount


def unrealized_in_usdt(snapshot):
    amount = optional_number(snapshot.get("unrealized_usdt"))
    if amount is not None:
        return amount
    positions = snapshot.get("positions")
    if not isinstance(positions, list):
        return None
    if any(p.get("category") != "USDT-FUTURES" or p.get("margin_coin") != "USDT" for p in positions):
        return None
    values = [optional_number(p.get("pnl")) for p in positions]
    return sum(values) if None not in values else None


class RealEquityHistory:
    def __init__(self, identity, path):
        self.identity = identity
        self.path = path
        self.received = 0
        self.schema_ready = False

    def _ensure_schema(self, db):
        db.execute("""CREATE TABLE IF NOT EXISTS equity (
            account TEXT, day TEXT, received REAL, value REAL, PRIMARY KEY(account, day)
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS equity_detail (
            account TEXT, day TEXT, received REAL, unrealized REAL, first_received REAL,
            first_value REAL, first_unrealized REAL, PRIMARY KEY(account, day)
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS account_baseline (
            account TEXT PRIMARY KEY, start_ms INTEGER NOT NULL, start_unrealized_known INTEGER NOT NULL DEFAULT 0
        )""")
        columns = {row[1] for row in db.execute("PRAGMA table_info(account_baseline)")}
        if "start_unrealized_known" not in columns:
            db.execute("ALTER TABLE account_baseline ADD COLUMN start_unrealized_known INTEGER NOT NULL DEFAULT 0")
        db.execute("""CREATE TABLE IF NOT EXISTS equity_exact (
            account TEXT, day TEXT, received REAL, equity TEXT, unrealized TEXT, PRIMARY KEY(account,day)
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS equity_reconstruction (
            account TEXT, day TEXT, document TEXT NOT NULL, PRIMARY KEY(account,day)
        )""")
        self.schema_ready = True

    def save_reconstruction(self, rows):
        documents = []
        for day, row in rows.items():
            stamp = datetime.fromisoformat(row['sample_time'])
            if (stamp.utcoffset() is None or account_time(stamp).date().isoformat() != day
                    or row.get('source') != 'reconstructed_mark'
                    or decimal_amount(row.get('equity_raw')) is None):
                raise ValueError('历史复算记录无效')
            documents.append((self.identity, day, json.dumps(row, allow_nan=False)))
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            self._ensure_schema(db)
            db.executemany('INSERT OR REPLACE INTO equity_reconstruction VALUES (?,?,?)', documents)
            # Keep numeric rows available to clients already running the previous reader.
            for day, row in rows.items():
                received = datetime.fromisoformat(row['sample_time']).timestamp()
                written = db.execute('''INSERT INTO equity VALUES (?,?,?,?)
                    ON CONFLICT(account,day) DO UPDATE SET received=excluded.received,value=excluded.value
                    WHERE excluded.received > equity.received''',
                    (self.identity, day, received, row['equity']))
                if written.rowcount:
                    db.execute('INSERT OR REPLACE INTO equity_exact VALUES (?,?,?,?,?)',
                               (self.identity, day, received, row['equity_raw'], row['sample_unrealized_raw']))
                    db.execute('''INSERT INTO equity_detail VALUES (?,?,?,?,?,?,?)
                        ON CONFLICT(account,day) DO UPDATE SET received=excluded.received,unrealized=excluded.unrealized''',
                        (self.identity, day, received, row['sample_unrealized'], received, row['equity'], row['sample_unrealized']))

    def read(self, snapshot, *, record=True):
        with closing(sqlite3.connect(self.path, timeout=0.1)) as db, db:
            if not self.schema_ready:
                self._ensure_schema(db)
            value = snapshot.get("equity")
            received = optional_number(snapshot.get("received")) or 0
            updated = (record and snapshot.get("identity") == self.identity and snapshot.get("fresh")
                       and received > self.received and isinstance(value, (int, float)) and isfinite(value))
            if updated:
                day = account_time(datetime.fromtimestamp(received, timezone.utc)).date().isoformat()
                positions = snapshot.get("positions")
                starts = [optional_number(position.get("created_ms")) for position in (positions if isinstance(positions, list) else [])
                          if isinstance(position, dict)]
                if snapshot.get("position_history_status") == "READY":
                    starts.extend(optional_number(row.get("createdTime")) for row in snapshot.get("closed_positions", [])
                                  if isinstance(row, dict))
                starts = [int(stamp) for stamp in starts if stamp is not None and stamp >= 1_000_000_000_000]
                db.execute("BEGIN IMMEDIATE")
                first_row = db.execute("SELECT received FROM equity WHERE account=? ORDER BY day LIMIT 1",
                                       (self.identity,)).fetchone()
                baseline_ms = min(starts) if starts else int((first_row[0] if first_row else received) * 1000)
                opening_equity = decimal_amount(value)
                opening_unrealized = decimal_amount(unrealized_in_usdt(snapshot))
                baseline_unrealized_known = (
                    opening_equity == decimal_amount(100) and opening_unrealized == decimal_amount(0))
                db.execute("INSERT OR IGNORE INTO account_baseline (account,start_ms,start_unrealized_known) VALUES (?, ?, ?)",
                           (self.identity, baseline_ms, int(baseline_unrealized_known)))
                db.execute("UPDATE account_baseline SET start_ms=MIN(start_ms,?) WHERE account=?",
                           (baseline_ms,self.identity))
                previous = db.execute("SELECT received, value FROM equity WHERE account=? AND day=?",
                                      (self.identity, day)).fetchone()
                written = db.execute("""INSERT INTO equity (account, day, received, value) VALUES (?, ?, ?, ?)
                    ON CONFLICT(account, day) DO UPDATE SET received=excluded.received, value=excluded.value
                    WHERE excluded.received > equity.received""", (self.identity, day, received, value))
                if written.rowcount:
                    exact_equity = decimal_amount(snapshot.get("equity_raw"))
                    exact_unrealized = decimal_amount(snapshot.get("unrealized_usdt_raw"))
                    db.execute("INSERT OR REPLACE INTO equity_exact VALUES (?,?,?,?,?)",
                               (self.identity,day,received,str(exact_equity) if exact_equity is not None else str(value),
                                str(exact_unrealized) if exact_unrealized is not None else None))
                    floating = unrealized_in_usdt(snapshot)
                    first_received, first_equity = previous or (received, value)
                    db.execute("""INSERT INTO equity_detail VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(account, day) DO UPDATE SET
                            received=excluded.received, unrealized=excluded.unrealized""",
                        (self.identity, day, received, floating, first_received, first_equity,
                         floating if previous is None else None))
            exact_rows = {day: (stamp, equity, unrealized) for day, stamp, equity, unrealized in
                          db.execute("SELECT day,received,equity,unrealized FROM equity_exact WHERE account=?",(self.identity,))}
            rows = db.execute("""SELECT e.day, e.value, e.received,
                CASE WHEN d.received = e.received THEN d.unrealized END,
                COALESCE(d.first_value, e.value), COALESCE(d.first_received, e.received), d.first_unrealized,
                b.start_ms, COALESCE(b.start_unrealized_known,0)
                FROM equity AS e LEFT JOIN equity_detail AS d USING (account, day)
                LEFT JOIN account_baseline AS b USING (account)
                WHERE e.account=? ORDER BY e.day""", (self.identity,)).fetchall()
            reconstructed = db.execute('SELECT day,document FROM equity_reconstruction WHERE account=?',
                                       (self.identity,)).fetchall()
        if updated:
            self.received = received
        result = {day: {"equity": value, "sample_time": _sample_time(stamp), "sample_unrealized": floating,
                          "first_equity": first, "first_time": _sample_time(start), "first_unrealized": first_floating}
                | {"baseline_ms": baseline,"start_unrealized_known": bool(unrealized_known)}
                | ({"equity_raw": exact_rows[day][1],
                    "sample_unrealized_raw": exact_rows[day][2] if exact_rows[day][2] is not None else floating}
                   if day in exact_rows and exact_rows[day][0] == stamp else {})
                for day, value, stamp, floating, first, start, first_floating, baseline, unrealized_known in rows}
        for day, document in reconstructed:
            row = json.loads(document)
            if row['sample_time'] >= result.get(day, {}).get('sample_time', ''):
                result[day] = row
        return dict(sorted(result.items()))


def _sample_time(received):
    return account_time(datetime.fromtimestamp(received, timezone.utc)).isoformat()


