let zones = [];
let selectedZoneId = null;
let globalVolume = 100; // Global declaration
let volumeOverride = false;
let manualVolumeOverride = false;
let selectedMusicSequenceId = '';

// --- STATE ---
let isDragging = false;
let isResizing = false;
let activeZoneId = null;
let dragStart = { x: 0, y: 0 };
let initialZoneDims = { top: 0, left: 0, width: 0, height: 0 };
let resizeHandleType = null;
let _rafHandle = null;
let hasPointerMutation = false;
let historyStack = [];
let redoStack = [];
let isHistoryApplying = false;
let historyCommitTimer = null;

// --- HELPER: Normalize Mouse vs Touch Coordinates ---
function getPointerPos(e) {
    if (e.touches && e.touches.length > 0) {
        return { x: e.touches[0].clientX, y: e.touches[0].clientY };
    }
    return { x: e.clientX, y: e.clientY };
}

function queueRender() {
    if (_rafHandle) return;
    _rafHandle = window.requestAnimationFrame(() => {
        _rafHandle = null;
        renderCanvas();
    });
}

function clamp(value, min, max) {
    if (Number.isNaN(value)) return min;
    return Math.min(Math.max(value, min), max);
}

function normalizeZoneBounds(z) {
    if (!z) return;
    z.width = Math.max(5, parseFloat(z.width) || 10);
    z.height = Math.max(5, parseFloat(z.height) || 10);
    z.left = parseFloat(z.left) || 0;
    z.top = parseFloat(z.top) || 0;
}

function buildHistorySnapshot() {
    return JSON.stringify({
        zones: zones,
        selectedZoneId: selectedZoneId,
        globalVolume: globalVolume,
        volumeOverride: volumeOverride,
        manualVolumeOverride: manualVolumeOverride,
        musicSequenceEnabled: !!document.getElementById('layoutBgMusicToggle')?.checked,
        musicSequenceId: document.getElementById('layoutMusicSequence')?.value || '',
        customW: document.getElementById('customW')?.value || '1920',
        customH: document.getElementById('customH')?.value || '1080'
    });
}

function saveHistory(resetRedo = true) {
    if (isHistoryApplying) return;
    const snapshot = buildHistorySnapshot();
    if (historyStack.length && historyStack[historyStack.length - 1] === snapshot) return;
    historyStack.push(snapshot);
    if (historyStack.length > 120) historyStack.shift();
    if (resetRedo) redoStack = [];
}

function restoreHistorySnapshot(snapshot) {
    try {
        const state = JSON.parse(snapshot);
        isHistoryApplying = true;
        zones = Array.isArray(state.zones) ? state.zones : [];
        zones.forEach(normalizeZoneBounds);
        selectedZoneId = state.selectedZoneId || null;
        globalVolume = Number.isFinite(parseInt(state.globalVolume, 10)) ? parseInt(state.globalVolume, 10) : 100;
        volumeOverride = !!state.volumeOverride;
        manualVolumeOverride = (typeof state.manualVolumeOverride === 'boolean') ? state.manualVolumeOverride : volumeOverride;

        if (document.getElementById('globalVolume')) document.getElementById('globalVolume').value = globalVolume;
        if (document.getElementById('globalVolDisplay')) document.getElementById('globalVolDisplay').innerText = `${globalVolume}%`;
        if (document.getElementById('globalVolOverride')) document.getElementById('globalVolOverride').checked = volumeOverride;
        selectedMusicSequenceId = state.musicSequenceId || '';
        const musicSelect = document.getElementById('layoutMusicSequence');
        if (musicSelect) {
            const hasOption = Array.from(musicSelect.options).some(opt => opt.value === selectedMusicSequenceId);
            selectedMusicSequenceId = hasOption ? selectedMusicSequenceId : '';
            musicSelect.value = selectedMusicSequenceId;
        }
        const bgMusicToggle = document.getElementById('layoutBgMusicToggle');
        if (bgMusicToggle) {
            bgMusicToggle.checked = !!state.musicSequenceEnabled;
        }
        syncBackgroundMusicControls({ commitHistory: false, refreshPreview: false });
        updateCanvasSize(state.customW || 1920, state.customH || 1080);

        renderCanvas();
        renderZoneList();
        if (selectedZoneId) {
            const z = zones.find(x => x.id === selectedZoneId);
            if (z) {
                document.getElementById('zoneProperties').classList.remove('d-none');
                document.getElementById('propZoneIdDisplay').innerText = z.id;
                document.getElementById('propName').value = z.name || z.id;
                document.getElementById('propPlaylist').value = z.playlist_id || '';
                document.getElementById('propVolume').value = z.volume ?? 100;
                document.getElementById('propVolDisplay').innerText = `${z.volume ?? 100}%`;
                updatePropInputs(z);
            }
        } else {
            document.getElementById('zoneProperties').classList.add('d-none');
        }
        toggleZoneVolumeControls();
    } finally {
        isHistoryApplying = false;
    }
}

