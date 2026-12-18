(() => {
    'use strict';

    function centavos(valor) {
        const texto = String(valor ?? '').trim();
        if (!/^(?:[0-9]+(?:\.[0-9]{1,2})?|(?:[0-9]+|[0-9]{1,3}(?:\.[0-9]{3})+),[0-9]{1,2})$/.test(texto)) return null;
        const [inteiro, decimal = ''] = (texto.includes(',') ? texto.replace(/\./g, '').replace(',', '.') : texto).split('.');
        return BigInt(inteiro) * 100n + BigInt(decimal.padEnd(2, '0'));
    }

    function decimal(valor) {
        const sinal = valor < 0n ? '-' : '';
        const positivo = valor < 0n ? -valor : valor;
        return sinal + positivo / 100n + ',' + String(positivo % 100n).padStart(2, '0');
    }

    function somarMeses(data, meses) {
        if (!/^\d{4}-\d{2}-\d{2}$/.test(data)) return '';
        const deslocado = new Date(data + 'T00:00:00Z');
        if (!Number.isFinite(deslocado.getTime()) || deslocado.toISOString().slice(0, 10) !== data) return '';
        const dia = deslocado.getUTCDate();
        deslocado.setUTCMonth(deslocado.getUTCMonth() + meses, 1);
        const proximo = new Date(deslocado);
        proximo.setUTCMonth(proximo.getUTCMonth() + 1, 0);
        deslocado.setUTCDate(Math.min(dia, proximo.getUTCDate()));
        return deslocado.toISOString().slice(0, 10);
    }

    function cronograma(primeira, quantidade, valor, maximo) {
        if (!Number.isInteger(quantidade) || quantidade < 1 || quantidade > maximo ||
            !somarMeses(primeira, 0) || (centavos(valor) ?? 0n) <= 0n) return [];
        return Array.from({ length: quantidade }, (_, i) => ({ data: somarMeses(primeira, i), valor }));
    }

    function diferencaParcelas(parcelas, informado, entrada, tipoTotal) {
        const valores = parcelas.map(p => centavos(p.valor));
        const total = centavos(informado);
        const adiantamento = entrada === '' ? 0n : centavos(entrada);
        if (!parcelas.length || valores.some(p => p === null) || total === null || adiantamento === null) return null;
        const alvo = tipoTotal === 'compra' ? total - adiantamento : total;
        return alvo - valores.reduce((soma, valor) => soma + valor, 0n);
    }

    function reconciliar(parcelas, informado, entrada, tipoTotal) {
        const diferenca = diferencaParcelas(parcelas, informado, entrada, tipoTotal);
        if (diferenca === null) return null;
        const ultimo = centavos(parcelas.at(-1).valor) + diferenca;
        if (ultimo <= 0n) return null;
        return [...parcelas.slice(0, -1), { ...parcelas.at(-1), valor: decimal(ultimo) }];
    }

    if (typeof module === 'object' && module.exports) {
        module.exports = { centavos, decimal, somarMeses, cronograma, diferencaParcelas, reconciliar };
    }
    if (typeof document === 'undefined') return;

    function iniciarEditor(root) {
        const form = root.querySelector('#form-compra');
        const lista = root.querySelector('[data-propostas]');
        const modelo = root.querySelector('#modelo-proposta');
        const maximo = Number(root.dataset.maxParcelas);
        const maxPropostas = Number(root.dataset.maxPropostas);
        const aviso = root.querySelector('[data-editor-status]');
        const inicial = JSON.parse(root.querySelector('#compras-dados').textContent);
        const campo = (card, nome) => card.querySelector('[data-campo="' + nome + '"]');

        function ler(card) {
            const dados = Object.fromEntries(Array.from(card.querySelectorAll('[data-campo]'), e => [
                e.dataset.campo, e.type === 'checkbox' && !e.checked ? '' : e.value
            ]));
            dados.personalizado = card.dataset.personalizado === '1';
            dados.parcelas = dados.personalizado ? Array.from(card.querySelectorAll('tbody tr'), tr => ({
                data: tr.querySelector('[type="date"]').value, valor: tr.querySelector('[inputmode="decimal"]').value
            })) : [];
            return dados;
        }

        function parcelasAtuais(dados) {
            return dados.personalizado ? dados.parcelas : cronograma(dados.primeira, Number(dados.quantidade), dados.valor_parcela, maximo);
        }

        function tabela(card, valores) {
            const tbody = card.querySelector('tbody');
            tbody.replaceChildren();
            card.dataset.personalizado = valores.length ? '1' : '0';
            valores.forEach((item, i) => {
                const linha = tbody.insertRow();
                linha.insertCell().textContent = String(i + 1);
                const vencimento = document.createElement('input');
                vencimento.type = 'date';
                vencimento.required = true;
                vencimento.value = item.data;
                vencimento.max = form.elements.data.max;
                vencimento.setAttribute('aria-label', 'Vencimento da parcela ' + (i + 1));
                vencimento.className = 'form-control form-control-sm';
                linha.insertCell().append(vencimento);
                const valor = document.createElement('input');
                valor.inputMode = 'decimal';
                valor.required = true;
                valor.value = item.valor;
                valor.className = 'form-control form-control-sm';
                valor.setAttribute('aria-label', 'Valor da parcela ' + (i + 1));
                linha.insertCell().append(valor);
            });
        }

        function atualizar(card) {
            const dados = ler(card);
            const parcelado = dados.modo === 'parcelado';
            const cartao = Boolean(dados.cartao_id);
            const manual = !cartao || Boolean(dados.vencimento_manual);
            card.querySelectorAll('[data-parcelado]').forEach(area => {
                area.hidden = !parcelado;
                area.querySelectorAll('input,select').forEach(input => { input.disabled = !parcelado; });
            });
            card.querySelector('[data-parcelas]').hidden = !dados.personalizado;
            card.querySelector('[data-acao="gerar"]').hidden = dados.personalizado;
            card.querySelector('[data-acao="regular"]').hidden = !dados.personalizado;
            campo(card, 'quantidade').readOnly = dados.personalizado;
            campo(card, 'primeira').readOnly = dados.personalizado;
            const mostrarPrimeira = manual && (parcelado || cartao);
            card.querySelector('[data-primeira]').hidden = !mostrarPrimeira;
            campo(card, 'primeira').disabled = !mostrarPrimeira;
            campo(card, 'primeira').required = mostrarPrimeira && !dados.personalizado;
            card.querySelectorAll('[data-condicao-cartao]').forEach(area => { area.hidden = !cartao; });
            if (cartao) campo(card, 'pagamento').value = 'credito';
            campo(card, 'valor_parcela').required = parcelado && !dados.personalizado;
            campo(card, 'data_entrada').required = parcelado && (centavos(dados.entrada) ?? 0n) > 0n;
            const parcelas = parcelasAtuais(dados);
            const diferenca = diferencaParcelas(parcelas, dados.total_loja, dados.entrada, dados.tipo_total);
            const status = card.querySelector('[data-cronograma-status]');
            status.textContent = diferenca === null ? '' : diferenca === 0n
                ? 'O cronograma confere com o total informado.'
                : 'Ajuste necessário no total das parcelas: R$ ' + decimal(diferenca) + '.';
            card.querySelector('[data-acao="reconciliar"]').hidden = diferenca === null || diferenca === 0n;
            const indice = Array.from(lista.children).indexOf(card) + 1;
            card.querySelector('[data-proposta-titulo]').textContent = 'Proposta ' + indice + (dados.fornecedor ? ' · ' + dados.fornecedor : '');
        }

        function adicionar(dados = {}) {
            if (lista.children.length >= maxPropostas) {
                aviso.textContent = 'Limite de propostas atingido.';
                return null;
            }
            const card = modelo.content.firstElementChild.cloneNode(true);
            Object.entries(dados).forEach(([nome, valor]) => {
                const controle = campo(card, nome);
                if (controle?.type === 'checkbox') controle.checked = String(valor) === '1';
                else if (controle) controle.value = valor;
            });
            lista.append(card);
            tabela(card, dados.personalizado ? dados.parcelas : []);
            atualizar(card);
            return card;
        }

        inicial.forEach(dados => adicionar(dados));
        if (!lista.children.length) adicionar();
        (lista.children[Number(form.elements.favorita.value)] || lista.firstElementChild).querySelector('[data-favorita]').checked = true;

        lista.addEventListener('input', evento => {
            const card = evento.target.closest('details');
            if (card) atualizar(card);
        });
        form.addEventListener('click', evento => {
            const atalho = evento.target.closest('[data-preencher-imprevisto]');
            if (atalho) {
                form.elements.valor_imprevisto.value = atalho.dataset.preencherImprevisto;
                form.elements.valor_imprevisto.focus();
                return;
            }
            const botao = evento.target.closest('[data-acao]');
            if (!botao) return;
            aviso.textContent = '';
            const acao = botao.dataset.acao;
            if (acao === 'adicionar') {
                adicionar()?.querySelector('[data-campo="fornecedor"]').focus();
                return;
            }
            const card = botao.closest('details');
            const dados = ler(card);
            if (acao === 'duplicar') {
                adicionar(dados)?.querySelector('[data-campo="fornecedor"]').focus();
            } else if (acao === 'excluir') {
                if (lista.children.length === 1) {
                    aviso.textContent = 'Mantenha pelo menos uma proposta.';
                    return;
                }
                const favorita = card.querySelector('[data-favorita]').checked;
                card.remove();
                if (favorita) lista.firstElementChild.querySelector('[data-favorita]').checked = true;
                Array.from(lista.children).forEach(atualizar);
            } else if (acao === 'regular') {
                tabela(card, []);
                atualizar(card);
            } else {
                const existentes = parcelasAtuais(dados);
                const novos = acao === 'reconciliar'
                    ? reconciliar(existentes, dados.total_loja, dados.entrada, dados.tipo_total)
                    : existentes;
                if (!novos?.length) {
                    aviso.textContent = dados.cartao_id && !dados.vencimento_manual
                        ? 'Informe um vencimento manual para editar o cronograma. Em modo automático, a análise usa as faturas do cartão.'
                        : 'Confira o primeiro vencimento, a quantidade e o valor das parcelas. A última parcela ajustada precisa ficar positiva.';
                    return;
                }
                tabela(card, novos);
                atualizar(card);
                card.querySelector('[data-parcelas] input')?.focus();
                if (acao === 'reconciliar') aviso.textContent = 'Última parcela ajustada. Confira o cronograma antes de continuar.';
            }
        });
        function atualizarImprevisto() {
            const tipo = form.elements.tipo_imprevisto.value;
            const grupos = {
                data: Boolean(tipo), valor: tipo && tipo !== 'atraso', rapidos: tipo === 'extra',
                meses: ['renda', 'aumento'].includes(tipo), atraso: tipo === 'atraso'
            };
            form.querySelectorAll('[data-imprevisto]').forEach(area => {
                const mostrar = grupos[area.dataset.imprevisto];
                area.hidden = !mostrar;
                area.querySelectorAll('input').forEach(input => { input.disabled = !mostrar; });
            });
        }
        form.elements.tipo_imprevisto.addEventListener('change', atualizarImprevisto);
        atualizarImprevisto();
        form.addEventListener('invalid', evento => {
            let detalhes = evento.target.closest('details');
            while (detalhes) {
                detalhes.open = true;
                detalhes = detalhes.parentElement.closest('details');
            }
        }, true);
        form.addEventListener('submit', () => {
            const cards = Array.from(lista.children);
            form.elements.favorita.value = String(Math.max(0, cards.findIndex(card => card.querySelector('[data-favorita]').checked)));
            const propostas = cards.map(ler).map(p => p.modo === 'vista' ? { ...p, tipo_total: 'compra' } : p);
            form.elements.propostas_json.value = JSON.stringify(propostas);
        });
        root.querySelectorAll('[data-abrir-resultado]').forEach(link => link.addEventListener('click', () => {
            const alvo = document.getElementById(link.hash.slice(1));
            if (alvo) alvo.open = true;
        }));
    }

    function iniciarGrafico(root) {
        const origem = root.querySelector('#compra-grafico-dados');
        if (!origem || !window.Chart) return;
        const dados = JSON.parse(origem.textContent);
        const reserva = Number(dados.reserva);
        const alvo = Number(dados.alvo);
        const seletor = root.querySelector('#compra-grafico-proposta');
        const escolha = () => dados.propostas[Number(seletor.value)].map(Number);
        const pontosDeRisco = valores => valores.map(valor => valor <= reserva || valor < alvo ? valor : null);
        const corDoRisco = ctx => ctx.raw < 0 ? '#dc3545' : '#b58105';
        const moeda = new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' });
        const grafico = new window.Chart(root.querySelector('#compra-grafico'), {
            type: 'line',
            data: { labels: dados.dias, datasets: [
                { label: 'Sem compra', data: dados.original.map(Number), borderColor: '#0d6efd', pointRadius: 0 },
                { label: 'Com compra', data: escolha(), borderColor: '#6741a5', pointRadius: 0 },
                { label: 'Reserva mínima', data: dados.dias.map(() => reserva), borderColor: '#8b671a', borderDash: [5, 4], pointRadius: 0 },
                { label: 'Dias de risco', data: pontosDeRisco(escolha()), showLine: false, pointRadius: 3,
                  pointBackgroundColor: corDoRisco, pointBorderColor: corDoRisco }
            ] },
            options: {
                responsive: true, maintainAspectRatio: false,
                interaction: { intersect: false, mode: 'index' },
                scales: { x: { ticks: { maxTicksLimit: 8 } }, y: { ticks: { callback: valor => moeda.format(valor) } } },
                plugins: { tooltip: { callbacks: { label: item => item.dataset.label + ' ' + moeda.format(item.parsed.y) } } }
            }
        });
        seletor.addEventListener('change', () => {
            grafico.data.datasets[1].data = escolha();
            grafico.data.datasets[3].data = pontosDeRisco(escolha());
            grafico.update();
        });
    }

    const root = document.getElementById('simulador-compras');
    if (root) {
        iniciarEditor(root);
        iniciarGrafico(root);
    }
})();
