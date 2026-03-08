/**
 * template_editor.js
 * SignageOS Design Canvas Engine (Bezier + Layers + Advanced Masking)
 */

let canvas;
let zoomLevel = 1;
let historyStack = [];
let redoStack = [];
let isHistoryModifying = false;
let clipboard = null;
let hasUnsavedChanges = false; // System safety flag

let isSpaceDown = false;
let isPanning = false;
let lastClientX, lastClientY;

// Vector Engine State
let vectorMode = 'select'; 
let drawingNodes = [];     
let activeDrawPath = null;
let activePreviewPath = null;
let snapIndicator = null;
let isDraggingHandle = false;
let vectorHandles = [];    

// Image / Modal Engine State
let modalCurrentFolderId = null;
let modalParentFolderId = null;
let modalViewMode = 'grid';
let isReplacingImage = false; 
let isDraggingMask = false; // Tracks true mouse delta for masked items
let layerSearchTerm = '';
let validationIssuesCache = [];
let pendingSaveAction = null;

document.addEventListener("DOMContentLoaded", () => {
    initUI();
    initCanvas();
    loadCustomFonts(); 
    
    document.querySelectorAll('button[data-bs-toggle="tab"]').forEach(el => {
        el.addEventListener('shown.bs.tab', (e) => {
            const isUpload = e.target.dataset.bsTarget === '#tabModalUpload';
            const controls = document.getElementById('modalViewControls');
            if(controls) controls.classList.toggle('d-none', isUpload);
        });
    });
    
    setupKeyboardShortcuts();
    setupPanning();

    // Prevent accidental exit if changes aren't saved
    window.addEventListener('beforeunload', (e) => {
        if (hasUnsavedChanges) {
            e.preventDefault();
            e.returnValue = "You have unsaved changes! Are you sure you want to leave?";
        }
    });
});

function markUnsaved() {
    hasUnsavedChanges = true;
}

function initUI() {
    try {
        const tmplHTML = document.getElementById('propsTemplate').innerHTML;
        document.getElementById('desktopPropsContent').innerHTML = tmplHTML;
        document.getElementById('mobilePropsContent').innerHTML = tmplHTML;
        document.querySelectorAll('#leftLayerSearch').forEach((leftSearch) => {
            leftSearch.addEventListener('input', (e) => {
                layerSearchTerm = (e.target.value || '').toLowerCase().trim();
                renderLayersPanel();
            });
        });
    } catch (error) {
        console.error("Error initializing UI template:", error);
    }
}

function initCanvas() {
    try {
        canvas = new fabric.Canvas('designCanvas', {
            width: TEMPLATE_WIDTH,
            height: TEMPLATE_HEIGHT,
            preserveObjectStacking: true,
            selection: true,
            backgroundColor: '#ffffff'
        });

        if (INITIAL_DATA && INITIAL_DATA.objects) {
            canvas.loadFromJSON(INITIAL_DATA, () => {
                canvas.renderAll();
                saveHistory(true); // pass true to skip flagging unsaved on initial load
                renderLayersPanel();
            });
        } else {
            saveHistory(true);
        }

        // Selection & Core Listeners
        canvas.on('selection:created', onObjectSelected);
        canvas.on('selection:updated', onObjectSelected);
        canvas.on('selection:cleared', onObjectDeselected);
        
        // MASK & TRANSFORM ISOLATION LOGIC
        canvas.on('mouse:down', (e) => {
            if (isSpaceDown) return;
            
            const obj = e.target;
            if (obj && !obj.isVectorHandle) {
                obj._lastLeft = obj.left;
                obj._lastTop = obj.top;
                obj._lastScaleX = obj.scaleX;
                obj._lastScaleY = obj.scaleY;
                obj._lastAngle = obj.angle;

                if (obj.clipPath && obj.maskEditMode === 'mask') {
                    isDraggingMask = true;
                    if (!obj.clipPath.absolutePositioned) setClipPathAbsolute(obj, true);
                    obj._maskDragStartX = e.pointer.x;
                    obj._maskDragStartY = e.pointer.y;
                    obj._maskStartLeft = obj.clipPath.left;
                    obj._maskStartTop = obj.clipPath.top;
                }
            }
            handleMouseDown(e);
        });

        canvas.on('mouse:move', (e) => {
            if (isDraggingMask) {
                let target = canvas.getActiveObject();
                if (target && target.clipPath) {
                    let dx = e.pointer.x - target._maskDragStartX;
                    let dy = e.pointer.y - target._maskDragStartY;
                    target.clipPath.left = target._maskStartLeft + dx;
                    target.clipPath.top = target._maskStartTop + dy;
                    canvas.requestRenderAll();
                }
            }
            handleMouseMove(e);
        });

        canvas.on('mouse:up', (e) => {
            if (isDraggingMask) {
                isDraggingMask = false;
                saveHistory();
            }
            handleMouseUp(e);
        });

        canvas.on('object:moving', (e) => {
            const obj = e.target;
            if (!obj) return;
            
            // If image mode, mask stays absolute, image moves.
            // If both mode, mask is relative, moves with image implicitly.
            // If mask mode, object shouldn't fire object:moving because lockMovement is true, but just in case:
            if (obj.clipPath && obj.maskEditMode === 'mask') {
                obj.left = obj._lastLeft;
                obj.top = obj._lastTop;
            } else {
                obj._lastLeft = obj.left;
                obj._lastTop = obj.top;
            }
            onObjectMoved(e);
        });

        canvas.on('object:scaling', (e) => { 
            const obj = e.target;
            if (obj.clipPath && obj.maskEditMode === 'mask') {
                if (!obj.clipPath.absolutePositioned) setClipPathAbsolute(obj, true);
                let sX = obj.scaleX / obj._lastScaleX; 
                let sY = obj.scaleY / obj._lastScaleY;
                obj.clipPath.scaleX *= sX; 
                obj.clipPath.scaleY *= sY;
                obj.scaleX = obj._lastScaleX; 
                obj.scaleY = obj._lastScaleY;
            } else if (obj.clipPath && obj.maskEditMode === 'image') {
                 if (!obj.clipPath.absolutePositioned) setClipPathAbsolute(obj, true);
                 obj._lastScaleX = obj.scaleX; obj._lastScaleY = obj.scaleY;
            } else {
                obj._lastScaleX = obj.scaleX; obj._lastScaleY = obj.scaleY;
            }
            clearVectorHandles(); 
            updateDimensionsUI(e.target); 
        });
        
        canvas.on('object:rotating', (e) => {
            const obj = e.target;
            if (obj.clipPath && obj.maskEditMode === 'mask') {
                if (!obj.clipPath.absolutePositioned) setClipPathAbsolute(obj, true);
                let dA = obj.angle - obj._lastAngle;
                obj.clipPath.angle += dA;
                obj.angle = obj._lastAngle;
            } else {
                obj._lastAngle = obj.angle;
            }
            clearVectorHandles();
        });

        canvas.on('object:modified', (e) => { 
            saveHistory(); 
            if (e.target && e.target.isCustomVector) spawnVectorHandles(e.target);
            renderLayersPanel();
        });
        
        canvas.on('object:added', (e) => { 
            if (!e.target.isTempLine && !e.target.isVectorHandle) { saveHistory(); renderLayersPanel(); }
        });
        
        canvas.on('object:removed', (e) => { 
            if (!e.target.isTempLine && !e.target.isVectorHandle) { renderLayersPanel(); }
        });

        canvas.on('mouse:dblclick', handleDoubleClick);

        setTimeout(fitCanvasToScreen, 100);
    } catch (error) { console.error("Error initializing canvas:", error); }
}

// ==========================================
// 1. LAYER PANEL MANAGER
// ==========================================

