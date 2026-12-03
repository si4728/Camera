"""Bounded, on-demand discovery of configured streams and local IPv4 services."""
from __future__ import annotations

import base64
import copy
from concurrent.futures import ThreadPoolExecutor, as_completed
import http.client
import ipaddress
import json
import os
import socket
import subprocess
import threading
from urllib.parse import unquote, urlsplit, urlunsplit

PORTS = (80, 443, 554, 8554, 8080, 8000, 84, 8899)
MAX_HOSTS = 512
TIMEOUT = 0.7
HTTP_VIDEO_PATHS = ("/live/video1.mjpg", "/video.mjpg", "/mjpg/video.mjpg")


def local_networks():
    """Read interface prefixes locally; never contact an Internet service."""
    interfaces = []
    try:
        if os.name == 'nt':
            command = ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
                       'Get-NetIPAddress -AddressFamily IPv4 | Select-Object IPAddress,PrefixLength | ConvertTo-Json -Compress']
            value = json.loads(subprocess.check_output(command, timeout=5, creationflags=0x08000000).decode('utf-8-sig'))
            for item in value if isinstance(value, list) else [value]:
                interfaces.append((item['IPAddress'], int(item['PrefixLength'])))
        else:
            value = json.loads(subprocess.check_output(['ip', '-j', '-4', 'address'], timeout=5))
            for item in value:
                interfaces.extend((a['local'], a['prefixlen']) for a in item.get('addr_info', []) if a['family'] == 'inet')
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        pass
    networks = set()
    for address, prefix in interfaces:
        try:
            ip = ipaddress.IPv4Address(address)
            if not private_lan(ip):
                continue
            # Automatic scans cover at most the local /24 of larger interfaces.
            networks.add(str(ipaddress.ip_network(f'{ip}/{max(prefix, 24)}', strict=False)))
        except ValueError:
            continue
    return sorted(networks)


def private_lan(address):
    return any(address in ipaddress.ip_network(n) for n in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))


def validate_networks(values):
    if not isinstance(values, list) or len(values) > 8:
        raise ValueError('대역은 CIDR 문자열 목록으로 최대 8개까지 입력하세요.')
    networks = []
    for value in values:
        if not isinstance(value, str):
            raise ValueError('IPv4 CIDR 문자열을 입력하세요.')
        try:
            net = ipaddress.ip_network(value, strict=False)
        except ValueError:
            raise ValueError('올바른 IPv4 CIDR을 입력하세요.') from None
        if net.version != 4 or net.prefixlen < 24 or not private_lan(net.network_address) or not private_lan(net.broadcast_address):
            raise ValueError('사설 IPv4 대역 /24 이하 범위만 지원합니다. 예: 192.168.0.0/24')
        networks.append(net)
    hosts = sorted({str(ip) for net in networks for ip in net.hosts()})
    if len(hosts) > MAX_HOSTS:
        raise ValueError(f'한 번에 최대 {MAX_HOSTS}개 주소까지 검사할 수 있습니다.')
    return hosts


def safe_url(url):
    parts = urlsplit(url)
    host = parts.hostname or ''
    if ':' in host:
        host = f'[{host}]'
    if parts.port:
        host += f':{parts.port}'
    # Query strings can also contain passwords/tokens. Never expose them.
    return urlunsplit((parts.scheme, host, parts.path, '', ''))


