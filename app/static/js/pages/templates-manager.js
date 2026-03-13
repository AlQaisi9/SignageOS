(function initTemplatesManager(windowObj) {
    const app = windowObj.SignageOSApp;
    if (!app) return;

    app.pages.templatesManager = {
        init() {
            windowObj.switchView = function switchView(view) {
                return app.dashboard.switchView(view, {
                    storageKey: 'templatesView',
                    defaultView: 'grid'
                });
            };

            document.addEventListener('show.bs.dropdown', (event) => {
                const card = event.target.closest('.template-item');
                if (card) card.classList.add('dropdown-open');
            });

            document.addEventListener('hidden.bs.dropdown', (event) => {
                const card = event.target.closest('.template-item');
                if (card) card.classList.remove('dropdown-open');
            });

            app.dashboard.initView({
                storageKey: 'templatesView',
                defaultView: 'grid'
            });

            if (!windowObj.bootstrap) {
                console.error('Bootstrap is not available for template editor modal.');
                return;
            }

            const editorModalEl = document.getElementById('templateEditorModal');
            const editorFrame = document.getElementById('templateEditorFrame');
            const editorStatus = document.getElementById('templateEditorModalStatus');
            const editorModal = editorModalEl ? windowObj.bootstrap.Modal.getOrCreateInstance(editorModalEl) : null;
            let lastTrigger = null;
            let hasSavedDuringSession = false;

            function getEditorBridge() {
                try {
                    return editorFrame?.contentWindow?.templateEditorBridge || null;
                } catch (_error) {
                    return null;
                }
            }

            function currentEditorHasUnsavedChanges() {
                const bridge = getEditorBridge();
                return bridge && typeof bridge.hasUnsavedChanges === 'function'
                    ? !!bridge.hasUnsavedChanges()
                    : false;
            }

            function confirmEditorDiscard() {
                const bridge = getEditorBridge();
                if (bridge && typeof bridge.requestDiscardClose === 'function') {
                    return !!bridge.requestDiscardClose();
                }
                return !currentEditorHasUnsavedChanges() || windowObj.confirm('You have unsaved changes. Discard them and close the editor?');
            }

            async function refreshTemplateCollections() {
                try {
                    const response = await fetch(windowObj.location.pathname + windowObj.location.search, {
                        headers: { 'X-Requested-With': 'XMLHttpRequest' }
                    });
                    const html = await response.text();
                    const parser = new DOMParser();
                    const nextDoc = parser.parseFromString(html, 'text/html');
                    ['templateStatsRow', 'gridView', 'listView', 'templatePagination'].forEach((id) => {
                        const current = document.getElementById(id);
                        const incoming = nextDoc.getElementById(id);
                        if (!current || !incoming) return;
                        if (id === 'templatePagination') current.outerHTML = incoming.outerHTML;
                        else current.innerHTML = incoming.innerHTML;
                    });
                } catch (error) {
                    console.error('Failed to refresh templates list:', error);
                }
            }

            function setEditorStatus(message) {
                if (editorStatus) editorStatus.textContent = message;
            }

            function hideEditorModal() {
                if (editorModal) editorModal.hide();
            }

            function openTemplateEditor(url, trigger) {
                if (!editorFrame || !editorModalEl || !editorModal) return;
                if (editorModalEl.classList.contains('show') && !confirmEditorDiscard()) return;
                lastTrigger = trigger || document.activeElement;
                hasSavedDuringSession = false;
                setEditorStatus('Loading template designer...');
                editorFrame.src = url;
                editorModal.show();
            }

            async function submitEmbeddedForm(form) {
                const submitButton = form.querySelector('button[type="submit"], button:not([type])');
                const originalHtml = submitButton ? submitButton.innerHTML : '';
                if (submitButton) {
                    submitButton.disabled = true;
                    submitButton.innerHTML = '<i class="fas fa-spinner fa-spin me-2"></i>Loading...';
                }
                try {
                    const response = await fetch(form.action, {
                        method: 'POST',
                        body: new FormData(form)
                    });
                    const data = await response.json();
                    if (data.status !== 'success' || !data.edit_url) {
                        throw new Error(data.message || 'Unable to open the template editor.');
                    }
                    const createModalEl = document.getElementById('newTemplateModal');
                    const createModal = createModalEl ? windowObj.bootstrap.Modal.getOrCreateInstance(createModalEl) : null;
                    if (createModal) createModal.hide();
                    openTemplateEditor(data.edit_url, submitButton || form);
                    await refreshTemplateCollections();
                } catch (error) {
                    windowObj.alert(error.message || 'Unable to open the template editor.');
                } finally {
                    if (submitButton) {
                        submitButton.disabled = false;
                        submitButton.innerHTML = originalHtml;
                    }
                }
            }

            document.addEventListener('click', (event) => {
                const launcher = event.target.closest('.template-editor-launcher');
                if (launcher) {
                    event.preventDefault();
                    openTemplateEditor(launcher.dataset.templateEditUrl, launcher);
                    return;
                }

                if (event.target.closest('#templateEditorCloseBtn')) {
                    if (confirmEditorDiscard()) hideEditorModal();
                    return;
                }

                if (event.target.closest('#templateEditorSaveBtn')) {
                    getEditorBridge()?.requestSave?.();
                    return;
                }

                if (event.target.closest('#templateEditorSettingsBtn')) {
                    getEditorBridge()?.openSettings?.();
                }
            });

            document.addEventListener('submit', (event) => {
                const form = event.target;
                if (form?.id === 'newTemplateForm') {
                    event.preventDefault();
                    submitEmbeddedForm(form);
                    return;
                }
                if (form?.classList.contains('js-template-duplicate-form')) {
                    event.preventDefault();
                    submitEmbeddedForm(form);
                }
            });

            editorModalEl?.addEventListener('hidePrevented.bs.modal', () => {
                if (confirmEditorDiscard()) hideEditorModal();
            });

            editorModalEl?.addEventListener('hidden.bs.modal', async () => {
                if (hasSavedDuringSession) await refreshTemplateCollections();
                setEditorStatus('Create, edit, and save designs without leaving this page.');
                if (lastTrigger && typeof lastTrigger.focus === 'function') lastTrigger.focus();
            });

            windowObj.addEventListener('message', async (event) => {
                if (event.origin !== windowObj.location.origin || !event.data || event.data.source !== 'template-editor') return;
                if (event.data.type === 'dirty-state') {
                    setEditorStatus(event.data.payload?.dirty ? 'Unsaved changes' : 'All changes saved');
                    return;
                }
                if (event.data.type === 'saved') {
                    hasSavedDuringSession = true;
                    setEditorStatus(`Saved${event.data.payload?.template?.name ? `: ${event.data.payload.template.name}` : ''}`);
                    await refreshTemplateCollections();
                    return;
                }
                if (event.data.type === 'close-request' && confirmEditorDiscard()) {
                    hideEditorModal();
                }
            });
        }
    };
})(window);