function undoLayout() {
    if (historyStack.length <= 1) return;
    const current = historyStack.pop();
    redoStack.push(current);
    restoreHistorySnapshot(historyStack[historyStack.length - 1]);
}

function redoLayout() {
    if (!redoStack.length) return;
    const next = redoStack.pop();
    historyStack.push(next);
    restoreHistorySnapshot(next);
}

function queueHistoryCommit() {
    if (historyCommitTimer) clearTimeout(historyCommitTimer);
    historyCommitTimer = setTimeout(() => saveHistory(), 180);
}

function forceRefreshPreviewFrames() {
    document.querySelectorAll('[id^="content-"]').forEach((el) => {
        el.dataset.playlist = '__force_refresh__';
    });
    queueRender();
}

function syncBackgroundMusicControls({ commitHistory = false, refreshPreview = false } = {}) {
    const bgToggle = document.getElementById('layoutBgMusicToggle');
    const musicWrap = document.getElementById('layoutMusicSequenceWrap');
    const musicSelect = document.getElementById('layoutMusicSequence');
    const overrideToggle = document.getElementById('globalVolOverride');

    if (!bgToggle || !overrideToggle) return;

    const bgEnabled = !!bgToggle.checked;
    if (musicWrap) musicWrap.classList.toggle('d-none', !bgEnabled);

    if (bgEnabled) {
        if (!overrideToggle.disabled) {
            manualVolumeOverride = !!overrideToggle.checked;
        }
        overrideToggle.checked = true;
        overrideToggle.disabled = true;
        selectedMusicSequenceId = musicSelect ? (musicSelect.value || '') : '';
    } else {
        overrideToggle.disabled = false;
        overrideToggle.checked = !!manualVolumeOverride;
        selectedMusicSequenceId = '';
    }

    const overrideWrap = overrideToggle.closest('.form-check');
    if (overrideWrap) {
        overrideWrap.style.opacity = overrideToggle.disabled ? '0.6' : '1';
    }

    toggleZoneVolumeControls(!commitHistory);

    if (refreshPreview) {
        forceRefreshPreviewFrames();
    }
}

function openLayoutSettingsPanel() {
    const panel = document.getElementById('layoutSettingsPanel');
    if (!panel) return;
    panel.classList.remove('d-none');
    panel.classList.add('d-flex');
}

function closeLayoutSettingsPanel() {
    const panel = document.getElementById('layoutSettingsPanel');
    if (!panel) return;
    panel.classList.add('d-none');
    panel.classList.remove('d-flex');
}

function applyLayoutSettingsPanel() {
    applyCustomResolution();
    closeLayoutSettingsPanel();
}

