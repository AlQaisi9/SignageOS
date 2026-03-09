// app/static/js/library.js

// --- 1. STATE MANAGEMENT ---
let selectedIds = new Set();
const csrfToken = document.querySelector('meta[name="csrf-token"]')?.getAttribute('content') || '';

document.addEventListener('DOMContentLoaded', () => {
    const savedView = localStorage.getItem('libraryView') || 'grid';
    switchView(savedView);
});

// --- 2. VIEW & SELECTION ---
function switchView(view) {
    localStorage.setItem('libraryView', view);
    const grid = document.getElementById('gridView'), list = document.getElementById('listView');
    const btnG = document.getElementById('btnGrid'), btnL = document.getElementById('btnList');

    if (view === 'grid') {
        grid.classList.remove('d-none'); list.classList.add('d-none');
        btnG.classList.replace('btn-light', 'btn-secondary'); btnL.classList.replace('btn-secondary', 'btn-light');
    } else {
        list.classList.remove('d-none'); grid.classList.add('d-none');
        btnL.classList.replace('btn-light', 'btn-secondary'); btnG.classList.replace('btn-secondary', 'btn-light');
    }
}

function toggleSelect(id) {
    selectedIds.has(id) ? selectedIds.delete(id) : selectedIds.add(id);
    updateUI();
}

function updateUI() {
    document.querySelectorAll('.visual-checkbox').forEach(cb => {
        const id = parseInt(cb.id.split('-').pop());
        const checked = selectedIds.has(id);
        cb.checked = checked;
        const card = document.getElementById(`card-${id}`);
        if (card) {
            checked ? card.classList.add('border-primary', 'bg-light') : card.classList.remove('border-primary', 'bg-light');
            card.style.borderWidth = checked ? "2px" : "0px";
        }
        const row = document.getElementById(`row-${id}`);
        if (row) checked ? row.classList.add('table-primary') : row.classList.remove('table-primary');
    });
    
    const actions = document.getElementById('bulkActions');
    document.getElementById('selectedCount').innerText = selectedIds.size;
    selectedIds.size > 0 ? (actions.classList.remove('d-none'), actions.classList.add('d-flex')) : (actions.classList.add('d-none'), actions.classList.remove('d-flex'));
}

// --- 3. UPLOAD LOGIC (With Conflict Detection) ---
async function handleRealUpload(event) {
    event.preventDefault();
    const form = event.target;
    const fileInput = document.getElementById('modalFileInput');
    const folderId = window.currentFolderId || '';
    const btn = document.getElementById('btnUpload');
    
    const progressContainer = document.getElementById('uploadProgressContainer');
    const progressBar = document.getElementById('uploadProgressBar');
    const percentText = document.getElementById('uploadPercent');
    const statusText = document.getElementById('uploadStatusText');

    if (fileInput.files.length === 0) return alert("Please select a file first.");

    // STEP 1: Fetch fresh list from server
    btn.disabled = true;
    const originalBtnText = btn.innerHTML;
    btn.innerHTML = '<span class="spinner-border spinner-border-sm me-2"></span>Checking files...';

    let currentMediaList = [];
    try {
        const fetchUrl = folderId ? `/api/folder/${folderId}/files` : '/api/folder/root/files';
        const res = await fetch(fetchUrl);
        currentMediaList = await res.json();
    } catch (e) { 
        currentMediaList = window.existingMediaObjects || []; 
    }

    // STEP 2: Process Files
    const finalFormData = new FormData();
    finalFormData.append('folder_id', folderId);
    if (csrfToken) {
        finalFormData.append('_csrf_token', csrfToken);
    }
    const filesToUpload = Array.from(fileInput.files);
    let hasFiles = false;

    // Iterate files sequentially
    for (const file of filesToUpload) {
        const sanitizedName = secureFilename(file.name);
        
        // Find conflict in the FRESH list
        let conflict = currentMediaList.find(m => m.name.toLowerCase() === sanitizedName.toLowerCase());

        if (conflict) {
            bootstrap.Modal.getInstance(document.getElementById('uploadModal')).hide();
            const decision = await showConflictModal(file.name);
            bootstrap.Modal.getOrCreateInstance(document.getElementById('uploadModal')).show();

            if (decision === 'replace') {
                await deleteMediaById(conflict.id);
                finalFormData.append('file', file, sanitizedName);
                hasFiles = true;
                // Important: If we replace, we don't need to add to currentMediaList 
                // because the name is now "held" by the new file.
            } 
            else if (decision === 'keep') {
                const newName = generateUniqueNameForTarget(sanitizedName, currentMediaList);
                finalFormData.append('file', file, newName);
                hasFiles = true;
                
                // --- CRUCIAL: UPDATE THE LIVE LIST ---
                // This prevents the next file in the batch from using the same "_1" name
                currentMediaList.push({ name: newName });
            }
        } else {
            finalFormData.append('file', file, sanitizedName);
            hasFiles = true;
            // Add to list so the next file in the batch knows this name is now taken
            currentMediaList.push({ name: sanitizedName });
        }
    }

    if (!hasFiles) {
        btn.disabled = false;
        btn.innerHTML = originalBtnText;
        return;
    }

    // STEP 3: Actual XHR Upload
    progressContainer.classList.remove('d-none');
    btn.innerHTML = '<span class="spinner-border spinner-border-sm me-2"></span>Uploading...';

    const xhr = new XMLHttpRequest();
    xhr.upload.addEventListener("progress", e => {
        if (e.lengthComputable) {
            const percent = Math.round((e.loaded / e.total) * 100);
            progressBar.style.width = percent + "%";
            percentText.innerText = percent + "%";
            if (percent === 100) statusText.innerText = "Processing & Optimizing...";
        }
    });

    xhr.addEventListener("load", () => {
        if (xhr.status >= 200 && xhr.status < 400) {
            // Success: The page reloads and Flask shows the "Success" flashes
            window.location.reload();
        } else {
            // Failure: Server-side error or timeout
            btn.disabled = false;
            btn.innerHTML = originalBtnText;
            progressContainer.classList.add('d-none');
            
            let errorMsg = "Upload failed. ";
            if (xhr.status === 413) errorMsg += "File size too large.";
            else if (xhr.status === 500) errorMsg += "Server error.";
            else errorMsg += "Check your connection.";
            
            alert(errorMsg);
        }
    });
    
    xhr.open("POST", form.action);
    if (csrfToken) {
        xhr.setRequestHeader('X-CSRFToken', csrfToken);
    }
    xhr.send(finalFormData);
}