function renderLayersPanel() {
    try {
        document.querySelectorAll('#layersList').forEach(list => {
            list.innerHTML = '';
            const objects = canvas.getObjects().filter(o => !o.isTempLine && !o.isVectorHandle);

            [...objects].reverse().forEach((obj, revIdx) => {
                const actualIdx = objects.length - 1 - revIdx;
                const li = document.createElement('li');
                const isActive = canvas.getActiveObject() === obj;
                const meta = getLayerMeta(obj);
                if (layerSearchTerm && !meta.name.toLowerCase().includes(layerSearchTerm)) return;

                const hiddenCls = obj.visible === false ? 'text-decoration-line-through text-muted' : '';
                const lockIcon = obj.selectable === false ? 'fa-lock' : 'fa-lock-open';
                const visIcon = obj.visible === false ? 'fa-eye-slash text-secondary' : 'fa-eye';

                li.className = `list-group-item d-flex justify-content-between align-items-center px-2 py-2 border-bottom layer-item ${isActive ? 'active-layer fw-bold' : ''}`;
                li.innerHTML = `
                    <div class="text-truncate flex-grow-1 cursor-pointer ${hiddenCls}" onclick="selectLayer(${actualIdx})">
                        <i class="fas ${meta.icon} me-2 ${isActive ? 'text-primary' : 'text-muted'}"></i> ${meta.name}
                    </div>
                    <div class="btn-group btn-group-sm ms-2 flex-shrink-0">
                        <button class="btn btn-sm btn-light border-0 py-0 px-1" onclick="toggleLayerLock(${actualIdx})" title="Lock/Unlock"><i class="fas ${lockIcon}"></i></button>
                        <button class="btn btn-sm btn-light border-0 py-0 px-1" onclick="toggleLayerVisibility(${actualIdx})" title="Show/Hide"><i class="fas ${visIcon}"></i></button>
                        <button class="btn btn-sm btn-light border-0 py-0 px-1" onclick="moveLayerStack(${actualIdx}, 1)" title="Bring Forward"><i class="fas fa-chevron-up"></i></button>
                        <button class="btn btn-sm btn-light border-0 py-0 px-1" onclick="moveLayerStack(${actualIdx}, -1)" title="Send Backward"><i class="fas fa-chevron-down"></i></button>
                    </div>
                `;
                list.appendChild(li);
            });

            if (objects.length === 0) list.innerHTML = '<li class="list-group-item text-center text-muted small py-3">No layers yet</li>';
            if (objects.length > 0 && list.children.length === 0) list.innerHTML = '<li class="list-group-item text-center text-muted small py-3">No matching layers</li>';
        });
    } catch (error) {}
}

function getLayerMeta(obj) {
    let icon = 'fa-shapes';
    let name = 'Shape';
    if (obj.type === 'image') { icon = 'fa-image'; name = obj.qrData ? 'QR Code' : 'Image'; }
    else if (obj.type === 'i-text' || obj.type === 'text') { icon = 'fa-font'; name = obj.text ? obj.text.substring(0, 24) : 'Text'; }
    else if (obj.isCustomVector) { icon = 'fa-pen-nib'; name = 'Vector Path'; }
    else if (obj.type === 'path') { icon = 'fa-draw-polygon'; name = 'Path'; }
    if (obj.clipPath) name = `Masked ${name}`;
    return { icon, name };
}

function selectLayer(idx) {
    const objs = canvas.getObjects().filter(o => !o.isTempLine && !o.isVectorHandle);
    if(objs[idx]) {
        canvas.setActiveObject(objs[idx]);
        canvas.requestRenderAll();
    }
}

function moveLayerStack(idx, dir) {
    const objs = canvas.getObjects().filter(o => !o.isTempLine && !o.isVectorHandle);
    const obj = objs[idx];
    if (!obj) return;

    if (dir > 0) obj.bringForward(); else obj.sendBackwards();
    canvas.requestRenderAll(); saveHistory(); renderLayersPanel();
}

function toggleLayerVisibility(idx) {
    const objs = canvas.getObjects().filter(o => !o.isTempLine && !o.isVectorHandle);
    const obj = objs[idx];
    if (!obj) return;
    obj.visible = obj.visible === false ? true : false;
    if (obj.visible === false && canvas.getActiveObject() === obj) canvas.discardActiveObject();
    canvas.requestRenderAll();
    saveHistory();
    renderLayersPanel();
}

function toggleLayerLock(idx) {
    const objs = canvas.getObjects().filter(o => !o.isTempLine && !o.isVectorHandle);
    const obj = objs[idx];
    if (!obj) return;
    const lock = obj.selectable !== false;
    obj.selectable = !lock;
    obj.evented = !lock;
    obj.lockMovementX = lock;
    obj.lockMovementY = lock;
    obj.lockScalingX = lock;
    obj.lockScalingY = lock;
    obj.lockRotation = lock;
    if (lock && canvas.getActiveObject() === obj) canvas.discardActiveObject();
    canvas.requestRenderAll();
    saveHistory();
    renderLayersPanel();
}

function getTemplateValidationIssues() {
    if (!canvas) return [];
    const issues = [];
    const objects = canvas.getObjects().filter(o => !o.isTempLine && !o.isVectorHandle);

    objects.forEach((obj, i) => {
        const label = getLayerMeta(obj).name || `Layer ${i + 1}`;
        const bounds = obj.getBoundingRect(true, true);
        const right = bounds.left + bounds.width;
        const bottom = bounds.top + bounds.height;
        const fullyOutside = (right < 0) || (bottom < 0) || (bounds.left > TEMPLATE_WIDTH) || (bounds.top > TEMPLATE_HEIGHT);

        if (fullyOutside) {
            issues.push({ level: 'danger', text: `${label}: off-canvas`, fix: 'center', obj });
        } else {
            const overflow = bounds.left < 0 || bounds.top < 0 || right > TEMPLATE_WIDTH || bottom > TEMPLATE_HEIGHT;
            if (overflow) issues.push({ level: 'warning', text: `${label}: overflows canvas bounds`, fix: 'fit', obj });
        }

        if ((obj.type === 'i-text' || obj.type === 'text') && obj.fontFamily) {
            if (document.fonts && !document.fonts.check(`12px "${obj.fontFamily}"`)) {
                issues.push({ level: 'warning', text: `${label}: missing font (${obj.fontFamily})`, fix: 'font', obj });
            }
        }

        if (obj.type === 'image' && obj.qrData === undefined) {
            const src = (typeof obj.getSrc === 'function' && obj.getSrc()) || (obj._originalElement && obj._originalElement.src) || '';
            if (!src) {
                issues.push({ level: 'danger', text: `${label}: missing media source`, fix: 'remove', obj });
            } else {
                const looksUnsupported = !/^https?:\/\//i.test(src) && !src.startsWith('data:image/');
                if (looksUnsupported) issues.push({ level: 'warning', text: `${label}: unsupported embed/source`, fix: 'hide', obj });
            }
        }
    });

    return issues;
}

function applyValidationFix(issue) {
    if (!issue || !issue.obj) return;
    const obj = issue.obj;
    if (issue.fix === 'center') {
        obj.set({ left: TEMPLATE_WIDTH / 2, top: TEMPLATE_HEIGHT / 2, originX: 'center', originY: 'center' });
    } else if (issue.fix === 'fit') {
        const rect = obj.getBoundingRect(true, true);
        const dx = rect.left < 0 ? -rect.left : (rect.left + rect.width > TEMPLATE_WIDTH ? TEMPLATE_WIDTH - (rect.left + rect.width) : 0);
        const dy = rect.top < 0 ? -rect.top : (rect.top + rect.height > TEMPLATE_HEIGHT ? TEMPLATE_HEIGHT - (rect.top + rect.height) : 0);
        obj.set({ left: obj.left + dx, top: obj.top + dy });
    } else if (issue.fix === 'font') {
        obj.set('fontFamily', 'Arial');
    } else if (issue.fix === 'hide') {
        obj.visible = false;
    } else if (issue.fix === 'remove') {
        canvas.remove(obj);
    }
    obj.setCoords && obj.setCoords();
}

