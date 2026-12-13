#!/usr/bin/env python3
"""WRF01 TLS MQTT/HTTPS endpoint. No cloud connections or raw topic logging."""
import asyncio
import hashlib
import hmac
import json
import logging
import math
import os
from pathlib import Path
import re
import secrets
import signal
import ssl
import time
import uuid
from datetime import datetime, timezone
from urllib.parse import quote

import paho.mqtt.client as mqtt

LOG = logging.getLogger('beha_gen1')
HEALTH = 'beha_gen1/bridge/availability'
ID = re.compile(r'^[0-9a-f]{12}$')
MAX_PACKET = 32768
READ_INTERVAL = 30
STALE_AFTER = 90
MAX_UNANSWERED = 3
REPLY_GRACE = 5
COMMAND_TIMEOUT = 5


def device_topic(hid):
    destination = '/devices/'+hid+'/messages/devicebound'
    return ('devices/'+hid+'/messages/devicebound/%24.mid='+str(uuid.uuid4())+
            '&%24.to='+quote(destination,safe='')).encode()


def field(data, offset):
    if offset + 2 > len(data):
        raise ValueError('Truncated field')
    size = int.from_bytes(data[offset:offset+2], 'big')
    start = offset + 2
    if start + size > len(data):
        raise ValueError('Truncated field')
    return data[start:start+size], start+size


def frame(first, data):
    length = bytearray()
    size = len(data)
    while True:
        digit = size % 128
        size //= 128
        length.append(digit | (128 if size else 0))
        if not size:
            return bytes([first]) + length + data


async def packet(reader):
    first = (await reader.readexactly(1))[0]
    size, multiplier = 0, 1
    for _ in range(4):
        digit = (await reader.readexactly(1))[0]
        size += (digit & 127) * multiplier
        if size > MAX_PACKET:
            raise ValueError('Packet too large')
        if not digit & 128:
            return first, await reader.readexactly(size)
        multiplier *= 128
    raise ValueError('Malformed length')


def connect_fields(data):
    protocol, pos = field(data, 0)
    if pos + 4 > len(data) or protocol != b'MQTT' or data[pos] != 4:
        raise ValueError('Unsupported protocol')
    flags = data[pos+1]
    keepalive = int.from_bytes(data[pos+2:pos+4], 'big')
    if flags & 1 or (flags & 0x18) == 0x18 or (not flags & 4 and flags & 0x38):
        raise ValueError('Invalid connect flags')
    pos += 4
    client, pos = field(data, pos)
    if flags & 4:
        _, pos = field(data, pos)
        _, pos = field(data, pos)
    if flags & 128:
        _, pos = field(data, pos)
    password = b''
    if flags & 64:
        password, pos = field(data, pos)
    if pos != len(data):
        raise ValueError('Trailing connect data')
    return client.decode('ascii').lower(), password, keepalive


def parse_state(data):
    value = json.loads(data)
    temp, heater = value['com.devicedrive.heater'], value['com.beha.heater']
    target, current = temp['target_temperature'], temp['current_temperature']
    if not all(type(x) in (int, float) and math.isfinite(x) for x in (target, current)):
        raise ValueError('Invalid temperatures')
    if not 0 <= target <= 35 or not -40 <= current <= 125:
        raise ValueError('Temperatures outside limits')
    mode, lock = heater.get('heater_mode'), heater.get('child_lock')
    # Only codes established on Gen 1. Unknown codes remain unknown.
    mode = mode if type(mode) is int else None
    lock = lock if type(lock) is int else None
    return {'target_temperature': target, 'current_temperature': current,
            'heater_mode': mode, 'child_lock': lock,
            'mode': 'off' if mode == 0 else 'heat' if mode == 2 else 'None',
            'power': 'OFF' if mode == 0 else 'ON' if mode == 2 else 'None',
            'child_lock_state': 'ON' if lock == 1 else 'OFF' if lock == 0 else 'None'}


def command(kind, data):
    if len(data) > 32:
        raise ValueError('Command too large')
    value = data.decode('ascii')
    if kind == 'target':
        target = float(value)
        if not math.isfinite(target) or not 5 <= target <= 30 or target*2 != round(target*2):
            raise ValueError('Invalid target')
        return {'com.devicedrive.heater': {'target_temperature': str(target)}}
    if kind in ('power', 'hvac_mode'):
        states = {'ON': True, 'OFF': False} if kind == 'power' else {'heat': True, 'off': False}
        if value not in states:
            raise ValueError('Invalid power')
        return {'com.beha.heater': {'heater_mode': '2' if states[value] else '0'}}
    if kind == 'child_lock' and value in ('ON', 'OFF'):
        return {'com.beha.heater': {'child_lock': '1' if value == 'ON' else '0'}}
    raise ValueError('Invalid command')


