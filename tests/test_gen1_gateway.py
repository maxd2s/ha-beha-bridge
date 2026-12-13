import asyncio
import json
from pathlib import Path
import tempfile
import time
import unittest
from urllib.parse import parse_qs
import uuid
from unittest.mock import Mock, patch

from beha_gen1.gateway import (COMMAND_TIMEOUT, Gateway, command, connect_fields, field,
                               frame, load_heaters, packet, parse_state)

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
        first,data=await packet(r);topic,pos=field(data,0)
        self.assertEqual(first,0x30)
        self.assertEqual(json.loads(data[pos:]),{'com.beha.heater':{'enable_notify':[1]}})
        return r,w
    async def test_subscription_read_never_invents_state_or_mutates_settings(self):
        r,w=await self.subscribed()
        self.assertNotIn(HID,self.gateway.snapshots)
        self.assertNotIn(HID,self.gateway.pending)
        self.assertFalse(any(c.args[0].endswith('/state') or c.args[0].endswith('/last_reading')
                             for c in self.client.publish.call_args_list))
        self.gateway.reading(HID,reading())
        original=command('power',b'OFF')
        await self.gateway.send(HID,original)
        await packet(r)
        self.assertEqual(original,{'com.beha.heater':{'heater_mode':'0'}})
        self.assertEqual(self.gateway.pending[HID][1],{'heater_mode':0})

    async def test_unconfirmed_power_retries_once_and_confirmation_stops_retry(self):
        r,w=await self.subscribed()
        self.gateway.reading(HID,reading())
        await self.gateway.send(HID,command('power',b'OFF'))
        await packet(r)
        original=self.gateway.pending[HID]
        first,data=await asyncio.wait_for(packet(r),2)
        self.assertIs(self.gateway.pending[HID],original)
        _,pos=field(data,0)
        self.assertEqual(json.loads(data[pos:]),{'com.beha.heater':{'heater_mode':'0','enable_notify':[1]}})
        self.gateway.reading(HID,reading(mode=0))
        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(packet(r),1.4)

    async def test_newer_command_cancels_old_power_retry(self):
        r,w=await self.subscribed()
        self.gateway.reading(HID,reading())
        await self.gateway.send(HID,command('power',b'OFF'));await packet(r)
        await self.gateway.send(HID,command('power',b'ON'));await packet(r)
        self.gateway.reading(HID,reading(mode=2))
        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(packet(r),1.4)

    async def test_periodic_reads_do_not_write_settings_or_refresh_state(self):
        clock=Mock(return_value=1000);self.gateway.clock=clock
        r,w=await self.subscribed()
        self.gateway.reading(HID,reading(16,mode=0,lock=1));self.client.reset_mock()
        clock.return_value=1029;self.gateway.maintain_readings()
        w.write(b'\xc0\x00');await w.drain()
        self.assertEqual(await packet(r),(0xd0,b''))
        clock.return_value=1030
        self.gateway.maintain_readings();self.gateway.maintain_readings()
        first,data=await asyncio.wait_for(packet(r),1);_,pos=field(data,0)
        self.assertEqual(json.loads(data[pos:]),{'com.beha.heater':{'enable_notify':[1]}})
        self.assertEqual(self.gateway.last_readings[HID],1000)
        self.assertEqual(self.gateway.snapshots[HID]['heater_mode'],0)
        self.assertNotIn(HID,self.gateway.pending)
        self.assertFalse(any(c.args[0].endswith('/state') or c.args[0].endswith('/last_reading')
                             for c in self.client.publish.call_args_list))
        # Repeated maintenance in the same interval did not queue duplicate reads.
        w.write(b'\xc0\x00');await w.drain()
        self.assertEqual(await packet(r),(0xd0,b''))

    async def test_reading_expires_despite_ping_and_recovers_on_actual_report(self):
        clock=Mock(return_value=1000);self.gateway.clock=clock
        r,w=await self.subscribed()
        self.gateway.reading(HID,reading(mode=0))
        clock.return_value=1089;self.gateway.availability(HID)
        self.assertEqual(self.client.publish.call_args.args[1],'online')
        clock.return_value=1090;self.gateway.maintain_readings()
        await packet(r)
        availability=[c.args[1] for c in self.client.publish.call_args_list if c.args[0].endswith('/availability')]
        self.assertEqual(availability[-1],'offline')
        self.client.reset_mock()
        w.write(b'\xc0\x00');await w.drain();await packet(r)
        self.assertFalse(self.client.publish.called)
        self.gateway.reading(HID,b'{}')
        self.assertEqual(self.gateway.last_readings[HID],1000)
        self.gateway.reading(HID,reading(mode=0))
        self.assertEqual(self.gateway.last_readings[HID],1090)
        self.assertEqual(self.client.publish.call_args.args[1],'online')

    async def test_polling_pauses_during_backend_outage_and_resumes(self):
        clock=Mock(return_value=1000);self.gateway.clock=clock
        r,w=await self.subscribed();clock.return_value=1030
        self.gateway.backend_disconnect();self.gateway.maintain_readings()
        w.write(b'\xc0\x00');await w.drain();self.assertEqual(await packet(r),(0xd0,b''))
        self.gateway.backend_connect();self.gateway.maintain_readings()
        first,data=await asyncio.wait_for(packet(r),1);_,pos=field(data,0)
        self.assertEqual(json.loads(data[pos:]),{'com.beha.heater':{'enable_notify':[1]}})

    async def expect_poll(self, reader):
        first,data=await asyncio.wait_for(packet(reader),1)
        _,pos=field(data,0)
        self.assertEqual(first,0x30)
        self.assertEqual(json.loads(data[pos:]),{'com.beha.heater':{'enable_notify':[1]}})

    async def expect_only_ping(self, reader, writer):
        writer.write(b'\xc0\0')
        await writer.drain()
        self.assertEqual(await asyncio.wait_for(packet(reader),1),(0xd0,b''))

    async def test_three_unanswered_reads_close_only_the_silent_session(self):
        clock=Mock(return_value=1000);self.gateway.clock=clock
        r,w=await self.subscribed()
        self.gateway.reading(HID,reading(mode=0))
        for when in (1030,1060,1090):
            clock.return_value=when
            self.gateway.maintain_readings()
            await self.expect_poll(r)
            self.gateway.reading(HID,b'{}')
            await self.expect_only_ping(r,w)
        clock.return_value=1091
        self.gateway.maintain_readings()
        self.assertIn(HID,self.gateway.sessions)
        other='112233445566'
        other_writer=Mock()
        self.gateway.sessions[other]=other_writer
        self.gateway.subscribed.add(other)
        self.gateway.last_requests[other]=1091
        self.gateway.reading(other,reading())
        with self.assertLogs('beha_gen1',level='WARNING') as logs:
            clock.return_value=1100
            self.gateway.maintain_readings()
        self.assertIn('after 3 polls',logs.output[0])
        self.assertEqual(await asyncio.wait_for(r.read(1),1),b'')
        self.assertNotIn(HID,self.gateway.sessions)
        self.assertNotIn(HID,self.gateway.unanswered)
        self.assertTrue(self.gateway.fresh(other))
        other_writer.close.assert_not_called()
        topic=self.gateway.base(HID)+'/availability'
        self.assertEqual([c.args[1] for c in self.client.publish.call_args_list if c.args[0]==topic][-1],'offline')
        r,w=await self.subscribed()
        self.assertFalse(self.gateway.fresh(HID))
        self.gateway.reading(HID,reading(mode=0))
        self.assertTrue(self.gateway.fresh(HID))

    async def test_silent_initial_subscription_gets_three_full_intervals(self):
        clock=Mock(return_value=0);self.gateway.clock=clock
        r,w=await self.subscribed()
        for when in (30,60):
            clock.return_value=when
            self.gateway.maintain_readings()
            await self.expect_poll(r)
        clock.return_value=89
        self.gateway.maintain_readings()
        await self.expect_only_ping(r,w)
        clock.return_value=90
        self.gateway.maintain_readings()
        self.assertEqual(await asyncio.wait_for(r.read(1),1),b'')

    async def test_third_poll_reply_cancels_reconnect(self):
        clock=Mock(return_value=0);self.gateway.clock=clock
        r,w=await self.subscribed()
        self.gateway.reading(HID,reading())
        for when in (30,60,90):
            clock.return_value=when
            self.gateway.maintain_readings()
            await self.expect_poll(r)
        clock.return_value=91
        self.gateway.reading(HID,reading())
        clock.return_value=100
        self.gateway.maintain_readings()
        await self.expect_only_ping(r,w)
        self.assertTrue(self.gateway.fresh(HID))
        self.assertNotIn(HID,self.gateway.unanswered)

    async def test_broker_reconnect_invalidates_old_reports_commands_and_queued_work(self):
        clock=Mock(return_value=1000);self.gateway.clock=clock
        r,w=await self.subscribed()
        self.gateway.reading(HID,reading(mode=0))
        await self.gateway.send(HID,command('power',b'ON'))
        await asyncio.wait_for(packet(r),1)
        self.gateway.backend_message('beha_gen1/'+HID+'/target/set',b'22',False,time.monotonic())
        self.gateway.request_reading(HID)
        self.gateway.backend_disconnect()
        self.client.reset_mock()
        self.gateway.reading(HID,reading(mode=2))
        self.assertFalse(self.client.publish.called)
        self.assertNotIn(HID,self.gateway.pending)
        self.assertNotIn(HID,self.gateway.last_readings)
        clock.return_value=1001
        self.gateway.backend_connect()
        await self.expect_poll(r)  # No heartbeat needed, even one second later.
        self.gateway.maintain_readings()
        topic=self.gateway.base(HID)+'/availability'
        self.assertEqual({c.args[1] for c in self.client.publish.call_args_list if c.args[0]==topic},{'offline'})
        self.assertFalse(self.gateway.fresh(HID))
        self.assertEqual(self.gateway.unanswered[HID],1)
        self.gateway.reading(HID,reading(mode=2))
        self.assertTrue(self.gateway.fresh(HID))
        self.assertEqual(self.client.publish.call_args.args[1],'online')
        await self.expect_only_ping(r,w)

    async def test_stale_writes_rejected_at_receipt_and_dispatch(self):
        clock=Mock(return_value=0);self.gateway.clock=clock
        r,w=await self.subscribed()
        topic='beha_gen1/'+HID+'/power/set'
        self.gateway.backend_message(topic,b'ON',False,time.monotonic())
        await self.expect_only_ping(r,w)
        self.gateway.reading(HID,reading(mode=0))
        clock.return_value=89
        self.gateway.backend_message(topic,b'ON',False,time.monotonic())
        clock.return_value=90
        self.gateway.backend_message(topic,b'OFF',False,time.monotonic())
        await self.gateway.send(HID,command('target',b'20'))
        await self.expect_only_ping(r,w)
        self.assertNotIn(HID,self.gateway.pending)
        self.gateway.maintain_readings()
        await self.expect_poll(r)
        self.gateway.reading(HID,reading(mode=0))
        self.gateway.backend_message(topic,b'ON',False,time.monotonic())
        _,data=await asyncio.wait_for(packet(r),1)
        _,pos=field(data,0)
        self.assertEqual(json.loads(data[pos:])['com.beha.heater']['heater_mode'],'2')

    async def test_expired_command_never_matches_later_physical_change(self):
        clock=Mock(return_value=1000);self.gateway.clock=clock
        r,w=await self.subscribed()
        self.gateway.reading(HID,reading())
        await self.gateway.send(HID,command('target',b'21'))
        await asyncio.wait_for(packet(r),1)
        self.assertIn(HID,self.gateway.pending)
        clock.return_value+=COMMAND_TIMEOUT
        with self.assertLogs('beha_gen1',level='INFO') as logs:
            self.gateway.reading(HID,reading(21))
        self.assertTrue(any('timed out' in line for line in logs.output))
        self.assertFalse(any('Command confirmed' in line for line in logs.output))
        self.assertNotIn(HID,self.gateway.pending)
        self.assertEqual(self.gateway.snapshots[HID]['target_temperature'],21)

    async def test_deadline_clears_command_even_without_heartbeat_or_reply(self):
        r,w=await self.subscribed()
        self.gateway.reading(HID,reading())
        with patch('beha_gen1.gateway.COMMAND_TIMEOUT',0.05):
            with self.assertLogs('beha_gen1',level='WARNING') as logs:
                await self.gateway.send(HID,command('target',b'22'))
                await asyncio.wait_for(packet(r),1)
                await asyncio.sleep(0.15)
            self.assertNotIn(HID,self.gateway.pending)
            self.assertTrue(any('timed out' in line for line in logs.output))
        await self.expect_only_ping(r,w)

    async def test_expired_lock_cannot_retry_and_temperature_is_never_retried(self):
        clock=Mock(return_value=0);self.gateway.clock=clock
        r,w=await self.subscribed()
        self.gateway.reading(HID,reading())
        await self.gateway.send(HID,command('child_lock',b'ON'))
        await asyncio.wait_for(packet(r),1)
        clock.return_value=COMMAND_TIMEOUT
        await asyncio.sleep(1.4)
        self.assertNotIn(HID,self.gateway.pending)
        await self.expect_only_ping(r,w)
        await self.gateway.send(HID,command('target',b'20'))
        await asyncio.wait_for(packet(r),1)
        await asyncio.sleep(1.4)
        await self.expect_only_ping(r,w)

    async def test_subscription_during_backend_outage_gets_read_after_recovery(self):
        r,w,data=await self.peer();self.gateway.backend_disconnect()
        w.write(frame(0x82,b'\0\1'+string(('devices/'+HID+'/messages/devicebound/#').encode())+b'\0'))
        await w.drain();self.assertEqual(await packet(r),(0x90,b'\0\1\0'))
        w.write(b'\xc0\x00');await w.drain();self.assertEqual(await packet(r),(0xd0,b''))
        self.assertNotIn(HID,self.gateway.last_requests)
        self.gateway.backend_connect();self.gateway.maintain_readings()
        first,data=await asyncio.wait_for(packet(r),1);_,pos=field(data,0)
        self.assertEqual(json.loads(data[pos:]),{'com.beha.heater':{'enable_notify':[1]}})
        self.assertNotIn(HID,self.gateway.last_readings)

    async def test_reconnect_cannot_reuse_old_freshness_or_queued_read(self):
        clock=Mock(return_value=1000);self.gateway.clock=clock
        r,w=await self.subscribed();self.gateway.reading(HID,reading())
        original=self.gateway.sessions[HID]
        new_r,new_w=await self.subscribed()
        self.assertNotIn(HID,self.gateway.last_readings)
        availability=[c.args[1] for c in self.client.publish.call_args_list if c.args[0].endswith('/availability')]
        self.assertEqual(availability[-1],'offline')
        await self.gateway.send(HID,{},original)
        new_w.write(b'\xc0\x00');await new_w.drain()
        self.assertEqual(await packet(new_r),(0xd0,b''))

    async def test_bad_credentials_cannot_replace_valid_session(self):
        r,w=await self.subscribed();original=self.gateway.sessions[HID]
        _,bad,data=await self.peer(b'wrong');self.assertEqual(data,b'\0\5')
        self.assertIs(self.gateway.sessions[HID],original)
    async def test_local_bootstrap_credential_is_accepted(self):
        _,_,data=await self.peer(b'local-test');self.assertEqual(data,b'\0\0')
    async def test_ha_command_roundtrip_requires_actual_report(self):
        r,w=await self.subscribed();self.gateway.reading(HID,reading());self.client.reset_mock()
        self.gateway.backend_message('beha_gen1/'+HID+'/target/set',b'20',False,time.monotonic())
        first,data=await asyncio.wait_for(packet(r),1);topic,pos=field(data,0)
        self.assertEqual(first,0x30);self.assertEqual(json.loads(data[pos:]),{'com.devicedrive.heater':{'target_temperature':'20.0'},'com.beha.heater':{'enable_notify':[1]}})
        self.assertFalse(any(c.args[0].endswith('/state') for c in self.client.publish.call_args_list))
        w.write(frame(0x32,string(('devices/'+HID+'/messages/events/secret-header').encode())+b'\0\7'+reading(20)));await w.drain()
        self.assertEqual(await asyncio.wait_for(packet(r),1),(0x40,b'\0\7'))
        states=[json.loads(c.args[1]) for c in self.client.publish.call_args_list if c.args[0].endswith('/state')]
        self.assertEqual(states[-1]['target_temperature'],20)
        self.assertNotIn('secret-header',str(self.client.publish.call_args_list))
    async def test_retained_delayed_disconnected_commands_not_replayed(self):
        r,w=await self.subscribed()
        self.gateway.reading(HID,reading())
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
        r,w=await self.subscribed();self.gateway.reading(HID,reading());self.client.reset_mock()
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
        self.gateway.reading(HID,reading())
        for mode in (b'OFF',b'ON'):
            await self.gateway.send(HID,command('power',mode))
            first,data=await packet(r);topic,pos=field(data,0)
            prefix='devices/'+HID+'/messages/devicebound/'
            self.assertTrue(topic.decode().startswith(prefix))
            props=parse_qs(topic.decode()[len(prefix):])
            self.assertEqual(props['$.to'],['/devices/'+HID+'/messages/devicebound'])
            ids.append(uuid.UUID(props['$.mid'][0]))
            self.assertEqual(json.loads(data[pos:]),{'com.beha.heater':{'heater_mode':'0' if mode==b'OFF' else '2','enable_notify':[1]}})
        self.assertNotEqual(*ids)
    async def test_new_connection_discards_pending_command(self):
        r,w=await self.subscribed()
        self.gateway.pending[HID]=(time.monotonic(),{'heater_mode':0})
        self.gateway.reading(HID,reading(18))
        new_r,new_w=await self.subscribed()
        new_session=self.gateway.sessions[HID]
        self.assertNotIn(HID,self.gateway.pending)
        self.assertNotIn(HID,self.gateway.snapshots)
        self.assertEqual(await asyncio.wait_for(r.read(1),1),b'')
        new_w.write(b'\xc0\x00');await new_w.drain()
        self.assertEqual(await packet(new_r),(0xd0,b''))
        self.assertIs(self.gateway.sessions[HID],new_session)
        self.assertIn(HID,self.gateway.subscribed)
    async def test_qos_zero_subscription_receives_qos_zero_controls(self):
        r,w,_=await self.peer()
        w.write(frame(0x82,b'\0\1'+string(('devices/'+HID+'/messages/devicebound/#').encode())+b'\0'))
        await w.drain();self.assertEqual(await packet(r),(0x90,b'\0\1\0'))
        first,data=await packet(r);_,pos=field(data,0)
        self.assertEqual(first,0x30)
        self.assertEqual(json.loads(data[pos:]),{'com.beha.heater':{'enable_notify':[1]}})
        self.gateway.reading(HID,reading())
        await self.gateway.send(HID,command('power',b'OFF'))
        first,data=await packet(r);topic,pos=field(data,0)
        self.assertEqual(first,0x30)
        self.assertEqual(json.loads(data[pos:]),{'com.beha.heater':{'heater_mode':'0','enable_notify':[1]}})
    async def test_power_never_resends_target_and_waits_for_report(self):
        r,w=await self.subscribed();self.gateway.reading(HID,reading(18));self.client.reset_mock()
        self.gateway.backend_message('beha_gen1/'+HID+'/power/set',b'OFF',False,time.monotonic())
        first,data=await packet(r);topic,pos=field(data,0)
        self.assertEqual(json.loads(data[pos:]),{'com.beha.heater':{'heater_mode':'0','enable_notify':[1]}})
        self.assertEqual(self.gateway.snapshots[HID]['heater_mode'],2)
        self.assertFalse(self.client.publish.called)
    async def test_child_lock_preserves_off_mode_and_latest_physical_target(self):
        r,w=await self.subscribed();self.gateway.reading(HID,reading(18,mode=0))
        self.gateway.reading(HID,reading(20.5,mode=0));self.client.reset_mock()
        self.gateway.backend_message('beha_gen1/'+HID+'/child_lock/set',b'ON',False,time.monotonic())
        first,data=await packet(r);topic,pos=field(data,0);body=json.loads(data[pos:])
        self.assertEqual(body,{'com.beha.heater':{'child_lock':'1','enable_notify':[1]}})
        self.assertEqual(self.gateway.snapshots[HID]['child_lock'],0)
        self.assertFalse(self.client.publish.called)
    async def test_unusable_target_is_not_resent_with_power(self):
        r,w=await self.subscribed();self.gateway.reading(HID,reading(0,mode=0))
        self.gateway.backend_message('beha_gen1/'+HID+'/power/set',b'ON',False,time.monotonic())
        first,data=await packet(r);topic,pos=field(data,0)
        self.assertEqual(json.loads(data[pos:]),{'com.beha.heater':{'heater_mode':'2','enable_notify':[1]}})
    async def test_command_from_replaced_session_is_not_sent_to_new_connection(self):
        r,w=await self.subscribed();original=self.gateway.sessions[HID]
        new_r,new_w=await self.subscribed()
        self.gateway.reading(HID,reading())
        await self.gateway.send(HID,command('power',b'OFF'),original)
        new_w.write(b'\xc0\x00');await new_w.drain()
        self.assertEqual(await packet(new_r),(0xd0,b''))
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
