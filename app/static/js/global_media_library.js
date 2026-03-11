(function () {
    class GlobalMediaLibrary {
        constructor() {
            this.el = document.getElementById('globalMediaLibraryModal');
            if (!this.el) return;
            this.modal = bootstrap.Modal.getOrCreateInstance(this.el);

            this.title = document.getElementById('gmlTitle');
            this.backBtn = document.getElementById('gmlBackBtn');
            this.homeBtn = document.getElementById('gmlHomeBtn');
            this.pathCrumb = document.getElementById('gmlPathCrumb');
            this.pathPill = document.getElementById('gmlCurrentPath');
            this.searchInput = document.getElementById('gmlSearchInput');
            this.newFolderBtn = document.getElementById('gmlNewFolderBtn');
            this.newFolderModalEl = document.getElementById('gmlNewFolderModal');
            this.newFolderModal = this.newFolderModalEl ? bootstrap.Modal.getOrCreateInstance(this.newFolderModalEl) : null;
            this.newFolderForm = document.getElementById('gmlNewFolderForm');
            this.newFolderInput = document.getElementById('gmlNewFolderInput');
            this.newFolderParentInput = document.getElementById('gmlNewFolderParent');
            this.newFolderSubmit = document.getElementById('gmlNewFolderSubmit');
            this.uploadBtn = document.getElementById('gmlUploadBtn');
            this.fileInput = document.getElementById('gmlFileInput');
            this.btnGrid = document.getElementById('gmlBtnGrid');
            this.btnList = document.getElementById('gmlBtnList');
            this.loader = document.getElementById('gmlLoader');
            this.emptyState = document.getElementById('gmlEmptyState');
            this.emptyStateBody = document.getElementById('gmlEmptyStateBody');
            this.foldersGrid = document.getElementById('gmlFoldersGrid');
            this.mediaGrid = document.getElementById('gmlMediaGrid');
            this.mediaList = document.getElementById('gmlMediaList');
            this.mediaListBody = document.getElementById('gmlMediaListBody');

            this.currentFolderId = null;
            this.parentId = null;
            this.query = '';
            this.viewMode = 'grid';
            this.options = {};
            this.resolve = null;
            this.searchTimer = null;

            this.bindEvents();
        }

        bindEvents() {
            this.backBtn?.addEventListener('click', () => this.load(this.parentId));
            this.homeBtn?.addEventListener('click', (e) => {
                e.preventDefault();
                this.query = '';
                if (this.searchInput) this.searchInput.value = '';
                this.load(null);
            });
            this.searchInput?.addEventListener('input', (e) => {
                clearTimeout(this.searchTimer);
                this.searchTimer = setTimeout(() => {
                    this.query = (e.target.value || '').trim();
                    this.load(this.currentFolderId);
                }, 300);
            });

            this.newFolderBtn?.addEventListener('click', () => this.openNewFolderModal());
            this.newFolderForm?.addEventListener('submit', async (e) => {
                e.preventDefault();
                await this.submitNewFolder();
            });
            this.newFolderModalEl?.addEventListener('shown.bs.modal', () => {
                this.newFolderInput?.focus();
            });
            this.newFolderModalEl?.addEventListener('hidden.bs.modal', () => {
                this.newFolderForm?.reset();
            });

            this.uploadBtn?.addEventListener('click', () => this.fileInput?.click());
            this.fileInput?.addEventListener('change', () => this.uploadSelectedFile());
            this.btnGrid?.addEventListener('click', () => this.switchView('grid'));
            this.btnList?.addEventListener('click', () => this.switchView('list'));

            this.el?.addEventListener('hidden.bs.modal', () => {
                if (this.resolve) this.resolve(null);
                this.resolve = null;
            });
        }

        open(options = {}) {
            if (!this.el) return Promise.resolve(null);

            const defaults = {
                title: 'Media Library',
                imagesOnly: false,
                allowUpload: true,
                allowCreateFolder: true,
                accept: '',
            };
            this.options = { ...defaults, ...options };
            this.currentFolderId = null;
            this.parentId = null;
            this.query = '';
            this.viewMode = 'grid';
            if (this.searchInput) this.searchInput.value = '';

            const safeTitle = this.escapeHtml(this.options.title || 'Media Library');
            this.title.innerHTML = `<i class="fas fa-images text-primary me-2"></i>${safeTitle}`;
            this.newFolderBtn.classList.toggle('d-none', !this.options.allowCreateFolder);
            this.uploadBtn.classList.toggle('d-none', !this.options.allowUpload);
            this.fileInput.setAttribute('accept', this.options.accept || '');
            this.fileInput.value = '';
            this.switchView('grid');

            this.modal.show();
            this.load(null);

            return new Promise((resolve) => {
                this.resolve = resolve;
            });
        }

        async load(folderId) {
            this.currentFolderId = folderId || null;
            this.toggleLoading(true);
            this.foldersGrid.innerHTML = '';
            this.mediaGrid.innerHTML = '';
            if (this.mediaListBody) this.mediaListBody.innerHTML = '';

            const params = new URLSearchParams();
            if (this.currentFolderId) params.set('folder_id', String(this.currentFolderId));
            if (this.query) params.set('q', this.query);
            if (this.options.imagesOnly) params.set('images_only', '1');

            try {
                const res = await fetch(`/api/media_library/browser?${params.toString()}`);
                const data = await res.json();
                if (!res.ok || data.status !== 'success') throw new Error(data.message || 'Load failed');

                this.parentId = data.parent_id;
                this.backBtn.classList.toggle('d-none', !(this.currentFolderId || this.query));
                this.pathCrumb?.classList.toggle('d-none', !(this.currentFolderId || this.query));
                const safeQuery = this.escapeHtml(this.query);
                const safeFolderName = this.escapeHtml(data.current_folder_name || 'Root');
                this.pathPill.innerHTML = this.query
                    ? `<i class="fas fa-search me-1"></i> "${safeQuery}"`
                    : `<i class="fas fa-folder-open me-1"></i> ${safeFolderName}`;

                this.renderFolders(data.folders || []);
                this.renderMedia(data.media || []);
                this.renderMediaList(data.folders || [], data.media || []);
                const isSearching = !!this.query;
                const isEmpty = (data.folders || []).length === 0 && (data.media || []).length === 0;
                this.renderEmptyState(isSearching);
                this.emptyState.classList.toggle('d-none', !isEmpty);
            } catch (err) {
                this.renderEmptyState(!!this.query);
                this.emptyState.classList.remove('d-none');
            } finally {
                this.toggleLoading(false);
            }
        }

        renderEmptyState(isSearching) {
            if (!this.emptyStateBody) return;
            if (isSearching) {
                this.emptyStateBody.innerHTML = `
                    <div class="empty-icon-circle text-primary">
                        <i class="fas fa-cloud-upload-alt fa-3x"></i>
                    </div>
                    <h4 class="fw-bold text-dark">It's empty here</h4>
                    <p class="text-muted mb-4">
                        No results found for "<strong>${this.escapeHtml(this.query)}</strong>".
                    </p>
                    <a href="#" id="gmlClearSearchBtn" class="btn btn-secondary">Clear Search</a>
                `;
                const clearBtn = document.getElementById('gmlClearSearchBtn');
                clearBtn?.addEventListener('click', (e) => {
                    e.preventDefault();
                    this.query = '';
                    if (this.searchInput) this.searchInput.value = '';
                    this.load(this.currentFolderId);
                });
                return;
            }

            const addButton = this.options.allowUpload ? `
                    <button id="gmlEmptyAddBtn" class="btn btn-primary">
                        <i class="fas fa-plus me-2"></i>Add Content
                    </button>
            ` : '';
            const folderButton = this.options.allowCreateFolder ? `
                    <button id="gmlEmptyFolderBtn" class="btn btn-outline-secondary">
                        <i class="fas fa-folder-plus me-2"></i>New Folder
                    </button>
            ` : '';
            const actions = (addButton || folderButton) ? `
                <div class="d-flex justify-content-center gap-2">
                    ${addButton}
                    ${folderButton}
                </div>
            ` : '';

            this.emptyStateBody.innerHTML = `
                <div class="empty-icon-circle text-primary">
                    <i class="fas fa-cloud-upload-alt fa-3x"></i>
                </div>
                <h4 class="fw-bold text-dark">It's empty here</h4>
                <p class="text-muted mb-4">
                    Drag and drop files anywhere to upload, or create a new folder to get started.
                </p>
                ${actions}
            `;
            document.getElementById('gmlEmptyAddBtn')?.addEventListener('click', () => this.fileInput?.click());
            document.getElementById('gmlEmptyFolderBtn')?.addEventListener('click', () => this.newFolderBtn?.click());
        }

        openNewFolderModal() {
            if (!this.options.allowCreateFolder || !this.newFolderModal) return;
            if (this.newFolderParentInput) {
                this.newFolderParentInput.value = this.currentFolderId ? String(this.currentFolderId) : '';
            }
            this.newFolderModal.show();
        }

        async submitNewFolder() {
            const name = (this.newFolderInput?.value || '').trim();
            if (!name) {
                this.newFolderInput?.focus();
                return;
            }

            const form = new FormData();
            form.append('name', name);
            if (this.currentFolderId) form.append('parent_id', String(this.currentFolderId));

            if (this.newFolderSubmit) this.newFolderSubmit.disabled = true;
            try {
                const res = await fetch('/api/media_library/folders', { method: 'POST', body: form });
                const data = await res.json();
                if (!res.ok || data.status !== 'success') {
                    alert(data.message || 'Could not create folder');
                    return;
                }
                this.newFolderModal?.hide();
                this.load(this.currentFolderId);
            } catch (err) {
                alert('Could not create folder');
            } finally {
                if (this.newFolderSubmit) this.newFolderSubmit.disabled = false;
            }
        }

        renderFolders(folders) {
            this.foldersGrid.innerHTML = '';
            folders.forEach((f) => {
                const folderName = this.escapeHtml(f.name);
                const col = document.createElement('div');
                col.className = 'col-6 col-md-4 col-lg-3 col-xl-2';
                col.innerHTML = `
                    <div class="card h-100 border-0 shadow-sm position-relative folder-card cursor-pointer">
                        <div class="text-decoration-none bg-light border-bottom rounded-top d-flex align-items-center justify-content-center py-4">
                            <i class="fas fa-folder fa-4x text-warning"></i>
                        </div>
                        <div class="card-body p-2 d-flex flex-column">
                            <div class="d-flex justify-content-between align-items-start">
                                <h6 class="text-truncate small fw-bold mb-1 w-100" title="${folderName}">${folderName}</h6>
                            </div>
                            <div class="mt-auto d-flex justify-content-between align-items-end">
                                <div class="d-flex flex-column" style="width: 100%;">
                                    <small class="text-muted file-type-label">FOLDER</small>
                                </div>
                            </div>
                        </div>
                    </div>
                `;
                col.firstElementChild.addEventListener('click', () => this.load(f.id));
                this.foldersGrid.appendChild(col);
            });
        }

        renderMedia(media) {
            this.mediaGrid.innerHTML = '';
            media.forEach((m) => {
                const col = document.createElement('div');
                col.className = 'col-6 col-md-4 col-lg-3 col-xl-2';
                const mediaName = this.escapeHtml(m.name);
                const mediaType = this.escapeHtml((m.type || '').toUpperCase());
                const mediaUser = this.escapeHtml(m.user || 'System');
                const mediaUrl = this.escapeAttr(m.url || '');
                const youtubeId = m.type === 'youtube' ? this.escapeAttr((m.url || '').split('/').pop()) : '';
                const thumb = m.type === 'image'
                    ? `<img src="${mediaUrl}" class="media-cover">`
                    : m.type === 'video'
                        ? `<video src="${mediaUrl}#t=0.5" class="w-100 h-100 media-cover" preload="metadata"></video>`
                        : m.type === 'audio'
                            ? `<div class="d-flex align-items-center justify-content-center h-100 bg-white text-primary"><i class="fas fa-file-audio fa-3x"></i></div>`
                        : m.type === 'youtube'
                            ? `<img src="https://img.youtube.com/vi/${youtubeId}/mqdefault.jpg" class="media-cover">`
                            : `<div class="d-flex align-items-center justify-content-center h-100 text-muted"><i class="fas fa-file-alt fa-3x"></i></div>`;

                col.innerHTML = `
                    <div class="card h-100 border-0 shadow-sm position-relative selection-card cursor-pointer">
                        <div class="ratio ratio-16x9 bg-light border-bottom rounded-top overflow-hidden">
                            ${thumb}
                        </div>
                        <div class="card-body p-2 d-flex flex-column">
                            <div class="d-flex justify-content-between align-items-start">
                                <h6 class="text-truncate small fw-bold mb-1 w-100" title="${mediaName}">${mediaName}</h6>
                            </div>
                            <div class="mt-auto d-flex justify-content-between align-items-end">
                                <div class="d-flex flex-column" style="width: 100%;">
                                    <small class="text-muted file-type-label">${mediaType}</small>
                                    <small class="text-muted text-truncate" style="font-size: 0.65rem;">
                                        <i class="fas fa-user-tag me-1"></i> ${mediaUser}
                                    </small>
                                </div>
                            </div>
                        </div>
                    </div>
                `;
                col.querySelector('.selection-card').addEventListener('click', () => this.select(m));
                this.mediaGrid.appendChild(col);
            });
        }

        renderMediaList(folders, media) {
            if (!this.mediaListBody) return;
            this.mediaListBody.innerHTML = '';

            folders.forEach((f) => {
                const tr = document.createElement('tr');
                tr.className = 'cursor-pointer';
                const folderName = this.escapeHtml(f.name || '');
                tr.innerHTML = `
                    <td><i class="fas fa-folder text-warning fa-lg"></i></td>
                    <td><strong>${folderName}</strong></td>
                    <td class="d-none d-md-table-cell">-</td>
                    <td class="d-none d-md-table-cell">-</td>
                    <td class="text-end">-</td>
                `;
                tr.addEventListener('click', () => this.load(f.id));
                this.mediaListBody.appendChild(tr);
            });

            media.forEach((m) => {
                const tr = document.createElement('tr');
                const mediaName = this.escapeHtml(m.name);
                const mediaUser = this.escapeHtml(m.user || '-');
                const mediaDate = this.escapeHtml(m.date || '-');
                const mediaUrl = this.escapeAttr(m.url || '');
                const thumb = m.type === 'image'
                    ? `<img src="${mediaUrl}" style="width: 60px; height: 40px; object-fit: cover;" class="rounded border">`
                    : m.type === 'audio'
                        ? `<div class="d-flex align-items-center justify-content-center rounded border bg-white" style="width: 60px; height: 40px;"><i class="fas fa-file-audio text-primary"></i></div>`
                    : `<i class="fas fa-file-alt text-muted"></i>`;
                tr.innerHTML = `
                    <td>${thumb}</td>
                    <td><div class="text-truncate" style="max-width: 220px;" title="${mediaName}">${mediaName}</div></td>
                    <td class="d-none d-md-table-cell"><small class="text-muted">${mediaUser}</small></td>
                    <td class="d-none d-md-table-cell"><small class="text-muted">${mediaDate}</small></td>
                    <td class="text-end">
                        <button type="button" class="btn btn-sm btn-primary py-0 px-2"><i class="fas fa-plus"></i></button>
                    </td>
                `;
                tr.querySelector('button').addEventListener('click', (e) => {
                    e.stopPropagation();
                    this.select(m);
                });
                tr.addEventListener('click', () => this.select(m));
                this.mediaListBody.appendChild(tr);
            });
        }

        switchView(mode) {
            this.viewMode = mode;
            const isGrid = mode === 'grid';
            this.btnGrid?.classList.toggle('btn-secondary', isGrid);
            this.btnGrid?.classList.toggle('btn-light', !isGrid);
            this.btnList?.classList.toggle('btn-secondary', !isGrid);
            this.btnList?.classList.toggle('btn-light', isGrid);
            this.mediaGrid.classList.toggle('d-none', !isGrid);
            this.foldersGrid.classList.toggle('d-none', !isGrid);
            this.mediaList.classList.toggle('d-none', isGrid);
        }

        async uploadSelectedFile() {
            if (!this.fileInput.files || !this.fileInput.files.length) return;
            const form = new FormData();
            form.append('file', this.fileInput.files[0]);
            if (this.currentFolderId) form.append('folder_id', String(this.currentFolderId));
            if (this.options.imagesOnly) form.append('images_only', '1');

            this.toggleLoading(true);
            try {
                const res = await fetch('/api/media_library/upload', { method: 'POST', body: form });
                const data = await res.json();
                if (!res.ok || data.status !== 'success') {
                    alert(data.message || 'Upload failed');
                    return;
                }
                this.fileInput.value = '';
                this.load(this.currentFolderId);
            } catch (err) {
                alert('Upload failed');
            } finally {
                this.toggleLoading(false);
            }
        }

        select(item) {
            this.modal.hide();
            if (this.resolve) this.resolve(item);
            this.resolve = null;
        }

        toggleLoading(isLoading) {
            this.loader.classList.toggle('d-none', !isLoading);
        }

        escapeHtml(value) {
            return String(value || '')
                .replaceAll('&', '&amp;')
                .replaceAll('<', '&lt;')
                .replaceAll('>', '&gt;')
                .replaceAll('"', '&quot;')
                .replaceAll("'", '&#39;');
        }

        escapeAttr(value) {
            return this.escapeHtml(value).replaceAll('`', '&#96;');
        }
    }

    window.globalMediaLibrary = new GlobalMediaLibrary();
})();