def load_heaters(options, secret_file):
    saved = json.loads(secret_file.read_text()) if secret_file.exists() else {}
    heaters = {}
    for item in options.get('heaters', []):
        hid = item['device_id'].lower().replace(':', '')
        if not ID.fullmatch(hid) or hid in heaters:
            raise ValueError('Invalid or duplicate device ID')
        if not item.get('enrollment_token') or not item.get('cached_mqtt_password'):
            raise ValueError('Enrollment token and cached MQTT password required')
        if hid not in saved:
            resource = quote('device.behacloud.com/devices/'+hid, safe='')
            saved[hid] = 'SharedAccessSignature sr='+resource+'&sig='+secrets.token_urlsafe(32)+'&se=4102444800'
        heaters[hid] = dict(item, device_id=hid, local_password=saved[hid])
    if not heaters:
        raise ValueError('Configure at least one Gen 1 heater')
    temporary = secret_file.with_suffix('.tmp')
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w') as out:
        json.dump(saved, out)
    temporary.replace(secret_file)
    return heaters


class Gateway:
    def __init__(self, heaters, client, clock=time.monotonic):
        self.clock = clock
        self.heaters = heaters
        self.client = client
        self.sessions = {}
        self.subscribed = set()
        self.tasks = set()
        self.peers = set()
        self.ready = False
        self.loop = None
        self.stopping = False
        self.pending = {}
        self.snapshots = {}
        self.last_requests = {}
        self.last_readings = {}
        self.unanswered = {}
        self.broker_epoch = 0

    def publish(self, topic, payload, retain=True):
        if isinstance(payload, dict):
            payload = json.dumps(payload, allow_nan=False)
        return self.client.publish(topic, payload, qos=1, retain=retain)

    @staticmethod
    def base(hid):
        return 'beha_gen1/'+hid

    def reset_telemetry(self, hid):
        for records in (self.pending, self.snapshots, self.last_requests,
                        self.last_readings, self.unanswered):
            records.pop(hid, None)

    def fresh(self, hid):
        seen = self.last_readings.get(hid)
        return (self.ready and hid in self.subscribed and seen is not None
                and self.clock() - seen < STALE_AFTER)

    def availability(self, hid):
        if self.ready:
            self.publish(self.base(hid)+'/availability', 'online' if self.fresh(hid) else 'offline')

    def drop_session(self, hid):
        writer = self.sessions.pop(hid)
        self.subscribed.discard(hid)
        self.reset_telemetry(hid)
        self.availability(hid)
        writer.close()

    def request_reading(self, hid):
        # Reserve the interval before scheduling to avoid duplicate reads.
        if self.ready and hid in self.subscribed:
            self.last_requests[hid] = self.clock()
            self.schedule(self.send(hid, {}, self.sessions[hid], epoch=self.broker_epoch))

    def maintain_readings(self):
        if self.stopping or not self.ready:
            return
        now = self.clock()
        for hid in list(self.subscribed):
            self.current_pending(hid)
            elapsed = now - self.last_requests.get(hid, now - READ_INTERVAL)
            # A silent first subscription gets three full intervals. Otherwise
            # give the third poll time to return before recycling the socket.
            grace = REPLY_GRACE if hid in self.last_readings else READ_INTERVAL
            if (self.unanswered.get(hid, 0) >= MAX_UNANSWERED and
                    elapsed >= grace and not self.fresh(hid)):
                LOG.warning('No report after %d polls; closing heater session %s',
                            self.unanswered[hid], hid)
                self.drop_session(hid)
                continue
            self.availability(hid)
            if elapsed >= READ_INTERVAL:
                self.request_reading(hid)

    def discovery(self):
        def config(component, key, data):
            self.publish('homeassistant/'+component+'/'+key+'/config', data)
        device = {'identifiers':['beha_gen1_gateway'], 'name':'BEHA Gen 1 Gateway',
                  'manufacturer':'Community', 'model':'WRF01 local gateway', 'sw_version':'0.1.5'}
        config('binary_sensor', 'beha_gen1_gateway_health', {
            'device':device, 'name':'Health', 'unique_id':'beha_gen1_gateway_health',
            'default_entity_id':'binary_sensor.beha_gen1_gateway_health',
            'device_class':'connectivity', 'entity_category':'diagnostic',
            'state_topic':HEALTH, 'payload_on':'online', 'payload_off':'offline', 'expire_after':30})
        for hid, heater in self.heaters.items():
            base, uid = self.base(hid), 'beha_lan_'+hid
            device = {'identifiers':[uid], 'name':heater['name'], 'manufacturer':'BEHA', 'model':'SmartHeater Gen 1 (WRF01 LAN)'}
            common = {'device':device, 'availability':[{'topic':HEALTH},{'topic':base+'/availability'}], 'availability_mode':'all'}
            config('climate',uid,dict(common, name=None, unique_id=uid+'_climate',
                default_entity_id='climate.'+uid, temperature_unit='C', min_temp=5,max_temp=30,temp_step=0.5,
                modes=['off','heat'],mode_command_topic=base+'/hvac_mode/set',
                temperature_command_topic=base+'/target/set',temperature_state_topic=base+'/state',
                temperature_state_template='{{ value_json.target_temperature }}',
                current_temperature_topic=base+'/state',current_temperature_template='{{ value_json.current_temperature }}',
                mode_state_topic=base+'/state',mode_state_template='{{ value_json.mode }}',optimistic=False,retain=False,qos=0))
            for key, label, state, icon in [('power','Power','power','mdi:power'),('child_lock','Child lock','child_lock_state','mdi:lock')]:
                config('switch',uid+'_'+key,dict(common,name=label,unique_id=uid+'_'+key+'_switch',
                    default_entity_id='switch.'+uid+'_'+key,command_topic=base+'/'+key+'/set',
                    state_topic=base+'/state',value_template='{{ value_json.'+state+' }}',icon=icon,
                    payload_on='ON',payload_off='OFF',optimistic=False,retain=False,qos=0))
            config('sensor',uid+'_last_reading',{'device':device,'name':'Last reading','unique_id':uid+'_last_reading',
                'default_entity_id':'sensor.'+uid+'_last_reading','device_class':'timestamp',
                'entity_category':'diagnostic','state_topic':base+'/last_reading'})
            config('binary_sensor',uid+'_connection',{'device':device,'name':'Connection','unique_id':uid+'_connection',
                'default_entity_id':'binary_sensor.'+uid+'_connection','device_class':'connectivity',
                'entity_category':'diagnostic','availability':[{'topic':HEALTH}],
                'state_topic':base+'/availability','payload_on':'online','payload_off':'offline'})

    def backend_connect(self):
        if self.stopping:
            return
        self.broker_epoch += 1
        self.ready = True
        self.client.subscribe([('beha_gen1/+/+/set',0),('homeassistant/status',1)])
        self.discovery()
        for hid in self.heaters:
            self.reset_telemetry(hid)
            self.availability(hid)
            self.request_reading(hid)
        self.publish(HEALTH,'online')
        LOG.info('Home Assistant MQTT connected')

    def backend_disconnect(self):
        self.ready = False
        # Do not buffer heater commands or pretend a backend outage is healthy.
        for hid in self.heaters:
            self.reset_telemetry(hid)
        LOG.warning('Home Assistant MQTT disconnected')

    def schedule(self, coroutine):
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    def backend_message(self, topic, payload, retained, received):
        if topic == 'homeassistant/status' and payload == b'online':
            self.discovery()
            return
        if not self.ready or retained or time.monotonic()-received > 5:
            return
        pieces = topic.split('/')
        if len(pieces)!=4 or pieces[0]!='beha_gen1' or pieces[3]!='set':
            return
        hid, kind = pieces[1:3]
        if not self.fresh(hid):
            LOG.warning('Command rejected: no fresh heater reading')
            return
        try:
            payload = command(kind,payload)
        except (ValueError,UnicodeError):
            LOG.warning('Invalid control command rejected')
            return
        # Temperature writes force Gen 1 into Heat. Do not resend a snapshot
        # alongside power/lock commands; enable_notify supplies their readback.
        self.schedule(self.send(hid,payload,self.sessions[hid],epoch=self.broker_epoch))

    def current_pending(self, hid):
        pending = self.pending.get(hid)
        if pending and self.clock() - pending[0] >= COMMAND_TIMEOUT:
            self.pending.pop(hid)
            LOG.warning('Command confirmation timed out %s fields=%s', hid, ','.join(pending[1]))
            return None
        return pending

    async def send(self, hid, payload, expected_writer=None, retry=False, epoch=None):
        writer = self.sessions.get(hid)
        if (self.stopping or not self.ready or not writer or writer.is_closing() or hid not in self.subscribed or
                (epoch is not None and epoch != self.broker_epoch) or
                (payload and not self.fresh(hid)) or
                (expected_writer is not None and writer is not expected_writer)):
            return
        topic = device_topic(hid)
        # Controller 1.3RC8 normally defers status for 3000 ms. Its existing
        # enable_notify method queues a fresh report after processing settings.
        # Keep this method out of expected settings; it is a JSON argument array.
        wire_payload = dict(payload)
        wire_payload['com.beha.heater'] = dict(payload.get('com.beha.heater', {}), enable_notify=[1])
        data = json.dumps(wire_payload,allow_nan=False).encode()
        try:
            sent = self.clock()
            if payload or hid not in self.last_requests:
                self.last_requests[hid] = sent
            writer.write(frame(0x30,len(topic).to_bytes(2,'big')+topic+data))
            # Register before yielding. A fast reply can arrive during drain.
            expected = {key: float(value) for group in payload.values() for key,value in group.items()}
            if not expected:
                self.unanswered[hid] = self.unanswered.get(hid, 0) + 1
            elif not retry:
                self.pending[hid] = pending = (sent,expected)
                asyncio.get_running_loop().call_later(COMMAND_TIMEOUT, self.current_pending, hid)
                if 'target_temperature' not in expected:
                    self.schedule(self.retry_control(hid,payload,writer,pending))
            await asyncio.wait_for(writer.drain(),5)
            LOG.info('Command sent %s fields=%s socket_ms=%.1f',hid,','.join(expected) or 'read',
                     (self.clock()-sent)*1000)
        except (OSError,TimeoutError):
            if self.sessions.get(hid) is writer:
                self.drop_session(hid)
            LOG.warning('Heater send failed; command not queued')

    async def retry_control(self, hid, payload, writer, pending):
        # WRF01 can miss a command while forwarding a status over its UART.
        # Retry once, only while this exact request is still unconfirmed on
        # the same connection. A newer command or reconnect cancels it.
        await asyncio.sleep(1.25)
        if (self.fresh(hid) and self.sessions.get(hid) is writer and
                self.current_pending(hid) is pending):
            LOG.info('Retrying unconfirmed control %s',hid)
            await self.send(hid,payload,writer,retry=True)

    def reading(self, hid, body):
        try:
            state = parse_state(body)
        except (ValueError,KeyError,TypeError,UnicodeError) as exc:
            try:
                value=json.loads(body)
                summary={group:[key for key in value.get(group,{})
                    if key in ('target_temperature','current_temperature','heater_mode','child_lock')]
                    for group in ('com.devicedrive.heater','com.beha.heater')}
                LOG.info('Incomplete reading %s reason=%s fields=%s',hid,type(exc).__name__,summary)
            except (ValueError,TypeError,AttributeError,UnicodeError):
                LOG.info('Non-state message %s bytes=%d',hid,len(body))
            return
        if not self.ready or hid not in self.subscribed:
            return
        self.publish(self.base(hid)+'/state',state)
        self.publish(self.base(hid)+'/last_reading',datetime.now(timezone.utc).isoformat())
        self.snapshots[hid]=state
        self.last_readings[hid]=self.clock()
        self.unanswered.pop(hid, None)
        self.availability(hid)
        pending = self.current_pending(hid)
        if pending and all(state.get(key)==value for key,value in pending[1].items()):
            LOG.info('Command confirmed %s elapsed_ms=%.1f',hid,(self.clock()-pending[0])*1000)
            self.pending.pop(hid,None)
        LOG.info('Reading %s target=%s current=%s mode=%s lock=%s',hid,
                 state['target_temperature'],state['current_temperature'],state['heater_mode'],state['child_lock'])

    async def mqtt_peer(self, reader, writer):
        hid = None
        last_packet = time.monotonic()
        kind = None
        if len(self.peers)>=len(self.heaters)*3+4:
            writer.close()
            return
        self.peers.add(writer)
        try:
            first,data = await asyncio.wait_for(packet(reader),10)
            if first!=0x10:
                raise ValueError('CONNECT required')
            hid,password,keepalive = connect_fields(data)
            heater = self.heaters.get(hid)
            valid = heater and any(hmac.compare_digest(password,heater[key].encode()) for key in ('local_password','cached_mqtt_password'))
            writer.write(b'\x20\x02\x00'+(b'\x00' if valid else b'\x05'))
            await asyncio.wait_for(writer.drain(),5)
            if not valid:
                hid = None
                return
            previous = self.sessions.get(hid)
            self.reset_telemetry(hid)
            self.subscribed.discard(hid)
            self.sessions[hid] = writer
            self.availability(hid)
            if previous:
                previous.close()
            credential = 'local' if hmac.compare_digest(password,heater['local_password'].encode()) else 'imported'
            LOG.info('Heater connected %s keepalive=%d credential=%s',hid,keepalive,credential)
            timeout = max(30,min(1800,keepalive*1.5 if keepalive else 600))
            while True:
                first,data = await asyncio.wait_for(packet(reader),timeout)
                if self.sessions.get(hid) is not writer:
                    break
                kind = first>>4
                last_packet = time.monotonic()
                if first==0x82:
                    if len(data)<5 or data[:2]==b'\x00\x00':
                        raise ValueError('Invalid subscription')
                    pos,codes = 2,[]
                    while pos<len(data):
                        topic,pos = field(data,pos)
                        if pos>=len(data):
                            raise ValueError('Missing subscription QoS')
                        qos=data[pos];pos+=1
                        if qos>2:
                            raise ValueError('Invalid subscription QoS')
                        codes.append(min(qos,1) if topic==('devices/'+hid+'/messages/devicebound/#').encode() else 128)
                    writer.write(frame(0x90,data[:2]+bytes(codes)))
                    if any(code!=128 for code in codes):
                        self.subscribed.add(hid)
                        self.availability(hid)
                        LOG.info('Heater subscribed %s qos=%s',hid,','.join(str(code) for code in codes if code!=128))
                        # A one-shot read establishes fresh state without replaying
                        # a retained target or changing power/child lock.
                        self.request_reading(hid)
                elif kind==3:
                    topic,pos=field(data,0)
                    qos=(first>>1)&3
                    if qos>1:
                        raise ValueError('Unsupported publish QoS')
                    if qos:
                        if pos+2>len(data) or data[pos:pos+2]==b'\x00\x00':
                            raise ValueError('Missing packet ID')
                        writer.write(b'\x40\x02'+data[pos:pos+2]);pos+=2
                    if not first&1 and topic.startswith(('devices/'+hid+'/messages/events/').encode()):
                        self.reading(hid,data[pos:])
                elif first==0xc0 and not data:
                    writer.write(b'\xd0\x00')
                elif first==0xe0 and not data:
                    break
                else:
                    raise ValueError('Unsupported MQTT packet')
                await asyncio.wait_for(writer.drain(),5)
        except (ValueError,UnicodeError,asyncio.IncompleteReadError,TimeoutError,OSError) as exc:
            LOG.info('Heater connection closed id=%s reason=%s last_packet=%s idle_seconds=%.1f',
                     hid if hid in self.heaters else 'unknown',type(exc).__name__,kind,time.monotonic()-last_packet)
        finally:
            if hid and self.sessions.get(hid) is writer:
                self.drop_session(hid)
            self.peers.discard(writer)
            writer.close()

    async def http_peer(self, reader, writer):
        try:
            header=await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'),10)
            if len(header)>16384:
                raise ValueError('Headers too large')
            lines=header.decode('latin1').split('\r\n')
            method,path,_=lines[0].split(' ')
            headers={}
            for line in lines[1:]:
                if line:
                    key,value=line.split(':',1)
                    if key.lower() in headers:
                        raise ValueError('Duplicate header')
                    headers[key.lower()]=value.strip()
            if method!='POST' or path!='/api/agent' or 'transfer-encoding' in headers:
                raise ValueError('Unsupported request')
            count=int(headers.get('content-length','0'))
            if not 0<=count<=MAX_PACKET:
                raise ValueError('Invalid body length')
            # Bootstrap data cannot acknowledge a command on the MQTT socket.
            await asyncio.wait_for(reader.readexactly(count),10)
            identity=json.loads(headers.get('devicedrive-header','{}'))
            if not isinstance(identity,dict):
                raise ValueError('Invalid identity')
            hid=str(identity.get('mac','')).replace(':','').lower()
            heater=self.heaters.get(hid)
            if not heater or not hmac.compare_digest(str(identity.get('token','')),heater['enrollment_token']):
                raise ValueError('Unknown device')
            # Preserve the original logical hostname. Heater-specific router NAT
            # routes both services here; the gateway makes no external requests.
            url='https://device.behacloud.com/devices/'+hid+'/messages/devicebound/%s?api-version=2021-04-12'
            payload=b'{"response":"OK"}'
            response={'Content-Type':'application/json','Content-Length':str(len(payload)),
                'Connection':'close','auth_token_receive':heater['local_password'],
                'auth_token_send':heater['local_password'],'url_format_receive':url,'url_format_send':url}
            writer.write(('HTTP/1.1 200 OK\r\n'+''.join(k+': '+v+'\r\n' for k,v in response.items())+'\r\n').encode()+payload)
            await asyncio.wait_for(writer.drain(),5)
            LOG.info('Local bootstrap served %s',hid)
        except (ValueError,TypeError,KeyError,UnicodeError,asyncio.IncompleteReadError,asyncio.LimitOverrunError,TimeoutError,OSError):
            # Never echo request data, identity headers or tokens into logs/replies.
            try:
                writer.write(b'HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\nConnection: close\r\n\r\n')
                await asyncio.wait_for(writer.drain(),2)
            except (OSError,TimeoutError):
                pass
        finally:
            writer.close()

    async def heartbeat(self):
        while not self.stopping:
            if self.ready:
                self.publish(HEALTH,'online')
                self.maintain_readings()
            await asyncio.sleep(10)