// --- 4. MOVE LOGIC (With Conflict Detection) ---
async function handleMoveSubmit(event) {
    event.preventDefault();
    const form = document.getElementById('moveForm');
    const targetFolderId = form.querySelector('select[name="target_folder_id"]').value;
    const submitBtn = document.getElementById('btnMoveSubmit');
    submitBtn.disabled = true;

    try {
        const fetchUrl = targetFolderId ? `/api/folder/${targetFolderId}/files` : '/api/folder/root/files';
        const res = await fetch(fetchUrl);
        const targetFiles = await res.json();
        const idsToMove = new Set(selectedIds);

        for (const id of selectedIds) {
            const sourceItem = (window.existingMediaObjects || []).find(m => m.id === id);
            if (!sourceItem) continue;

            const conflict = targetFiles.find(t => t.name.toLowerCase() === sourceItem.name.toLowerCase() && t.id !== sourceItem.id);
            if (conflict) {
                bootstrap.Modal.getInstance(document.getElementById('moveModal')).hide();
                const decision = await showConflictModal(sourceItem.name);
                
                if (decision === 'replace') {
                    await deleteMediaById(conflict.id);
                } else if (decision === 'keep') {
                    const newName = generateUniqueNameForTarget(sourceItem.name, targetFiles);
                    await renameMediaById(sourceItem.id, newName);
                    targetFiles.push({name: newName});
                } else {
                    idsToMove.delete(id);
                }
            }
        }

        if (idsToMove.size > 0) {
            form.querySelectorAll('input[name="media_ids"]').forEach(e => e.remove());
            idsToMove.forEach(id => {
                const el = document.createElement('input'); el.type = 'hidden'; el.name = 'media_ids'; el.value = id;
                form.appendChild(el);
            });
            form.submit();
        } else { window.location.reload(); }
    } catch (e) { console.error(e); submitBtn.disabled = false; }
}

// --- 5. HELPERS & MODALS ---
function showConflictModal(filename) {
    return new Promise((resolve) => {
        document.getElementById('conflictFileName').innerText = filename;
        const modalEl = document.getElementById('conflictModal');
        const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
        
        const btnKeep = document.getElementById('btnKeepBoth'), btnReplace = document.getElementById('btnReplace'), btnSkip = document.getElementById('btnSkip');

        const cleanup = (choice) => {
            btnKeep.onclick = btnReplace.onclick = btnSkip.onclick = null;
            modal.hide();
            resolve(choice);
        };

        btnKeep.onclick = () => cleanup('keep');
        btnReplace.onclick = () => cleanup('replace');
        btnSkip.onclick = () => cleanup('skip');
        modal.show();
    });
}

