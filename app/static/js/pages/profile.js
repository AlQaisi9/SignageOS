(function initProfilePage(windowObj) {
    const app = windowObj.SignageOSApp;
    if (!app) return;

    function openPendingOtpModal(configEl) {
        if (!configEl || typeof windowObj.openGlobalOtpModal !== 'function') return;
        const pendingType = configEl.dataset.pendingType || '';
        if (!pendingType) return;

        if (pendingType === 'password') {
            windowObj.openGlobalOtpModal({
                action: configEl.dataset.passwordAction,
                title: 'Verify OTP',
                description: 'Enter the 6-digit code sent to your email to complete password change.',
                submitText: 'Confirm Change',
                hint: "Didn't receive a code? Submit password change again to send a new OTP.",
                iconClass: 'fa-shield-alt'
            });
            return;
        }
        if (pendingType === 'backup') {
            windowObj.openGlobalOtpModal({
                action: configEl.dataset.backupAction,
                title: 'Verify Backup Codes Action',
                description: 'Enter the 6-digit OTP sent to your email to continue.',
                submitText: 'Confirm',
                iconClass: 'fa-key'
            });
            return;
        }
        if (pendingType === 'disable2fa') {
            windowObj.openGlobalOtpModal({
                action: configEl.dataset.disable2faAction,
                title: 'Disable Two-Factor Authentication',
                description: 'Enter the 6-digit OTP sent to your email to turn off 2FA.',
                submitText: 'Disable 2FA',
                hint: 'If you did not receive it, submit the Turn Off 2FA request again.',
                iconClass: 'fa-user-shield'
            });
        }
    }

    function bindFreshBackupActions() {
        const textarea = document.getElementById('freshBackupCodes');
        if (!textarea) return;
        const copyBtn = document.getElementById('copyBackupCodesBtn');
        const downloadBtn = document.getElementById('downloadBackupCodesBtn');
        if (copyBtn) {
            copyBtn.addEventListener('click', async () => {
                await app.utils.copyText(textarea.value || '');
            });
        }
        if (downloadBtn) {
            downloadBtn.addEventListener('click', () => {
                const blob = new Blob([textarea.value || ''], { type: 'text/plain;charset=utf-8' });
                const link = document.createElement('a');
                link.href = URL.createObjectURL(blob);
                link.download = 'signageos-backup-codes.txt';
                link.click();
                URL.revokeObjectURL(link.href);
            });
        }
    }

    function bindNotificationReset() {
        const resetBtn = document.getElementById('resetNotifyDefaultsBtn');
        if (!resetBtn) return;
        resetBtn.addEventListener('click', () => {
            const groups = new Set();
            document.querySelectorAll('[name^="notify_"]').forEach((input) => {
                groups.add(input.getAttribute('name'));
            });
            groups.forEach((groupName) => {
                const first = document.querySelector(`input[name="${groupName}"]`);
                if (!first) return;
                const defaultValue = first.getAttribute('data-default');
                if (!defaultValue) return;
                const target = document.querySelector(`input[name="${groupName}"][value="${defaultValue}"]`);
                if (target) target.checked = true;
            });
        });
    }

    app.pages.profile = {
        init() {
            bindFreshBackupActions();
            bindNotificationReset();
            openPendingOtpModal(document.getElementById('profileOtpConfig'));
        }
    };
})(window);
