// app/static/js/library.js

// --- 1. STATE MANAGEMENT ---
let selectedIds = new Set();
const csrfToken = document.querySelector('meta[name="csrf-token"]')?.getAttribute('content') || '';
let libraryAudioPreviewState = null;
let stopLibraryAudioPreviewLoop = null;
let libraryAudioPreviewToken = 0;
let libraryPageInitialized = false;

function getLibraryRoot() {
    return document.getElementById('libraryRoot');
}

function getCurrentFolderId() {
    const root = getLibraryRoot();
    return (root && root.dataset && root.dataset.currentFolderId) ? root.dataset.currentFolderId : '';
}

function getExistingMediaObjects() {
    const nodes = document.querySelectorAll('[data-media-id][data-media-name]');
    const seen = new Set();
    const items = [];
    nodes.forEach((node) => {
        const id = Number(node.dataset.mediaId);
        const name = (node.dataset.mediaName || '').trim();
        if (!id || !name || seen.has(id)) return;
        seen.add(id);
        items.push({ id, name });
    });
    return items;
}

function runLibraryInitialRender() {
    window.initDashboardViewPreference({
        storageKey: 'libraryView',
        defaultView: 'grid',
        afterSwitch: () => {
            setTimeout(renderLibraryAudioWaveforms, 50);
            setTimeout(renderWebCardPreviews, 50);
        }
    });
    renderLibraryAudioWaveforms();
    renderWebCardPreviews();
    setTimeout(renderLibraryAudioWaveforms, 180);
    setTimeout(renderWebCardPreviews, 180);
}

function scheduleLibraryLoadRender() {
    setTimeout(renderLibraryAudioWaveforms, 120);
    setTimeout(renderWebCardPreviews, 120);
}

// --- 2. VIEW & SELECTION ---
function switchView(view) {
    return window.applyDashboardViewPreference(view, {
        storageKey: 'libraryView',
        defaultView: 'grid',
        afterSwitch: () => {
            setTimeout(renderLibraryAudioWaveforms, 50);
            setTimeout(renderWebCardPreviews, 50);
        }
    });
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
    const folderId = getCurrentFolderId();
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
        currentMediaList = getExistingMediaObjects();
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
        let payload = null;
        try {
            payload = JSON.parse(xhr.responseText);
        } catch (e) {
            payload = null;
        }

        if (xhr.status >= 200 && xhr.status < 400) {
            if (payload && payload.redirect) {
                window.location.assign(payload.redirect);
                return;
            }
            window.location.reload();
        } else {
            // Failure: Server-side error or timeout
            btn.disabled = false;
            btn.innerHTML = originalBtnText;
            progressContainer.classList.add('d-none');

            if (payload && payload.message) {
                alert(payload.message);
                return;
            }
            
            let errorMsg = "Upload failed. ";
            if (xhr.status === 413) errorMsg += "File size too large.";
            else if (xhr.status === 500) errorMsg += "Server error.";
            else errorMsg += "Check your connection.";
            
            alert(errorMsg);
        }
    });
    
    xhr.open("POST", form.action);
    xhr.setRequestHeader('X-Requested-With', 'XMLHttpRequest');
    xhr.setRequestHeader('Accept', 'application/json');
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
            const sourceItem = getExistingMediaObjects().find(m => m.id === id);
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
    const conflict = getExistingMediaObjects().find(m => m.name.toLowerCase() === newName.toLowerCase() && m.id !== currentId);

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
    if (csrfToken) {
        const token = document.createElement('input');
        token.type = 'hidden';
        token.name = '_csrf_token';
        token.value = csrfToken;
        form.appendChild(token);
    }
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
function makeLibraryPlaceholderWave(seed, count = 420) {
    let h = 2166136261;
    const text = String(seed || 'audio');
    for (let i = 0; i < text.length; i++) {
        h ^= text.charCodeAt(i);
        h = Math.imul(h, 16777619);
    }
    let state = h >>> 0;
    const next = () => {
        state = Math.imul(state ^ (state >>> 15), 2246822519) >>> 0;
        state = Math.imul(state ^ (state >>> 13), 3266489917) >>> 0;
        return ((state ^ (state >>> 16)) >>> 0) / 4294967295;
    };
    const arr = new Array(Math.max(64, count));
    for (let i = 0; i < arr.length; i++) {
        const shaped = Math.pow(next(), 0.65);
        arr[i] = 0.2 + (shaped * 0.8);
    }
    return arr;
}

