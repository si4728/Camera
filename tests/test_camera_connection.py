import base64
import hashlib
import os
from pathlib import Path
import socket
import io
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
import xml.etree.ElementTree as ET

from edge_vision.config import JsonConfigStore
from edge_vision.connection_config import ConnectionPolicy, StreamCandidate, public_url, with_credentials
from edge_vision.domain import CameraConfig
from edge_vision.onvif_client import OnvifClient, OnvifError, SOAP, DEVICE, MEDIA, MEDIA2, WSSE, WSU, discover_devices, parse_xml, text


def response(namespace, operation, body=""):
    return f'<s:Envelope xmlns:s="{SOAP}" xmlns:m="{namespace}"><s:Body><m:{operation}Response>{body}</m:{operation}Response></s:Body></s:Envelope>'.encode()


def fake_device(namespace=MEDIA2, fault_tokens=()):
    def exchange(url, action, payload):
        request = ET.fromstring(payload)
        operation = action.rsplit("/", 1)[1]
        if operation == "GetServices":
            return response(DEVICE, operation, f'<m:Service><m:Namespace>{namespace}</m:Namespace><m:XAddr>http://camera.test/media</m:XAddr></m:Service>')
        if operation == "GetProfiles":
            if namespace == MEDIA2:
                assert text(request, "Type") == "All"
            return response(namespace, operation, ''.join(
                f'<m:Profiles token="{token}"><m:Name>{token}</m:Name><m:VideoEncoderConfiguration><m:Encoding>{codec}</m:Encoding><m:Resolution><m:Width>{width}</m:Width><m:Height>360</m:Height></m:Resolution><m:RateControl><m:FrameRateLimit>15</m:FrameRateLimit></m:RateControl></m:VideoEncoderConfiguration></m:Profiles>'
                for token, codec, width in [('main', 'H265', 1920), ('sub', 'H264', 640)]))
        if operation == "GetStreamUri":
            token = text(request, "ProfileToken")
            assert text(request, "Protocol") == ("RtspUnicast" if namespace == MEDIA2 else "RTSP")
            if token in fault_tokens:
                raise OnvifError("soap_fault")
            return response(namespace, operation, f'<m:Uri>rtsp://camera.test/{token}?token=private</m:Uri>')
        raise AssertionError(operation)
    return exchange


