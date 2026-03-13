(function initSurveysPage(windowObj) {
    const app = windowObj.SignageOSApp;
    if (!app) return;

    app.pages.surveys = {
        init() {
            windowObj.switchView = function switchView(view) {
                return app.dashboard.switchView(view, {
                    storageKey: 'surveysView',
                    defaultView: 'grid'
                });
            };

            windowObj.copyLink = async function copyLink(url) {
                const ok = await app.utils.copyText(url);
                windowObj.alert(ok ? 'Survey link copied to clipboard!' : 'Could not copy survey link.');
            };

            app.dashboard.initView({
                storageKey: 'surveysView',
                defaultView: 'grid'
            });
        }
    };
})(window);
