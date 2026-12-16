// The script of the page in blue/server/pages/banter.py (BANTER_HTML),
// served at /assets/js/banter.js. Values from the server arrive in window.BLUE_PAGE, set
// by the page just before it loads this file.
const ROBOTS=window.BLUE_PAGE.robots;
const ROBOT_IDS=['blue','hexia','pico'];
const logEl=document.getElementById('log');
const statusEl=document.getElementById('status');
const startBtn=document.getElementById('startBtn');
const pauseBtn=document.getElementById('pauseBtn');
const stopBtn=document.getElementById('stopBtn');
const saveBtn=document.getElementById('saveBtn');
const audioEl=document.getElementById('banterAudio');
const sourceKindEl=document.getElementById('sourceKind');
const sourceUrlEl=document.getElementById('sourceUrl');
const sourcePdfEl=document.getElementById('sourcePdf');
const sourceInfoEl=document.getElementById('sourceInfo');
const DRIVES_SERVER_HEADS=(typeof blueDeviceTag==='function')?(blueDeviceTag()==='windows'):true;

let running=false,paused=false,history=[],transcript=[],sessionId='',sessionEnded=true;
let pauseWaiters=[],activeFinish=null,audioUrl='',audioAbort=null;
let neuralVoices=[];
let preparedSource=null,activeSource=null,activeTopic='';
const serverPrefs={blue:{provider:'browser',voice:''},hexia:{provider:'browser',voice:''},pico:{provider:'browser',voice:''}};

function setStatus(text,error){
  statusEl.textContent=text||'';statusEl.className=error?'error':'';
}
function setSourceControlsDisabled(value){
  document.getElementById('topic').disabled=!!value;
  sourceKindEl.disabled=!!value;sourceUrlEl.disabled=!!value;sourcePdfEl.disabled=!!value;
}
function addNote(text){
  const el=document.createElement('div');el.className='note';el.textContent=text;
  logEl.appendChild(el);window.scrollTo(0,document.body.scrollHeight);
}
function addTurn(cfg,text){
  const el=document.createElement('div');el.className='turn '+cfg.id;
  const who=document.createElement('div');who.className='who';who.textContent=cfg.name;
  const body=document.createElement('div');body.textContent=text;
  el.appendChild(who);el.appendChild(body);logEl.appendChild(el);
  transcript.push({name:cfg.name,text:text});saveBtn.disabled=false;
  window.scrollTo(0,document.body.scrollHeight);return el;
}
function energyWord(n){
  n=+n;return n<=2?'gentle':n<=4?'warm':n<=7?'lively':n<=8?'spirited':'chaotic';
}
document.getElementById('energy').addEventListener('input',function(){
  document.getElementById('energyLabel').textContent=energyWord(this.value);
});

function syncSourcePicker(){
  const kind=sourceKindEl.value;
  sourceUrlEl.hidden=kind!=='website';sourcePdfEl.hidden=kind!=='pdf';
  preparedSource=null;
  sourceInfoEl.textContent=kind==='website'?'Paste the exact page the robots should read.':
    kind==='pdf'?'Choose a text-based PDF up to 24 MB. It is read temporarily, not saved to the library.':
    'Optional: choose a website or PDF and the robots will discuss its actual contents.';
}
sourceKindEl.addEventListener('change',syncSourcePicker);
sourceUrlEl.addEventListener('input',()=>{preparedSource=null;});
sourcePdfEl.addEventListener('change',()=>{preparedSource=null;});
syncSourcePicker();

