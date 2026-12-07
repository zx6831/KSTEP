"""Native process/ledger acceptance with synthetic prices and isolated data only."""
import os
import signal
import time
from uuid import uuid4

import requests

from test_paper_server import RunningServer, eventually
from ai_quant_factors.bitget.paper_accounts import project_account


def test_parallel_account_native_fills_configuration_and_worker_isolation(tmp_path):
    server = RunningServer(tmp_path)
    def current(owner):
        return project_account(server.snapshot(), owner)
    def post(path, body):
        response = requests.post(server.url + path, headers=server.headers, json=body, timeout=10)
        response.raise_for_status()
        return response.json()
    def command(owner, action, name=None, **extra):
        state = current(owner)
        version = state['registry_version'] if action == 'strategy.create' else state['position_version']
        if action.startswith('strategy.') and action != 'strategy.create':
            version = next(row['version'] for row in state['strategies'] if row['name'] == name)
        body = dict(action=action, command_id=uuid4().hex, expected_version=version, strategy_id=name,
            server_id=state['server_id'], engine_epoch=state['engine_epoch'], paper_epoch=state['paper_epoch'],
            account_id=owner, environment='PAPER', view='PAPER', expires_at=time.time() + 60, **extra)
        result = post('/v1/commands', body)
        def completed():
            response = requests.get(server.url + '/v1/commands/' + body['command_id'],
                params={'paper_account': owner}, headers=server.headers, timeout=5)
            response.raise_for_status()
            record = response.json()
            return record if record['state'] not in {'accepted', 'running'} else None
        if result['state'] in {'accepted', 'running'}:
            result = eventually(completed)
        assert result['state'] == 'succeeded', result
        versions=result.get('result',{}).get('result_version',{})
        eventually(lambda: current(owner)['registry_version']>=versions.get('registry_version',0)
            and current(owner)['position_version']>=versions.get('position_version',0)
            and all(any(row['name']==key and row['version']>=value for row in current(owner)['strategies'])
                    for key,value in versions.get('strategies',{}).items()))
        return result
    try:
        one = eventually(lambda: current('SIM') if current('SIM')['market_fresh'] else None)
        create = dict(action='paper.account.create', request_id=uuid4().hex, name='模拟账户2', balance=100,
            server_id=one['server_id'], engine_epoch=one['engine_epoch'], paper_epoch=one['paper_epoch'],
            account_id='SIM', environment='PAPER', view='PAPER', expires_at=time.time() + 60)
        account = post('/v1/commands', create)['account']
        assert post('/v1/commands', create)['account']['id'] == account['id'] == 'SIM_2'
        two = eventually(lambda: current('SIM_2') if current('SIM_2')['market_fresh'] else None, 40)
        assert one['core_pid'] != two['core_pid']
        assert two['account']['equity'] == 100 and two['fills'] == [] and two['positions'] == []
        assert two['private_access'] == one['private_access'] == 'DISABLED'
        parameters = dict(hold_seconds=1, flat_seconds=1, max_round_trips=1)
        command('SIM', 'strategy.create', 'same_name', class_name='PaperHeartbeatStrategy', parameters=parameters)
        command('SIM', 'strategy.init', 'same_name')
        command('SIM', 'strategy.start', 'same_name')
        eventually(lambda: current('SIM') if len(current('SIM')['fills']) == 2 and not current('SIM')['positions'] else None)
        command('SIM', 'strategy.stop', 'same_name')
        assert current('SIM_2')['account']['equity'] == 100
        assert current('SIM_2')['positions'] == [] and current('SIM_2')['fills'] == []
        first_equity = current('SIM')['account']['equity']
        command('SIM_2', 'account.configure', values=dict(balance=200, fee_rate=.001, slippage=0, interval=1, reset=False), confirmed=False)
        eventually(lambda: current('SIM_2')['account']['equity'] == 200)
        assert current('SIM')['account']['equity'] == first_equity
        command('SIM_2', 'strategy.create', 'same_name', class_name='PaperHeartbeatStrategy', parameters=parameters)
        command('SIM_2', 'strategy.init', 'same_name')
        command('SIM_2', 'strategy.start', 'same_name')
        eventually(lambda: current('SIM_2') if len(current('SIM_2')['fills']) == 2 and not current('SIM_2')['positions'] else None)
        command('SIM_2', 'strategy.stop', 'same_name')
        assert len(current('SIM')['fills']) == 2
        second_equity = current('SIM_2')['account']['equity']
        before_one, before_two = current('SIM'), current('SIM_2')
        os.kill(before_one['core_pid'], signal.SIGTERM)
        restored_one = eventually(lambda: current('SIM') if current('SIM').get('core_pid') != before_one['core_pid']
            and current('SIM')['market_fresh'] else None, 40)
        assert current('SIM_2')['core_pid'] == before_two['core_pid']
        assert current('SIM_2')['account']['equity'] == second_equity
        assert restored_one['account']['equity'] == first_equity
        import psutil
        def find_pool(excluding=None):
            for child in psutil.Process(server.process.pid).children():
                try:
                    args=child.cmdline()
                    if child.pid!=excluding and '--role' in args and args[args.index('--role')+1]=='pool':
                        return child
                except psutil.NoSuchProcess:
                    continue
            return None
        pool = find_pool()
        assert pool is not None
        pool.kill()
        eventually(lambda: find_pool(pool.pid), 20)
        assert current('SIM_2')['core_pid'] == before_two['core_pid']
        api_pid = requests.get(server.url + '/health/live', timeout=5).json()['api_pid']
        os.kill(api_pid, signal.SIGTERM)
        after = eventually(lambda: server.snapshot() if current('SIM_2')['market_fresh'] else None, 30)
        assert after['paper_snapshots']['SIM_2']['core_pid'] == before_two['core_pid']
        assert after['paper_snapshots']['SIM_2']['account']['equity'] == second_equity
        assert after['paper_snapshots']['SIM_2']['fills'] == current('SIM_2')['fills']
        assert (tmp_path / 'paper_accounts/SIM_2/.vntrader/paper_equity.json').is_file()
        assert (tmp_path / '.vntrader/paper_equity.json').is_file()
    finally:
        server.stop()