class ConnectionPolicyTests(unittest.TestCase):
    def test_legacy_and_candidate_round_trip(self):
        legacy = CameraConfig('one', 'One', 'rtsp://camera.test/main')
        self.assertFalse(ConnectionPolicy.from_dict(legacy.connection).enabled)
        camera = CameraConfig('one', 'One', '', connection={
            'enabled': True, 'onvif_url': 'http://camera.test/onvif/device_service',
            'candidates': [{'url': 'rtsp://camera.test/sub', 'transport': 'udp'}]})
        with tempfile.TemporaryDirectory() as directory:
            store = JsonConfigStore(Path(directory)/'cameras.json')
            store.save_cameras([camera])
            self.assertEqual(store.load_cameras(), [camera])

    def test_rejects_invalid_policy(self):
        for value in ({'enabled': 1}, {'validation_frames': True}, {'read_timeout_seconds': float('nan')},
                      {'candidates': [{}]}, {'candidates': [{'url': 'file:///private'}]},
                      {'password_env': 'PW'}, {'username_env': 'bad-key', 'password_env': 'PW'},
                      {'onvif_url': 'http://user:pass@camera.test/device'}, {'unknown': 1}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ConnectionPolicy.from_dict(value)

    def test_env_credentials_are_required_encoded_and_never_public(self):
        policy = ConnectionPolicy.from_dict({'username_env': 'FIXTURE_USER', 'password_env': 'FIXTURE_PASSWORD'})
        with patch.dict(os.environ, {}, clear=True), self.assertRaisesRegex(ConnectionError, 'credential_environment_missing'):
            policy.credentials()
        with patch.dict(os.environ, {'FIXTURE_USER': 'user@name', 'FIXTURE_PASSWORD': 'a:b/?'}):
            url = with_credentials('rtsp://camera.test/live?secret=x', policy.credentials())
        self.assertIn('user%40name:a%3Ab%2F%3F@', url)
        self.assertEqual(public_url(url), 'rtsp://camera.test/live')

    def test_url_credential_reference_is_bound_to_exact_origin(self):
        policy = ConnectionPolicy.from_dict({'credential_url_env': 'FIXTURE_CAMERA_URL'})
        with patch.dict(os.environ, {'FIXTURE_CAMERA_URL': 'http://user:p%40ss@camera.test:84/live'}):
            self.assertEqual(policy.credentials('http://camera.test:84/other'), ('user', 'p@ss'))
            for target in ('http://other.test:84/live', 'http://camera.test:80/live', 'https://camera.test:84/live'):
                with self.assertRaisesRegex(ConnectionError, 'credential_origin_mismatch'):
                    policy.credentials(target)


class OnvifTests(unittest.TestCase):
    def test_onvif_total_budget_expires_before_another_request(self):
        client = OnvifClient('http://camera.test/device', exchange=Mock(), budget_seconds=.01)
        with patch('edge_vision.onvif_client.time.monotonic', return_value=client.deadline+1):
            with self.assertRaisesRegex(OnvifError, 'attempt_timeout'):
                client.profiles()
        client.exchange.assert_not_called()

    def test_rtsps_requires_certificate_verification_and_rtsp_timeout_option(self):
        from edge_vision.stream import FFmpegFrameSource
        source = FFmpegFrameSource(CameraConfig('cam', 'Cam', 'rtsps://camera.test/live'))
        probe = Mock(returncode=0, stdout=b'{"streams":[{"width":64,"height":48,"avg_frame_rate":"10/1","codec_name":"h264"}]}')
        process = Mock(); process.stdout = io.BytesIO(); process.poll.return_value = 0
        with patch('edge_vision.stream.subprocess.run', return_value=probe) as run, patch('edge_vision.stream.subprocess.Popen', return_value=process) as popen:
            try:
                source.open()
                for command in (run.call_args.args[0], popen.call_args.args[0]):
                    self.assertEqual(command[command.index('-tls_verify')+1], '1')
                    self.assertIn('-timeout', command)
                    self.assertNotIn('-rw_timeout', command)
            finally:
                source.close()

    def test_media1_and_media2_profiles_and_cpu_selection(self):
        for namespace in (MEDIA, MEDIA2):
            with self.subTest(namespace=namespace):
                profiles = OnvifClient('http://camera.test/device', exchange=fake_device(namespace)).profiles()
                self.assertEqual([p.token for p in profiles], ['sub', 'main'])
                self.assertEqual((profiles[0].width, profiles[0].fps), (640, 15))
                self.assertNotIn('private', str(profiles[0].public()))

    def test_partial_profile_failure_does_not_hide_working_substream(self):
        client = OnvifClient('http://camera.test/device', exchange=fake_device(fault_tokens=('main',)))
        self.assertEqual([p.token for p in client.profiles()], ['sub'])
        self.assertEqual(client.profile_errors, ['soap_fault'])

    def test_legacy_capabilities_fallback(self):
        original = fake_device(MEDIA)
        def exchange(url, action, payload):
            if action.endswith('/GetServices'):
                raise OnvifError('soap_fault')
            if action.endswith('/GetCapabilities'):
                return response(DEVICE, 'GetCapabilities', '<m:Capabilities><m:Media><m:XAddr>http://camera.test/media</m:XAddr></m:Media></m:Capabilities>')
            return original(url, action, payload)
        self.assertEqual(len(OnvifClient('http://camera.test/device', exchange=exchange).profiles()), 2)

    def test_digest_token_matches_nonce_created_password(self):
        sent = []
        def exchange(url, action, payload):
            sent.append(ET.fromstring(payload))
            return fake_device()(url, action, payload)
        OnvifClient('http://camera.test/device', ('user', 'secret'), exchange=exchange).profiles()
        root = sent[0]
        nonce = base64.b64decode(text(root, 'Nonce'))
        created = text(root, 'Created')
        expected = base64.b64encode(hashlib.sha1(nonce + created.encode() + b'secret').digest()).decode()
        self.assertEqual(text(root, 'Password'), expected)
        self.assertTrue(root.find(f'.//{{{WSSE}}}Password').get('Type').endswith('wss-username-token-profile-1.0#PasswordDigest'))
        self.assertNotIn(b'>secret<', ET.tostring(root))

    def test_auth_fault_is_not_treated_as_missing_service(self):
        fault = f'<s:Envelope xmlns:s="{SOAP}"><s:Body><s:Fault><s:Code><s:Value>ter:NotAuthorized</s:Value></s:Code></s:Fault></s:Body></s:Envelope>'.encode()
        exchange = Mock(return_value=fault)
        with self.assertRaisesRegex(OnvifError, 'authentication_failed'):
            OnvifClient('http://camera.test/device', exchange=exchange).profiles()
        self.assertEqual(exchange.call_count, 1)

    def test_rejects_foreign_endpoint_and_tls_downgrade(self):
        client = OnvifClient('https://camera.test/device')
        for url in ('http://camera.test/media', 'https://other.test/media'):
            with self.assertRaises(OnvifError):
                client._check_endpoint(url)

    def test_rejects_entities_oversize_and_non_soap_response(self):
        for data in (b'<!DOCTYPE x [<!ENTITY a "x">]><x/>', b'x' * (2*1024*1024+1), b'<broken'):
            with self.assertRaises(OnvifError):
                parse_xml(data)
        with self.assertRaisesRegex(OnvifError, 'unexpected_response'):
            OnvifClient('http://camera.test/device', exchange=lambda *args: b'<html/>').profiles()

    def test_ws_discovery_correlates_response_and_device_address(self):
        conn = Mock()
        conn.__enter__ = Mock(return_value=conn)
        conn.__exit__ = Mock(return_value=False)
        def reply(*args):
            message_id = text(ET.fromstring(conn.sendto.call_args.args[0]), 'MessageID')
            xml = f'<r><RelatesTo>{message_id}</RelatesTo><ProbeMatch><Address>uuid:camera</Address><XAddrs>http://192.168.0.2/device http://other.test/device</XAddrs></ProbeMatch></r>'
            return xml.encode(), ('192.168.0.2', 3702)
        conn.recvfrom.side_effect = [reply, socket.timeout()]
        # Mock side_effect list callables are values; use a dispatch function.
        count = 0
        def receive(*args):
            nonlocal count
            count += 1
            if count > 1:
                raise socket.timeout()
            return reply()
        conn.recvfrom.side_effect = receive
        result = discover_devices(.1, socket_factory=Mock(return_value=conn))
        self.assertEqual([r['device_url'] for r in result], ['http://192.168.0.2/device'])
