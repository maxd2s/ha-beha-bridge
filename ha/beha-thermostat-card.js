/* Native HA thermostat with confirmed controls and immediate pending feedback. */
class BehaThermostatCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: 'open' });
    this.shadowRoot.innerHTML = `
      <style>
        :host { display:block; position:relative; height:100%; }
        #dial { height:100%; }
        button { position:absolute; z-index:1; left:4px; top:4px;
          width:40px; height:40px; padding:0; justify-content:center;
          display:flex; align-items:center; gap:6px; cursor:pointer;
          border:1px solid transparent; border-radius:50%;
          background:transparent;
          color:var(--secondary-text-color); font:500 11px var(--paper-font-body1_-_font-family, sans-serif); }
        button:hover:not(:disabled) { background:var(--secondary-background-color); }
        button[aria-checked="true"] { color:var(--primary-color); border-color:var(--primary-color); }
        button:focus-visible { outline:2px solid var(--primary-color); outline-offset:3px; }
        button:disabled { opacity:.45; cursor:default; }
        ha-icon { --mdc-icon-size:20px; }
        #pending { position:absolute; z-index:2; top:10px; right:10px;
          display:flex; align-items:center; gap:5px; padding:4px 7px;
          border-radius:12px; background:var(--card-background-color);
          color:var(--secondary-text-color); font:500 11px sans-serif;
          pointer-events:none; }
        #pending[hidden] { display:none; }
        #pending ha-icon { --mdc-icon-size:15px; animation:spin 1s linear infinite; }
        @keyframes spin { to { transform:rotate(360deg); } }
        @media (prefers-reduced-motion:reduce) { #pending ha-icon { animation:none; } }
      </style>
      <div id="dial"></div>
      <button type="button" role="switch" aria-label="Child lock" disabled>
        <ha-icon icon="mdi:lock-open-variant-outline"></ha-icon>
      </button>
      <div id="pending" role="status" aria-live="polite" hidden>
        <ha-icon icon="mdi:loading"></ha-icon><span></span>
      </div>`;
    this._button = this.shadowRoot.querySelector('button');
    this._button.addEventListener('click', () => this._toggle());
    // Native features may use HA's API context instead of card.hass.callService.
    // Capture their public value event so mouse and keyboard use the same path.
    this.shadowRoot.addEventListener('value-changed', event => this._modeSelection(event), true);
  }
  setConfig(config) {
    if (!config.entity?.startsWith('climate.') || !config.child_lock_entity?.startsWith('switch.')) {
      throw new Error('Specify a climate entity and child_lock_entity switch');
    }
    this._config = config;
    this._build();
  }
  async _build() {
    const helpers = await window.loadCardHelpers();
    if (!this._card) {
      this._card = helpers.createCardElement({ type:'thermostat', entity:this._config.entity });
      this.shadowRoot.getElementById('dial').replaceChildren(this._card);
    }
    this._card.setConfig({ type:'thermostat', entity:this._config.entity,
      name:this._config.name, show_current_as_primary:true,
      features:[{type:'climate-hvac-modes', hvac_modes:['off','heat']}] });
    if (this._hass) this.hass = this._hass;
  }
  set hass(hass) {
    this._hass = hass;
    if (this._modePending) {
      const state = hass.states[this._config.entity];
      if (state?.state === this._modePending.mode && this._readingStamp(hass) !== this._modePending.before) {
        clearTimeout(this._modeTimer); this._modePending = null;
      } else if (['unavailable','unknown'].includes(state?.state)) {
        clearTimeout(this._modeTimer); this._modePending = null;
        this._notify('Heater disconnected before confirming power.');
      }
    }
    if (this._card) this._card.hass = hass;
    if (this._modeControl) this._modeControl.value = hass.states[this._config.entity]?.state;
    const state = hass.states[this._config?.child_lock_entity]?.state;
    if (this._pending === state) { clearTimeout(this._timer); this._pending = null; }
    this._button.disabled = !['on','off'].includes(state) || Boolean(this._pending);
    this._button.setAttribute('aria-checked', String(state === 'on'));
    this._button.setAttribute('aria-busy', String(Boolean(this._pending)));
    const label = `${this._config?.name || 'Heater'} child lock: ${state || 'unavailable'}`;
    this._button.setAttribute('aria-label',label);
    this._button.title = this._pending ? 'Waiting for heater confirmation' : label;
    this._button.querySelector('ha-icon').setAttribute('icon', state === 'on' ? 'mdi:lock' : 'mdi:lock-open-variant-outline');
    const pending = this.shadowRoot.getElementById('pending');
    pending.hidden = !this._modePending && !this._pending;
    pending.querySelector('span').textContent = this._modePending
      ? (this._modePending.mode === 'off' ? 'Turning off…' : 'Turning on…')
      : this._pending ? (this._pending === 'on' ? 'Locking…' : 'Unlocking…') : '';
  }
  _readingStamp(hass) {
    const reading = this._config.last_reading_entity || `sensor.${this._config.entity.slice(8)}_last_reading`;
    return hass.states[reading]?.state || hass.states[this._config.entity]?.last_updated;
  }
  async _modeSelection(event) {
    const path = event.composedPath();
    const mode = event.detail?.value;
    if (!path.some(node => node.localName === 'hui-climate-hvac-modes-card-feature') ||
        !['off','heat'].includes(mode)) return;
    event.stopImmediatePropagation();
    this._modeControl = path[0];
    const actual = this._hass.states[this._config.entity]?.state;
    this._modeControl.value = actual;
    if (!['off','heat'].includes(actual) || (!this._modePending && actual === mode)) return;
    try {
      await this._cardService('climate', 'set_hvac_mode', {entity_id:this._config.entity, hvac_mode:mode});
    } catch (error) {
      this._notify(`Could not change power: ${error.message || error}`);
    }
  }
  async _cardService(domain, service, data, ...rest) {
    const entities = Array.isArray(data?.entity_id) ? data.entity_id : [data?.entity_id];
    if (domain !== 'climate' || service !== 'set_hvac_mode' ||
        !entities.includes(this._config.entity) || !['off','heat'].includes(data.hvac_mode)) {
      return this._hass.callService(domain, service, data, ...rest);
    }
    if (this._modePending?.mode === data.hvac_mode) return;
    const pending = {mode:data.hvac_mode, before:this._readingStamp(this._hass)};
    clearTimeout(this._modeTimer);
    this._modePending = pending;
    this._modeTimer = setTimeout(() => {
      if (this._modePending !== pending) return;
      this._modePending = null;
      this.hass = this._hass;
      this._notify('Power was not confirmed by the heater. Please retry.');
    }, 45000);
    this.hass = this._hass;
    try {
      return await this._hass.callService(domain, service, data, ...rest);
    } catch (error) {
      if (this._modePending === pending) {
        clearTimeout(this._modeTimer); this._modePending = null; this.hass = this._hass;
      }
      throw error;
    }
  }
  disconnectedCallback() {
    clearTimeout(this._timer); clearTimeout(this._modeTimer);
    this._pending = null; this._modePending = null;
  }
  _notify(message) {
    this.dispatchEvent(new CustomEvent('hass-notification', { bubbles:true, composed:true, detail:{ message } }));
  }
  async _toggle() {
    const state = this._hass?.states[this._config.child_lock_entity]?.state;
    if (!['on','off'].includes(state) || this._pending) return;
    this._pending = state === 'on' ? 'off' : 'on';
    this.hass = this._hass;
    this._timer = setTimeout(() => {
      this._pending = null;
      this.hass = this._hass;
      this._notify('Child lock was not confirmed by the heater. Please retry.');
    }, 45000);
    try {
      await this._hass.callService('switch', this._pending === 'on' ? 'turn_on' : 'turn_off',
        { entity_id:this._config.child_lock_entity });
    } catch (error) {
      clearTimeout(this._timer); this._pending = null; this.hass = this._hass;
      this._notify(`Could not change child lock: ${error.message || error}`);
    }
  }
  getCardSize() { return 7; }
  getGridOptions() { return {columns:12, rows:6, min_columns:6, min_rows:4}; }
}
if (!customElements.get('beha-thermostat-card')) customElements.define('beha-thermostat-card',BehaThermostatCard);
