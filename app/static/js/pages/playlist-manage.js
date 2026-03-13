const playlistManageRoot = document.getElementById('playlistManageRoot');
const playlistId = Number(playlistManageRoot?.dataset?.playlistId || 0);
const playlistsUrl = playlistManageRoot?.dataset?.playlistsUrl || '/playlists';
let selectedMediaId = null;
let selectedSurveyId = null;
let selectedTemplateId = null;
let selectedType = null;
let editingItemElement = null;
let hasUnsavedChanges = false;
let isSaving = false;

    // 1. Filter Logic
    const filters = document.querySelectorAll('#mediaTabs .nav-link');
    const searchInput = document.getElementById('mediaSearch');
    
    function filterMedia() {
        const type = document.querySelector('#mediaTabs .active').dataset.filter;
        const query = searchInput.value.toLowerCase();
        document.querySelectorAll('.media-card').forEach(card => {
            const cardType = card.dataset.type;
            const cardName = card.dataset.name;
            const typeMatch = (type === 'all' || cardType === type);
            const nameMatch = cardName.includes(query);
            card.style.display = (typeMatch && nameMatch) ? '' : 'none';
        });
    }

    filters.forEach(f => f.addEventListener('click', (e) => {
        e.preventDefault();
        filters.forEach(el => el.classList.remove('active'));
        e.target.classList.add('active');
        filterMedia();
    }));
    searchInput.addEventListener('keyup', filterMedia);

    // 2. Add Logic
    function addToPlaylist(id, type) {
        editingItemElement = null;
        selectedMediaId = id;
        selectedSurveyId = null;
        selectedTemplateId = null;
        selectedType = type;
        showDurationModal();
    }

    function addSurveyToPlaylist(id) {
        editingItemElement = null;
        selectedSurveyId = id;
        selectedMediaId = null;
        selectedTemplateId = null;
        selectedType = 'survey'; 
        showDurationModal();
    }

    function addTemplateToPlaylist(id) {
        editingItemElement = null;
        selectedTemplateId = id;
        selectedSurveyId = null;
        selectedMediaId = null;
        selectedType = 'template';
        showDurationModal();
    }

    function setDurationModalMode(isEdit) {
        document.getElementById('durationModalTitle').innerText = isEdit ? 'Update Item Settings' : 'Add Item Settings';
        document.getElementById('durationModalConfirmBtn').innerText = isEdit ? 'Update Settings' : 'Add to Playlist';
    }

    function showDurationModal(options = {}) {
        const row = options.row || null;
        const isEdit = !!row;
        setDurationModalMode(isEdit);

        // Reset UI
        document.getElementById('modalDuration').value = 15;
        document.getElementById('modalDuration').disabled = false;
        document.getElementById('foreverCheck').checked = false;
        
        // Reset Schedule Inputs
        document.getElementById('modalStartDate').value = "";
        document.getElementById('modalEndDate').value = "";
        document.getElementById('modalStartTime').value = "";
        document.getElementById('modalEndTime').value = "";
        // Reset Days (Check all)
        document.querySelectorAll('#scheduleDays input').forEach(cb => cb.checked = true);

        const durGroup = document.getElementById('durationInputGroup');
        const vidMsg = document.getElementById('videoMessage');
        const foreverGroup = document.getElementById('foreverGroup');

        if (row) {
            selectedType = row.dataset.itemType || 'image';
            selectedMediaId = row.dataset.mediaId || null;
            selectedSurveyId = row.dataset.surveyId || null;
            selectedTemplateId = row.dataset.templateId || null;
        }

        if (selectedType === 'video' || selectedType === 'youtube') {
            durGroup.classList.add('d-none');
            foreverGroup.classList.add('d-none');
            vidMsg.classList.remove('d-none');
        } else if (selectedType === 'web' || selectedType === 'survey' || selectedType === 'template') {
            durGroup.classList.remove('d-none');
            vidMsg.classList.add('d-none');
            foreverGroup.classList.remove('d-none');

            // Auto-select 'Forever' for Surveys and Web
            if (selectedType === 'survey' || selectedType === 'web' || selectedType === 'template') {
                document.getElementById('foreverCheck').checked = true;
                toggleForever(); // Disables the input
            }
        } else {
            durGroup.classList.remove('d-none');
            vidMsg.classList.add('d-none');
            foreverGroup.classList.add('d-none');
        }

        if (row) {
            const durationValue = parseInt(row.dataset.duration || '15', 10);
            const startDate = row.dataset.startDate || '';
            const endDate = row.dataset.endDate || '';
            const startTime = row.dataset.startTime || '';
            const endTime = row.dataset.endTime || '';
            const days = (row.dataset.daysOfWeek || '0,1,2,3,4,5,6').split(',');

            if (durationValue === -1 && (selectedType === 'web' || selectedType === 'survey' || selectedType === 'template')) {
                document.getElementById('foreverCheck').checked = true;
                toggleForever();
            } else if (selectedType !== 'video' && selectedType !== 'youtube') {
                document.getElementById('modalDuration').value = durationValue > 0 ? durationValue : 15;
            }

            document.getElementById('modalStartDate').value = startDate;
            document.getElementById('modalEndDate').value = endDate;
            document.getElementById('modalStartTime').value = startTime;
            document.getElementById('modalEndTime').value = endTime;
            document.querySelectorAll('#scheduleDays input').forEach(cb => {
                cb.checked = days.includes(cb.value);
            });
        }

        const modal = new bootstrap.Modal(document.getElementById('durationModal'));
        modal.show();
    }

    function toggleForever() {
        const check = document.getElementById('foreverCheck');
        const input = document.getElementById('modalDuration');
        if (check.checked) {
            input.disabled = true;
            input.value = "";
        } else {
            input.disabled = false;
            input.value = 15;
        }
    }

    function confirmAdd() {
        const input = document.getElementById('modalDuration');
        const foreverCheck = document.getElementById('foreverCheck');
        let finalDuration = input.value;

        if (selectedType === 'video' || selectedType === 'youtube') {
            finalDuration = 0; 
        } else if ((selectedType === 'web' || selectedType === 'survey' || selectedType === 'template') && foreverCheck.checked) {
            finalDuration = -1;
        }

        const selectedDays = Array.from(document.querySelectorAll('#scheduleDays input:checked')).map(cb => cb.value);
        const daysStr = selectedDays.length ? selectedDays.join(',') : "0,1,2,3,4,5,6";
        const startDate = document.getElementById('modalStartDate').value || '';
        const endDate = document.getElementById('modalEndDate').value || '';
        const startTime = document.getElementById('modalStartTime').value || '';
        const endTime = document.getElementById('modalEndTime').value || '';

        const payload = {
            media_id: selectedMediaId,
            survey_id: selectedSurveyId,
            template_id: selectedTemplateId,
            type: selectedType,
            duration: parseInt(finalDuration || 10),
            start_date: startDate,
            end_date: endDate,
            start_time: startTime,
            end_time: endTime,
            days_of_week: daysStr
        };

        if (editingItemElement) {
            updateDraftItem(editingItemElement, payload);
        } else {
            appendDraftItem(payload);
        }

        bootstrap.Modal.getInstance(document.getElementById('durationModal')).hide();
        editingItemElement = null;
    }

    function getCardTitle(type, id) {
        const card = document.querySelector(`.media-card[data-type="${type}"][data-id="${id}"]`);
        if (!card) return 'Untitled';
        const titleNode = card.querySelector('.card-body .text-truncate');
        return titleNode ? titleNode.textContent.trim() : 'Untitled';
    }

    function buildTitleHtml(item) {
        if (item.survey_id) return `<i class="fas fa-poll text-success me-1"></i> ${getCardTitle('survey', item.survey_id)}`;
        if (item.template_id) return `<i class="fas fa-object-group text-warning me-1"></i> ${getCardTitle('template', item.template_id)}`;
        const mediaType = item.type || 'all';
        if (mediaType === 'youtube') {
            return `<i class="fab fa-youtube text-danger me-1"></i> ${getCardTitle(mediaType, item.media_id)}`;
        }
        const icon = mediaType === 'video'
            ? 'fa-video'
            : mediaType === 'qr'
                ? 'fa-qrcode'
                : mediaType === 'web'
                    ? 'fa-globe'
                    : mediaType === 'audio'
                        ? 'fa-music'
                        : 'fa-image';
        return `<i class="fas ${icon} text-primary me-1"></i> ${getCardTitle(mediaType, item.media_id)}`;
    }

    function buildDurationText(item) {
        if (parseInt(item.duration, 10) === -1) return '<i class="fas fa-infinity me-1"></i> Forever';
        if (item.type === 'video' || item.type === 'youtube') return '<i class="fas fa-play-circle me-1"></i> Full';
        return `${item.duration}s`;
    }

    function getSequenceThumbHtml(item) {
        if (item.survey_id) {
            return '<i class="fas fa-poll text-success"></i>';
        }
        if (item.template_id) {
            return '<i class="fas fa-object-group text-warning"></i>';
        }
        const mediaType = item.type || 'image';
        const mediaId = item.media_id;
        const mediaCard = mediaId ? document.querySelector(`.media-card[data-id="${mediaId}"][data-type="${mediaType}"]`) : null;

        if (mediaType === 'youtube') {
            const img = mediaCard ? mediaCard.querySelector('img') : null;
            const src = img ? img.getAttribute('src') : '';
            if (src) {
                return `
                    <img src="${src}" class="w-100 h-100" style="object-fit: cover;">
                    <div class="position-absolute top-0 end-0 p-1 pointer-events-none">
                        <div class="bg-white rounded-circle d-flex align-items-center justify-content-center shadow-sm" style="width: 16px; height: 16px;">
                            <i class="fab fa-youtube text-danger" style="font-size: 10px;"></i>
                        </div>
                    </div>
                `;
            }
            return '<i class="fab fa-youtube text-danger"></i>';
        }
        if (mediaType === 'image' || mediaType === 'qr') {
            const img = mediaCard ? mediaCard.querySelector('img') : null;
            const src = img ? img.getAttribute('src') : '';
            if (src) {
                const fit = mediaType === 'qr' ? 'contain' : 'cover';
                const extra = mediaType === 'qr' ? ' background: #fff; padding: 2px;' : '';
                return `<img src="${src}" class="w-100 h-100" style="object-fit: ${fit};${extra}">`;
            }
        }
        if (mediaType === 'video') {
            const video = mediaCard ? mediaCard.querySelector('video') : null;
            const src = video ? video.getAttribute('src') : '';
            if (src) {
                return `<video src="${src}" class="w-100 h-100 bg-dark" style="object-fit: cover;" preload="metadata"></video>`;
            }
            return '<i class="fas fa-video text-muted"></i>';
        }
        if (mediaType === 'audio') {
            return '<i class="fas fa-music text-primary"></i>';
        }
        if (mediaType === 'web') {
            const video = mediaCard ? mediaCard.querySelector('video') : null;
            const src = video ? video.getAttribute('src') : '';
            if (src) {
                return `<video src="${src}" class="w-100 h-100 bg-dark" style="object-fit: cover;" preload="metadata"></video>`;
            }
            return '<i class="fas fa-globe text-info"></i>';
        }
        return '<i class="fas fa-layer-group text-muted"></i>';
    }

    function appendDraftItem(item) {
        const list = document.getElementById('playlist-sequence');
        const emptyState = list.querySelector('.text-center.py-5.text-muted');
        if (emptyState) emptyState.remove();

        const isScheduled = item.start_time || item.end_time || (item.days_of_week && item.days_of_week !== "0,1,2,3,4,5,6");
        const row = document.createElement('div');
        row.className = 'list-group-item d-flex align-items-center p-2 draggable-item';
        row.dataset.id = `draft-${Date.now()}-${Math.floor(Math.random() * 10000)}`;
        row.dataset.mediaId = item.media_id || '';
        row.dataset.surveyId = item.survey_id || '';
        row.dataset.templateId = item.template_id || '';
        row.dataset.itemType = item.type || 'image';
        row.dataset.duration = item.duration;
        row.dataset.startDate = item.start_date || '';
        row.dataset.endDate = item.end_date || '';
        row.dataset.startTime = item.start_time || '';
        row.dataset.endTime = item.end_time || '';
        row.dataset.daysOfWeek = item.days_of_week || "0,1,2,3,4,5,6";

        row.innerHTML = `
            <div class="me-3 text-muted cursor-move"><i class="fas fa-grip-vertical"></i></div>
            <div class="me-3 bg-white rounded overflow-hidden position-relative border d-flex align-items-center justify-content-center" style="width: 60px; height: 40px;">
                ${getSequenceThumbHtml(item)}
            </div>
            <div class="flex-grow-1" style="min-width: 0;">
                <div class="d-flex justify-content-between align-items-center">
                    <h6 class="mb-0 text-truncate small fw-bold">${buildTitleHtml(item)}</h6>
                    ${isScheduled ? '<span class="badge bg-warning text-dark" style="font-size: 0.6rem;"><i class="far fa-clock"></i> Scheduled</span>' : ''}
                </div>
                <small class="text-muted">${buildDurationText(item)}</small>
            </div>
            <div class="d-flex flex-column ms-2">
                <button type="button" class="btn btn-link text-primary btn-sm p-0 edit-item-btn" title="Edit settings">
                    <i class="fas fa-pen"></i>
                </button>
                <button type="button" class="btn btn-link text-danger btn-sm p-0 remove-item-btn" title="Remove from draft">
                    <i class="fas fa-times"></i>
                </button>
            </div>
        `;

        list.appendChild(row);
        document.getElementById('itemCount').innerText = document.querySelectorAll('.draggable-item').length;
        hasUnsavedChanges = true;
    }

    function updateDraftItem(row, item) {
        row.dataset.duration = item.duration;
        row.dataset.startDate = item.start_date || '';
        row.dataset.endDate = item.end_date || '';
        row.dataset.startTime = item.start_time || '';
        row.dataset.endTime = item.end_time || '';
        row.dataset.daysOfWeek = item.days_of_week || "0,1,2,3,4,5,6";

        const isScheduled = item.start_time || item.end_time || (item.days_of_week && item.days_of_week !== "0,1,2,3,4,5,6");
        const durationEl = row.querySelector('small.text-muted');
        if (durationEl) durationEl.innerHTML = buildDurationText(item);

        let scheduleBadge = row.querySelector('.badge.bg-warning.text-dark');
        if (isScheduled && !scheduleBadge) {
            const titleWrap = row.querySelector('.d-flex.justify-content-between.align-items-center');
            if (titleWrap) {
                scheduleBadge = document.createElement('span');
                scheduleBadge.className = 'badge bg-warning text-dark';
                scheduleBadge.style.fontSize = '0.6rem';
                scheduleBadge.innerHTML = '<i class="far fa-clock"></i> Scheduled';
                titleWrap.appendChild(scheduleBadge);
            }
        } else if (!isScheduled && scheduleBadge) {
            scheduleBadge.remove();
        }

        hasUnsavedChanges = true;
    }

    function serializeDraftItems() {
        return Array.from(document.querySelectorAll('.draggable-item')).map((el) => ({
            media_id: el.dataset.mediaId ? parseInt(el.dataset.mediaId, 10) : null,
            survey_id: el.dataset.surveyId ? parseInt(el.dataset.surveyId, 10) : null,
            template_id: el.dataset.templateId ? parseInt(el.dataset.templateId, 10) : null,
            duration: el.dataset.duration ? parseInt(el.dataset.duration, 10) : 10,
            start_date: el.dataset.startDate || '',
            end_date: el.dataset.endDate || '',
            start_time: el.dataset.startTime || '',
            end_time: el.dataset.endTime || '',
            days_of_week: el.dataset.daysOfWeek || "0,1,2,3,4,5,6"
        }));
    }

    async function saveDraftAndExit() {
        try {
            isSaving = true;
            const items = serializeDraftItems();
            const response = await fetch(`/playlist/save/${playlistId}`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ items })
            });
            const result = await response.json();
            if (!response.ok || result.status !== 'success') {
                throw new Error(result.message || 'Failed to save playlist');
            }
            hasUnsavedChanges = false;
            window.location.href = playlistsUrl;
        } catch (err) {
            isSaving = false;
            alert('Could not save playlist changes. Please try again.');
        }
    }

    document.getElementById('playlist-sequence').addEventListener('click', (e) => {
        const editBtn = e.target.closest('.edit-item-btn');
        if (editBtn) {
            const row = editBtn.closest('.draggable-item');
            if (row) {
                editingItemElement = row;
                showDurationModal({ row });
            }
            return;
        }

        const btn = e.target.closest('.remove-item-btn');
        if (!btn) return;
        const row = btn.closest('.draggable-item');
        if (row) row.remove();
        document.getElementById('itemCount').innerText = document.querySelectorAll('.draggable-item').length;
        hasUnsavedChanges = true;
    });

    document.getElementById('doneBtn').addEventListener('click', saveDraftAndExit);

    window.addEventListener('beforeunload', (e) => {
        if (!hasUnsavedChanges || isSaving) return;
        e.preventDefault();
        e.returnValue = 'You have unsaved playlist changes. Leave without saving?';
    });

    new Sortable(document.getElementById('playlist-sequence'), {
        animation: 150,
        handle: '.cursor-move',
        ghostClass: 'bg-light',
        onEnd: function (evt) {
            hasUnsavedChanges = true;
        }
    });
