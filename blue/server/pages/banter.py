"""Pure HTML template for the three-robot Comedic Banter page."""

BANTER_HTML = r"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Comedic Banter — Blue, Hexia &amp; Casper</title>
<link rel="stylesheet" href="/assets/blue.css">
<script src="/assets/blue.js" defer></script>
<style>
:root{
  --bluec:#3da9fc;--hexiac:#b06cf0;--casperc:#f28c28;
  --cream:#faf8f4;--paper:#fff;--ink:#1a2e1a;--forest:#4a6b4a;
  --sage:#8fae8f;--slate:#64748b;--blue:#3b82f6;--gold:#d4af37;
  --line:#cfc9bd;--shadow:0 1px 3px rgba(0,0,0,.06)
}
body{font-family:-apple-system,'Segoe UI',sans-serif;background:var(--cream);color:var(--ink);
  max-width:860px;margin:0 auto;padding:26px 18px;line-height:1.5}
h1{font-size:1.62em;margin:0 0 4px}
.sub{color:var(--slate);margin:0 0 16px;font-size:.95em}
.panel{background:var(--paper);border:1px solid var(--line);border-radius:14px;
  padding:15px;margin-bottom:15px;box-shadow:var(--shadow)}
.controls{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin:8px 0}
input[type=text],input[type=url]{flex:1;min-width:260px;padding:11px 13px;border:1px solid var(--line);
  border-radius:9px;background:var(--paper);color:var(--ink);font:inherit}
input[type=file]{flex:1;min-width:260px;padding:8px;border:1px dashed var(--line);
  border-radius:9px;background:var(--paper);color:var(--ink);font:inherit}
select,button{padding:9px 12px;border:1px solid var(--line);border-radius:8px;
  background:var(--paper);color:var(--ink);font:inherit;cursor:pointer}
