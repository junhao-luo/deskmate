// Builds node-red/flow.json: the DeskMate Node-RED tab (dashboard, controls, camera, copy to the course broker).
// Run: node node-red/build_flow.js [--full]   --full also builds the parts the breadboard version doesn't have
// Then   (then import flow.json in Node-RED, or POST it to /flow)
const fs = require('fs');
const path = require('path');

const ROOT = 'D1478289/aita/esp32/deskmate/';  // the course broker only accepts D1478289/aita/esp32/...
const TAB = 'dm_tab';
const FULL = process.argv.includes('--full');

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

function sensor(name, dev, data, field, fmt) {
    if (!online(dev)) return { name, state: 'offline', text: dev + ' board offline' };
    if (!data) return { name, state: 'stale', text: 'no data yet' };
    const v = data[field];
    if (v === null || v === undefined) return field === 'dist_cm' ? { name, state: 'stale', text: 'no echo' } : { name, state: 'fail', text: 'read failed' };
    return { name, state: 'ok', text: fmt(v) };
}
function board(name, dev, extra) {
    const st = s[dev + '/status'];
    if (!st) return { name, state: 'stale', text: 'never seen' };
    return { name, state: st.v === 'online' ? 'ok' : 'offline', text: st.v + extra };
}

msg.payload = [
    board('Body ESP32-C3', 'body', ''),
    sensor('CO₂ / temp / humidity (SCD41)', 'body', body, 'co2',
           v => v + ' ppm · ' + body.temp + ' °C · ' + body.hum + ' %'),
    sensor('Distance (HC-SR04)', 'body', body, 'dist_cm', v => v + ' cm'),
    sensor('Light (photoresistor)', 'body', body, 'light', v => String(v)),
    board('Head ESP32-S3 CAM', 'head', ''),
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
const gauge = (id, group, order, label, units, min, max, seg1, seg2, colors = ['#2e9e44', '#e0a100', '#d64545']) => ({
  id, type: 'ui_gauge', z: TAB, group, order, width: 4, height: 3, gtype: 'gage', title: label, label: units,
  format: '{{value}}', min, max, colors, seg1, seg2, ...at(620), wires: [],
});
const chart = (id, group, order, label, ymin, ymax, width = 8) => ({
  id, type: 'ui_chart', z: TAB, group, order, width, height: 3, label, chartType: 'line', legend: 'false',
  xformat: 'HH:mm', interpolate: 'linear', ymin, ymax, removeOlder: '30', removeOlderUnit: '60',
  removeOlderPoints: '', useOldStyle: false, outputs: 1, ...at(620), wires: [[]],
});
// Overview copy of a chart: a short window, so a change shows quickly
const live = (id, order, label, ymin, ymax, width = 6) => ({
  ...chart(id, 'dm_g_live', order, label, ymin, ymax, width), xformat: 'HH:mm:ss', removeOlder: '5',
});
const button = (id, group, order, label, topic, payload, width = 2, to = 'dm_pub') => ({
  id, type: 'ui_button', z: TAB, group, order, width, height: 1, label, tooltip: '', color: '', bgcolor: '',
  payload, payloadType: 'json', topic, topicType: 'str', ...at(150), wires: [[to]],
});

// Dashboard pages (tabs in the side menu), then the cards (groups) on each page: [id, title, page, order, width]
const TABS = [
  ['dm_ui_tab', 'Overview', 'dashboard'],
  ['dm_ui_air', 'Air', 'cloud'],
  ['dm_ui_desk', 'Desk', 'desktop_windows'],
  ['dm_ui_head', 'Head', 'videocam'],
  ['dm_ui_ctrl', 'Controls', 'tune'],
];
const GROUPS = [
  ['dm_g_status', 'Module status', 'dm_ui_tab', 1, 8],
  ['dm_g_live', 'Live readings (last 5 minutes)', 'dm_ui_tab', 2, 12],
  ['dm_g_voice', 'Voice faces', 'dm_ui_ctrl', 4, 6],
  ['dm_g_air', 'CO₂ · temperature · humidity (SCD41)', 'dm_ui_air', 1, 12],
  ['dm_g_desk', FULL ? 'Distance · light · sound' : 'Distance · light', 'dm_ui_desk', 1, 12],
  ['dm_g_cam', 'Head camera', 'dm_ui_head', 1, 8],
  ['dm_g_rec', 'Record to MP4', 'dm_ui_head', 2, 6],
  ['dm_g_ctrl', 'Faces on the body screen', 'dm_ui_ctrl', 1, 6],
  ['dm_g_buzz', 'Buzzer', 'dm_ui_ctrl', 2, 6],
  ['dm_g_ir', 'Table-edge sensor calibration', 'dm_ui_ctrl', 3, 6],
];
const FACES = [['😊', 'happy'], ['😴', 'sleepy'], ['😢', 'sad'], ['😟', 'worried'], ['😠', 'angry'], ['🤔', 'curious'],
  ['😜', 'silly'], ['🤢', 'disgusted'], ['😨', 'scared'], ['😬', 'nervous'], ['😌', 'relaxed'], ['😳', 'shy']];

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

  ...TABS.map(([id, name, icon], i) => ({ id, type: 'ui_tab', name, icon, order: i + 1, disabled: false, hidden: false })),
  ...GROUPS.map(([id, name, tab, order, width]) => ({ id, type: 'ui_group', name, tab, order, disp: true, width, collapse: false })),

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
  fieldFn('dm_co2', 'co2', ['dm_co2_g', 'dm_co2_c', 'dm_o_co2']),
  gauge('dm_co2_g', 'dm_g_air', 1, 'CO₂', 'ppm', 400, 2000, 1000, 1500),
  chart('dm_co2_c', 'dm_g_air', 2, 'CO₂ (ppm, last 30 min)', '400', ''),
  fieldFn('dm_temp', 'temp', ['dm_temp_c', 'dm_o_temp']),
  chart('dm_temp_c', 'dm_g_air', 3, 'Temperature (°C)', '', '', 6),
  fieldFn('dm_hum', 'hum', ['dm_hum_c', 'dm_o_hum']),
  chart('dm_hum_c', 'dm_g_air', 4, 'Humidity (%)', '0', '100', 6),

  // ---- desk: distance, light, sound ----
  fieldFn('dm_dist', 'dist_cm', ['dm_dist_g', 'dm_o_echo']),
  gauge('dm_dist_g', 'dm_g_desk', 1, 'Distance to screen', 'cm', 0, 200, 40, 41, ['#d64545', '#d64545', '#2e9e44']),  // closer than 40 cm is red
  fieldFn('dm_light', 'light', ['dm_light_c', 'dm_o_light']),
  chart('dm_light_c', 'dm_g_desk', 2, 'Light (0–4095, higher = brighter)', '0', ''),
  { id: 'dm_hmic', type: 'change', z: TAB, name: 'head mic', rules: [{ t: 'set', p: 'payload', pt: 'msg', to: 'payload.mic', tot: 'msg' }],
    ...at(380), wires: [['dm_mic_c']] },
  chart('dm_mic_c', 'dm_g_desk', 3, 'Sound level (head mic)', '0', '', 12),

  // ---- overview: the same readings as small live charts ----
  live('dm_o_co2', 1, 'CO₂ (ppm)', '400', '', 12),
  live('dm_o_temp', 2, 'Temperature (°C)', '', ''),
  live('dm_o_hum', 3, 'Humidity (%)', '0', '100'),
  { id: 'dm_o_echo', type: 'switch', z: TAB, name: 'only real echoes', property: 'payload', propertyType: 'msg',
    rules: [{ t: 'nnull' }], checkall: 'true', repair: false, outputs: 1, ...at(500), wires: [['dm_o_dist']] },
  live('dm_o_dist', 4, 'Distance (cm)', '0', '100'),
  live('dm_o_light', 5, 'Light (higher = brighter)', '0', ''),

  // ---- controls: face on the body OLED, buzzer and mute on whichever board has the buzzer ----
  ...FACES.map(([icon, face], i) => button('dm_b_' + face, 'dm_g_ctrl', i + 1, icon + ' ' + face[0].toUpperCase() + face.slice(1),
    ROOT + 'body/cmd', JSON.stringify({ face }))),
  button('dm_b_alert', 'dm_g_buzz', 1, '🔔 Alert', ROOT + 'head/cmd', '{"buzzer":"alert"}', 3),
  button('dm_b_chirp', 'dm_g_buzz', 2, '🐦 Chirp', ROOT + 'head/cmd', '{"buzzer":"chirp"}', 3),
  // IR edge calibration: hold the body over the table, press the first; over the edge, press the second
  { id: 'dm_ir_help', type: 'ui_text', z: TAB, group: 'dm_g_ir', order: 1, width: 6, height: 1, name: 'IR help', label: '',
    format: 'Hold the body over the table, press 1; then over the edge, press 2.', layout: 'row-left', ...at(150), wires: [] },
  button('dm_b_irt', 'dm_g_ir', 2, '1 · Over table', ROOT + 'body/cmd', '{"ir_cal":"table"}', 3),
  button('dm_b_ire', 'dm_g_ir', 3, '2 · Over edge', ROOT + 'body/cmd', '{"ir_cal":"edge"}', 3),
  { id: 'dm_mute', type: 'ui_switch', z: TAB, group: 'dm_g_buzz', order: 3, width: 6, height: 1, label: 'Mute buzzer',
    passthru: false, topic: ROOT + 'head/cmd', topicType: 'str', onvalue: '{"mute":true}', onvalueType: 'json',
    offvalue: '{"mute":false}', offvalueType: 'json', ...at(150), wires: [['dm_pub']] },
  { id: 'dm_pub', type: 'mqtt out', z: TAB, name: 'commands', topic: '', qos: '1', retain: 'false', broker: 'dm_broker', ...at(640), wires: [] },

  // ---- head camera: the head publishes its IP (retained), the page shows its MJPEG stream ----
  mqttIn('dm_in_ip', ROOT + 'head/ip', 'utf8', ['dm_cam', 'dm_ip_store']),
  { id: 'dm_cam', type: 'ui_template', z: TAB, group: 'dm_g_cam', name: 'camera', order: 1, width: 8, height: 6,
    format: '<div ng-if="!msg.payload">Waiting for the head camera…</div>\n<img ng-if="msg.payload" ng-src="http://{{msg.payload}}/stream" style="width:100%">',
    storeOutMessages: true, fwdInMessages: false, resendOnRefresh: true, templateScope: 'local', ...at(640), wires: [[]] },

  // ---- record the head camera + mic to an MP4 on this PC (ffmpeg must be on PATH) ----
  button('dm_b_rec', 'dm_g_rec', 1, '⏺ Record', 'record', '"start"', 2, 'dm_rec_fn'),
  button('dm_b_stop', 'dm_g_rec', 2, '⏹ Stop', 'record', '"stop"', 2, 'dm_rec_fn'),
  button('dm_b_clap', 'dm_g_rec', 3, '👏 Clap test', 'record', '"clap"', 2, 'dm_rec_fn'),
  // Sound and picture are captured separately, then joined on Stop. One ffmpeg reading both
  // streams starved the audio (it stops reading one input while it waits on the other), so the
  // head dropped samples and the sound cut off. Each capture notes when its first data arrived,
  // and the join lines up those starts. The picture still arrives later than the sound, so
  // src/av_sync.py then shifts the joined file by the delay measured in the last clap test
  // (Clap test = record, clap in view of the camera, Stop). DESKMATE_DIR is set on the tab by deploy.js.
  { id: 'dm_rec_fn', type: 'function', z: TAB, name: 'record with ffmpeg', outputs: 1, ...at(400), wires: [['dm_rec_status']],
    libs: [{ var: 'cp', module: 'child_process' }, { var: 'http', module: 'http' }, { var: 'fs', module: 'fs' }],
    finalize: `const r = context.get('rec'); if (r) r.stop();`,  // a redeploy must not orphan ffmpeg
    func: `let rec = context.get('rec');
if (msg.payload === 'stop') {
    if (!rec) return { payload: 'Not recording' };
    rec.stop();
    return { payload: 'Finishing the file…' };
}
if (rec) return { payload: 'Already recording ' + rec.file };
const ip = flow.get('head_ip');
if (!ip) return { payload: 'Head camera not online' };
const clap = msg.payload === 'clap';
const t = new Date(Date.now() + 8 * 3600e3).toISOString().slice(0, 19).replace(/[-:]/g, '').replace('T', '_');
const base = env.get('USERPROFILE') + '\\\\Videos\\\\DeskMate\\\\deskmate_' + t + (clap ? '_claptest' : '');
const file = base + '.mp4', raw = base + '_raw.mp4', vtmp = base + '_v.mkv', atmp = base + '_a.pcm';
const T0 = Date.now() / 1000;

// Picture: frames stamped on arrival, relative to T0 (the frame rate varies).
const v = cp.spawn('ffmpeg', ['-hide_banner', '-loglevel', 'error', '-y', '-copyts',
    '-probesize', '32', '-analyzeduration', '0', '-use_wallclock_as_timestamps', '1', '-f', 'mjpeg', '-i', 'http://' + ip + '/stream',
    '-t', '600', '-vf', 'setpts=PTS-' + T0 + '/TB,scale=out_range=tv',
    '-c:v', 'libx264', '-preset', 'veryfast', '-pix_fmt', 'yuv420p', vtmp], { windowsHide: true });
let verr = '';
v.stderr.on('data', (d) => { verr += d; });
v.on('error', (e) => node.send({ payload: 'Could not start ffmpeg: ' + e.message }));

// Sound: raw 16 kHz 16-bit mono PCM straight to a file, read as fast as it comes, so none is dropped.
// A0 = when its first sample was heard.
const out = fs.createWriteStream(atmp);
let A0 = null;
const req = http.get('http://' + ip + '/audio', (res) => {
    res.on('data', (d) => { if (A0 === null) A0 = Date.now() / 1000 - d.length / 32000; });
    res.pipe(out);
});
req.on('error', () => {});

let vDone = false, aDone = false, stopping = false;
const timer = setTimeout(() => rec.stop(), 600e3);  // 10 min cap
rec = { file, stop() {
    if (stopping) return; stopping = true; clearTimeout(timer);
    v.stdin.write('q');
    req.destroy(); out.end();
} };
out.on('finish', () => { aDone = true; join(); });
v.on('exit', () => { vDone = true; join(); });

// av_sync.py prints one line: what it measured or saved
const dir = env.get('DESKMATE_DIR');
function sync(a, done) {
    const q = cp.spawn(dir + '\\\\.venv\\\\Scripts\\\\python.exe', [dir + '\\\\src\\\\av_sync.py', ...a], { windowsHide: true });
    let o = '';
    q.stdout.on('data', (d) => { o += d; });
    q.stderr.on('data', (d) => { o += d; });
    q.on('error', (e) => done('Sync not run: ' + e.message));
    q.on('exit', () => done(o.trim().split('\\n').pop()));
}
function join() {
    if (!vDone || !aDone) return;
    const args = ['-hide_banner', '-loglevel', 'error', '-y', '-i', vtmp];
    if (A0 !== null) args.push('-itsoffset', String(A0 - T0), '-f', 's16le', '-ar', '16000', '-ac', '1', '-i', atmp,
        '-map', '0:v', '-map', '1:a', '-c:a', 'aac', '-af', 'volume=4');
    args.push('-c:v', 'copy', '-avoid_negative_ts', 'make_zero', '-movflags', '+faststart', raw);
    const m = cp.spawn('ffmpeg', args, { windowsHide: true });
    let merr = '';
    m.stderr.on('data', (d) => { merr += d; });
    m.on('exit', (code) => {
        context.set('rec', null);
        if (code !== 0) return node.send({ payload: 'Join failed (' + code + '): ' + (merr || verr).trim().slice(0, 150) });
        fs.unlink(vtmp, () => {}); fs.unlink(atmp, () => {});
        if (!dir) return node.send({ payload: 'Saved ' + raw + ' (DESKMATE_DIR not set, so not synced)' });
        const fix = (before) => sync(['fix', raw, file], (line) => node.send({ payload: before ? before + ' · ' + line : line }));
        node.send({ payload: clap ? 'Measuring the clap…' : 'Syncing sound and picture…' });
        if (clap) sync(['calibrate', raw], fix);
        else fix('');
    });
}
context.set('rec', rec);
return { payload: (clap ? 'Clap test: clap where the camera sees your hands, then Stop → ' : 'Recording → ') + file };` },
  { id: 'dm_rec_status', type: 'ui_text', z: TAB, group: 'dm_g_rec', order: 4, width: 6, height: 1, name: 'record status',
    label: '', format: '{{msg.payload}}', layout: 'row-left', ...at(1080), wires: [] },
  { id: 'dm_ip_store', type: 'change', z: TAB, name: 'remember head IP', rules: [{ t: 'set', p: 'head_ip', pt: 'flow', to: 'payload', tot: 'msg' }],
    ...at(400), wires: [[]] },
  // ---- voice faces (src/voice_faces.py): last word heard by the head mic ----
  mqttIn('dm_in_voice', ROOT + 'pc/voice', 'json', ['dm_voice_text']),
  { id: 'dm_voice_text', type: 'ui_text', z: TAB, group: 'dm_g_voice', order: 1, width: 6, height: 1, name: 'last heard',
    label: 'Last heard', format: '{{msg.payload.word}} → {{msg.payload.face}}', layout: 'row-spread', ...at(640), wires: [] },
  // ---- PC reminders (Sunday's Python) as pop-up notifications ----
  mqttIn('dm_in_alert', ROOT + 'pc/alert', 'json', ['dm_alert_msg']),
  fieldFn('dm_alert_msg', 'msg', ['dm_toast']),  // show only the sentence, e.g. "CO₂ 1600 ppm: open a window now"
  { id: 'dm_toast', type: 'ui_toast', z: TAB, position: 'top right', displayTime: '6', highlight: '#d64545', outputs: 0,
    sendall: true, raw: false, topic: 'DeskMate', name: 'reminder', ...at(640), wires: [] },

  // ---- copy everything to the course broker ----
  mqttIn('dm_in_all', ROOT + '#', 'buffer', ['dm_cs_out']),
  { id: 'dm_cs_out', type: 'mqtt out', z: TAB, name: 'copy to ClearSky', topic: '', qos: '0', retain: '', broker: 'dm_cs', ...at(640), wires: [] },
];