function secureFilename(name) {
    // 1. Replace spaces with underscores
    let sanitized = name.replace(/\s+/g, '_');
    
    // 2. Allow Alphanumeric, Arabic characters, dots, dashes, and underscores
    // The range \u0600-\u06FF covers the main Arabic block
    return sanitized.replace(/[^\u0600-\u06FFa-zA-Z0-9._-]/g, '');
}

function generateUniqueNameForTarget(originalName, targetList) {
    const parts = originalName.split('.');
    const ext = parts.length > 1 ? '.' + parts.pop() : '';
    const base = parts.join('.');
    
    let counter = 1;
    let newName = `${base}_${counter}${ext}`;

    // Loop until we find a name that is NOT in the targetList
    while (targetList.some(m => m.name.toLowerCase() === newName.toLowerCase())) {
        counter++;
        newName = `${base}_${counter}${ext}`;
    }
    return newName;
}

function deleteMediaById(id) {
    return fetch(`/media/delete/${id}`, { method: 'POST', headers: { 'X-Requested-With': 'XMLHttpRequest' } });
}

function renameMediaById(id, newName) {
    const formData = new FormData(); formData.append('name', newName);
    return fetch(`/media/rename/${id}`, { method: 'POST', body: formData });
}

function handleRenameSubmit(event) {
    const input = document.getElementById('renameInput');
    const newName = secureFilename(input.value.trim());
    input.value = newName;

    const currentId = parseInt(document.getElementById('renameForm').action.split('/').pop());
    const conflict = (window.existingMediaObjects || []).find(m => m.name.toLowerCase() === newName.toLowerCase() && m.id !== currentId);

    if (conflict) {
        event.preventDefault();
        alert(`The name "${newName}" already exists in this folder.`);
        input.classList.add('is-invalid');
    }
}

// --- 6. UI HANDLERS ---
function openRenameModal(event, id, currentName, type, currentUrl) {
    event.stopPropagation(); // Prevent card selection
    
    const modalEl = document.getElementById('renameModal');
    const form = document.getElementById('renameForm');
    const input = document.getElementById('renameInput');
    const urlGroup = document.getElementById('urlEditGroup');
    const urlInput = document.getElementById('urlInput');
    const modalTitle = document.getElementById('renameModalTitle');
    const nameLabel = document.getElementById('renameNameLabel');
    const urlLabel = document.getElementById('renameUrlLabel');

    // Set Form Action
    form.action = `/media/rename/${id}`;
    input.value = currentName;
    input.classList.remove('is-invalid');
    
    // UI logic for URLs (Web/YouTube)
    if (type === 'web' || type === 'youtube' || type === 'qr') {
        urlGroup.classList.remove('d-none');
        if (type === 'youtube') {
            modalTitle.innerText = 'Edit YouTube Video';
            nameLabel.innerText = 'Video Name';
            urlLabel.innerText = 'YouTube URL';
            urlInput.placeholder = 'https://www.youtube.com/watch?v=...';
            const isRawVideoId = currentUrl && !currentUrl.includes('http');
            urlInput.value = isRawVideoId ? `https://www.youtube.com/watch?v=${currentUrl}` : currentUrl;
        } else if (type === 'web') {
            modalTitle.innerText = 'Edit Website Link';
            nameLabel.innerText = 'Display Name';
            urlLabel.innerText = 'Website URL';
            urlInput.placeholder = 'https://...';
            urlInput.value = currentUrl;
        } else {
            modalTitle.innerText = 'Edit QR Item';
            nameLabel.innerText = 'Display Name';
            urlLabel.innerText = 'QR Content';
            urlInput.placeholder = 'QR Content (URL or Text)';
            urlInput.value = currentUrl;
        }
    } else {
        modalTitle.innerText = 'Rename Item';
        nameLabel.innerText = 'Display Name';
        urlGroup.classList.add('d-none');
        urlInput.value = '';
    }
    
    // Auto-focus the name field
    modalEl.addEventListener('shown.bs.modal', () => {
        input.focus();
        input.select(); // Select text for easier overwriting
    }, { once: true });
    
    bootstrap.Modal.getOrCreateInstance(modalEl).show();
}