// --- 1. RENDERER ---
function renderCanvas() {
    const container = document.getElementById('canvasContainer');
    Array.from(container.children).forEach(el => el.dataset.touched = "false");
    const bgHostZoneId = selectedMusicSequenceId
        ? ((zones.find(zone => zone.playlist_id) || {}).id || null)
        : null;

    zones.forEach(z => {
        let div = document.getElementById(`visual-${z.id}`);
        
        if (!div) {
            div = document.createElement('div');
            div.id = `visual-${z.id}`;
            div.className = "position-absolute border d-flex align-items-center justify-content-center text-white user-select-none draggable-zone";
            
            // Mouse Down
            div.onmousedown = (e) => {
                if(e.target.classList.contains('resize-handle')) return;
                e.stopPropagation(); e.preventDefault();
                // FIX: Use helper to allow selecting underlying zones
                const targetId = getTargetZoneId(e.clientX, e.clientY);
                startDrag(e, targetId);
            };

            // Touch Start
            div.ontouchstart = (e) => {
                if(e.target.classList.contains('resize-handle')) return;
                e.stopPropagation(); e.preventDefault();
                const pos = getPointerPos(e);
                // FIX: Use helper to allow selecting underlying zones
                const targetId = getTargetZoneId(pos.x, pos.y);
                startDrag(e, targetId);
            };

            // HTML Structure
            const makeHandle = (type) => `
                <div class="resize-handle handle-${type}" 
                     onmousedown="startResize(event, '${z.id}', '${type}')"
                     ontouchstart="startResize(event, '${z.id}', '${type}')">
                </div>`;

            div.innerHTML = `
                <div id="content-${z.id}" class="w-100 h-100 position-relative overflow-hidden" style="pointer-events: none; opacity: 0.6;"></div>
                <span class="badge bg-primary position-absolute top-0 start-0 m-1 shadow-sm z-3" style="opacity: 0.9;">${z.name || z.id}</span>
                ${makeHandle('nw')}${makeHandle('ne')}${makeHandle('sw')}${makeHandle('se')}
            `;
            container.appendChild(div);
        }

        div.dataset.touched = "true";
        div.style.top = `${z.top}%`; div.style.left = `${z.left}%`;
        div.style.width = `${z.width}%`; div.style.height = `${z.height}%`;

        // Selection Styling
        const handles = div.querySelectorAll('.resize-handle');
        const content = div.querySelector(`#content-${z.id}`);

        if (z.id === selectedZoneId) {
            div.style.borderColor = '#0d6efd'; 
            div.style.borderWidth = '2px';
            div.style.boxShadow = '0 0 10px rgba(13, 110, 253, 0.5)';
            div.style.backgroundColor = 'rgba(13, 110, 253, 0.15)'; 
            div.style.zIndex = 100; 
            if(content) content.style.opacity = '0.8';
            handles.forEach(h => h.style.display = 'block');
        } else {
            div.style.borderColor = 'rgba(255,255,255,0.4)';
            div.style.borderWidth = '1px';
            div.style.boxShadow = 'none';
            div.style.backgroundColor = 'rgba(0, 0, 0, 0.2)'; 
            div.style.zIndex = z.z || 1; 
            if(content) content.style.opacity = '0.4';
            handles.forEach(h => h.style.display = 'none');
        }

        // Content Rendering (Iframe)
        const contentContainer = document.getElementById(`content-${z.id}`);
        
        // Only re-render if the playlist ID has changed to prevent flickering
        if (contentContainer.dataset.playlist !== String(z.playlist_id)) {
            contentContainer.dataset.playlist = z.playlist_id || "";
            
            if (z.playlist_id) {
                // 1. CALCULATE EFFECTIVE VOLUME
                // Check if Global Override is active, otherwise use Zone Volume
                let finalVol = 100;
                if (typeof volumeOverride !== 'undefined' && volumeOverride === true) {
                    finalVol = typeof globalVolume !== 'undefined' ? globalVolume : 100;
                } else {
                    finalVol = (z.volume !== undefined) ? z.volume : 100;
                }
                
                // Convert to 0.0 - 1.0 range for HTML5 Media elements
                const volDecimal = finalVol / 100;
                const previewVolume = selectedMusicSequenceId ? globalVolume : finalVol;

                // 2. RENDER IFRAME WITH VOLUME INJECTION
                // We use the 'onload' event to find video/audio tags inside the iframe 
                // and force their volume to match your settings.
                const shouldMutePreviewMedia = !!selectedMusicSequenceId;
                const muteFlag = shouldMutePreviewMedia ? '&mute_media=1' : '';
                const seqFlag = selectedMusicSequenceId ? `&music_sequence_id=${encodeURIComponent(selectedMusicSequenceId)}` : '';
                const playBgFlag = selectedMusicSequenceId
                    ? `&play_bg=${(bgHostZoneId && z.id === bgHostZoneId) ? '1' : '0'}`
                    : '';
                contentContainer.innerHTML = `
                    <iframe 
                        src="/playlist/preview/${z.playlist_id}?volume=${previewVolume}${muteFlag}${seqFlag}${playBgFlag}" 
                        style="width:100%; height:100%; border:none; pointer-events: none;"
                        allow="autoplay"
                        onload="try { 
                            const media = this.contentWindow.document.querySelectorAll('video, audio:not([data-bg-sequence-audio])');
                            media.forEach(m => { 
                                if (${shouldMutePreviewMedia ? 'true' : 'false'}) { 
                                    m.volume = 0; 
                                    m.muted = true; 
                                } else { 
                                    m.volume = ${volDecimal}; 
                                    m.muted = false;
                                }
                            });
                        } catch(e) { console.warn('Cannot set volume: Cross-origin restriction'); }"
                    ></iframe>`;
            } else {
                contentContainer.innerHTML = `<div class="d-flex flex-column align-items-center justify-content-center h-100 text-muted" style="background: repeating-linear-gradient(45deg, rgba(255,255,255,0.05), rgba(255,255,255,0.05) 10px, transparent 10px, transparent 20px);"><i class="fas fa-film fa-2x mb-2 opacity-50"></i></div>`;
            }
        }
    });

    Array.from(container.children).forEach(el => {
        if (el.dataset.touched === "false") el.remove();
    });
}