function openValidationModal(issues, onSaveAnyway) {
    validationIssuesCache = issues || [];
    pendingSaveAction = onSaveAnyway || null;
    const list = document.getElementById('validationIssuesList');
    if (!list) return;

    list.innerHTML = validationIssuesCache.map((issue, idx) => `
        <div class="list-group-item d-flex justify-content-between align-items-center">
            <div class="text-${issue.level}"><i class="fas fa-exclamation-triangle me-2"></i>${issue.text}</div>
            <button class="btn btn-sm btn-outline-primary" onclick="applySingleValidationFix(${idx})">Fix</button>
        </div>
    `).join('');

    new bootstrap.Modal(document.getElementById('templateValidationModal')).show();
}

function applySingleValidationFix(idx) {
    const issue = validationIssuesCache[idx];
    if (!issue) return;
    applyValidationFix(issue);
    canvas.requestRenderAll();
    saveHistory();
    renderLayersPanel();
    const remaining = getTemplateValidationIssues();
    if (remaining.length === 0) {
        const modal = bootstrap.Modal.getInstance(document.getElementById('templateValidationModal'));
        if (modal) modal.hide();
        return;
    }
    openValidationModal(remaining, pendingSaveAction);
}
// ==========================================
// 2. ASSET LIBRARY & MODAL
// ==========================================

function switchModalView(mode) {
    try {
        modalViewMode = mode;
        const btnG = document.getElementById('modalBtnGrid');
        const btnL = document.getElementById('modalBtnList');
        
        const foldersGrid = document.getElementById('modalFoldersGrid');
        const mediaGrid = document.getElementById('modalMediaGrid');
        const mediaList = document.getElementById('modalMediaList');

        if(mode === 'grid') {
            btnG.classList.replace('btn-light', 'btn-secondary');
            btnL.classList.replace('btn-secondary', 'btn-light');
            foldersGrid.classList.remove('d-none'); mediaGrid.classList.remove('d-none'); mediaList.classList.add('d-none');
        } else {
            btnL.classList.replace('btn-light', 'btn-secondary');
            btnG.classList.replace('btn-secondary', 'btn-light');
            foldersGrid.classList.add('d-none'); mediaGrid.classList.add('d-none'); mediaList.classList.remove('d-none');
        }
        browseModalFolder(modalCurrentFolderId);
    } catch (error) {}
}

function handleModalSearch(val) {
    clearTimeout(window.searchTimeout);
    window.searchTimeout = setTimeout(() => browseModalFolder(modalCurrentFolderId, val), 400);
}

async function browseModalFolder(folderId, query = '') {
    const loader = document.getElementById('modalBrowserLoader');
    const backBtn = document.getElementById('modalBackBtn');
    
    document.getElementById('modalFoldersGrid').innerHTML = '';
    document.getElementById('modalMediaGrid').innerHTML = '';
    const listBody = document.getElementById('modalMediaListBody');
    if (listBody) listBody.innerHTML = '';

    loader.classList.remove('d-none');

    try {
        const url = `/api/templates/library_images?folder_id=${folderId || ''}&q=${encodeURIComponent(query)}`;
        const res = await fetch(url);
        const data = await res.json();
        
        loader.classList.add('d-none');
        modalParentFolderId = data.parent_id;
        modalCurrentFolderId = folderId;

        if (folderId || query) {
            backBtn.classList.remove('d-none');
            const pill = document.getElementById('modalFolderPill');
            pill.parentElement.classList.remove('d-none');
            pill.innerHTML = query ? `<i class="fas fa-search me-1"></i> "${query}"` : `<i class="fas fa-folder-open me-1"></i> ${data.current_folder_name}`;
        } else {
            backBtn.classList.add('d-none');
            document.getElementById('modalFolderPill').parentElement.classList.add('d-none');
        }

        if (modalViewMode === 'grid') renderModalGrid(data.folders, data.images); else renderModalList(data.folders, data.images);

    } catch (err) { loader.classList.add('d-none'); }
}

function renderModalGrid(folders, images) {
    const folderGrid = document.getElementById('modalFoldersGrid');
    const mediaGrid = document.getElementById('modalMediaGrid');
    
    folderGrid.innerHTML = ''; mediaGrid.innerHTML = '';
    
    folders.forEach(f => {
        const col = document.createElement('div');
        col.className = 'col-6 col-md-4 col-lg-3 col-xl-2';
        col.innerHTML = `
            <div class="card h-100 border-0 shadow-sm folder-card cursor-pointer" onclick="browseModalFolder(${f.id})">
                <div class="bg-light border-bottom rounded-top d-flex align-items-center justify-content-center py-4"><i class="fas fa-folder fa-3x text-warning"></i></div>
                <div class="card-body p-2 text-center"><h6 class="small fw-bold mb-0 text-truncate">${f.name}</h6></div>
            </div>`;
        folderGrid.appendChild(col);
    });

    images.forEach(img => {
        const col = document.createElement('div');
        col.className = 'col-6 col-md-4 col-lg-3 col-xl-2';
        col.innerHTML = `
            <div class="card h-100 border-0 shadow-sm selection-card cursor-pointer" onclick="addImage('${img.url}')">
                <div class="ratio ratio-16x9 bg-light border-bottom rounded-top overflow-hidden">
                    <img src="${img.url}" class="media-cover" style="object-fit: cover; width: 100%; height: 100%;">
                </div>
                <div class="card-body p-2 bg-white text-center"><div class="small fw-bold text-truncate">${img.name}</div></div>
            </div>`;
        mediaGrid.appendChild(col);
    });
}

function renderModalList(folders, images) {
    const tbody = document.getElementById('modalMediaListBody');
    let html = '';
    folders.forEach(f => {
        html += `<tr class="cursor-pointer" onclick="browseModalFolder(${f.id})">
            <td><i class="fas fa-folder text-warning fa-lg"></i></td>
            <td><strong>${f.name}</strong></td><td class="d-none d-md-table-cell">-</td><td class="text-end">-</td></tr>`;
    });
    images.forEach(img => {
        html += `<tr class="cursor-pointer" onclick="addImage('${img.url}')">
            <td><img src="${img.url}" style="width: 40px; height: 40px; object-fit: cover;" class="rounded border"></td>
            <td><div class="text-truncate" style="max-width: 200px;">${img.name}</div></td>
            <td class="d-none d-md-table-cell"><span class="badge bg-light text-dark border">${img.user || '-'}</span></td>
            <td class="text-end text-muted small">${img.date || '-'}</td></tr>`;
    });
    tbody.innerHTML = html;
}

function goBackModal() { browseModalFolder(modalParentFolderId); }

function openMediaLibrary() { 
    if(!isReplacingImage) document.getElementById('mediaLibraryModalTitle').innerHTML = '<i class="fas fa-images text-primary me-2"></i>Library';
    new bootstrap.Modal(document.getElementById('mediaLibraryModal')).show(); 
    browseModalFolder(null); 
}

function handleFileSelect(input) {
    const counter = document.getElementById('fileCount');
    if (!input.files || input.files.length === 0) return counter.innerText = 0;
    counter.innerText = input.files.length;
}

async function handleModalAsyncUpload(input) {
    if (!input.files || !input.files.length) return;
    try {
        const file = input.files[0];
        const formData = new FormData();
        formData.append('file', file);

        const progress = document.getElementById('uploadProgressContainer');
        const bar = document.getElementById('uploadProgressBar');
        const pct = document.getElementById('uploadPercent');
        
        progress.classList.remove('d-none'); bar.style.width = '0%';

        const xhr = new XMLHttpRequest();
        xhr.open('POST', `/api/templates/${TEMPLATE_ID}/upload_async`);
        xhr.upload.onprogress = (e) => {
            if (e.lengthComputable) {
                const p = Math.round((e.loaded / e.total) * 100);
                bar.style.width = p + '%'; pct.innerText = p + '%';
            }
        };
        xhr.onload = () => {
            const res = JSON.parse(xhr.responseText);
            progress.classList.add('d-none');
            if (res.status === 'success') {
                addImage(res.url); input.value = null; document.getElementById('fileCount').innerText = '0';
                document.querySelector('[data-bs-target="#tabBrowse"]').click();
            } else alert("Upload failed: " + res.message);
        };
        xhr.send(formData);
    } catch (error) {}
}

