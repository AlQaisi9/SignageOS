(function initDashboardIndex(windowObj) {
    function updateClock() {
        const clock = document.getElementById('clock');
        const date = document.getElementById('date');
        if (!clock || !date) return;
        const now = new Date();
        const timeString = now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
        const dateString = now.toLocaleDateString([], { weekday: 'long', month: 'short', day: 'numeric' });
        clock.innerText = timeString;
        date.innerText = dateString;
    }

    const app = windowObj.SignageOSApp;
    if (app) {
        app.pages.dashboardIndex = {
            init() {
                updateClock();
                windowObj.setInterval(updateClock, 1000);
            }
        };
        return;
    }

    document.addEventListener('DOMContentLoaded', () => {
        updateClock();
        windowObj.setInterval(updateClock, 1000);
    });
})(window);
