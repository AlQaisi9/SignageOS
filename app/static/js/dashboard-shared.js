(function initSignageOSAppNamespace(windowObj) {
    const root = windowObj.SignageOSApp || {};
    root.ui = root.ui || {};
    root.dashboard = root.dashboard || {};
    root.utils = root.utils || {};
    root.pages = root.pages || {};
    windowObj.SignageOSApp = root;

    function applyDashboardViewPreference(view, options = {}) {
        const settings = {
            storageKey: '',
            defaultView: 'grid',
            gridId: 'gridView',
            listId: 'listView',
            btnGridId: 'btnGrid',
            btnListId: 'btnList',
            persist: true,
            afterSwitch: null,
            ...options
        };

        const normalizedView = view === 'list' ? 'list' : 'grid';
        const grid = document.getElementById(settings.gridId);
        const list = document.getElementById(settings.listId);
        const btnG = document.getElementById(settings.btnGridId);
        const btnL = document.getElementById(settings.btnListId);

        if (!grid || !list || !btnG || !btnL) {
            return normalizedView;
        }

        if (settings.persist && settings.storageKey) {
            try {
                windowObj.localStorage.setItem(settings.storageKey, normalizedView);
            } catch (error) {
                console.warn('View preference could not be saved:', error);
            }
        }

        const showGrid = normalizedView === 'grid';
        grid.classList.toggle('d-none', !showGrid);
        list.classList.toggle('d-none', showGrid);
        btnG.classList.toggle('btn-secondary', showGrid);
        btnG.classList.toggle('btn-light', !showGrid);
        btnL.classList.toggle('btn-secondary', !showGrid);
        btnL.classList.toggle('btn-light', showGrid);

        if (typeof settings.afterSwitch === 'function') {
            settings.afterSwitch(normalizedView);
        }

        return normalizedView;
    }

    function initDashboardViewPreference(options = {}) {
        const settings = {
            storageKey: '',
            defaultView: 'grid',
            ...options
        };

        let initialView = settings.defaultView === 'list' ? 'list' : 'grid';
        if (settings.storageKey) {
            try {
                const storedView = windowObj.localStorage.getItem(settings.storageKey);
                if (storedView === 'grid' || storedView === 'list') {
                    initialView = storedView;
                }
            } catch (error) {
                console.warn('View preference could not be restored:', error);
            }
        }

        return applyDashboardViewPreference(initialView, settings);
    }

    // Legacy compatibility for existing inline handlers and page scripts.
    windowObj.applyDashboardViewPreference = applyDashboardViewPreference;
    windowObj.initDashboardViewPreference = initDashboardViewPreference;

    root.dashboard.switchView = function switchView(view, options) {
        return applyDashboardViewPreference(view, options || {});
    };

    root.dashboard.initView = function initView(options) {
        return initDashboardViewPreference(options || {});
    };

    root.utils.copyText = async function copyText(value) {
        const text = String(value || '');
        if (!text) return false;
        if (navigator.clipboard && windowObj.isSecureContext) {
            await navigator.clipboard.writeText(text);
            return true;
        }
        const input = document.createElement('textarea');
        input.value = text;
        input.setAttribute('readonly', 'readonly');
        input.style.position = 'fixed';
        input.style.left = '-9999px';
        document.body.appendChild(input);
        input.select();
        let ok = false;
        try {
            ok = document.execCommand('copy');
        } catch (_error) {
            ok = false;
        }
        document.body.removeChild(input);
        return ok;
    };

    root.ui.openModalById = function openModalById(modalId) {
        const modalEl = document.getElementById(modalId);
        if (!modalEl || !windowObj.bootstrap) return null;
        const modal = windowObj.bootstrap.Modal.getOrCreateInstance(modalEl);
        modal.show();
        return modal;
    };

    function runPageInit() {
        const pageKey = (document.body?.dataset?.page || '').trim();
        if (!pageKey) return;
        const page = root.pages[pageKey];
        if (!page || typeof page.init !== 'function') return;
        page.init();
    }

    document.addEventListener('DOMContentLoaded', runPageInit);
})(window);
