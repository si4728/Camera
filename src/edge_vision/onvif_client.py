"""Read-only ONVIF device/Media/Media2 client and bounded WS-Discovery."""
import base64
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import os
import socket
import time
import uuid
import xml.etree.ElementTree as ET
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPPasswordMgrWithDefaultRealm, HTTPDigestAuthHandler, HTTPRedirectHandler, ProxyHandler

from .connection_config import validate_url, public_url

SOAP = "http://www.w3.org/2003/05/soap-envelope"
DEVICE = "http://www.onvif.org/ver10/device/wsdl"
MEDIA = "http://www.onvif.org/ver10/media/wsdl"
MEDIA2 = "http://www.onvif.org/ver20/media/wsdl"
SCHEMA = "http://www.onvif.org/ver10/schema"
WSSE = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"
WSU = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd"
MAX_XML_BYTES = 2 * 1024 * 1024


class OnvifError(ConnectionError):
    """Public error codes contain no request URL, credentials or device response."""


def parse_xml(data):
    if len(data) > MAX_XML_BYTES or b"\x00" in data or b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
        raise OnvifError("invalid_xml")
    try:
        return ET.fromstring(data)
    except ET.ParseError:
        raise OnvifError("invalid_xml") from None


def text(element, name, default=""):
    value = element.find(f".//{{*}}{name}")
    return value.text.strip() if value is not None and value.text else default


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise OnvifError("redirect_rejected")


@dataclass(frozen=True)
class MediaProfile:
    token: str
    name: str
    uri: str
    encoding: str
    width: int
    height: int
    fps: float
    service: str
    source_token: str = ""

    def public(self):
        return {**asdict(self), "uri": public_url(self.uri)}