function browserVoices(){
  const voices=(window.speechSynthesis&&window.speechSynthesis.getVoices())||[];
  return voices.filter(v=>/^(en|fr|ru|el|da)/i.test(v.lang||''));
}
function voiceRate(id){
  let saved='';try{saved=localStorage.getItem('blueVoiceRate_'+id)||'';}catch(e){}
  const n=parseFloat(saved);return saved&&!isNaN(n)?n:((ROBOTS[id]&&ROBOTS[id].voiceRate)||1);
}
function pickedBrowserVoice(id){
  let name='';try{name=localStorage.getItem('blueVoiceName_'+id)||'';}catch(e){}
  const voices=browserVoices();
  if(name){const found=voices.find(v=>v.name===name);if(found)return found;}
  const cfg=ROBOTS[id]||{};
  const genderNames=cfg.preferFemale?
    ['Samantha','Victoria','Karen','Microsoft Zira','Google UK English Female']:
    ['Daniel','Aaron','Arthur','Microsoft David','Google UK English Male'];
  for(const wanted of genderNames){
    const found=voices.find(v=>v.name===wanted||v.name.indexOf(wanted)===0);if(found)return found;
  }
  return voices.find(v=>/^en/i.test(v.lang||''))||voices[0]||null;
}
function saveVoice(id,provider,voice){
  serverPrefs[id]={provider:provider,voice:voice||''};
  fetch('/tts/preferences/'+id,{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify(serverPrefs[id])}).catch(()=>{});
}
function stopAudioOnly(){
  try{window.speechSynthesis.cancel();}catch(e){}
  if(audioAbort){try{audioAbort.abort();}catch(e){}audioAbort=null;}
  try{audioEl.pause();audioEl.removeAttribute('src');audioEl.load();}catch(e){}
  if(audioUrl){try{URL.revokeObjectURL(audioUrl);}catch(e){}audioUrl='';}
}
function previewVoice(id){
  if(running)return;
  stopAudioOnly();
  const cfg=ROBOTS[id],pref=serverPrefs[id]||{};
  const text="Hi, I'm "+cfg.name+". Ready to riff.";
  if(pref.provider==='edge'&&pref.voice){
    fetch('/tts/synthesize',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({text:text,voice:pref.voice,rate:voiceRate(id),pitch:cfg.voicePitch||1})})
      .then(r=>{if(!r.ok)throw new Error();return r.blob();})
      .then(blob=>{audioUrl=URL.createObjectURL(blob);audioEl.src=audioUrl;return audioEl.play();})
      .catch(()=>{});
    return;
  }
  try{
    const u=new SpeechSynthesisUtterance(text),v=pickedBrowserVoice(id);
    if(v){u.voice=v;u.lang=v.lang||'en-US';}u.rate=voiceRate(id);u.pitch=cfg.voicePitch||1;
    window.speechSynthesis.speak(u);
  }catch(e){}
}
function buildVoicePickers(){
  const device=browserVoices();
  ROBOT_IDS.forEach(id=>{
    const select=document.getElementById('voice-'+id);if(!select)return;
    select.innerHTML='';
    if(neuralVoices.length){
      const group=document.createElement('optgroup');group.label='Neural voices · every device';
      neuralVoices.forEach(v=>{
        const option=document.createElement('option');option.value='edge:'+v.id;
        option.textContent=v.name+' ('+v.locale+', '+v.gender+')';
        if(serverPrefs[id].provider==='edge'&&serverPrefs[id].voice===v.id)option.selected=true;
        group.appendChild(option);
      });select.appendChild(group);
    }
    const group=document.createElement('optgroup');group.label='Device voices · offline';
    const automatic=document.createElement('option');automatic.value='browser:';
    automatic.textContent='Automatic device voice';group.appendChild(automatic);
    let saved='';try{saved=localStorage.getItem('blueVoiceName_'+id)||'';}catch(e){}
    device.forEach(v=>{
      const option=document.createElement('option');option.value='browser:'+v.name;
      option.textContent=v.name+' ('+v.lang+')';
      if(serverPrefs[id].provider==='browser'&&saved===v.name)option.selected=true;
      group.appendChild(option);
    });select.appendChild(group);
    select.onchange=()=>{
      if(select.value.indexOf('edge:')===0){
        saveVoice(id,'edge',select.value.slice(5));
      }else{
        const name=select.value.slice(8);
        try{name?localStorage.setItem('blueVoiceName_'+id,name):localStorage.removeItem('blueVoiceName_'+id);}catch(e){}
        saveVoice(id,'browser',name);
      }
      previewVoice(id);
    };
  });
}
async function loadVoices(){
  try{
    const results=await Promise.all(ROBOT_IDS.map(id=>
      fetch('/tts/preferences/'+id).then(r=>r.json()).catch(()=>null)
    ).concat([fetch('/tts/voices?lang=en').then(r=>r.json()).catch(()=>null)]));
    ROBOT_IDS.forEach((id,index)=>{
      const pref=results[index];if(pref&&pref.ok)serverPrefs[id]={provider:pref.provider,voice:pref.voice||''};
    });
    const catalog=results[ROBOT_IDS.length];
    if(catalog&&catalog.ok&&Array.isArray(catalog.voices))neuralVoices=catalog.voices;
  }catch(e){}
  buildVoicePickers();
}
ROBOT_IDS.forEach(id=>{
  const rate=document.getElementById('rate-'+id);let saved='';
  try{saved=localStorage.getItem('blueVoiceRate_'+id)||'';}catch(e){}
  rate.value=saved||'auto';if(!rate.value)rate.value='auto';
  rate.onchange=()=>{
    try{rate.value==='auto'?localStorage.removeItem('blueVoiceRate_'+id):localStorage.setItem('blueVoiceRate_'+id,rate.value);}catch(e){}
    previewVoice(id);
  };
});
if(window.speechSynthesis)window.speechSynthesis.onvoiceschanged=buildVoicePickers;
buildVoicePickers();loadVoices();