// ==========================================
// 3. IMAGE INSERTION & REPLACEMENT
// ==========================================

function triggerReplaceImage() {
    const obj = canvas.getActiveObject();
    if (!obj || obj.type !== 'image') return;
    
    isReplacingImage = true;
    document.getElementById('mediaLibraryModalTitle').innerHTML = '<i class="fas fa-exchange-alt text-primary me-2"></i>Replace Image';
    openMediaLibrary();
}

function addImage(url) {
    if (!url) return;
    try {
        const modal = bootstrap.Modal.getInstance(document.getElementById('mediaLibraryModal'));
        if (modal) modal.hide();
        const safeUrl = url.includes('?') ? url : `${url}?cb=${Date.now()}`;
        
        fabric.Image.fromURL(safeUrl, (img) => {
            if (!img) return alert("Image load failed. Ensure CORS origin allows localhost.");
            
            if (isReplacingImage) {
                const oldObj = canvas.getActiveObject();
                if (oldObj && oldObj.type === 'image') {
                    img.set({
                        left: oldObj.left, top: oldObj.top,
                        scaleX: (oldObj.width * oldObj.scaleX) / img.width,
                        scaleY: (oldObj.height * oldObj.scaleY) / img.height,
                        angle: oldObj.angle, originX: oldObj.originX, originY: oldObj.originY,
                        clipPath: oldObj.clipPath, opacity: oldObj.opacity, shadow: oldObj.shadow
                    });
                    const idx = canvas.getObjects().indexOf(oldObj);
                    canvas.insertAt(img, idx, false);
                    canvas.remove(oldObj);
                    canvas.setActiveObject(img);
                }
                isReplacingImage = false;
            } else {
                img.scaleToWidth(TEMPLATE_WIDTH * 0.3);
                img.set({ left: TEMPLATE_WIDTH / 2, top: TEMPLATE_HEIGHT / 2, originX: 'center', originY: 'center' });
                canvas.add(img); canvas.setActiveObject(img); 
            }
            canvas.requestRenderAll(); saveHistory(); renderLayersPanel();
        }, { crossOrigin: 'anonymous' });
    } catch (error) { isReplacingImage = false; }
}

// ==========================================
// 4. FONTS & TEXT ENGINE
// ==========================================

async function loadCustomFonts() {
    try {
        const res = await fetch('/api/templates/fonts');
        if (!res.ok) return;
        const data = await res.json();
        
        document.querySelectorAll('#customFontGroup').forEach(grp => grp.innerHTML = '');
        
        data.fonts.forEach(f => {
            const rawName = f.name.split('.')[0];
            const fontName = 'CustomFont_' + rawName.replace(/[^a-zA-Z0-9]/g, '');
            
            if (!document.getElementById(`style_${fontName}`)) {
                const newStyle = document.createElement('style');
                newStyle.id = `style_${fontName}`;
                newStyle.appendChild(document.createTextNode(`@font-face { font-family: '${fontName}'; src: url('${f.url}'); }`));
                document.head.appendChild(newStyle);
            }
            
            document.querySelectorAll('#customFontGroup').forEach(grp => {
                const opt = document.createElement('option');
                opt.value = fontName; opt.innerText = rawName;
                grp.appendChild(opt);
            });
        });
    } catch(e) {}
}

async function handleFontUpload(input) {
    if (!input.files || input.files.length === 0) return;
    const formData = new FormData();
    formData.append('file', input.files[0]);
    try {
        const btn = input.previousElementSibling;
        const oldHtml = btn.innerHTML;
        btn.innerHTML = '<i class="fas fa-spinner fa-spin"></i>'; btn.disabled = true;

        const res = await fetch(`/api/templates/upload_font`, { method: 'POST', body: formData });
        const data = await res.json();
        
        btn.innerHTML = oldHtml; btn.disabled = false; input.value = null;

        if (data.status === 'success') { await loadCustomFonts(); alert("Font uploaded!"); }
        else alert("Upload failed: " + data.message);
    } catch(e) {}
}

function toggleTextWeight() {
    const obj = canvas.getActiveObject();
    if (!obj || !(obj.type === 'i-text' || obj.type === 'text')) return;
    const isBold = obj.fontWeight === 'bold';
    obj.set('fontWeight', isBold ? 'normal' : 'bold');
    
    document.querySelectorAll('#btnBold').forEach(b => b.classList.toggle('active', !isBold));
    canvas.requestRenderAll(); saveHistory();
}

function toggleTextStyle() {
    const obj = canvas.getActiveObject();
    if (!obj || !(obj.type === 'i-text' || obj.type === 'text')) return;
    const isItalic = obj.fontStyle === 'italic';
    obj.set('fontStyle', isItalic ? 'normal' : 'italic');
    
    document.querySelectorAll('#btnItalic').forEach(b => b.classList.toggle('active', !isItalic));
    canvas.requestRenderAll(); saveHistory();
}

// ==========================================
// 5. PROPERTY SYNC & ALIGNMENT
// ==========================================

function updateStyle(property, value) {
    try {
        const obj = canvas.getActiveObject();
        if (!obj) return;
        
        if (property === 'text') obj.set('text', value); else obj.set(property, value);
        
        if (property === 'fontFamily') {
            document.fonts.load(`1em "${value}"`).then(() => { canvas.requestRenderAll(); saveHistory(); }).catch(() => { canvas.requestRenderAll(); saveHistory(); });
        } else {
            canvas.requestRenderAll(); 
            if (property !== 'text') saveHistory();
        }
    } catch (error) {}
}

function updateSize(prop, val) {
    try {
        const obj = canvas.getActiveObject();
        if(!obj) return;
        
        const isLockedList = document.querySelectorAll('#propLockRatio');
        let isLocked = false;
        isLockedList.forEach(el => { if(el.checked) isLocked = true; });
        
        if(prop === 'width') {
            const newScaleX = val / obj.width;
            if (isLocked) obj.set({ scaleX: newScaleX, scaleY: newScaleX * (obj.scaleY / obj.scaleX) });
            else obj.set({ scaleX: newScaleX });
        } else if(prop === 'height') {
            const newScaleY = val / obj.height;
            if (isLocked) obj.set({ scaleY: newScaleY, scaleX: newScaleY * (obj.scaleX / obj.scaleY) });
            else obj.set({ scaleY: newScaleY });
        }
        
        obj.setCoords(); canvas.requestRenderAll(); saveHistory(); updateDimensionsUI(obj);
    } catch(e) {}
}

function updateShadow() {
    try {
        const obj = canvas.getActiveObject();
        if(!obj) return;
        
        const cont = window.innerWidth <= 768 ? document.getElementById('mobilePropsContent') : document.getElementById('desktopPropsContent');
        const color = cont.querySelector('#propShadowColor').value;
        const blur = parseFloat(cont.querySelector('#propShadowBlur').value) || 0;
        const ox = parseFloat(cont.querySelector('#propShadowOffsetX').value) || 0;
        const oy = parseFloat(cont.querySelector('#propShadowOffsetY').value) || 0;
        
        if (blur === 0 && ox === 0 && oy === 0) obj.set('shadow', null);
        else obj.set('shadow', new fabric.Shadow({ color: color, blur: blur, offsetX: ox, offsetY: oy }));
        
        canvas.requestRenderAll(); saveHistory();
    } catch(e){}
}

function updateDimensionsUI(obj) {
    document.querySelectorAll('#propX').forEach(el => el.value = Math.round(obj.left));
    document.querySelectorAll('#propY').forEach(el => el.value = Math.round(obj.top));
    document.querySelectorAll('#propWidth').forEach(el => el.value = Math.round(obj.width * obj.scaleX));
    document.querySelectorAll('#propHeight').forEach(el => el.value = Math.round(obj.height * obj.scaleY));
}

