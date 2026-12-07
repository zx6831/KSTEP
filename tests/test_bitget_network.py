from ai_quant_factors.bitget.network import websocket_options


def test_windows_system_proxy_is_used_for_public_websocket(monkeypatch):
    monkeypatch.setattr('ai_quant_factors.bitget.network.getproxies',lambda:{'https':'http://127.0.0.1:7890'})
    monkeypatch.setattr('ai_quant_factors.bitget.network.proxy_bypass',lambda host:False)
    result=websocket_options('wss://ws.bitget.com/v3/ws/public')
    assert result['http_proxy_host']=='127.0.0.1'
    assert result['http_proxy_port']==7890
    assert result['proxy_type']=='http'


def test_no_proxy_and_loopback_do_not_use_external_proxy(monkeypatch):
    monkeypatch.setattr('ai_quant_factors.bitget.network.getproxies',lambda:{'https':'http://127.0.0.1:7890'})
    monkeypatch.setattr('ai_quant_factors.bitget.network.proxy_bypass',lambda host:host=='direct.example')
    assert 'http_proxy_host' not in websocket_options('wss://direct.example/ws')
    assert 'http_proxy_host' not in websocket_options('ws://127.0.0.1:8765/ws')