[hidden]{display:none!important}
.source-controls{padding:10px 0 3px;border-top:1px solid rgba(100,116,139,.18);margin-top:10px}
.source-controls .controls{margin-bottom:3px}
button.primary{background:#1a2e1a;color:#fff;border-color:#1a2e1a}
button:disabled{opacity:.48;cursor:default}
.muted{color:var(--slate);font-size:.88em}
.energy{display:flex;align-items:center;gap:9px;flex:1;min-width:250px}
.energy input{flex:1}
.voice-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin-top:12px}
.voice-card{border:1px solid var(--line);border-radius:10px;padding:9px;min-width:0}
.voice-card b{display:block;margin-bottom:6px}
.voice-card .reg{font-weight:400;font-size:.78em;color:var(--slate);letter-spacing:.04em}
.voice-card.blue b{color:var(--bluec)}.voice-card.hexia b{color:var(--hexiac)}
.voice-card.pico b{color:var(--casperc)}
.voice-card select{width:100%;margin-top:5px}
#status{min-height:1.5em;margin:8px 2px;color:var(--slate);font-size:.9em}
#status.error{color:#c2413a}
#log{display:flex;flex-direction:column;gap:11px;margin:14px 0 80px}
.turn{padding:11px 15px;border-radius:15px;max-width:82%;box-shadow:var(--shadow)}
.turn .who{font-size:.7em;text-transform:uppercase;letter-spacing:.09em;font-weight:700;margin-bottom:3px}
.turn.blue{align-self:flex-start;background:#eaf4ff;border:1px solid #cfe4fb}
.turn.blue .who{color:var(--bluec)}
.turn.hexia{align-self:flex-end;background:#f4ecfc;border:1px solid #e6d6f7}
.turn.hexia .who{color:var(--hexiac)}
.turn.pico{align-self:center;background:#fff2e4;border:1px solid #f5d2ad}
.turn.pico .who{color:var(--casperc)}
.turn.speaking{box-shadow:0 0 0 2px currentColor, var(--shadow)}
.note{align-self:center;color:var(--slate);font-size:.82em;text-align:center;
  padding:4px 10px;border-radius:999px;background:rgba(100,116,139,.08)}
:root:not([data-theme="light"]) .turn.blue{background:rgba(61,169,252,.12);border-color:rgba(61,169,252,.35)}
:root:not([data-theme="light"]) .turn.hexia{background:rgba(176,108,240,.12);border-color:rgba(176,108,240,.35)}
:root:not([data-theme="light"]) .turn.pico{background:rgba(242,140,40,.12);border-color:rgba(242,140,40,.35)}
@media(max-width:680px){
  .voice-grid{grid-template-columns:1fr}.turn{max-width:91%}
}
</style>
</head>
<body>
<h1>Comedic Banter</h1>
<p class="sub">Give Blue, Hexia, and Casper a topic, website, or PDF. They read the same material, riff in a shifting order—nobody twice in a row, nobody left out—build callbacks, and land the routine together.</p>

<div class="panel">
  <div class="controls">
    <input id="topic" type="text" maxlength="500" placeholder="Topic or angle — optional when discussing a source">
  </div>
  <div class="source-controls">
    <div class="controls">
      <label class="muted">Discuss a source
        <select id="sourceKind">
          <option value="none" selected>No source · topic only</option>
          <option value="website">Website</option>
          <option value="pdf">PDF from this device</option>
        </select>
      </label>
      <input id="sourceUrl" type="url" maxlength="1200" placeholder="https://example.com/article" hidden>
      <input id="sourcePdf" type="file" accept="application/pdf,.pdf" hidden>
    </div>
    <div id="sourceInfo" class="muted">Optional: choose a website or PDF and the robots will discuss its actual contents.</div>
  </div>
  <div class="controls">
    <label class="muted">Length
      <select id="turns">
        <option value="6">6 turns · quick bit</option>
        <option value="9" selected>9 turns · full riff</option>
        <option value="12">12 turns · extended</option>
        <option value="15">15 turns · long set</option>
      </select>
    </label>
    <label class="muted">First up
      <select id="starter">
        <option value="random" selected>Surprise me</option>
        <option value="blue">Blue</option>
        <option value="hexia">Hexia</option>
        <option value="pico">Casper</option>
      </select>
    </label>
    <label class="energy muted">Energy
      <input id="energy" type="range" min="0" max="10" step="1" value="6">
      <span id="energyLabel">lively</span>
    </label>
  </div>
  <div class="voice-grid">
    <div class="voice-card blue"><b>Blue <span class="reg">boomer</span></b>
      <select id="voice-blue" aria-label="Blue voice"></select>
      <select id="rate-blue" aria-label="Blue speaking speed">
        <option value="auto">Default speed</option><option value="0.75">Slower</option>
        <option value="0.9">Relaxed</option><option value="1.0">Normal</option>
        <option value="1.15">Brisk</option><option value="1.3">Fast</option>
      </select>
    </div>
    <div class="voice-card hexia"><b>Hexia <span class="reg">Gen X</span></b>
      <select id="voice-hexia" aria-label="Hexia voice"></select>
      <select id="rate-hexia" aria-label="Hexia speaking speed">
        <option value="auto">Default speed</option><option value="0.75">Slower</option>
        <option value="0.9">Relaxed</option><option value="1.0">Normal</option>
        <option value="1.15">Brisk</option><option value="1.3">Fast</option>
      </select>
    </div>
    <div class="voice-card pico"><b>Casper <span class="reg">Gen Z</span></b>
      <select id="voice-pico" aria-label="Casper voice"></select>
      <select id="rate-pico" aria-label="Casper speaking speed">
        <option value="auto">Default speed</option><option value="0.75">Slower</option>
        <option value="0.9">Relaxed</option><option value="1.0">Normal</option>
        <option value="1.15">Brisk</option><option value="1.3">Fast</option>
      </select>
    </div>
  </div>
  <div class="controls" style="margin-top:14px">
    <button class="primary" id="startBtn">Start banter</button>
    <button id="pauseBtn" disabled>Pause</button>
    <button id="stopBtn" disabled>Stop</button>
    <button id="saveBtn" disabled>Save transcript</button>
    <label class="muted"><input id="speakChk" type="checkbox" checked> speak aloud</label>
    <label class="muted" title="Keep private family and household details out of the routine"><input id="noFamilyChk" type="checkbox" checked> no family refs</label>
  </div>
  <div id="status">Ready for a topic.</div>
</div>

<div id="log" aria-live="polite"></div>
<audio id="banterAudio" preload="auto"></audio>
<script src="/js/ohbot-heads.js"></script>
<script>window.BLUE_PAGE = {"robots": {{ robots_json|safe }}};</script>
<script src="/assets/js/banter.js"></script>
</body>
</html>
"""