async def main():
    root=Path(os.environ.get('BEHA_DATA','/data'))
    heaters=load_heaters(json.loads((root/'options.json').read_text()),root/'local-credentials.json')
    client=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,client_id='beha-gen1-ha-gateway')
    client.username_pw_set(os.environ.get('MQTT_USER'),os.environ.get('MQTT_PASSWORD'))
    client.will_set(HEALTH,'offline',qos=1,retain=True)
    client.reconnect_delay_set(1,30)
    client.max_queued_messages_set(100)
    gateway=Gateway(heaters,client)
    loop=asyncio.get_running_loop()
    client.on_connect=lambda c,u,f,r,p:loop.call_soon_threadsafe(gateway.backend_connect) if r==0 else LOG.error('MQTT authentication rejected')
    client.on_disconnect=lambda *a:loop.call_soon_threadsafe(gateway.backend_disconnect)
    client.on_message=lambda c,u,m:loop.call_soon_threadsafe(gateway.backend_message,m.topic,m.payload,m.retain,time.monotonic())
    tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version=ssl.TLSVersion.TLSv1_2
    tls.maximum_version=ssl.TLSVersion.TLSv1_2
    tls.set_ciphers('AES256-SHA256:AES128-SHA256:AES256-SHA:AES128-SHA:@SECLEVEL=0')
    tls.load_cert_chain(root/'tls-cert.pem',root/'tls-key.pem')
    mqtt_server=await asyncio.start_server(gateway.mqtt_peer,'0.0.0.0',18883,ssl=tls,ssl_handshake_timeout=8)
    http_server=await asyncio.start_server(gateway.http_peer,'0.0.0.0',18443,ssl=tls,ssl_handshake_timeout=8,limit=16384)
    stop=asyncio.Event()
    for sig in (signal.SIGINT,signal.SIGTERM):
        loop.add_signal_handler(sig,stop.set)
    client.connect_async(os.environ.get('MQTT_HOST','localhost'),int(os.environ.get('MQTT_PORT','1883')),20)
    client.loop_start()
    heartbeat=asyncio.create_task(gateway.heartbeat())
    LOG.info('Gen 1 gateway started with %d heaters',len(heaters))
    try:
        await stop.wait()
    finally:
        gateway.stopping=True
        if gateway.ready:
            gateway.publish(HEALTH,'offline')
            for hid in heaters:
                gateway.publish(gateway.base(hid)+'/availability','offline')
        for writer in list(gateway.peers):
            writer.close()
        mqtt_server.close();http_server.close()
        await mqtt_server.wait_closed();await http_server.wait_closed()
        heartbeat.cancel()
        for task in list(gateway.tasks):
            task.cancel()
        await asyncio.gather(heartbeat,*gateway.tasks,return_exceptions=True)
        client.disconnect();client.loop_stop()


if __name__=='__main__':
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    asyncio.run(main())
