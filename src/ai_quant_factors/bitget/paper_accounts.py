"""Project one PAPER owner from a shared transport without merging its books."""
from copy import deepcopy


SHARED_MARKET_FIELDS = (
    'charts', 'bars', 'mini', 'ticker', 'tickers', 'asks', 'bids', 'symbols',
    'instrument_specs', 'templates', 'data_overview', 'archive_sync', 'market_connections',
)


def selected_account(snapshot):
    return snapshot.get('account_id') or 'SIM'


def project_account(snapshot, account_id='SIM'):
    accounts = snapshot.get('paper_snapshots')
    if not isinstance(accounts, dict):
        if account_id != 'SIM':
            raise ValueError('后台尚未提供此模拟账户')
        return snapshot
    if account_id not in accounts:
        raise ValueError('模拟账户不存在')
    result = deepcopy(accounts[account_id])
    for key in ('server_id', 'engine_epoch', 'engine_generation', 'snapshot_seq',
                'protocol_version', 'paper_accounts', 'paper_accounts_version', 'real_account'):
        if key in snapshot:
            result[key] = deepcopy(snapshot[key])
    for key in (*SHARED_MARKET_FIELDS, 'active_symbol'):
        if key in snapshot and (key not in result or
                                (key == 'symbols' and (not isinstance(result[key], list) or not result[key]))):
            result[key] = deepcopy(snapshot[key])
    result['account_id'] = account_id
    return result
