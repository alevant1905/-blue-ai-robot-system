// The script of the page in blue/server/pages/panel.py (PANEL_HTML),
// served at /assets/js/panel.js. Values from the server arrive in window.BLUE_PAGE, set
// by the page just before it loads this file.
const ROBOTS=window.BLUE_PAGE.robots;
const DOCS=window.BLUE_PAGE.docs;
const IDS=['blue','hexia','pico'];
const DRIVES_SERVER_HEADS=(typeof blueDeviceTag==='function')?(blueDeviceTag()==='windows'):true;
const logEl=document.getElementById('log'),statusEl=document.getElementById('status');
const startBtn=document.getElementById('startBtn'),stopBtn=document.getElementById('stopBtn');
const interruptBtn=document.getElementById('interruptBtn'),saveBtn=document.getElementById('saveBtn'),sendBtn=document.getElementById('sendBtn');
const micBtn=document.getElementById('micBtn'),inputEl=document.getElementById('messageInput');
const audioEl=document.getElementById('panelAudio'),continuousChk=document.getElementById('continuousChk');
const paceRange=document.getElementById('paceRange'),paceLabel=document.getElementById('paceLabel');
const starterSel=document.getElementById('starterSel'),pauseBtn=document.getElementById('pauseBtn');
// The floor is a LIST, not one name: "everyone" hands it to all three at once.
let running=false,busy=false,activeRobots=[],history=[],materials=[];
// Continuous discussion: a random running order the loop walks through, and the
// last robot who actually spoke, so the seam between two lineups (or between an
// answer to Alex and the next free turn) never hands anyone two turns in a row.
let loopActive=false,lineup=[],lineupFilling=false,lastRobotTurn='',continuousFailures=0;
// A turn requested ahead of time, and the state of the room it answers. Every
// line said — and every document handed over — moves that on, which is how a
// prepared turn learns it is stale.
let pendingTurn=null,historyVersion=0,materialsVersion=0;
// Paused holds the discussion between turns without giving up the running
// order; unticking continuous is the one that ends it.
let paused=false,lineupOpened=false;
let recognition=null,listening=false,resumeListening=false,activeFinish=null,audioUrl='',audioAbort=null,turnAbort=null,turnVersion=0;
let lastRobotSpeech='',echoGuardUntil=0,recognitionRestartAfter=0;
const voicePrefs=window.BLUE_PAGE.voicePrefs;

