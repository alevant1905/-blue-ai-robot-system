// The script of the page in blue/server/pages/continuity.py (CONTINUITY_HTML),
// served at /assets/js/continuity.js. Values from the server arrive in window.BLUE_PAGE, set
// by the page just before it loads this file.
(function () {
    'use strict';
    var state = null;
    var oldestSeq = null;
    var editingId = null;
    var timeline = document.getElementById('timeline');

    function text(tag, value, cls) {
        var el = document.createElement(tag);
        if (cls) el.className = cls;
        el.textContent = value == null ? '' : String(value);
        return el;
    }

    function fmtTime(value) {
        var d = new Date(value || '');
        if (isNaN(d.getTime())) return String(value || '?');
        return d.toLocaleString([], {year:'numeric', month:'short', day:'numeric', hour:'2-digit', minute:'2-digit'});
    }

    function renderWorkspace(data) {
        var box = document.getElementById('workspace');
        box.textContent = '';
        String(data.workspace || '').split('\n').forEach(function (line) {
            line = line.trim();
            if (!line) return;
            var match = /^([A-Z][A-Z -]+):\s*(.*)$/.exec(line);
            var row = document.createElement('div'); row.className = 'ws-row';
            row.appendChild(text('div', match ? match[1] : 'State', 'ws-key'));
            row.appendChild(text('div', match ? match[2] : line, 'ws-value'));
            box.appendChild(row);
        });
        document.getElementById('workspaceStamp').textContent =
            fmtTime(data.updated) + ' | ' + Number(data.passes || 0) + ' passes';
    }

    function renderDrives(drives) {
        var box = document.getElementById('drives'); box.textContent = '';
        (drives || []).forEach(function (drive) {
            var item = document.createElement('div'); item.className = 'drive';
            var top = document.createElement('div'); top.className = 'drive-top';
            top.appendChild(text('span', drive.name, 'drive-name'));
            top.appendChild(text('span', Number(drive.value || 0).toFixed(2), 'drive-value'));
            var track = document.createElement('div'); track.className = 'drive-track';
            var fill = document.createElement('div'); fill.className = 'drive-fill';
            fill.style.width = Math.max(0, Math.min(100, Number(drive.value || 0) * 100)) + '%';
            track.appendChild(fill); item.appendChild(top); item.appendChild(track);
            item.appendChild(text('div', drive.label, 'drive-label')); box.appendChild(item);
        });
    }

    function iconButton(label, path, cls) {
        var button = document.createElement('button');
        button.type = 'button'; button.className = 'icon' + (cls ? ' ' + cls : '');
        button.setAttribute('aria-label', label); button.title = label;
        button.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true">' + path + '</svg>';
        return button;
    }

    function episodeNode(item) {
        var row = document.createElement('article'); row.className = 'episode';
        row.dataset.id = item.id;
        row.appendChild(text('span', item.kind || 'episode', 'kind ' + (item.kind || '')));
        var main = document.createElement('div'); main.className = 'episode-main';
        main.appendChild(text('div', item.summary || '(empty)', 'episode-summary'));
        var meta = document.createElement('div'); meta.className = 'episode-meta';
        meta.appendChild(text('span', fmtTime(item.occurred_at)));
        meta.appendChild(text('span', item.source || 'unknown'));
        meta.appendChild(text('span', 'salience ' + Number(item.salience || 0).toFixed(2)));
        main.appendChild(meta);
        if (item.details && Object.keys(item.details).length) {
            var details = document.createElement('details');
            details.appendChild(text('summary', 'Structured record'));
            details.appendChild(text('pre', JSON.stringify(item.details, null, 2)));
            main.appendChild(details);
        }
        row.appendChild(main);
        var actions = document.createElement('div'); actions.className = 'episode-actions';
        var edit = iconButton('Correct episode', '<path d="M4 20h4l11-11-4-4L4 16v4zM13.5 6.5l4 4"/>');
        edit.addEventListener('click', function () { openEdit(item); });
        var remove = iconButton('Delete episode', '<path d="M4 7h16M9 7V4h6v3M7 7l1 13h8l1-13M10 11v5M14 11v5"/>', 'danger');
        remove.addEventListener('click', function () { deleteEpisode(item); });
        actions.appendChild(edit); actions.appendChild(remove); row.appendChild(actions);
        return row;
    }

    function renderEpisodes(items, append) {
        if (!append) timeline.textContent = '';
        (items || []).forEach(function (item) { timeline.appendChild(episodeNode(item)); });
        if (!timeline.children.length) timeline.appendChild(text('div', 'No episodes yet.', 'empty'));
        if (items && items.length) oldestSeq = items[items.length - 1].seq;
        document.getElementById('olderBtn').style.display = (items && items.length >= 24) ? '' : 'none';
    }

    var BASE = '/continuity/' + window.BLUE_PAGE.robot;

    function render(data) {
        state = data;
        renderWorkspace(data); renderDrives(data.drives); renderEpisodes(data.episodes, false);
        var stats = data.stats || {};
        document.getElementById('episodeCount').textContent = Number(stats.episodes || 0) + ' total';
        document.getElementById('status').className = 'meta';
        document.getElementById('status').textContent =
            Number(stats.pending_reflections || 0) + ' queued | ' +
            Number(data.ruminations_left || 0) + ' idle passes remaining';
    }

    async function loadState() {
        try {
            var response = await fetch(BASE + '/state', {cache:'no-store'});
            var data = await response.json();
            if (!response.ok || !data.ok) throw new Error(data.error || 'State request failed');
            render(data);
        } catch (error) {
            var status = document.getElementById('status');
            status.className = 'meta status-error'; status.textContent = error.message;
        }
    }

    async function loadOlder() {
        if (oldestSeq == null) return;
        var response = await fetch(BASE + '/episodes?limit=24&before=' + encodeURIComponent(oldestSeq));
        var data = await response.json();
        if (response.ok && data.ok) renderEpisodes(data.episodes || [], true);
    }

    function openEdit(item) {
        editingId = item.id;
        document.getElementById('replacement').value = item.summary || '';
        document.getElementById('reason').value = '';
        document.getElementById('editModal').classList.add('open');
        document.getElementById('replacement').focus();
    }

    function closeEdit() {
        editingId = null; document.getElementById('editModal').classList.remove('open');
    }

    async function submitEdit(event) {
        event.preventDefault(); if (!editingId) return;
        var replacement = document.getElementById('replacement').value.trim();
        var reason = document.getElementById('reason').value.trim();
        if (!replacement) return;
        var response = await fetch(BASE + '/episodes/' + encodeURIComponent(editingId) + '/correct', {
            method:'POST', headers:{'Content-Type':'application/json'},
            body:JSON.stringify({replacement:replacement, reason:reason})
        });
        var data = await response.json();
        if (!response.ok || !data.ok) { alert(data.error || 'Correction failed'); return; }
        closeEdit(); await loadState();
    }

    async function deleteEpisode(item) {
        if (!confirm('Delete this episode from ' + window.BLUE_PAGE.robotName + ' continuity?')) return;
        var response = await fetch(BASE + '/episodes/' + encodeURIComponent(item.id), {
            method:'DELETE', headers:{'Content-Type':'application/json'}, body:'{}'
        });
        var data = await response.json();
        if (!response.ok || !data.ok) { alert(data.error || 'Delete failed'); return; }
        await loadState();
    }

    async function resetStore(archive) {
        var prompt = archive
            ? 'Archive the current continuity database and start a new one?'
            : 'Permanently wipe the continuity database and start a new one?';
        if (!confirm(prompt)) return;
        var response = await fetch(BASE + '/reset', {
            method:'POST', headers:{'Content-Type':'application/json'},
            body:JSON.stringify({archive:archive})
        });
        var data = await response.json();
        if (!response.ok || !data.ok) { alert(data.error || 'Reset failed'); return; }
        await loadState();
    }

    document.getElementById('olderBtn').addEventListener('click', loadOlder);
    document.getElementById('editForm').addEventListener('submit', submitEdit);
    document.getElementById('editClose').addEventListener('click', closeEdit);
    document.getElementById('editCancel').addEventListener('click', closeEdit);
    document.getElementById('editModal').addEventListener('click', function (event) {
        if (event.target === this) closeEdit();
    });
    document.addEventListener('keydown', function (event) { if (event.key === 'Escape') closeEdit(); });
    document.getElementById('archiveReset').addEventListener('click', function () { resetStore(true); });
    document.getElementById('wipeReset').addEventListener('click', function () { resetStore(false); });
    loadState(); setInterval(loadState, 10000);
}());
