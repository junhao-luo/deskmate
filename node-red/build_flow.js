// Builds node-red/flow.json: the DeskMate Node-RED tab (dashboard, controls, camera, copy to the course broker).
// Run: node node-red/build_flow.js   (then import flow.json in Node-RED, or POST it to /flow)
const fs = require('fs');
const path = require('path');

const ROOT = 'D1478289/aita/esp32/deskmate/';  // the course broker only accepts D1478289/aita/esp32/...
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
    sensor('Table edge (TCRT5000)', 'body', body, 'edge', v => (v ? 'EDGE: no table below!' : 'table below') + ' (IR ' + body.ir + (body.ir_cal ? ', table ' + body.ir_cal.table + ' / edge ' + body.ir_cal.edge : '') + ')'),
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

// ---------------- helpers ----------------
let y = 0;
const at = (x) => ({ x, y: (y += 60) });
const mqttIn = (id, topic, datatype, wires) => ({
  id, type: 'mqtt in', z: TAB, name: topic.slice(ROOT.length) || topic, topic, qos: '1', datatype,
  broker: 'dm_broker', nl: false, rap: true, rh: 0, inputs: 0, ...at(150), wires: [wires],
});
const fieldFn = (id, field, wires) => ({
  id, type: 'change', z: TAB, name: field, rules: [{ t: 'set', p: 'payload', pt: 'msg', to: 'payload.' + field, tot: 'msg' }],
  ...at(380), wires: [wires],
});
const gauge = (id, group, order, label, units, min, max, seg1, seg2) => ({
  id, type: 'ui_gauge', z: TAB, group, order, width: 4, height: 3, gtype: 'gage', title: label, label: units,
  format: '{{value}}', min, max, colors: ['#2e9e44', '#e0a100', '#d64545'], seg1, seg2, ...at(620), wires: [],
});
const chart = (id, group, order, label, ymin, ymax) => ({
  id, type: 'ui_chart', z: TAB, group, order, width: 8, height: 3, label, chartType: 'line', legend: 'false',
  xformat: 'HH:mm', interpolate: 'linear', ymin, ymax, removeOlder: '30', removeOlderUnit: '60',
  removeOlderPoints: '', useOldStyle: false, outputs: 1, ...at(620), wires: [[]],
});
const button = (id, group, order, label, topic, payload, width = 2, to = 'dm_pub') => ({
  id, type: 'ui_button', z: TAB, group, order, width, height: 1, label, tooltip: '', color: '', bgcolor: '',
  payload, payloadType: 'json', topic, topicType: 'str', ...at(150), wires: [[to]],
});

const GROUPS = [
  ['dm_g_status', 'Module status', 1, 8],
  ['dm_g_air', 'Air', 2, 12],
  ['dm_g_desk', 'Desk', 3, 12],
  ['dm_g_ctrl', 'Controls', 4, 8],
  ['dm_g_cam', 'Head camera', 5, 8],
];