function applyLiveVolume(zoneId, newVolume) {
    const iframe = document.querySelector(`#content-${zoneId} iframe`);
    
    if (iframe && iframe.contentWindow) {
        // Keep preview master volume for background music, while force-muting zone media.
        const masterVolume = selectedMusicSequenceId ? globalVolume : newVolume;
        const mediaVolume = selectedMusicSequenceId ? 0 : newVolume;
        // 1. Try communicating with the Player JS (Handles YouTube & Video)
        if (typeof iframe.contentWindow.setPreviewVolume === 'function') {
            iframe.contentWindow.setPreviewVolume(masterVolume);
        } 
        
        // 2. Fallback for immediate HTML5 tags (in case JS hasn't fully loaded yet)
        try {
            const media = iframe.contentWindow.document.querySelectorAll('video, audio:not([data-bg-sequence-audio])');
            // Safety check: ensure volume is 0-1
            let safeVol = mediaVolume / 100;
            if (safeVol < 0) safeVol = 0;
            if (safeVol > 1) safeVol = 1;
            
            media.forEach(m => {
                m.volume = safeVol;
                m.muted = (safeVol === 0);
            });
        } catch(e) { 
            /* Ignore cross-origin errors */ 
        }
    }
}


// --- 2. MANAGER & EVENTS ---
function openManageModal(element) {
    const id = element.dataset.id;
    const actionUrl = element.dataset.action; 
    const name = element.dataset.name;
    const groupId = element.dataset.group;
    const res = element.dataset.resolution || "1920x1080";
    const rawLayout = element.dataset.layout;
    const rawZones = element.dataset.zones;
    const gVol = element.dataset.globalVolume;
    const gOverride = element.dataset.volumeOverride;
    const musicSequenceId = element.dataset.musicSequenceId || '';

    document.getElementById('layoutForm').action = actionUrl;
    
    const nameInput = document.getElementById('editorName');
    if(nameInput) nameInput.value = name;
    
    const groupSelect = document.getElementById('editorGroup');
    if(groupSelect) groupSelect.value = (groupId === 'None' || groupId === '') ? "" : groupId;

    const [rw, rh] = res.split('x');
    updateCanvasSize(rw, rh);

    // --- Volume Parsing ---
    let parsedVol = parseInt(gVol);
    if (isNaN(parsedVol)) parsedVol = 100;
    
    globalVolume = parsedVol;
    document.getElementById('globalVolume').value = globalVolume;
    document.getElementById('globalVolDisplay').innerText = globalVolume + '%';

    // Setup Override Checkbox
    volumeOverride = (gOverride === 'True' || gOverride === 'true');
    document.getElementById('globalVolOverride').checked = volumeOverride;
    manualVolumeOverride = volumeOverride;
    selectedMusicSequenceId = musicSequenceId;
    const musicSelect = document.getElementById('layoutMusicSequence');
    if (musicSelect) {
        const hasOption = Array.from(musicSelect.options).some(opt => opt.value === selectedMusicSequenceId);
        selectedMusicSequenceId = hasOption ? selectedMusicSequenceId : '';
        musicSelect.value = selectedMusicSequenceId;
    }
    const bgMusicToggle = document.getElementById('layoutBgMusicToggle');
    if (bgMusicToggle) {
        bgMusicToggle.checked = !!selectedMusicSequenceId;
    }
    syncBackgroundMusicControls({ commitHistory: false, refreshPreview: false });
    try {
        if (rawLayout && rawLayout !== "null" && rawLayout !== "None") {
            zones = (typeof rawLayout === 'object') ? rawLayout : JSON.parse(rawLayout);
        } else zones = [];
        let mapping = (rawZones && rawZones !== "null" && rawZones !== "None") ? JSON.parse(rawZones) : {};
        zones.forEach(z => { 
            z.playlist_id = mapping[z.id] || ""; 
            // Ensure zone has volume property (Default 100)
            if (z.volume === undefined) z.volume = 100;
            normalizeZoneBounds(z);
        });
    } catch (e) { zones = []; }

    const inheritCheck = document.getElementById('inheritCheck');
    if(inheritCheck) {
        inheritCheck.checked = (zones.length === 0);
        if (zones.length === 0) zones = [{id: 'zone_1', name: 'Main', top: 0, left: 0, width: 100, height: 100, z: 1, volume: 100}];
        toggleLayoutEditor();
    } else {
        if (zones.length === 0) zones = [{id: 'zone_1', name: 'Main', top: 0, left: 0, width: 100, height: 100, z: 1, volume: 100}];
    }

    selectedZoneId = null;
    renderCanvas();
    renderZoneList();
    
    document.getElementById('zoneProperties').classList.add('d-none');
    
    toggleZoneVolumeControls(true);
    historyStack = [];
    redoStack = [];
    saveHistory(false);
    closeLayoutSettingsPanel();
    new bootstrap.Modal(document.getElementById('layoutEditorModal')).show();
}

