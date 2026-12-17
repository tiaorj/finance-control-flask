const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const { readFileSync } = require('node:fs');
const template = readFileSync(require.resolve('../templates/sistema_admin/uso.html'), 'utf8');

test('busca por nome ou e-mail e filtros de atividade e ausência de registros', () => {
    const linhas = [
        ['João', 'Ativo', '0'], ['Ana', 'Recente', '1'], ['Luiz', 'Inativo', '0']
    ].map(([nome, statusUso, semUso]) => ({
        cells: [{ textContent: nome + ' ' + nome + '@example.org' }],
        dataset: { statusUso, semUso }
    }));
    const input = value => ({ value, addEventListener(event, handler) { this[event] = handler; } });
    const radio = input('todos');
    const ids = { buscaUso: input(''), contadorUso: {}, usoVazio: {} };
    const document = {
        getElementById: id => ids[id],
        querySelectorAll: key => key === '[data-status-uso]' ? linhas : [radio],
        querySelector: () => radio
    };
    vm.runInNewContext(template.match(/<script>([\s\S]*?)<\/script>/)[1], { document });
    assert.equal(ids.contadorUso.textContent, 3);
    ids.buscaUso.value = 'JOAO';
    ids.buscaUso.input();
    assert.equal(ids.contadorUso.textContent, 1);
    radio.value = 'inativos';
    radio.change();
    assert.equal(ids.usoVazio.hidden, false);
    ids.buscaUso.value = '@example.org';
    ids.buscaUso.input();
    assert.deepEqual(linhas.map(l => l.hidden), [true, false, false]);
    radio.value = 'ativos';
    radio.change();
    assert.deepEqual(linhas.map(l => l.hidden), [false, false, true]);
});
