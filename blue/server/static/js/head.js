// The script of the page in blue/server/pages/head.py (HEAD_HTML),
// served at /assets/js/head.js. Values from the server arrive in window.BLUE_PAGE, set
// by the page just before it loads this file.
const MOTORS = [[0,'HeadNod'],[1,'HeadTurn'],[7,'HeadRoll'],[2,'EyeTurn'],[6,'EyeTilt'],[3,'LidBlink'],[4,'TopLip'],[5,'BottomLip']];
const ACTIONS = ['nod_yes','shake_no','blink','wink','look_left','look_right','look_up','look_down','look_center','happy','sad','surprised','curious','neutral'];
const COLOURS = [
  ['Off',0,0,0,'#222'], ['Blue',0,2,10,'#3b82f6'], ['Pink',10,2,7,'#ff7eb3'],
  ['Yellow',10,7,0,'#f0c419'], ['Green',2,10,3,'#4ade80'], ['Purple',7,3,10,'#a78bfa'],
  ['Orange',10,5,0,'#fb923c'], ['Warm white',10,8,6,'#f9e3c2']
];

// Which head this page tunes — "blue" (/head) or "hexia" (/head/hexia). Every
// /head/* control is rewritten to that head's robot-scoped route.
const HEAD_ROBOT = window.BLUE_PAGE.headRobot;
function _hurl(url) {
    return (typeof url === 'string' && url.indexOf('/head/') === 0)
        ? ('/head/' + HEAD_ROBOT + url.slice(5)) : url;
}
async function _serverPOST(url, body) {
    try {
        const r = await fetch(_hurl(url), {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body||{})});
        return await r.json().catch(() => null);
    } catch (e) { return null; }
}
async function postJSON(url, body) {
    body = body || {};
    // A head plugged into THIS device (Web Serial) takes over from the server:
    // movement/test verbs run on it directly; persistence verbs still POST to the
    // server (saving into the shared calibration), then we refresh the local
    // head's copy so the change takes effect. Reads (getJSON) still hit the server.
    if (LOCAL_DRIVERS[HEAD_ROBOT]) {
        if (localHeadControl(HEAD_ROBOT, url, body)) return { ok: true, local: true };
        const res = await _serverPOST(url, body);
        if (url !== '/head/reconnect') { try { LOCAL_DRIVERS[HEAD_ROBOT].calib = await _fetchCalib(HEAD_ROBOT); } catch (e) {} }
        return res;
    }
    return await _serverPOST(url, body);
}
async function getJSON(url) {
    try { const r = await fetch(_hurl(url)); return await r.json(); } catch (e) { return null; }
}

function buildMotors(centers, supported) {
    const cont = document.getElementById('motors'); cont.innerHTML = '';
    supported = Array.isArray(supported) ? supported.map(Number) : MOTORS.map(x => x[0]);
    for (const [m, name] of MOTORS) {
        if (supported.indexOf(m) < 0) continue;
        const c = (centers && centers[m] != null) ? centers[m] : 5;
        const row = document.createElement('div'); row.className = 'row';
        row.innerHTML = '<span class="name">' + name + '</span>'
          + '<input type="range" min="0" max="10" step="0.1" value="' + c + '">'
          + '<span class="val">' + Number(c).toFixed(1) + '</span>'
          + '<button class="btn primary">Save as neutral</button>';
        const slider = row.querySelector('input');
        const valEl  = row.querySelector('.val');
        const saveBt = row.querySelector('button');
        let pending = null;
        slider.addEventListener('input', () => {
            const pos = parseFloat(slider.value);
            valEl.textContent = pos.toFixed(1);
            // Throttle: at most one request in flight per motor.
            if (pending) { pending.next = pos; return; }
            pending = {pos: pos, next: null};
            (async function drain(){
                while (pending) {
                    const p = pending.pos;
                    await postJSON('/head/move', {motor: m, pos: p});
                    if (pending.next != null) { pending.pos = pending.next; pending.next = null; }
                    else { pending = null; }
                }
            })();
        });
        saveBt.addEventListener('click', async () => {
            await postJSON('/head/calibrate', {motor: m, pos: parseFloat(slider.value)});
            saveBt.textContent = 'Saved ✓';
            setTimeout(() => { saveBt.textContent = 'Save as neutral'; }, 1100);
        });
        cont.appendChild(row);
    }
}

