const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');
const source = readFileSync(path.join(__dirname, '../static/js/global-loading.js'), 'utf8');

class Element {
    constructor(tagName = 'BUTTON') {
        this.tagName = tagName;
        this.dataset = {};
        this.attrs = {};
        this.classes = new Set();
        this.classList = { add: x => this.classes.add(x), remove: x => this.classes.delete(x) };
        this.innerHTML = '<i>Salvar</i>';
        this.value = 'original';
        this.disabled = false;
    }
    setAttribute(name, value) { this.attrs[name] = value; }
    getAttribute(name) { return this.attrs[name] || null; }
    set textContent(text) { this.innerHTML = text; }
    get textContent() { return this.innerHTML; }
}
class Form extends Element {
    constructor() { super('FORM'); this.method = 'post'; this.target = ''; this.valid = true; }
    checkValidity() { return this.valid; }
}
function setup() {
    const overlay = new Element(), label = new Element(), body = new Element();
    const handlers = {}, windowHandlers = {}, timers = [];
    const context = {
        HTMLFormElement: Form,
        document: {
            body,
            getElementById: id => id === 'global-loading-overlay' ? overlay : label,
            addEventListener: (name, callback) => { handlers[name] = callback; },
        },
        window: { addEventListener: (name, callback) => { windowHandlers[name] = callback; } },
        setTimeout: fn => timers.push(fn),
    };
    vm.runInNewContext(source, context);
    return {
        overlay, label, body, context,
        visible: () => overlay.classes.has('is-visible'),
        tick: () => { while (timers.length) timers.shift()(); },
        pageshow: (persisted = true) => windowHandlers.pageshow({ persisted }),
        submit(form = new Form(), button = new Element(), cancelled = false) {
            const event = { target: form, submitter: button, defaultPrevented: cancelled,
                preventDefault() { this.defaultPrevented = true; } };
            windowHandlers.submit(event);
            return event;
        },
    };
}

test('POST mostra overlay imediatamente e preserva botão até montar os dados', () => {
    const state = setup(), form = new Form(), button = new Element();
    state.submit(form, button);
    assert.equal(state.visible(), true);
    assert.equal(state.label.textContent, 'Salvando...');
    assert.equal(button.disabled, false); // name/value continuam disponíveis ao POST nativo
    state.tick();
    assert.equal(button.disabled, true);
    assert.equal(button.textContent, 'Salvando...');
    state.context.window.hideLoading();
    assert.equal(button.disabled, false);
    assert.equal(button.innerHTML, '<i>Salvar</i>');
    assert.equal(state.overlay.attrs['aria-hidden'], 'true');
});

test('ignora GET, inválidos, nova aba, opt-out, AJAX e confirm cancelado', () => {
    for (const scenario of ['get', 'invalid', 'blank', 'opt-out', 'cancelled', 'button-target', 'button-method']) {
        const state = setup(), form = new Form(), button = new Element();
        if (scenario === 'get') form.method = 'get';
        if (scenario === 'invalid') form.valid = false;
        if (scenario === 'blank') form.target = '_blank';
        if (scenario === 'opt-out') form.dataset.noLoading = 'true';
        if (scenario === 'button-target') button.attrs.formtarget = '_blank';
        if (scenario === 'button-method') button.attrs.formmethod = 'get';
        state.submit(form, button, scenario === 'cancelled');
        state.tick();
        assert.equal(state.visible(), false, scenario);
        assert.equal(button.disabled, false, scenario);
    }
});

test('mensagem do botão prevalece sobre formulário e input é restaurado', () => {
    const state = setup(), form = new Form(), button = new Element('INPUT');
    form.dataset.loadingText = 'Processando...';
    button.dataset.loadingText = 'Excluindo...';
    state.submit(form, button); state.tick();
    assert.equal(state.label.textContent, 'Excluindo...');
    assert.equal(button.value, 'Excluindo...');
    state.context.window.hideLoading();
    assert.equal(button.value, 'original');
    delete button.dataset.loadingText;
    state.submit(form, button);
    assert.equal(state.label.textContent, 'Processando...');
});

test('POST duplicado é cancelado sem remover o overlay original', () => {
    const state = setup(), form = new Form();
    assert.equal(state.submit(form).defaultPrevented, false);
    assert.equal(state.submit(form).defaultPrevented, true);
    assert.equal(state.visible(), true);
});

test('pageshow restaura formulário e impede timers antigos de bloquear a página', () => {
    const state = setup(), form = new Form(), button = new Element();
    state.submit(form, button); state.tick();
    state.pageshow();
    assert.equal(state.visible(), false);
    assert.equal(button.disabled, false);
    state.submit(form, button);
    state.pageshow(); state.tick();
    assert.equal(button.disabled, false);
    assert.equal(state.visible(), false);
});

test('pageshow normal mantém o POST em andamento', () => {
    const state = setup();
    state.submit();
    state.pageshow(false);
    state.tick();
    assert.equal(state.visible(), true);
});

test('utilitários AJAX bloqueiam duplicação e liberam para tentar novamente', () => {
    const state = setup();
    assert.equal(state.context.window.showLoading('Processando...'), true);
    assert.equal(state.context.window.showLoading('Duplicado'), false);
    assert.equal(state.label.textContent, 'Processando...');
    state.context.window.hideLoading();
    assert.equal(state.context.window.showLoading(), true);
});