function alignLayer(pos) {
    const obj = canvas.getActiveObject();
    if(!obj) return;
    obj.set({ originX: 'center', originY: 'center' });
    if(pos === 'center-h') obj.set({ left: TEMPLATE_WIDTH / 2 });
    else if(pos === 'center-v') obj.set({ top: TEMPLATE_HEIGHT / 2 });
    else if(pos === 'left') obj.set({ left: (obj.getScaledWidth() / 2) });
    else if(pos === 'right') obj.set({ left: TEMPLATE_WIDTH - (obj.getScaledWidth() / 2) });
    else if(pos === 'top') obj.set({ top: (obj.getScaledHeight() / 2) });
    else if(pos === 'bottom') obj.set({ top: TEMPLATE_HEIGHT - (obj.getScaledHeight() / 2) });
    obj.setCoords(); canvas.requestRenderAll(); saveHistory(); updateDimensionsUI(obj);
}

function rgba2hex(orig) {
    let rgb = orig.replace(/\s/g, '').match(/^rgba?\((\d+),(\d+),(\d+),?([^,\s)]+)?/i);
    let hex = rgb ? (rgb[1] | 1 << 8).toString(16).slice(1) + (rgb[2] | 1 << 8).toString(16).slice(1) + (rgb[3] | 1 << 8).toString(16).slice(1) : orig;
    return (hex.startsWith('#') ? hex : '#' + hex).substring(0,7);
}

function onObjectSelected(e) {
    try {
        const obj = e.selected[0];
        if (!obj || obj.isVectorHandle) return;

        document.querySelectorAll('#noSelectionMsg').forEach(el => el.classList.add('d-none'));
        document.querySelectorAll('#propsForm').forEach(el => el.classList.remove('d-none'));
        
        updateDimensionsUI(obj);
        
        document.querySelectorAll('#propZIndex').forEach(el => el.value = canvas.getObjects().indexOf(obj));
        
        const isImg = (obj.type === 'image' && obj.qrData === undefined);
        const isText = (obj.type === 'i-text' || obj.type === 'text');
        const isQR = (obj.qrData !== undefined);
        
        document.querySelectorAll('#imageAccordion').forEach(el => el.classList.toggle('d-none', !isImg));
        document.querySelectorAll('#textAccordion').forEach(el => el.classList.toggle('d-none', !isText));
        document.querySelectorAll('#qrAccordion').forEach(el => el.classList.toggle('d-none', !isQR));
        document.querySelectorAll('#fillSection, #gradientSection').forEach(el => el.classList.toggle('d-none', isImg));

        const hasMask = !!obj.clipPath;
        document.querySelectorAll('#maskControls').forEach(el => el.classList.toggle('d-none', !hasMask));
        
        if (hasMask) {
            const m = obj.maskEditMode || 'both';
            document.querySelectorAll(`#maskModeBoth`).forEach(el => el.checked = (m === 'both'));
            document.querySelectorAll(`#maskModeImage`).forEach(el => el.checked = (m === 'image'));
            document.querySelectorAll(`#maskModeMask`).forEach(el => el.checked = (m === 'mask'));
            
            if (m === 'mask') {
                obj.lockMovementX = true; obj.lockMovementY = true;
            } else {
                obj.lockMovementX = false; obj.lockMovementY = false;
            }
        } else {
            obj.lockMovementX = false; obj.lockMovementY = false;
        }

        if(isQR) document.querySelectorAll('#propQrData').forEach(el => el.value = obj.qrData);

        if(isText) { 
            document.querySelectorAll('#propTextContent').forEach(el => el.value = obj.text);
            document.querySelectorAll('#propFontSize').forEach(el => el.value = obj.fontSize);
            document.querySelectorAll('#propFontFamily').forEach(el => el.value = obj.fontFamily || 'Arial');
            document.querySelectorAll('#btnBold').forEach(b => b.classList.toggle('active', obj.fontWeight === 'bold'));
            document.querySelectorAll('#btnItalic').forEach(b => b.classList.toggle('active', obj.fontStyle === 'italic'));
        }

        if(!isImg) {
            const isTrans = (obj.fill === 'transparent' || !obj.fill);
            document.querySelectorAll('#propNoFill').forEach(el => el.checked = isTrans);
            document.querySelectorAll('#propFill').forEach(el => {
                el.disabled = isTrans;
                if(!isTrans && typeof obj.fill === 'string') el.value = obj.fill;
            });
        }
        
        document.querySelectorAll('#propStroke').forEach(el => el.value = obj.stroke || '#000000');
        document.querySelectorAll('#propOpacity').forEach(el => el.value = obj.opacity || 1);
        document.querySelectorAll('#propStrokeWidth').forEach(el => el.value = obj.strokeWidth || 0);
        
        if (obj.shadow) {
            document.querySelectorAll('#propShadowColor').forEach(el => el.value = rgba2hex(obj.shadow.color || '#000000'));
            document.querySelectorAll('#propShadowBlur').forEach(el => el.value = obj.shadow.blur || 0);
            document.querySelectorAll('#propShadowOffsetX').forEach(el => el.value = obj.shadow.offsetX || 0);
            document.querySelectorAll('#propShadowOffsetY').forEach(el => el.value = obj.shadow.offsetY || 0);
        } else {
            document.querySelectorAll('#propShadowColor').forEach(el => el.value = '#000000');
            document.querySelectorAll('#propShadowBlur, #propShadowOffsetX, #propShadowOffsetY').forEach(el => el.value = 0);
        }
        
        if (obj.isCustomVector) spawnVectorHandles(obj);
        renderLayersPanel(); 
    } catch (error) {}
}

// ==========================================
// 6. SHAPES, MASKING & MISC
// ==========================================

function addText() {
    const text = new fabric.IText('Double-click to type', { left: TEMPLATE_WIDTH/2, top: TEMPLATE_HEIGHT/2, originX: 'center', originY: 'center', fontFamily: 'Arial', fill: '#000', fontSize: 60 });
    canvas.add(text); canvas.setActiveObject(text);
}

function addShape(type) {
    let s; const p = { left: TEMPLATE_WIDTH/2, top: TEMPLATE_HEIGHT/2, originX: 'center', originY: 'center', fill: '#3b82f6' };
    if (type === 'rect') s = new fabric.Rect({ ...p, width: 200, height: 200 });
    else if (type === 'circle') s = new fabric.Circle({ ...p, radius: 100 });
    else if (type === 'triangle') s = new fabric.Triangle({ ...p, width: 200, height: 200 });
    else if (type === 'line') s = new fabric.Line([0,0,200,0], { ...p, stroke: '#000', strokeWidth: 5 });
    if(s) { canvas.add(s); canvas.setActiveObject(s); }
}

function addQRCode() {
    const d = "https://signageos.com"; const u = `https://api.qrserver.com/v1/create-qr-code/?size=500x500&data=${encodeURIComponent(d)}`;
    fabric.Image.fromURL(u, (img) => {
        if(!img) return;
        img.scaleToWidth(200); img.set({ left: TEMPLATE_WIDTH/2, top: TEMPLATE_HEIGHT/2, originX: 'center', originY: 'center', qrData: d });
        canvas.add(img); canvas.setActiveObject(img); saveHistory();
    }, { crossOrigin: 'anonymous' });
}

function updateQRData(v) {
    const o = canvas.getActiveObject();
    if (o && o.qrData !== undefined) {
        o.qrData = v;
        o.setSrc(`https://api.qrserver.com/v1/create-qr-code/?size=500x500&data=${encodeURIComponent(v)}`, () => canvas.requestRenderAll(), { crossOrigin: 'anonymous' });
    }
}

