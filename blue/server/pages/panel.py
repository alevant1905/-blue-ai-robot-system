"""Pure HTML template for the human-led three-robot Panel Mode page."""

PANEL_HTML = r"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Panel Mode — Blue, Hexia &amp; Casper</title>
<link rel="stylesheet" href="/assets/blue.css">
<script src="/assets/blue.js" defer></script>
<style>
:root{
  --bluec:#3da9fc;--hexiac:#b06cf0;--casperc:#f28c28;
  --cream:#faf8f4;--paper:#fff;--ink:#1a2e1a;--forest:#4a6b4a;
  --sage:#8fae8f;--slate:#64748b;--line:#cfc9bd;
  --green:#35b65a;--shadow:0 1px 3px rgba(0,0,0,.07)
}
*{box-sizing:border-box}
body{font-family:-apple-system,'Segoe UI',sans-serif;background:var(--cream);color:var(--ink);
  max-width:1060px;margin:0 auto;padding:28px 18px 110px;line-height:1.48}
h1{font-size:1.7em;margin:0 0 4px}.sub{color:var(--slate);margin:0 0 18px;max-width:850px}
.panel{background:var(--paper);border:1px solid var(--line);border-radius:15px;padding:16px;
  margin-bottom:15px;box-shadow:var(--shadow)}
.section-title{font-size:.75em;text-transform:uppercase;letter-spacing:.1em;color:var(--slate);
  font-weight:750;margin:0 0 9px}
.controls{display:flex;gap:9px;flex-wrap:wrap;align-items:center}
input[type=text],input[type=url],textarea{padding:10px 12px;border:1px solid var(--line);
  border-radius:9px;background:var(--paper);color:var(--ink);font:inherit}
input[type=text],input[type=url]{flex:1;min-width:250px}textarea{width:100%;resize:vertical;min-height:76px}
button{padding:9px 13px;border:1px solid var(--line);border-radius:9px;background:var(--paper);
  color:var(--ink);font:inherit;cursor:pointer}button:hover:not(:disabled){border-color:var(--sage)}
