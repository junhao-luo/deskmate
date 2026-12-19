// Builds node-red/flow.json: the DeskMate "module status" dashboard tab.
// Run: node node-red/build_flow.js   (then import flow.json in Node-RED, or POST it to /flow)
const fs = require('fs');
const path = require('path');

const ROOT = 'course/115-1/D1478289/deskmate/';
const TAB = 'dm_tab';

// One status function keeps the latest message from every topic in flow context,
// then turns it into one row per module for the table below.
const statusFn = `
const now = Date.now();
const s = flow.get('dm') || {};
if (msg.topic && msg.topic.startsWith('${ROOT}')) {
    const key = msg.topic.slice(${ROOT.length});   // e.g. body/sensors
    s[key] = { v: msg.payload, t: now };
    flow.set('dm', s);
}
const fresh = (k, ms) => s[k] && now - s[k].t < ms;
const online = (dev) => s[dev + '/status'] && s[dev + '/status'].v === 'online';
const body = fresh('body/sensors', 15000) ? s['body/sensors'].v : null;
const head = fresh('head/sound', 5000) ? s['head/sound'].v : null;

function sensor(name, dev, data, field, fmt) {
    if (!online(dev)) return { name, state: 'offline', text: dev + ' board offline' };
    if (!data) return { name, state: 'stale', text: 'no data yet' };
    const v = data[field];
    if (v === null || v === undefined) return { name, state: 'fail', text: 'read failed' };
    return { name, state: 'ok', text: fmt(v) };
}
function board(name, dev, extra) {
    const st = s[dev + '/status'];
    if (!st) return { name, state: 'stale', text: 'never seen' };
    return { name, state: st.v === 'online' ? 'ok' : 'offline', text: st.v + extra };
}

msg.payload = [
    board('Body ESP32 (WROOM-32)', 'body', ''),
    sensor('CO₂ / temp / humidity (SCD41)', 'body', body, 'co2',
           v => v + ' ppm · ' + body.temp + ' °C · ' + body.hum + ' %'),
    sensor('Distance (HC-SR04)', 'body', body, 'dist_cm', v => v + ' cm'),
    sensor('Light (photoresistor)', 'body', body, 'light', v => String(v)),
    sensor('Table edge (TCRT5000)', 'body', body, 'edge', v => v ? 'EDGE: no table below!' : 'table below'),
    sensor('Mic on body (INMP441)', 'body', body, 'mic', v => String(v)),
    board('Head ESP32-S3 CAM', 'head', ''),
    sensor('Mic on head (INMP441)', 'head', head, 'mic', v => String(v)),
];
return msg;
`;

const template = `
<style>
 .dm td { padding: 6px 10px; border-bottom: 1px solid #ddd; }
 .dm .dot { display:inline-block; width:14px; height:14px; border-radius:50%; }
 .dm .ok { background:#2e9e44; } .dm .fail { background:#d64545; }
 .dm .offline { background:#555; } .dm .stale { background:#e0a100; }
</style>
<table class="dm" style="width:100%; border-collapse:collapse">
 <tr ng-repeat="m in msg.payload">
  <td><span class="dot {{m.state}}"></span></td>
  <td><b>{{m.name}}</b></td>
  <td>{{m.text}}</td>
 </tr>
</table>
<p style="font-size:12px;color:#777">green = OK · red = read failed · grey = board offline · amber = no data</p>
`;

const flow = [
  { id: TAB, type: 'tab', label: 'DeskMate status', info: 'Live status of every DeskMate module over MQTT' },
  { id: 'dm_broker', type: 'mqtt-broker', name: 'DeskMate broker (local Mosquitto)', broker: '127.0.0.1', port: '1883',
    clientid: '', autoConnect: true, usetls: false, protocolVersion: 4, keepalive: 60, cleansession: true },
  { id: 'dm_ui_tab', type: 'ui_tab', name: 'DeskMate', icon: 'dashboard', order: 1, disabled: false, hidden: false },
  { id: 'dm_ui_group', type: 'ui_group', name: 'Module status', tab: 'dm_ui_tab', order: 1, disp: true, width: 12, collapse: false },
  { id: 'dm_in_status', type: 'mqtt in', z: TAB, name: '+/status', topic: ROOT + '+/status', qos: '1', datatype: 'utf8',
    broker: 'dm_broker', nl: false, rap: true, inputs: 0, x: 150, y: 80, wires: [['dm_fn']] },
  { id: 'dm_in_sensors', type: 'mqtt in', z: TAB, name: 'body/sensors', topic: ROOT + 'body/sensors', qos: '0', datatype: 'json',
    broker: 'dm_broker', nl: false, rap: true, inputs: 0, x: 150, y: 140, wires: [['dm_fn']] },
  { id: 'dm_in_sound', type: 'mqtt in', z: TAB, name: 'head/sound', topic: ROOT + 'head/sound', qos: '0', datatype: 'json',
    broker: 'dm_broker', nl: false, rap: true, inputs: 0, x: 150, y: 200, wires: [['dm_fn']] },
  { id: 'dm_tick', type: 'inject', z: TAB, name: 'every 2 s', repeat: '2', once: true, onceDelay: '1', topic: '', payload: '',
    payloadType: 'date', props: [{ p: 'payload' }], x: 150, y: 260, wires: [['dm_fn']] },
  { id: 'dm_fn', type: 'function', z: TAB, name: 'module status', func: statusFn, outputs: 1, x: 400, y: 170, wires: [['dm_table']] },
  { id: 'dm_table', type: 'ui_template', z: TAB, group: 'dm_ui_group', name: 'status table', order: 1, width: 12, height: 8,
    format: template, storeOutMessages: true, fwdInMessages: false, resendOnRefresh: true, templateScope: 'local',
    x: 620, y: 170, wires: [[]] },
];

fs.writeFileSync(path.join(__dirname, 'flow.json'), JSON.stringify(flow, null, 2));
console.log('wrote flow.json with', flow.length, 'nodes');