// ---- TRUE RELATIVE MASKING ----
function applyMask() {
    const sel = canvas.getActiveObject();
    if (!sel || sel.type !== 'activeSelection' || sel.size() !== 2) return alert("Select exactly 2 layers. The Top layer will mask the Bottom.");
    
    const objects = sel.getObjects(); 
    const target = objects[0]; 
    const mask = objects[1];
    
    canvas.discardActiveObject(); 
    
    mask.clone((cloned) => {
        let targetCenter = target.getCenterPoint();
        let maskCenter = mask.getCenterPoint();
        
        let dx = maskCenter.x - targetCenter.x;
        let dy = maskCenter.y - targetCenter.y;
        
        let rad = -fabric.util.degreesToRadians(target.angle);
        let cos = Math.cos(rad);
        let sin = Math.sin(rad);
        
        let relX = (dx * cos - dy * sin) / target.scaleX;
        let relY = (dx * sin + dy * cos) / target.scaleY;

        cloned.set({
            left: relX,
            top: relY,
            originX: 'center',
            originY: 'center',
            scaleX: mask.scaleX / target.scaleX,
            scaleY: mask.scaleY / target.scaleY,
            angle: mask.angle - target.angle,
            absolutePositioned: false
        });
        
        target.set('clipPath', cloned);
        target.originalMaskData = mask.toJSON(['qrData', 'isCustomVector', 'customNodes', 'isClosed']);
        target.maskEditMode = 'both';
        
        canvas.remove(mask);
        canvas.setActiveObject(target);
        canvas.requestRenderAll(); 
        saveHistory();
        renderLayersPanel();
    }, ['qrData', 'isCustomVector', 'customNodes', 'isClosed']);
}

// ---- MASK EDITING LOGIC ----
function setClipPathAbsolute(obj, makeAbsolute) {
    if (!obj.clipPath || obj.clipPath.absolutePositioned === makeAbsolute) return;

    if (makeAbsolute) {
        const matrix = obj.calcTransformMatrix();
        const absCenter = fabric.util.transformPoint({x: obj.clipPath.left, y: obj.clipPath.top}, matrix);
        obj.clipPath.set({
            left: absCenter.x, top: absCenter.y,
            scaleX: obj.clipPath.scaleX * obj.scaleX, scaleY: obj.clipPath.scaleY * obj.scaleY,
            angle: obj.angle + obj.clipPath.angle, absolutePositioned: true
        });
    } else {
        const targetCenter = obj.getCenterPoint();
        const maskCenter = new fabric.Point(obj.clipPath.left, obj.clipPath.top);
        let dx = maskCenter.x - targetCenter.x; let dy = maskCenter.y - targetCenter.y;
        let rad = -fabric.util.degreesToRadians(obj.angle);
        let cos = Math.cos(rad); let sin = Math.sin(rad);
        let relX = (dx * cos - dy * sin) / obj.scaleX; let relY = (dx * sin + dy * cos) / obj.scaleY;

        obj.clipPath.set({
            left: relX, top: relY,
            scaleX: obj.clipPath.scaleX / obj.scaleX, scaleY: obj.clipPath.scaleY / obj.scaleY,
            angle: obj.clipPath.angle - obj.angle, absolutePositioned: false
        });
    }
}

function setMaskMode(mode) {
    const obj = canvas.getActiveObject();
    if (!obj || !obj.clipPath) return;
    
    obj.maskEditMode = mode;
    if (mode === 'both') setClipPathAbsolute(obj, false);
    else setClipPathAbsolute(obj, true);
    
    if (mode === 'mask') { obj.lockMovementX = true; obj.lockMovementY = true; }
    else { obj.lockMovementX = false; obj.lockMovementY = false; }
    
    canvas.requestRenderAll();
    saveHistory();
}

function unmaskSelected() {
    const target = canvas.getActiveObject();
    if (target && target.clipPath && target.originalMaskData) {
        setClipPathAbsolute(target, true);
        
        fabric.util.enlivenObjects([target.originalMaskData], (objects) => {
            const restoredMask = objects[0];
            restoredMask.set({
                left: target.clipPath.left, top: target.clipPath.top,
                scaleX: target.clipPath.scaleX, scaleY: target.clipPath.scaleY,
                angle: target.clipPath.angle
            });
            
            target.set('clipPath', null);
            delete target.originalMaskData;
            delete target.maskEditMode;
            target.lockMovementX = false;
            target.lockMovementY = false;
            
            canvas.add(restoredMask);
            document.querySelectorAll('#maskControls').forEach(el => el.classList.add('d-none'));
            canvas.requestRenderAll(); saveHistory(); renderLayersPanel();
        });
    }
}

function setZoom(val) {
    zoomLevel = Math.max(0.1, Math.min(val, 3));
    document.querySelectorAll('#zoomSlider').forEach(s => s.value = zoomLevel);
    canvas.setZoom(zoomLevel); canvas.setWidth(TEMPLATE_WIDTH * zoomLevel); canvas.setHeight(TEMPLATE_HEIGHT * zoomLevel);
}

function fitCanvasToScreen() {
    const w = document.getElementById('canvasWrapper');
    setZoom(Math.min((w.clientWidth-60)/TEMPLATE_WIDTH, (w.clientHeight-60)/TEMPLATE_HEIGHT, 1));
}

// ==========================================
// 7. VECTOR ENGINE
// ==========================================

function setVectorMode(mode) {
    if (vectorMode === 'pen' && mode !== 'pen' && drawingNodes.length > 0) finishPenPath();
    vectorMode = mode;
    
    const btnSelect = document.getElementById('btnSelectTool');
    if (btnSelect) btnSelect.classList.toggle('active', mode === 'select');
    
    const mainPenBtn = document.getElementById('mainPenBtn');
    if (mainPenBtn) mainPenBtn.classList.toggle('active', ['pen', 'direct', 'add', 'delete'].includes(mode));
    
    canvas.selection = (mode === 'select');
    const isInteractive = ['select', 'direct', 'add', 'delete'].includes(mode);
    
    canvas.getObjects().forEach(obj => {
        obj.evented = isInteractive;
        obj.selectable = (mode === 'select');
    });

    const obj = canvas.getActiveObject();
    if (obj && obj.isCustomVector) {
        const isStandard = mode === 'select';
        obj.set({
            lockMovementX: !isStandard, lockMovementY: !isStandard,
            lockScalingX: !isStandard, lockScalingY: !isStandard, lockRotation: !isStandard,
            hasControls: isStandard, selectable: true, evented: true
        });
        spawnVectorHandles(obj); 
    } else if (!obj) {
        clearVectorHandles();
    }
    
    if (mode === 'pen') canvas.defaultCursor = 'crosshair';
    else if (mode === 'direct') canvas.defaultCursor = 'cell';
    else if (mode === 'add') canvas.defaultCursor = 'copy';
    else if (mode === 'delete') canvas.defaultCursor = 'no-drop';
    else canvas.defaultCursor = 'default';

    canvas.requestRenderAll();
}

function renderDrawnPath(previewCursor = null) {
    if (drawingNodes.length === 0) return;
    let pathStr = `M ${drawingNodes[0].x} ${drawingNodes[0].y} `;
    for (let i = 1; i < drawingNodes.length; i++) {
        let prev = drawingNodes[i-1]; let curr = drawingNodes[i];
        pathStr += `C ${prev.h2.x} ${prev.h2.y}, ${curr.h1.x} ${curr.h1.y}, ${curr.x} ${curr.y} `;
    }
    if (previewCursor) {
        let last = drawingNodes[drawingNodes.length - 1];
        pathStr += `C ${last.h2.x} ${last.h2.y}, ${previewCursor.x} ${previewCursor.y}, ${previewCursor.x} ${previewCursor.y} `;
    }
    if (activeDrawPath) canvas.remove(activeDrawPath);
    activeDrawPath = new fabric.Path(pathStr, { fill: 'transparent', stroke: '#0d6efd', strokeWidth: 2, selectable: false, evented: false, isTempLine: true });
    canvas.add(activeDrawPath); canvas.requestRenderAll();
}

function checkSnap(ptr) {
    if (drawingNodes.length < 2) return false;
    const start = drawingNodes[0]; const dist = Math.hypot(ptr.x - start.x, ptr.y - start.y);
    return dist < 15 / zoomLevel;
}

