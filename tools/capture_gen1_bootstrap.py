#!/usr/bin/env python3
"""Capture one owned WRF01 bootstrap exchange into a private gateway options file.

Temporarily route ONLY the chosen heater's HTTPS traffic to this LAN listener.
Requests are forwarded to BEHA over verified HTTPS. No thermostat commands,
router changes, resets or firmware updates are performed. Remove the temporary
route when this bounded process stops. Raw requests/responses are never logged.
"""
import argparse
import http.server
import ipaddress
import json
import os
from pathlib import Path
import re
import ssl
import threading
import time
import urllib.error
import urllib.request


def normalize_id(value):
    value = value.lower().replace(':', '').replace('-', '')
    if not re.fullmatch('[0-9a-f]{12}', value):
        raise ValueError('Invalid device ID')
    return value


def options_from_exchange(identity, headers, expected_id, name):
    if not isinstance(identity, dict) or normalize_id(str(identity.get('mac', ''))) != expected_id:
        raise ValueError('Wrong heater')
    token = identity.get('token')
    password = headers.get('auth_token_receive')
    if not isinstance(token, str) or not token or len(token)>1024:
        raise ValueError('Missing enrollment token')
    if not isinstance(password, str) or not password.startswith('SharedAccessSignature ') or len(password)>8192:
        raise ValueError('Missing MQTT credential')
    return {'heaters':[{'device_id':expected_id, 'name':name,
                       'enrollment_token':token, 'cached_mqtt_password':password}]}


def save_private(path, options):
    # Exclusive creation prevents silently replacing another heater's config.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as out:
        json.dump(options, out, indent=2)
        out.write('\n')


def run(args):
    done = threading.Event()
    save_lock = threading.Lock()
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version='HTTP/1.1'
        def log_message(self, *args):
            pass
        def setup(self):
            super().setup()
            self.connection.settimeout(10)
        def do_POST(self):
            try:
                if self.path != '/api/agent' or self.headers.get('Transfer-Encoding'):
                    self.send_error(400); return
                size=int(self.headers.get('Content-Length','0'))
                if not 0<=size<=32768:
                    self.send_error(413); return
                identity=json.loads(self.headers.get('DeviceDrive-Header','{}'))
                if not isinstance(identity,dict) or normalize_id(str(identity.get('mac',''))) != args.device_id:
                    self.send_error(403); return
                body=self.rfile.read(size)
                if len(body)!=size:
                    self.send_error(400); return
                headers={'Content-Type':self.headers.get('Content-Type','application/json'),
                         'DeviceDrive-Header':self.headers['DeviceDrive-Header']}
                request=urllib.request.Request('https://behacloud.com/api/agent',data=body,headers=headers,method='POST')
                # Reject redirects so credentials cannot move to another host.
                class NoRedirect(urllib.request.HTTPRedirectHandler):
                    def redirect_request(self,*a,**kw):return None
                opener=urllib.request.build_opener(NoRedirect())
                try:
                    response=opener.open(request,timeout=15)
                except urllib.error.HTTPError as error:
                    response=error
                with response:
                    data=response.read(65537)
                    if len(data)>65536:
                        self.send_error(502); return
                    code=response.code
                    response_headers={key.lower():value for key,value in response.headers.items()}
                captured=False
                if code==200:
                    try:
                        options=options_from_exchange(identity,response_headers,args.device_id,args.name)
                        with save_lock:
                            if not done.is_set():
                                save_private(args.output,options)
                                captured=True
                    except (ValueError,FileExistsError):
                        pass
                self.send_response(code)
                for key,value in response_headers.items():
                    if key not in ('content-length','transfer-encoding','connection','server','date'):
                        self.send_header(key,value)
                self.send_header('Content-Length',str(len(data)))
                self.send_header('Connection','close');self.end_headers()
                self.wfile.write(data);self.wfile.flush();self.close_connection=True
                if captured:
                    done.set()
                    print('Private gateway options saved; cloud response forwarded unchanged.',flush=True)
            except (ValueError,TypeError,OSError,urllib.error.URLError):
                # Exception text can contain headers or URLs: never print it.
                try:self.send_error(502)
                except OSError:pass
    class Server(http.server.ThreadingHTTPServer):
        daemon_threads=True
        def handle_error(self,*args):
            print('Bootstrap exchange failed; no raw diagnostic data logged.',flush=True)
    tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version=ssl.TLSVersion.TLSv1_2
    tls.maximum_version=ssl.TLSVersion.TLSv1_2
    tls.set_ciphers('AES256-SHA256:AES128-SHA256:AES256-SHA:AES128-SHA:@SECLEVEL=0')
    tls.load_cert_chain(args.cert,args.key)
    # Wrap accepted sockets, not the listening socket: each TLS handshake is
    # bounded in its own worker rather than blocking the accept loop.
    class TLSHandler(Handler):
        def setup(self):
            self.request.settimeout(10)
            self.request=tls.wrap_socket(self.request,server_side=True)
            super().setup()
        def finish(self):
            try:
                super().finish()
            finally:
                self.request.close()
    with Server((args.bind,args.port),TLSHandler) as server:
        server.timeout=1
        deadline=time.monotonic()+args.seconds
        print('Capture ready for the selected heater. Remove its temporary route when this process ends.',flush=True)
        while not done.is_set() and time.monotonic()<deadline:
            server.handle_request()
    if not done.is_set():
        print('No credential-bearing bootstrap response captured. Existing MQTT sessions may skip bootstrap.',flush=True)
        return 2
    return 0


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--device-id',required=True,type=normalize_id)
    p.add_argument('--name',required=True)
    p.add_argument('--bind',required=True)
    p.add_argument('--port',type=int,default=19443)
    p.add_argument('--cert',type=Path,required=True)
    p.add_argument('--key',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--seconds',type=int,default=300)
    args=p.parse_args()
    address=ipaddress.IPv4Address(args.bind)
    if not any(address in ipaddress.ip_network(cidr) for cidr in ['10.0.0.0/8','172.16.0.0/12','192.168.0.0/16']):
        p.error('Bind to an RFC1918 LAN address')
    if not 1<=args.port<=65535 or not 10<=args.seconds<=900:
        p.error('Use a valid port and a 10–900 second duration')
    if args.output.exists():p.error('Output already exists; choose a new private file')
    if not args.output.parent.is_dir():p.error('Create the private output directory first')
    return run(args)

if __name__=='__main__':
    try:raise SystemExit(main())
    except KeyboardInterrupt:print('Capture stopped. Remove the temporary heater route.')
    except (ValueError,OSError) as error:
        print('Capture failed ('+type(error).__name__+'). Remove the temporary heater route.')
        raise SystemExit(1)
