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