function drawLibraryFallbackWave(canvas, samples, playheadRatio = null) {
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    const parentRect = canvas.parentElement ? canvas.parentElement.getBoundingClientRect() : null;
    const rectWidth = rect.width || canvas.clientWidth || 0;
    const rectHeight = rect.height || canvas.clientHeight || 0;
    const parentWidth = parentRect ? parentRect.width : 0;
    const parentHeight = parentRect ? parentRect.height : 0;
    const cssWidth = Math.max(1, Math.round(Math.max(rectWidth, parentWidth, 1)));
    const hintedHeight = Number(canvas.dataset.waveHeight) || Number(canvas.getAttribute('height')) || 88;
    const cssHeight = Math.max(1, Math.round(Math.max(rectHeight, parentHeight, hintedHeight)));
    const dpr = Math.max(1, Math.min(window.devicePixelRatio || 1, 2));
    const pixelWidth = Math.max(1, Math.round(cssWidth * dpr));
    const pixelHeight = Math.max(1, Math.round(cssHeight * dpr));

    if (rect.width < 2 && cssWidth > 1) {
        canvas.style.width = `${cssWidth}px`;
    }
    if (rect.height < 2 && cssHeight > 1) {
        canvas.style.height = `${cssHeight}px`;
    }

    if (canvas.width !== pixelWidth || canvas.height !== pixelHeight) {
        canvas.width = pixelWidth;
        canvas.height = pixelHeight;
    }

    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.globalAlpha = 1;
    ctx.globalCompositeOperation = 'source-over';
    ctx.clearRect(0, 0, cssWidth, cssHeight);
    ctx.fillStyle = '#0f172a';
    ctx.fillRect(0, 0, cssWidth, cssHeight);

    const source = Array.isArray(samples) && samples.length ? samples : makeLibraryPlaceholderWave('audio', 260);
    let peak = 0;
    for (let i = 0; i < source.length; i++) {
        const v = Math.abs(Number(source[i]) || 0);
        if (v > peak) peak = v;
    }
    if (peak < 0.000001) peak = 1;

    const mid = Math.floor(cssHeight / 2);
    ctx.strokeStyle = '#0d6efd';
    ctx.lineWidth = 1;
    for (let x = 0; x < cssWidth; x++) {
        const ratio = cssWidth > 1 ? (x / (cssWidth - 1)) : 0;
        const idx = Math.min(source.length - 1, Math.floor(ratio * (source.length - 1)));
        const normalized = Math.min(1, Math.abs(Number(source[idx]) || 0) / peak);
        const amp = Math.max(1, normalized * (cssHeight * 0.44));
        ctx.beginPath();
        ctx.moveTo(x + 0.5, mid - amp);
        ctx.lineTo(x + 0.5, mid + amp);
        ctx.stroke();
    }

    if (Number.isFinite(playheadRatio)) {
        const clamped = Math.max(0, Math.min(1, Number(playheadRatio)));
        const x = clamped * cssWidth;
        ctx.strokeStyle = '#38bdf8';
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(x + 0.5, 0);
        ctx.lineTo(x + 0.5, cssHeight);
        ctx.stroke();
    }
}

function withTimeout(promise, timeoutMs = 2200) {
    return Promise.race([
        promise,
        new Promise((_, reject) => {
            setTimeout(() => reject(new Error('waveform-timeout')), timeoutMs);
        })
    ]);
}

function formatLibraryClock(seconds) {
    if (window.AudioWaveShared && typeof window.AudioWaveShared.formatClock === 'function') {
        return window.AudioWaveShared.formatClock(seconds);
    }
    const safe = Math.max(0, Number(seconds) || 0);
    const mins = Math.floor(safe / 60);
    const secs = Math.floor(safe % 60);
    return `${mins}:${String(secs).padStart(2, '0')}`;
}

async function waitForAudioMetadataFallback(audio, timeoutMs = 3000) {
    if (!audio) return 0;
    if (Number.isFinite(audio.duration) && audio.duration > 0) return audio.duration;
    return new Promise((resolve) => {
        let done = false;
        const cleanup = () => {
            audio.removeEventListener('loadedmetadata', onMeta);
            audio.removeEventListener('durationchange', onMeta);
            audio.removeEventListener('error', onError);
        };
        const finish = (value) => {
            if (done) return;
            done = true;
            cleanup();
            resolve(Math.max(0, Number(value) || 0));
        };
        const onMeta = () => finish(audio.duration);
        const onError = () => finish(0);
        audio.addEventListener('loadedmetadata', onMeta, { once: true });
        audio.addEventListener('durationchange', onMeta, { once: true });
        audio.addEventListener('error', onError, { once: true });
        setTimeout(() => finish(audio.duration), timeoutMs);
    });
}

