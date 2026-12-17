const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const { readFileSync } = require('node:fs');
const source = readFileSync(require.resolve('../static/js/finance-list.js'), 'utf8');

function setup() {
    const node = (fields = {}) => ({
        value: '', dataset: {}, addEventListener(name, fn) { this[name] = fn; }, ...fields
    });
    const search = node(), status = node({ value: '0' }), total = node(), counter = node();
    const empty = node({ cells: [{}] });
    const category = node({ add() {} });
    const rows = [
        node({ dataset: { nome: 'Água', estado: '1', filtros: '["Casa"]', valores: '[120]' } }),
        node({ dataset: { nome: 'Água mineral', estado: '2', filtros: '["Outros"]', valores: '[0]' } })
    ];
    const form = node({ action: '/editar', elements: { namedItem: key => form.elements[key],
        descricao: {}, ativa: { type: 'checkbox' } }, reset() {}, querySelector() {}, querySelectorAll: () => [] });
    const modal = node({ querySelector: () => form });
    const page = {
        querySelector: key => ({ '[data-busca]': search, '[data-contador]': counter, '[data-vazio]': empty }[key] || status),
        querySelectorAll: key => ({
            '[data-filtro]': [category], '[data-total]': [total], 'tr[data-nome]': rows
        }[key] || [status])
    };
    const document = {
        querySelector: () => page,
        querySelectorAll: key => key === '.finance-modal' ? [modal] : [form]
    };
    let busy = false, reload = false;
    const window = node({
        showLoading() { if (busy) return false; busy = true; },
        hideLoading() { busy = false; },
        location: { reload() { reload = true; } }
    });
    const context = {
        document, window, Option: class {}, alert() {},
        FormData: class { constructor() { return [['csrf_token','token'],['descricao','Água']]; } }
    };
    vm.runInNewContext(source, context);
    return { search, status, total, counter, category, empty, form, modal, context,
        busy: () => busy, reload: () => reload };
}

test('combina busca sem acentos, categoria e status e recalcula totais', () => {
    const s = setup();
    s.search.value = ' AGUA ';
    s.search.input();
    assert.equal(s.counter.textContent, '2 cadastradas');
    assert.match(s.total.textContent, /120,00/);
    s.category.value = 'Outros';
    s.category.change();
    assert.equal(s.counter.textContent, '1 cadastrada');
    assert.match(s.total.textContent, /\s0,00/);
    s.status.value = '1';
    s.status.change();
    assert.equal(s.empty.hidden, false);
});

test('modal troca destino e valores inclusive checkbox desmarcado', () => {
    const { modal, form } = setup();
    for (const ativa of [true, false]) {
        const url = '/form/' + Number(ativa);
        const campos = JSON.stringify({ descricao: url, ativa });
        modal['show.bs.modal']({ relatedTarget: { dataset: { url, campos } } });
        assert.equal(form.action, url);
        assert.equal(form.elements.descricao.value, url);
        assert.equal(form.elements.ativa.checked, ativa);
    }
});

test('POSTs JSON de entradas respeitam cancelamento, erros e reload', async () => {
    for (const action of ['/editar', '/excluir']) {
        for (const result of ['cancelado', 'offline', 'invalido', 'ok']) {
            const s = setup();
            s.form.action = action;
            let request;
            s.context.fetch = async (url, options) => {
                request = { url, options };
                if (result === 'offline') throw new Error();
                return { ok: true, json: async () => ({ success: result === 'ok' }) };
            };
            const promise = s.form.submit({ defaultPrevented: result === 'cancelado', preventDefault() {} });
            assert.equal(s.busy(), result !== 'cancelado');
            await promise;
            assert.equal(s.busy(), result === 'ok');
            assert.equal(s.reload(), result === 'ok');
            if (result === 'cancelado') assert.equal(request, undefined);
            else {
                assert.equal(request.url, action);
                assert.equal(request.options.headers['X-CSRFToken'], 'token');
                assert.deepEqual(JSON.parse(request.options.body), { descricao: 'Água' });
            }
        }
    }
});
