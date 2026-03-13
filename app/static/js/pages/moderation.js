(function initModerationPage(windowObj) {
    const app = windowObj.SignageOSApp;
    if (!app) return;

    app.pages.moderation = {
        init() {
            const root = document.getElementById('moderationRoot');
            const hasMedia = root?.dataset?.hasMedia === '1';
            let selectedIds = new Set();

            windowObj.switchView = function switchView(view) {
                return app.dashboard.switchView(view, {
                    storageKey: 'modView',
                    defaultView: 'grid'
                });
            };

            windowObj.toggleSelect = function toggleSelect(id) {
                if (selectedIds.has(id)) selectedIds.delete(id);
                else selectedIds.add(id);
                updateUI();
            };

            windowObj.submitBulk = function submitBulk(action) {
                if (!windowObj.confirm(`Confirm ${action} for selected items?`)) return;
                const form = document.getElementById('bulkForm');
                if (!form) return;
                document.getElementById('bulkActionInput').value = action;
                form.querySelectorAll('input[name="media_ids"]').forEach((e) => e.remove());
                selectedIds.forEach((id) => {
                    const el = document.createElement('input');
                    el.type = 'hidden';
                    el.name = 'media_ids';
                    el.value = id;
                    form.appendChild(el);
                });
                form.submit();
            };

            windowObj.openPreview = function openPreview(event, type, url, title) {
                event.stopPropagation();
                const container = document.getElementById('previewContent');
                const titleEl = document.getElementById('previewTitle');
                if (!container || !titleEl || !windowObj.bootstrap) return;
                titleEl.innerText = title;
                container.innerHTML = '';
                let el = null;
                if (type === 'image') {
                    el = document.createElement('img');
                    el.src = url;
                    el.className = 'preview-media-element';
                } else if (type === 'video') {
                    el = document.createElement('video');
                    el.src = url;
                    el.controls = true;
                    el.autoplay = true;
                    el.className = 'preview-media-element';
                } else if (type === 'youtube') {
                    el = document.createElement('iframe');
                    el.src = `https://www.youtube.com/embed/${url}?autoplay=1`;
                    el.className = 'preview-youtube-iframe';
                } else if (type === 'web') {
                    el = document.createElement('iframe');
                    el.src = url;
                    el.className = 'preview-web-iframe';
                }
                if (el) container.appendChild(el);
                const modalEl = document.getElementById('previewModal');
                const modal = windowObj.bootstrap.Modal.getOrCreateInstance(modalEl);
                modal.show();
                modalEl.addEventListener('hidden.bs.modal', function clearPreview() {
                    container.innerHTML = '';
                }, { once: true });
            };

            windowObj.handleApproveClick = async function handleApproveClick(event, mediaId, filename, folderId) {
                if (event) {
                    event.preventDefault();
                    event.stopPropagation();
                }
                try {
                    const fetchUrl = folderId ? `/api/folder/${folderId}/files` : '/api/folder/root/files';
                    const response = await fetch(fetchUrl);
                    const existingFiles = await response.json();
                    const conflict = existingFiles.find((f) => f.name.toLowerCase() === filename.toLowerCase());
                    if (!conflict) {
                        performApprove(mediaId);
                        return;
                    }
                    const decision = await showConflictModal(filename);
                    if (decision === 'replace') {
                        await fetch(`/media/delete/${conflict.id}`, {
                            method: 'POST',
                            headers: { 'X-Requested-With': 'XMLHttpRequest' }
                        });
                        performApprove(mediaId);
                    } else if (decision === 'keep') {
                        const newName = generateUniqueNameForTarget(filename, existingFiles);
                        const renameData = new FormData();
                        renameData.append('name', newName);
                        await fetch(`/media/rename/${mediaId}`, {
                            method: 'POST',
                            body: renameData
                        });
                        performApprove(mediaId);
                    }
                } catch (err) {
                    console.error('Moderation error:', err);
                    performApprove(mediaId);
                }
            };

            function updateUI() {
                document.querySelectorAll('.visual-checkbox').forEach((cb) => {
                    const id = parseInt(cb.id.split('-').pop(), 10);
                    const checked = selectedIds.has(id);
                    cb.checked = checked;
                    const card = document.getElementById(`card-${id}`);
                    if (card) card.classList.toggle('selected', checked);
                    const row = document.getElementById(`row-${id}`);
                    if (row) row.classList.toggle('table-primary', checked);
                });

                const actions = document.getElementById('bulkActions');
                const emptyHint = document.getElementById('emptyStateHint');
                const selectedCountEl = document.getElementById('selectedCount');
                if (selectedCountEl) selectedCountEl.innerText = selectedIds.size;
                if (!actions) return;

                if (selectedIds.size > 0) {
                    actions.classList.remove('d-none');
                    actions.classList.add('d-flex');
                    if (emptyHint) emptyHint.classList.add('d-none');
                    return;
                }
                actions.classList.add('d-none');
                actions.classList.remove('d-flex');
                if (emptyHint && hasMedia) emptyHint.classList.remove('d-none');
            }

            function performApprove(id) {
                const form = document.createElement('form');
                form.method = 'POST';
                form.action = `/media/approve/${id}`;
                document.body.appendChild(form);
                form.submit();
            }

            function showConflictModal(filename) {
                return new Promise((resolve) => {
                    if (!windowObj.bootstrap) {
                        resolve('cancel');
                        return;
                    }
                    document.getElementById('conflictFileName').innerText = filename;
                    const modalEl = document.getElementById('conflictModal');
                    const modal = windowObj.bootstrap.Modal.getOrCreateInstance(modalEl);
                    const btnKeep = document.getElementById('btnKeepBoth');
                    const btnReplace = document.getElementById('btnReplace');
                    btnKeep.onclick = () => {
                        modal.hide();
                        resolve('keep');
                    };
                    btnReplace.onclick = () => {
                        modal.hide();
                        resolve('replace');
                    };
                    modalEl.addEventListener('hidden.bs.modal', () => resolve('cancel'), { once: true });
                    modal.show();
                });
            }

            function generateUniqueNameForTarget(originalName, targetList) {
                let counter = 1;
                const parts = originalName.split('.');
                const ext = parts.length > 1 ? `.${parts.pop()}` : '';
                const base = parts.join('.');
                let newName = originalName;
                while (targetList.some((m) => m.name.toLowerCase() === newName.toLowerCase())) {
                    newName = `${base}_${counter}${ext}`;
                    counter += 1;
                }
                return newName;
            }

            app.dashboard.initView({
                storageKey: 'modView',
                defaultView: 'grid'
            });
        }
    };
})(window);
