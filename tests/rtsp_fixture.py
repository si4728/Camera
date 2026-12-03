"""Small local H.264 RTP/RTSP camera fixture, TCP interleaved and UDP unicast."""
import base64
import re
import socket
import socketserver
import struct
import threading
import time


class RtspFixture:
    def __init__(self, annexb):
        nals = [v for v in re.split(b'\x00\x00\x00\x01|\x00\x00\x01', annexb) if v]
        sps = next(v for v in nals if v[0] & 31 == 7)
        pps = next(v for v in nals if v[0] & 31 == 8)
        stop = threading.Event()
        setups = []
        class Server(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True
        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                udp, transport = None, ''
                try:
                    while not stop.is_set():
                        line = self.rfile.readline(8192)
                        if not line:
                            return
                        parts = line.decode('ascii').strip().split(' ')
                        if len(parts) != 3:
                            return
                        method = parts[0]
                        headers = {}
                        while True:
                            line = self.rfile.readline(8192)
                            if line in (b'\r\n', b'\n', b''):
                                break
                            key, value = line.decode('ascii').split(':', 1)
                            headers[key.lower()] = value.strip()
                        body = b''
                        extra = 'Session: fixture\r\n'
                        if method == 'OPTIONS':
                            extra += 'Public: OPTIONS, DESCRIBE, SETUP, PLAY, TEARDOWN\r\n'
                        elif method == 'DESCRIBE':
                            body = (f'v=0\r\no=- 0 0 IN IP4 127.0.0.1\r\ns=Fixture\r\nc=IN IP4 127.0.0.1\r\nt=0 0\r\n'
                                f'a=control:*\r\nm=video 0 RTP/AVP 96\r\na=rtpmap:96 H264/90000\r\n'
                                f'a=fmtp:96 packetization-mode=1;profile-level-id={sps[1:4].hex()};sprop-parameter-sets={base64.b64encode(sps).decode()},{base64.b64encode(pps).decode()}\r\n'
                                'a=control:trackID=0\r\n').encode()
                            extra += f'Content-Type: application/sdp\r\nContent-Base: rtsp://127.0.0.1:{self.server.server_address[1]}/live/\r\n'
                        elif method == 'SETUP':
                            transport = headers['transport']
                            setups.append(transport)
                            if 'interleaved' not in transport:
                                client_port = int(re.search(r'client_port=(\d+)', transport).group(1))
                                udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                                udp.bind(('127.0.0.1', 0))
                                port = udp.getsockname()[1]
                                transport += f';server_port={port}-{port+1}'
                            extra += f'Transport: {transport}\r\n'
                        elif method == 'PLAY':
                            extra += 'Range: npt=0.000-\r\nRTP-Info: url=trackID=0;seq=1;rtptime=0\r\n'
                        message = f'RTSP/1.0 200 OK\r\nCSeq: {headers.get("cseq", "1")}\r\n{extra}Content-Length: {len(body)}\r\n\r\n'.encode()+body
                        self.connection.sendall(message)
                        if method == 'TEARDOWN':
                            return
                        if method != 'PLAY':
                            continue
                        sequence, timestamp = 1, 0
                        while not stop.is_set():
                            for nal in nals:
                                vcl = nal[0] & 31 in (1, 5)
                                if len(nal) <= 1200:
                                    packets = [nal]
                                else:
                                    fragments = [nal[i:i+1198] for i in range(1, len(nal), 1198)]
                                    packets = [bytes([(nal[0] & 0xe0) | 28, (nal[0] & 31) | (0x80 if i == 0 else 0) | (0x40 if i == len(fragments)-1 else 0)])+part for i, part in enumerate(fragments)]
                                for index, payload in enumerate(packets):
                                    marker = 0x80 if vcl and index == len(packets)-1 else 0
                                    packet = struct.pack('!BBHII', 0x80, 96 | marker, sequence % 65536, timestamp % 2**32, 1234)+payload
                                    if udp:
                                        udp.sendto(packet, (self.client_address[0], client_port))
                                    else:
                                        self.connection.sendall(b'$\x00'+struct.pack('!H', len(packet))+packet)
                                    sequence += 1
                                if vcl:
                                    timestamp += 9000
                                    if stop.wait(.1):
                                        return
                except (OSError, ValueError, UnicodeError):
                    pass
                finally:
                    if udp:
                        udp.close()
        self.server = Server(('127.0.0.1', 0), Handler)
        self.stop, self.setups = stop, setups
        self.url = f'rtsp://127.0.0.1:{self.server.server_address[1]}/live'
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)
