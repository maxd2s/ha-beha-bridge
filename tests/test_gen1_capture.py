import json
import contextlib
import io
import socket
import ssl
import subprocess
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path
import tempfile
import unittest
from tools.capture_gen1_bootstrap import normalize_id, options_from_exchange, save_private, run

class CaptureTests(unittest.TestCase):
    def test_extracts_only_required_gateway_fields(self):
        result=options_from_exchange({'mac':'00:11:22:33:44:55','token':'device-test','product_key':'not-exported'},
            {'auth_token_receive':'SharedAccessSignature test','set-cookie':'not-exported'},'001122334455','Study')
        self.assertEqual(result,{'heaters':[{'device_id':'001122334455','name':'Study','enrollment_token':'device-test','cached_mqtt_password':'SharedAccessSignature test'}]})
    def test_wrong_device_or_missing_credentials_rejected(self):
        for identity,headers in [({'mac':'001122334466','token':'x'},{'auth_token_receive':'SharedAccessSignature x'}),
            ({'mac':'001122334455'},{'auth_token_receive':'SharedAccessSignature x'}),
            ({'mac':'001122334455','token':'x'},{}),([], {})]:
            with self.assertRaises(ValueError):options_from_exchange(identity,headers,'001122334455','Study')
    def test_output_private_and_never_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'options.private.json';save_private(path,{'heaters':[]})
            self.assertEqual(path.stat().st_mode&0o777,0o600)
            with self.assertRaises(FileExistsError):save_private(path,{'replace':True})
            self.assertEqual(json.loads(path.read_text()),{'heaters':[]})
    def test_full_identity_required(self):
        self.assertEqual(normalize_id('00:11:22:AA:BB:CC'),'001122aabbcc')
        with self.assertRaises(ValueError):normalize_id('aabbcc')

    def test_tls_capture_forwards_reply_and_saves_private_options(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);cert=root/'cert.pem';key=root/'key.pem'
            subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1',
                '-keyout',str(key),'-out',str(cert),'-subj','/CN=fixture'],
                check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            with socket.socket() as probe:
                probe.bind(('127.0.0.1',0));port=probe.getsockname()[1]
            args=SimpleNamespace(bind='127.0.0.1',port=port,cert=cert,key=key,seconds=5,
                device_id='001122334455',name='Study',output=root/'options.private.json')
            class Response(io.BytesIO):
                code=200
                headers={'auth_token_receive':'SharedAccessSignature fixture',
                         'auth_token_send':'SharedAccessSignature fixture','Content-Type':'application/json'}
            class Opener:
                def open(self,request,timeout):
                    self_request.append(request)
                    return Response(b'{"response":"OK"}')
            self_request=[];outcome=[];output=io.StringIO()
            with patch('urllib.request.build_opener',return_value=Opener()),contextlib.redirect_stdout(output):
                worker=threading.Thread(target=lambda:outcome.append(run(args)),daemon=True);worker.start()
                context=ssl._create_unverified_context();context.set_ciphers('AES256-SHA256:@SECLEVEL=0')
                deadline=time.monotonic()+4
                while True:
                    try:
                        raw=socket.create_connection(('127.0.0.1',port),timeout=1);break
                    except ConnectionRefusedError:
                        if time.monotonic()>deadline:raise
                        time.sleep(.02)
                with context.wrap_socket(raw,server_hostname='fixture') as connection:
                    identity=json.dumps({'mac':'001122334455','token':'enrollment-fixture'})
                    connection.sendall(('POST /api/agent HTTP/1.1\r\nHost: fixture\r\nDeviceDrive-Header: '+identity+
                        '\r\nContent-Length: 2\r\n\r\n{}').encode())
                    received=b''
                    while data:=connection.recv(4096):received+=data
                worker.join(6)
            self.assertFalse(worker.is_alive());self.assertEqual(outcome,[0])
            self.assertIn(b'200 OK',received);self.assertTrue(received.endswith(b'{"response":"OK"}'))
            self.assertEqual(self_request[0].full_url,'https://behacloud.com/api/agent')
            self.assertEqual(json.loads(args.output.read_text())['heaters'][0]['enrollment_token'],'enrollment-fixture')
            self.assertEqual(args.output.stat().st_mode&0o777,0o600)
            self.assertNotIn('enrollment-fixture',output.getvalue())
            self.assertNotIn('SharedAccessSignature fixture',output.getvalue())