function renderLibraryAudioWaveforms() {
    const canvases = Array.from(document.querySelectorAll('canvas[data-wave-url]'));
    const drawCanvas = async (canvas, retries = 10) => {
        if (!canvas || !document.body.contains(canvas)) return;
        const rect = canvas.getBoundingClientRect();
        const parentRect = canvas.parentElement ? canvas.parentElement.getBoundingClientRect() : null;
        const measureWidth = Math.max(rect.width || 0, parentRect ? parentRect.width : 0);
        const measureHeight = Math.max(rect.height || 0, parentRect ? parentRect.height : 0);
        if ((measureWidth < 8 || measureHeight < 8) && retries > 0) {
            setTimeout(() => drawCanvas(canvas, retries - 1), 90);
            return;
        }
        const url = canvas.dataset.waveUrl || '';
        if (!url) return;
        const placeholder = makeLibraryPlaceholderWave(url, 420);
        drawLibraryFallbackWave(canvas, placeholder);

        if (!window.AudioWaveShared) return;

        let waveform = null;
        try {
            waveform = await withTimeout(window.AudioWaveShared.getWaveform(url, 1200), 2600);
        } catch (e) {
            return;
        }
        if (!canvas.isConnected) return;

        const hasRealWave = Array.isArray(waveform && waveform.samples) && waveform.samples.some((v) => (Number(v) || 0) > 0.00001);
        const safeSamples = hasRealWave ? waveform.samples : placeholder;
        const duration = Math.max(0.001, Number((waveform && waveform.duration) || 10));
        try {
            window.AudioWaveShared.draw(canvas, {
                samples: safeSamples,
                duration,
                startSec: 0,
                endSec: duration,
                showRange: false,
                theme: {
                    background: '#0f172a',
                    wave: '#0d6efd',
                    playhead: '#38bdf8'
                }
            });
        } catch (e) {
            drawLibraryFallbackWave(canvas, safeSamples);
        }
    };
    canvases.forEach((canvas) => drawCanvas(canvas));
}

function openPreview(event, type, url, title) {
    event.stopPropagation();
    if (type === 'audio') {
        openAudioLibraryPreviewModal(event, url, title);
        return;
    }
    const container = document.getElementById('previewContent');
    document.getElementById('previewTitle').innerText = title;
    container.innerHTML = '';
    let el;
    if (type === 'image') { el = document.createElement('img'); el.src = url; el.style.maxWidth = '100%'; el.style.maxHeight = '80vh'; }
    else if (type === 'video') { el = document.createElement('video'); el.src = url; el.controls = true; el.autoplay = true; el.style.maxWidth = '100%'; el.style.maxHeight = '80vh'; }
    else if (type === 'audio') { el = document.createElement('audio'); el.src = url; el.controls = true; el.autoplay = true; el.className = 'w-100'; }
    else if (type === 'youtube') { el = document.createElement('iframe'); el.src = `https://www.youtube.com/embed/${url}?autoplay=1&rel=0&modestbranding=1`; el.style.width = '100%'; el.style.height = '500px'; el.style.border = 'none'; el.allow = 'autoplay; encrypted-media'; }
    else if (type === 'qr') { el = document.createElement('img'); el.src = `https://api.qrserver.com/v1/create-qr-code/?size=1000x1000&data=${encodeURIComponent(url)}`; el.style.maxWidth = '100%'; el.style.maxHeight = '80vh'; el.style.background = 'white'; }
    else if (type === 'web' || type === 'template') {
        if (isDirectWebVideoUrl(url)) {
            el = document.createElement('video');
            el.src = url;
            el.controls = true;
            el.autoplay = true;
            el.style.maxWidth = '100%';
            el.style.maxHeight = '80vh';
        } else {
            el = document.createElement('iframe');
            el.src = url;
            el.style.width = '100%';
            el.style.height = '80vh';
            el.style.border = 'none';
        }
    }
    if (el) container.appendChild(el);
    bootstrap.Modal.getOrCreateInstance(document.getElementById('previewModal')).show();
}