function buildActions(supported) {
    const box = document.getElementById('actBox');
    box.innerHTML = '';
    supported = Array.isArray(supported) ? supported : ACTIONS;
    for (const a of supported) {
        const b = document.createElement('button'); b.className = 'btn';
        b.textContent = a.replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase());
        b.addEventListener('click', () => postJSON('/head/action', {action: a}));
        box.appendChild(b);
    }
}

function buildSwatches() {
    const box = document.getElementById('swatches');
    for (const [name, r, g, b, css] of COLOURS) {
        const s = document.createElement('div'); s.className = 'swatch'; s.title = name; s.style.background = css;
        s.addEventListener('click', () => setColour(r, g, b));
        box.appendChild(s);
    }
}

function wireColour(id) {
    const s = document.getElementById('c'+id), v = document.getElementById('v'+id);
    s.addEventListener('input', () => {
        v.textContent = s.value;
        const r = +document.getElementById('cR').value, g = +document.getElementById('cG').value, b = +document.getElementById('cB').value;
        postJSON('/head/eye-color', {r, g, b});
    });
}
function setColour(r, g, b) {
    document.getElementById('cR').value = r; document.getElementById('vR').textContent = r;
    document.getElementById('cG').value = g; document.getElementById('vG').textContent = g;
    document.getElementById('cB').value = b; document.getElementById('vB').textContent = b;
    postJSON('/head/eye-color', {r, g, b});
}

let CURRENT_STATE = null;

async function loadState() {
    const s = await getJSON('/head/state');
    CURRENT_STATE = s;
    const status = document.getElementById('status');
    if (LOCAL_DRIVERS[HEAD_ROBOT]) { status.className = 'status on'; status.textContent = 'Connected (this device, USB-C)'; }
    else if (s && s.available) { status.className = 'status on'; status.textContent = 'Connected'; }
    else { status.className = 'status off'; status.textContent = 'Not connected'; }
    buildMotors(s && s.centers, s && s.supported_motors);
    buildActions(s && s.supported_actions);
    buildCustomExpressions(s && s.custom_expressions);
    centerPads(s && s.centers);
    const isPicoh = !!(s && s.driver === 'picoh');
    ['lipDriveRow','lipDriveHint','invTopRow','lipTopRow'].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.style.display = isPicoh ? 'none' : '';
    });
    if (isPicoh) {
        document.getElementById('lipTitle').textContent = 'Jaw lip-sync';
        document.getElementById('lipIntro').innerHTML = 'Picoh has one moving jaw. Flip its direction if speech closes the mouth, then use <b>Test lip-sync</b> to check it.';
        document.getElementById('lipMechanicsHint').innerHTML = 'The sweep moves Casper\'s single jaw through its safe range. Set the <b>BottomLip</b> neutral above inside the moving zone, and reduce jaw travel if it reaches a mechanical stop.';
        document.getElementById('lipRelaxHint').innerHTML = '<b>Relax lip servo</b> powers off Casper\'s jaw so it can be moved gently by hand. It wakes on the next lip command or reset.';
    }
    document.getElementById('autoToggle').checked = !!(s && s.auto_movement);
    document.getElementById('invTop').checked = !!(s && s.lip_invert_top);
    document.getElementById('invBot').checked = !!(s && s.lip_invert_bottom);
    if (s && s.lip_drive) document.getElementById('lipDrive').value = s.lip_drive;
    if (s && s.lip_top_range != null) {
        document.getElementById('lipRngTop').value = s.lip_top_range;
        document.getElementById('vLipRngTop').textContent = Number(s.lip_top_range).toFixed(1);
    }
    if (s && s.lip_bottom_range != null) {
        document.getElementById('lipRngBot').value = s.lip_bottom_range;
        document.getElementById('vLipRngBot').textContent = Number(s.lip_bottom_range).toFixed(1);
    }
    if (s && s.lip_speed != null) {
        document.getElementById('lipSpeed').value = s.lip_speed;
        document.getElementById('vLipSpeed').textContent = Number(s.lip_speed).toFixed(1);
    }
    if (s && s.idle_frequency != null) {
        document.getElementById('idleFreq').value = s.idle_frequency;
        document.getElementById('vIdleFreq').textContent = Number(s.idle_frequency).toFixed(1);
    }
    if (s && s.idle_amplitude != null) {
        document.getElementById('idleAmp').value = s.idle_amplitude;
        document.getElementById('vIdleAmp').textContent = Number(s.idle_amplitude).toFixed(1);
    }
    if (s && s.hf_sensitivity != null) {
        document.getElementById('hfSens').value = s.hf_sensitivity;
        document.getElementById('vHfSens').textContent = Number(s.hf_sensitivity).toFixed(1);
    }
}