function setStatus(text,error){statusEl.innerHTML='<span class="live-dot '+(running?'on':'')+'"></span>'+escapeHtml(text||'');statusEl.className=error?'error':'';}
function escapeHtml(text){return String(text||'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function addNote(text){const el=document.createElement('div');el.className='note';el.textContent=text;logEl.appendChild(el);scrollDown();}
function addTurn(speaker,text){
  const cfg=speaker==='user'?{name:'Alex',id:'user'}:ROBOTS[speaker];
  const el=document.createElement('div');el.className='turn '+cfg.id;
  const who=document.createElement('div');who.className='who';who.textContent=cfg.name;
  const body=document.createElement('div');body.textContent=text;el.appendChild(who);el.appendChild(body);logEl.appendChild(el);
  history.push({speaker:speaker,text:text});historyVersion+=1;if(speaker!=='user')lastRobotTurn=speaker;saveBtn.disabled=false;scrollDown();return el;
}
function scrollDown(){requestAnimationFrame(()=>window.scrollTo({top:document.body.scrollHeight,behavior:'smooth'}));}
function sleep(ms){return new Promise(resolve=>setTimeout(resolve,ms));}
function continuousOn(){return !!continuousChk.checked;}
// Read live, never captured: dragging the slider mid-discussion changes the very
// next pause rather than the next time the panel is started.
function paceMs(){const seconds=parseFloat(paceRange.value);return isNaN(seconds)?1100:Math.round(seconds*1000);}
function paceWord(seconds){seconds=+seconds;return seconds<=0.2?'straight on':seconds<=1.5?'natural':seconds<=3?'unhurried':seconds<=5.5?'slow':'long pauses';}
function renderPace(){paceLabel.textContent=(+paceRange.value).toFixed(1)+' s · '+paceWord(paceRange.value);}
paceRange.addEventListener('input',renderPace);
paceRange.addEventListener('change',saveSettings);
// The gap is waited out in slices so a change to the slider — or Alex taking
// the floor — is felt at once instead of after a pause he has already changed.
async function pauseBetweenTurns(){
  const started=Date.now();
  while(running&&continuousOn()&&!busy){
    const remaining=paceMs()-(Date.now()-started);
    if(remaining<=0)return;
    await sleep(Math.min(200,remaining));
  }
}
// Accepts a name, a list of names, or nothing at all.
function setActive(robot,label){
  const list=Array.isArray(robot)?robot.slice():(robot?[robot]:[]);
  activeRobots=list.filter(id=>IDS.indexOf(id)>=0);
  IDS.forEach(id=>{const card=document.getElementById('robot-'+id),state=card.querySelector('.robot-state'),
    holding=activeRobots.indexOf(id)>=0;
    card.classList.toggle('listening',holding);state.textContent=holding?(label||'listening'):'hearing all';});
}
// Highlight a continuous speaker WITHOUT giving them the floor: nobody is being
// addressed in continuous mode, so activeRobots must stay as Alex left it.
function showSpeaking(id){
  IDS.forEach(key=>{const card=document.getElementById('robot-'+key),state=card.querySelector('.robot-state'),on=key===id;
    card.classList.toggle('listening',on);state.textContent=on?'speaking':'hearing all';});
}
function selectedSettings(){
  const out={};IDS.forEach(id=>{out[id]={role:document.getElementById('role-'+id).value.trim(),slang:document.getElementById('slang-'+id).value.trim(),documents:Array.from(document.querySelectorAll('#docs-'+id+' input[type=checkbox]:checked')).map(x=>x.value)};});return out;
}
function saveSettings(){
  try{localStorage.setItem('bluePanelSettings',JSON.stringify({topic:document.getElementById('topic').value,continuous:continuousOn(),pace:parseFloat(paceRange.value),starter:starterSel.value,robots:selectedSettings()}));}catch(e){}
}
function restoreSettings(){
  let data={};try{data=JSON.parse(localStorage.getItem('bluePanelSettings')||'{}')||{};}catch(e){}
  if(typeof data.topic==='string')document.getElementById('topic').value=data.topic;
  continuousChk.checked=!!data.continuous;
  if(typeof data.pace==='number'&&isFinite(data.pace))paceRange.value=Math.min(8,Math.max(0,data.pace));
  if(typeof data.starter==='string'&&(!data.starter||IDS.indexOf(data.starter)>=0))starterSel.value=data.starter;
  renderPace();
  IDS.forEach(id=>{const cfg=(data.robots||{})[id]||{};if(typeof cfg.role==='string')document.getElementById('role-'+id).value=cfg.role;if(typeof cfg.slang==='string')document.getElementById('slang-'+id).value=cfg.slang;});
  return data.robots||{};
}
function buildDocumentPickers(saved){
  IDS.forEach(id=>{
    const box=document.getElementById('docs-'+id);let folder='';
    DOCS.forEach(doc=>{const f=doc.folder||'Library';if(f!==folder){folder=f;const h=document.createElement('div');h.className='folder';h.textContent=f;box.appendChild(h);}
      const lab=document.createElement('label'),cb=document.createElement('input'),sp=document.createElement('span');cb.type='checkbox';cb.value=doc.filename;cb.checked=((saved[id]||{}).documents||[]).includes(doc.filename);sp.textContent=doc.filename;lab.appendChild(cb);lab.appendChild(sp);box.appendChild(lab);});
    const update=()=>{document.getElementById('count-'+id).textContent=box.querySelectorAll('input:checked').length;saveSettings();};box.addEventListener('change',update);update();
  });
  document.querySelectorAll('.doc-search').forEach(input=>input.addEventListener('input',()=>{const q=input.value.trim().toLowerCase();document.querySelectorAll('#docs-'+input.dataset.robot+' label').forEach(l=>l.hidden=!!q&&!l.textContent.toLowerCase().includes(q));}));
}
const savedSettings=restoreSettings();buildDocumentPickers(savedSettings);syncDiscussionControls();
document.getElementById('topic').addEventListener('change',saveSettings);IDS.forEach(id=>['role-','slang-'].forEach(prefix=>document.getElementById(prefix+id).addEventListener('change',saveSettings)));

function renderMaterials(){
  const box=document.getElementById('materials');box.innerHTML='';materials.forEach((source,index)=>{const chip=document.createElement('span');chip.className='chip';chip.appendChild(document.createTextNode((source.kind==='pdf'?'PDF · ':'Web · ')+source.label));const x=document.createElement('button');x.type='button';x.setAttribute('aria-label','Remove '+source.label);x.textContent='×';x.onclick=()=>{materials.splice(index,1);materialsVersion+=1;renderMaterials();};chip.appendChild(x);box.appendChild(chip);});
}
// Marked fresh for exactly one turn. After that the document is simply part of
// what the panel is working from, and saying "just handed to you" every turn
// would have them greeting it over and over.
function clearFreshMaterials(){materials.forEach(source=>{delete source.fresh;});}
async function addSource(kind){
  if(materials.length>=4){setMaterialStatus('Panel Mode accepts up to four shared materials.',true);return;}
  const form=new FormData();form.append('kind',kind);
  if(kind==='website'){const url=document.getElementById('websiteUrl').value.trim();if(!url){setMaterialStatus('Paste a website address first.',true);return;}form.append('url',url);}else{const file=document.getElementById('pdfFile').files[0];if(!file){setMaterialStatus('Choose a PDF first.',true);return;}form.append('file',file);}
  setMaterialStatus(kind==='website'?'Reading website…':'Reading PDF…');
  try{const response=await fetch('/panel/source',{method:'POST',body:form}),data=await response.json();if(!response.ok||!data.ok)throw new Error(data.error||'Source could not be prepared.');
    const source=data.source;source.fresh=true;materials.push(source);materialsVersion+=1;renderMaterials();
    setMaterialStatus('Ready: '+source.label+' · '+Number(data.sourceCharacters||0).toLocaleString()+' readable characters');
    // Mid-discussion, a turn may already be prepared against the room as it was
    // before this arrived. Throwing it away is the whole point of handing it
    // over: the next robot to speak has to have actually read it.
    if(running){discardPreparedTurn();addNote('Alex hands the panel '+source.label+' — the next to speak takes it up.');}
  }
  catch(error){setMaterialStatus(error.message||'Source could not be prepared.',true);}
}
function setMaterialStatus(text,error){const el=document.getElementById('materialStatus');el.textContent=text;el.className=error?'muted error':'muted';}
document.getElementById('addWebsite').onclick=()=>addSource('website');document.getElementById('addPdf').onclick=()=>addSource('pdf');

function localCall(name,args){try{return typeof window[name]==='function'&&window[name].apply(window,args);}catch(e){return false;}}
async function acknowledge(id){
  setActive(id);const cfg=ROBOTS[id],green={r:0,g:10,b:0};
  if(id==='blue'||id==='pico')localCall('localHeadControl',[cfg.head,'/head/eye-color',green]);
  const localNod=localCall('localHeadControl',[cfg.head,'/head/action',{action:'nod_yes',times:1}]);
  const localColor=(id==='hexia')?true:!!(typeof LOCAL_DRIVERS!=='undefined'&&LOCAL_DRIVERS[cfg.head]);
  if(localNod&&localColor)return;
  if(!DRIVES_SERVER_HEADS)return;
  try{await fetch('/panel/ack',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({robot:id})});}catch(e){}
}
// Bracketed tags ([known_facts], [DH399_AL_2026F.docx]) are never read
// aloud, as on the chat page.
function cleanSpeech(text){return String(text||'').replace(/\s*\[[^\[\]]{1,60}\]/g,'').replace(/[*_`#]/g,'').replace(/\s+/g,' ').trim();}
function normalizedSpeech(text){return String(text||'').toLowerCase().replace(/[^a-z0-9\s]/g,' ').replace(/\s+/g,' ').trim();}
function armRobotEcho(text){lastRobotSpeech=normalizedSpeech(text);echoGuardUntil=Date.now()+60000;}
function isLikelyRobotEcho(text){
  if(!lastRobotSpeech||Date.now()>echoGuardUntil)return false;
  const heard=normalizedSpeech(text);if(heard.length<4)return false;
  if(/^(?:blue|hexia|casper|everyone|everybody)$/.test(heard))return false;
  if(lastRobotSpeech.includes(heard)||heard.includes(lastRobotSpeech))return true;
  const words=heard.split(' ').filter(Boolean);if(words.length<5)return false;
  const spokenWords=new Set(lastRobotSpeech.split(' ').filter(Boolean));
  const overlap=words.filter(word=>spokenWords.has(word)).length;
  const hasDistinctiveWord=words.some(word=>word.length>=6&&spokenWords.has(word));
  return hasDistinctiveWord&&overlap/words.length>=.8;
}
// What the microphone just picked up, decided in one place and in this order.
// The echo test MUST come first. A robot whose own line contains "stop" —
// "we should stop pretending", "enough of that" — was otherwise heard by the
// microphone as Alex calling the room to order, and cut itself off mid
// sentence. Those are exactly the short utterances the stop pattern matches,
// and exactly the ones the echo test recognises as the robot's own words.
function classifyHeard(text){
  const heard=String(text||'').trim();
  if(!heard)return 'nothing';
  if(isLikelyRobotEcho(heard))return 'echo';
  if(isStopCommand(heard))return 'stop';
  return 'speech';
}
function flushRecognitionAfterSpeech(){
  echoGuardUntil=Date.now()+4000;recognitionRestartAfter=Date.now()+700;
  if(recognition&&listening&&resumeListening){try{recognition.abort();}catch(e){}}
}
function voiceRate(id){let saved='';try{saved=localStorage.getItem('blueVoiceRate_'+id)||'';}catch(e){}const n=parseFloat(saved);return saved&&!isNaN(n)?n:((ROBOTS[id]&&ROBOTS[id].voiceRate)||1);}
function browserVoices(){return ((window.speechSynthesis&&window.speechSynthesis.getVoices())||[]).filter(v=>/^(en|fr|ru|el|da)/i.test(v.lang||''));}
function preferredBrowserVoiceName(id){let name=(voicePrefs[id]&&voicePrefs[id].provider==='browser'&&voicePrefs[id].voice)||'';if(!name){try{name=localStorage.getItem('blueVoiceName_'+id)||'';}catch(e){}}return name;}
function waitForBrowserVoice(id,timeoutMs){
  const ready=()=>{const voices=browserVoices(),name=preferredBrowserVoiceName(id);return name?voices.some(v=>v.name===name):voices.length>0;};
  if(ready())return Promise.resolve(true);
  return new Promise(resolve=>{const started=Date.now(),timer=setInterval(()=>{if(ready()||Date.now()-started>=(timeoutMs||3500)){clearInterval(timer);resolve(ready());}},100);});
}
function pickedBrowserVoice(id){const name=preferredBrowserVoiceName(id),voices=browserVoices();if(name){const found=voices.find(v=>v.name===name);if(found)return found;}const cfg=ROBOTS[id]||{},wanted=cfg.preferFemale?['Samantha','Victoria','Karen','Microsoft Zira']:['Daniel','Aaron','Arthur','Microsoft David'];for(const x of wanted){const found=voices.find(v=>v.name===x||v.name.indexOf(x)===0);if(found)return found;}return voices.find(v=>/^en/i.test(v.lang||''))||voices[0]||null;}
// Chrome silently kills a single long utterance about fifteen seconds in — the
// robot stops mid-sentence and the panel simply moves on to the next one. The
// chat page hit this in 2026-07 and fixed it the same way: speak the reply as
// sentence-sized chunks queued together. The queue survives a long reply, and
// cancel() still clears the whole thing at once, so stopping them is unharmed.
function speechChunks(text){
  const sentences=String(text||'').match(/[^.!?…]+[.!?…]*\s*/g)||[text];
  const out=[];let current='';
  for(const sentence of sentences){
    if(current&&(current.length+sentence.length)>220){out.push(current);current='';}
    current+=sentence;
  }
  if(current.trim())out.push(current);
  return out.length?out:[String(text||'')];
}
// Resume only, and only when the engine has paused itself. The older trick of
// calling pause() then resume() on a HEALTHY utterance every few seconds is
// itself a truncation risk, which is the last thing this path needs.
function speechKeepAlive(){
  const timer=setInterval(()=>{
    const synth=window.speechSynthesis;
    if(!synth||(!synth.speaking&&!synth.pending)){clearInterval(timer);return;}
    if(synth.paused){try{synth.resume();}catch(e){}}
  },4000);
  return timer;
}
function lipFrames(text,rate){const words=(text.match(/[^\s]+/g)||[]),frames=[],scale=1/(rate||1);words.forEach(word=>{const core=word.replace(/[^A-Za-z0-9\u00C0-\u024F]/g,''),duration=Math.min(.72,Math.max(.14,Math.max(1,core.length)*.058))*scale,moves=Math.max(1,Math.round(Math.max(1,core.length)/3)),per=duration/moves;for(let i=0;i<moves;i++){frames.push([.58+Math.random()*.4,per*.62]);frames.push([.08,per*.38]);}frames.push([0,(/[.!?]/.test(word.slice(-1))?.38:/[,;:]/.test(word.slice(-1))?.2:.055)*scale]);});return frames;}
function headLip(cfg,frames){if(localCall('localHeadLip',[cfg.head,frames]))return;if(!DRIVES_SERVER_HEADS)return;fetch('/head/'+cfg.head+'/lip-seq',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({frames:frames})}).catch(()=>{});}
function headLipStop(cfg){if(localCall('localHeadLipStop',[cfg.head]))return;if(!DRIVES_SERVER_HEADS)return;fetch('/head/'+cfg.head+'/lip',{method:'POST',headers:{'Content-Type':'application/json'},body:'{"on":false}'}).catch(()=>{});}
function headMood(cfg,mood){if(!mood)return;const body={r:mood.r|0,g:mood.g|0,b:mood.b|0,name:mood.name||'neutral',expression:mood.expression||mood.name||'neutral'};if(localCall('localHeadControl',[cfg.head,'/head/eye-color',body]))return;if(!DRIVES_SERVER_HEADS)return;fetch('/head/'+cfg.head+(cfg.headDriver==='picoh'?'/mood':'/eye-color'),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}).catch(()=>{});}
function stopAudio(){try{window.speechSynthesis.cancel();}catch(e){}if(audioAbort){try{audioAbort.abort();}catch(e){}audioAbort=null;}try{audioEl.pause();audioEl.removeAttribute('src');audioEl.load();}catch(e){}if(audioUrl){try{URL.revokeObjectURL(audioUrl);}catch(e){}audioUrl='';}}
async function speakAs(cfg,text,el,mood,turnToken){
  const initialPref=voicePrefs[cfg.id]||{};
  if(initialPref.provider==='browser')await waitForBrowserVoice(cfg.id,3500);
  if(turnToken!==turnVersion)return;
  return new Promise(resolve=>{
    const spoken=cleanSpeech(text),rate=voiceRate(cfg.id),frames=lipFrames(spoken,rate);
    const speechWasEnabled=document.getElementById('speakChk').checked;
    let done=false,started=false,keepAlive=null;
    if(speechWasEnabled)armRobotEcho(spoken);
    const embody=()=>{if(started)return;started=true;el.classList.add('speaking');headLip(cfg,frames);headMood(cfg,mood);};
    const finish=()=>{if(done)return;done=true;if(activeFinish===finish)activeFinish=null;if(keepAlive)clearInterval(keepAlive);stopAudio();if(started){headLipStop(cfg);el.classList.remove('speaking');}if(speechWasEnabled)flushRecognitionAfterSpeech();resolve();};
    activeFinish=finish;
    if(!speechWasEnabled){embody();setTimeout(finish,700);return;}
    // Fires per chunk: the turn is over only when the whole queue has drained
    // (or been cancelled), never between two sentences of the same reply.
    const chunkDone=()=>{const synth=window.speechSynthesis;if(synth&&(synth.speaking||synth.pending))return;finish();};
    const browserSpeak=()=>{if(done||turnToken!==turnVersion)return;embody();try{const voice=pickedBrowserVoice(cfg.id);for(const part of speechChunks(spoken)){const u=new SpeechSynthesisUtterance(part);if(voice){u.voice=voice;u.lang=voice.lang||'en-US';}u.rate=rate;u.pitch=cfg.voicePitch||1;u.onend=chunkDone;u.onerror=chunkDone;window.speechSynthesis.speak(u);}keepAlive=speechKeepAlive();}catch(e){finish();}};
    const pref=voicePrefs[cfg.id]||{};
    if(pref.provider==='edge'&&pref.voice){audioAbort=typeof AbortController!=='undefined'?new AbortController():null;const options={method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text:spoken,voice:pref.voice,rate:rate,pitch:cfg.voicePitch||1})};if(audioAbort)options.signal=audioAbort.signal;fetch('/tts/synthesize',options).then(r=>{if(!r.ok)throw new Error();return r.blob();}).then(blob=>{if(done||turnToken!==turnVersion)return;audioUrl=URL.createObjectURL(blob);audioEl.src=audioUrl;audioEl.onended=finish;audioEl.onerror=finish;embody();return audioEl.play();}).catch(e=>{if(!done&&(!e||e.name!=='AbortError'))browserSpeak();});}else browserSpeak();
    // The last-resort net for a synthesis that dies without firing onend. A
    // flat 45 seconds was itself cutting long replies off — the lip schedule
    // already estimates how long this reply takes to say, so allow that with
    // generous headroom instead of guessing.
    const spokenMs=frames.reduce((total,frame)=>total+frame[1],0)*1000;
    setTimeout(finish,Math.max(45000,Math.round(spokenMs*2)+20000));
  });
}
Promise.all(IDS.map(id=>fetch('/tts/preferences/'+id).then(r=>r.json()).catch(()=>null))).then(values=>values.forEach((value,index)=>{if(value&&value.ok)voicePrefs[IDS[index]]={provider:value.provider||'browser',voice:value.voice||''};}));

function localRoutingFallback(text){
  const value=String(text||'').trim(),lower=value.toLowerCase();let explicit=[];
  if(/^(?:(?:hey|hi|hello|okay|ok|yo|please)\b[\s,!:;\-—]*)*(?:everyone|everybody|all\s+three|all\s+of\s+you)\b/i.test(value)||/(?:[,;:—-]\s*)(?:everyone|everybody|all\s+three|all\s+of\s+you)\s*[?!.]*$/i.test(value))explicit=IDS.slice();
  if(!explicit.length){const lead=value.match(/^(?:(?:hey|hi|hello|okay|ok|yo|please)\b[\s,!:;\-—]*)*(blue|hexia|casper|caspar|pico|picoh)(?=\s*[,!:;—-]|\s*$|\s+(?:what|who|how|why|when|where|do|does|did|can|could|would|will|tell|give|explain|respond|your|i)\b)/i);if(lead)explicit=[/^(casper|caspar|pico|picoh)$/i.test(lead[1])?'pico':lead[1].toLowerCase()];}
  if(!explicit.length){const trail=value.match(/(?:[,;:—-]\s*|\b(?:what\s+do\s+you\s+think|your\s+take|over\s+to\s+you)\s+)(blue|hexia|casper|caspar|pico|picoh)\s*[?!.]*$/i);if(trail)explicit=[/^(casper|caspar|pico|picoh)$/i.test(trail[1])?'pico':trail[1].toLowerCase()];}
  let residual=lower.replace(/\ball\s+of\s+you\b|\ball\s+three\b/g,' ').replace(/\b(?:hey|hi|hello|okay|ok|yo|please|and|everyone|everybody|blue|hexia|casper|caspar|pico|picoh)\b/g,' ').replace(/[^a-z0-9]+/g,' ').trim();
  return {targets:explicit.length?explicit:activeRobots.slice(),explicit:!!explicit.length,nameOnly:!!explicit.length&&!residual};
}
async function resolveRouting(text){
  try{const response=await fetch('/panel/route',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text:text,activeRobot:activeRobots})}),data=await response.json();if(response.ok&&data.ok&&Array.isArray(data.targets))return data;}catch(e){}
  return localRoutingFallback(text);
}
function isStopCommand(raw){
  const text=String(raw||'').toLowerCase().replace(/[^a-z\s]/g,' ').replace(/\s+/g,' ').trim();
  return /^(?:(?:please|robots?|blue|hexia|casper)\s+)*(?:stop|stop talking|stop speaking|be quiet|quiet|enough|cancel)(?:\s+(?:now|please|talking|speaking))?$/.test(text);
}
function interruptReply(message,keepGoing){
  turnVersion+=1;
  if(turnAbort){try{turnAbort.abort();}catch(e){}turnAbort=null;}
  // Anything prepared ahead was an answer to the room as it stood a moment ago.
  // Whether he is stopping them or cutting in, that room no longer exists.
  discardPreparedTurn();
  if(activeFinish)activeFinish();else stopAudio();
  busy=false;sendBtn.disabled=false;interruptBtn.disabled=true;
  // Cut off mid-answer is still an answer that ended: the floor goes back to
  // the room rather than staying with whoever was talking.
  setActive('');
  // "Stop talking" has to stop the discussion as well. A continuous panel that
  // resumed a second later would simply be ignoring him. `keepGoing` is for the
  // one case that is not a stop: Alex barging in on a turn to say his piece.
  if(!keepGoing&&continuousOn()){
    continuousChk.checked=false;paused=false;lineupOpened=false;saveSettings();syncDiscussionControls();
    if(message!==false)message=message||'Discussion stopped. Tick “continuous” when you want them talking again.';
  }
  if(message!==false)setStatus(message||'Stopped. Panel is listening. Call a robot by name.');
  if(resumeListening&&running&&!listening)setTimeout(startRecognition,50);
}
// A random running order, topped up from the server so the weighting that keeps
// nobody twice in a row and nobody starved lives in one place. The queue is
// kept ahead of the discussion because the next speaker has to be known while
// the current one is still talking — that is what makes preparing ahead work.
function localLineup(avoid,count,first){
  const out=[];let previous=avoid;
  for(let i=0;i<count;i++){
    if(!i&&first){previous=first;out.push(first);continue;}
    const options=IDS.filter(id=>id!==previous);previous=options[Math.floor(Math.random()*options.length)];out.push(previous);
  }
  return out;
}
async function refillLineup(first){
  if(lineupFilling)return;lineupFilling=true;
  const avoid=lineup.length?lineup[lineup.length-1]:lastRobotTurn;
  let served=null;
  try{
    const response=await fetch('/panel/lineup',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({turns:9,avoid:avoid,starter:first||''})}),data=await response.json();
    if(response.ok&&data.ok&&Array.isArray(data.lineup)&&data.lineup.length)served=data.lineup;
  }catch(e){}
  lineup=lineup.concat(served||localLineup(avoid,9,first));
  lineupFilling=false;
}
// Whoever Alex chose opens the discussion. Clearing lastRobotTurn matters: the
// no-repeat rule would otherwise drop his choice if that robot happened to
// answer him just before the discussion started.
async function openLineup(){
  lineupOpened=true;lineup=[];lineupFilling=false;
  const first=starterSel.value;
  if(first)lastRobotTurn='';
  await refillLineup(first);
}
// Synchronous on purpose: a turn is prepared the moment the previous one starts
// speaking, and waiting on the network for the name would defeat that.
function nextSpeaker(){
  if(!lineup.length)lineup=localLineup(lastRobotTurn,3);
  // Drop anyone who would speak twice in a row — at the seam between two
  // lineups, or after a robot has just answered Alex out of order.
  while(lineup.length&&lineup[0]===lastRobotTurn)lineup.shift();
  const id=lineup.length?lineup.shift():localLineup(lastRobotTurn,1)[0];
  if(lineup.length<4)refillLineup();
  return id;
}
// One requested turn: the robot, the transcript it was built from, and its own
// abort handle. `basis` is what makes a prepared turn safe — if anything was
// said after it was requested, the answer it prepared is to a conversation that
// no longer exists and it must be thrown away rather than spoken.
// The state of the room a prepared turn was built against: what has been said,
// and what the panel has been given to read.
function roomBasis(){return historyVersion+'/'+materialsVersion;}
function requestTurn(id,speculative){
  const controller=typeof AbortController!=='undefined'?new AbortController():null;
  const ticket={id:id,basis:roomBasis(),abort:controller,ready:false};
  const options={method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({speaker:id,mode:'continuous',text:'',speculative:!!speculative,
      topic:document.getElementById('topic').value.trim(),history:history,
      settings:selectedSettings(),materials:materials})};
  if(controller)options.signal=controller.signal;
  ticket.promise=fetch('/panel/turn',options).then(response=>response.json().catch(()=>null).then(data=>{
    if(!response.ok||!data||!data.ok)throw new Error((data&&data.error)||'that turn could not be generated');
    return data;
  }));
  // Settle the flag either way so nothing is left as an unhandled rejection.
  ticket.promise.then(()=>{ticket.ready=true;},()=>{ticket.ready=true;});
  return ticket;
}
// Prepare the NEXT robot's turn while this one is being spoken. The line just
// spoken is already in the transcript, so the prepared answer really does
// respond to it — the only thing it cannot know about is Alex interrupting,
// which is exactly what `basis` catches.
function primeNextTurn(){
  if(pendingTurn||!running||!continuousOn()||paused)return;
  pendingTurn=requestTurn(nextSpeaker(),true);
}
function takePreparedTurn(){
  const ticket=pendingTurn;pendingTurn=null;
  if(!ticket)return null;
  if(ticket.basis!==roomBasis()){dropTicket(ticket);return null;}
  return ticket;
}
function dropTicket(ticket){if(ticket&&ticket.abort){try{ticket.abort.abort();}catch(e){}}}
function discardPreparedTurn(){dropTicket(pendingTurn);pendingTurn=null;}
async function runContinuous(){
  if(loopActive)return;loopActive=true;continuousFailures=0;
  try{
    while(running&&continuousOn()){
      // Alex's own turn owns the floor while it runs; wait it out rather than
      // talking over him.
      if(busy){await sleep(180);continue;}
      // Paused holds between turns. Alex can still ask them things while it is
      // held; only the discussion running itself stops.
      if(paused){await sleep(200);continue;}
      const topic=document.getElementById('topic').value.trim();
      if(!topic&&!history.length){setStatus('Give them a topic, or say something, and they will take it from there.');await sleep(700);continue;}
      if(!lineupOpened){await openLineup();if(!running||!continuousOn()||busy||paused)continue;}
      // Whatever was prepared during the last turn, if the room has not moved
      // on since; otherwise ask now and wait for it as before.
      let ticket=takePreparedTurn();
      if(!ticket){
        if(!running||!continuousOn()||busy)continue;
        ticket=requestTurn(nextSpeaker(),false);
      }
      const cfg=ROBOTS[ticket.id],thisTurn=++turnVersion;
      busy=true;interruptBtn.disabled=false;showSpeaking(ticket.id);turnAbort=ticket.abort;
      setStatus(cfg.name+(ticket.ready?' is speaking…':' is thinking…'));
      try{
        const data=await ticket.promise;turnAbort=null;
        if(thisTurn!==turnVersion||!running)continue;
        continuousFailures=0;
        const el=addTurn(ticket.id,data.text);setStatus(cfg.name+' is speaking…');
        clearFreshMaterials();
        primeNextTurn();
        await speakAs(cfg,data.text,el,data.eye_mood,thisTurn);
      }catch(error){
        if((error&&error.name==='AbortError')||thisTurn!==turnVersion)continue;
        continuousFailures+=1;
        addNote(cfg.name+' could not take a turn: '+((error&&error.message)||'unknown error'));
        if(continuousFailures>=3){continuousChk.checked=false;saveSettings();setStatus('The discussion stopped: the robots could not keep answering.',true);}
        else await sleep(1500);
      }finally{
        if(thisTurn===turnVersion){busy=false;turnAbort=null;interruptBtn.disabled=true;setActive(activeRobots);}
      }
      await pauseBetweenTurns();
    }
  }finally{loopActive=false;discardPreparedTurn();}
}
// Pause holds the discussion between turns: the robot speaking finishes its
// sentence, then nobody takes the next turn until Alex says so. The running
// order and anything already prepared survive it, which is what makes it a
// pause rather than a stop.
function setPaused(on){
  paused=!!on&&continuousOn();
  syncDiscussionControls();
  if(!running||!continuousOn())return;
  if(paused)setStatus('Discussion paused once this turn ends. Ask them anything, or resume.');
  else{setStatus('Back to the discussion…');runContinuous();}
}
function syncDiscussionControls(){
  const live=running&&continuousOn();
  pauseBtn.disabled=!live;
  pauseBtn.textContent=(paused&&live)?'Resume discussion':'Pause discussion';
  pauseBtn.classList.toggle('paused',paused&&live);
}
pauseBtn.onclick=()=>setPaused(!paused);
function setContinuous(on){
  continuousChk.checked=!!on;saveSettings();paused=false;
  if(!continuousChk.checked){discardPreparedTurn();lineupOpened=false;syncDiscussionControls();setStatus('Continuous discussion off. Call a robot by name.');return;}
  // A fresh discussion, so whoever Alex chose as the opener actually opens it.
  lineupOpened=false;syncDiscussionControls();
  if(!running)startPanel();
  setStatus('They will discuss it on their own — say something whenever you want to join in.');
  runContinuous();
}
continuousChk.onchange=()=>setContinuous(continuousChk.checked);
starterSel.onchange=saveSettings;
async function submitUtterance(raw){
  const text=String(raw||'').replace(/\s+/g,' ').trim();if(!text)return;if(isStopCommand(text)){interruptReply();return;}
  // In a continuous discussion Alex would otherwise never get a word in: a
  // robot is nearly always mid-turn, so his line cuts that turn short instead
  // of being dropped. The discussion itself keeps running.
  if(busy){if(!continuousOn())return;interruptReply(false,true);}
  if(!running)startPanel();
  const thisTurn=++turnVersion;inputEl.value='';busy=true;sendBtn.disabled=true;interruptBtn.disabled=false;
  // Set only when a bare name was called and nobody answered yet — that is the
  // one case where the floor survives into the next utterance.
  let heldForFollowUp=false;
  try{
    const routing=await resolveRouting(text),targets=routing.targets||[];addTurn('user',text);
    if(thisTurn!==turnVersion)return;
    // Unaddressed, the remark reaches nobody — unless the discussion is running
    // on its own, in which case it is simply the next thing said in the room and
    // whoever speaks next answers it.
    if(!targets.length){setStatus(continuousOn()?'Heard. They will pick it up.':'Everyone heard that. Call Blue, Hexia, or Casper by name to choose who answers.',!continuousOn());return;}
    for(const id of targets){if(thisTurn!==turnVersion||!running)return;await acknowledge(id);if(thisTurn!==turnVersion||!running)return;if(routing.nameOnly)continue;setStatus(ROBOTS[id].name+' is thinking…');
      turnAbort=typeof AbortController!=='undefined'?new AbortController():null;const options={method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({speaker:id,text:text,topic:document.getElementById('topic').value.trim(),history:history,settings:selectedSettings(),materials:materials})};if(turnAbort)options.signal=turnAbort.signal;
      const response=await fetch('/panel/turn',options);turnAbort=null;
      if(thisTurn!==turnVersion||!running)return;
      const data=await response.json();if(!response.ok||!data.ok){addNote(ROBOTS[id].name+' could not answer: '+(data.error||'unknown error'));continue;}
      const el=addTurn(id,data.text);clearFreshMaterials();await speakAs(ROBOTS[id],data.text,el,data.eye_mood,thisTurn);
    }
    // The floor lasts one answer. A robot that has finished replying goes back
    // to hearing-all, so the next thing said reaches nobody until Alex names
    // someone again — otherwise the last speaker quietly keeps answering
    // everything, including remarks meant for the room.
    // The exception is a bare name: "Hexia" with no question IS the act of
    // addressing her, so she holds the floor for the sentence that follows.
    if(thisTurn===turnVersion){
      // setActive(targets), not whatever the acknowledgement loop left behind:
      // it lights each robot in turn, so "everyone" used to end with only
      // Casper holding the floor and answering the next question alone.
      if(routing.nameOnly){heldForFollowUp=true;setActive(targets);setStatus(targets.map(id=>ROBOTS[id].name).join(', ')+' listening.');}
      else setStatus(continuousOn()?'Back to the discussion…':'Panel is listening. Call a robot by name.');
    }
  }catch(error){if(error&&error.name!=='AbortError'&&thisTurn===turnVersion)setStatus(error.message||'Panel turn failed.',true);}finally{if(thisTurn===turnVersion){if(!heldForFollowUp)setActive('');turnAbort=null;busy=false;sendBtn.disabled=false;interruptBtn.disabled=true;if(resumeListening&&running&&!listening)startRecognition();}}
}
function startPanel(){running=true;startBtn.disabled=true;stopBtn.disabled=false;paused=false;lineupOpened=false;saveSettings();syncDiscussionControls();
  if(continuousOn()){setStatus('They will discuss it on their own — say something whenever you want to join in.');runContinuous();}
  else setStatus('Panel is listening. Call a robot by name.');}
function stopPanel(){running=false;interruptReply(false);startBtn.disabled=false;stopBtn.disabled=true;paused=false;lineupOpened=false;setActive('');syncDiscussionControls();stopRecognition(false);setStatus('Panel ended. The transcript is still available.');}
startBtn.onclick=startPanel;interruptBtn.onclick=()=>interruptReply();stopBtn.onclick=stopPanel;sendBtn.onclick=()=>submitUtterance(inputEl.value);inputEl.addEventListener('keydown',event=>{if(event.key==='Enter'&&(event.ctrlKey||event.metaKey)){event.preventDefault();submitUtterance(inputEl.value);}});

function setupRecognition(){
  const SR=window.SpeechRecognition||window.webkitSpeechRecognition;if(!SR){micBtn.disabled=true;document.getElementById('micStatus').textContent='Voice recognition is not available in this browser; use the text box.';return;}
  recognition=new SR();recognition.continuous=true;recognition.interimResults=true;recognition.lang='en-CA';
  recognition.onstart=()=>{listening=true;micBtn.classList.add('on');micBtn.textContent='Stop listening';document.getElementById('micStatus').textContent='Listening for a robot name…';};
  recognition.onresult=event=>{let finalText='',interim='';for(let i=event.resultIndex;i<event.results.length;i++){const t=event.results[i][0].transcript;if(event.results[i].isFinal)finalText+=t;else interim+=t;}const heard=(finalText||interim).trim();const kind=classifyHeard(heard);if(kind==='echo'){document.getElementById('micStatus').textContent='Ignoring robot audio…';return;}if(kind==='stop'){interruptReply();return;}if(interim&&!busy)document.getElementById('micStatus').textContent='Hearing: '+interim;if(finalText&&!busy)submitUtterance(finalText);};
  recognition.onerror=event=>{if(event.error!=='aborted'&&event.error!=='no-speech')document.getElementById('micStatus').textContent='Microphone: '+event.error;};
  recognition.onend=()=>{listening=false;micBtn.classList.remove('on');micBtn.textContent='Start listening';if(resumeListening&&running)setTimeout(startRecognition,Math.max(250,recognitionRestartAfter-Date.now()));};
}
function startRecognition(){if(!recognition||listening)return;const delay=recognitionRestartAfter-Date.now();if(delay>0){setTimeout(startRecognition,delay);return;}if(!running)startPanel();resumeListening=true;try{recognition.start();}catch(e){}}
function stopRecognition(temporary){if(!temporary)resumeListening=false;if(recognition&&listening){try{recognition.abort();}catch(e){}}}
micBtn.onclick=()=>{if(listening||resumeListening)stopRecognition(false);else startRecognition();};setupRecognition();

saveBtn.onclick=()=>{const lines=['# Panel Mode transcript','',`**Topic:** ${document.getElementById('topic').value.trim()||'Open conversation'}`,''];materials.forEach(s=>lines.push(`**Shared ${s.kind}:** ${s.label}`));lines.push('');history.forEach(item=>lines.push('**'+(item.speaker==='user'?'Alex':ROBOTS[item.speaker].name)+':** '+item.text+'\n'));const blob=new Blob([lines.join('\n')],{type:'text/markdown'}),a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download='panel-transcript-'+new Date().toISOString().slice(0,10)+'.md';document.body.appendChild(a);a.click();setTimeout(()=>{URL.revokeObjectURL(a.href);a.remove();},0);};

function initLocalHeads(){if(DRIVES_SERVER_HEADS)return;if(typeof WEBSERIAL_OK==='undefined'||!WEBSERIAL_OK)return;document.querySelectorAll('[data-connect]').forEach(button=>{button.style.display='inline-block';button.onclick=async()=>{const id=button.dataset.connect;await connectHead(ROBOTS[id].head);button.textContent=(typeof LOCAL_DRIVERS!=='undefined'&&LOCAL_DRIVERS[ROBOTS[id].head])?'Local head connected':'Connect local head';};});}
window.onLocalHeadsChanged=initLocalHeads;window.onLocalHeadsNote=message=>addNote(message);initLocalHeads();
window.addEventListener('beforeunload',()=>{stopRecognition(false);stopAudio();});