function stripUrlQueryAndHash(url) {
    const value = String(url || '').trim();
    if (!value) return '';
    return value.split('#')[0].split('?')[0];
}

function isDirectWebVideoUrl(url) {
    const clean = stripUrlQueryAndHash(url).toLowerCase();
    return /\.(mp4|mov|webm|m3u8)$/.test(clean);
}

function extractHostLabel(url) {
    const value = String(url || '').trim();
    if (!value) return 'Website';
    try {
        return (new URL(value)).hostname.replace(/^www\./i, '');
    } catch (e) {
        return 'Website';
    }
}

function buildWebFallbackCard(container, label) {
    if (!container) return;
    const mode = container.dataset.webPreviewMode || 'grid';
    container.innerHTML = '';
    container.classList.add('d-flex', 'align-items-center', 'justify-content-center');
    if (mode === 'grid') {
        container.classList.add('bg-white');
    }

    const shell = document.createElement('div');
    shell.className = 'w-100 h-100 d-flex flex-column align-items-center justify-content-center text-center px-2 bg-white';
    shell.innerHTML = `
        <i class="fas fa-globe text-info mb-1" style="font-size: 1.35rem;"></i>
        <small class="fw-bold text-dark text-truncate w-100">${label}</small>
        <small class="text-muted" style="font-size: 0.62rem;">WEB</small>
    `;
    container.appendChild(shell);
}

