// The script of the page in blue/server/pages/calendar.py (CALENDAR_HTML),
// served at /assets/js/calendar.js.
    const MONTHS = ['January','February','March','April','May','June','July','August','September','October','November','December'];
    let viewY, viewM, selected, events = [];

    function pad(n){ return (n<10?'0':'')+n; }
    function ymd(d){ return d.getFullYear()+'-'+pad(d.getMonth()+1)+'-'+pad(d.getDate()); }
    function fmtTime(hm){ // 'HH:MM' -> '9:00 AM'
        if(!hm) return '';
        let [h,m] = hm.split(':').map(Number);
        const ap = h>=12?'PM':'AM'; h=h%12; if(h===0)h=12;
        return h+':'+pad(m)+' '+ap;
    }
    function esc(s){ const d=document.createElement('div'); d.textContent=s==null?'':String(s); return d.innerHTML; }

    // Monday-based weekday index (0=Mon..6=Sun)
    function mondayIdx(d){ return (d.getDay()+6)%7; }

    function gridRange(){
        const first = new Date(viewY, viewM, 1);
        const start = new Date(first); start.setDate(1 - mondayIdx(first));
        const end = new Date(start); end.setDate(start.getDate()+42); // 6 weeks
        return [start, end];
    }

    async function load(){
        const [start,end] = gridRange();
        const qs = 'start='+ymd(start)+'T00:00&end='+ymd(end)+'T00:00';
        try {
            const r = await fetch('/calendar/events?'+qs, {headers:{'Accept':'application/json'}});
            const data = await r.json();
            events = (data && data.events) ? data.events : [];
        } catch(e){ events = []; }
        renderGrid(); renderDay();
    }

    function eventsOn(dstr){
        return events.filter(e => (e.start||'').slice(0,10) === dstr)
                     .sort((a,b)=> (a.start||'').localeCompare(b.start||''));
    }

    function renderGrid(){
        document.getElementById('monthLabel').textContent = MONTHS[viewM]+' '+viewY;
        const [start] = gridRange();
        const todayStr = ymd(new Date());
        const weeks = document.getElementById('weeks');
        weeks.innerHTML = '';
        for(let i=0;i<42;i++){
            const d = new Date(start); d.setDate(start.getDate()+i);
            const dstr = ymd(d);
            const cell = document.createElement('div');
            cell.className = 'cell';
            if(d.getMonth()!==viewM) cell.className += ' other';
            if(dstr===todayStr) cell.className += ' today';
            if(dstr===selected) cell.className += ' selected';
            let html = '<div class="num">'+d.getDate()+'</div>';
            const evs = eventsOn(dstr);
            evs.slice(0,3).forEach(e=>{
                const t = e.start ? fmtTime(e.start.slice(11,16))+' ' : '';
                html += '<div class="ev'+(e.recurring?' rec':'')+'">'+t+esc(e.title)+'</div>';
            });
            if(evs.length>3) html += '<div class="more">+'+(evs.length-3)+' more</div>';
            cell.innerHTML = html;
            cell.addEventListener('click', ()=>{ selected=dstr; renderGrid(); renderDay(); });
            weeks.appendChild(cell);
        }
    }

    function renderDay(){
        const head = document.getElementById('dayHeading');
        const box = document.getElementById('dayEvents');
        if(!selected){ head.textContent='Select a day'; box.innerHTML=''; return; }
        const d = new Date(selected+'T00:00');
        head.textContent = d.toLocaleDateString(undefined,{weekday:'long',month:'long',day:'numeric',year:'numeric'});
        const evs = eventsOn(selected);
        if(!evs.length){ box.innerHTML = '<div class="empty-day">Nothing scheduled.</div>'; return; }
        box.innerHTML = '';
        evs.forEach(e=>{
            const row = document.createElement('div');
            row.className = 'ev-row';
            let time = e.start ? fmtTime(e.start.slice(11,16)) : '';
            if(e.end) time += ' - '+fmtTime(e.end.slice(11,16));
            let badges = '';
            if(e.recurrence_human) badges += '<span class="badge">'+esc(e.recurrence_human)+'</span>';
            if(e.remind_before_min>0) badges += ' <span class="badge lead">remind '+leadText(e.remind_before_min)+' before</span>';
            row.innerHTML = '<span class="ev-time">'+esc(time||'all day')+'</span>'
                + '<span class="ev-title">'+esc(e.title)+'</span>'+badges;
            row.addEventListener('click', ()=> openModal(e));
            box.appendChild(row);
        });
    }

    function leadText(m){
        if(m%10080===0) return (m/10080)+' week'+(m/10080>1?'s':'');
        if(m%1440===0) return (m/1440)+' day'+(m/1440>1?'s':'');
        if(m%60===0) return (m/60)+' hour'+(m/60>1?'s':'');
        return m+' min';
    }

    // ----- modal -----
    const overlay = document.getElementById('overlay');
    function setRepeatUI(){
        const v = document.getElementById('fRepeat').value;
        document.getElementById('customWrap').classList.toggle('hidden', v!=='custom');
        document.getElementById('untilWrap').classList.toggle('hidden', v==='');
    }
    document.getElementById('fRepeat').addEventListener('change', setRepeatUI);

    function openModal(ev){
        document.getElementById('modalMsg').textContent='';
        if(ev){
            document.getElementById('modalTitle').textContent='Edit event';
            document.getElementById('fId').value = ev.id;
            document.getElementById('fTitle').value = ev.title||'';
            document.getElementById('fDate').value = (ev.start||'').slice(0,10);
            document.getElementById('fStart').value = (ev.start||'').slice(11,16);
            document.getElementById('fEnd').value = ev.end ? ev.end.slice(11,16) : '';
            document.getElementById('fDesc').value = ev.description||'';
            const rec = ev.recurrence||'';
            const presets = ['daily','weekly','weekdays','monthly','yearly'];
            if(rec===''){ document.getElementById('fRepeat').value=''; document.getElementById('fCustom').value=''; }
            else if(presets.includes(rec)){ document.getElementById('fRepeat').value=rec; document.getElementById('fCustom').value=''; }
            else { document.getElementById('fRepeat').value='custom'; document.getElementById('fCustom').value=ev.recurrence_human||rec; }
            document.getElementById('fLead').value = String(ev.remind_before_min||0);
            document.getElementById('fDelete').classList.remove('hidden');
        } else {
            document.getElementById('modalTitle').textContent='New event';
            document.getElementById('fId').value='';
            document.getElementById('fTitle').value='';
            document.getElementById('fDate').value = selected || ymd(new Date());
            document.getElementById('fStart').value='09:00';
            document.getElementById('fEnd').value='';
            document.getElementById('fDesc').value='';
            document.getElementById('fRepeat').value='';
            document.getElementById('fCustom').value='';
            document.getElementById('fUntil').value='';
            document.getElementById('fLead').value='0';
            document.getElementById('fDelete').classList.add('hidden');
        }
        setRepeatUI();
        overlay.classList.add('open');
    }
    function closeModal(){ overlay.classList.remove('open'); }

    document.getElementById('add').addEventListener('click', ()=>openModal(null));
    document.getElementById('addForDay').addEventListener('click', ()=>openModal(null));
    document.getElementById('fCancel').addEventListener('click', closeModal);
    overlay.addEventListener('click', e=>{ if(e.target===overlay) closeModal(); });

    function repeatValue(){
        const v = document.getElementById('fRepeat').value;
        if(v==='custom') return document.getElementById('fCustom').value.trim();
        return v;
    }

    document.getElementById('fSave').addEventListener('click', async ()=>{
        const id = document.getElementById('fId').value;
        const payload = {
            title: document.getElementById('fTitle').value.trim(),
            date: document.getElementById('fDate').value,
            start: document.getElementById('fStart').value,
            end: document.getElementById('fEnd').value,
            description: document.getElementById('fDesc').value,
            recurrence: repeatValue(),
            until: document.getElementById('fUntil').value,
            remind_before_min: parseInt(document.getElementById('fLead').value||'0',10),
            user: document.getElementById('fUser').value
        };
        if(!payload.title){ document.getElementById('modalMsg').textContent='Please enter a title.'; return; }
        if(!payload.date || !payload.start){ document.getElementById('modalMsg').textContent='Please set a date and start time.'; return; }
        const url = id ? '/calendar/event/update' : '/calendar/event';
        if(id) payload.id = parseInt(id,10);
        try {
            const r = await fetch(url, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
            const data = await r.json();
            if(data && data.success===false){ document.getElementById('modalMsg').textContent = data.message||'Could not save.'; return; }
            selected = payload.date;
            closeModal(); load();
        } catch(e){ document.getElementById('modalMsg').textContent='Network error.'; }
    });

    document.getElementById('fDelete').addEventListener('click', async ()=>{
        const id = document.getElementById('fId').value;
        if(!id) return;
        if(!confirm('Delete this event? If it repeats, the whole series is removed.')) return;
        try {
            await fetch('/calendar/event/delete', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({id:parseInt(id,10)})});
            closeModal(); load();
        } catch(e){ document.getElementById('modalMsg').textContent='Network error.'; }
    });

    document.getElementById('prev').addEventListener('click', ()=>{ viewM--; if(viewM<0){viewM=11;viewY--;} load(); });
    document.getElementById('next').addEventListener('click', ()=>{ viewM++; if(viewM>11){viewM=0;viewY++;} load(); });
    document.getElementById('today').addEventListener('click', ()=>{ const n=new Date(); viewY=n.getFullYear(); viewM=n.getMonth(); selected=ymd(n); load(); });

    (function init(){ const n=new Date(); viewY=n.getFullYear(); viewM=n.getMonth(); selected=ymd(n); load(); })();
    