const flow = [
  { id: TAB, type: 'tab', label: 'DeskMate', info: 'DeskMate: sensor dashboard, module status, controls, camera, and a copy of every message to the course broker' },

  // Boards talk to Mosquitto on this PC. The course broker allows only one client ID per
  // student, so Node-RED is that one client and copies every DeskMate message to it.
  { id: 'dm_broker', type: 'mqtt-broker', name: 'Local Mosquitto', broker: '127.0.0.1', port: '1883',
    clientid: '', autoConnect: true, usetls: false, protocolVersion: 4, keepalive: 30, cleansession: true },
  // Username and password are not stored here: deploy.js adds them from esp32/wifi_config.py
  { id: 'dm_cs', type: 'mqtt-broker', name: 'ClearSky (course broker)', broker: 'mqtt.clearsky.idv.tw', port: '8883',
    clientid: 'D1478289', autoConnect: true, usetls: true, tls: 'dm_tls', protocolVersion: 4, keepalive: 60, cleansession: true },
  { id: 'dm_tls', type: 'tls-config', name: 'clearsky tls', servername: 'mqtt.clearsky.idv.tw', verifyservercert: true },

  { id: 'dm_ui_tab', type: 'ui_tab', name: 'DeskMate', icon: 'dashboard', order: 1, disabled: false, hidden: false },
  ...GROUPS.map(([id, name, order, width]) => ({ id, type: 'ui_group', name, tab: 'dm_ui_tab', order, disp: true, width, collapse: false })),

  // ---- module status table ----
  mqttIn('dm_in_status', ROOT + '+/status', 'utf8', ['dm_fn']),
  mqttIn('dm_in_sensors', ROOT + 'body/sensors', 'json', ['dm_fn', 'dm_co2', 'dm_temp', 'dm_hum', 'dm_dist', 'dm_light']),
  mqttIn('dm_in_sound', ROOT + 'head/sound', 'json', ['dm_fn', 'dm_hmic']),
  { id: 'dm_tick', type: 'inject', z: TAB, name: 'every 2 s', repeat: '2', once: true, onceDelay: '1', topic: '',
    payload: '', payloadType: 'date', props: [{ p: 'payload' }], ...at(150), wires: [['dm_fn']] },
  { id: 'dm_fn', type: 'function', z: TAB, name: 'module status', func: statusFn, outputs: 1, ...at(400), wires: [['dm_table']] },
  { id: 'dm_table', type: 'ui_template', z: TAB, group: 'dm_g_status', name: 'status table', order: 1, width: 8, height: 7,
    format: template, storeOutMessages: true, fwdInMessages: false, resendOnRefresh: true, templateScope: 'local', ...at(640), wires: [[]] },

  // ---- air: CO2, temperature, humidity ----
  fieldFn('dm_co2', 'co2', ['dm_co2_g', 'dm_co2_c']),
  gauge('dm_co2_g', 'dm_g_air', 1, 'CO₂', 'ppm', 400, 2000, 1000, 1500),
  chart('dm_co2_c', 'dm_g_air', 2, 'CO₂ (ppm, last 30 min)', '400', ''),
  fieldFn('dm_temp', 'temp', ['dm_temp_c']),
  chart('dm_temp_c', 'dm_g_air', 3, 'Temperature (°C)', '', ''),
  fieldFn('dm_hum', 'hum', ['dm_hum_c']),
  chart('dm_hum_c', 'dm_g_air', 4, 'Humidity (%)', '0', '100'),

  // ---- desk: distance, light, sound ----
  fieldFn('dm_dist', 'dist_cm', ['dm_dist_g']),
  gauge('dm_dist_g', 'dm_g_desk', 1, 'Distance to you', 'cm', 0, 200, 40, 41),
  fieldFn('dm_light', 'light', ['dm_light_c']),
  chart('dm_light_c', 'dm_g_desk', 2, 'Light (0-4095)', '0', ''),
  { id: 'dm_hmic', type: 'change', z: TAB, name: 'head mic', rules: [{ t: 'set', p: 'payload', pt: 'msg', to: 'payload.mic', tot: 'msg' }],
    ...at(380), wires: [['dm_mic_c']] },
  chart('dm_mic_c', 'dm_g_desk', 3, 'Sound level', '0', ''),

  // ---- controls: face on the body OLED, buzzer and mute on whichever board has the buzzer ----
  button('dm_b_happy', 'dm_g_ctrl', 1, '😊 Happy', ROOT + 'body/cmd', '{"face":"happy"}'),
  button('dm_b_sleepy', 'dm_g_ctrl', 2, '😴 Sleepy', ROOT + 'body/cmd', '{"face":"sleepy"}'),
  button('dm_b_worried', 'dm_g_ctrl', 3, '😟 Worried', ROOT + 'body/cmd', '{"face":"worried"}'),
  button('dm_b_sad', 'dm_g_ctrl', 4, '😢 Sad', ROOT + 'body/cmd', '{"face":"sad"}'),
  button('dm_b_alert', 'dm_g_ctrl', 5, '🔔 Alert', ROOT + 'head/cmd', '{"buzzer":"alert"}'),
  button('dm_b_chirp', 'dm_g_ctrl', 6, '🐦 Chirp', ROOT + 'head/cmd', '{"buzzer":"chirp"}'),
  // IR edge calibration: hold the body over the table, press the first; over the edge, press the second
  button('dm_b_irt', 'dm_g_ctrl', 8, 'IR: over table', ROOT + 'body/cmd', '{"ir_cal":"table"}', 4),
  button('dm_b_ire', 'dm_g_ctrl', 9, 'IR: over edge', ROOT + 'body/cmd', '{"ir_cal":"edge"}', 4),
  { id: 'dm_mute', type: 'ui_switch', z: TAB, group: 'dm_g_ctrl', order: 7, width: 4, height: 1, label: 'Mute buzzer',
    passthru: false, topic: ROOT + 'head/cmd', topicType: 'str', onvalue: '{"mute":true}', onvalueType: 'json',
    offvalue: '{"mute":false}', offvalueType: 'json', ...at(150), wires: [['dm_pub']] },
  { id: 'dm_pub', type: 'mqtt out', z: TAB, name: 'commands', topic: '', qos: '1', retain: 'false', broker: 'dm_broker', ...at(640), wires: [] },

  // ---- head camera: the head publishes its IP (retained), the page shows its MJPEG stream ----
  mqttIn('dm_in_ip', ROOT + 'head/ip', 'utf8', ['dm_cam', 'dm_ip_store']),
  { id: 'dm_cam', type: 'ui_template', z: TAB, group: 'dm_g_cam', name: 'camera', order: 1, width: 8, height: 6,
    format: '<div ng-if="!msg.payload">Waiting for the head camera…</div>\n<img ng-if="msg.payload" ng-src="http://{{msg.payload}}/stream" style="width:100%">',
    storeOutMessages: true, fwdInMessages: false, resendOnRefresh: true, templateScope: 'local', ...at(640), wires: [[]] },

  // ---- record the head camera + mic to an MP4 on this PC (ffmpeg must be on PATH) ----
  { id: 'dm_g_rec', type: 'ui_group', name: 'Record', tab: 'dm_ui_tab', order: 6, disp: true, width: 8, collapse: false },
  button('dm_b_rec', 'dm_g_rec', 1, '⏺ Record', 'record', '"start"', 4, 'dm_rec_fn'),
  button('dm_b_stop', 'dm_g_rec', 2, '⏹ Stop', 'record', '"stop"', 4, 'dm_rec_fn'),
  // Spawns ffmpeg itself (not the exec node: on Windows that kills only cmd.exe, and ffmpeg keeps running).
  // Stop sends "q" so ffmpeg finishes the MP4 properly and it opens in any player.
  { id: 'dm_rec_fn', type: 'function', z: TAB, name: 'record with ffmpeg', outputs: 1, ...at(400), wires: [['dm_rec_status']],
    libs: [{ var: 'cp', module: 'child_process' }],
    func: `const proc = context.get('proc');
if (msg.payload === 'stop') {
    if (!proc) return { payload: 'Not recording' };
    proc.stdin.write('q');
    return { payload: 'Finishing the file…' };
}
if (proc) return { payload: 'Already recording ' + context.get('file') };
const ip = flow.get('head_ip');
if (!ip) return { payload: 'Head camera not online' };
const t = new Date(Date.now() + 8 * 3600e3).toISOString().slice(0, 19).replace(/[-:]/g, '').replace('T', '_');
const file = env.get('USERPROFILE') + '\\\\Videos\\\\DeskMate\\\\deskmate_' + t + '.mp4';
// Both streams get arrival-time stamps against one shared start t0, so they line up.
// Audio is timed by its sample count from its first arrival (steadier than per-packet arrival).
// AV_LAG_S: how much later than the sound the picture arrives; tune with a clap test (positive = pull video earlier).
const AV_LAG_S = 0;
const t0 = Date.now() / 1000;
const fc = '[0:v]setpts=PTS-' + (t0 + AV_LAG_S) + '/TB,scale=out_range=tv[v];' +
           '[1:a]asetpts=STARTPTS-' + t0 + '/TB+N/SR/TB,volume=4[a]';
const args = ['-hide_banner', '-loglevel', 'error', '-y', '-copyts',
    '-probesize', '32', '-analyzeduration', '0', '-use_wallclock_as_timestamps', '1', '-f', 'mjpeg', '-i', 'http://' + ip + '/stream',
    '-use_wallclock_as_timestamps', '1', '-f', 's16le', '-ar', '16000', '-ac', '1', '-i', 'http://' + ip + '/audio',
    '-filter_complex', fc, '-map', '[v]', '-map', '[a]',
    '-t', '600',  // 10 min cap
    '-c:v', 'libx264', '-preset', 'veryfast', '-pix_fmt', 'yuv420p', '-c:a', 'aac',
    '-movflags', '+faststart', file];
const p = cp.spawn('ffmpeg', args, { windowsHide: true });
let err = '';
p.stderr.on('data', (d) => { err += d; });
p.on('error', (e) => node.send({ payload: 'Could not start ffmpeg: ' + e.message }));
p.on('exit', (code) => {
    context.set('proc', null);
    node.send({ payload: code === 0 ? 'Saved ' + file : 'ffmpeg failed (' + code + '): ' + err.trim().slice(0, 150) });
});
context.set('proc', p);
context.set('file', file);
return { payload: 'Recording → ' + file };` },
  { id: 'dm_rec_status', type: 'ui_text', z: TAB, group: 'dm_g_rec', order: 3, width: 8, height: 1, name: 'record status',
    label: '', format: '{{msg.payload}}', layout: 'row-left', ...at(1080), wires: [] },
  { id: 'dm_ip_store', type: 'change', z: TAB, name: 'remember head IP', rules: [{ t: 'set', p: 'head_ip', pt: 'flow', to: 'payload', tot: 'msg' }],
    ...at(400), wires: [[]] },
  // ---- PC reminders (Sunday's Python) as pop-up notifications ----
  mqttIn('dm_in_alert', ROOT + 'pc/alert', 'utf8', ['dm_toast']),
  { id: 'dm_toast', type: 'ui_toast', z: TAB, position: 'top right', displayTime: '6', highlight: '#d64545', outputs: 0,
    sendall: true, raw: false, topic: 'DeskMate', name: 'reminder', ...at(640), wires: [] },

  // ---- copy everything to the course broker ----
  mqttIn('dm_in_all', ROOT + '#', 'buffer', ['dm_cs_out']),
  { id: 'dm_cs_out', type: 'mqtt out', z: TAB, name: 'copy to ClearSky', topic: '', qos: '0', retain: '', broker: 'dm_cs', ...at(640), wires: [] },
];

fs.writeFileSync(path.join(__dirname, 'flow.json'), JSON.stringify(flow, null, 2));
console.log('wrote flow.json with', flow.length, 'nodes');