class OnvifClient:
    def __init__(self, device_url, credentials=None, timeout=5.0, *, exchange=None, budget_seconds=30.0):
        validate_url(device_url, {"http", "https"})
        self.device_url = device_url
        self.credentials = credentials
        self.timeout = timeout
        self.deadline = time.monotonic() + budget_seconds
        self.exchange = exchange or self._exchange
        self.profile_errors = []

    def _exchange(self, url, action, payload):
        manager = HTTPPasswordMgrWithDefaultRealm()
        if self.credentials:
            manager.add_password(None, url, *self.credentials)
        opener = build_opener(ProxyHandler({}), NoRedirect(), HTTPDigestAuthHandler(manager))
        request = Request(url, data=payload, headers={
            "Content-Type": f'application/soap+xml; charset=utf-8; action="{action}"',
            "SOAPAction": f'"{action}"',
        })
        try:
            with opener.open(request, timeout=min(self.timeout, max(.001, self.deadline-time.monotonic()))) as response:
                return self._read_response(response)
        except HTTPError as exc:
            with exc:
                if exc.code in (401, 403):
                    raise OnvifError("authentication_failed") from None
                body = self._read_response(exc)
            if body:
                return body  # SOAP faults are often returned with HTTP 400/500.
            raise OnvifError("http_error") from None
        except (URLError, OSError):
            raise OnvifError("connection_failed") from None

    def _read_response(self, response):
        chunks, count = [], 0
        while count <= MAX_XML_BYTES:
            remaining = self.deadline-time.monotonic()
            if remaining <= 0:
                raise OnvifError("attempt_timeout")
            try:
                response.fp.raw._sock.settimeout(min(self.timeout, remaining))
            except AttributeError:
                pass
            chunk = getattr(response, "read1", response.read)(min(65536, MAX_XML_BYTES+1-count))
            if not chunk:
                break
            chunks.append(chunk)
            count += len(chunk)
        return b"".join(chunks)

    def _call(self, url, namespace, operation, build=None):
        if time.monotonic() >= self.deadline:
            raise OnvifError("attempt_timeout")
        self._check_endpoint(url)
        envelope = ET.Element(f"{{{SOAP}}}Envelope")
        header = ET.SubElement(envelope, f"{{{SOAP}}}Header")
        addressing = "http://www.w3.org/2005/08/addressing"
        ET.SubElement(header, f"{{{addressing}}}Action").text = f"{namespace}/{operation}"
        ET.SubElement(header, f"{{{addressing}}}To").text = url
        ET.SubElement(header, f"{{{addressing}}}MessageID").text = "urn:uuid:" + str(uuid.uuid4())
        if self.credentials:
            username, password = self.credentials
            nonce = os.urandom(16)
            created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            digest = base64.b64encode(hashlib.sha1(nonce + created.encode() + password.encode()).digest()).decode()
            security = ET.SubElement(header, f"{{{WSSE}}}Security")
            token = ET.SubElement(security, f"{{{WSSE}}}UsernameToken")
            ET.SubElement(token, f"{{{WSSE}}}Username").text = username
            ET.SubElement(token, f"{{{WSSE}}}Password", Type="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordDigest").text = digest
            ET.SubElement(token, f"{{{WSSE}}}Nonce", EncodingType="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary").text = base64.b64encode(nonce).decode()
            ET.SubElement(token, f"{{{WSU}}}Created").text = created
        body = ET.SubElement(envelope, f"{{{SOAP}}}Body")
        node = ET.SubElement(body, f"{{{namespace}}}{operation}")
        if build:
            build(node)
        root = parse_xml(self.exchange(url, f"{namespace}/{operation}", ET.tostring(envelope, encoding="utf-8", xml_declaration=True)))
        fault = root.find(f".//{{{SOAP}}}Fault")
        if fault is not None:
            auth = any("NotAuthorized" in (v.text or "") or "FailedAuthentication" in (v.text or "") for v in fault.iter())
            raise OnvifError("authentication_failed" if auth else "soap_fault")
        if root.find(f".//{{{namespace}}}{operation}Response") is None:
            raise OnvifError("unexpected_response")
        return root

    def _check_endpoint(self, url):
        validate_url(url, {"http", "https"})
        original, target = urlsplit(self.device_url), urlsplit(url)
        if original.hostname != target.hostname or target.username is not None:
            raise OnvifError("device_endpoint_host_mismatch")
        if original.scheme == "https" and target.scheme != "https":
            raise OnvifError("encrypted_endpoint_downgrade")

    def services(self):
        services = []
        try:
            root = self._call(self.device_url, DEVICE, "GetServices", lambda n: ET.SubElement(n, f"{{{DEVICE}}}IncludeCapability").__setattr__("text", "false"))
            for service in root.findall(".//{*}Service")[:16]:
                ns, url = text(service, "Namespace"), text(service, "XAddr")
                if ns in (MEDIA, MEDIA2):
                    self._check_endpoint(url)
                    services.append((ns, url))
        except OnvifError as exc:
            if str(exc) != "soap_fault":
                raise
        if not services:
            root = self._call(self.device_url, DEVICE, "GetCapabilities", lambda n: ET.SubElement(n, f"{{{DEVICE}}}Category").__setattr__("text", "Media"))
            for media in root.findall(".//{*}Media"):
                url = text(media, "XAddr")
                if url:
                    self._check_endpoint(url)
                    services.append((MEDIA, url))
        if not services:
            raise OnvifError("media_service_unavailable")
        return sorted(set(services), key=lambda v: v[0] != MEDIA2)

    def profiles(self):
        results, self.profile_errors = [], []
        for namespace, url in self.services():
            try:
                def filters(node):
                    if namespace == MEDIA2:
                        ET.SubElement(node, f"{{{namespace}}}Type").text = "All"
                root = self._call(url, namespace, "GetProfiles", filters)
                for profile in root.findall(".//{*}Profiles")[:32]:
                    token = profile.get("token")
                    if not token:
                        continue
                    try:
                        def request(node):
                            if namespace == MEDIA:
                                setup = ET.SubElement(node, f"{{{namespace}}}StreamSetup")
                                ET.SubElement(setup, f"{{{SCHEMA}}}Stream").text = "RTP-Unicast"
                                transport = ET.SubElement(setup, f"{{{SCHEMA}}}Transport")
                                ET.SubElement(transport, f"{{{SCHEMA}}}Protocol").text = "RTSP"
                            else:
                                ET.SubElement(node, f"{{{namespace}}}Protocol").text = "RtspUnicast"
                            ET.SubElement(node, f"{{{namespace}}}ProfileToken").text = token
                        uri = text(self._call(url, namespace, "GetStreamUri", request), "Uri")
                        validate_url(uri)
                        if urlsplit(uri).hostname != urlsplit(self.device_url).hostname:
                            raise OnvifError("stream_host_mismatch")
                        def number(name, convert):
                            try:
                                return convert(text(profile, name, "0"))
                            except ValueError:
                                return convert(0)
                        results.append(MediaProfile(token, text(profile, "Name", token), uri,
                            text(profile, "Encoding"), number("Width", int), number("Height", int),
                            number("FrameRateLimit", float), "Media2" if namespace == MEDIA2 else "Media", text(profile, "SourceToken")))
                    except (OnvifError, ValueError) as exc:
                        self.profile_errors.append(str(exc) if isinstance(exc, OnvifError) else "invalid_profile")
            except OnvifError as exc:
                self.profile_errors.append(str(exc))
                if str(exc) == "authentication_failed":
                    raise
        if not results:
            raise OnvifError("no_usable_profiles")
        # Prefer a small H.264 stream for CPU analysis, then other available codecs.
        return sorted(results, key=lambda p: (p.encoding.upper() not in ("H264", "H.264"), p.width * p.height or 10**9))


