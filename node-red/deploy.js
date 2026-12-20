// Pushes the DeskMate tab from flow.json into a running Node-RED (http://127.0.0.1:1880),
// replacing only that tab. Other tabs are left alone. Run: node node-red/deploy.js
const fs = require('fs');
const path = require('path');

const all = JSON.parse(fs.readFileSync(path.join(__dirname, 'flow.json'), 'utf8'));
const tab = all.find((n) => n.type === 'tab');
const body = {
  id: tab.id,
  label: tab.label,
  info: tab.info,
  // Where this repo is on this PC (for src/av_sync.py after a recording); not stored in flow.json
  env: [{ name: 'DESKMATE_DIR', value: path.resolve(__dirname, '..'), type: 'str' }],
  nodes: all.filter((n) => n.z === tab.id),
  configs: all.filter((n) => !n.z && n.type !== 'tab'),
};
const url = 'http://127.0.0.1:1880/flow';

// Broker login comes from the git-ignored esp32/wifi_config.py, so flow.json never holds it
const cfg = fs.readFileSync(path.join(__dirname, '..', 'esp32', 'wifi_config.py'), 'utf8');
const val = (k) => (cfg.match(new RegExp(`^${k}\\s*=\\s*"([^"]*)"`, 'm')) || [])[1];
for (const n of body.configs) {
  if (n.id === 'dm_cs') n.credentials = { user: val('COURSE_BROKER_USER'), password: val('COURSE_BROKER_PASSWORD') };
}

(async () => {
  // Node-RED gives a POSTed tab its own id, so find an earlier copy by its label
  const flows = await (await fetch('http://127.0.0.1:1880/flows')).json();
  const old = flows.find((n) => n.type === 'tab' && (n.label === tab.label || n.label === 'DeskMate status'));
  const exists = Boolean(old);
  const res = await fetch(exists ? `${url}/${old.id}` : url, {
    method: exists ? 'PUT' : 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  console.log(exists ? 'updated' : 'added', tab.label, res.status, await res.text());
})();
