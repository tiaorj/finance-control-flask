const assert = require('node:assert/strict');
const test = require('node:test');
const { centavos, decimal, somarMeses, cronograma, diferencaParcelas, reconciliar } = require('../static/js/compras.js');

test('interpreta centavos em português sem frações silenciosas nem negativos', () => {
    assert.equal(centavos('1.234,56'), 123456n);
    assert.equal(centavos('587.84'), 58784n);
    assert.equal(centavos('587,841'), null);
    assert.equal(centavos('-1'), null);
    assert.equal(centavos('NaN'), null);
    assert.equal(decimal(-1n), '-0,01');
});

test('ancora as parcelas nos meses curtos, no ano bissexto e na virada de ano', () => {
    assert.equal(somarMeses('2027-12-31', 2), '2028-02-29');
    assert.equal(somarMeses('2026-12-31', 2), '2027-02-28');
    assert.deepEqual(cronograma('2027-01-31', 3, '400', 60).map(p => p.data),
        ['2027-01-31', '2027-02-28', '2027-03-31']);
    assert.deepEqual(cronograma('2027-01-31', 61, '400', 60), []);
    assert.equal(somarMeses('2027-02-30', 1), '');
});

test('reconcilia centavo apenas na última parcela e preserva os dados originais', () => {
    const original = cronograma('2027-03-10', 12, '587,84', 60);
    assert.equal(diferencaParcelas(original, '7054,09', '2500', 'parcelas'), 1n);
    assert.equal(diferencaParcelas(original, '9554,09', '2500', 'compra'), 1n);
    const resolvido = reconciliar(original, '9554,09', '2500', 'compra');
    assert.equal(resolvido.at(-1).valor, '587,85');
    assert.deepEqual(resolvido.slice(0, -1), original.slice(0, -1));
    assert.equal(original.at(-1).valor, '587,84');
    assert.equal(reconciliar(original, '100', '2500', 'compra'), null);
});