function toggleZoneVolumeControls(skipHistory = false) {
    // 1. Update State
    const checkbox = document.getElementById('globalVolOverride');
    volumeOverride = checkbox.checked;
    if (!checkbox.disabled) {
        manualVolumeOverride = volumeOverride;
    }
    
    // 2. Update UI (Disable/Enable zone slider)
    const zoneSlider = document.getElementById('propVolume');
    if(zoneSlider) {
        zoneSlider.disabled = volumeOverride;
        // Visual feedback (opacity)
        const wrapper = zoneSlider.closest('.mb-3'); 
        if(wrapper) wrapper.style.opacity = volumeOverride ? "0.5" : "1";
    }

    // 3. Live Update: Apply volume to ALL zones based on the new state
    zones.forEach(z => {
        if (volumeOverride) {
            // Force Global Volume
            applyLiveVolume(z.id, globalVolume);
        } else {
            // Restore Zone's specific Volume
            // Default to 100 if z.volume is undefined
            const specificVol = (z.volume !== undefined) ? z.volume : 100;
            applyLiveVolume(z.id, specificVol);
        }
    });
    if (!skipHistory) {
        queueHistoryCommit();
    }
}

function saveLayout() {
    const inheritCheck = document.getElementById('inheritCheck');
    const inherit = inheritCheck ? inheritCheck.checked : false;

    // Save Global Volume
    document.getElementById('inputGlobalVolume').value = document.getElementById('globalVolume').value;

    if (!inherit) {
        const layoutConfig = zones.map(z => ({
            id: z.id, name: z.name, top: z.top, left: z.left, width: z.width, height: z.height, z: z.z || 1,
            volume: z.volume // Save Zone Volume
        }));
        const zoneMap = {};
        zones.forEach(z => {
            const parsed = parseInt(z.playlist_id, 10);
            if (Number.isInteger(parsed)) zoneMap[z.id] = parsed;
        });
        
        document.getElementById('inputLayoutJson').value = JSON.stringify(layoutConfig);
        document.getElementById('inputZoneMapJson').value = JSON.stringify(zoneMap);
        
        const w = document.getElementById('customW').value;
        const h = document.getElementById('customH').value;
        document.getElementById('inputResolution').value = `${w}x${h}`;
    }
    const musicSelect = document.getElementById('layoutMusicSequence');
    const bgMusicToggle = document.getElementById('layoutBgMusicToggle');
    const bgMusicEnabled = !!(bgMusicToggle && bgMusicToggle.checked);
    document.getElementById('inputMusicSequenceId').value = (!inherit && bgMusicEnabled && musicSelect) ? (musicSelect.value || '') : '';
    document.getElementById('layoutForm').submit();
}

// --- 3. INTERACTION HANDLERS ---
function startDrag(e, id) {
    if (!id) return;
    selectZone(id); 
    isDragging = true;
    hasPointerMutation = false;
    activeZoneId = id;
    const z = zones.find(x => x.id === id);
    const pos = getPointerPos(e);
    dragStart = { x: pos.x, y: pos.y };
    initialZoneDims = { top: z.top, left: z.left, width: z.width, height: z.height };
}

