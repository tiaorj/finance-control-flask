const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');

// Executa o JS do template com um DOM mínimo, sem serviços ou banco externos.
const template = readFileSync(path.join(__dirname, '../templates/financas/dashboard.html'), 'utf8');
const script = template.match(/<script>([\s\S]*?)<\/script>/)[1].replace(/{{[\s\S]*?}}/g, '0');

class Element {
    constructor(dataset = {}) {
        this.dataset = dataset;
        this.value = '';
        this.handlers = {};
        this.attrs = {};
        this.classes = new Set();
        this.classList = { toggle: (name, hidden) => hidden ? this.classes.add(name) : this.classes.delete(name) };
    }
    addEventListener(name, fn) { this.handlers[name] = fn; }
    setAttribute(name, value) { this.attrs[name] = value; }
    dispatch(name) { this.handlers[name]?.(); }
    focus() { this.focused = true; }
    remove() { this.removed = true; }
}

function setup(fetchImpl) {
    const ids = {};
    const get = id => ids[id] ||= new Element();
    const items = [0, 1].flatMap(() => [new Element({ pago: '0', descricao: 'Educação & livros' }), new Element({ pago: '1', descricao: 'Internet' })]);
    const buttons = ['todos', '0', '1'].map(filtroStatus => new Element({ filtroStatus }));
    const clear = [new Element(), new Element()];
    const alerts = [], requests = [];
    const loadingMessages = [];
    let busy = false;
    let expanded = false;
    const context = {
        document: { getElementById: get, querySelectorAll: selector => selector === '[data-lancamento]' ? items : selector === '[data-filtro-status]' ? buttons : clear },
        window: {
            addEventListener() {}, matchMedia: () => ({ matches: true }), location: { reload() {} },
            showLoading(message) {
                if (busy) return false;
                busy = true; loadingMessages.push(message); return true;
            },
            hideLoading() { busy = false; },
        },
        bootstrap: {
            Modal: { getOrCreateInstance: () => ({ show() {} }) },
            Collapse: { getOrCreateInstance: () => ({ show: () => { expanded = true; } }) },
        },
        alert: message => alerts.push(message), confirm: () => true, console: { error() {} },
        fetch: (url, options) => {
            requests.push(options.body ? JSON.parse(options.body) : null);
            return fetchImpl ? fetchImpl(url, options) : Promise.resolve({ ok: true, json: async () => ({ success: true }) });
        },
    };
    context.location = context.window.location;
    vm.createContext(context);
    vm.runInContext(script, context);
    return { get, context, items, buttons, clear, alerts, requests, loadingMessages, busy: () => busy, expanded: () => expanded };
}

test('status copia somente valores reais zerados e mantém edição manual', () => {
    const { get } = setup();
    for (const value of ['', '0', '0,00', '0.00']) {
        get('editarPago').value = '1';
        get('editarValorEstimado').value = '1.234,56';
        get('editarValorReal').value = value;
        get('editarPago').dispatch('change');
        assert.equal(get('editarValorReal').value, '1.234,56');
        assert.equal(get('editarValorReal').disabled, false);
    }
    get('editarValorReal').value = '99,90';
    get('editarPago').dispatch('change');
    assert.equal(get('editarValorReal').value, '99,90');
    get('editarPago').value = '0';
    get('editarPago').dispatch('change');
    assert.equal(get('editarValorReal').value, '0,00');
});

test('salva zero sem exigir carteira e rejeita negativos', async () => {
    const { get, context, requests, alerts } = setup();
    get('editarLancamentoId').value = '1';
    get('editarPago').value = '1';
    get('editarCarteiraId').dataset.hasCarteiras = '1';
    get('editarValorEstimado').value = '0,00';
    get('editarValorReal').value = '0,00';
    get('editarValorReal').dispatch('input');
    assert.equal(get('editarCarteiraId').required, false);
    context.salvarEdicaoLancamento();
    assert.equal(requests.length, 1);
    assert.equal(requests[0].valor_real, '0,00');
    assert.equal(requests[0].recorrencia_data_fim, null);
    assert.equal(alerts.length, 0);
    get('editarValorReal').value = '-0,01';
    context.salvarEdicaoLancamento();
    assert.equal(requests.length, 1);
    assert.equal(alerts.length, 1);
    get('editarValorEstimado').value = '-1,00';
    context.salvarEdicaoLancamento();
    assert.equal(requests.length, 1);
    await new Promise(resolve => setImmediate(resolve));
});

