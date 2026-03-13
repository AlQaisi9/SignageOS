(function initNotificationsPage(windowObj) {
    function bindNotificationsActions() {
        const root = document.getElementById('notificationsRoot');
        if (!root) return;
        const markAllUrl = root.dataset.markAllUrl || '/api/notifications/read-all';
        const markAllBtn = document.getElementById('markAllReadBtn');
        const markReadButtons = document.querySelectorAll('.js-mark-read');

        if (markAllBtn) {
            markAllBtn.addEventListener('click', () => {
                fetch(markAllUrl, { method: 'POST' }).then(() => windowObj.location.reload());
            });
        }

        markReadButtons.forEach((button) => {
            button.addEventListener('click', () => {
                const id = button.getAttribute('data-id');
                if (!id) return;
                fetch(`/api/notifications/read/${id}`, { method: 'POST' }).then(() => windowObj.location.reload());
            });
        });
    }

    const app = windowObj.SignageOSApp;
    if (app) {
        app.pages.notifications = { init: bindNotificationsActions };
    } else {
        document.addEventListener('DOMContentLoaded', bindNotificationsActions);
    }
})(window);