function handleMouseDown(opt) {
    if (isSpaceDown || (opt.target && opt.target.isVectorHandle)) return;

    const ptr = canvas.getPointer(opt.e);
    if (vectorMode === 'pen') {
        if (checkSnap(ptr)) return finishPenPath(true);
        const node = { x: ptr.x, y: ptr.y, h1: {x: ptr.x, y: ptr.y}, h2: {x: ptr.x, y: ptr.y} };
        drawingNodes.push(node); isDraggingHandle = true; renderDrawnPath();
    } else if (vectorMode === 'add') {
        const obj = canvas.getActiveObject();
        if(obj && obj.isCustomVector) {
            const invMatrix = fabric.util.invertTransform(obj.calcTransformMatrix());
            const localPtr = fabric.util.transformPoint({x: ptr.x, y: ptr.y}, invMatrix);
            const nodeX = localPtr.x + obj.pathOffset.x; const nodeY = localPtr.y + obj.pathOffset.y;
            obj.customNodes.push({ x: nodeX, y: nodeY, h1: {x: nodeX, y: nodeY}, h2: {x: nodeX, y: nodeY} });
            rebuildPathFromNodes(obj); spawnVectorHandles(obj); saveHistory();
        }
    }
}

function handleMouseMove(opt) {
    if (isSpaceDown) return;
    const ptr = canvas.getPointer(opt.e);
    if (vectorMode === 'pen') {
        if (isDraggingHandle && drawingNodes.length > 0) {
            let curr = drawingNodes[drawingNodes.length - 1];
            curr.h2 = { x: ptr.x, y: ptr.y }; curr.h1 = { x: curr.x - (ptr.x - curr.x), y: curr.y - (ptr.y - curr.y) };
            renderDrawnPath();
        } else if (drawingNodes.length > 0) {
            if (checkSnap(ptr)) {
                if (!snapIndicator) {
                    snapIndicator = new fabric.Circle({ left: drawingNodes[0].x, top: drawingNodes[0].y, radius: 8, originX: 'center', originY: 'center', fill: 'transparent', stroke: '#ff0000', strokeWidth: 2, selectable: false, evented: false, isTempLine: true });
                    canvas.add(snapIndicator);
                }
            } else if (snapIndicator) { canvas.remove(snapIndicator); snapIndicator = null; }
            renderDrawnPath(ptr);
        }
    }
}

function handleMouseUp(opt) { if (vectorMode === 'pen') isDraggingHandle = false; }
function handleDoubleClick() { if (vectorMode === 'pen') finishPenPath(false); }

function finishPenPath(closed = false) {
    if (drawingNodes.length > 1) {
        let pathStr = `M ${drawingNodes[0].x} ${drawingNodes[0].y} `;
        for (let i = 1; i < drawingNodes.length; i++) {
            let prev = drawingNodes[i-1]; let curr = drawingNodes[i];
            pathStr += `C ${prev.h2.x} ${prev.h2.y}, ${curr.h1.x} ${curr.h1.y}, ${curr.x} ${curr.y} `;
        }
        if (closed) {
            let prev = drawingNodes[drawingNodes.length-1]; let curr = drawingNodes[0];
            pathStr += `C ${prev.h2.x} ${prev.h2.y}, ${curr.h1.x} ${curr.h1.y}, ${curr.x} ${curr.y} Z`;
        }
        const finalPath = new fabric.Path(pathStr, { fill: closed ? '#e0ebff' : 'transparent', stroke: '#000000', strokeWidth: 3, isCustomVector: true, customNodes: JSON.parse(JSON.stringify(drawingNodes)), isClosed: closed });
        finalPath.set({ left: finalPath.left, top: finalPath.top });
        canvas.add(finalPath); canvas.setActiveObject(finalPath); saveHistory(); renderLayersPanel();
    }
    if (activeDrawPath) canvas.remove(activeDrawPath);
    if (snapIndicator) canvas.remove(snapIndicator);
    drawingNodes = []; activeDrawPath = null; snapIndicator = null;
    canvas.requestRenderAll(); setVectorMode('select');
}

function clearVectorHandles() { vectorHandles.forEach(h => canvas.remove(h)); vectorHandles = []; }

function rebuildPathInPlace(obj) {
    if(!obj.customNodes || obj.customNodes.length < 2) return;
    let nodes = obj.customNodes; let path = [];
    path.push(['M', nodes[0].x, nodes[0].y]);
    for (let i = 1; i < nodes.length; i++) path.push(['C', nodes[i-1].h2.x, nodes[i-1].h2.y, nodes[i].h1.x, nodes[i].h1.y, nodes[i].x, nodes[i].y]);
    if (obj.isClosed) { path.push(['C', nodes[nodes.length-1].h2.x, nodes[nodes.length-1].h2.y, nodes[0].h1.x, nodes[0].h1.y, nodes[0].x, nodes[0].y]); path.push(['Z']); }
    obj.path = path; canvas.requestRenderAll();
}

function rebuildPathFromNodes(obj) {
    let nodes = obj.customNodes; if(!nodes || nodes.length < 2) return;
    let pathStr = `M ${nodes[0].x} ${nodes[0].y} `;
    for (let i = 1; i < nodes.length; i++) {
        let prev = nodes[i-1]; let curr = nodes[i];
        pathStr += `C ${prev.h2.x} ${prev.h2.y}, ${curr.h1.x} ${curr.h1.y}, ${curr.x} ${curr.y} `;
    }
    if(obj.isClosed) {
        let prev = nodes[nodes.length-1]; let curr = nodes[0];
        pathStr += `C ${prev.h2.x} ${prev.h2.y}, ${curr.h1.x} ${curr.h1.y}, ${curr.x} ${curr.y} Z`;
    }
    const newPath = new fabric.Path(pathStr);
    obj.set({ path: newPath.path, width: newPath.width, height: newPath.height, pathOffset: newPath.pathOffset });
    obj.setCoords(); canvas.requestRenderAll();
}

function spawnVectorHandles(obj) {
    clearVectorHandles();
    if (!obj.customNodes || vectorMode === 'select') return;
    const matrix = obj.calcTransformMatrix();

    obj.customNodes.forEach((node, index) => {
        const anchorPt = fabric.util.transformPoint({x: node.x - obj.pathOffset.x, y: node.y - obj.pathOffset.y}, matrix);
        let cursorHover = 'default';
        if (vectorMode === 'delete') cursorHover = 'pointer'; else if (vectorMode === 'direct') cursorHover = 'move';

        const anchor = new fabric.Circle({
            left: anchorPt.x, top: anchorPt.y, radius: 6, fill: '#fff', stroke: '#0d6efd', strokeWidth: 2,
            originX: 'center', originY: 'center', hasControls: false, hasBorders: false, isVectorHandle: true,
            lockMovementX: vectorMode !== 'direct', lockMovementY: vectorMode !== 'direct', selectable: true, hoverCursor: cursorHover
        });

        anchor.on('mousedown', () => {
            if (vectorMode === 'delete') { obj.customNodes.splice(index, 1); rebuildPathFromNodes(obj); spawnVectorHandles(obj); saveHistory(); }
        });

        anchor.on('moving', () => {
            if(vectorMode !== 'direct') return;
            const invMatrix = fabric.util.invertTransform(obj.calcTransformMatrix());
            const localPtr = fabric.util.transformPoint({x: anchor.left, y: anchor.top}, invMatrix);
            const dx = (localPtr.x + obj.pathOffset.x) - node.x; const dy = (localPtr.y + obj.pathOffset.y) - node.y;
            node.x += dx; node.y += dy; node.h1.x += dx; node.h1.y += dy; node.h2.x += dx; node.h2.y += dy;
            rebuildPathInPlace(obj);
        });
        
        anchor.on('modified', () => { rebuildPathFromNodes(obj); spawnVectorHandles(obj); saveHistory(); });
        canvas.add(anchor); vectorHandles.push(anchor);
    });
}

// ==========================================
// 8. HISTORY & HOTKEYS
// ==========================================

