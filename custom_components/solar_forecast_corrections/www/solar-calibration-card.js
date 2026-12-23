/* Solar Forecast Corrections: local, read-only daily calibration evidence. */
const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt = (n, digits=2) => Number.isFinite(n) ? n.toFixed(digits) : '—';
const mean = values => values.length ? values.reduce((a,b)=>a+b,0)/values.length : NaN;
const sampleSD = values => values.length > 1 ? Math.sqrt(values.reduce((s,x)=>s+(x-mean(values))**2,0)/(values.length-1)) : NaN;
const valid = row => typeof row.predicted_kwh === 'number' && Number.isFinite(row.predicted_kwh) && row.predicted_kwh >= 0 && (row.actual_kwh === null || (typeof row.actual_kwh === 'number' && Number.isFinite(row.actual_kwh) && row.actual_kwh >= 0));
export function summarize(rows) {
  const pairs=rows.filter(r=>r.included && Number.isFinite(r.actual_kwh));
  const xs=pairs.map(r=>r.predicted_kwh), ys=pairs.map(r=>r.actual_kwh);
  const xm=mean(xs), ym=mean(ys);
  const xx=xs.reduce((s,x)=>s+(x-xm)**2,0), yy=ys.reduce((s,y)=>s+(y-ym)**2,0);
  const correlation=pairs.length>=3 && xx>0 && yy>0 ? pairs.reduce((s,r)=>s+(r.predicted_kwh-xm)*(r.actual_kwh-ym),0)/Math.sqrt(xx*yy) : NaN;
  const errors=pairs.map(r=>r.actual_kwh-r.predicted_kwh);
  const maximum=Math.max(0,...xs), minimum=Math.min(maximum,...xs);
  const names=['Lower','Middle','Higher'];
  const bands=names.map((name,i)=>{
    const low=minimum+(maximum-minimum)*i/3, high=minimum+(maximum-minimum)*(i+1)/3;
    const selected=pairs.filter(r=>maximum===minimum ? i===0 : r.predicted_kwh>=low && (i===2 ? r.predicted_kwh<=high : r.predicted_kwh<high));
    const ratios=selected.filter(r=>r.predicted_kwh>0).map(r=>100*r.actual_kwh/r.predicted_kwh);
    return {name,low,high,count:selected.length,ratio:mean(ratios),scatter:sampleSD(ratios)};
  });
  return {count:pairs.length,correlation,bias:mean(errors),mae:mean(errors.map(Math.abs)),bands};
}

