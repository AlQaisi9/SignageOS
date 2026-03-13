const musicSequenceManageRoot = document.getElementById('musicSequenceManageRoot');
const sequenceId = Number(musicSequenceManageRoot?.dataset?.sequenceId || 0);
const musicSequencesUrl = musicSequenceManageRoot?.dataset?.sequencesUrl || '/music-sequences';
const mediaMap = {};
document.querySelectorAll('.media-card[data-id]').forEach((card) => {
    const id = Number(card.dataset.id || 0);
    if (!id) return;
    mediaMap[id] = {
        id,
        name: (card.dataset.name || '').trim(),
        url: card.dataset.url || ''
    };
});

let selectedMediaId = null;
let editingItemElement = null;
let hasUnsavedChanges = false;
let isSaving = false;
const waveformCache = new Map();
const mediaDurationCache = new Map();
let activeTrackDuration = 0;
let stopTrackPreviewLoop = null;
let stopLibraryPreviewLoop = null;
let trackPreviewMode = null;
let trimPlayheadSec = 0;
let trimWaveSamples = [];
let trimWavePayload = { duration: 0, samples: [], leadingSilenceSec: 0, trailingSilenceSec: 0 };
let trimDragHandle = null;
let activeTrackTimeline = null;
let libraryPreviewMediaId = null;
let libraryPreviewWaveform = null;
let libraryPreviewDuration = 0;
let libraryPreviewTimeline = null;
let libraryPreviewRequestToken = 0;

const searchInput = document.getElementById('mediaSearch');
searchInput?.addEventListener('keyup', () => {
    const query = (searchInput.value || '').toLowerCase();
    document.querySelectorAll('.media-card').forEach(card => {
        card.style.display = (card.dataset.name || '').includes(query) ? '' : 'none';
    });
});

function formatNumber(value) {
    const num = parseFloat(value || 0);
    if (!Number.isFinite(num)) return '0';
    return num % 1 === 0 ? String(num.toFixed(0)) : String(num.toFixed(1));
}

function formatClock(value) {
    if (window.AudioWaveShared) return window.AudioWaveShared.formatClock(value);
    const safe = Math.max(0, Number(value) || 0);
    const mins = Math.floor(safe / 60);
    const secs = Math.floor(safe % 60);
    return `${mins}:${String(secs).padStart(2, '0')}`;
}

function escapeHtml(value) {
    return String(value || '')
        .replaceAll('&', '&amp;')
        .replaceAll('<', '&lt;')
        .replaceAll('>', '&gt;')
        .replaceAll('"', '&quot;')
        .replaceAll("'", '&#39;');
}

function formatDetails(item) {
    const start = formatNumber(item.start_offset_sec);
    const end = item.end_offset_sec === '' || item.end_offset_sec === null || item.end_offset_sec === undefined
        ? 'Full'
        : `${formatNumber(item.end_offset_sec)}s`;
    const fadeIn = formatNumber(item.fade_in_sec);
    const fadeOut = formatNumber(item.fade_out_sec);
    return `Start ${start}s | End ${end} | Fade ${fadeIn}s / ${fadeOut}s`;
}

function setTrackModalMode(isEdit) {
    document.getElementById('trackModalTitle').innerText = isEdit ? 'Update Track Settings' : 'Add Track Settings';
    document.getElementById('trackConfirmBtn').innerText = isEdit ? 'Update Track' : 'Add Track';
}

function openTrackSettings(mediaId, row = null) {
    selectedMediaId = mediaId;
    editingItemElement = row;
    setTrackModalMode(!!row);

    document.getElementById('trackStartOffset').value = row ? (row.dataset.startOffset || 0) : 0;
    document.getElementById('trackEndOffset').value = row ? (row.dataset.endOffset || '') : '';
    document.getElementById('trackFadeIn').value = row ? (row.dataset.fadeIn || 0) : 0;
    document.getElementById('trackFadeOut').value = row ? (row.dataset.fadeOut || 0) : 0;

    prepareWaveformEditor(mediaId, row);
    bootstrap.Modal.getOrCreateInstance(document.getElementById('trackSettingsModal')).show();
}

function clampNonNegative(value, fallback = 0) {
    const parsed = parseFloat(value);
    if (!Number.isFinite(parsed)) return fallback;
    return Math.max(parsed, 0);
}

function confirmTrackSettings() {
    if (!selectedMediaId || !mediaMap[selectedMediaId]) return;

    const timelineMax = activeTrackTimeline ? activeTrackTimeline.mediaDuration : activeTrackDuration;
    const startOffset = clampNonNegative(document.getElementById('trackStartOffset').value, 0);
    let endOffsetRaw = document.getElementById('trackEndOffset').value;
    let endOffset = endOffsetRaw === '' ? '' : clampNonNegative(endOffsetRaw, '');
    if (timelineMax > 0 && endOffset !== '' && endOffset >= (timelineMax - 0.05)) {
        endOffset = '';
    }
    if (endOffset !== '' && Number.isFinite(endOffset) && endOffset <= startOffset) {
        endOffset = '';
    }
    syncFadeInputConstraints();
    const trimDuration = getTrimDurationSec();
    let fadeIn = clampNonNegative(document.getElementById('trackFadeIn').value, 0);
    let fadeOut = clampNonNegative(document.getElementById('trackFadeOut').value, 0);
    if (trimDuration > 0) {
        fadeIn = Math.min(fadeIn, trimDuration);
        fadeOut = Math.min(fadeOut, trimDuration);
        if ((fadeIn + fadeOut) > trimDuration) {
            fadeOut = Math.max(0, trimDuration - fadeIn);
        }
    }

    const payload = {
        media_id: selectedMediaId,
        start_offset_sec: startOffset,
        end_offset_sec: endOffset,
        fade_in_sec: parseFloat(fadeIn.toFixed(3)),
        fade_out_sec: parseFloat(fadeOut.toFixed(3))
    };

    if (editingItemElement) {
        updateDraftItem(editingItemElement, payload);
    } else {
        appendDraftItem(payload);
    }

    bootstrap.Modal.getInstance(document.getElementById('trackSettingsModal')).hide();
    editingItemElement = null;
}