function setupPanning() {
    const w = document.getElementById('canvasWrapper');
    document.addEventListener('keydown', (e) => { 
        if (e.code === 'Space' && e.target.tagName !== 'INPUT' && e.target.tagName !== 'TEXTAREA') { 
            e.preventDefault(); isSpaceDown = true; w.classList.add('is-panning'); canvas.selection = false; 
        }
    });
    document.addEventListener('keyup', (e) => { 
        if (e.code === 'Space') { isSpaceDown = false; w.classList.remove('is-panning'); canvas.selection = (vectorMode === 'select'); }
    });
    w.addEventListener('mousedown', (e) => { if (isSpaceDown) { isPanning = true; lastClientX = e.clientX; lastClientY = e.clientY; }});
    window.addEventListener('mousemove', (e) => { 
        if (isPanning && isSpaceDown) { 
            w.scrollLeft -= (e.clientX - lastClientX); w.scrollTop -= (e.clientY - lastClientY); 
            lastClientX = e.clientX; lastClientY = e.clientY; 
        }
    });
    window.addEventListener('mouseup', () => isPanning = false);
}

function setupKeyboardShortcuts() {
    document.addEventListener('keydown', (e) => {
        if(e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA') return;
        if (e.key === 'Delete' || e.key === 'Backspace') deleteSelected();
        if (e.key === 'p' || e.key === 'P') setVectorMode(vectorMode === 'pen' ? 'select' : 'pen');
        if (e.key === 'v' || e.key === 'V') setVectorMode('select');
        if (e.key === 'a' || e.key === 'A') setVectorMode('direct');
        if (e.ctrlKey || e.metaKey) {
            if (e.key === 'z') { e.preventDefault(); e.shiftKey ? redo() : undo(); }
            if (e.key === 'c') { e.preventDefault(); copySelected(); }
            if (e.key === 'v') { e.preventDefault(); pasteCopied(); }
            if (e.key === 's') { e.preventDefault(); document.getElementById('btnSaveTemplate').click(); }
        }
    });
}

function saveHistory(skipFlag = false) { 
    if (!isHistoryModifying) { 
        historyStack.push(JSON.stringify(canvas.toJSON(['qrData', 'isCustomVector', 'customNodes', 'isClosed', 'originalMaskData', 'maskEditMode']))); 
        redoStack = []; 
        if (!skipFlag) markUnsaved();
    } 
}
function undo() { 
    if (historyStack.length > 1) { isHistoryModifying = true; redoStack.push(historyStack.pop()); canvas.loadFromJSON(historyStack[historyStack.length - 1], () => { canvas.renderAll(); isHistoryModifying = false; renderLayersPanel(); markUnsaved(); }); } 
}
function redo() { 
    if (redoStack.length > 0) { isHistoryModifying = true; const n = redoStack.pop(); historyStack.push(n); canvas.loadFromJSON(n, () => { canvas.renderAll(); isHistoryModifying = false; renderLayersPanel(); markUnsaved(); }); } 
}

function copySelected() { const a = canvas.getActiveObject(); if (a) a.clone((c) => clipboard = c, ['qrData', 'isCustomVector', 'customNodes', 'isClosed', 'originalMaskData', 'maskEditMode']); }
function pasteCopied() { 
    if (clipboard) {
        clipboard.clone((cl) => { 
            canvas.discardActiveObject(); cl.set({ left: cl.left+50, top: cl.top+50 }); 
            if (cl.type === 'activeSelection') { cl.canvas = canvas; cl.forEachObject(o => canvas.add(o)); cl.setCoords(); } else canvas.add(cl); 
            canvas.setActiveObject(cl); saveHistory(); renderLayersPanel();
        }, ['qrData', 'isCustomVector', 'customNodes', 'isClosed', 'originalMaskData', 'maskEditMode']); 
    }
}

function onObjectMoved(e) {
    try {
        clearVectorHandles(); 
        updateDimensionsUI(e.target);
    } catch (error) {}
}

function toggleNoFill(isChecked) {
    try {
        const obj = canvas.getActiveObject();
        if(isChecked) { obj.set('fill', 'transparent'); document.querySelectorAll('#propFill').forEach(el=>el.disabled = true); } 
        else { obj.set('fill', document.querySelector('#desktopPropsContent #propFill').value); document.querySelectorAll('#propFill').forEach(el=>el.disabled = false); }
        canvas.requestRenderAll(); saveHistory();
    } catch (error) {}
}

function applyGradient() {
    try {
        const obj = canvas.getActiveObject(); if (!obj) return;
        const cont = window.innerWidth <= 768 ? document.getElementById('mobilePropsContent') : document.getElementById('desktopPropsContent');
        const s = cont.querySelector('#gradStart').value; const e = cont.querySelector('#gradEnd').value;
        const a = parseInt(cont.querySelector('#gradAngle').value) * (Math.PI / 180);
        const grad = new fabric.Gradient({ type: 'linear', gradientUnits: 'pixels', coords: { x1: 0, y1: 0, x2: Math.cos(a) * obj.width, y2: Math.sin(a) * obj.height }, colorStops: [{ offset: 0, color: s }, { offset: 1, color: e }] });
        obj.set('fill', grad); canvas.requestRenderAll(); saveHistory();
    } catch (error) {}
}

function onObjectDeselected() { 
    setTimeout(() => {
        const active = canvas.getActiveObject();
        if (!active || (!active.isCustomVector && !active.isVectorHandle)) {
            clearVectorHandles();
            document.querySelectorAll('#noSelectionMsg').forEach(el => el.classList.remove('d-none')); 
            document.querySelectorAll('#propsForm').forEach(el => el.classList.add('d-none')); 
        }
        renderLayersPanel(); 
    }, 10);
}

function deleteSelected() { 
    try { const obs = canvas.getActiveObjects(); if (obs.length) { canvas.discardActiveObject(); obs.forEach(o => canvas.remove(o)); clearVectorHandles(); saveHistory(); renderLayersPanel(); } } catch (error) {}
}

async function performTemplateSave() {
    const btn = document.getElementById('btnSaveTemplate'); const old = btn.innerHTML;
    btn.innerHTML = '<i class="fas fa-spinner fa-spin me-2"></i>Saving...'; btn.disabled = true;
    try {
        const res = await fetch(`/api/templates/save/${TEMPLATE_ID}`, { 
            method: 'POST', 
            headers: { 'Content-Type': 'application/json' }, 
            body: JSON.stringify({ 
                name: document.getElementById('templateName').value, 
                layout_json: canvas.toJSON(['qrData', 'isCustomVector', 'customNodes', 'isClosed', 'originalMaskData', 'maskEditMode']) 
            }) 
        });
        const data = await res.json();
        if (data.status === 'success') { 
            btn.innerHTML = '<i class="fas fa-check me-2"></i>Saved'; 
            hasUnsavedChanges = false; // System safety flag cleared
            setTimeout(() => { btn.innerHTML = old; btn.disabled = false; }, 2000); 
        } else throw new Error(data.message || "Unknown error");
    } catch (e) { alert('Save Error: ' + e.message); btn.innerHTML = old; btn.disabled = false; }
}

document.getElementById('btnSaveTemplate').addEventListener('click', async () => {
    const issues = getTemplateValidationIssues();
    if (issues.length > 0) {
        openValidationModal(issues, performTemplateSave);
        return;
    }
    await performTemplateSave();
});

document.getElementById('fixAllValidationBtn')?.addEventListener('click', () => {
    validationIssuesCache.forEach(issue => applyValidationFix(issue));
    canvas.requestRenderAll();
    saveHistory();
    renderLayersPanel();
    const remaining = getTemplateValidationIssues();
    if (remaining.length === 0) {
        const modal = bootstrap.Modal.getInstance(document.getElementById('templateValidationModal'));
        if (modal) modal.hide();
        return;
    }
    openValidationModal(remaining, pendingSaveAction);
});

document.getElementById('saveAnywayValidationBtn')?.addEventListener('click', async () => {
    const modal = bootstrap.Modal.getInstance(document.getElementById('templateValidationModal'));
    if (modal) modal.hide();
    if (pendingSaveAction) await pendingSaveAction();
});

