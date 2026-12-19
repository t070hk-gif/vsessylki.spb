"""Resolve only the Telegram API transport address. TLS and Host stay unchanged."""
import ipaddress
import threading
import time
import requests
from urllib3.util import connection

_lock = threading.Lock()
_cached = '149.154.166.110'  # Bootstrap only. HTTPS verifies api.telegram.org.
_until = 0

def _refresh():
    global _cached, _until
    with _lock:
        if time.monotonic() >= _until:
            for endpoint in ('https://cloudflare-dns.com/dns-query','https://dns.google/resolve'):
                try:
                    r=requests.get(endpoint,params={'name':'api.telegram.org','type':'A'},
                                   headers={'Accept':'application/dns-json'},timeout=(3,4))
                    r.raise_for_status()
                    for item in r.json().get('Answer',[]):
                        if item.get('type')!=1:continue
                        ip=ipaddress.IPv4Address(item['data'])
                        if ip.is_global:
                            _cached=str(ip)
                            _until=time.monotonic()+max(1,min(300,int(item['TTL'])))
                            return _cached
                except (requests.RequestException,ValueError,TypeError,KeyError,AttributeError):
                    continue
            _until=time.monotonic()+30
        return _cached

_worker=None
def _address():
    global _worker
    if time.monotonic()>=_until and not (_worker and _worker.is_alive()):
        _worker=threading.Thread(target=_refresh,daemon=True)
        _worker.start()
    return _cached

def install():
    original=connection.create_connection
    if getattr(original,'telegram_dns',False):return
    def connect(address,*args,**kwargs):
        global _until
        if address==('api.telegram.org',443):
            ip=_address()
            if ip:
                try:return original((ip,443),*args,**kwargs)
                except OSError:_until=0
        return original(address,*args,**kwargs)
    connect.telegram_dns=True
    connection.create_connection=connect