// Bracketed tags ([known_facts], [DH399_AL_2026F.docx]) are never read
// aloud, as on the chat page.
function cleanSpeech(text){
  return String(text||'').replace(/\s*\[[^\[\]]{1,60}\]/g,'').replace(/[*_`#]/g,'').replace(/\s+/g,' ').trim();
}
function lipFrames(text,rate){
  const words=(text.match(/[^\s]+/g)||[]),frames=[],scale=1/(rate||1);
  words.forEach(word=>{
    const core=word.replace(/[^A-Za-z0-9\u00C0-\u024F]/g,'');
    const duration=Math.min(.72,Math.max(.14,Math.max(1,core.length)*.058))*scale;
    const moves=Math.max(1,Math.round(Math.max(1,core.length)/3)),per=duration/moves;
    for(let i=0;i<moves;i++){frames.push([.58+Math.random()*.4,per*.62]);frames.push([.08,per*.38]);}
    const last=word.slice(-1);frames.push([0,(/[.!?]/.test(last)?.38:/[,;:]/.test(last)?.2:.055)*scale]);
  });return frames;
}
function localCall(name,args){
  try{return typeof window[name]==='function'&&window[name].apply(window,args);}catch(e){return false;}
}
function headLip(cfg,frames){
  if(localCall('localHeadLip',[cfg.head,frames]))return;
  if(!DRIVES_SERVER_HEADS)return;
  fetch('/head/'+cfg.head+'/lip-seq',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({frames:frames})}).catch(()=>{});
}
function headLipStop(cfg){
  if(localCall('localHeadLipStop',[cfg.head]))return;
  if(!DRIVES_SERVER_HEADS)return;
  fetch('/head/'+cfg.head+'/lip',{method:'POST',headers:{'Content-Type':'application/json'},
    body:'{"on":false}'}).catch(()=>{});
}
function headMood(cfg,mood){
  if(!mood)return;
  const body={r:mood.r|0,g:mood.g|0,b:mood.b|0,name:mood.name||'neutral',
    expression:mood.expression||mood.name||'neutral'};
  if(cfg.headDriver!=='picoh'&&localCall('localHeadControl',[cfg.head,'/head/eye-color',body]))return;
  if(!DRIVES_SERVER_HEADS)return;
  const path=cfg.headDriver==='picoh'?'/mood':'/eye-color';
  fetch('/head/'+cfg.head+path,{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify(body)}).catch(()=>{});
}
function headRest(cfg){
  headMood(cfg,{r:0,g:0,b:0,name:'neutral',expression:'neutral'});
}
// Head gestures timed to the line: head_gestures = [{name, at}] from the
// server ("at" = seconds at voice rate 1, blue/gestures.py), scheduled from
// the first word; the returned stop() drops the rest when the line ends
// (one due within graceMs still lands). The head caps them itself.
function headGestureOne(cfg,name){
  if(localCall('localHeadGesture',[cfg.head,name,true]))return;
  if(!DRIVES_SERVER_HEADS)return;
  fetch('/head/'+cfg.head+'/gesture',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({name:name,reply:true})}).catch(()=>{});
}
function headGesture(cfg,plan,rate){
  let timers=[];
  if(!Array.isArray(plan)||!plan.length)return()=>{};
  const r=rate>0?rate:1;
  plan.slice(0,5).forEach(g=>{
    if(!g||!g.name)return;
    const ms=Math.max(0,(Number(g.at)||0)/r*1000);
    timers.push({due:Date.now()+ms,h:setTimeout(()=>headGestureOne(cfg,g.name),ms)});
  });
  return graceMs=>{const keep=Date.now()+(graceMs||0);timers.forEach(t=>{if(t.due>keep)clearTimeout(t.h);});timers=[];};
}
function speakAs(cfg,text,el,mood,gesture){
  return new Promise(resolve=>{
    const spoken=cleanSpeech(text),rate=voiceRate(cfg.id),frames=lipFrames(spoken,rate);
    const estimate=frames.reduce((sum,frame)=>sum+frame[1],0)*1000;
    let done=false,started=false,keepAlive=null,stopGestures=null;
    const embody=()=>{
      if(started)return;started=true;el.classList.add('speaking');
      headLip(cfg,frames);headMood(cfg,mood);stopGestures=headGesture(cfg,gesture,rate);
    };
    const finish=()=>{
      if(done)return;done=true;if(activeFinish===finish)activeFinish=null;
      if(keepAlive)clearInterval(keepAlive);stopAudioOnly();
      if(stopGestures){stopGestures(1500);stopGestures=null;}
      if(started){headLipStop(cfg);headRest(cfg);el.classList.remove('speaking');}
      resolve();
    };
    activeFinish=finish;
    if(!document.getElementById('speakChk').checked){
      embody();setTimeout(finish,Math.max(1300,estimate+350));return;
    }
    const speakBrowser=()=>{
      if(done)return;embody();
      try{
        const utterance=new SpeechSynthesisUtterance(spoken),voice=pickedBrowserVoice(cfg.id);
        if(voice){utterance.voice=voice;utterance.lang=voice.lang||'en-US';}
        utterance.rate=rate;utterance.pitch=cfg.voicePitch||1;
        utterance.onend=finish;utterance.onerror=finish;
        window.speechSynthesis.speak(utterance);
        keepAlive=setInterval(()=>{try{if(window.speechSynthesis.speaking){window.speechSynthesis.pause();window.speechSynthesis.resume();}}catch(e){}},9000);
      }catch(e){finish();}
    };
    const pref=serverPrefs[cfg.id]||{};
    if(pref.provider==='edge'&&pref.voice){
      audioAbort=(typeof AbortController!=='undefined')?new AbortController():null;
      const options={method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({text:spoken,voice:pref.voice,rate:rate,pitch:cfg.voicePitch||1})};
      if(audioAbort)options.signal=audioAbort.signal;
      fetch('/tts/synthesize',options).then(r=>{if(!r.ok)throw new Error();return r.blob();})
        .then(blob=>{
          if(done)return;audioUrl=URL.createObjectURL(blob);audioEl.src=audioUrl;
          audioEl.onended=finish;audioEl.onerror=finish;embody();return audioEl.play();
        }).catch(error=>{if(!done&&(!error||error.name!=='AbortError'))speakBrowser();});
    }else{speakBrowser();}
    setTimeout(finish,Math.max(25000,estimate*2.5+9000));
  });
}
function cancelCurrentSpeech(){if(activeFinish)activeFinish();else stopAudioOnly();}

function waitIfPaused(){
  if(!paused)return Promise.resolve();
  return new Promise(resolve=>pauseWaiters.push(resolve));
}
function setPaused(value){
  paused=!!value;pauseBtn.textContent=paused?'Continue':'Pause';
  setStatus(paused?'Paused after this line.':'Banter running…');
  if(!paused){const waiters=pauseWaiters.slice();pauseWaiters=[];waiters.forEach(resolve=>resolve());}
}
pauseBtn.onclick=()=>{if(running)setPaused(!paused);};

async function endSession(){
  if(sessionEnded||!sessionId)return;sessionEnded=true;
  try{await fetch('/banter/session/end',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({sessionId:sessionId})});}catch(e){}
}
async function stopRun(message){
  running=false;setPaused(false);cancelCurrentSpeech();await endSession();
  startBtn.disabled=false;pauseBtn.disabled=true;stopBtn.disabled=true;setSourceControlsDisabled(false);
  setStatus(message||'Stopped.');
}
stopBtn.onclick=()=>stopRun('Stopped.');

/* Same rules as banter_lineup() on the server: nobody twice in a row, nobody
   silent for four turns, and no two robots allowed to ping-pong the third out.
   Kept here only as a fallback if /banter/lineup cannot be reached. */
function localLineup(starter,total){
  const base=['blue','hexia','pico'];
  if(base.indexOf(starter)<0)starter=base[Math.floor(Math.random()*base.length)];
  const line=[starter];
  while(line.length<total){
    const at=line.length;
    let options=base.filter(r=>r!==line[at-1]);
    if(at>=3&&line[at-1]===line[at-3]){
      const kept=options.filter(r=>r!==line[at-2]);if(kept.length)options=kept;
    }
    const gap={};options.forEach(r=>{const seen=line.lastIndexOf(r);gap[r]=seen<0?at+1:at-seen;});
    const starved=options.filter(r=>gap[r]>=4);if(starved.length)options=starved;
    let weight=0;options.forEach(r=>{weight+=gap[r]*gap[r];});
    let roll=Math.random()*weight,pick=options[options.length-1];
    for(const r of options){roll-=gap[r]*gap[r];if(roll<=0){pick=r;break;}}
    line.push(pick);
  }
  return line;
}
async function fetchLineup(starter,total){
  try{
    const response=await fetch('/banter/lineup',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({starter:starter,turns:total})});
    const data=await response.json();
    if(response.ok&&data&&Array.isArray(data.lineup)&&data.lineup.length>=total)return data.lineup;
  }catch(e){}
  return localLineup(starter,total);
}
async function prepareSource(){
  const kind=sourceKindEl.value;
  if(kind==='none')return null;
  if(preparedSource)return preparedSource;
  const form=new FormData();form.append('kind',kind);
  if(kind==='website'){
    const url=sourceUrlEl.value.trim();
    if(!url)throw new Error('Paste the website address first.');
    form.append('url',url);
  }else{
    const file=sourcePdfEl.files&&sourcePdfEl.files[0];
    if(!file)throw new Error('Choose a PDF first.');
    if(file.size>24*1024*1024)throw new Error('That PDF is larger than 24 MB.');
    form.append('file',file,file.name);
  }
  sourceInfoEl.textContent=kind==='website'?'Reading and preparing the website…':'Reading and preparing the PDF…';
  const response=await fetch('/banter/source',{method:'POST',body:form});
  const data=await response.json().catch(()=>null);
  if(!response.ok||!data||!data.source){
    throw new Error((data&&data.error)||'The source could not be prepared.');
  }
  preparedSource=data.source;
  sourceInfoEl.textContent='Ready: '+preparedSource.label+' · '+
    Number(data.sourceCharacters||0).toLocaleString()+' readable characters';
  return preparedSource;
}
async function runBanter(){
  const enteredTopic=document.getElementById('topic').value.trim();
  if(!enteredTopic&&sourceKindEl.value==='none'){
    setStatus('Give them a topic or choose a source first.',true);
    document.getElementById('topic').focus();return;
  }
  startBtn.disabled=true;
  setStatus(sourceKindEl.value==='none'?'Getting the set ready…':'Reading the source before the set…');
  let source=null;
  try{source=await prepareSource();}
  catch(error){startBtn.disabled=false;setStatus(error&&error.message?error.message:'The source could not be prepared.',true);return;}
  const topic=enteredTopic||(source?'what stands out, fails, or deserves scrutiny in '+source.label:'');
  activeTopic=topic;activeSource=source;setSourceControlsDisabled(true);
  running=true;paused=false;history=[];transcript=[];logEl.innerHTML='';
  sessionId='banter-'+Date.now()+'-'+Math.random().toString(36).slice(2,8);sessionEnded=false;
  const total=parseInt(document.getElementById('turns').value,10)||9;
  const energy=parseInt(document.getElementById('energy').value,10)||6;
  startBtn.disabled=true;pauseBtn.disabled=false;stopBtn.disabled=false;saveBtn.disabled=true;
  addNote('Topic: '+topic+' · '+total+' turns · '+energyWord(energy)+' energy');
  if(source)addNote('Shared source: '+source.label);
  setStatus('Working out who jumps in first…');
  const lineup=await fetchLineup(document.getElementById('starter').value,total);
  if(!running)return;
  setStatus('Warming up the first riff…');
  try{await fetch('/banter/session/start',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({sessionId:sessionId})});}catch(e){}
  for(let index=0;index<total&&running;index++){
    await waitIfPaused();if(!running)break;
    const speaker=lineup[index]||lineup[index%lineup.length],cfg=ROBOTS[speaker];
    setStatus(cfg.name+' is thinking of the next beat…');
    let data=null;
    for(let attempt=0;attempt<2&&running;attempt++){
      try{
        const response=await fetch('/banter/turn',{method:'POST',headers:{'Content-Type':'application/json'},
          body:JSON.stringify({sessionId:sessionId,speaker:speaker,topic:topic,history:history,
            turnIndex:index,plannedTurns:total,energy:energy,
            noFamily:document.getElementById('noFamilyChk').checked,source:source})});
        data=await response.json().catch(()=>null);
        if(response.ok&&data&&data.text)break;
      }catch(e){data=null;}
      if(attempt===0)addNote(cfg.name+' missed the beat—trying that turn once more.');
    }
    if(!running)break;
    if(!data||!data.text){
      await stopRun('The routine stopped because '+cfg.name+' could not generate a line.');
      return;
    }
    const el=addTurn(cfg,data.text);history.push({speaker:speaker,text:data.text});
    setStatus(cfg.name+' is speaking…');
    await speakAs(cfg,data.text,el,data.eye_mood,data.head_gestures);
  }
  if(running){
    running=false;await endSession();startBtn.disabled=false;pauseBtn.disabled=true;stopBtn.disabled=true;
    setSourceControlsDisabled(false);
    setStatus('That is the set. Give them another topic or source whenever you like.');
    addNote('End of set.');
  }
}
startBtn.onclick=runBanter;
document.getElementById('topic').addEventListener('keydown',event=>{
  if(event.key==='Enter'&&!running)runBanter();
});
sourceUrlEl.addEventListener('keydown',event=>{
  if(event.key==='Enter'&&!running)runBanter();
});
saveBtn.onclick=()=>{
  if(!transcript.length)return;
  const topic=activeTopic||document.getElementById('topic').value.trim();
  const lines=['# Comedic Banter','',`**Topic:** ${topic}`,''];
  if(activeSource){
    lines.push(`**Source:** ${activeSource.label}`);
    if(activeSource.url)lines.push(`**URL:** ${activeSource.url}`);
    lines.push('');
  }
  transcript.forEach(turn=>{lines.push('**'+turn.name+':** '+turn.text,'');});
  const blob=new Blob([lines.join('\n')],{type:'text/markdown;charset=utf-8'});
  const url=URL.createObjectURL(blob),link=document.createElement('a');
  link.href=url;link.download='comedic-banter-'+new Date().toISOString().slice(0,10)+'.md';
  document.body.appendChild(link);link.click();link.remove();URL.revokeObjectURL(url);
};
window.addEventListener('beforeunload',()=>{cancelCurrentSpeech();if(!sessionEnded&&sessionId){
  try{navigator.sendBeacon('/banter/session/end',new Blob([JSON.stringify({sessionId:sessionId})],{type:'application/json'}));}catch(e){}
}});
