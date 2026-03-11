(function () {
    function splitStatements(code) {
        const out = [];
        let cur = '';
        let depth = 0;
        let quote = '';
        for (let i = 0; i < code.length; i++) {
            const ch = code[i];
            const prev = i > 0 ? code[i - 1] : '';
            if (quote) {
                cur += ch;
                if (ch === quote && prev !== '\\') quote = '';
                continue;
            }
            if (ch === '"' || ch === "'") {
                quote = ch;
                cur += ch;
                continue;
            }
            if (ch === '(') depth++;
            if (ch === ')' && depth > 0) depth--;
            if (ch === ';' && depth === 0) {
                const stmt = cur.trim();
                if (stmt) out.push(stmt);
                cur = '';
                continue;
            }
            cur += ch;
        }
        const last = cur.trim();
        if (last) out.push(last);
        return out;
    }

    function splitArgs(args) {
        const out = [];
        let cur = '';
        let depth = 0;
        let quote = '';
        for (let i = 0; i < args.length; i++) {
            const ch = args[i];
            const prev = i > 0 ? args[i - 1] : '';
            if (quote) {
                cur += ch;
                if (ch === quote && prev !== '\\') quote = '';
                continue;
            }
            if (ch === '"' || ch === "'") {
                quote = ch;
                cur += ch;
                continue;
            }
            if (ch === '(') depth++;
            if (ch === ')' && depth > 0) depth--;
            if (ch === ',' && depth === 0) {
                out.push(cur.trim());
                cur = '';
                continue;
            }
            cur += ch;
        }
        const last = cur.trim();
        if (last) out.push(last);
        return out;
    }

    function resolvePath(path) {
        const parts = path.split('.');
        let ctx = window;
        for (const part of parts) {
            if (ctx == null || !(part in ctx)) return undefined;
            ctx = ctx[part];
        }
        return ctx;
    }

    function parseLiteral(token, el, event) {
        const value = token.trim();
        if (!value) return undefined;
        if (value === 'event') return event;
        if (value === 'this') return el;
        if (value === 'this.value') return el ? el.value : undefined;
        if (value === 'this.checked') return !!(el && el.checked);
        if (value === 'this.parentElement') return el ? el.parentElement : null;
        if (value === 'this.nextElementSibling') return el ? el.nextElementSibling : null;
        if (value === 'null') return null;
        if (value === 'true') return true;
        if (value === 'false') return false;
        if (/^-?\d+(\.\d+)?$/.test(value)) return Number(value);
        const pf = value.match(/^parseFloat\((.*)\)$/);
        if (pf) return parseFloat(parseLiteral(pf[1], el, event));
        const pi = value.match(/^parseInt\((.*)\)$/);
        if (pi) return parseInt(parseLiteral(pi[1], el, event), 10);
        if ((value.startsWith("'") && value.endsWith("'")) || (value.startsWith('"') && value.endsWith('"'))) {
            return value.slice(1, -1);
        }
        return resolvePath(value);
    }

    function runFunctionCall(stmt, el, event) {
        const callMatch = stmt.match(/^([A-Za-z_$][\w.$]*)\((.*)\)$/);
        if (!callMatch) return undefined;
        const fnName = callMatch[1];
        const argsRaw = callMatch[2].trim();
        const fn = resolvePath(fnName);
        if (typeof fn !== 'function') return undefined;
        const args = argsRaw ? splitArgs(argsRaw).map((a) => parseLiteral(a, el, event)) : [];
        try {
            return fn.apply(window, args);
        } catch (e) {
            return undefined;
        }
    }

    function executeStatement(stmt, el, event) {
        if (stmt === 'event.preventDefault()') {
            event.preventDefault();
            return undefined;
        }
        if (stmt === 'event.stopPropagation()') {
            event.stopPropagation();
            return undefined;
        }
        if (stmt === 'this.form.submit()') {
            if (el && el.form) el.form.submit();
            return undefined;
        }
        if (stmt === 'this.form.requestSubmit()') {
            if (el && el.form && typeof el.form.requestSubmit === 'function') el.form.requestSubmit();
            return undefined;
        }
        if (/^this\.value\s*=\s*null$/.test(stmt)) {
            if (el) el.value = null;
            return undefined;
        }
        if (stmt === 'this.parentElement.remove()') {
            if (el && el.parentElement) el.parentElement.remove();
            return undefined;
        }
        if (stmt === "this.classList.add('d-none')") {
            if (el) el.classList.add('d-none');
            return undefined;
        }
        if (stmt === "this.classList.remove('d-none')") {
            if (el) el.classList.remove('d-none');
            return undefined;
        }
        if (stmt === "this.nextElementSibling.classList.add('d-none')") {
            if (el && el.nextElementSibling) el.nextElementSibling.classList.add('d-none');
            return undefined;
        }
        if (stmt === "this.nextElementSibling.classList.remove('d-none')") {
            if (el && el.nextElementSibling) el.nextElementSibling.classList.remove('d-none');
            return undefined;
        }
        if (stmt === 'location.reload()') {
            window.location.reload();
            return undefined;
        }
        if (stmt === 'window.print()') {
            window.print();
            return undefined;
        }
        if (stmt === 'history.back()') {
            history.back();
            return undefined;
        }

        const clickMatch = stmt.match(/^document\.getElementById\('([^']+)'\)\.click\(\)$/);
        if (clickMatch) {
            const node = document.getElementById(clickMatch[1]);
            if (node) node.click();
            return undefined;
        }

        const hrefMatch = stmt.match(/^window\.location\.href\s*=\s*(['"])(.*)\1$/);
        if (hrefMatch) {
            window.location.href = hrefMatch[2];
            return undefined;
        }

        const modalMatch = stmt.match(/^new bootstrap\.Modal\(document\.getElementById\('([^']+)'\)\)\.show\(\)$/);
        if (modalMatch && window.bootstrap && window.bootstrap.Modal) {
            const modalEl = document.getElementById(modalMatch[1]);
            if (modalEl) window.bootstrap.Modal.getOrCreateInstance(modalEl).show();
            return undefined;
        }

        const confirmMatch = stmt.match(/^confirm\((['"])(.*)\1\)$/);
        if (confirmMatch) {
            return window.confirm(confirmMatch[2]);
        }

        return runFunctionCall(stmt, el, event);
    }

    function runAction(code, el, event) {
        const statements = splitStatements(code || '');
        let returnValue;
        for (const statement of statements) {
            if (statement.startsWith('return ')) {
                returnValue = executeStatement(statement.slice(7).trim(), el, event);
                break;
            }
            executeStatement(statement, el, event);
        }
        if (returnValue === false) {
            event.preventDefault();
        }
    }

    function bindDelegated(eventName, dataAttr, selector) {
        document.addEventListener(eventName, (event) => {
            const target = event.target.closest(selector);
            if (!target) return;
            const code = target.getAttribute(dataAttr);
            if (!code) return;
            runAction(code, target, event);
        });
    }

    function bindDirect(eventName, dataAttr) {
        document.querySelectorAll(`[${dataAttr}]`).forEach((el) => {
            el.addEventListener(eventName, (event) => {
                const code = el.getAttribute(dataAttr);
                if (!code) return;
                runAction(code, el, event);
            });
        });
    }

    document.addEventListener('DOMContentLoaded', () => {
        bindDelegated('click', 'data-csp-onclick', '[data-csp-onclick]');
        bindDelegated('change', 'data-csp-onchange', '[data-csp-onchange]');
        bindDelegated('input', 'data-csp-oninput', '[data-csp-oninput]');
        bindDelegated('submit', 'data-csp-onsubmit', 'form[data-csp-onsubmit]');
        bindDirect('load', 'data-csp-onload');
        bindDirect('error', 'data-csp-onerror');
    });
})();
