(() => {
    const page = document.querySelector('.finance-list');
    const search = page.querySelector('[data-busca]');
    const selects = [...page.querySelectorAll('[data-filtro]')];
    const totals = [...page.querySelectorAll('[data-total]')];
    const currency = new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' });
    const normalize = value => value.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase().trim();
    const rows = Array.from(page.querySelectorAll('tr[data-nome]'), row => ({
        row, name: normalize(row.dataset.nome), status: row.dataset.estado,
        filters: JSON.parse(row.dataset.filtros), values: JSON.parse(row.dataset.valores).map(Number)
    }));

    function filter() {
        const term = normalize(search.value);
        const status = page.querySelector('[name="filtroStatus"]:checked').value;
        const sums = totals.map(() => 0);
        let count = 0;
        for (const item of rows) {
            item.row.hidden = !item.name.includes(term) || (status !== '0' && status !== item.status)
                || selects.some((select, i) => select.value && select.value !== item.filters[i]);
            if (item.row.hidden) continue;
            count++;
            item.values.forEach((value, i) => sums[i] += value);
        }
        totals.forEach((node, i) => node.textContent = currency.format(sums[i]));
        page.querySelector('[data-contador]').textContent = count === 1 ? '1 cadastrada' : count + ' cadastradas';
        const empty = page.querySelector('[data-vazio]');
        empty.hidden = count > 0;
        empty.cells[0].textContent = rows.length ? 'Nenhum resultado para estes filtros.' : 'Nenhum cadastro ainda.';
    }

    selects.forEach((select, i) => {
        const options = new Set(rows.map(item => item.filters[i]));
        [...options].sort((a, b) => a.localeCompare(b, 'pt-BR')).forEach(text => select.add(new Option(text, text)));
        select.addEventListener('change', filter);
    });
    search.addEventListener('input', filter);
    page.querySelectorAll('[name="filtroStatus"]').forEach(input => input.addEventListener('change', filter));
    filter();
    window.addEventListener('pageshow', filter);

    function updateFields(form) {
        const recurring = form.elements.recorrente;
        const group = form.querySelector('[data-recorrencia]');
        if (group) group.hidden = !recurring.checked;
        const interval = form.querySelector('[data-intervalo]');
        const period = form.elements.periodicidade || form.elements.periodicidade_recorrente;
        if (interval) interval.hidden = period.value !== 'personalizado';
    }

    document.querySelectorAll('#cadastro form, .finance-modal form').forEach(form => {
        form.addEventListener('change', () => updateFields(form));
        updateFields(form);
        form.querySelectorAll('[data-cor]').forEach(button => button.addEventListener('click', () => {
            form.elements.cor_hex.value = button.dataset.cor;
        }));
    });

    document.querySelectorAll('.finance-modal').forEach(modal => {
        modal.addEventListener('show.bs.modal', event => {
            const button = event.relatedTarget;
            const form = modal.querySelector('form');
            form.reset();
            form.action = button.dataset.url;
            for (const [key, value] of Object.entries(JSON.parse(button.dataset.campos))) {
                const input = form.elements.namedItem(key);
                if (input.type === 'checkbox') input.checked = Boolean(value);
                else input.value = value ?? '';
            }
            updateFields(form);
        });
    });

    // Edição e exclusão de entradas são os únicos endpoints que respondem em JSON.
    document.querySelectorAll('form[data-json]').forEach(form => {
        form.addEventListener('submit', async event => {
            if (event.defaultPrevented) return;
            event.preventDefault();
            if (window.showLoading(form.dataset.loadingText) === false) return;
            try {
                const { csrf_token, ...payload } = Object.fromEntries(new FormData(form));
                const response = await fetch(form.action, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf_token },
                    body: JSON.stringify(payload)
                });
                const result = await response.json();
                if (!response.ok || !result.success) throw new Error(result.message || 'Não foi possível atualizar a entrada.');
                window.location.reload();
            } catch (error) {
                window.hideLoading();
                alert(error.message);
            }
        });
    });
})();