class SolarCalibrationCard extends HTMLElement {
  constructor(){super();this.attachShadow({mode:'open'});this._selected=null;}
  static getConfigElement(){return document.createElement('solar-calibration-card-editor');}
  static getStubConfig(){return {type:'custom:solar-calibration-card'};}
  setConfig(config){if(config.entity && typeof config.entity!=='string')throw Error('entity must be a sensor ID');this._config={...config};this._selected=null;this.render();}
  set hass(hass){this._hass=hass;this.render();}
  getCardSize(){return 9;}
  getGridOptions(){return {columns:12,min_columns:6,rows:10,min_rows:8};}
  render(){
    if(!this._config || !this._hass)return;
    const entities=Object.entries(this._hass.states).filter(([,s])=>s.attributes?.calibration_data_version===1);
    const id=this._config.entity || (entities.length===1 ? entities[0][0] : '');
    const state=this._hass.states[id];
    const available=state?.attributes?.calibration_data_version===1;
    const all=available ? (state.attributes.calibration_points || []).filter(valid) : [];
    const rows=all.filter(r=>r.actual_kwh!==null && (this._excluded || r.included));
    const stats=summarize(all);
    const max=Math.max(1,...rows.flatMap(r=>[r.predicted_kwh,r.actual_kwh]))*1.08;
    const x=v=>58+v/max*440, y=v=>302-v/max*260;
    const ticks=Array.from({length:5},(_,i)=>max*i/4);
    const dateFormat=value=>{try{return new Intl.DateTimeFormat(this._hass.locale?.language || 'en',{dateStyle:'medium'}).format(new Date(value+'T12:00:00'));}catch{return value;}};
    const selected=all.find(r=>r.date===this._selected);
    this.shadowRoot.innerHTML=`
    <style>
      :host{display:block;color:var(--primary-text-color,#222)}ha-card{display:block;padding:16px;box-sizing:border-box;background:var(--ha-card-background,var(--card-background-color,#fff));border-radius:var(--ha-card-border-radius,12px)}
      h2{font-size:20px;font-weight:500;margin:0 0 6px}p{font-size:13px;line-height:1.5;margin:8px 0;color:var(--secondary-text-color,#666)}
      select{max-width:100%;padding:8px;background:var(--card-background-color,#fff);color:inherit;border:1px solid var(--divider-color,#ccc);border-radius:6px} .controls{display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin:12px 0;font-size:13px}
      .metrics{display:flex;gap:12px;flex-wrap:wrap;font-size:13px;margin:12px 0}.metrics b{display:block;font-size:18px}
      svg{width:100%;height:auto;display:block;overflow:visible}svg text{fill:var(--secondary-text-color,#666);font-size:12px}.grid{stroke:var(--divider-color,#ddd);stroke-width:1}.ideal{stroke:var(--primary-text-color,#555);stroke-dasharray:5 4;opacity:.6}circle{cursor:pointer;stroke:var(--card-background-color,#fff);stroke-width:1.5}circle:focus{outline:none;stroke:var(--primary-text-color,#000);stroke-width:4}.detail{min-height:76px;background:var(--secondary-background-color,#f5f5f5);padding:10px;border-radius:8px;font-size:13px;line-height:1.5;overflow-wrap:anywhere}
      table{border-collapse:collapse;width:100%;font-size:12px;margin:10px 0}th,td{text-align:right;padding:7px 3px;border-bottom:1px solid var(--divider-color,#ddd)}th:first-child,td:first-child{text-align:left} .legend{font-size:12px;display:flex;gap:14px;flex-wrap:wrap}.blue{color:#2196f3}.orange{color:#d87500}.muted{color:var(--secondary-text-color,#666)} summary{cursor:pointer;font-size:13px}details{margin-top:12px} .records{max-height:220px;overflow:auto} .record{font-size:12px;padding:6px 0;border-bottom:1px solid var(--divider-color,#ddd)}
      @media(max-width:400px){ha-card{padding:12px}.metrics{gap:10px}.metrics b{font-size:16px}th,td{padding:7px 2px;font-size:11px}}
    </style><ha-card><h2>${escape(this._config.title || 'Solar daily calibration')}</h2>
    <p>Early raw forecast for today versus completed-day production. Each point is one day, before correction.</p>
    <div class="controls"><label>Solar unit <select id="entity"><option value="">Select a calibration sensor</option>${entities.map(([eid,s])=>`<option value="${escape(eid)}" ${eid===id?'selected':''}>${escape(s.attributes.friendly_name || eid)}</option>`).join('')}</select></label></div>
    ${!available ? '<p>Select this unit’s Daily calibration sensor. Update Solar Forecast Corrections if no sensors appear.</p>' : `
    <div class="metrics"><span><b>${stats.count}</b>Eligible days</span><span><b>${fmt(stats.correlation)}</b>Pearson r</span><span><b>${fmt(stats.bias)} kWh</b>Actual − predicted</span><span><b>${fmt(stats.mae)} kWh</b>Mean absolute error</span></div>
    <div class="controls"><label><input id="excluded" type="checkbox" ${this._excluded?'checked':''}> Show excluded paired days</label><span>${all.length-stats.count} excluded or incomplete</span></div>
    ${rows.length ? `<svg viewBox="0 0 530 355" role="group" aria-label="Predicted versus observed daily energy scatter plot">
      ${ticks.map(t=>`<path class="grid" d="M58 ${y(t)}H498 M${x(t)} 42V302"/><text x="50" y="${y(t)+4}" text-anchor="end">${fmt(t,1)}</text><text x="${x(t)}" y="321" text-anchor="middle">${fmt(t,1)}</text>`).join('')}
      <path class="ideal" d="M58 302L498 42"/><text x="280" y="27">Dashed: actual = predicted</text>
      <text x="278" y="347" text-anchor="middle">Predicted daily energy (kWh)</text><text transform="translate(14 172) rotate(-90)" text-anchor="middle">Observed daily energy (kWh)</text>
      ${rows.map(r=>`<circle data-date="${escape(r.date)}" tabindex="0" role="button" aria-label="${escape(dateFormat(r.date))}: predicted ${fmt(r.predicted_kwh)}, observed ${fmt(r.actual_kwh)} kWh${r.included?'':', excluded'}" cx="${x(r.predicted_kwh)}" cy="${y(r.actual_kwh)}" r="${r.date===this._selected?7:5}" fill="${r.included?(r.actual_kwh<r.predicted_kwh?'#d87500':'#2196f3'):'#888'}" opacity="${r.included?'.8':'.4'}"><title>${escape(dateFormat(r.date))}</title></circle>`).join('')}</svg>` : '<p>No completed-day pairs yet. Configure a production energy counter; the archive needs an early forecast and complete production history for each day.</p>'}
    <div class="legend"><span class="orange">● Forecast above actual</span><span class="blue">● Actual above forecast</span><span class="muted">● Excluded (optional)</span></div>
    <div class="detail" id="detail" aria-live="polite">${this.detail(selected,dateFormat)}</div>
    <h3 style="font-size:15px;margin-bottom:4px">Does lower forecast energy have more scatter?</h3>
    <table><thead><tr><th>Forecast band</th><th>Days</th><th>Actual /<br>predicted</th><th>Scatter<br>(pp)</th></tr></thead><tbody>${stats.bands.map(b=>`<tr><td>${b.name}<br><span class="muted">${fmt(b.low,1)}–${fmt(b.high,1)} kWh</span></td><td>${b.count}</td><td>${fmt(b.ratio,1)}%</td><td>${fmt(b.scatter,1)}</td></tr>`).join('')}</tbody></table>
    <p>Forecast bands split the observed forecast range into thirds. Scatter is the sample standard deviation of actual/predicted percentages, in percentage points; higher means fuzzier. At least two days are needed per band. Low forecast energy is a cloudiness proxy, also affected by season and shading.</p>
    <p>These are all eligible Today pairs, not only the similar-energy, age-weighted neighbours selected for today’s fitted factor. Pearson r measures association, not accuracy. Snapshots are fixed before ${escape(state.attributes.calibration_capture_hour ?? 4)}:00 local time; retention ${escape(state.attributes.calibration_lookback_days ?? 60)} days.</p>
    <details><summary>Excluded and incomplete days (${all.length-stats.count})</summary><div class="records">${all.filter(r=>!r.included).map(r=>`<div class="record"><b>${escape(dateFormat(r.date))}</b>: ${escape(r.reason)}</div>`).join('') || '<p>None</p>'}</div></details>`}
    </ha-card>`;
    this.shadowRoot.querySelector('#entity').onchange=e=>{this._config={...this._config,entity:e.target.value};this._selected=null;this.render();};
    const checkbox=this.shadowRoot.querySelector('#excluded');if(checkbox)checkbox.onchange=e=>{this._excluded=e.target.checked;this.render();};
    this.shadowRoot.querySelectorAll('circle[data-date]').forEach(circle=>{
      const show=()=>{this._selected=circle.dataset.date;this.shadowRoot.querySelector('#detail').innerHTML=this.detail(all.find(r=>r.date===this._selected),dateFormat);};
      circle.onpointerenter=show;circle.onfocus=show;circle.onclick=show;circle.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();show();}};
    });
  }
  detail(row,dateFormat){
    if(!row)return 'Hover, tap or focus a point to inspect its day. Below the diagonal means the raw forecast overestimated production.';
    return `<b>${escape(dateFormat(row.date))}</b> · ${row.included?'Eligible for calibration':'Excluded: '+escape(row.reason)}<br>Predicted <b>${fmt(row.predicted_kwh)} kWh</b> · Observed <b>${fmt(row.actual_kwh)} kWh</b> · Actual − predicted <b>${fmt(row.actual_kwh-row.predicted_kwh)} kWh</b><br>Actual / predicted ${fmt(100*row.actual_kwh/row.predicted_kwh,1)}% · Snapshot ${escape(row.captured_at)} · ${escape(row.origin)}`;
  }
}
class SolarCalibrationEditor extends HTMLElement {
  constructor(){super();this.attachShadow({mode:'open'});}
  setConfig(config){this._config={...config};this.render();}
  set hass(hass){this._hass=hass;this.render();}
  render(){if(!this._config||!this._hass)return;const sensors=Object.entries(this._hass.states).filter(([,s])=>s.attributes?.calibration_data_version===1);
    this.shadowRoot.innerHTML=`<style>label{display:block;margin:12px 0}input,select{display:block;box-sizing:border-box;width:100%;padding:10px;color:var(--primary-text-color);background:var(--card-background-color);border:1px solid var(--divider-color)}</style><label>Title<input id="title" value="${escape(this._config.title || '')}" placeholder="Solar daily calibration"></label><label>Daily calibration sensor<select id="entity"><option value="">Auto-select if only one unit</option>${sensors.map(([id,s])=>`<option value="${escape(id)}" ${id===this._config.entity?'selected':''}>${escape(s.attributes.friendly_name||id)}</option>`).join('')}</select></label>`;
    for(const id of ['title','entity'])this.shadowRoot.getElementById(id).onchange=e=>{this._config={...this._config,[id]:e.target.value};this.dispatchEvent(new CustomEvent('config-changed',{detail:{config:this._config},bubbles:true,composed:true}));};
  }
}
if(!customElements.get('solar-calibration-card'))customElements.define('solar-calibration-card',SolarCalibrationCard);
if(!customElements.get('solar-calibration-card-editor'))customElements.define('solar-calibration-card-editor',SolarCalibrationEditor);
window.customCards=window.customCards||[];
if(!window.customCards.some(c=>c.type==='solar-calibration-card'))window.customCards.push({type:'solar-calibration-card',name:'Solar Daily Calibration',description:'Inspect raw predicted versus observed daily solar energy and scatter by forecast level.',preview:true});
