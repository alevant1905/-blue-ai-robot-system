// The script of the page in blue/server/pages/documents.py (DOCUMENT_MANAGER_HTML),
// served at /assets/js/documents.js.
        const fileInput = document.getElementById('fileInput');
        const fileNameEl = document.getElementById('fileName');
        const dropZone = document.getElementById('dropZone');
        const uploadForm = document.getElementById('uploadForm');
        const ALLOWED = ['pdf', 'doc', 'docx', 'txt', 'md'];

        fileInput.addEventListener('change', function(e) {
            fileNameEl.style.color = '#666';
            fileNameEl.textContent = e.target.files[0] ? e.target.files[0].name : 'No file chosen';
        });

        uploadForm.addEventListener('submit', function() {
            const btn = document.getElementById('uploadBtn');
            btn.disabled = true;
            btn.textContent = 'Uploading...';
        });

        // Drag-and-drop: drop a file straight from Explorer without ever
        // opening the native "Choose File" dialog.
        function assignDroppedFile(file) {
            const ext = file.name.includes('.') ? file.name.split('.').pop().toLowerCase() : '';
            if (ALLOWED.indexOf(ext) === -1) {
                fileNameEl.style.color = '#dc3545';
                fileNameEl.textContent = 'Unsupported file type: .' + ext;
                return;
            }
            const dt = new DataTransfer();
            dt.items.add(file);
            fileInput.files = dt.files;
            fileNameEl.style.color = '#28a745';
            fileNameEl.textContent = file.name + ' — ready, click "Upload & Index"';
        }

        function highlight(e) {
            e.preventDefault();
            e.stopPropagation();
            dropZone.classList.add('dragover');
        }
        dropZone.addEventListener('dragenter', highlight);
        dropZone.addEventListener('dragover', highlight);
        dropZone.addEventListener('dragleave', function(e) {
            e.preventDefault();
            e.stopPropagation();
            if (!dropZone.contains(e.relatedTarget)) {
                dropZone.classList.remove('dragover');
            }
        });
        dropZone.addEventListener('drop', function(e) {
            e.preventDefault();
            e.stopPropagation();
            dropZone.classList.remove('dragover');
            const files = e.dataTransfer && e.dataTransfer.files;
            if (files && files.length) {
                assignDroppedFile(files[0]);
            }
        });

        // A file dropped outside the box would otherwise make the browser
        // navigate away from this page — swallow those stray drops.
        window.addEventListener('dragover', function(e) { e.preventDefault(); });
        window.addEventListener('drop', function(e) { e.preventDefault(); });
    