function wireIdle(id, key) {
    const s = document.getElementById('idle' + id), v = document.getElementById('vIdle' + id);
    let pending = null;
    s.addEventListener('input', () => {
        v.textContent = Number(s.value).toFixed(1);
        if (pending) { pending.next = s.value; return; }
        pending = {val: s.value, next: null};
        (async function drain(){
            while (pending) {
                const body = {}; body[key] = parseFloat(pending.val);
                await postJSON('/head/idle-config', body);
                if (pending.next != null) { pending.val = pending.next; pending.next = null; }
                else { pending = null; }
            }
        })();
    });
}
wireIdle('Freq', 'frequency');
wireIdle('Amp', 'amplitude');

// Hands-free sensitivity slider (chat pages read this at next load).
(function () {
    const s = document.getElementById('hfSens'), v = document.getElementById('vHfSens');
    if (!s) return;
    let pending = null;
    s.addEventListener('input', () => {
        v.textContent = Number(s.value).toFixed(1);
        if (pending) { pending.next = s.value; return; }
        pending = {val: s.value, next: null};
        (async function drain(){
            while (pending) {
                await postJSON('/head/hf-config', {sensitivity: parseFloat(pending.val)});
                if (pending.next != null) { pending.val = pending.next; pending.next = null; }
                else { pending = null; }
            }
        })();
    });
})();

document.getElementById('autoToggle').addEventListener('change', e => postJSON('/head/auto', {enabled: e.target.checked}));
document.getElementById('invTop').addEventListener('change', e => postJSON('/head/lip-config', {invert_top: e.target.checked}));
document.getElementById('invBot').addEventListener('change', e => postJSON('/head/lip-config', {invert_bottom: e.target.checked}));
document.getElementById('lipRngTop').addEventListener('input', e => { document.getElementById('vLipRngTop').textContent = Number(e.target.value).toFixed(1); });
document.getElementById('lipRngTop').addEventListener('change', e => postJSON('/head/lip-config', {top_range: parseFloat(e.target.value)}));
document.getElementById('lipRngBot').addEventListener('input', e => { document.getElementById('vLipRngBot').textContent = Number(e.target.value).toFixed(1); });
document.getElementById('lipRngBot').addEventListener('change', e => postJSON('/head/lip-config', {bottom_range: parseFloat(e.target.value)}));
document.getElementById('lipSpeed').addEventListener('input', e => { document.getElementById('vLipSpeed').textContent = Number(e.target.value).toFixed(1); });
document.getElementById('lipSpeed').addEventListener('change', e => postJSON('/head/lip-config', {flap_speed: parseFloat(e.target.value)}));
document.getElementById('lipDrive').addEventListener('change', e => postJSON('/head/lip-config', {drive: e.target.value}));
document.getElementById('testLipBtn').addEventListener('click', async () => {
    const btn = document.getElementById('testLipBtn');
    btn.disabled = true; const orig = btn.textContent; btn.textContent = 'Testing…';
    try { await postJSON('/head/lip-test', {}); } finally { btn.disabled = false; btn.textContent = orig; }
});
document.getElementById('sweepLipBtn').addEventListener('click', async () => {
    const btn = document.getElementById('sweepLipBtn');
    btn.disabled = true; const orig = btn.textContent; btn.textContent = 'Sweeping — watch the mouth…';
    // The route returns immediately (the sweep runs on the robot in the
    // background); keep the button down for its duration so taps don't overlap.
    try { await postJSON('/head/lip-sweep', {}); await new Promise(r => setTimeout(r, 8500)); }
    finally { btn.disabled = false; btn.textContent = orig; }
});
document.getElementById('relaxLipBtn').addEventListener('click', async () => {
    const btn = document.getElementById('relaxLipBtn');
    btn.disabled = true; const orig = btn.textContent;
    const d = await postJSON('/head/lip-relax', {});
    btn.textContent = (d && d.ok) ? 'Lips relaxed — move them by hand' : 'Relax failed — connected?';
    setTimeout(() => { btn.disabled = false; btn.textContent = orig; }, 2500);
});
document.getElementById('parkBtn').addEventListener('click', async () => { await postJSON('/head/reset', {}); });
document.getElementById('restoreBtn').addEventListener('click', async () => {
    if (!confirm('Reset all neutral positions to factory defaults?')) return;
    await postJSON('/head/restore-defaults', {});
    loadState();
});

