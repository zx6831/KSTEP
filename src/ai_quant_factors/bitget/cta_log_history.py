"""Replayable native CTA log cache; independent caches for PAPER and REAL."""
from copy import deepcopy
import hashlib
import json

from vnpy.event import Event

EVENT_CTA_LOG_HISTORY = 'eCtaLogHistory'


class CtaLogHistory:
    def __init__(self, session, events, view):
        self.session, self.events, self.view = session, events, view
        self.rows = []
        self._last_raw = None
        self._fingerprint = None
        self.account = None

    def update(self, snapshot):
        state = snapshot if self.view == 'PAPER' else snapshot.get('real_account', {})
        account = state.get('account_id','SIM') if self.view == 'PAPER' else state.get('account_id')
        error = state.get('cta_log_error') or snapshot.get('cta_log_error', '')
        legacy = self.view == 'REAL' and 'cta_logs' not in state
        raw_rows = (state.get('probe', {}).get('events', []) if legacy
                    else state.get('cta_logs', state.get('logs', [])))
        if (not legacy and raw_rows is self._last_raw and self._fingerprint is not None
                and self._fingerprint[:3] == (account, error, len(raw_rows))):
            return

        rows = raw_rows
        if legacy:
            # Compatibility with older servers, preserving original event time.
            rows = [dict(id='probe:' + str(e['event_id']), time=e['time'],
                source='BITGET', strategy='real_minute_order_probe', symbol=e.get('symbol', ''),
                message=e['kind'] + ' · ' + str(e.get('message') or e.get('error') or e.get('phase') or e.get('case') or ''))
                for e in raw_rows]
        fingerprint = (account, error, len(rows),
                       _signature(rows[0]) if rows else None,
                       _signature(rows[-1]) if rows else None)
        # Compare metadata too when IDs, times and messages match.
        unchanged = (fingerprint == self._fingerprint
                     and all(_signature(row) == _signature(old) and row == old
                             for row, old in zip(rows, self.rows)))
        if not unchanged:
            reset = self.account is not None and self.account != account
            self.rows = deepcopy(rows)
            self.account = account
        self._fingerprint = fingerprint
        self._last_raw = None if legacy else raw_rows
        if not unchanged:
            self.events.put(Event(EVENT_CTA_LOG_HISTORY, dict(logs=self.rows, reset=reset, error=error)))

    def get(self):
        return deepcopy(self.rows)

    def page(self, before=None, *, strategy=None, symbol=None):
        scope = {key: value for key, value in {'strategy': strategy, 'symbol': symbol}.items() if value}
        return self.session.query('cta.logs', view=self.view, before=before, limit=200, **scope)


def _signature(row):
    return row.get('id'), row.get('time'), row.get('message')


def log_identity(row):
    return str(row.get('id') or hashlib.sha256(json.dumps(row, sort_keys=True,
        ensure_ascii=False, default=str).encode()).hexdigest())