function startResize(e, id, type) {
    e.preventDefault(); e.stopPropagation();
    isResizing = true;
    hasPointerMutation = false;
    resizeHandleType = type;
    activeZoneId = id;
    const z = zones.find(x => x.id === id);
    const pos = getPointerPos(e);
    dragStart = { x: pos.x, y: pos.y };
    initialZoneDims = { top: z.top, left: z.left, width: z.width, height: z.height };
}

function handleMove(e) {
    if (!isDragging && !isResizing) return;
    if (!activeZoneId) return;
    if(e.type === 'touchmove') e.preventDefault();

    const z = zones.find(x => x.id === activeZoneId);
    if(!z) return;

    const container = document.getElementById('canvasContainer');
    const rect = container.getBoundingClientRect();
    const pos = getPointerPos(e);
    
    const deltaX_pct = ((pos.x - dragStart.x) / rect.width) * 100;
    const deltaY_pct = ((pos.y - dragStart.y) / rect.height) * 100;

    if (isDragging) {
        z.left = initialZoneDims.left + deltaX_pct;
        z.top = initialZoneDims.top + deltaY_pct;
    } else if (isResizing) {
        let nextWidth = z.width;
        let nextHeight = z.height;
        let nextLeft = z.left;
        let nextTop = z.top;

        if (resizeHandleType.includes('e')) nextWidth = Math.max(5, initialZoneDims.width + deltaX_pct);
        if (resizeHandleType.includes('w')) { 
            const newW = Math.max(5, initialZoneDims.width - deltaX_pct);
            const newL = initialZoneDims.left + deltaX_pct;
            if(newW > 5) { nextWidth = newW; nextLeft = newL; }
        }
        if (resizeHandleType.includes('s')) nextHeight = Math.max(5, initialZoneDims.height + deltaY_pct);
        if (resizeHandleType.includes('n')) { 
            const newH = Math.max(5, initialZoneDims.height - deltaY_pct);
            const newT = initialZoneDims.top + deltaY_pct;
            if(newH > 5) { nextHeight = newH; nextTop = newT; }
        }

        if (e.shiftKey) {
            const ratio = (initialZoneDims.width > 0 && initialZoneDims.height > 0)
                ? (initialZoneDims.width / initialZoneDims.height)
                : 1;
            if (Math.abs(deltaX_pct) >= Math.abs(deltaY_pct)) {
                nextHeight = Math.max(5, nextWidth / ratio);
            } else {
                nextWidth = Math.max(5, nextHeight * ratio);
            }

            if (resizeHandleType.includes('w')) nextLeft = initialZoneDims.left + (initialZoneDims.width - nextWidth);
            if (resizeHandleType.includes('n')) nextTop = initialZoneDims.top + (initialZoneDims.height - nextHeight);
        }

        z.width = nextWidth;
        z.height = nextHeight;
        z.left = nextLeft;
        z.top = nextTop;
    }
    normalizeZoneBounds(z);
    hasPointerMutation = true;
    
    if(selectedZoneId === z.id) updatePropInputs(z);
    queueRender();
}

function handleEnd() {
    if ((isDragging || isResizing) && hasPointerMutation) saveHistory();
    isDragging = false;
    isResizing = false;
    activeZoneId = null;
    hasPointerMutation = false;
}

document.addEventListener('mousemove', handleMove);
document.addEventListener('touchmove', handleMove, { passive: false });
document.addEventListener('mouseup', handleEnd);
document.addEventListener('touchend', handleEnd);

// --- 4. UTILS ---
// FIX: getTargetZoneId logic (restored from old script)
function getTargetZoneId(clientX, clientY) {
    const elements = document.elementsFromPoint(clientX, clientY)
        .filter(el => el.classList.contains('draggable-zone'));

    if (elements.length === 0) return null;
    // Always pick the visual top-most zone under cursor while dragging.
    return elements[0].id.replace('visual-', '');
}

function selectZone(id) {
    selectedZoneId = id;
    const z = zones.find(x => x.id === id);
    renderCanvas(); renderZoneList();
    
    if(z) {
        document.getElementById('zoneProperties').classList.remove('d-none');
        document.getElementById('propZoneIdDisplay').innerText = z.id;
        document.getElementById('propName').value = z.name || z.id;
        document.getElementById('propPlaylist').value = z.playlist_id;
        // Update Volume Slider
        const vol = z.volume !== undefined ? z.volume : 100;
        document.getElementById('propVolume').value = vol;
        document.getElementById('propVolDisplay').innerText = vol + '%';

        updatePropInputs(z);
        toggleZoneVolumeControls();
    }
}