buildSwatches();
wireColour('R'); wireColour('G'); wireColour('B');

// ---- 2D drag-pads for head + eyes ----
const PAD_RANGE = 2.5;  // motor units of swing from centre in each direction
function makePad(opts) {
    const pad = document.getElementById(opts.padId);
    const knob = pad.querySelector('.knob');
    let dragging = false, pending = null;
    function center() {
        const c = (CURRENT_STATE && CURRENT_STATE.centers) || {};
        return { xc: (c[opts.xMotor] != null ? c[opts.xMotor] : 5),
                 yc: (c[opts.yMotor] != null ? c[opts.yMotor] : 5) };
    }
    function applyAt(clientX, clientY) {
        const r = pad.getBoundingClientRect();
        let nx = Math.max(0, Math.min(1, (clientX - r.left) / r.width));
        let ny = Math.max(0, Math.min(1, (clientY - r.top) / r.height));
        knob.style.left = (nx * 100) + '%';
        knob.style.top = (ny * 100) + '%';
        const c = center();
        const sx = opts.xInvert ? -1 : 1, sy = opts.yInvert ? -1 : 1;
        const xPos = Math.max(0, Math.min(10, c.xc + sx * (nx - 0.5) * 2 * PAD_RANGE));
        const yPos = Math.max(0, Math.min(10, c.yc + sy * (ny - 0.5) * 2 * PAD_RANGE));
        if (pending) { pending.x = xPos; pending.y = yPos; return; }
        pending = { x: xPos, y: yPos };
        (async function drain() {
            while (pending) {
                const xp = pending.x, yp = pending.y;
                await postJSON('/head/move', {motor: opts.xMotor, pos: xp});
                await postJSON('/head/move', {motor: opts.yMotor, pos: yp});
                pending = null;
            }
        })();
    }
    pad.addEventListener('pointerdown', e => { dragging = true; pad.setPointerCapture(e.pointerId); applyAt(e.clientX, e.clientY); });
    pad.addEventListener('pointermove', e => { if (dragging) applyAt(e.clientX, e.clientY); });
    const up = () => { dragging = false; };
    pad.addEventListener('pointerup', up); pad.addEventListener('pointercancel', up); pad.addEventListener('pointerleave', up);
}

function centerPads() {
    document.querySelectorAll('.pad .knob').forEach(k => { k.style.left = '50%'; k.style.top = '50%'; });
}

// Head pad: x = HeadTurn (right on pad → physically right → lower HEADTURN value, so xInvert=true),
//           y = HeadNod (up on pad → head up → higher HEADNOD, so yInvert=true).
makePad({ padId: 'padHead', xMotor: 1, yMotor: 0, xInvert: true, yInvert: true });
// Eye pad: x = EyeTurn (same convention as HeadTurn), y = EyeTilt (higher = up).
makePad({ padId: 'padEyes', xMotor: 2, yMotor: 6, xInvert: true, yInvert: true });

document.getElementById('snapNeutralBtn').addEventListener('click', async () => {
    await postJSON('/head/reset', {});
    centerPads();
});

// ---- Custom expressions ----
function buildCustomExpressions(map) {
    const cont = document.getElementById('customExpr'); cont.innerHTML = '';
    const names = Object.keys(map || {}).sort();
    if (!names.length) {
        cont.innerHTML = '<span class="hint">No saved poses yet — move ' + window.BLUE_PAGE.headRobotName + ', then click "Save current pose as…".</span>';
        return;
    }
    for (const name of names) {
        const chip = document.createElement('span'); chip.className = 'expr-chip';
        const lbl = document.createElement('span'); lbl.className = 'lbl'; lbl.textContent = name;
        const x = document.createElement('span'); x.className = 'x'; x.title = 'Delete'; x.textContent = '×';
        chip.appendChild(lbl); chip.appendChild(x);
        lbl.addEventListener('click', () => postJSON('/head/expression', {name}));
        x.addEventListener('click', async (e) => {
            e.stopPropagation();
            if (!confirm('Delete the pose "' + name + '"?')) return;
            await postJSON('/head/expression-delete', {name});
            loadState();
        });
        cont.appendChild(chip);
    }
}

