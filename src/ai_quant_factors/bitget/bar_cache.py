from pathlib import Path

import pandas as pd

from .gateway import api_symbol
from .market_storage import bars_path, default_bars, local_sync_bars


class ClosedBarCache:
    """Month-lazy lookup by closing time; never expose an unfinished bar."""
    def __init__(self, root=None, *, symbol='BTCUSDT'):
        sym = api_symbol(str(symbol).removesuffix('.GLOBAL'))
        if root is None:
            root = default_bars() if sym == 'BTCUSDT' else bars_path(sym)
            if root == bars_path(sym) and not root.exists():
                synced = local_sync_bars(sym)
                if synced.is_dir():
                    root = synced
        self.root = Path(root)
        self.months = {}
        self.revisions = {}
        self.hits = 0

    @classmethod
    def for_symbol(cls, symbol, root=None):
        return cls(root, symbol=symbol)

    def get(self, closing_time, minutes):
        closing = pd.Timestamp(closing_time)
        closing = closing.tz_localize('UTC') if closing.tzinfo is None else closing.tz_convert('UTC')
        start = closing - pd.Timedelta(minutes=minutes)
        key = (minutes, start.year, start.month)
        path = self.root / f'{minutes}m' / f'year={start.year}' / f'month={start.month:02d}' / 'data.parquet'
        try:
            stat = path.stat()
            revision = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
        except FileNotFoundError:
            revision = None
        if key not in self.months or self.revisions.get(key) != revision:
            self.months[key] = pd.read_parquet(path).set_index('datetime') if revision is not None else None
            self.revisions[key] = revision
        frame = self.months[key]
        if frame is None or start not in frame.index:
            return None
        row = frame.loc[start]
        if int(row.source_count) != minutes or not row.complete:
            return None
        self.hits += 1
        return closing.to_pydatetime(), float(row.high), float(row.low)
