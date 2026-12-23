import test from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import {readFile} from 'node:fs/promises';
import {resolve} from 'node:path';
import {createRequire} from 'node:module';
const require=createRequire(import.meta.url);
const {chromium}=process.env.PLAYWRIGHT_MODULE ? require(process.env.PLAYWRIGHT_MODULE) : require('@playwright/test');

test('scatter evidence, statistics, exclusions, editor, touch and mobile layout',async()=>{
  const js=await readFile(resolve('custom_components/solar_forecast_corrections/www/solar-calibration-card.js'));
  const server=createServer((req,res)=>{res.setHeader('Content-Type',req.url==='/'?'text/html':'text/javascript');res.end(req.url==='/'?'<html><body style="margin:0"><script type="module" src="/card.js"></script></body></html>':js);});
  await new Promise(r=>server.listen(0,'127.0.0.1',r));let browser;
  try{
    browser=await chromium.launch({headless:true,...(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{})});
    const page=await browser.newPage({viewport:{width:360,height:1000},hasTouch:true});
    const errors=[];page.on('pageerror',e=>errors.push(e.message));
    await page.goto(`http://127.0.0.1:${server.address().port}/`);
    await page.evaluate(async()=>{
      await customElements.whenDefined('solar-calibration-card');
      const {summarize}=await import('/card.js');
      const row=(date,p,a,included=true,reason='')=>({date,predicted_kwh:p,actual_kwh:a,included,reason,captured_at:date+'T01:00:00+11:00',origin:'live_snapshot'});
      window.rows=[row('2026-12-01',10,5),row('2026-12-02',10,10),row('2026-12-03',40,40),row('2026-12-04',40,40),row('2026-12-05',30,0,false,'Curtailment'),row('2026-12-06',15,null,false,'Complete production history missing')];
      window.stats=summarize(rows);
      window.card=document.createElement('solar-calibration-card');
      window.ha={locale:{language:'en'},states:{'sensor.unit_daily':{state:'Calibrated',attributes:{calibration_data_version:1,calibration_points:rows,friendly_name:'Goodwe Daily calibration',calibration_lookback_days:60,calibration_capture_hour:4}}}};
      card.setConfig({type:'custom:solar-calibration-card'});card.hass=ha;document.body.append(card);
    });
    const card=page.locator('solar-calibration-card');
    assert.equal(await card.locator('circle').count(),4);
    const stats=await page.evaluate(()=>window.stats);
    assert.equal(stats.count,4);assert.equal(stats.bias,-1.25);assert.equal(stats.mae,1.25);
    assert.ok(stats.bands[0].scatter>35);assert.equal(stats.bands[2].scatter,0);
    await card.locator('circle').first().tap();assert.match(await card.locator('#detail').innerText(),/5.00 kWh/);
    await card.locator('circle').nth(2).focus();assert.match(await card.locator('#detail').innerText(),/40.00 kWh/);
    await card.getByLabel('Show excluded paired days').check();assert.equal(await card.locator('circle').count(),5);
    await card.locator('circle').last().focus();assert.match(await card.locator('#detail').innerText(),/Curtailment/);
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
    await page.evaluate(()=>{const editor=document.createElement('solar-calibration-card-editor');editor.setConfig({type:'custom:solar-calibration-card'});editor.hass=ha;editor.addEventListener('config-changed',e=>window.saved=e.detail.config);document.body.append(editor);});
    await page.locator('solar-calibration-card-editor').getByLabel('Daily calibration sensor').selectOption('sensor.unit_daily');
    assert.equal(await page.evaluate(()=>window.saved.entity),'sensor.unit_daily');
    await page.evaluate(()=>{ha.states['sensor.unit_daily'].attributes.calibration_points=[];card.hass={...ha};});
    assert.match(await card.locator("ha-card").innerText(),/No completed-day pairs/);assert.equal(await card.locator('circle').count(),0);
    await page.evaluate(()=>{ha.states['sensor.unit_daily'].attributes.calibration_points=rows;card.hass={...ha};});
    await page.screenshot({path:'calibration-card-test.png',fullPage:true});
    assert.deepEqual(errors,[]);
  }finally{await browser?.close();await new Promise(r=>server.close(r));}
});