function updatePropInputs(z) {
    document.getElementById('propTop').value = Math.round(z.top);
    document.getElementById('propLeft').value = Math.round(z.left);
    document.getElementById('propWidth').value = Math.round(z.width);
    document.getElementById('propHeight').value = Math.round(z.height);
}

function updateSelectedZoneVisual() {
    if (!selectedZoneId) return;
    const z = zones.find(x => x.id === selectedZoneId);
    z.top = parseFloat(document.getElementById('propTop').value) || 0;
    z.left = parseFloat(document.getElementById('propLeft').value) || 0;
    z.width = parseFloat(document.getElementById('propWidth').value) || 10;
    z.height = parseFloat(document.getElementById('propHeight').value) || 10;
    normalizeZoneBounds(z);
    updatePropInputs(z);
    queueRender();
    queueHistoryCommit();
}

function updateSelectedZoneName() {
    if (!selectedZoneId) return;
    zones.find(x => x.id === selectedZoneId).name = document.getElementById('propName').value;
    renderZoneList(); renderCanvas();
    queueHistoryCommit();
}

function updateSelectedZoneData() {
    if (!selectedZoneId) return;
    zones.find(x => x.id === selectedZoneId).playlist_id = document.getElementById('propPlaylist').value;
    queueRender(); 
    queueHistoryCommit();
}

function addZone() {
    const uniqueId = Math.random().toString(36).substr(2, 4);
    const newId = `zone_${uniqueId}`;
    zones.push({ id: newId, name: 'New Zone', top: 10, left: 10, width: 30, height: 30, z: zones.length + 1, playlist_id: "", volume: 100 });
    selectZone(newId);
    saveHistory();
}

// --- 5. CLEANUP ---
// Stop audio/video when modal is closed
const layoutModalEl = document.getElementById('layoutEditorModal');
if (layoutModalEl) {
    layoutModalEl.addEventListener('hidden.bs.modal', function () {
        // Clear the canvas container to kill all iframes
        const container = document.getElementById('canvasContainer');
        container.innerHTML = '';
        
        // Reset state
        zones = [];
        selectedZoneId = null;
        activeZoneId = null;
        historyStack = [];
        redoStack = [];
        manualVolumeOverride = false;
        selectedMusicSequenceId = '';
        const bgMusicToggle = document.getElementById('layoutBgMusicToggle');
        if (bgMusicToggle) bgMusicToggle.checked = false;
        const musicSelect = document.getElementById('layoutMusicSequence');
        if (musicSelect) musicSelect.value = '';
        const hiddenMusicInput = document.getElementById('inputMusicSequenceId');
        if (hiddenMusicInput) hiddenMusicInput.value = '';
        syncBackgroundMusicControls({ commitHistory: false, refreshPreview: false });
        
        // Hide properties panel
        document.getElementById('zoneProperties').classList.add('d-none');
        document.getElementById('zoneList').innerHTML = '';
        closeLayoutSettingsPanel();
    });
}

// --- VOLUME FUNCTIONS ---
function updateGlobalVolDisplay() {
    // 1. Update UI
    const val = document.getElementById('globalVolume').value;
    document.getElementById('globalVolDisplay').innerText = val + '%';
    
    // 2. Update State
    globalVolume = parseInt(val);

    // 3. Live Update: If Override is ON, update ALL zones immediately
    if (volumeOverride) {
        zones.forEach(z => {
            applyLiveVolume(z.id, globalVolume);
        });
    }
    queueHistoryCommit();
}

function updateSelectedZoneVolume() {
    if (!selectedZoneId) return;
    const z = zones.find(x => x.id === selectedZoneId);
    const val = document.getElementById('propVolume').value;
    z.volume = parseInt(val);
    document.getElementById('propVolDisplay').innerText = val + '%';
    applyLiveVolume(selectedZoneId, z.volume);
    queueHistoryCommit();
}

function removeSelectedZone() {
    if (!selectedZoneId || !confirm('Delete zone?')) return;
    zones = zones.filter(x => x.id !== selectedZoneId);
    selectedZoneId = null;
    document.getElementById('zoneProperties').classList.add('d-none');
    renderCanvas(); renderZoneList();
    saveHistory();
}

