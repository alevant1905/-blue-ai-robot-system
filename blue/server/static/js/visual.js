// The script of the page in blue/server/pages/visual.py (VISUAL_HTML),
// served at /assets/js/visual.js.
    const SCHEMA = {
        person: [['relationship','Relationship'],['typical_appearance','Appearance'],['description','About them'],['common_locations','Usually found'],['notes','Notes']],
        place:  [['description','About'],['typical_contents','Typically contains'],['typical_lighting','Lighting'],['notes','Notes']],
        object: [['category','Category'],['description','About'],['typical_location','Usually kept'],['notes','Notes']]
    };
    const PERSON_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="8" r="4"/><path d="M4 20c0-4 4-6 8-6s8 2 8 6"/></svg>';
    let curType='person', items=[];
    function esc(s){ const d=document.createElement('div'); d.textContent=s==null?'':String(s); return d.innerHTML; }
    function imgUrl(it){ return '/visual/image?type='+curType+'&id='+it.id+'&t='+(it._t||0); }

    async function load(){
        try {
            const r=await fetch('/visual/list?type='+curType,{headers:{'Accept':'application/json'}});
            const data=await r.json(); items=(data&&data.items)?data.items:[];
        } catch(e){ items=[]; }
        render();
    }
    function subLine(it){
        if(curType==='person') return it.relationship||it.typical_appearance||it.description||'';
        if(curType==='object') return it.category||it.description||'';
        return it.description||it.typical_contents||'';
    }
    function render(){
        const g=document.getElementById('grid');
        if(!items.length){ g.innerHTML='<div class="empty"><div class="big">Nobody here yet</div>Add someone with + New, give them a photo, and Blue can start recognizing them.</div>'; return; }
        g.innerHTML='';
        items.forEach(it=>{
            const card=document.createElement('div'); card.className='card';
            const photo = it.has_image ? '<img src="'+imgUrl(it)+'" alt="">' : PERSON_SVG;
            card.innerHTML='<div class="photo">'+photo+'</div><div class="card-body"><div class="card-name">'+esc(it.name)+'</div><div class="card-sub">'+esc(subLine(it))+'</div></div>';
            card.addEventListener('click',()=>openModal(it));
            g.appendChild(card);
        });
    }

    const overlay=document.getElementById('overlay');
    function buildFields(it){
        const box=document.getElementById('fields'); box.innerHTML='';
        SCHEMA[curType].forEach(([key,label])=>{
            const wrap=document.createElement('div'); wrap.className='field';
            const big = (key==='description'||key==='notes');
            wrap.innerHTML='<label>'+label+'</label>'+(big?'<textarea rows="2" data-k="'+key+'"></textarea>':'<input type="text" data-k="'+key+'">');
            box.appendChild(wrap);
            box.querySelector('[data-k="'+key+'"]').value = it ? (it[key]||'') : '';
        });
    }
    function setThumb(it){
        const t=document.getElementById('thumb');
        t.innerHTML = (it&&it.has_image) ? '<img src="'+imgUrl(it)+'">' : PERSON_SVG;
    }
    function openModal(it){
        document.getElementById('modalMsg').textContent='';
        document.getElementById('photoMsg').textContent='';
        document.getElementById('modalTitle').textContent = it ? ('Edit '+curType) : ('New '+curType);
        document.getElementById('fId').value = it?it.id:'';
        document.getElementById('fName').value = it?it.name:'';
        buildFields(it); setThumb(it);
        document.getElementById('fDelete').classList.toggle('hidden', !it);
        document.getElementById('captureBtn').classList.toggle('hidden', !it); // need an id to attach a photo
        document.getElementById('uploadBtn').classList.toggle('hidden', !it);
        overlay.classList.add('open');
        document.getElementById('fName').focus();
    }
    function closeModal(){ overlay.classList.remove('open'); }

    document.querySelectorAll('.tab').forEach(t=>t.addEventListener('click',()=>{
        document.querySelectorAll('.tab').forEach(x=>x.classList.remove('active'));
        t.classList.add('active'); curType=t.dataset.type; load();
    }));
    document.getElementById('add').addEventListener('click',()=>openModal(null));
    document.getElementById('fCancel').addEventListener('click',closeModal);
    overlay.addEventListener('click',e=>{ if(e.target===overlay) closeModal(); });

    function collect(){
        const payload={type:curType, name:document.getElementById('fName').value.trim()};
        document.querySelectorAll('#fields [data-k]').forEach(el=>{ payload[el.dataset.k]=el.value.trim(); });
        return payload;
    }
    document.getElementById('fSave').addEventListener('click', async ()=>{
        const id=document.getElementById('fId').value;
        const payload=collect();
        if(!payload.name){ document.getElementById('modalMsg').textContent='Please enter a name.'; return; }
        const url=id?'/visual/entity/update':'/visual/entity';
        if(id) payload.id=parseInt(id,10);
        try {
            const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
            const data=await r.json();
            if(data&&data.success===false){ document.getElementById('modalMsg').textContent=data.message||'Could not save.'; return; }
            if(!id){ // reopen the newly created one so a photo can be attached
                const newId = data.id;
                await load();
                const fresh = items.find(x=>x.id===newId);
                if(fresh){ openModal(fresh); return; }
            }
            closeModal(); load();
        } catch(e){ document.getElementById('modalMsg').textContent='Network error.'; }
    });
    document.getElementById('fDelete').addEventListener('click', async ()=>{
        const id=document.getElementById('fId').value; if(!id) return;
        if(!confirm('Delete this from Blue\'s memory?')) return;
        await fetch('/visual/entity/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({type:curType,id:parseInt(id,10)})});
        closeModal(); load();
    });

    document.getElementById('uploadBtn').addEventListener('click',()=>document.getElementById('photoInput').click());
    document.getElementById('photoInput').addEventListener('change', async ()=>{
        const id=document.getElementById('fId').value; if(!id || !photoInput.files.length) return;
        const fd=new FormData(); fd.append('type',curType); fd.append('id',id); fd.append('file',photoInput.files[0]);
        photoInput.value='';
        document.getElementById('photoMsg').textContent='Uploading...';
        try {
            const r=await fetch('/visual/image',{method:'POST',body:fd}); const data=await r.json();
            if(data&&data.success){ const m=document.getElementById('photoMsg');
                if(data.warning){ m.className='msg err'; m.textContent=data.warning; }
                else { m.className='msg ok'; m.textContent=data.face_found?'Photo saved — face detected, ready to recognize.':'Photo saved.'; }
                const it=items.find(x=>x.id===parseInt(id,10)); if(it){ it.has_image=true; it._t=Date.now(); setThumb(it);} load();
            } else { document.getElementById('photoMsg').className='msg err'; document.getElementById('photoMsg').textContent=(data&&data.message)||'Upload failed.'; }
        } catch(e){ document.getElementById('photoMsg').className='msg err'; document.getElementById('photoMsg').textContent='Upload failed.'; }
    });
    document.getElementById('captureBtn').addEventListener('click', async ()=>{
        const id=document.getElementById('fId').value; if(!id) return;
        document.getElementById('photoMsg').className='msg'; document.getElementById('photoMsg').textContent='Capturing from camera...';
        try {
            const r=await fetch('/visual/capture',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({type:curType,id:parseInt(id,10)})});
            const data=await r.json();
            if(data&&data.success){ const m=document.getElementById('photoMsg');
                if(data.warning){ m.className='msg err'; m.textContent=data.warning; }
                else { m.className='msg ok'; m.textContent=data.face_found?'Captured — face detected, ready to recognize.':'Captured.'; }
                const it=items.find(x=>x.id===parseInt(id,10)); if(it){ it.has_image=true; it._t=Date.now(); setThumb(it);} load();
            } else { document.getElementById('photoMsg').className='msg err'; document.getElementById('photoMsg').textContent=(data&&data.message)||'Camera unavailable.'; }
        } catch(e){ document.getElementById('photoMsg').className='msg err'; document.getElementById('photoMsg').textContent='Camera error.'; }
    });

    load();
    