document.getElementById('savePoseBtn').addEventListener('click', async () => {
    const name = (prompt('Name this pose:') || '').trim();
    if (!name) return;
    const r = await postJSON('/head/expression-save', {name});
    if (r && r.ok === false) {
        alert('Could not save: ' + (r.error || 'unknown'));
        return;
    }
    loadState();
});

// ---- Demo + reconnect ----
document.getElementById('demoBtn').addEventListener('click', async () => {
    const btn = document.getElementById('demoBtn');
    btn.disabled = true; const orig = btn.textContent; btn.textContent = 'Running demo…';
    try { await postJSON('/head/demo', {}); } finally {
        setTimeout(() => { btn.disabled = false; btn.textContent = orig; }, 22000);
    }
});

document.getElementById('reconnectBtn').addEventListener('click', async () => {
    const btn = document.getElementById('reconnectBtn');
    btn.disabled = true; const orig = btn.textContent; btn.textContent = 'Reconnecting…';
    try { await postJSON('/head/reconnect', {}); }
    finally { btn.disabled = false; btn.textContent = orig; loadState(); }
});

loadState();

// ---- Gestures (blue/gestures.py): the shared library, Blue's proposals and
// this robot's per-reply settings. Every text that came from the server — a
// label, a proposal's reason — goes in with textContent, never as HTML.
let GESTURES = null;   // the last /head/gestures answer
let EDIT = null;       // the gesture open in the editor
const G_MOTORS_FALLBACK = [[0,'HeadNod',3],[1,'HeadTurn',3],[7,'HeadRoll',2.5],[2,'EyeTurn',3],[6,'EyeTilt',3],[3,'LidBlink',8]];
const CUE_WORDS = {agree:'agreeing', disagree:'disagreeing', doubt:'doubt', question:'a question',
                   surprise:'surprise', thinking:'thinking', none:'by hand only'};
function cueLabel(c) { return CUE_WORDS[c] || c; }
function gEl(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
}
function gMotors() {
    return (GESTURES && GESTURES.motors) ? GESTURES.motors.map(m => [m.id, m.name, m.max_offset]) : G_MOTORS_FALLBACK;
}
function numInput(value, min, max, step) {
    const i = document.createElement('input');
    i.type = 'number'; i.min = min; i.max = max; i.step = step;
    i.value = (value === '' || value == null) ? '' : value;
    return i;
}
function td(child) { const c = document.createElement('td'); c.appendChild(child); return c; }

async function loadGestures() {
    const d = await getJSON('/head/gestures');
    if (!d || !d.ok) return;
    GESTURES = d;
    document.getElementById('gPerReply').value = d.settings.max_per_reply;
    document.getElementById('vGPerReply').textContent = d.settings.max_per_reply;
    document.getElementById('gMinGap').value = d.settings.min_gap;
    document.getElementById('vGMinGap').textContent = Number(d.settings.min_gap).toFixed(1) + ' s';
    document.getElementById('gDriverNote').style.display = (d.driver === 'picoh') ? '' : 'none';
    renderGestureList(d);
    renderProposals(d);
}

function renderGestureList(d) {
    const box = document.getElementById('gestureList');
    box.innerHTML = '';
    for (const g of d.gestures) {
        const row = gEl('div', 'grow');
        const name = gEl('div');
        name.appendChild(gEl('b', null, g.label));
        name.appendChild(gEl('div', 'gsub', g.name + (g.overridden ? ' · edited' : (g.builtin ? '' : ' · yours'))));
        const cue = gEl('span', 'gcue', cueLabel(g.cue));
        cue.title = 'Plays on ' + cueLabel(g.cue);
        const en = gEl('label', 'gen');
        const cb = document.createElement('input'); cb.type = 'checkbox'; cb.checked = g.enabled !== false;
        en.title = 'Off = never played from a reply (Play still works)';
        en.appendChild(cb); en.appendChild(gEl('span', null, 'on'));
        cb.addEventListener('change', () => saveGesture(Object.assign({}, g, {enabled: cb.checked})));
        const size = document.createElement('input');
        size.type = 'range'; size.min = 0.3; size.max = 1.5; size.step = 0.05; size.value = g.size;
        size.title = 'Size ×' + Number(g.size).toFixed(2);
        size.addEventListener('change', () => saveGesture(Object.assign({}, g, {size: parseFloat(size.value)})));
        const btns = gEl('div', 'gbtns');
        const play = gEl('button', 'btn', 'Play');
        play.addEventListener('click', () => postJSON('/head/gesture', {name: g.name}));
        const edit = gEl('button', 'btn', 'Edit');
        edit.addEventListener('click', () => openGestureEditor(g));
        btns.appendChild(play); btns.appendChild(edit);
        if (!g.builtin || g.overridden) {
            const del = gEl('button', 'btn', g.builtin ? 'Restore' : 'Delete');
            del.addEventListener('click', async () => {
                const q = g.builtin ? ('Put "' + g.label + '" back the way it came?') : ('Delete the gesture "' + g.label + '"?');
                if (!confirm(q)) return;
                await postJSON('/head/gesture-delete', {name: g.name});
                loadGestures();
            });
            btns.appendChild(del);
        }
        row.append(name, cue, en, size, btns);
        box.appendChild(row);
    }
}