function renderZoneList() {
    const list = document.getElementById('zoneList');
    list.innerHTML = '';
    zones.forEach(z => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = `btn btn-sm text-start border mb-1 ${z.id === selectedZoneId ? 'btn-primary' : 'btn-light text-dark'}`;
        btn.innerHTML = `<span class="text-truncate">${z.name || z.id}</span>`;
        btn.onclick = () => selectZone(z.id);
        list.appendChild(btn);
    });
}

function toggleLayoutEditor() {
    const inherit = document.getElementById('inheritCheck').checked;
    const controls = document.getElementById('layoutControls');
    const overlay = document.getElementById('inheritOverlay');
    controls.style.opacity = inherit ? "0.3" : "1";
    controls.style.pointerEvents = inherit ? "none" : "auto";
    overlay.classList.toggle('d-none', !inherit);
}

function setCanvasOrientation(mode) {
    updateCanvasSize(mode === 'landscape' ? 1920 : 1080, mode === 'landscape' ? 1080 : 1920);
}

function applyCustomResolution() { 
    updateCanvasSize(document.getElementById('customW').value, document.getElementById('customH').value); 
    queueHistoryCommit();
}

function updateCanvasSize(w, h) {
    const canvas = document.getElementById('canvasContainer');
    const nextW = parseInt(w, 10);
    const nextH = parseInt(h, 10);
    if (!Number.isInteger(nextW) || !Number.isInteger(nextH) || nextW <= 0 || nextH <= 0) return;
    document.getElementById('customW').value = nextW; 
    document.getElementById('customH').value = nextH;
    if (nextW > nextH) {
        canvas.style.width = '100%'; canvas.style.height = 'auto';
    } else {
        canvas.style.width = 'auto'; canvas.style.height = '100%';
    }
    canvas.style.aspectRatio = `${nextW}/${nextH}`;
}

function alignZone(action) {
    if (!selectedZoneId) return;
    const z = zones.find(x => x.id === selectedZoneId);
    switch(action) {
        case 'left': z.left = 0; break;
        case 'center': z.left = (100 - z.width) / 2; break;
        case 'right': z.left = 100 - z.width; break;
        case 'top': z.top = 0; break;
        case 'middle': z.top = (100 - z.height) / 2; break;
        case 'bottom': z.top = 100 - z.height; break;
        case 'fill': z.top=0; z.left=0; z.width=100; z.height=100; break;
    }
    selectZone(z.id); 
    saveHistory();
}

function deselectZone(e) {
    if (e.target.closest('.draggable-zone') || e.target.classList.contains('resize-handle')) return;
    selectedZoneId = null;
    document.getElementById('zoneProperties').classList.add('d-none');
    renderCanvas(); renderZoneList();
}

const _customWInput = document.getElementById('customW');
const _customHInput = document.getElementById('customH');
const _bgMusicToggleInput = document.getElementById('layoutBgMusicToggle');
const _musicSequenceInput = document.getElementById('layoutMusicSequence');
if (_customWInput && _customHInput) {
    const onCustomResolutionChanged = () => applyCustomResolution();
    _customWInput.addEventListener('change', onCustomResolutionChanged);
    _customHInput.addEventListener('change', onCustomResolutionChanged);
    _customWInput.addEventListener('blur', onCustomResolutionChanged);
    _customHInput.addEventListener('blur', onCustomResolutionChanged);
}
if (_bgMusicToggleInput) {
    _bgMusicToggleInput.addEventListener('change', () => {
        syncBackgroundMusicControls({ commitHistory: true, refreshPreview: true });
    });
}
if (_musicSequenceInput) {
    _musicSequenceInput.addEventListener('change', () => {
        const bgToggle = document.getElementById('layoutBgMusicToggle');
        selectedMusicSequenceId = (bgToggle && bgToggle.checked) ? (_musicSequenceInput.value || '') : '';
        forceRefreshPreviewFrames();
        queueHistoryCommit();
    });
}

document.addEventListener('keydown', (e) => {
    const target = e.target;
    if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable)) {
        return;
    }
    if (!(e.ctrlKey || e.metaKey)) return;
    const key = (e.key || '').toLowerCase();
    if (key !== 'z') return;
    e.preventDefault();
    if (e.shiftKey) redoLayout();
    else undoLayout();
});