// Parts of the full robot that the breadboard version doesn't have: mic, buzzer, table-edge sensor, voice faces
const NOT_BUILT = new Set(['dm_in_sound', 'dm_hmic', 'dm_mic_c', 'dm_g_buzz', 'dm_b_alert', 'dm_b_chirp', 'dm_mute',
  'dm_g_ir', 'dm_ir_help', 'dm_b_irt', 'dm_b_ire', 'dm_g_voice', 'dm_in_voice', 'dm_voice_text', 'dm_b_clap']);
const nodes = flow.filter((n) => FULL || !NOT_BUILT.has(n.id));

// Where each node sits in the editor: [x, y], grouped under a heading
const PLACE = {
  dm_in_sensors: [140, 300], dm_co2: [380, 120], dm_co2_g: [660, 80], dm_co2_c: [660, 120], dm_o_co2: [660, 160],
  dm_temp: [380, 220], dm_temp_c: [660, 200], dm_o_temp: [660, 240], dm_hum: [380, 300], dm_hum_c: [660, 280], dm_o_hum: [660, 320],
  dm_dist: [380, 380], dm_dist_g: [660, 360], dm_o_echo: [660, 400], dm_o_dist: [900, 400],
  dm_light: [380, 460], dm_light_c: [660, 440], dm_o_light: [660, 480],
  dm_in_status: [140, 600], dm_tick: [140, 640], dm_fn: [380, 620], dm_table: [660, 620],
  dm_in_alert: [140, 740], dm_alert_msg: [380, 740], dm_toast: [660, 740],
  dm_in_all: [140, 860], dm_cs_out: [380, 860],
  dm_pub: [1540, 180], dm_in_ip: [1140, 420], dm_cam: [1380, 400], dm_ip_store: [1380, 440],
  dm_b_rec: [1140, 560], dm_b_stop: [1140, 600], dm_rec_fn: [1380, 580], dm_rec_status: [1620, 580],
};
FACES.forEach(([, face], i) => { PLACE['dm_b_' + face] = [1140 + 180 * (i % 2), 80 + 40 * Math.floor(i / 2)]; });
const HEADINGS = [['Sensor readings to charts', 160, 40], ['Module status', 140, 560], ['Reminders from Python as pop-ups', 190, 700],
  ['Copy to the course broker (ClearSky)', 200, 820], ['Faces on the OLED', 1140, 40], ['Head camera', 1140, 360], ['Record video', 1140, 520]];
if (!FULL) {
  for (const n of nodes) {
    if (n.wires) n.wires = n.wires.map((out) => out.filter((id) => !NOT_BUILT.has(id)));
    if (PLACE[n.id]) [n.x, n.y] = PLACE[n.id];
  }
  HEADINGS.forEach(([name, x, y], i) => nodes.push({ id: 'dm_note_' + i, type: 'comment', z: TAB, name, info: '', x, y, wires: [] }));
}

fs.writeFileSync(path.join(__dirname, 'flow.json'), JSON.stringify(nodes, null, 2));
console.log('wrote flow.json with', nodes.length, 'nodes');
