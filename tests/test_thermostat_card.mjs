import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

const source=readFileSync(new URL('../ha/beha-thermostat-card.js',import.meta.url),'utf8');
function fixture() {
  const timers=new Map(); let next=0, Card;
  class Element {
    constructor(){this.nodes=new Map();this.attrs={};}
    querySelector(key){if(!this.nodes.has(key))this.nodes.set(key,new Element());return this.nodes.get(key);}
    getElementById(key){return this.querySelector('#'+key);}
    addEventListener(){} setAttribute(k,v){this.attrs[k]=v;} replaceChildren(){}
    attachShadow(){this.shadowRoot=new Element();} dispatchEvent(e){this.events??=[];this.events.push(e);}
  }
  const native={setConfig(){}};
  vm.runInNewContext(source,{HTMLElement:Element,CustomEvent:class {constructor(type,opts){this.type=type;this.detail=opts.detail;}},
    customElements:{get(){return false;},define(n,c){Card=c;}},window:{loadCardHelpers:async()=>({createCardElement:()=>native})},
    setTimeout(fn){timers.set(++next,fn);return next;},clearTimeout(id){timers.delete(id);}});
  const card=new Card();card._config={entity:'climate.beha_lan_test',child_lock_entity:'switch.test',name:'Kitchen'};card._card=native;
  const calls=[];
  const state=(mode='off',stamp='one')=>({states:{'climate.beha_lan_test':{state:mode,last_updated:stamp},
    'sensor.beha_lan_test_last_reading':{state:stamp},'switch.test':{state:'off'}},
    callService:async(...args)=>{calls.push(args);return 'accepted';}});
  card.hass=state();
  const send=(mode)=>card._cardService('climate','set_hvac_mode',{entity_id:card._config.entity,hvac_mode:mode});
  return {card,native,state,calls,timers,send,badge:card.shadowRoot.getElementById('pending')};
}
test('power feedback is immediate; service success and old state do not confirm',async()=>{
 const f=fixture();await f.send('heat');assert.equal(f.badge.hidden,false);assert.equal(f.native.hass.states[f.card._config.entity].state,'off');
 f.card.hass=f.state('heat','one');assert.equal(f.badge.hidden,false);
 f.card.hass=f.state('heat','two');assert.equal(f.badge.hidden,true);assert.equal(f.timers.size,0);
});
test('duplicate clicks are suppressed; opposite request stays pending until fresh matching report',async()=>{
 const f=fixture();await f.send('heat');await f.send('heat');assert.equal(f.calls.length,1);
 await f.send('off');assert.equal(f.calls.length,2);assert.equal(f.badge.hidden,false);
 f.card.hass=f.state('heat','two');assert.equal(f.badge.hidden,false);
 f.card.hass=f.state('off','three');assert.equal(f.badge.hidden,true);
});
test('timeout and disconnect clear pending without changing real state',async()=>{
 const f=fixture();await f.send('heat');[...f.timers.values()][0]();assert.equal(f.badge.hidden,true);
 assert.match(f.card.events[0].detail.message,/not confirmed/);assert.equal(f.native.hass.states[f.card._config.entity].state,'off');
 await f.send('heat');f.card.hass=f.state('unavailable','two');assert.equal(f.badge.hidden,true);
 assert.match(f.card.events.at(-1).detail.message,/disconnected/);
});
test('service failure clears pending and unrelated calls pass through',async()=>{
 const f=fixture();f.card._hass.callService=async()=>{throw Error('rejected');};await assert.rejects(f.send('heat'),/rejected/);
 assert.equal(f.badge.hidden,true);assert.equal(f.timers.size,0);
 f.card.hass=f.state();assert.equal(await f.native.hass.callService('climate','set_temperature',{entity_id:f.card._config.entity,temperature:18}),'accepted');
 assert.equal(f.badge.hidden,true);assert.equal(f.calls.length,1);
});
test('removing card cancels pending timers',async()=>{
 const f=fixture();await f.send('heat');f.card.disconnectedCallback();assert.equal(f.timers.size,0);assert.equal(f.card._modePending,null);
});

test('native mode event is captured once and temperature events are untouched',async()=>{
 const f=fixture();let stopped=0;const control={localName:'ha-control-select',value:'heat'};
 await f.card._modeSelection({detail:{value:'heat'},composedPath:()=>[control,{localName:'hui-climate-hvac-modes-card-feature'}],stopImmediatePropagation(){stopped++;}});
 assert.equal(stopped,1);assert.equal(f.calls.length,1);assert.equal(control.value,'off');assert.equal(f.badge.hidden,false);
 await f.card._modeSelection({detail:{value:20},composedPath:()=>[control],stopImmediatePropagation(){stopped++;}});
 assert.equal(stopped,1);assert.equal(f.calls.length,1);
 f.card.hass=f.state('heat','two');assert.equal(control.value,'heat');assert.equal(f.badge.hidden,true);
});