button.primary{background:#1a2e1a;color:#fff;border-color:#1a2e1a}button.mic.on,button.stop{background:#b42318;color:white;border-color:#b42318}
button:disabled{opacity:.46;cursor:default}.muted{color:var(--slate);font-size:.88em}.error{color:#c2413a!important}
.material-row{display:grid;grid-template-columns:1fr auto 1fr auto;gap:8px;align-items:center}
.material-row input[type=file]{max-width:100%;min-width:0;color:var(--slate)}
.chips{display:flex;gap:7px;flex-wrap:wrap;margin-top:9px}.chip{display:inline-flex;gap:6px;align-items:center;
  border-radius:999px;background:rgba(100,116,139,.1);padding:5px 9px;font-size:.82em}
.chip button{border:0;padding:0;background:transparent;color:var(--slate);font-size:1.15em;line-height:1}
.robot-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}
.robot{position:relative;border:1px solid var(--line);border-radius:14px;padding:13px;min-width:0;
  transition:border-color .16s,box-shadow .16s,transform .16s}
.robot.listening{border-color:var(--green);box-shadow:0 0 0 2px rgba(53,182,90,.18);transform:translateY(-1px)}
.robot-head{display:flex;align-items:center;gap:9px;margin-bottom:11px}.orb{width:13px;height:13px;border-radius:50%;background:var(--accent)}
.robot.listening .orb{background:var(--green);box-shadow:0 0 0 4px rgba(53,182,90,.14)}
.robot-name{font-weight:750}.robot-state{margin-left:auto;color:var(--slate);font-size:.76em}.robot.listening .robot-state{color:var(--green);font-weight:700}
.robot label{display:block;color:var(--slate);font-size:.76em;margin:8px 0 3px}.robot input[type=text]{width:100%;min-width:0;padding:8px 9px}
.docs summary{cursor:pointer;color:var(--slate);font-size:.78em;margin-top:9px}.doc-search{margin:6px 0!important}
.doc-list{max-height:170px;overflow:auto;border:1px solid rgba(100,116,139,.2);border-radius:8px;padding:6px}
.doc-list label{display:flex;gap:6px;align-items:flex-start;margin:0;padding:4px;font-size:.75em;color:var(--ink)}
.doc-list .folder{font-size:.68em;text-transform:uppercase;letter-spacing:.06em;color:var(--slate);padding:6px 4px 2px}
.local-head{margin-top:9px;font-size:.75em;padding:5px 8px;display:none}
.session-bar{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}
.discussion-row{display:flex;align-items:center;gap:13px;flex-wrap:wrap;margin-top:10px;
  padding-top:10px;border-top:1px solid rgba(100,116,139,.18)}
.discussion-row select{padding:6px 8px;border:1px solid var(--line);border-radius:8px;
  background:var(--paper);color:var(--ink);font:inherit}
.pace{display:flex;align-items:center;gap:9px;flex-wrap:wrap;flex:1;min-width:240px}
.pace input{flex:1;min-width:120px;max-width:280px}.pace .value{font-variant-numeric:tabular-nums}
button.paused{background:#1a2e1a;color:#fff;border-color:#1a2e1a}
#status{color:var(--slate);font-size:.9em;min-height:1.4em}.live-dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:#94a3b8;margin-right:6px}
.live-dot.on{background:var(--green);box-shadow:0 0 0 4px rgba(53,182,90,.12)}
#log{display:flex;flex-direction:column;gap:11px;margin:14px 0 18px;min-height:90px}
.turn{padding:11px 15px;border-radius:15px;max-width:80%;box-shadow:var(--shadow)}
.turn .who{font-size:.69em;text-transform:uppercase;letter-spacing:.09em;font-weight:750;margin-bottom:3px}
.turn.user{align-self:center;background:rgba(100,116,139,.1);border:1px solid rgba(100,116,139,.22);max-width:88%}.turn.user .who{color:var(--slate)}
.turn.blue{align-self:flex-start;background:#eaf4ff;border:1px solid #cfe4fb}.turn.blue .who{color:var(--bluec)}
.turn.hexia{align-self:flex-end;background:#f4ecfc;border:1px solid #e6d6f7}.turn.hexia .who{color:var(--hexiac)}
.turn.pico{align-self:center;background:#fff2e4;border:1px solid #f5d2ad}.turn.pico .who{color:var(--casperc)}
.turn.speaking{box-shadow:0 0 0 2px currentColor,var(--shadow)}
.note{align-self:center;color:var(--slate);font-size:.82em;text-align:center;padding:4px 10px;border-radius:999px;background:rgba(100,116,139,.08)}
.composer{position:sticky;bottom:10px;z-index:3;background:color-mix(in srgb,var(--paper) 94%,transparent);backdrop-filter:blur(14px)}
.composer-actions{display:flex;gap:8px;margin-top:8px;align-items:center;flex-wrap:wrap}.composer-actions .hint{margin-left:auto}
:root:not([data-theme="light"]) .turn.blue{background:rgba(61,169,252,.12);border-color:rgba(61,169,252,.35)}
:root:not([data-theme="light"]) .turn.hexia{background:rgba(176,108,240,.12);border-color:rgba(176,108,240,.35)}
:root:not([data-theme="light"]) .turn.pico{background:rgba(242,140,40,.12);border-color:rgba(242,140,40,.35)}
@media(max-width:820px){.robot-grid{grid-template-columns:1fr}.material-row{grid-template-columns:1fr auto}.turn{max-width:93%}}
@media(max-width:520px){body{padding-left:12px;padding-right:12px}.material-row{grid-template-columns:1fr}.material-row button{width:100%}.composer-actions .hint{width:100%;margin-left:0}}
</style>
</head>
<body>
<h1>Panel Mode</h1>
<p class="sub">Speak naturally with Blue, Hexia, and Casper in one room. Call a robot’s name to give them the floor; they answer once, then the floor returns to the room — say a name again for the next question. Say a name on its own and that robot waits for what you say next. Mentioning another robot inside the question does not switch speakers. Every robot still hears the full conversation. Turn on <strong>continuous</strong> and they discuss the topic with each other without waiting to be asked — choose who opens, pause them between turns, and say something at any time to join in. Hand them a PDF or a website mid-discussion and the next robot to speak reads it.</p>

<section class="panel">
  <div class="section-title">Discussion</div>
  <div class="controls">
    <input id="topic" type="text" maxlength="700" placeholder="Discussion topic — optional for an open conversation">
  </div>
  <div class="material-row" style="margin-top:10px">
    <input id="websiteUrl" type="url" maxlength="1200" placeholder="https://example.com/article">
    <button id="addWebsite">Add website</button>
    <input id="pdfFile" type="file" accept="application/pdf,.pdf">
    <button id="addPdf">Add PDF</button>
  </div>
  <div id="materials" class="chips" aria-live="polite"></div>
  <div id="materialStatus" class="muted" style="margin-top:7px">Websites and PDFs are read once, then shared with the whole panel. Add one in the middle of a discussion and the next robot to speak takes it up.</div>
</section>

<section class="panel">
  <div class="section-title">Who they are in this discussion</div>
  <div class="robot-grid">
    <article class="robot" id="robot-blue" style="--accent:var(--bluec)">
      <div class="robot-head"><span class="orb"></span><span class="robot-name">Blue</span><span class="robot-state">waiting</span></div>
      <label for="role-blue">Role / perspective</label><input id="role-blue" type="text" maxlength="500" placeholder="e.g. careful systems thinker">
      <label for="slang-blue">Slang / register</label><input id="slang-blue" type="text" maxlength="350" placeholder="e.g. plain Canadian English">
      <details class="docs"><summary><span id="count-blue">0</span> library documents selected</summary><input class="doc-search" data-robot="blue" type="text" placeholder="Filter library"><div class="doc-list" id="docs-blue"></div></details>
      <button class="local-head" data-connect="blue">Connect local head</button>
    </article>
    <article class="robot" id="robot-hexia" style="--accent:var(--hexiac)">
      <div class="robot-head"><span class="orb"></span><span class="robot-name">Hexia</span><span class="robot-state">waiting</span></div>
      <label for="role-hexia">Role / perspective</label><input id="role-hexia" type="text" maxlength="500" placeholder="e.g. skeptical cultural critic">
      <label for="slang-hexia">Slang / register</label><input id="slang-hexia" type="text" maxlength="350" placeholder="e.g. dry Gen X wit">
      <details class="docs"><summary><span id="count-hexia">0</span> library documents selected</summary><input class="doc-search" data-robot="hexia" type="text" placeholder="Filter library"><div class="doc-list" id="docs-hexia"></div></details>
      <button class="local-head" data-connect="hexia">Connect local head</button>
    </article>
    <article class="robot" id="robot-pico" style="--accent:var(--casperc)">
      <div class="robot-head"><span class="orb"></span><span class="robot-name">Casper</span><span class="robot-state">waiting</span></div>
      <label for="role-pico">Role / perspective</label><input id="role-pico" type="text" maxlength="500" placeholder="e.g. practical newcomer">
      <label for="slang-pico">Slang / register</label><input id="slang-pico" type="text" maxlength="350" placeholder="e.g. light Gen Z slang">
      <details class="docs"><summary><span id="count-pico">0</span> library documents selected</summary><input class="doc-search" data-robot="pico" type="text" placeholder="Filter library"><div class="doc-list" id="docs-pico"></div></details>
      <button class="local-head" data-connect="pico">Connect local head</button>
    </article>
  </div>
</section>

<section class="panel">
  <div class="session-bar">
    <div id="status"><span class="live-dot" id="liveDot"></span>Panel is ready.</div>
    <div class="controls">
      <button class="primary" id="startBtn">Start panel</button>
      <button class="stop" id="interruptBtn" disabled>Stop talking</button>
      <button id="stopBtn" disabled>End panel</button>
      <button id="saveBtn" disabled>Save transcript</button>
      <label class="muted"><input id="speakChk" type="checkbox" checked> speak replies aloud</label>
    </div>
  </div>
  <div class="discussion-row">
    <label class="muted"><input id="continuousChk" type="checkbox"> continuous discussion</label>
    <label class="muted" for="starterSel">Opens with
      <select id="starterSel">
        <option value="">whoever</option>
        <option value="blue">Blue</option>
        <option value="hexia">Hexia</option>
        <option value="pico">Casper</option>
      </select>
    </label>
    <button id="pauseBtn" disabled>Pause discussion</button>
    <label class="pace muted" for="paceRange">Pause between turns
      <input id="paceRange" type="range" min="0" max="8" step="0.1" value="1.1">
      <span class="value" id="paceLabel">1.1 s · natural</span>
    </label>
  </div>
</section>

<main id="log" aria-live="polite"><div class="note">Start the panel, then say “Blue…”, “Hexia…”, “Casper…”, or “everyone…”. Or tick continuous and let them talk it out.</div></main>

<section class="panel composer">
  <textarea id="messageInput" maxlength="1600" placeholder="Call a robot by name, then ask your question…"></textarea>
  <div class="composer-actions">
    <button class="mic" id="micBtn">Start listening</button>
    <button class="primary" id="sendBtn">Send</button>
    <span class="muted" id="micStatus">Voice recognition uses this device’s browser.</span>
    <span class="muted hint">Ctrl/⌘ + Enter to send</span>
  </div>
</section>

<audio id="panelAudio" preload="auto"></audio>
<script src="/js/ohbot-heads.js"></script>
<script>window.BLUE_PAGE = {"robots": {{ robots_json|safe }}, "docs": {{ documents_json|safe }}, "voicePrefs": {{ voice_preferences_json|safe }}};</script>
<script src="/assets/js/panel.js"></script>
</body>
</html>"""
