(function initPlaylistsPage(windowObj) {
    const app = windowObj.SignageOSApp;
    if (!app) return;

    app.pages.playlists = {
        init() {
            windowObj.switchView = function switchView(view) {
                return app.dashboard.switchView(view, {
                    storageKey: 'playlistsView',
                    defaultView: 'grid'
                });
            };

            windowObj.openRenameModal = function openRenameModal(id, currentName) {
                const modalEl = document.getElementById('renameModal');
                if (!modalEl || !windowObj.bootstrap) return;
                const form = document.getElementById('renameForm');
                if (!form) return;
                form.action = `/playlist/update/${id}`;
                document.getElementById('renameInput').value = currentName;
                windowObj.bootstrap.Modal.getOrCreateInstance(modalEl).show();
            };

            app.dashboard.initView({
                storageKey: 'playlistsView',
                defaultView: 'grid'
            });
        }
    };
})(window);