async function saveGesture(g) {
    const r = await postJSON('/head/gesture-save', {gesture: g});
    if (!r || r.ok === false) alert('Not saved: ' + ((r && r.error) || 'no answer from the server'));
    await loadGestures();
    return r;
}

function cleanEdit() {
    const g = JSON.parse(JSON.stringify(EDIT));
    delete g._original; delete g.builtin; delete g.overridden;
    return g;
}

function openGestureEditor(g) {
    EDIT = g ? JSON.parse(JSON.stringify(g))
             : {name: '', label: '', cue: 'none', enabled: true, size: 1, duration: 1.5,
                return_speed: 4, frames: [{t: 0, speed: 4, pose: {}}], note: ''};
    EDIT._original = g ? g.name : null;
    EDIT.builtin = !!(g && g.builtin);
    renderGestureEditor();
    const box = document.getElementById('gestureEditor');
    box.style.display = '';
    box.scrollIntoView({behavior: 'smooth', block: 'nearest'});
}
function closeGestureEditor() {
    EDIT = null;
    const box = document.getElementById('gestureEditor');
    box.style.display = 'none'; box.innerHTML = '';
}

function renderGestureEditor(notes) {
    const box = document.getElementById('gestureEditor');
    box.innerHTML = '';
    box.appendChild(gEl('h2', null, EDIT._original ? ('Edit "' + (EDIT.label || EDIT.name) + '"') : 'New gesture'));
    const form = gEl('div', 'gform');
    function field(label, input) {
        const l = gEl('label', 'gfield'); l.appendChild(gEl('span', null, label)); l.appendChild(input);
        form.appendChild(l); return input;
    }
    const nm = document.createElement('input'); nm.type = 'text'; nm.value = EDIT.name; nm.placeholder = 'e.g. slow_nod';
    nm.disabled = EDIT.builtin;   // a built-in keeps its name; edits are kept beside the original
    field('Name', nm).addEventListener('input', () => { EDIT.name = nm.value; });
    const lb = document.createElement('input'); lb.type = 'text'; lb.value = EDIT.label; lb.placeholder = 'e.g. Slow nod';
    field('Label', lb).addEventListener('input', () => { EDIT.label = lb.value; });
    const cue = document.createElement('select');
    for (const c of (GESTURES ? GESTURES.cues : ['none'])) {
        const o = document.createElement('option'); o.value = c; o.textContent = cueLabel(c); cue.appendChild(o);
    }
    cue.value = EDIT.cue;
    field('Plays on', cue).addEventListener('change', () => { EDIT.cue = cue.value; });
    const du = numInput(EDIT.duration, 0.3, 4, 0.05);
    field('Length (s)', du).addEventListener('input', () => { EDIT.duration = parseFloat(du.value); });
    const rs = numInput(EDIT.return_speed, 1, 10, 0.5);
    field('Return speed (1-10)', rs).addEventListener('input', () => { EDIT.return_speed = parseFloat(rs.value); });
    const sz = numInput(EDIT.size, 0.3, 1.5, 0.05);
    field('Size', sz).addEventListener('input', () => { EDIT.size = parseFloat(sz.value); });
    box.appendChild(form);

    const tbl = document.createElement('table'); tbl.className = 'gframes';
    const hr = document.createElement('tr');
    ['Time (s)', 'Speed'].concat(gMotors().map(m => m[1])).concat(['']).forEach(h => hr.appendChild(gEl('th', null, h)));
    tbl.appendChild(hr);
    EDIT.frames.forEach((fr, i) => {
        const tr = document.createElement('tr');
        const t = numInput(fr.t, 0, 4, 0.05);
        t.addEventListener('input', () => { fr.t = parseFloat(t.value) || 0; });
        const sp = numInput(fr.speed, 1, 10, 0.5);
        sp.addEventListener('input', () => { fr.speed = parseFloat(sp.value) || 5; });
        tr.appendChild(td(t)); tr.appendChild(td(sp));
        for (const [m, , lim] of gMotors()) {
            const pose = fr.pose || {};
            const v = (pose[m] != null) ? pose[m] : '';
            const inp = numInput(v, -lim, lim, 0.1);
            inp.placeholder = '–'; inp.title = 'Offset from rest, at most ±' + lim + ' (blank = leave this motor)';
            inp.addEventListener('input', () => {
                fr.pose = fr.pose || {};
                if (inp.value === '') delete fr.pose[m]; else fr.pose[m] = parseFloat(inp.value);
            });
            tr.appendChild(td(inp));
        }
        const x = gEl('button', 'btn', '×'); x.title = 'Remove this frame';
        x.addEventListener('click', () => { EDIT.frames.splice(i, 1); renderGestureEditor(); });
        tr.appendChild(td(x));
        tbl.appendChild(tr);
    });
    const wrap = gEl('div', 'gtablewrap'); wrap.appendChild(tbl); box.appendChild(wrap);
    box.appendChild(gEl('div', 'hint', 'At its time, each frame moves the motors you filled in to that offset from rest (blank = leave it). After the last frame the head holds until the gesture\'s length, then goes back to rest. The lips are never used: lip-sync has them.'));

    const bar = gEl('div', 'actions'); bar.style.marginTop = '10px';
    const addF = gEl('button', 'btn', '+ Frame');
    addF.addEventListener('click', () => {
        const last = EDIT.frames[EDIT.frames.length - 1];
        EDIT.frames.push({t: Math.min(4, last ? Math.round((Number(last.t) + 0.4) * 100) / 100 : 0),
                          speed: last ? last.speed : 4, pose: {}});
        renderGestureEditor();
    });
    const capF = gEl('button', 'btn', '+ Frame from current pose');
    capF.title = 'Pose the head with the pads or sliders above, then add it as a frame';
    capF.addEventListener('click', captureFrame);
    const tryB = gEl('button', 'btn', 'Try');
    tryB.addEventListener('click', () => postJSON('/head/gesture', {gesture: cleanEdit()}));
    const save = gEl('button', 'btn primary', 'Save');
    save.addEventListener('click', async () => {
        const g = cleanEdit();
        const r = await saveGesture(g);
        if (!r || r.ok === false) return;
        // A renamed gesture of Alex's own replaces the old one.
        const savedName = r.saved && r.saved.name;
        if (EDIT && EDIT._original && !EDIT.builtin && savedName && savedName !== EDIT._original) {
            await postJSON('/head/gesture-delete', {name: EDIT._original});
            await loadGestures();
        }
        if (r.notes && r.notes.length) {
            EDIT = Object.assign(r.saved, {_original: savedName, builtin: EDIT.builtin});
            renderGestureEditor(r.notes);
        } else {
            closeGestureEditor();
        }
    });
    const close = gEl('button', 'btn', 'Close');
    close.addEventListener('click', closeGestureEditor);
    bar.append(addF, capF, tryB, save, close);
    box.appendChild(bar);
    if (notes && notes.length) box.appendChild(gEl('div', 'hint gnotes', 'Saved, held to the limits: ' + notes.join('; ')));
}