function appendDraftItem(item) {
    const list = document.getElementById('sequence-list');
    const emptyState = list.querySelector('.text-center.py-5.text-muted');
    if (emptyState) emptyState.remove();

    const mediaItem = mediaMap[item.media_id];
    if (!mediaItem) return;
    const safeMediaName = escapeHtml(mediaItem.name || '');

    const row = document.createElement('div');
    row.className = 'list-group-item d-flex align-items-center p-2 music-item';
    row.dataset.id = `draft-${Date.now()}-${Math.floor(Math.random() * 10000)}`;
    row.dataset.mediaId = String(item.media_id);
    row.dataset.startOffset = String(item.start_offset_sec);
    row.dataset.endOffset = item.end_offset_sec === '' ? '' : String(item.end_offset_sec);
    row.dataset.fadeIn = String(item.fade_in_sec);
    row.dataset.fadeOut = String(item.fade_out_sec);
    row.innerHTML = `
        <div class="me-3 text-muted cursor-move"><i class="fas fa-grip-vertical"></i></div>
        <div class="me-3 bg-white rounded border d-flex align-items-center justify-content-center" style="width: 60px; height: 40px;">
            <i class="fas fa-music text-primary"></i>
        </div>
        <div class="flex-grow-1" style="min-width: 0;">
            <h6 class="mb-0 text-truncate small fw-bold">${safeMediaName}</h6>
            <small class="text-muted details-text">${formatDetails(item)}</small>
        </div>
        <div class="d-flex flex-column ms-2">
            <button type="button" class="btn btn-link text-primary btn-sm p-0 edit-item-btn" title="Edit track settings">
                <i class="fas fa-pen"></i>
            </button>
            <button type="button" class="btn btn-link text-danger btn-sm p-0 remove-item-btn" title="Remove from draft">
                <i class="fas fa-times"></i>
            </button>
        </div>
    `;
    list.appendChild(row);
    updateItemCount();
    hasUnsavedChanges = true;
}

function updateDraftItem(row, item) {
    row.dataset.startOffset = String(item.start_offset_sec);
    row.dataset.endOffset = item.end_offset_sec === '' ? '' : String(item.end_offset_sec);
    row.dataset.fadeIn = String(item.fade_in_sec);
    row.dataset.fadeOut = String(item.fade_out_sec);

    const detailsEl = row.querySelector('.details-text');
    if (detailsEl) detailsEl.textContent = formatDetails(item);
    hasUnsavedChanges = true;
}

function updateItemCount() {
    document.getElementById('itemCount').innerText = document.querySelectorAll('.music-item').length;
}

function serializeDraftItems() {
    return Array.from(document.querySelectorAll('.music-item')).map((el) => ({
        media_id: el.dataset.mediaId ? parseInt(el.dataset.mediaId, 10) : null,
        start_offset_sec: el.dataset.startOffset ? parseFloat(el.dataset.startOffset) : 0,
        end_offset_sec: el.dataset.endOffset === '' ? null : parseFloat(el.dataset.endOffset),
        fade_in_sec: el.dataset.fadeIn ? parseFloat(el.dataset.fadeIn) : 0,
        fade_out_sec: el.dataset.fadeOut ? parseFloat(el.dataset.fadeOut) : 0
    }));
}

