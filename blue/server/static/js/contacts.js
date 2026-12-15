// The script of the page in blue/server/pages/contacts.py (CONTACTS_HTML),
// served at /assets/js/contacts.js.
    let contacts = [];
    function esc(s){ const d=document.createElement('div'); d.textContent=s==null?'':String(s); return d.innerHTML; }
    function initials(name){
        const parts=(name||'').trim().split(/\s+/);
        return ((parts[0]||'')[0]||'') + ((parts[1]||'')[0]||'');
    }

    async function load(){
        const q = document.getElementById('search').value.trim();
        try {
            const r = await fetch('/contacts/list?q='+encodeURIComponent(q), {headers:{'Accept':'application/json'}});
            const data = await r.json();
            contacts = (data && data.contacts) ? data.contacts : [];
        } catch(e){ contacts = []; }
        render();
    }

    function render(){
        const box = document.getElementById('list');
        if(!contacts.length){
            box.innerHTML = '<div class="empty"><div class="big">No contacts yet</div>Add someone with the button above, or just tell Blue in chat.</div>';
            return;
        }
        box.innerHTML = '';
        contacts.forEach(c=>{
            const row = document.createElement('div');
            row.className = 'contact';
            let sub = esc(c.email||'');
            if(c.phone) sub += (sub?'  &middot;  ':'')+esc(c.phone);
            row.innerHTML = '<div class="avatar">'+esc(initials(c.name).toUpperCase())+'</div>'
                + '<div class="c-main"><div class="c-name">'+esc(c.name)+'</div>'
                + (sub?'<div class="c-sub">'+sub+'</div>':'')+'</div>'
                + (c.relationship?'<span class="c-rel">'+esc(c.relationship)+'</span>':'');
            row.addEventListener('click', ()=>openModal(c));
            box.appendChild(row);
        });
    }

    const overlay = document.getElementById('overlay');
    function openModal(c){
        document.getElementById('modalMsg').textContent='';
        if(c){
            document.getElementById('modalTitle').textContent='Edit contact';
            document.getElementById('fId').value=c.id;
            document.getElementById('fName').value=c.name||'';
            document.getElementById('fEmail').value=c.email||'';
            document.getElementById('fPhone').value=c.phone||'';
            document.getElementById('fRel').value=c.relationship||'';
            document.getElementById('fNotes').value=c.notes||'';
            document.getElementById('fDelete').classList.remove('hidden');
        } else {
            document.getElementById('modalTitle').textContent='New contact';
            ['fId','fName','fEmail','fPhone','fRel','fNotes'].forEach(id=>document.getElementById(id).value='');
            document.getElementById('fDelete').classList.add('hidden');
        }
        overlay.classList.add('open');
        document.getElementById('fName').focus();
    }
    function closeModal(){ overlay.classList.remove('open'); }

    document.getElementById('add').addEventListener('click', ()=>openModal(null));
    document.getElementById('fCancel').addEventListener('click', closeModal);
    overlay.addEventListener('click', e=>{ if(e.target===overlay) closeModal(); });
    let t; document.getElementById('search').addEventListener('input', ()=>{ clearTimeout(t); t=setTimeout(load,200); });

    document.getElementById('fSave').addEventListener('click', async ()=>{
        const id=document.getElementById('fId').value;
        const payload={
            name:document.getElementById('fName').value.trim(),
            email:document.getElementById('fEmail').value.trim(),
            phone:document.getElementById('fPhone').value.trim(),
            relationship:document.getElementById('fRel').value.trim(),
            notes:document.getElementById('fNotes').value.trim()
        };
        if(!payload.name){ document.getElementById('modalMsg').textContent='Please enter a name.'; return; }
        const url = id ? '/contacts/update' : '/contacts';
        if(id) payload.id=parseInt(id,10);
        try {
            const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
            const data=await r.json();
            if(data && data.success===false){ document.getElementById('modalMsg').textContent=data.message||'Could not save.'; return; }
            closeModal(); load();
        } catch(e){ document.getElementById('modalMsg').textContent='Network error.'; }
    });

    document.getElementById('fDelete').addEventListener('click', async ()=>{
        const id=document.getElementById('fId').value;
        if(!id) return;
        if(!confirm('Delete this contact?')) return;
        try {
            await fetch('/contacts/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:parseInt(id,10)})});
            closeModal(); load();
        } catch(e){ document.getElementById('modalMsg').textContent='Network error.'; }
    });

    load();
    
