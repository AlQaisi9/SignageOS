(function initGroupsPage(windowObj) {
    const app = windowObj.SignageOSApp;
    if (!app) return;

    app.pages.groups = {
        init() {
            windowObj.switchView = function switchView(view) {
                return app.dashboard.switchView(view, {
                    storageKey: 'groupsView',
                    defaultView: 'grid'
                });
            };
            app.dashboard.initView({
                storageKey: 'groupsView',
                defaultView: 'grid'
            });
        }
    };
})(window);
