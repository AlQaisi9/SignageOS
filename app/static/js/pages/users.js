(function initUsersPage(windowObj) {
    const app = windowObj.SignageOSApp;
    if (!app) return;

    app.pages.users = {
        init() {
            windowObj.switchView = function switchView(view) {
                return app.dashboard.switchView(view, {
                    storageKey: 'usersView',
                    defaultView: 'list'
                });
            };

            windowObj.filterUsers = function filterUsers() {
                const input = (document.getElementById('userSearch')?.value || '').toLowerCase();
                document.querySelectorAll('.user-item').forEach((item) => {
                    const name = String(item.getAttribute('data-name') || '');
                    item.classList.toggle('d-none', !name.includes(input));
                });
            };

            app.dashboard.initView({
                storageKey: 'usersView',
                defaultView: 'list'
            });

            const editUserModalEl = document.getElementById('editUserModal');
            if (!editUserModalEl) return;
            editUserModalEl.addEventListener('show.bs.modal', (event) => {
                const trigger = event.relatedTarget;
                if (!trigger) return;
                const id = trigger.getAttribute('data-user-id');
                const form = document.getElementById('editUserForm');
                if (!form || !id) return;
                form.action = `/users/update/${id}`;
                document.getElementById('editFirstName').value = trigger.getAttribute('data-user-first-name') || '';
                document.getElementById('editLastName').value = trigger.getAttribute('data-user-last-name') || '';
                document.getElementById('editUsername').value = trigger.getAttribute('data-user-username') || '';
                document.getElementById('editEmail').value = trigger.getAttribute('data-user-email') || '';
                document.getElementById('editRole').value = trigger.getAttribute('data-user-role') || 'uploader';
                document.getElementById('editDept').value = (trigger.getAttribute('data-user-dept') || '').toString();
            });
        }
    };
})(window);
