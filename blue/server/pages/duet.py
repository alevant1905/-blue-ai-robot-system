"""Extracted verbatim from bluetools.py (see blue/server/pages).

Do not import bluetools here; this module is pure data.
"""

DUET_HTML = """<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Blue &amp; Hexia — Let them talk</title>
<link rel="stylesheet" href="/assets/blue.css">
<script src="/assets/blue.js" defer></script>
<style>
 :root{ --bluec:#3da9fc; --hexiac:#b06cf0;
   --cream:#faf8f4; --paper:#ffffff; --ink:#1a2e1a; --forest:#4a6b4a;
   --sage:#8fae8f; --slate:#64748b; --blue:#3b82f6; --gold:#d4af37;
   --line:#cfc9bd; --shadow:0 1px 3px rgba(0,0,0,.06); }
 body{font-family:-apple-system,'Segoe UI',sans-serif;background:var(--cream);color:var(--ink);max-width:760px;margin:0 auto;padding:26px 18px;line-height:1.5}
 h1{font-size:1.5em;margin-bottom:4px}
 p.sub{color:var(--slate);margin-bottom:16px;font-size:.95em}
 .controls{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-bottom:14px}
 input[type=text]{flex:1;min-width:200px;padding:10px 12px;border:1px solid var(--line);border-radius:8px;font:inherit}
 select,button{padding:9px 13px;border:1px solid var(--line);border-radius:8px;background:var(--paper);font:inherit;cursor:pointer;color:var(--ink)}
 button.primary{background:#1a2e1a;color:#fff;border-color:#1a2e1a}
 button:disabled{opacity:.5;cursor:default}
 .muted{color:var(--slate);font-size:.9em}
 #log{display:flex;flex-direction:column;gap:10px;margin-top:12px}
 .turn{padding:10px 14px;border-radius:14px;max-width:84%;box-shadow:var(--shadow)}
 .turn .who{font-size:.7em;text-transform:uppercase;letter-spacing:.08em;font-weight:700;margin-bottom:3px}
 .turn.blue{align-self:flex-start;background:#eaf4ff;border:1px solid #cfe4fb}
 .turn.blue .who{color:var(--bluec)}
 .turn.hexia{align-self:flex-end;background:#f4ecfc;border:1px solid #e6d6f7}
 .turn.hexia .who{color:var(--hexiac)}
 .turn.speaking{box-shadow:0 0 0 2px currentColor}
 .qpanel{border:1px solid var(--line);border-radius:10px;padding:12px;background:var(--paper);margin:8px 0 14px;box-shadow:var(--shadow)}
 .qhead{display:flex;justify-content:space-between;align-items:center;gap:10px;margin-bottom:10px}
 .qmode{display:flex;gap:6px;flex-wrap:wrap}
 .qmode button.active{background:#1a2e1a;color:#fff;border-color:#1a2e1a}
 #questionText{width:100%;min-height:74px;box-sizing:border-box;border:1px solid var(--line);border-radius:8px;padding:10px 12px;font:inherit;resize:vertical;color:var(--ink);background:var(--paper)}
 .qactions{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:9px}
 #qRecordBtn.recording{background:#e9534e;border-color:#e9534e;color:#fff}
 .srcbox{border:1px solid var(--line);border-radius:8px;padding:8px;max-height:180px;overflow:auto;background:var(--paper);font-size:.9em}
 .srcbox .fold{font-size:.72em;text-transform:uppercase;letter-spacing:.06em;color:var(--forest);margin:7px 0 3px;font-weight:600}
 .srcbox .fold:first-child{margin-top:0}
 .srcbox label{display:flex;gap:7px;align-items:flex-start;padding:3px 0;cursor:pointer}
 .srcbox input{margin-top:3px;flex:none}
 .srccount{font-size:.8em;color:var(--slate)}
 /* 🔬 deep dive: the live shared notebook — the theory under construction. */
 #notebookPanel{border:1px dashed var(--line);border-radius:10px;padding:8px 12px;background:var(--paper);margin-top:12px}
 #notebookPanel summary{cursor:pointer;font-weight:600;color:var(--forest);font-size:.9em}
 #notebookPanel .nbrow{margin:4px 0;font-size:.88em;color:var(--ink);line-height:1.45}
 #notebookPanel .nbrow b{color:var(--forest);font-size:.82em;text-transform:uppercase;letter-spacing:.05em}
 #notebookPanel .nbstamp{font-size:.75em;color:var(--slate);margin-top:6px}
 #notebookPanel .workspace{display:grid;grid-template-columns:minmax(112px,150px) 1fr;gap:5px 10px;border-bottom:1px solid var(--line);padding:8px 0 10px;margin-bottom:8px}
 #notebookPanel .wlabel{font-size:.72em;text-transform:uppercase;letter-spacing:.06em;color:var(--forest);font-weight:700}
 #notebookPanel .wvalue{font-size:.88em;color:var(--ink);line-height:1.35;min-width:0;overflow-wrap:anywhere}
 #notebookPanel .wempty{color:var(--slate);font-style:italic}
 #notebookPanel .statusMatrix{grid-column:1/-1;display:grid;grid-template-columns:repeat(4,minmax(90px,1fr));gap:6px;margin-bottom:4px}
 #notebookPanel .statusCell{border:1px solid var(--line);border-radius:8px;background:#fff;padding:6px 7px;min-width:0}
 #notebookPanel .statusCell b{display:block;font-size:.68em;text-transform:uppercase;letter-spacing:.06em;color:var(--forest);margin-bottom:2px}
 #notebookPanel .statusCell span{display:block;font-size:.82em;color:var(--ink);overflow-wrap:anywhere}
 #notebookPanel .liveArtifact{grid-column:1/-1;border-top:1px solid var(--line);padding-top:8px;margin-top:4px}
 #notebookPanel .artifactTitle{font-size:.74em;text-transform:uppercase;letter-spacing:.06em;color:var(--forest);font-weight:700;margin-bottom:5px}
 #notebookPanel .artifactHint{font-size:.76em;color:var(--slate);margin-bottom:6px}
 #notebookPanel .artifactTable{width:100%;border-collapse:collapse;table-layout:fixed;font-size:.82em;background:#fff}
 #notebookPanel .artifactTable th,#notebookPanel .artifactTable td{border:1px solid var(--line);padding:6px 7px;vertical-align:top;overflow-wrap:anywhere}
 #notebookPanel .artifactTable th{background:#f3f7f1;color:var(--forest);text-align:left;font-weight:700}
 #notebookPanel .artifactTable td:first-child{font-weight:600;background:#fafbf8;width:24%}
 #notebookPanel .artifactTable td[contenteditable="true"]{min-height:28px;outline:none}
 #notebookPanel .artifactTable td[contenteditable="true"]:focus{box-shadow:inset 0 0 0 2px var(--forest);background:#fffef6}
 #notebookPanel .rawNotebook{border-top:1px solid var(--line);padding-top:6px}
 #notebookPanel .rawNotebook summary{font-size:.78em;color:var(--slate);font-weight:600}
 #conceptGraph{display:none;margin-top:10px;border-top:1px solid var(--line);padding-top:8px}
 #conceptGraph .gtitle{font-size:.72em;text-transform:uppercase;letter-spacing:.06em;color:var(--forest);font-weight:700;margin-bottom:6px}
 #conceptGraph .gbody{display:flex;gap:8px;align-items:stretch;overflow:auto;padding-bottom:2px}
 #conceptGraph .gnode{min-width:112px;max-width:170px;border:1px solid var(--line);border-radius:8px;background:#fff;padding:6px 8px;font-size:.78em;line-height:1.25;box-shadow:var(--shadow)}
 #conceptGraph .gnode.core{border-color:var(--forest);background:#f3f7f1;font-weight:600}
 #conceptGraph .gnode.supported{border-color:#74a66a}
 #conceptGraph .gnode.tentative{border-color:#d4af37}
 #conceptGraph .gnode.contested{border-color:#d46a6a}
 #conceptGraph .gedge{align-self:center;color:var(--slate);font-size:.85em}
 #conceptGraph .gedge.supported{color:#3f8f4a}
 #conceptGraph .gedge.tentative{color:#b58a13}
 #conceptGraph .gedge.contested{color:#c54a4a}
 /* Midnight: the robots' identity bubbles become glass tints. */
 :root:not([data-theme="light"]) .turn.blue{background:rgba(61,169,252,.12);border-color:rgba(61,169,252,.35)}
 :root:not([data-theme="light"]) .turn.hexia{background:rgba(176,108,240,.12);border-color:rgba(176,108,240,.35)}
</style></head><body>
<h1>Blue &amp; Hexia</h1>
<p class="sub">Give them one decision question or link, and optionally assign perspectives. Normal duets move through definitions, positions, challenge, test, adjudication, and synthesis. Conclusions become binding; an open-ended run continues only into a genuinely distinct question and stops after at most three inquiries. Checked readings become that robot's source boundary. Each speaks in their own voice and moves their own head, taking turns. (Both heads connected works best; if a head is off it just won't move.)</p>
<p class="sub" id="devNote" style="margin-top:-8px;display:none"></p>
<div class="controls">
 <input type="text" id="topic" placeholder="Topic (optional) — e.g. what makes a good story">
</div>
<div class="controls">
 <input type="text" id="url" placeholder="Link (optional) — paste an article or YouTube URL for them to discuss">
</div>
<div class="controls">
 <input type="text" id="roleBlue" placeholder="Blue's role / perspective (optional) — e.g. argue cities beat small towns">
 <input type="text" id="roleHexia" placeholder="Hexia's role / perspective (optional) — e.g. a sceptical detective">
</div>
<div class="controls">
 <input type="text" id="toneBlue" placeholder="Blue's tone (optional) — e.g. dry and sardonic">
 <input type="text" id="toneHexia" placeholder="Hexia's tone (optional) — e.g. bubbly and dramatic">
</div>
<div class="controls">
 <input type="text" id="slangBlue" placeholder="Blue's slang / dialect (optional) — e.g. 1920s slang">
 <input type="text" id="slangHexia" placeholder="Hexia's slang / dialect (optional) — e.g. Gen Z slang">
</div>
<div class="controls">
 <label class="muted" style="flex:1;display:flex;flex-direction:column;gap:4px">Blue's voice<select id="voiceBlue"></select></label>
 <label class="muted" style="flex:1;display:flex;flex-direction:column;gap:4px">Hexia's voice<select id="voiceHexia"></select></label>
</div>
<div class="controls">
 <label class="muted" style="flex:1;display:flex;flex-direction:column;gap:4px">Blue's speed<select id="rateBlue"><option value="auto">Default</option><option value="0.7">Slower</option><option value="0.85">Slow</option><option value="1.0">Normal</option><option value="1.15">Brisk</option><option value="1.3">Fast</option></select></label>
 <label class="muted" style="flex:1;display:flex;flex-direction:column;gap:4px">Hexia's speed<select id="rateHexia"><option value="auto">Default</option><option value="0.7">Slower</option><option value="0.85">Slow</option><option value="1.0">Normal</option><option value="1.15">Brisk</option><option value="1.3">Fast</option></select></label>
</div>
<div class="controls">
 <div style="flex:1;display:flex;flex-direction:column;gap:5px">
  <span class="muted">Blue checked readings — only these library docs (<span class="srccount" id="cntBlue">0</span> selected)</span>
  <div id="sourcesBlue" class="srcbox" style="border-color:#cfe4fb"></div>
 </div>
 <div style="flex:1;display:flex;flex-direction:column;gap:5px">
  <span class="muted">Hexia checked readings — only these library docs (<span class="srccount" id="cntHexia">0</span> selected)</span>
  <div id="sourcesHexia" class="srcbox" style="border-color:#e6d6f7"></div>
 </div>
</div>
<div class="controls">
 <label class="muted" title="How spirited the discussion is — calm and agreeable at the left, provocative and sparring at the right" style="flex:1;display:flex;align-items:center;gap:10px;min-width:240px">Spice
  <input type="range" id="spice" min="0" max="10" step="1" value="5" style="flex:1">
  <span id="spiceVal" class="muted" style="min-width:96px;text-align:right">balanced</span></label>
</div>
<div class="controls">
 <select id="turns"><option value="4">4 turns</option><option value="6">6 turns</option><option value="8">8 turns</option><option value="10" selected>10-turn inquiry</option><option value="12">12-turn inquiry</option><option value="20">20 turns max</option><option value="0">open-ended (up to 3 distinct inquiries)</option></select>
 <select id="starter"><option value="hexia">Hexia starts</option><option value="blue">Blue starts</option></select>
 <button class="primary" id="startBtn">Start</button>
 <button id="questionBtn" disabled title="Pause the duet so a student can ask a question">Question</button>
 <button id="pauseBtn" disabled title="Pause after the current spoken line, then continue without restarting">Pause</button>
 <button id="stopBtn" disabled>Stop</button>
 <button id="saveBtn" disabled title="Download the written dialogue (with the run's settings) as a Markdown file">💾 Save</button>
 <label class="muted"><input type="checkbox" id="speakChk" checked> speak aloud</label>
 <label class="muted" title="They search the internet for the subject first and ground the conversation in what they find"><input type="checkbox" id="researchChk"> research the web</label>
 <label class="muted" title="While they talk, Blue watches his inbox: an email with duet in the subject joins the conversation live, and the sender gets their spoken answer mailed back"><input type="checkbox" id="mailChk" checked> 📧 answer duet mail</label>
 <label class="muted" title="They know students are listening: jargon gets glossed in a breath, examples land in student life, they sometimes address the room, and the final turns end on a position plus a question for the class"><input type="checkbox" id="classChk"> 🎓 classroom mode</label>
 <label class="muted" title="They read the best-matching Wikipedia article on the subject first and ground the conversation in it"><input type="checkbox" id="wikiChk"> consult Wikipedia</label>
 <label class="muted" title="Keep Alex's private family and household details out of the robots' dialogue"><input type="checkbox" id="noFamilyChk" checked> no family refs</label>
 <label class="muted" title="Joint research protocol: Builder and Examiner jobs, phases, and a canonical notebook of competing models, blocking active tasks, first-class experiments, execution modes, evidence-gated edits, validation decisions, confidence provenance, dependencies, archives, reopenings and concept compression — so the talk carries inquiry cycles to completion"><input type="checkbox" id="protoChk"> 🔬 deep dive</label>
</div>
<div id="questionPanel" class="qpanel" style="display:none">
 <div class="qhead">
  <b>Student question</b>
  <div class="qmode">
   <button id="qTypeBtn" class="active" type="button">Type</button>
   <button id="qSpeakBtn" type="button">Speak</button>
  </div>
 </div>
 <textarea id="questionText" placeholder="Type the student's question here"></textarea>
 <div id="qSpeakBox" style="display:none">
  <button id="qRecordBtn" type="button">Start recording</button>
  <span id="qRecordStatus" class="muted">Speak the question, then stop recording.</span>
 </div>
 <div class="qactions">
  <button class="primary" id="qSubmitBtn" type="button">Send question</button>
  <button id="qCancelBtn" type="button">Cancel</button>
  <span class="muted" id="qStatus">Dialogue paused while the question is open.</span>
 </div>
</div>
<div id="usbHeads" class="controls" style="display:none;flex-direction:column;align-items:stretch;gap:10px;border:1px dashed #cfc9bd;border-radius:10px;padding:12px;background:#fff">
 <div class="muted" style="font-weight:600;color:#1a2e1a">Heads on this device (USB-C)</div>
 <div style="display:flex;gap:10px;flex-wrap:wrap">
  <div style="flex:1;min-width:210px;display:flex;flex-direction:column;gap:6px;border:1px solid #cfe4fb;border-radius:8px;padding:8px">
   <div><b style="color:var(--bluec)">Blue</b> &mdash; <span id="stBlueHead" class="muted">not connected</span></div>
   <div style="display:flex;gap:6px;flex-wrap:wrap">
    <button id="connBlue">Connect</button><button id="nodBlue" disabled>Nod (test)</button><button id="discBlue" disabled>Disconnect</button>
   </div>
  </div>
  <div style="flex:1;min-width:210px;display:flex;flex-direction:column;gap:6px;border:1px solid #e6d6f7;border-radius:8px;padding:8px">
   <div><b style="color:var(--hexiac)">Hexia</b> &mdash; <span id="stHexiaHead" class="muted">not connected</span></div>
   <div style="display:flex;gap:6px;flex-wrap:wrap">
    <button id="connHexia">Connect</button><button id="nodHexia" disabled>Nod (test)</button><button id="discHexia" disabled>Disconnect</button>
   </div>
  </div>
 </div>
 <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap">
  <button id="swapHeads">Swap Blue/Hexia</button>
  <span class="muted" style="font-size:.85em">Plug Blue and Hexia into this Mac, Connect each, then Nod to check which is which (Swap if needed).</span>
 </div>
</div>
<details id="notebookPanel" style="display:none" open>
 <summary>📓 Shared research notebook — the knowledge base they're testing</summary>
 <div id="notebookBody"></div>
 <div id="conceptGraph"></div>
 <div class="nbstamp" id="notebookStamp"></div>
</details>
<div id="log"></div>
<script src="/js/ohbot-heads.js"></script>
<script>window.BLUE_PAGE = {"robots": {{ robots_json|safe }}, "docs": {{ documents_json|safe }}};</script>
<script src="/assets/js/duet.js"></script></body></html>"""