test('regra ativa permite desmarcar e mostra aviso; regra encerrada fica identificada', () => {
    const { get, context } = setup();
    const button = new Element({ recorrenteId: '10', recorrenteAtiva: '1' });
    context.abrirModalEdicaoLancamento(button);
    assert.equal(get('editarRecorrente').checked, true);
    assert.equal(get('editarRecorrente').disabled, false);
    get('editarRecorrente').checked = false;
    get('editarRecorrente').dispatch('change');
    assert.equal(get('editarRecorrenciaOpcoes').classes.has('d-none'), true);
    assert.equal(get('editarRecorrenciaDataFim').disabled, true);
    assert.equal(get('editarRecorrenteAviso').classes.has('d-none'), false);
    get('editarRecorrente').checked = true;
    get('editarRecorrente').dispatch('change');
    assert.equal(get('editarRecorrenteAviso').classes.has('d-none'), true);
    button.dataset.recorrenteAtiva = '0';
    context.abrirModalEdicaoLancamento(button);
    assert.equal(get('editarRecorrente').checked, false);
    assert.match(get('editarRecorrenteAjuda').textContent, /encerrada/);
});

test('busca no cabeçalho sincroniza celular, combina status e permite limpar', () => {
    const { get, items, buttons, clear } = setup();
    const visible = () => items.filter(item => !item.classes.has('d-none')).length;
    buttons[1].dispatch('click');
    get('buscaLancamentosCabecalho').value = ' EDUCACAO ';
    get('buscaLancamentosCabecalho').dispatch('input');
    assert.equal(visible(), 2);
    assert.equal(get('buscaLancamentos').value, ' EDUCACAO ');
    buttons[2].dispatch('click');
    assert.equal(visible(), 0);
    assert.equal(get('semResultadosLancamentos').classes.has('d-none'), false);
    clear[0].dispatch('click');
    assert.equal(visible(), 2);
    assert.equal(get('buscaLancamentosCabecalho').value, '');
    assert.equal(get('buscaLancamentosCabecalho').focused, true);
    buttons[0].dispatch('click');
    assert.equal(visible(), 4);
});

test('Novo Gasto abre o formulário recolhido', () => {
    const state = setup();
    assert.match(template, /class="collapse" id="formLancamentoRapido"/);
    state.get('abrirLancamentoRapido').dispatch('click');
    assert.equal(state.expanded(), true);
});

test('AJAX com falha libera overlay e impede requisição duplicada', async () => {
    const state = setup(() => Promise.reject(new Error('offline')));
    state.get('input-estimado-1').value = '10,00';
    state.context.salvarEstimado(1);
    state.context.salvarEstimado(1);
    assert.equal(state.busy(), true);
    assert.equal(state.requests.length, 1);
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(state.busy(), false);
    assert.equal(state.alerts.length, 1);
});

test('status de leitura no desktop e celular preserva a suavização dos pagos', () => {
    assert.doesNotMatch(template, /Baixar|modalBaixa|confirmarBaixa/i);
    assert.equal(template.match(/{{ status_lancamento\(l\) }}/g).length, 2);
    assert.match(template, />Pendente<\/span>/);
    assert.match(template, /\[data-lancamento\]\[data-pago="1"\]\s*\{\s*opacity: \.75/);
});

test('editar permite marcar como pago e mantém overlay até recarregar', async () => {
    const { get, context, requests, busy } = setup();
    get('editarLancamentoId').value = '1';
    get('editarValorEstimado').value = '10,00';
    get('editarPago').value = '1';
    get('editarPago').dispatch('change');
    get('editarCarteiraId').value = '2';
    let reload = false;
    context.window.location.reload = () => { reload = true; };
    context.salvarEdicaoLancamento();
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(requests.length, 1);
    assert.equal(requests[0].pago, 1);
    assert.equal(requests[0].valor_real, '10,00');
    assert.equal(requests[0].carteira_id, '2');
    assert.equal(reload, true);
    assert.equal(busy(), true);
});

test('cancelar exclusão AJAX não mostra overlay nem envia requisição', () => {
    const state = setup();
    state.context.confirm = () => false;
    state.context.deletarGasto(1);
    assert.equal(state.busy(), false);
    assert.equal(state.requests.length, 0);
});

test('edições rápidas mantêm overlay no reload e liberam em erro de validação', async () => {
    for (const salvar of ['salvarValor', 'salvarEstimado']) {
        for (const success of [true, false]) {
            const state = setup(async () => ({ json: async () => ({ success }) }));
            let recarregou = false;
            state.context.location.reload = () => { recarregou = true; };
            state.context[salvar](1);
            await new Promise(resolve => setImmediate(resolve));
            assert.equal(recarregou, success);
            assert.equal(state.busy(), success);
        }
    }
});
