// The script of the page in blue/server/pages/head.py (HEADS_HTML),
// served at /assets/js/heads.js. Values from the server arrive in window.BLUE_PAGE, set
// by the page just before it loads this file.
const ROBOT_ROLES = window.BLUE_PAGE.robots;
const ROBOT_ROLE_NAMES = Object.fromEntries(ROBOT_ROLES.map(info => [info.id, info.name]));
function roleName(role){ return ROBOT_ROLE_NAMES[role] || role; }
function show(t, good){ const m=document.getElementById('msg'); m.textContent=t; m.className='show '+(good?'good':'bad'); }
async function load(){
  let d;
  try { d = await (await fetch('/heads/detect')).json(); }
  catch(e){ return show('Could not read boards: '+e, false); }
  const rows = document.getElementById('rows'); rows.innerHTML='';
  const boards = d.boards||[];
  if(!boards.length){ rows.innerHTML='<tr><td colspan="5" class="no">No serial boards found. Plug one in and Refresh.</td></tr>'; return; }
  boards.forEach(b=>{
    const tr=document.createElement('tr');
    const assigned = b.held_by
       ? '<span class="pill '+b.held_by+'">'+roleName(b.held_by)+' (live)</span>'
       : (b.assigned_to ? '<span class="pill '+b.assigned_to+'">'+roleName(b.assigned_to)+'</span>' : '<span class="no">&mdash;</span>');
    const okmark = b.ohbot_compatible ? '<span class="ok">&#10003;</span>' : '<span class="no">&#10007;</span>';
    tr.innerHTML =
      '<td><code>'+b.device+'</code><br><span class="no">'+(b.description||'')+'</span></td>'+
      '<td>'+(b.serial_number?('<code>'+b.serial_number+'</code>'):'<span class="no">none</span>')+'</td>'+
      '<td>'+okmark+'</td>'+
      '<td>'+assigned+'</td>'+
      '<td class="acts"></td>';
    const acts = tr.querySelector('.acts');
    ROBOT_ROLES.forEach(info=>{
      const role=info.id;
      const btn=document.createElement('button');
      btn.textContent='\u2192 '+info.name+' ('+info.driver+')';
      btn.disabled = !b.serial_number;
      btn.addEventListener('click', ()=>assign(b.serial_number, role));
      acts.appendChild(btn);
    });
    rows.appendChild(tr);
  });
}
async function assign(serial, role){
  if(!serial){ return show("That board has no USB serial number, so it can't be pinned.", false); }
  show('Assigning to '+roleName(role)+'\u2026', true);
  try{
    const d = await (await fetch('/heads/assign',{method:'POST',headers:{'Content-Type':'application/json'},
                     body:JSON.stringify({role:role, serial_number:serial})})).json();
    if(d.ok){ show(roleName(role)+' assigned '+(d.available?'and connected \u2713':'(board not responding \u2014 is the Ohbot app closed?)')+'.', !!d.available); }
    else { show('Failed: '+(d.error||'unknown'), false); }
  }catch(e){ show('Request failed: '+e, false); }
  load();
}
document.getElementById('refresh').addEventListener('click', load);
load();
