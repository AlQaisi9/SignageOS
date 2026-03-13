(function initSurveyResults(windowObj) {
    function fallbackCopy(text, callback) {
        const textArea = document.createElement('textarea');
        textArea.value = text;
        textArea.style.position = 'fixed';
        textArea.style.left = '-9999px';
        textArea.style.top = '0';
        document.body.appendChild(textArea);
        textArea.focus();
        textArea.select();
        try {
            const successful = document.execCommand('copy');
            if (successful) callback();
        } catch (_err) {
            alert(`Please copy manually: ${text}`);
        }
        document.body.removeChild(textArea);
    }

    windowObj.copySurveyUrl = function copySurveyUrl(event, url) {
        const btn = event.currentTarget;
        const originalHTML = btn.innerHTML;

        const handleSuccess = () => {
            btn.innerHTML = '<i class="fas fa-check me-2 text-success"></i> Copied!';
            btn.classList.add('bg-light');
            setTimeout(() => {
                btn.innerHTML = originalHTML;
                btn.classList.remove('bg-light');
            }, 2000);
        };

        if (navigator.clipboard && windowObj.isSecureContext) {
            navigator.clipboard.writeText(url).then(handleSuccess).catch(() => fallbackCopy(url, handleSuccess));
        } else {
            fallbackCopy(url, handleSuccess);
        }
    };
})(window);
