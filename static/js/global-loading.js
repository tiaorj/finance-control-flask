(() => {
    const overlay = document.getElementById('global-loading-overlay');
    const text = document.getElementById('global-loading-text');
    if (!overlay || !text) return;

    let busy = false;
    const forms = new Map();

    // Retorna false quando uma ação já está em andamento, evitando duplicação.
    window.showLoading = (message = 'Salvando...') => {
        if (busy) return false;
        busy = true;
        text.textContent = message || 'Salvando...';
        overlay.classList.add('is-visible');
        overlay.setAttribute('aria-hidden', 'false');
        document.body.classList.add('global-loading-active');
        return true;
    };

    window.hideLoading = () => {
        busy = false;
        overlay.classList.remove('is-visible');
        overlay.setAttribute('aria-hidden', 'true');
        document.body.classList.remove('global-loading-active');
        forms.forEach(({ button, html, value, disabled }) => {
            if (!button) return;
            button.disabled = disabled;
            if (button.tagName === 'INPUT') button.value = value;
            else button.innerHTML = html;
        });
        forms.clear();
    };

    // Em bubbling, os onsubmit (incluindo confirm e handlers AJAX) já rodaram.
    document.addEventListener('submit', event => {
        const form = event.target;
        if (!(form instanceof HTMLFormElement) || event.defaultPrevented) return;
        const button = event.submitter;
        const method = (button?.getAttribute('formmethod') || form.method || 'get').toLowerCase();
        const target = (button?.getAttribute('formtarget') || form.target || '').toLowerCase();
        if (method !== 'post' || target === '_blank' || form.dataset.noLoading === 'true'
            || button?.dataset.noLoading === 'true' || !form.checkValidity()) return;

        const message = button?.dataset.loadingText || form.dataset.loadingText || 'Salvando...';
        if (!window.showLoading(message)) {
            event.preventDefault();
            return;
        }

        const state = { button, html: button?.innerHTML, value: button?.value, disabled: button?.disabled };
        forms.set(form, state);
        // Aguarda a montagem dos dados nativos: desabilitar antes disso removeria
        // o name/value do botão do POST. Também respeita cancelamentos delegados.
        setTimeout(() => {
            if (forms.get(form) !== state) return;
            if (event.defaultPrevented) {
                window.hideLoading();
                return;
            }
            if (!button) return;
            button.disabled = true;
            if (button.tagName === 'INPUT') button.value = message;
            else button.textContent = message;
        }, 0);
    });

    window.addEventListener('pageshow', () => window.hideLoading());
})();