async function captureFrame() {
    const s = await getJSON('/head/state');
    if (!s || !s.current_pose || !EDIT) return;
    const pose = {};
    for (const [m, , lim] of gMotors()) {
        const c = (s.centers && s.centers[m] != null) ? Number(s.centers[m]) : 5;
        const p = (s.current_pose[m] != null) ? Number(s.current_pose[m]) : c;
        const off = Math.round((p - c) * 10) / 10;
        if (Math.abs(off) >= 0.1) pose[m] = Math.max(-lim, Math.min(lim, off));
    }
    const last = EDIT.frames[EDIT.frames.length - 1];
    EDIT.frames.push({t: Math.min(4, last ? Math.round((Number(last.t) + 0.5) * 100) / 100 : 0), speed: 4, pose: pose});
    renderGestureEditor();
}

function describeFrames(g) {
    const names = {};
    gMotors().forEach(m => { names[m[0]] = m[1]; });
    const steps = (g.frames || []).map(fr => fr.t + ' s: ' + (Object.keys(fr.pose || {}).map(k =>
        (names[k] || ('motor ' + k)) + ' ' + (fr.pose[k] > 0 ? '+' : '') + fr.pose[k]).join(', ') || 'hold'));
    return steps.join(' → ') + ' → back to rest at ' + g.duration + ' s';
}

