(function initScreenActions(windowObj) {
    function identifyAllScreens(evt) {
        if (!windowObj.confirm('Show identity overlay on ALL connected screens?')) return;

        const trigger = evt?.currentTarget || windowObj.event?.currentTarget || null;
        const originalHtml = trigger ? trigger.innerHTML : '';
        if (trigger) {
            trigger.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Sending...';
            trigger.disabled = true;
        }

        fetch('/screen/identify/all', { method: 'POST' })
            .then((response) => response.json())
            .then((data) => {
                if (data?.message) console.log(data.message);
            })
            .catch((err) => {
                console.error(err);
            })
            .finally(() => {
                if (!trigger) return;
                setTimeout(() => {
                    trigger.innerHTML = originalHtml;
                    trigger.disabled = false;
                }, 800);
            });
    }

    windowObj.identifyAllScreens = identifyAllScreens;
    windowObj.SignageOSApp = windowObj.SignageOSApp || {};
    windowObj.SignageOSApp.dashboard = windowObj.SignageOSApp.dashboard || {};
    windowObj.SignageOSApp.dashboard.identifyAllScreens = identifyAllScreens;
})(window);
