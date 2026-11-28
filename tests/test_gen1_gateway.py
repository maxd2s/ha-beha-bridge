import asyncio
import json
from pathlib import Path
import tempfile
import time
import unittest
from urllib.parse import parse_qs
import uuid
from unittest.mock import Mock

from beha_gen1.gateway import Gateway, command, connect_fields, field, frame, load_heaters, packet, parse_state

HID='001122334455'
HEATER={'device_id':HID,'name':'Kitchen','enrollment_token':'enroll-test','cached_mqtt_password':'cached-test','local_password':'local-test'}
def string(value):
    return len(value).to_bytes(2,'big')+value
def connect(password=b'cached-test',hid=HID):
    return frame(0x10,string(b'MQTT')+bytes([4,0xc2,0,30])+string(hid.encode())+string(b'user')+string(password))
def reading(target=19.5,mode=2,lock=0):
    return json.dumps({'com.devicedrive.heater':{'target_temperature':target,'current_temperature':18.9},
                       'com.beha.heater':{'heater_mode':mode,'child_lock':lock}}).encode()

class ProtocolTests(unittest.TestCase):
    def test_gen1_control_mapping_and_limits(self):
        self.assertEqual(command('hvac_mode',b'heat'),{'com.beha.heater':{'heater_mode':'2'}})
        self.assertEqual(command('power',b'OFF'),{'com.beha.heater':{'heater_mode':'0'}})
        self.assertEqual(command('child_lock',b'ON'),{'com.beha.heater':{'child_lock':'1'}})
        for value in [b'nan',b'40',b'19.2',b'-1']:
            with self.assertRaises(ValueError):command('target',value)
        with self.assertRaises(ValueError):command('heater_mode',b'Weekly schedule')
    def test_state_unknown_and_invalid(self):
        self.assertEqual(parse_state(reading(mode=2))['mode'],'heat')
        self.assertEqual(parse_state(reading(mode=0))['mode'],'off')
        self.assertEqual(parse_state(reading(mode=7))['mode'],'None')
        self.assertEqual(parse_state(reading(mode=1))['mode'],'None')
        self.assertEqual(parse_state(reading(lock=1))['child_lock_state'],'ON')
        for payload in [reading(target=float('nan')),reading(target=True),reading(target=36)]:
            with self.assertRaises(ValueError):parse_state(payload)
    def test_secret_persistence_and_file_mode(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'keys.json';options={'heaters':[HEATER]}
            one=load_heaters(options,p);two=load_heaters(options,p)
            self.assertEqual(one[HID]['local_password'],two[HID]['local_password'])
            self.assertNotEqual(one[HID]['local_password'],HEATER['cached_mqtt_password'])
            self.assertEqual(p.stat().st_mode&0o777,0o600)
    def test_truncated_field_and_connect_rejected(self):
        with self.assertRaises(ValueError):field(b'\0\5abc',0)
        with self.assertRaises(ValueError):connect_fields(b'\0\4MQTT')

class NetworkTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client=Mock();self.gateway=Gateway({HID:HEATER},self.client)
        self.gateway.backend_connect();self.client.reset_mock()
        self.server=await asyncio.start_server(self.gateway.mqtt_peer,'127.0.0.1',0)
        self.port=self.server.sockets[0].getsockname()[1];self.writers=[]
    async def asyncTearDown(self):
        for writer in self.writers:writer.close()
        for writer in list(self.gateway.peers):writer.close()
        self.server.close();await self.server.wait_closed()
        for task in list(self.gateway.tasks):task.cancel()
        await asyncio.gather(*self.gateway.tasks,return_exceptions=True)
    async def peer(self,password=b'cached-test'):
        r,w=await asyncio.open_connection('127.0.0.1',self.port);self.writers.append(w)
        w.write(connect(password));await w.drain()
        first,data=await asyncio.wait_for(packet(r),1)
        return r,w,data
    async def subscribed(self):
        r,w,data=await self.peer();self.assertEqual(data,b'\0\0')
        w.write(frame(0x82,b'\0\1'+string(('devices/'+HID+'/messages/devicebound/#').encode())+b'\1'));await w.drain()
        self.assertEqual(await asyncio.wait_for(packet(r),1),(0x90,b'\0\1\1'))
        return r,w
    async def test_bad_credentials_cannot_replace_valid_session(self):
        r,w=await self.subscribed();original=self.gateway.sessions[HID]
        _,bad,data=await self.peer(b'wrong');self.assertEqual(data,b'\0\5')
        self.assertIs(self.gateway.sessions[HID],original)
    async def test_local_bootstrap_credential_is_accepted(self):
        _,_,data=await self.peer(b'local-test');self.assertEqual(data,b'\0\0')
    async def test_ha_command_roundtrip_requires_actual_report(self):
        r,w=await self.subscribed();self.client.reset_mock()
        self.gateway.backend_message('beha_gen1/'+HID+'/target/set',b'20',False,time.monotonic())
        first,data=await asyncio.wait_for(packet(r),1);topic,pos=field(data,0)
        self.assertEqual(first,0x30);self.assertEqual(json.loads(data[pos:]),command('target',b'20'))
        self.assertFalse(any(c.args[0].endswith('/state') for c in self.client.publish.call_args_list))
        w.write(frame(0x32,string(('devices/'+HID+'/messages/events/secret-header').encode())+b'\0\7'+reading(20)));await w.drain()
        self.assertEqual(await asyncio.wait_for(packet(r),1),(0x40,b'\0\7'))
        states=[json.loads(c.args[1]) for c in self.client.publish.call_args_list if c.args[0].endswith('/state')]
        self.assertEqual(states[-1]['target_temperature'],20)
        self.assertNotIn('secret-header',str(self.client.publish.call_args_list))
    async def test_retained_delayed_disconnected_commands_not_replayed(self):
        r,w=await self.subscribed()
        for retained,when in [(True,time.monotonic()),(False,time.monotonic()-6)]:
            self.gateway.backend_message('beha_gen1/'+HID+'/target/set',b'20',retained,when)
        self.gateway.ready=False
        self.gateway.backend_message('beha_gen1/'+HID+'/target/set',b'20',False,time.monotonic())
        self.assertFalse(self.gateway.tasks)
    async def test_publish_cannot_impersonate_another_heater(self):
        r,w=await self.subscribed();self.client.reset_mock()
        w.write(frame(0x32,string(b'devices/aabbccddeeff/messages/events/x')+b'\0\7'+reading()));await w.drain()
        await packet(r)
        self.assertFalse(any(c.args[0].endswith('/state') for c in self.client.publish.call_args_list))
    async def test_ping_does_not_refresh_reading_age(self):
        r,w=await self.subscribed();self.client.reset_mock()
        w.write(b'\xc0\0');await w.drain();self.assertEqual(await packet(r),(0xd0,b''))
        self.assertFalse(self.client.publish.called)
    async def test_control_timing_requires_matching_heater_report(self):
        r,w=await self.subscribed();self.client.reset_mock()
        with self.assertLogs('beha_gen1',level='INFO') as logs:
            await self.gateway.send(HID,command('power',b'OFF'))
            await packet(r)
            self.gateway.reading(HID,reading(mode=2))
            self.assertIn(HID,self.gateway.pending)
            self.gateway.reading(HID,reading(mode=0))
        self.assertNotIn(HID,self.gateway.pending)
        self.assertEqual(sum('Command confirmed' in line for line in logs.output),1)
        self.assertTrue(any('socket_ms=' in line for line in logs.output))
    async def test_commands_use_unique_cloud_compatible_message_properties(self):
        r,w=await self.subscribed();ids=[]
        for mode in (b'OFF',b'ON'):
            await self.gateway.send(HID,command('power',mode))
            first,data=await packet(r);topic,pos=field(data,0)
            prefix='devices/'+HID+'/messages/devicebound/'
            self.assertTrue(topic.decode().startswith(prefix))
            props=parse_qs(topic.decode()[len(prefix):])
            self.assertEqual(props['$.to'],['/devices/'+HID+'/messages/devicebound'])
            ids.append(uuid.UUID(props['$.mid'][0]))
            self.assertEqual(json.loads(data[pos:]),command('power',mode))
        self.assertNotEqual(*ids)
    async def idle_probe(self,r):
        self.gateway.last_probe[HID]=time.monotonic()-31
        await self.gateway.maintain_connections()
        first,data=await asyncio.wait_for(packet(r),1);topic,pos=field(data,0)
        self.assertEqual(first,0x32)
        self.assertEqual(data[pos+2:],b'{}')
        return data[pos:pos+2]
    async def test_idle_heartbeat_ack_does_not_invent_readings_or_confirm_controls(self):
        r,w=await self.subscribed();self.client.reset_mock()
        self.gateway.pending[HID]=(time.monotonic(),{'heater_mode':0})
        pid=await self.idle_probe(r)
        w.write(b'\x40\x02'+pid+b'\xc0\x00');await w.drain()
        self.assertEqual(await packet(r),(0xd0,b''))
        self.assertNotIn(HID,self.gateway.probes)
        self.assertIn(HID,self.gateway.pending)
        self.assertFalse(self.client.publish.called)
    async def test_wrong_heartbeat_ack_cannot_keep_dead_session_online(self):
        r,w=await self.subscribed();pid=await self.idle_probe(r)
        wrong=(int.from_bytes(pid,'big')%65535+1).to_bytes(2,'big')
        w.write(b'\x40\x02'+wrong+b'\xc0\x00');await w.drain();await packet(r)
        self.assertIn(HID,self.gateway.probes)
        sent=self.gateway.probes[HID][1]
        await self.gateway.maintain_connections(sent+16)
        self.assertEqual(await asyncio.wait_for(r.read(1),1),b'')
        self.assertNotIn(HID,self.gateway.subscribed)
        self.assertTrue(any(c.args[:2]==('beha_gen1/'+HID+'/availability','offline')
                            for c in self.client.publish.call_args_list))
    async def test_heartbeat_is_paced_and_defers_after_real_commands(self):
        r,w=await self.subscribed();now=time.monotonic()
        await self.gateway.maintain_connections(now)
        self.assertFalse(self.gateway.probes)
        self.gateway.last_probe[HID]=now-31;self.gateway.last_control[HID]=now
        await self.gateway.maintain_connections(now+4)
        self.assertFalse(self.gateway.probes)
        await self.gateway.maintain_connections(now+6);await packet(r)
        probe=self.gateway.probes[HID]
        await self.gateway.maintain_connections(now+7)
        self.assertEqual(self.gateway.probes[HID],probe)
    async def test_new_connection_discards_old_probe_and_pending_command(self):
        r,w=await self.subscribed();await self.idle_probe(r)
        self.gateway.pending[HID]=(time.monotonic(),{'heater_mode':0})
        new_r,new_w=await self.subscribed()
        new_session=self.gateway.sessions[HID]
        self.assertNotIn(HID,self.gateway.probes)
        self.assertNotIn(HID,self.gateway.pending)
        self.assertEqual(await asyncio.wait_for(r.read(1),1),b'')
        new_w.write(b'\xc0\x00');await new_w.drain()
        self.assertEqual(await packet(new_r),(0xd0,b''))
        self.assertIs(self.gateway.sessions[HID],new_session)
        self.assertIn(HID,self.gateway.subscribed)
    async def test_qos_zero_subscription_does_not_receive_qos_one_probes(self):
        r,w,_=await self.peer()
        w.write(frame(0x82,b'\0\1'+string(('devices/'+HID+'/messages/devicebound/#').encode())+b'\0'))
        await w.drain();self.assertEqual(await packet(r),(0x90,b'\0\1\0'))
        self.gateway.last_probe[HID]=time.monotonic()-31
        await self.gateway.maintain_connections()
        self.assertIn(HID,self.gateway.subscribed)
        self.assertNotIn(HID,self.gateway.probe_supported)
        self.assertFalse(self.gateway.probes)
    async def test_partial_report_diagnostics_do_not_leak_values_or_publish_state(self):
        self.client.reset_mock()
        with self.assertLogs('beha_gen1',level='INFO') as logs:
            self.gateway.reading(HID,json.dumps({'com.beha.heater':{
                'heater_mode':'private-test-value'},'token':'private-test-token'}).encode())
        self.assertFalse(self.client.publish.called)
        self.assertNotIn('private-test',str(logs.output))
        self.assertIn('heater_mode',str(logs.output))
    async def test_bootstrap_response_without_external_service(self):
        server=await asyncio.start_server(self.gateway.http_peer,'127.0.0.1',0)
        try:
            r,w=await asyncio.open_connection('127.0.0.1',server.sockets[0].getsockname()[1]);self.writers.append(w)
            identity=json.dumps({'mac':HID,'token':'enroll-test'})
            w.write(('POST /api/agent HTTP/1.1\r\nDeviceDrive-Header: '+identity+'\r\nContent-Length: 2\r\n\r\n{}').encode());await w.drain()
            response=await asyncio.wait_for(r.read(),1)
            self.assertIn(b'200 OK',response);self.assertIn(b'auth_token_receive: local-test',response)
            self.assertNotIn(b'cached-test',response)
        finally:server.close();await server.wait_closed()
    async def test_malformed_packet_length_is_bounded(self):
        r=asyncio.StreamReader();r.feed_data(b'\x30\xff\xff\xff\xff');r.feed_eof()
        with self.assertRaises(ValueError):await packet(r)

if __name__=='__main__':unittest.main()