function renderWebCardPreviews() {
    const cards = Array.from(document.querySelectorAll('.web-card-preview[data-web-preview-url]'));
    cards.forEach((card) => {
        if (!card || card.dataset.webRendered === '1') return;
        const url = card.dataset.webPreviewUrl || '';
        const hostLabel = extractHostLabel(url);
        if (!isDirectWebVideoUrl(url)) {
            buildWebFallbackCard(card, hostLabel);
            card.dataset.webRendered = '1';
            return;
        }

        card.innerHTML = '';
        const video = document.createElement('video');
        video.src = `${url}${url.includes('#') ? '' : '#t=0.5'}`;
        video.className = 'w-100 h-100 media-cover';
        video.preload = 'metadata';
        video.muted = true;
        video.playsInline = true;
        video.addEventListener('error', () => {
            buildWebFallbackCard(card, hostLabel);
        }, { once: true });

        card.appendChild(video);
        card.dataset.webRendered = '1';
    });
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

function drawAudioLibraryPreviewFrame() {
    if (!libraryAudioPreviewState) return;
    const state = libraryAudioPreviewState;
    const now = state.audio.currentTime || 0;
    const liveDuration = Number.isFinite(state.audio.duration) && state.audio.duration > 0
        ? state.audio.duration
        : state.durationHint;
    if (window.AudioWaveShared && liveDuration > 0 && Math.abs(liveDuration - state.timeline.mediaDuration) > 0.02) {
        state.timeline = window.AudioWaveShared.getTimeline(
            state.waveform,
            liveDuration,
            state.timeline.offsetSec
        );
    }
    state.currentEl.textContent = formatLibraryClock(now);
    state.durationEl.textContent = formatLibraryClock(state.timeline.mediaDuration);
    const playheadRatio = state.timeline.mediaDuration > 0 ? (now / state.timeline.mediaDuration) : 0;
    if (!window.AudioWaveShared) {
        drawLibraryFallbackWave(state.canvas, state.waveform.samples || makeLibraryPlaceholderWave(state.audio.src || 'audio', 420), playheadRatio);
        return;
    }
    window.AudioWaveShared.draw(state.canvas, {
        samples: state.waveform.samples || [],
        duration: state.timeline.mediaDuration,
        startSec: 0,
        endSec: state.timeline.mediaDuration,
        showRange: false,
        playheadSec: now,
        timeline: state.timeline
    });
}

function stopAudioLibraryPreview(reset = false) {
    if (stopLibraryAudioPreviewLoop) {
        stopLibraryAudioPreviewLoop();
        stopLibraryAudioPreviewLoop = null;
    }
    if (!libraryAudioPreviewState) return;

    const state = libraryAudioPreviewState;
    try { state.audio.pause(); } catch (e) {}
    if (reset) {
        try { state.audio.currentTime = 0; } catch (e) {}
    }
    state.audio.onpause = null;
    state.audio.onended = null;
    state.playBtn.disabled = false;
    state.playBtn.innerHTML = '<i class="fas fa-play me-1"></i> Play';
    state.playBtn.classList.remove('btn-outline-primary');
    state.playBtn.classList.add('btn-primary');
    drawAudioLibraryPreviewFrame();

    if (reset) {
        try {
            state.audio.removeAttribute('src');
            state.audio.load();
        } catch (e) {}
        libraryAudioPreviewState = null;
    }
}

function startAudioLibraryPreviewLoop() {
    if (!libraryAudioPreviewState || !window.AudioWaveShared) return;
    if (stopLibraryAudioPreviewLoop) {
        stopLibraryAudioPreviewLoop();
        stopLibraryAudioPreviewLoop = null;
    }
    stopLibraryAudioPreviewLoop = window.AudioWaveShared.startRafLoop(() => {
        if (!libraryAudioPreviewState) {
            if (stopLibraryAudioPreviewLoop) {
                stopLibraryAudioPreviewLoop();
                stopLibraryAudioPreviewLoop = null;
            }
            return;
        }
        drawAudioLibraryPreviewFrame();
        if (libraryAudioPreviewState.audio.paused && stopLibraryAudioPreviewLoop) {
            stopLibraryAudioPreviewLoop();
            stopLibraryAudioPreviewLoop = null;
        }
    });
}

function toggleAudioLibraryPreviewPlayback() {
    if (!libraryAudioPreviewState) return;
    const state = libraryAudioPreviewState;
    if (!state.audio.paused) {
        stopAudioLibraryPreview(false);
        return;
    }
    state.audio.play().then(() => {
        state.playBtn.innerHTML = '<i class="fas fa-pause me-1"></i> Pause';
        state.playBtn.classList.remove('btn-primary');
        state.playBtn.classList.add('btn-outline-primary');
        startAudioLibraryPreviewLoop();
    }).catch(() => {});
}

async function openAudioLibraryPreviewModal(event, url, title) {
    if (event) {
        event.preventDefault();
        event.stopPropagation();
    }

    const modalEl = document.getElementById('audioLibraryPreviewModal');
    const titleEl = document.getElementById('audioLibraryPreviewTitle');
    const canvas = document.getElementById('audioLibraryPreviewWaveform');
    const playBtn = document.getElementById('audioLibraryPreviewPlayBtn');
    const currentEl = document.getElementById('audioLibraryPreviewCurrent');
    const durationEl = document.getElementById('audioLibraryPreviewDuration');
    const audio = document.getElementById('audioLibraryPreviewPlayer');
    if (!modalEl || !canvas || !playBtn || !currentEl || !durationEl || !audio) return;

    if (titleEl) titleEl.textContent = title || 'Audio Preview';
    const token = ++libraryAudioPreviewToken;
    stopAudioLibraryPreview(true);
    playBtn.disabled = true;
    bootstrap.Modal.getOrCreateInstance(modalEl).show();

    let waveform = { duration: 0, samples: makeLibraryPlaceholderWave(url, 420) };
    if (window.AudioWaveShared) {
        try {
            waveform = await withTimeout(window.AudioWaveShared.getWaveform(url, 1200), 2600);
        } catch (e) {}
    }
    if (token !== libraryAudioPreviewToken) return;
    const durationHint = Math.max(0, Number(waveform.duration) || 0);
    durationEl.textContent = formatLibraryClock(durationHint);
    currentEl.textContent = '0:00';

    audio.src = url;
    audio.currentTime = 0;
    const mediaDuration = window.AudioWaveShared
        ? await window.AudioWaveShared.waitForMetadata(audio)
        : await waitForAudioMetadataFallback(audio);
    if (token !== libraryAudioPreviewToken) return;

    const safeDuration = Math.max(0.001, Number(mediaDuration || durationHint || 0));
    const timeline = window.AudioWaveShared
        ? window.AudioWaveShared.getTimeline(waveform, safeDuration)
        : {
            mediaDuration: safeDuration,
            offsetSec: 0,
            ratioToMediaTime: (ratio) => Math.max(0, Math.min(1, Number(ratio) || 0)) * safeDuration,
            mediaToRatio: (sec) => safeDuration > 0 ? Math.max(0, Math.min(1, (Number(sec) || 0) / safeDuration)) : 0
        };
    libraryAudioPreviewState = {
        audio,
        canvas,
        playBtn,
        currentEl,
        durationEl,
        waveform,
        durationHint: safeDuration,
        timeline
    };
    drawAudioLibraryPreviewFrame();
    playBtn.disabled = false;

    audio.onpause = () => {
        if (!libraryAudioPreviewState) return;
        libraryAudioPreviewState.playBtn.innerHTML = '<i class="fas fa-play me-1"></i> Play';
        libraryAudioPreviewState.playBtn.classList.remove('btn-outline-primary');
        libraryAudioPreviewState.playBtn.classList.add('btn-primary');
        if (stopLibraryAudioPreviewLoop) {
            stopLibraryAudioPreviewLoop();
            stopLibraryAudioPreviewLoop = null;
        }
        drawAudioLibraryPreviewFrame();
    };
    audio.onended = () => {
        stopAudioLibraryPreview(false);
    };
}

function bindLibraryPreviewAndDropHandlers() {
    const audioLibraryPreviewModalEl = document.getElementById('audioLibraryPreviewModal');
    if (audioLibraryPreviewModalEl) {
        audioLibraryPreviewModalEl.addEventListener('hidden.bs.modal', () => {
            libraryAudioPreviewToken += 1;
            stopAudioLibraryPreview(true);
        });
    }

    const audioLibraryPreviewPlayBtn = document.getElementById('audioLibraryPreviewPlayBtn');
    if (audioLibraryPreviewPlayBtn) {
        audioLibraryPreviewPlayBtn.addEventListener('click', (evt) => {
            evt.preventDefault();
            toggleAudioLibraryPreviewPlayback();
        });
    }

    const audioLibraryPreviewCanvas = document.getElementById('audioLibraryPreviewWaveform');
    if (audioLibraryPreviewCanvas) {
        const seekAudioPreview = async (evt) => {
            if (!libraryAudioPreviewState || !window.AudioWaveShared) return;
            const state = libraryAudioPreviewState;
            const rect = state.canvas.getBoundingClientRect();
            const ratio = Math.min(1, Math.max(0, (evt.clientX - rect.left) / Math.max(rect.width, 1)));
            const target = state.timeline.ratioToMediaTime(ratio);
            await window.AudioWaveShared.seekTo(state.audio, target);
            drawAudioLibraryPreviewFrame();
        };
        audioLibraryPreviewCanvas.addEventListener('mousedown', (evt) => { seekAudioPreview(evt); });
        audioLibraryPreviewCanvas.addEventListener('mousemove', (evt) => {
            if (evt.buttons === 1) seekAudioPreview(evt);
        });
        audioLibraryPreviewCanvas.addEventListener('touchstart', (evt) => {
            const touch = evt.touches && evt.touches[0];
            if (!touch) return;
            seekAudioPreview(touch);
        }, { passive: true });
        audioLibraryPreviewCanvas.addEventListener('touchmove', (evt) => {
            const touch = evt.touches && evt.touches[0];
            if (!touch) return;
            seekAudioPreview(touch);
        }, { passive: true });
    }

    // Global drag and drop upload.
    const globalOverlay = document.getElementById('globalDropOverlay');
    const modalInput = document.getElementById('modalFileInput');
    if (!globalOverlay || !modalInput) return;
    let dragCounter = 0;

    window.addEventListener('dragenter', (e) => {
        e.preventDefault();
        dragCounter += 1;
        globalOverlay.classList.remove('d-none');
    });
    window.addEventListener('dragleave', (e) => {
        dragCounter -= 1;
        if (dragCounter === 0) globalOverlay.classList.add('d-none');
    });
    window.addEventListener('dragover', (e) => e.preventDefault());
    window.addEventListener('drop', (e) => {
        e.preventDefault();
        dragCounter = 0;
        globalOverlay.classList.add('d-none');
        if (e.dataTransfer && e.dataTransfer.files.length > 0) {
            modalInput.files = e.dataTransfer.files;
            handleFileSelect(modalInput);
            bootstrap.Modal.getOrCreateInstance(document.getElementById('uploadModal')).show();
        }
    });
}

function initLibraryPage() {
    if (libraryPageInitialized) return;
    if (!getLibraryRoot()) return;
    libraryPageInitialized = true;
    runLibraryInitialRender();
    bindLibraryPreviewAndDropHandlers();
    window.addEventListener('load', scheduleLibraryLoadRender, { once: true });
}

if (window.SignageOSApp) {
    window.SignageOSApp.pages.library = { init: initLibraryPage };
}

document.addEventListener('DOMContentLoaded', initLibraryPage);