function renderProposals(d) {
    const box = document.getElementById('proposalBox'), list = document.getElementById('proposalList');
    list.innerHTML = '';
    const ps = d.proposals || [];
    box.style.display = ps.length ? '' : 'none';
    for (const p of ps) {
        const g = p.gesture || {};
        const row = gEl('div', 'gprop');
        const title = gEl('div');
        title.appendChild(gEl('b', null, g.label || g.name || 'Unnamed'));
        title.appendChild(gEl('div', 'gsub', (g.name || '') + ' · plays on ' + cueLabel(g.cue) +
            ' · from ' + (p.by || 'a robot') + (p.proposed_at ? ', ' + p.proposed_at : '')));
        row.appendChild(title);
        if (p.reason) row.appendChild(gEl('div', 'greason', '“' + p.reason + '”'));
        if (p.replaces) row.appendChild(gEl('div', 'hint', 'Approving it replaces the gesture "' + p.replaces + '".'));
        row.appendChild(gEl('div', 'hint', describeFrames(g)));
        if (p.notes && p.notes.length) row.appendChild(gEl('div', 'hint', 'Held to the limits: ' + p.notes.join('; ')));
        const bar = gEl('div', 'actions'); bar.style.marginTop = '6px';
        const tryB = gEl('button', 'btn', 'Try');
        tryB.addEventListener('click', () => postJSON('/head/gesture', {gesture: g}));
        const ok = gEl('button', 'btn primary', 'Approve');
        ok.addEventListener('click', () => decideProposal(p.id, 'approve'));
        const no = gEl('button', 'btn', 'Reject');
        no.addEventListener('click', () => decideProposal(p.id, 'reject'));
        bar.append(tryB, ok, no);
        row.appendChild(bar);
        list.appendChild(row);
    }
}

async function decideProposal(id, decision) {
    if (decision === 'reject' && !confirm('Reject this proposal?')) return;
    const r = await postJSON('/head/gesture-proposal', {id: id, decision: decision});
    if (!r || r.ok === false) {
        alert('Could not ' + decision + ': ' + ((r && r.notes && r.notes.join('; ')) || (r && r.error) || 'no answer from the server'));
    }
    loadGestures();
}

(function () {
    const per = document.getElementById('gPerReply'), gap = document.getElementById('gMinGap');
    per.addEventListener('input', () => { document.getElementById('vGPerReply').textContent = per.value; });
    per.addEventListener('change', () => postJSON('/head/gesture-config', {max_per_reply: parseInt(per.value, 10)}));
    gap.addEventListener('input', () => { document.getElementById('vGMinGap').textContent = Number(gap.value).toFixed(1) + ' s'; });
    gap.addEventListener('change', () => postJSON('/head/gesture-config', {min_gap: parseFloat(gap.value)}));
    document.getElementById('newGestureBtn').addEventListener('click', () => openGestureEditor(null));
})();
loadGestures();

// Local USB-C head (Web Serial): tune a head plugged into THIS device. The
// movement controls drive it directly (see postJSON above); the save/config
// controls still persist to the shared calibration on the server, then refresh
// the local head's copy. Shown only on a capable non-PC device (Chrome + https);
// the PC keeps tuning the server-driven board as before.
(function () {
    const btn = document.getElementById('connHeadBtn');
    if (!btn || !(WEBSERIAL_OK && !DRIVES_HEADS)) return;
    btn.style.display = '';
    function paint() {
        const on = !!LOCAL_DRIVERS[HEAD_ROBOT];
        btn.classList.toggle('active', on);
        btn.textContent = on ? 'Release head' : 'Connect head (USB-C)';
        const st = document.getElementById('status');
        if (st) {
            if (on) { st.className = 'status on'; st.textContent = 'Connected (this device, USB-C)'; }
            else { st.className = 'status off'; st.textContent = 'Not connected'; }
        }
    }
    window.onLocalHeadsChanged = paint;
    btn.addEventListener('click', function () {
        if (LOCAL_DRIVERS[HEAD_ROBOT]) disconnectHead(HEAD_ROBOT); else connectHead(HEAD_ROBOT);
    });
    paint();
})();
