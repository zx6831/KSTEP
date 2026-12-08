"""Immutable, fingerprinted Parquet input for isolated local research workers."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3

from .local_history import MINUTE, rows_to_bars

FIELDS=['timestamp_ms','open','high','low','close','base_volume','quote_turnover']


def file_sha(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):digest.update(chunk)
    return digest.hexdigest()


def prepare_snapshot(source,destination,expected_digest,stop=None,*,symbol=None):
    import pyarrow as pa
    import pyarrow.parquet as pq
    from .local_history import checked_stop
    destination=Path(destination);temporary=destination.with_suffix('.pending.parquet')
    digest=hashlib.sha256();count=0
    metadata={b'format':b'quant-research-1m-v1',b'data_sha256':expected_digest.encode()}
    if symbol is not None:
        from .gateway import api_symbol
        metadata.update({b'symbol':api_symbol(str(symbol).removesuffix('.GLOBAL')).encode(),
                         b'category':b'USDT-FUTURES'})
    schema=pa.schema([(FIELDS[0],pa.int64()),*[(n,pa.float64()) for n in FIELDS[1:]]],metadata=metadata)
    try:
        with closing(sqlite3.connect(Path(source).resolve().as_uri()+'?mode=ro',uri=True)) as db,pq.ParquetWriter(temporary,schema,compression='zstd') as writer:
            cursor=db.execute('SELECT '+','.join(FIELDS)+' FROM candles ORDER BY timestamp_ms')
            while True:
                checked_stop(stop);rows=cursor.fetchmany(65536)
                if not rows:break
                for row in rows:digest.update(json.dumps(row,separators=(',',':')).encode())
                columns=list(zip(*rows));table=pa.Table.from_arrays([pa.array(v,type=schema.field(i).type) for i,v in enumerate(columns)],schema=schema)
                writer.write_table(table);count+=len(rows)
        if digest.hexdigest()!=expected_digest:raise ValueError('Parquet源数据指纹不一致')
        os.replace(temporary,destination)
    finally:temporary.unlink(missing_ok=True)
    return dict(file=destination.name,sha256=file_sha(destination),data_sha256=expected_digest,rows=count,format='quant-research-1m-v1')


class ParquetHistory:
    def __init__(self,path):self.path=Path(path)
    def bars(self,start,end,interval='1m'):
        import pyarrow.parquet as pq
        if interval not in {'1m','1h'}:raise ValueError('仅支持1m/1h')
        step=MINUTE if interval=='1m' else 60*MINUTE
        if start%step or end%step:raise ValueError('周期边界未对齐')
        table=pq.read_table(self.path,columns=FIELDS,filters=[('timestamp_ms','>=',start),('timestamp_ms','<',end)])
        columns=[table.column(n).to_pylist() for n in FIELDS]
        return rows_to_bars(list(zip(*columns)),start,end,interval)


def open_history(folder,request):
    from .local_history import HistoryCache
    from .backtest_archive import DATASET_FILE
    if request.get('data_format')=='sqlite' or not request.get('frozen_parquet'):
        from .gateway import api_symbol
        spec=request.get('spec') or {}
        data=(request.get('manifest') or {}).get('data') or {}
        symbol=spec.get('symbol') or spec.get('vt_symbol') or data.get('symbol') or 'BTCUSDT'
        return HistoryCache(Path(folder)/DATASET_FILE,seed_paths=[],
                            symbol=api_symbol(str(symbol).removesuffix('.GLOBAL')))
    meta=request['frozen_parquet'];name=meta.get('file')
    if name!='dataset.parquet':raise ValueError('无效Parquet快照路径')
    path=Path(folder)/name
    if not path.is_file() or path.resolve().parent!=Path(folder).resolve():raise ValueError('无效Parquet快照路径')
    if file_sha(path)!=meta.get('sha256'):raise ValueError('Parquet文件指纹不一致')
    import pyarrow.parquet as pq
    schema=pq.read_schema(path);data_sha=request['manifest']['data']['sha256']
    if schema.names!=FIELDS or (schema.metadata or {}).get(b'data_sha256')!=data_sha.encode() or meta.get('data_sha256')!=data_sha:raise ValueError('Parquet源指纹不一致')
    if pq.read_metadata(path).num_rows!=meta.get('rows'):raise ValueError('Parquet快照行数不一致')
    return ParquetHistory(path)


def prepare_cached_snapshot(source,destination,expected_digest,cache_root,stop=None,max_bytes=512*1024*1024,*,symbol=None):
    """Reuse immutable content-addressed inputs; evict only rebuildable cache entries."""
    import re
    import shutil
    from .file_lock import exclusive_file_lock
    if not re.fullmatch(r'[a-f0-9]{64}',expected_digest):raise ValueError('Invalid source digest')
    cache_root=Path(cache_root);destination=Path(destination)
    cache_key=expected_digest
    if symbol is not None:
        from .gateway import api_symbol
        symbol=api_symbol(str(symbol).removesuffix('.GLOBAL'))
        cache_key=f'{expected_digest}-{symbol}'
    with exclusive_file_lock(cache_root/'.build.lock'):
        directory=cache_root/cache_key;directory.mkdir(exist_ok=True)
        cached=directory/'dataset.parquet';receipt=directory/'receipt.json';meta=None
        try:
            value=json.loads(receipt.read_text(encoding='utf-8'))
            open_history(directory,dict(frozen_parquet=value,manifest={'data':{'sha256':expected_digest}}))
            meta=value
        except (OSError,ValueError,KeyError,TypeError):pass
        hit=meta is not None
        if meta is None:
            meta=prepare_snapshot(source,cached,expected_digest,stop,symbol=symbol)
            pending=receipt.with_suffix('.pending.json');pending.write_text(json.dumps(meta),encoding='utf-8');os.replace(pending,receipt)
        if destination.exists():raise FileExistsError(str(destination))
        try:os.link(cached,destination)
        except OSError:shutil.copyfile(cached,destination)
        os.utime(cached,None)
        candidates=sorted(cache_root.glob('*/dataset.parquet'),key=lambda p:p.stat().st_mtime_ns)
        total=sum(p.stat().st_size for p in candidates)
        for path in candidates:
            if total<=max_bytes:break
            # Completed jobs retain their own immutable hardlink, even when the cache entry expires.
            size=path.stat().st_size;path.unlink();(path.parent/'receipt.json').unlink(missing_ok=True)
            path.parent.rmdir();total-=size
    return dict(meta,file=destination.name,cache_hit=hit)
