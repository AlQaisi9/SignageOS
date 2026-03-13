(function initSurveyBuilder(windowObj) {
    const configEl = document.getElementById('surveyBuilderConfig');
    const surveyId = Number(configEl?.dataset?.surveyId || 0);
    const createUrl = configEl?.dataset?.createUrl || '/surveys/create';
    let existingQuestions = [];
    try {
        existingQuestions = JSON.parse(configEl?.dataset?.existingQuestions || '[]');
    } catch (_error) {
        existingQuestions = [];
    }

    const container = document.getElementById('questionsContainer');

    function addOptionUI(optionContainer, type, value = '') {
        const row = document.createElement('div');
        row.className = 'd-flex align-items-center mb-2 option-row';
        const icon = type === 'radio'
            ? '<i class="far fa-circle text-muted me-2"></i>'
            : '<i class="far fa-check-square text-muted me-2"></i>';

        row.innerHTML = `
            ${icon}
            <input type="text" class="form-control form-control-sm border-0 border-bottom rounded-0 q-option" placeholder="Option" value="${value}" required>
            <button class="btn btn-link text-muted ms-2" data-csp-onclick="this.parentElement.remove()"><i class="fas fa-times"></i></button>
        `;
        optionContainer.appendChild(row);
    }

    function addQuestion(type, value = '', options = []) {
        const template = document.getElementById(`q-${type}-template`);
        if (!template || !container) return;
        const clone = template.content.cloneNode(true);
        if (value) {
            const titleInput = clone.querySelector('.q-title');
            if (titleInput) titleInput.value = value;
        }

        if (type === 'choice' || type === 'checkbox') {
            const optionContainer = clone.querySelector('.options-container');
            if (!optionContainer) return;
            if (Array.isArray(options) && options.length > 0) {
                options.forEach((option) => addOptionUI(optionContainer, type === 'choice' ? 'radio' : 'checkbox', option));
            } else {
                addOptionUI(optionContainer, type === 'choice' ? 'radio' : 'checkbox');
            }
        }

        container.appendChild(clone);
    }

    function removeCard(button) {
        button.closest('.card')?.remove();
    }

    function addOption(button, type) {
        const optionContainer = button.previousElementSibling;
        if (!optionContainer) return;
        addOptionUI(optionContainer, type);
    }

    async function saveSurvey() {
        const title = document.getElementById('surveyTitle')?.value || '';
        if (!title) {
            alert('Please enter a survey title');
            return;
        }

        const questions = [];
        const cards = document.querySelectorAll('.question-card');
        cards.forEach((card, index) => {
            const type = card.dataset.type;
            const text = card.querySelector('.q-title')?.value || '';
            const id = `q_${Date.now()}_${index}`;
            const item = { id, type, text };

            if (type === 'choice' || type === 'checkbox') {
                const opts = [];
                card.querySelectorAll('.q-option').forEach((opt) => {
                    if (opt.value) opts.push(opt.value);
                });
                item.options = opts;
            }
            questions.push(item);
        });

        const payload = {
            title,
            description: document.getElementById('surveyDesc')?.value || '',
            collect_email: !!document.getElementById('collectInfo')?.checked,
            questions
        };

        const targetUrl = surveyId ? `/surveys/update/${surveyId}` : createUrl;
        try {
            const response = await fetch(targetUrl, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            });
            const data = await response.json();
            if (data.status === 'success') {
                windowObj.location.href = data.redirect;
            } else {
                alert(`Error saving: ${data.error || 'Unknown error'}`);
            }
        } catch (_error) {
            alert('Network error occurred.');
        }
    }

    function bootSurveyBuilder() {
        if (!Array.isArray(existingQuestions) || existingQuestions.length === 0) return;
        existingQuestions.forEach((q) => {
            if (q.id === 'sys_name' || q.id === 'sys_email') return;
            addQuestion(q.type, q.text, q.options);
        });
    }

    windowObj.addQuestion = addQuestion;
    windowObj.removeCard = removeCard;
    windowObj.addOption = addOption;
    windowObj.saveSurvey = saveSurvey;

    const app = windowObj.SignageOSApp;
    if (app) {
        app.pages.surveyBuilder = { init: bootSurveyBuilder };
    } else {
        document.addEventListener('DOMContentLoaded', bootSurveyBuilder);
    }
})(window);
