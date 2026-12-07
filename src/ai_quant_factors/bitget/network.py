"""Use the same host proxy policy for HTTP and public WebSocket transports."""
from ipaddress import ip_address
from urllib.parse import unquote, urlsplit
from urllib.request import getproxies, proxy_bypass


def websocket_options(url):
    target=urlsplit(url)
    host=target.hostname or ''
    try:
        local=ip_address(host).is_loopback
    except ValueError:
        local=host.lower()=='localhost'
    if local or proxy_bypass(host):
        return {'http_no_proxy':[host]}
    proxies=getproxies()  # Includes Windows Internet Settings, unlike websocket-client.
    raw=proxies.get('https' if target.scheme=='wss' else 'http') or proxies.get('all')
    if not raw:
        return {}
    proxy=urlsplit(raw if '://' in raw else 'http://'+raw)
    if proxy.scheme not in {'http','socks4','socks4a','socks5','socks5h'} or not proxy.hostname:
        raise ValueError('不支持的公共行情代理配置')
    result=dict(http_proxy_host=proxy.hostname,http_proxy_port=proxy.port or 80,proxy_type=proxy.scheme)
    if proxy.username is not None:
        result['http_proxy_auth']=(unquote(proxy.username),unquote(proxy.password or ''))
    return result