async function saveDraftAndExit() {
    try {
        isSaving = true;
        const items = serializeDraftItems();
        const loopEnabled = document.getElementById('loopEnabled').checked;
        const response = await fetch(`/music_sequence/save/${sequenceId}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ items, loop_enabled: loopEnabled })
        });
        const result = await response.json();
        if (!response.ok || result.status !== 'success') {
            throw new Error(result.message || 'Failed to save audio sequence');
        }
        hasUnsavedChanges = false;
        window.location.href = musicSequencesUrl;
    } catch (err) {
        isSaving = false;
        alert('Could not save audio sequence changes. Please try again.');
    }
}

document.getElementById('sequence-list').addEventListener('click', (e) => {
    const editBtn = e.target.closest('.edit-item-btn');
    if (editBtn) {
        const row = editBtn.closest('.music-item');
        if (!row) return;
        const mediaId = parseInt(row.dataset.mediaId, 10);
        openTrackSettings(mediaId, row);
        return;
    }

    const removeBtn = e.target.closest('.remove-item-btn');
    if (!removeBtn) return;
    const row = removeBtn.closest('.music-item');
    if (row) row.remove();
    if (!document.querySelector('.music-item')) {
        document.getElementById('sequence-list').innerHTML = `
            <div class="text-center py-5 text-muted">
                <i class="fas fa-arrow-right fa-2x mb-3"></i>
                <p>Add audio tracks from the library.</p>
            </div>
        `;
    }
    updateItemCount();
    hasUnsavedChanges = true;
});

document.getElementById('doneBtn').addEventListener('click', saveDraftAndExit);
document.getElementById('loopEnabled').addEventListener('change', () => { hasUnsavedChanges = true; });

window.addEventListener('beforeunload', (e) => {
    if (!hasUnsavedChanges || isSaving) return;
    e.preventDefault();
    e.returnValue = 'You have unsaved audio sequence changes. Leave without saving?';
});

function stopTrackPreview() {
    const audio = document.getElementById('trackPreviewAudio');
    if (!audio) return;
    if (stopTrackPreviewLoop) {
        stopTrackPreviewLoop();
        stopTrackPreviewLoop = null;
    }
    try {
        audio.pause();
    } catch (e) {}
    audio.volume = 1;
    trackPreviewMode = null;
    updateTrackPreviewButtons();
}

function updateTrackPreviewButtons() {
    const trimBtn = document.getElementById('trackTrimPlayBtn');
    const fadeBtn = document.getElementById('trackPreviewBtn');
    if (trimBtn) {
        trimBtn.innerHTML = trackPreviewMode === 'trim'
            ? '<i class="fas fa-stop"></i>'
            : '<i class="fas fa-play"></i>';
        trimBtn.setAttribute('title', trackPreviewMode === 'trim' ? 'Stop Trim (Space)' : 'Play Trim (Space)');
        trimBtn.setAttribute('aria-label', trackPreviewMode === 'trim' ? 'Stop Trim' : 'Play Trim');
    }
    if (fadeBtn) {
        fadeBtn.innerHTML = trackPreviewMode === 'fade'
            ? '<i class="fas fa-stop me-1"></i> Stop Preview'
            : '<i class="fas fa-play me-1"></i> Preview With Fades';
    }
}

function getTrimBounds() {
    const timelineMax = activeTrackTimeline ? activeTrackTimeline.mediaDuration : activeTrackDuration;
    const start = clampNonNegative(document.getElementById('trackStartOffset').value, 0);
    const endRaw = document.getElementById('trackEndOffset').value;
    const end = endRaw === '' ? timelineMax : clampNonNegative(endRaw, timelineMax || start + 0.05);
    return {
        start,
        end: Number.isFinite(end) && end > start ? end : Math.max(start + 0.05, timelineMax || start + 0.05)
    };
}

function getTrimDurationSec() {
    const bounds = getTrimBounds();
    return Math.max(0, bounds.end - bounds.start);
}

function syncFadeInputConstraints(changedFieldId = null) {
    const fadeInInput = document.getElementById('trackFadeIn');
    const fadeOutInput = document.getElementById('trackFadeOut');
    if (!fadeInInput || !fadeOutInput) return;

    const trimDuration = getTrimDurationSec();
    const maxFade = trimDuration > 0 ? trimDuration : 0;
    fadeInInput.max = String(maxFade);
    fadeOutInput.max = String(maxFade);

    let fadeIn = clampNonNegative(fadeInInput.value, 0);
    let fadeOut = clampNonNegative(fadeOutInput.value, 0);

    if (maxFade > 0) {
        fadeIn = Math.min(fadeIn, maxFade);
        fadeOut = Math.min(fadeOut, maxFade);

        if ((fadeIn + fadeOut) > maxFade) {
            if (changedFieldId === 'trackFadeIn') {
                fadeIn = Math.max(0, maxFade - fadeOut);
            } else if (changedFieldId === 'trackFadeOut') {
                fadeOut = Math.max(0, maxFade - fadeIn);
            } else {
                const combined = fadeIn + fadeOut;
                if (combined > 0) {
                    const scale = maxFade / combined;
                    fadeIn = fadeIn * scale;
                    fadeOut = fadeOut * scale;
                } else {
                    fadeIn = 0;
                    fadeOut = 0;
                }
            }
        }
    }

    fadeInInput.value = formatNumber(fadeIn);
    fadeOutInput.value = formatNumber(fadeOut);

    const hint = document.getElementById('trackFadeHint');
    if (hint) {
        hint.textContent = `Combined fades cannot exceed ${formatWaveTime(maxFade)} of trimmed audio.`;
    }
}

function applyPreviewFadeEnvelope(audio, start, end, fadeIn, fadeOut) {
    const now = audio.currentTime || 0;
    let inFactor = 1;
    if (fadeIn > 0) inFactor = Math.min(Math.max((now - start) / fadeIn, 0), 1);
    let outFactor = 1;
    if (fadeOut > 0) outFactor = Math.min(Math.max((end - now) / fadeOut, 0), 1);
    audio.volume = Math.min(inFactor, outFactor);
}

function toggleTrackTrimPlayback() {
    toggleTrackPreviewByMode('trim');
}

function toggleTrackPreviewWithFades() {
    toggleTrackPreviewByMode('fade');
}

function toggleTrackPreviewByMode(mode) {
    if (!window.AudioWaveShared) return;
    const mediaItem = mediaMap[selectedMediaId];
    const audio = document.getElementById('trackPreviewAudio');
    if (!mediaItem || !audio) return;

    if (!audio.paused && trackPreviewMode === mode) {
        stopTrackPreview();
        return;
    }

    stopTrackPreview();
    syncFadeInputConstraints();

    const bounds = getTrimBounds();
    const start = bounds.start;
    const end = bounds.end;
    const fadeIn = clampNonNegative(document.getElementById('trackFadeIn').value, 0);
    const fadeOut = clampNonNegative(document.getElementById('trackFadeOut').value, 0);
    const startAt = (trimPlayheadSec >= start && trimPlayheadSec <= end) ? trimPlayheadSec : start;

    const startPlayback = async () => {
        audio.src = mediaItem.url;
        const durationHint = await window.AudioWaveShared.waitForMetadata(audio);
        const metadataDuration = (Number.isFinite(audio.duration) && audio.duration > 0) ? audio.duration : durationHint;
        const timelineDuration = metadataDuration > 0 ? metadataDuration : (activeTrackDuration || end);
        activeTrackTimeline = window.AudioWaveShared.getTimeline(
            trimWavePayload,
            timelineDuration,
            activeTrackTimeline ? activeTrackTimeline.offsetSec : null
        );
        const safeStartAt = Math.max(0, Math.min(startAt, timelineDuration || end));
        const safeEnd = Math.max(safeStartAt, Math.min(end, timelineDuration || end));
        if (safeStartAt > 0.01) {
            await window.AudioWaveShared.seekTo(audio, safeStartAt);
        } else {
            try { audio.currentTime = 0; } catch (e) {}
        }
        trimPlayheadSec = safeStartAt;
        audio.volume = 1;
        drawWaveform(trimWaveSamples, start, safeEnd, timelineDuration, trimPlayheadSec, activeTrackTimeline);
        document.getElementById('trackPlayheadLabel').textContent = formatWaveTime(trimPlayheadSec);
        await audio.play();

        trackPreviewMode = mode;
        updateTrackPreviewButtons();

        if (stopTrackPreviewLoop) {
            stopTrackPreviewLoop();
            stopTrackPreviewLoop = null;
        }
        stopTrackPreviewLoop = window.AudioWaveShared.startRafLoop(() => {
            const now = audio.currentTime || safeStartAt;
            trimPlayheadSec = now;
            if (mode === 'fade') {
                applyPreviewFadeEnvelope(audio, start, safeEnd, fadeIn, fadeOut);
            } else {
                audio.volume = 1;
            }
            drawWaveform(trimWaveSamples, start, safeEnd, timelineDuration, trimPlayheadSec, activeTrackTimeline);
            document.getElementById('trackPlayheadLabel').textContent = formatWaveTime(trimPlayheadSec);

            if (now >= safeEnd) {
                try { audio.pause(); } catch (e) {}
                audio.volume = 1;
                trimPlayheadSec = Math.min(safeEnd, timelineDuration);
                drawWaveform(trimWaveSamples, start, safeEnd, timelineDuration, trimPlayheadSec, activeTrackTimeline);
                document.getElementById('trackPlayheadLabel').textContent = formatWaveTime(trimPlayheadSec);
                if (stopTrackPreviewLoop) {
                    stopTrackPreviewLoop();
                    stopTrackPreviewLoop = null;
                }
                trackPreviewMode = null;
                updateTrackPreviewButtons();
            }
        });
    };

    startPlayback().catch(() => {
        stopTrackPreview();
    });
}

function formatWaveTime(value) {
    const safe = Math.max(0, Number(value) || 0);
    return `${safe.toFixed(2)}s`;
}

function syncWaveTrimLabels(start, end) {
    const startInput = document.getElementById('trackStartOffset');
    const endInput = document.getElementById('trackEndOffset');
    const timelineMax = activeTrackTimeline ? activeTrackTimeline.mediaDuration : activeTrackDuration;
    const isFullEnd = timelineMax > 0 && end >= timelineMax - 0.05;

    if (startInput && document.activeElement !== startInput) {
        startInput.value = formatNumber(start);
    }
    if (endInput && document.activeElement !== endInput) {
        endInput.value = isFullEnd ? '' : formatNumber(end);
    }

    if (startInput) {
        startInput.title = `Start at ${formatWaveTime(start)}`;
    }
    if (endInput) {
        endInput.title = isFullEnd ? 'End at track end (Full)' : `End at ${formatWaveTime(end)}`;
    }
}

function positionTrimHandles(startX, endX, width, visible) {
    const inHandle = document.getElementById('trackTrimInHandle');
    const outHandle = document.getElementById('trackTrimOutHandle');
    if (!inHandle || !outHandle) return;

    if (!visible) {
        inHandle.classList.add('d-none');
        outHandle.classList.add('d-none');
        return;
    }

    inHandle.classList.remove('d-none');
    outHandle.classList.remove('d-none');
    const handleHalf = 8;
    const minX = width > (handleHalf * 2) ? handleHalf : (width / 2);
    const maxX = width > (handleHalf * 2) ? (width - handleHalf) : (width / 2);
    inHandle.style.left = `${Math.max(minX, Math.min(maxX, startX))}px`;
    outHandle.style.left = `${Math.max(minX, Math.min(maxX, endX))}px`;
}

function drawWaveform(samples, startSec, endSec, durationSec, playheadSec = null, timeline = null) {
    const canvas = document.getElementById('trackWaveformCanvas');
    if (!canvas || !window.AudioWaveShared) return;
    const safeDuration = Math.max(0, Number(durationSec) || 0);
    const resolvedTimeline = timeline || activeTrackTimeline || window.AudioWaveShared.getTimeline(trimWavePayload, safeDuration || activeTrackDuration || 0);
    const drawMeta = window.AudioWaveShared.draw(canvas, {
        samples: Array.isArray(samples) ? samples : [],
        duration: resolvedTimeline.mediaDuration,
        startSec: Math.max(0, Number(startSec) || 0),
        endSec: resolvedTimeline.mediaDuration > 0 ? Math.min(resolvedTimeline.mediaDuration, Math.max(0, Number(endSec) || resolvedTimeline.mediaDuration)) : 0,
        playheadSec: Number.isFinite(playheadSec) ? playheadSec : null,
        showRange: true,
        timeline: resolvedTimeline,
        theme: {
            background: '#0f172a',
            wave: 'rgba(99, 102, 241, 0.95)',
            rangeFill: 'rgba(13,110,253,0.24)',
            rangeEdge: '#0d6efd',
            playhead: '#38bdf8'
        }
    });

    if (drawMeta && drawMeta.mediaDuration > 0) {
        const width = Math.max(1, drawMeta.width || canvas.getBoundingClientRect().width || canvas.clientWidth || 1);
        const startX = Math.max(0, Math.min(width, drawMeta.startX));
        const endX = Math.max(startX, Math.min(width, drawMeta.endX));
        positionTrimHandles(startX, endX, width, true);
    } else {
        positionTrimHandles(0, 0, 0, false);
    }
}

async function buildWaveformForMedia(mediaId) {
    if (waveformCache.has(mediaId)) {
        return waveformCache.get(mediaId);
    }
    const mediaItem = mediaMap[mediaId];
    if (!mediaItem || !mediaItem.url) {
        return { duration: 0, samples: [] };
    }
    try {
        if (!window.AudioWaveShared) return { duration: 0, samples: [] };
        const payload = await window.AudioWaveShared.getWaveform(mediaItem.url, 1200);
        waveformCache.set(mediaId, payload);
        return payload;
    } catch (err) {
        return { duration: 0, samples: [] };
    }
}

async function getMediaDurationForPreview(mediaId) {
    if (mediaDurationCache.has(mediaId)) {
        return mediaDurationCache.get(mediaId);
    }
    const mediaItem = mediaMap[mediaId];
    if (!mediaItem || !mediaItem.url) {
        mediaDurationCache.set(mediaId, 0);
        return 0;
    }
    const duration = await new Promise((resolve) => {
        const probe = document.createElement('audio');
        let finished = false;
        const done = (value) => {
            if (finished) return;
            finished = true;
            try {
                probe.removeAttribute('src');
                probe.load();
            } catch (e) {}
            resolve(Math.max(0, Number(value) || 0));
        };
        probe.preload = 'metadata';
        probe.onloadedmetadata = () => done(probe.duration);
        probe.onerror = () => done(0);
        probe.src = mediaItem.url;
        probe.load();
        setTimeout(() => done(0), 3500);
    });
    mediaDurationCache.set(mediaId, duration);
    return duration;
}

async function prepareWaveformEditor(mediaId, row) {
    const startInput = document.getElementById('trackStartOffset');
    const endInput = document.getElementById('trackEndOffset');
    const fadeInInput = document.getElementById('trackFadeIn');
    const fadeOutInput = document.getElementById('trackFadeOut');
    const inHandle = document.getElementById('trackTrimInHandle');
    const outHandle = document.getElementById('trackTrimOutHandle');
    const trimCanvas = document.getElementById('trackWaveformCanvas');

    const startVal = clampNonNegative(row ? (row.dataset.startOffset || 0) : (startInput.value || 0), 0);
    const requestedEndRaw = row ? (row.dataset.endOffset || '') : endInput.value;

    const waveform = await buildWaveformForMedia(mediaId);
    const waveformDuration = Number.isFinite(waveform.duration) ? waveform.duration : 0;
    const mediaDuration = await getMediaDurationForPreview(mediaId);
    activeTrackDuration = mediaDuration > 0 ? mediaDuration : waveformDuration;
    trimWavePayload = waveform || { duration: activeTrackDuration, samples: [] };
    activeTrackTimeline = window.AudioWaveShared
        ? window.AudioWaveShared.getTimeline(trimWavePayload, activeTrackDuration)
        : null;
    trimWaveSamples = waveform.samples || [];
    const maxVal = activeTrackTimeline ? activeTrackTimeline.mediaDuration : (activeTrackDuration > 0 ? activeTrackDuration : 0);
    if (startInput) {
        if (maxVal > 0) {
            startInput.max = formatNumber(maxVal);
        } else {
            startInput.removeAttribute('max');
        }
    }
    if (endInput) {
        if (maxVal > 0) {
            endInput.max = formatNumber(maxVal);
        } else {
            endInput.removeAttribute('max');
        }
    }

    const normalizedStart = maxVal > 0 ? Math.min(startVal, maxVal) : startVal;
    let normalizedEnd = maxVal > 0 ? maxVal : '';
    if (requestedEndRaw !== '' && requestedEndRaw !== null && requestedEndRaw !== undefined) {
        const parsedEnd = clampNonNegative(requestedEndRaw, maxVal);
        normalizedEnd = maxVal > 0 ? Math.min(parsedEnd, maxVal) : parsedEnd;
        if (normalizedEnd <= normalizedStart) normalizedEnd = maxVal > 0 ? maxVal : '';
    }

    const setTrimBounds = (rawStart, rawEnd) => {
        let inVal = clampNonNegative(rawStart, 0);
        let outVal = rawEnd === '' || rawEnd === null || rawEnd === undefined
            ? (maxVal || inVal + 0.05)
            : clampNonNegative(rawEnd, maxVal || inVal + 0.05);

        if (maxVal > 0) {
            inVal = Math.min(inVal, maxVal);
            outVal = Math.min(Math.max(outVal, inVal + 0.05), maxVal);
            if (inVal >= outVal) inVal = Math.max(0, outVal - 0.05);
        } else {
            outVal = Math.max(outVal, inVal + 0.05);
        }

        startInput.value = formatNumber(inVal);
        endInput.value = (maxVal > 0 && outVal >= maxVal - 0.05) ? '' : formatNumber(outVal);
        syncWaveTrimLabels(inVal, outVal);
        if (trimPlayheadSec < inVal || trimPlayheadSec > outVal) trimPlayheadSec = inVal;
        drawWaveform(trimWaveSamples, inVal, outVal, maxVal, trimPlayheadSec, activeTrackTimeline);
        document.getElementById('trackPlayheadLabel').textContent = formatWaveTime(trimPlayheadSec);
        syncFadeInputConstraints();
    };

    const applyFromInputs = () => {
        let inVal = clampNonNegative(startInput.value, 0);
        let outVal = endInput.value === '' ? (maxVal || inVal) : clampNonNegative(endInput.value, maxVal || inVal);
        setTrimBounds(inVal, outVal);
    };

    const seedEndInputFromFull = () => {
        if (maxVal > 0 && (endInput.value === '' || endInput.value === null || endInput.value === undefined)) {
            endInput.value = formatNumber(maxVal);
        }
    };

    startInput.oninput = applyFromInputs;
    endInput.oninput = applyFromInputs;
    endInput.onfocus = () => {
        seedEndInputFromFull();
    };
    endInput.onpointerdown = () => {
        seedEndInputFromFull();
    };
    endInput.onkeydown = (evt) => {
        if (evt && (evt.key === 'ArrowDown' || evt.key === 'ArrowUp')) {
            seedEndInputFromFull();
        }
    };
    endInput.onblur = () => {
        if (maxVal > 0) {
            const parsed = clampNonNegative(endInput.value, maxVal);
            if (parsed >= (maxVal - 0.05)) {
                endInput.value = '';
            } else {
                endInput.value = formatNumber(parsed);
            }
        }
        applyFromInputs();
    };
    if (fadeInInput) fadeInInput.oninput = () => syncFadeInputConstraints('trackFadeIn');
    if (fadeOutInput) fadeOutInput.oninput = () => syncFadeInputConstraints('trackFadeOut');

    trimPlayheadSec = normalizedStart;
    setTrimBounds(normalizedStart, normalizedEnd === '' ? (maxVal || normalizedStart + 0.05) : normalizedEnd);
    stopTrackPreview();
    updateTrackPreviewButtons();

    const updateTrimFromPointer = (clientX, handleType) => {
        if (maxVal <= 0 || !trimCanvas) return;
        const rect = trimCanvas.getBoundingClientRect();
        const ratio = Math.min(1, Math.max(0, (clientX - rect.left) / Math.max(rect.width, 1)));
        const pointSec = activeTrackTimeline
            ? activeTrackTimeline.ratioToMediaTime(ratio)
            : (ratio * maxVal);
        const bounds = getTrimBounds();
        if (handleType === 'in') {
            setTrimBounds(Math.min(pointSec, bounds.end - 0.05), bounds.end);
        } else {
            setTrimBounds(bounds.start, Math.max(pointSec, bounds.start + 0.05));
        }
    };

    const bindHandleDrag = (handleEl, type) => {
        if (!handleEl) return;
        handleEl.onmousedown = (evt) => { evt.preventDefault(); evt.stopPropagation(); };
        handleEl.ontouchstart = (evt) => { evt.preventDefault(); evt.stopPropagation(); };
        handleEl.onpointerdown = (evt) => {
            if (maxVal <= 0) return;
            evt.preventDefault();
            evt.stopPropagation();
            trimDragHandle = type;
            try { handleEl.setPointerCapture(evt.pointerId); } catch (e) {}
            updateTrimFromPointer(evt.clientX, type);
        };
        handleEl.onpointermove = (evt) => {
            if (trimDragHandle !== type) return;
            evt.preventDefault();
            updateTrimFromPointer(evt.clientX, type);
        };
        handleEl.onpointerup = (evt) => {
            if (trimDragHandle !== type) return;
            trimDragHandle = null;
            try { handleEl.releasePointerCapture(evt.pointerId); } catch (e) {}
        };
        handleEl.onpointercancel = () => {
            if (trimDragHandle === type) trimDragHandle = null;
        };
    };

    bindHandleDrag(inHandle, 'in');
    bindHandleDrag(outHandle, 'out');

    if (trimCanvas) {
        const seekToEvent = (evt) => {
            if (trimDragHandle) return;
            const rect = trimCanvas.getBoundingClientRect();
            const ratio = Math.min(1, Math.max(0, (evt.clientX - rect.left) / Math.max(rect.width, 1)));
            const bounds = getTrimBounds();
            const absoluteSec = activeTrackTimeline
                ? activeTrackTimeline.ratioToMediaTime(ratio)
                : ratio * (activeTrackDuration > 0 ? activeTrackDuration : bounds.end);
            trimPlayheadSec = Math.min(bounds.end, Math.max(bounds.start, absoluteSec));
            const audio = document.getElementById('trackPreviewAudio');
            if (audio && !audio.paused) audio.currentTime = trimPlayheadSec;
            drawWaveform(trimWaveSamples, bounds.start, bounds.end, activeTrackDuration, trimPlayheadSec, activeTrackTimeline);
            document.getElementById('trackPlayheadLabel').textContent = formatWaveTime(trimPlayheadSec);
        };
        trimCanvas.onmousedown = (evt) => seekToEvent(evt);
        trimCanvas.onmousemove = (evt) => { if (evt.buttons === 1 && !trimDragHandle) seekToEvent(evt); };
        trimCanvas.ontouchstart = (evt) => {
            const touch = evt.touches && evt.touches[0];
            if (!touch || trimDragHandle) return;
            seekToEvent(touch);
        };
        trimCanvas.ontouchmove = (evt) => {
            const touch = evt.touches && evt.touches[0];
            if (!touch || trimDragHandle) return;
            seekToEvent(touch);
        };
    }
}

function drawMiniWaveform(canvas, samples, duration, playhead = null, timeline = null) {
    if (!canvas || !window.AudioWaveShared) return;
    const safeDuration = Math.max(0, Number(duration) || 0);
    const resolvedTimeline = timeline || window.AudioWaveShared.getTimeline({ duration: safeDuration, samples }, safeDuration);
    window.AudioWaveShared.draw(canvas, {
        samples: Array.isArray(samples) ? samples : [],
        duration: resolvedTimeline.mediaDuration,
        startSec: 0,
        endSec: resolvedTimeline.mediaDuration,
        showRange: false,
        playheadSec: Number.isFinite(playhead) ? playhead : null,
        timeline: resolvedTimeline,
        theme: {
            background: '#0f172a',
            wave: '#0d6efd',
            playhead: '#38bdf8'
        }
    });
}

async function renderLibraryWaveforms() {
    if (!window.AudioWaveShared) return;
    const canvases = Array.from(document.querySelectorAll('.music-wave-canvas'));
    for (const canvas of canvases) {
        const mediaId = parseInt(canvas.dataset.mediaId, 10);
        if (!mediaId || !mediaMap[mediaId]) continue;
        const waveform = await buildWaveformForMedia(mediaId);
        const timeline = window.AudioWaveShared.getTimeline(waveform, Number(waveform.duration) || 0);
        const duration = timeline.mediaDuration;
        drawMiniWaveform(canvas, waveform.samples || [], duration, 0, timeline);
    }
}

function stopAudioLibraryPreview(reset = false) {
    const audio = document.getElementById('audioLibraryPreviewPlayer');
    const btn = document.getElementById('audioLibraryPreviewPlayBtn');
    const canvas = document.getElementById('audioLibraryPreviewWaveform');
    const currentEl = document.getElementById('audioLibraryPreviewCurrent');
    const durationEl = document.getElementById('audioLibraryPreviewDuration');
    if (!audio || !btn) return;

    if (stopLibraryPreviewLoop) {
        stopLibraryPreviewLoop();
        stopLibraryPreviewLoop = null;
    }

    try { audio.pause(); } catch (e) {}
    if (reset) {
        try { audio.currentTime = 0; } catch (e) {}
    }
    audio.onpause = null;
    audio.onended = null;
    btn.disabled = false;
    btn.innerHTML = '<i class="fas fa-play me-1"></i> Play';
    btn.classList.remove('btn-outline-primary');
    btn.classList.add('btn-primary');
    if (currentEl) {
        currentEl.textContent = formatClock(audio.currentTime || 0);
    }

    if (libraryPreviewMediaId && canvas && libraryPreviewWaveform) {
        const safeDuration = libraryPreviewDuration || Number(libraryPreviewWaveform.duration) || 0;
        if (durationEl) durationEl.textContent = formatClock(safeDuration);
        drawMiniWaveform(canvas, libraryPreviewWaveform.samples || [], safeDuration, audio.currentTime || 0, libraryPreviewTimeline);
    }

    if (reset) {
        libraryPreviewWaveform = null;
        libraryPreviewDuration = 0;
        libraryPreviewTimeline = null;
    }
}

function startAudioLibraryPreviewLoop() {
    if (!window.AudioWaveShared) return;
    const audio = document.getElementById('audioLibraryPreviewPlayer');
    const btn = document.getElementById('audioLibraryPreviewPlayBtn');
    const canvas = document.getElementById('audioLibraryPreviewWaveform');
    const currentEl = document.getElementById('audioLibraryPreviewCurrent');
    const durationEl = document.getElementById('audioLibraryPreviewDuration');
    if (!audio || !btn || !canvas || !currentEl || !durationEl || !libraryPreviewWaveform) return;

    if (stopLibraryPreviewLoop) {
        stopLibraryPreviewLoop();
        stopLibraryPreviewLoop = null;
    }
    stopLibraryPreviewLoop = window.AudioWaveShared.startRafLoop(() => {
        const now = audio.currentTime || 0;
        const liveDuration = (Number.isFinite(audio.duration) && audio.duration > 0)
            ? audio.duration
            : (libraryPreviewDuration || 0);
        if (libraryPreviewWaveform) {
            libraryPreviewTimeline = window.AudioWaveShared.getTimeline(
                libraryPreviewWaveform,
                liveDuration,
                libraryPreviewTimeline ? libraryPreviewTimeline.offsetSec : null
            );
        }
        currentEl.textContent = formatClock(now);
        durationEl.textContent = formatClock(liveDuration);
        drawMiniWaveform(canvas, libraryPreviewWaveform.samples || [], liveDuration, now, libraryPreviewTimeline);
        if (audio.paused && stopLibraryPreviewLoop) {
            stopLibraryPreviewLoop();
            stopLibraryPreviewLoop = null;
        }
    });
}

function toggleAudioLibraryPreviewPlayback() {
    const audio = document.getElementById('audioLibraryPreviewPlayer');
    const btn = document.getElementById('audioLibraryPreviewPlayBtn');
    if (!audio || !btn || !libraryPreviewMediaId) return;
    if (!audio.paused) {
        stopAudioLibraryPreview(false);
        return;
    }
    audio.play().then(() => {
        btn.innerHTML = '<i class="fas fa-pause me-1"></i> Pause';
        btn.classList.remove('btn-primary');
        btn.classList.add('btn-outline-primary');
        startAudioLibraryPreviewLoop();
    }).catch(() => {});
}

async function openAudioLibraryPreview(event, mediaId) {
    if (event) {
        event.preventDefault();
        event.stopPropagation();
    }
    const mediaItem = mediaMap[mediaId];
    if (!mediaItem) return;

    const titleEl = document.getElementById('audioLibraryPreviewTitle');
    const audio = document.getElementById('audioLibraryPreviewPlayer');
    const btn = document.getElementById('audioLibraryPreviewPlayBtn');
    const canvas = document.getElementById('audioLibraryPreviewWaveform');
    const currentEl = document.getElementById('audioLibraryPreviewCurrent');
    const durationEl = document.getElementById('audioLibraryPreviewDuration');
    if (!audio || !btn || !canvas || !currentEl || !durationEl) return;

    if (titleEl) titleEl.textContent = mediaItem.name || 'Audio Preview';
    stopAudioLibraryPreview(true);
    libraryPreviewMediaId = mediaId;
    const requestToken = ++libraryPreviewRequestToken;
    btn.disabled = true;
    const previewModal = bootstrap.Modal.getOrCreateInstance(document.getElementById('audioLibraryPreviewModal'));
    previewModal.show();

    const waveform = await buildWaveformForMedia(mediaId);
    if (requestToken !== libraryPreviewRequestToken || libraryPreviewMediaId !== mediaId) return;
    libraryPreviewWaveform = waveform;
    const duration = await getMediaDurationForPreview(mediaId) || waveform.duration || 0;
    if (requestToken !== libraryPreviewRequestToken || libraryPreviewMediaId !== mediaId) return;
    libraryPreviewDuration = Math.max(0, Number(duration) || 0);
    libraryPreviewTimeline = window.AudioWaveShared.getTimeline(waveform, libraryPreviewDuration);
    libraryPreviewDuration = libraryPreviewTimeline.mediaDuration;
    drawMiniWaveform(canvas, waveform.samples || [], libraryPreviewDuration, 0, libraryPreviewTimeline);
    currentEl.textContent = '0:00';
    durationEl.textContent = formatClock(libraryPreviewDuration);

    audio.src = mediaItem.url;
    audio.currentTime = 0;
    const metadataDuration = await window.AudioWaveShared.waitForMetadata(audio);
    if (requestToken !== libraryPreviewRequestToken || libraryPreviewMediaId !== mediaId) return;
    if (metadataDuration > 0) {
        libraryPreviewTimeline = window.AudioWaveShared.getTimeline(
            waveform,
            metadataDuration,
            libraryPreviewTimeline ? libraryPreviewTimeline.offsetSec : null
        );
        libraryPreviewDuration = libraryPreviewTimeline.mediaDuration;
        durationEl.textContent = formatClock(libraryPreviewDuration);
        drawMiniWaveform(canvas, waveform.samples || [], libraryPreviewDuration, 0, libraryPreviewTimeline);
    }
    audio.onpause = () => {
        if (stopLibraryPreviewLoop) {
            stopLibraryPreviewLoop();
            stopLibraryPreviewLoop = null;
        }
        btn.innerHTML = '<i class="fas fa-play me-1"></i> Play';
        btn.classList.remove('btn-outline-primary');
        btn.classList.add('btn-primary');
        const now = audio.currentTime || 0;
        const safeDuration = (Number.isFinite(audio.duration) && audio.duration > 0)
            ? audio.duration
            : (libraryPreviewDuration || 0);
        currentEl.textContent = formatClock(now);
        drawMiniWaveform(canvas, waveform.samples || [], safeDuration, now, libraryPreviewTimeline);
    };
    audio.onended = () => {
        stopAudioLibraryPreview(true);
    };
    btn.disabled = false;
}

const trackModalEl = document.getElementById('trackSettingsModal');
if (trackModalEl) {
    trackModalEl.addEventListener('hidden.bs.modal', () => {
        trimDragHandle = null;
        stopTrackPreview();
    });
}
const trackSpaceHint = document.getElementById('trackSpaceHint');
if (trackSpaceHint && (('ontouchstart' in window) || (navigator.maxTouchPoints > 0))) {
    trackSpaceHint.classList.add('d-none');
}
document.addEventListener('keydown', (e) => {
    if (e.code !== 'Space') return;
    const modalVisible = !!(trackModalEl && trackModalEl.classList.contains('show'));
    if (!modalVisible) return;
    const target = e.target;
    if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT' || target.tagName === 'BUTTON' || target.isContentEditable)) {
        return;
    }
    e.preventDefault();
    const audio = document.getElementById('trackPreviewAudio');
    if (audio && !audio.paused) {
        stopTrackPreview();
    } else {
        toggleTrackTrimPlayback();
    }
});
window.addEventListener('beforeunload', () => {
    stopAudioLibraryPreview(true);
});
renderLibraryWaveforms();

const audioLibraryPreviewPlayBtn = document.getElementById('audioLibraryPreviewPlayBtn');
if (audioLibraryPreviewPlayBtn) {
    audioLibraryPreviewPlayBtn.addEventListener('click', (evt) => {
        evt.preventDefault();
        toggleAudioLibraryPreviewPlayback();
    });
}
const audioLibraryPreviewCanvas = document.getElementById('audioLibraryPreviewWaveform');
if (audioLibraryPreviewCanvas) {
    audioLibraryPreviewCanvas.addEventListener('click', async (evt) => {
        if (!libraryPreviewMediaId || !window.AudioWaveShared) return;
        const audio = document.getElementById('audioLibraryPreviewPlayer');
        if (!audio || !libraryPreviewWaveform) return;
        const duration = (Number.isFinite(audio.duration) && audio.duration > 0)
            ? audio.duration
            : (libraryPreviewDuration || Number(libraryPreviewWaveform.duration) || 0);
        if (duration <= 0) return;
        const timeline = window.AudioWaveShared.getTimeline(
            libraryPreviewWaveform,
            duration,
            libraryPreviewTimeline ? libraryPreviewTimeline.offsetSec : null
        );
        libraryPreviewTimeline = timeline;
        const rect = audioLibraryPreviewCanvas.getBoundingClientRect();
        const ratio = Math.min(1, Math.max(0, (evt.clientX - rect.left) / Math.max(rect.width, 1)));
        const target = timeline.ratioToMediaTime(ratio);
        await window.AudioWaveShared.seekTo(audio, target);
        const now = audio.currentTime || target;
        const currentEl = document.getElementById('audioLibraryPreviewCurrent');
        const durationEl = document.getElementById('audioLibraryPreviewDuration');
        if (currentEl) currentEl.textContent = formatClock(now);
        if (durationEl) durationEl.textContent = formatClock(duration);
        drawMiniWaveform(audioLibraryPreviewCanvas, libraryPreviewWaveform.samples || [], duration, now, timeline);
    });
}
const audioLibraryPreviewModalEl = document.getElementById('audioLibraryPreviewModal');
if (audioLibraryPreviewModalEl) {
    audioLibraryPreviewModalEl.addEventListener('hidden.bs.modal', () => {
        libraryPreviewRequestToken += 1;
        stopAudioLibraryPreview(true);
        libraryPreviewMediaId = null;
    });
}

new Sortable(document.getElementById('sequence-list'), {
    animation: 150,
    handle: '.cursor-move',
    ghostClass: 'bg-light',
    onEnd: () => {
        hasUnsavedChanges = true;
    }
});