function openRenameFolderModal(id, currentName) {
    const modalEl = document.getElementById('renameFolderModal');
    document.getElementById('renameFolderForm').action = `/folders/rename/${id}`;
    document.getElementById('renameFolderInput').value = currentName;
    modalEl.addEventListener('shown.bs.modal', () => document.getElementById('renameFolderInput').focus(), { once: true });
    bootstrap.Modal.getOrCreateInstance(modalEl).show();
}

function submitBulkDelete() {
    if (!confirm("⚠️ Delete selected items? This cannot be undone.")) return;
    const form = document.getElementById('bulkDeleteForm');
    form.innerHTML = '';
    selectedIds.forEach(id => {
        const el = document.createElement('input'); el.type = 'hidden'; el.name = 'media_ids'; el.value = id;
        form.appendChild(el);
    });
    form.submit();
}

function openMoveModal() {
    bootstrap.Modal.getOrCreateInstance(document.getElementById('moveModal')).show();
}

function handleFileSelect(input) {
    const count = input.files.length;
    document.querySelector('.dz-message').classList.toggle('d-none', count > 0);
    document.querySelector('.dz-preview').classList.toggle('d-none', count === 0);
    document.getElementById('fileCount').innerText = count;
}

// --- 7. PREVIEW & DRAG-DROP ---
function openPreview(event, type, url, title) {
    event.stopPropagation();
    const container = document.getElementById('previewContent');
    document.getElementById('previewTitle').innerText = title;
    container.innerHTML = ''; 
    let el;
    if (type === 'image') { el = document.createElement('img'); el.src = url; el.style.maxWidth = '100%'; el.style.maxHeight = '80vh'; }
    else if (type === 'video') { el = document.createElement('video'); el.src = url; el.controls = true; el.autoplay = true; el.style.maxWidth = '100%'; el.style.maxHeight = '80vh'; }
    else if (type === 'youtube') { el = document.createElement('iframe'); el.src = `https://www.youtube.com/embed/${url}?autoplay=1&rel=0&modestbranding=1`; el.style.width = '100%'; el.style.height = '500px'; el.style.border = 'none'; el.allow = 'autoplay; encrypted-media'; }
    else if (type === 'qr') { el = document.createElement('img'); el.src = `https://api.qrserver.com/v1/create-qr-code/?size=1000x1000&data=${encodeURIComponent(url)}`; el.style.maxWidth = '100%'; el.style.maxHeight = '80vh'; el.style.background = 'white'; }
    else if (type === 'web') { el = document.createElement('iframe'); el.src = url; el.style.width = '100%'; el.style.height = '80vh'; el.style.border = 'none'; }
    if (el) container.appendChild(el);
    bootstrap.Modal.getOrCreateInstance(document.getElementById('previewModal')).show();
}

function stopPreviewMedia() {
    const container = document.getElementById('previewContent');
    if (!container) return;
    container.querySelectorAll('video, audio').forEach((media) => {
        try {
            media.pause();
            media.currentTime = 0;
            media.removeAttribute('src');
            media.load();
        } catch (e) {}
    });
    container.querySelectorAll('iframe').forEach((frame) => {
        try {
            frame.src = 'about:blank';
        } catch (e) {}
    });
    container.innerHTML = '';
}

const previewModalEl = document.getElementById('previewModal');
if (previewModalEl) {
    previewModalEl.addEventListener('hide.bs.modal', stopPreviewMedia);
    previewModalEl.addEventListener('hidden.bs.modal', stopPreviewMedia);
}

// Global Drag & Drop
const globalOverlay = document.getElementById('globalDropOverlay');
const modalInput = document.getElementById('modalFileInput');
let dragCounter = 0;

window.addEventListener('dragenter', (e) => { e.preventDefault(); dragCounter++; globalOverlay.classList.remove('d-none'); });
window.addEventListener('dragleave', (e) => { dragCounter--; if (dragCounter === 0) globalOverlay.classList.add('d-none'); });
window.addEventListener('dragover', (e) => e.preventDefault());
window.addEventListener('drop', (e) => {
    e.preventDefault(); dragCounter = 0; globalOverlay.classList.add('d-none');
    if (e.dataTransfer && e.dataTransfer.files.length > 0) {
        modalInput.files = e.dataTransfer.files;
        handleFileSelect(modalInput);
        bootstrap.Modal.getOrCreateInstance(document.getElementById('uploadModal')).show();
    }
});