def inspect_url(url, source='network', camera_id=None):
    parts = urlsplit(url)
    result = dict(source=source, camera_id=camera_id, host=parts.hostname,
                  port=parts.port or (554 if parts.scheme == 'rtsp' else 443 if parts.scheme == 'https' else 80),
                  url=safe_url(url), protocol=parts.scheme.upper(), media='unknown',
                  status='unreachable', supported=False, detail='응답 없음')
    timeout = 3.0 if source == 'config' else TIMEOUT
    try:
        if parts.scheme == 'rtsp':
            with socket.create_connection((parts.hostname, result['port']), timeout=timeout) as conn:
                # Probe protocol only: do not PLAY, record or guess stream paths.
                request = f'OPTIONS {safe_url(url)} RTSP/1.0\r\nCSeq: 1\r\nUser-Agent: EdgeVision-Discovery\r\n\r\n'
                conn.sendall(request.encode('ascii', errors='replace'))
                response = conn.recv(2048).decode('ascii', errors='replace')
            if response.startswith('RTSP/'):
                code = response.split(' ', 2)[1]
                result.update(status='auth_required' if code in ('401', '403') else 'protocol_confirmed',
                              supported=True, detail='RTSP 응답 확인; 스트림 경로·디코딩 별도 확인 필요')
        elif parts.scheme in ('http', 'https'):
            cls = http.client.HTTPSConnection if parts.scheme == 'https' else http.client.HTTPConnection
            conn = cls(parts.hostname, result['port'], timeout=timeout)
            headers = {'User-Agent': 'EdgeVision-Discovery', 'Connection': 'close'}
            if parts.username is not None:
                credentials = f'{unquote(parts.username)}:{unquote(parts.password or "")}'
                headers['Authorization'] = 'Basic ' + base64.b64encode(credentials.encode()).decode('ascii')
            try:
                conn.request('GET', urlunsplit(('', '', parts.path or '/', parts.query, '')), headers=headers)
                response = conn.getresponse()
                content = response.getheader('Content-Type', '').lower()
                media = ('mjpeg' if 'multipart/x-mixed-replace' in content else
                         'jpeg' if 'image/jpeg' in content else
                         'mp4' if 'video/mp4' in content else
                         'hls' if 'mpegurl' in content else 'unknown')
                media_ok = media in ('mjpeg', 'jpeg') or (media == 'mp4' and parts.path.lower().endswith('.mp4'))
                status = ('auth_required' if response.status in (401, 403) else
                          'media_confirmed' if 200 <= response.status < 300 and media_ok else 'protocol_confirmed')
                result.update(status=status, supported=media_ok and 200 <= response.status < 300,
                              media=media, http_status=response.status,
                              detail='영상 형식 확인; 디코딩·연속 수신 미검증' if status == 'media_confirmed' else
                              '인증 필요; 영상 형식 미확인' if status == 'auth_required' else
                              'HTTP 응답 확인; 지원 영상 입력 여부 미확인')
            finally:
                conn.close()
        else:
            result.update(status='unsupported', detail='지원하지 않는 입력 프로토콜')
    except (OSError, ValueError, http.client.HTTPException):
        pass  # Exceptions can contain sensitive URLs; return a fixed message.
    return result


class VideoDiscovery:
    def __init__(self, camera_provider, network_provider=local_networks):
        self.camera_provider = camera_provider
        self.network_provider = network_provider
        self._lock = threading.Lock()
        self._state = dict(running=False, completed=0, total=0, results=[], error=None, networks=[])

    def snapshot(self):
        with self._lock:
            return copy.deepcopy(self._state)

    def start(self, networks):
        hosts = validate_networks(networks)
        cameras = list(self.camera_provider())
        if len(cameras) > 128:
            raise ValueError('설정 주소는 한 번에 최대 128개까지 검사할 수 있습니다.')
        config_hosts = {urlsplit(c.stream_url).hostname for c in cameras if c.stream_url}
        hosts = sorted(set(hosts) | {h for h in config_hosts if h})
        if len(hosts) > MAX_HOSTS:
            raise ValueError('Too many hosts including configured devices; narrow the scan range.')
        with self._lock:
            if self._state['running']:
                raise RuntimeError('이미 탐색 중입니다.')
            self._state = dict(running=True, completed=0, total=len(hosts) * len(PORTS) + len(cameras),
                               results=[], error=None, networks=list(networks))
        threading.Thread(target=self._run, args=(hosts, cameras), daemon=True, name='video-discovery').start()
        return self.snapshot()

    def _run(self, hosts, cameras):
        config_hosts = {urlsplit(c.stream_url).hostname: c.id for c in cameras if c.stream_url}
        def task(url, source, camera_id):
            row = inspect_url(url, source, camera_id)
            with self._lock:
                self._state['completed'] += 1
                if source == 'config' or row['status'] != 'unreachable':
                    self._state['results'].append(row)
            # Confirm common paths only after an HTTP service responds.
            if source != 'config' and row['protocol'] in ('HTTP', 'HTTPS') and row['status'] == 'protocol_confirmed':
                with self._lock:
                    self._state['total'] += len(HTTP_VIDEO_PATHS)
                for path in HTTP_VIDEO_PATHS:
                    candidate = inspect_url(url.rstrip('/') + path, source, camera_id)
                    with self._lock:
                        self._state['completed'] += 1
                        if candidate['status'] in ('media_confirmed', 'auth_required'):
                            self._state['results'].append(candidate)
        try:
            with ThreadPoolExecutor(max_workers=24, thread_name_prefix='video-probe') as pool:
                futures = [pool.submit(task, c.stream_url, 'config', c.id) for c in cameras if c.stream_url]
                # Disabled cameras with a pending empty URL need no network probe.
                with self._lock:
                    self._state['total'] -= sum(not c.stream_url for c in cameras)
                futures.extend(pool.submit(task, f'{"rtsp" if port in (554, 8554) else "https" if port == 443 else "http"}://{"[" + host + "]" if ":" in host else host}:{port}/',
                                           'config_host' if host in config_hosts else 'network', config_hosts.get(host)) for host in hosts for port in PORTS)
                for future in as_completed(futures):
                    future.result()
        except Exception:
            with self._lock:
                self._state['error'] = '탐색을 완료하지 못했습니다. 네트워크 및 설정을 확인하세요.'
        finally:
            with self._lock:
                self._state['running'] = False