def discover_devices(timeout=2.0, interface="0.0.0.0", *, socket_factory=socket.socket):
    if not isinstance(timeout, (int, float)) or not 0 < timeout <= 10:
        raise ValueError("discovery timeout must be within (0, 10]")
    socket.inet_aton(interface)
    addressing = "http://schemas.xmlsoap.org/ws/2004/08/addressing"
    discovery = "http://schemas.xmlsoap.org/ws/2005/04/discovery"
    message_id = "urn:uuid:" + str(uuid.uuid4())
    probe = f'''<s:Envelope xmlns:s="{SOAP}" xmlns:a="{addressing}" xmlns:d="{discovery}" xmlns:dn="http://www.onvif.org/ver10/network/wsdl"><s:Header><a:MessageID>{message_id}</a:MessageID><a:To>urn:schemas-xmlsoap-org:ws:2005:04:discovery</a:To><a:Action>{discovery}/Probe</a:Action></s:Header><s:Body><d:Probe><d:Types>dn:NetworkVideoTransmitter</d:Types></d:Probe></s:Body></s:Envelope>'''.encode()
    devices = {}
    with socket_factory(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as conn:
        conn.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
        if interface != "0.0.0.0":
            conn.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(interface))
        conn.bind((interface, 0))
        conn.sendto(probe, ("239.255.255.250", 3702))
        deadline = time.monotonic() + timeout
        while len(devices) < 128 and time.monotonic() < deadline:
            conn.settimeout(max(.001, deadline - time.monotonic()))
            try:
                data, peer = conn.recvfrom(65535)
            except socket.timeout:
                break
            try:
                root = parse_xml(data)
                if text(root, "RelatesTo") != message_id:
                    continue
                for match in root.findall(".//{*}ProbeMatch"):
                    for url in text(match, "XAddrs").split()[:8]:
                        validate_url(url, {"http", "https"})
                        if urlsplit(url).hostname != peer[0]:
                            continue
                        safe = public_url(url)
                        devices[safe] = {"device_url": safe, "endpoint_id": text(match, "Address"), "scopes": text(match, "Scopes")[:2048]}
            except (OnvifError, ValueError):
                continue
    return list(devices.values())
