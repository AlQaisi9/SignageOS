function identifyAllScreens() {
    if(!confirm("Show identity overlay on ALL connected screens?")) return;
    
    // Optional: Change button text temporarily
    const btn = event.currentTarget;
    const originalHtml = btn.innerHTML;
    btn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Sending...';
    btn.disabled = true;

    fetch('/screen/identify/all', { method: 'POST' })
        .then(response => response.json())
        .then(data => {
            console.log(data.message);
            // Restore button
            setTimeout(() => {
                btn.innerHTML = originalHtml;
                btn.disabled = false;
            }, 1000);
        })
        .catch(err => {
            console.error(err);
            btn.innerHTML = originalHtml;
            btn.disabled = false;
        });
}

const socket = io();
window.appSocket = socket;

// Listen for moderation updates
socket.on('update_moderation_count', function() {
    refreshModerationBadge();
});
socket.on('update_notifications', function() {
    refreshNotifications();
});
socket.on('force_logout', function(payload) {
    const message = payload && payload.message ? payload.message : 'Your session has ended.';
    if (message) {
        window.alert(message);
    }
    window.location.assign('/logout');
});

function refreshModerationBadge() {
    const badgePc = document.getElementById('nav-moderation-badge-pc');
    const badgeMobile = document.getElementById('nav-moderation-badge-mobile');
    
    fetch('/api/moderation/count')
        .then(res => res.json())
        .then(data => {
            const count = data.count;

            if (badgePc) {
                badgePc.innerText = count;
                // If count is 0, add d-none. If count > 0, remove d-none.
                if (count > 0) {
                    badgePc.classList.remove('d-none');
                } else {
                    badgePc.classList.add('d-none');
                }
            }

            if (badgeMobile) {
                if (count > 0) {
                    badgeMobile.classList.remove('d-none');
                } else {
                    badgeMobile.classList.add('d-none');
                }
            }
        })
        .catch(err => console.error("Badge update failed", err));
}

function escapeHtml(value) {
    return String(value || '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#039;');
}

function refreshNotifications() {
    const unreadBadge = document.getElementById('notificationUnreadBadge');
    const list = document.getElementById('notificationDropdownList');
    if (!unreadBadge || !list) return;

    fetch('/api/notifications/recent')
        .then((res) => res.json())
        .then((data) => {
            const unread = Number(data.unread_count || 0);
            unreadBadge.textContent = unread;
            unreadBadge.classList.toggle('d-none', unread <= 0);

            const items = Array.isArray(data.items) ? data.items : [];
            if (!items.length) {
                list.innerHTML = '<div class="px-3 py-3 text-muted small">No recent notifications.</div>';
                return;
            }

            list.innerHTML = items.map((item) => {
                const classes = item.is_read ? 'notification-item' : 'notification-item unread';
                const href = item.action_url || '/notifications';
                return `
                    <a href="${escapeHtml(href)}" class="${classes} text-decoration-none d-block js-notification-item" data-id="${item.id}">
                        <div class="notification-item-title">${escapeHtml(item.title)}</div>
                        <div class="notification-item-message">${escapeHtml(item.message)}</div>
                        <div class="notification-item-time mt-1">${escapeHtml(item.created_at || '')}</div>
                    </a>
                `;
            }).join('');
        })
        .catch((err) => console.error('Notification refresh failed', err));
}

document.addEventListener('DOMContentLoaded', function() {
    const bell = document.getElementById('notificationBellBtn');
    const list = document.getElementById('notificationDropdownList');
    const markAll = document.getElementById('notificationMarkAllRead');

    if (bell) {
        const dropdownRoot = bell.closest('.dropdown');
        if (dropdownRoot) {
            dropdownRoot.addEventListener('show.bs.dropdown', refreshNotifications);
        }
        refreshNotifications();
        setInterval(refreshNotifications, 45000);
    }

    if (markAll) {
        markAll.addEventListener('click', function(event) {
            event.preventDefault();
            fetch('/api/notifications/read-all', { method: 'POST' })
                .then(() => refreshNotifications());
        });
    }

    if (list) {
        list.addEventListener('click', function(event) {
            const link = event.target.closest('.js-notification-item');
            if (!link) return;
            const id = link.getAttribute('data-id');
            if (!id) return;
            fetch(`/api/notifications/read/${id}`, { method: 'POST', keepalive: true }).catch(() => {});
        });
    }
});
