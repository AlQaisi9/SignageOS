(function initScreensPage(windowObj) {
    const app = windowObj.SignageOSApp;
    if (!app) return;

    function copyToClipboard(text) {
        app.utils.copyText(text).then((ok) => {
            if (!ok) windowObj.alert('Could not copy URL');
        }).catch(() => windowObj.alert('Could not copy URL'));
    }

    function initLiveScreenStatus() {
        const OFFLINE_TIMEOUT_MS = 10000;
        const ids = Array.from(document.querySelectorAll('[data-screen-id]'))
            .map((el) => parseInt(el.dataset.screenId, 10))
            .filter((id) => Number.isInteger(id));
        const uniqueIds = Array.from(new Set(ids));
        if (!uniqueIds.length) return;

        const onlineCountEl = document.getElementById('onlineCount');
        const offlineCountEl = document.getElementById('offlineCount');
        const lastSeenById = {};

        document.querySelectorAll('[data-screen-id]').forEach((el) => {
            const id = parseInt(el.dataset.screenId, 10);
            if (!Number.isInteger(id) || lastSeenById[id] !== undefined) return;
            const iso = String(el.dataset.lastSeen || '').trim();
            const parsed = iso ? Date.parse(iso) : NaN;
            lastSeenById[id] = Number.isFinite(parsed) ? parsed : 0;
        });

        function applyStatus(id, isOnline) {
            document.querySelectorAll(`[data-screen-status-badge="${id}"]`).forEach((el) => {
                if (isOnline) {
                    el.className = 'badge bg-success bg-opacity-10 text-success border border-success px-2 py-1';
                    el.innerHTML = '<i class="fas fa-circle fa-xs me-1"></i> Online';
                } else {
                    el.className = 'badge bg-secondary bg-opacity-10 text-secondary border border-secondary px-2 py-1';
                    el.innerHTML = '<i class="fas fa-circle fa-xs me-1"></i> Offline';
                }
            });

            document.querySelectorAll(`[data-screen-device-icon="${id}"]`).forEach((el) => {
                if (isOnline) {
                    el.classList.remove('text-muted', 'opacity-25');
                    el.classList.add('text-success');
                } else {
                    el.classList.remove('text-success');
                    el.classList.add('text-muted', 'opacity-25');
                }
            });

            document.querySelectorAll(`[data-screen-device-dot="${id}"]`).forEach((el) => {
                el.classList.toggle('d-none', !isOnline);
            });

            document.querySelectorAll(`[data-screen-status-text="${id}"]`).forEach((el) => {
                el.innerHTML = isOnline
                    ? '<i class="fas fa-circle text-success me-1" style="font-size: 8px;"></i> Online'
                    : '<i class="fas fa-circle text-secondary me-1" style="font-size: 8px;"></i> Offline';
            });
        }

        function refreshStatusesFromLocalState() {
            const now = Date.now();
            let online = 0;
            uniqueIds.forEach((id) => {
                const lastSeen = lastSeenById[id] || 0;
                const isOnline = lastSeen > 0 && (now - lastSeen) < OFFLINE_TIMEOUT_MS;
                if (isOnline) online += 1;
                applyStatus(id, isOnline);
            });
            if (onlineCountEl) onlineCountEl.textContent = String(online);
            if (offlineCountEl) offlineCountEl.textContent = String(Math.max(uniqueIds.length - online, 0));
        }

        async function loadInitialSnapshot() {
            try {
                const res = await fetch(`/api/screens/status?ids=${uniqueIds.join(',')}`);
                if (!res.ok) return;
                const data = await res.json();
                const statuses = data.statuses || {};
                Object.keys(statuses).forEach((id) => {
                    const parsedId = parseInt(id, 10);
                    if (!Number.isInteger(parsedId) || !uniqueIds.includes(parsedId)) return;
                    const parsed = statuses[id]?.last_seen ? Date.parse(statuses[id].last_seen) : NaN;
                    if (Number.isFinite(parsed)) {
                        lastSeenById[parsedId] = parsed;
                    } else if (statuses[id]?.online === false) {
                        lastSeenById[parsedId] = 0;
                    }
                });
                refreshStatusesFromLocalState();
            } catch (err) {
                console.warn('Initial status snapshot failed', err);
            }
        }

        function attachSocketListener() {
            const statusSocket = windowObj.appSocket || (typeof windowObj.io === 'function' ? windowObj.io() : null);
            if (!statusSocket) {
                setTimeout(attachSocketListener, 150);
                return;
            }

            statusSocket.on('screen_status_update', (payload) => {
                const id = parseInt(payload?.screen_id, 10);
                if (!Number.isInteger(id) || !uniqueIds.includes(id)) return;
                if (payload?.online === false) {
                    lastSeenById[id] = 0;
                    refreshStatusesFromLocalState();
                    return;
                }
                const parsed = payload?.last_seen ? Date.parse(payload.last_seen) : NaN;
                if (Number.isFinite(parsed)) {
                    lastSeenById[id] = parsed;
                    refreshStatusesFromLocalState();
                }
            });
        }

        refreshStatusesFromLocalState();
        loadInitialSnapshot();
        attachSocketListener();
        setInterval(refreshStatusesFromLocalState, 5000);
    }

    app.pages.screens = {
        init() {
            windowObj.copyToClipboard = copyToClipboard;
            windowObj.switchView = function switchView(view) {
                return app.dashboard.switchView(view, {
                    storageKey: 'screensView',
                    defaultView: 'grid'
                });
            };
            app.dashboard.initView({
                storageKey: 'screensView',
                defaultView: 'grid'
            });
            initLiveScreenStatus();
        }
    };
})(window);
