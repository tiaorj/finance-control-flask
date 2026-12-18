from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from flask import Flask
from commands.diagnostico_saldo_previsto import diagnosticar
from routes import dashboard, financas
from services.financeiro.calculos import dinheiro, ler_valor
from services.financeiro.projecoes import Evento, comparar_cenarios, composicao_mensal, fim_projecao, projetar
from services.financeiro.recorrencias import somar_meses
from services.financeiro.simulacoes import eventos_simulados
from test_financas_edicao import CursorTeste

D = Decimal
HOJE = date(2026, 12, 17)
JANEIRO = date(2027, 1, 1)
FIM = date(2027, 2, 28)


class PlanejamentoTest(unittest.TestCase):
    def test_cenario_de_validacao_e_simulacao(self):
        entradas_saidas = [
            (date(2026, 12, 18), '-1597.28'), (date(2026, 12, 20), '3276.92'),
            (date(2027, 1, 5), '7000.00'), (date(2027, 1, 12), '-9334.19'),
            (date(2027, 2, 5), '7000.00'), (date(2027, 2, 12), '-11578.89'),
        ]
        eventos = [Evento(dia, D(valor), 'despesa' if valor.startswith('-') else 'receita', 'teste')
                   for dia, valor in entradas_saidas]
        original = projetar(D('12876.86'), eventos, HOJE, FIM, D('5000'))
        self.assertEqual([mes['final'] for mes in original['meses']], [D('14556.50'), D('12222.31'), D('7643.42')])
        ajuste = eventos_simulados('extraordinario', D('2500'), date(2027, 2, 27), HOJE, FIM)
        simulado = projetar(D('12876.86'), eventos + ajuste, HOJE, FIM, D('5000'))
        self.assertEqual(simulado['final'], D('5143.42'))
        self.assertEqual(original['inicial'], D('12876.86'))
        self.assertEqual(original['final'], D('7643.42'))

    def test_reserva_e_deficit_antes_do_salario_atravessam_o_ano(self):
        dados = projetar(D('1000'), [
            Evento(date(2026, 12, 20), D('-1500'), 'despesa', 'teste'),
            Evento(date(2027, 1, 5), D('3000'), 'receita', 'teste'),
        ], HOJE, JANEIRO.replace(day=31), D('800'))
        self.assertEqual(dados['meses'][1]['inicial'], D('-500'))
        self.assertEqual(dados['final'], D('2500'))
        self.assertEqual(dados['minimo'], D('-500'))
        self.assertEqual(dados['data_minimo'], date(2026, 12, 20))
        self.assertEqual(dados['primeiro_negativo'], dados['data_minimo'])
        self.assertEqual(dados['primeiro_abaixo'], dados['data_minimo'])
        self.assertEqual(dados['disponivel'], D('0'))
        self.assertEqual(dados['margem'], D('-1300'))
        self.assertEqual(dados['meses'][1]['cor'], 'danger')

    def test_fevereiro_e_precisao(self):
        self.assertEqual(somar_meses(date(2028, 1, 31), 1), date(2028, 2, 29))
        self.assertEqual(somar_meses(date(2027, 1, 31), 1), FIM)
        self.assertEqual(fim_projecao(date(2028, 2, 29), '12m'), date(2029, 2, 28))
        self.assertEqual(fim_projecao(HOJE, '30'), date(2027, 1, 16))
        self.assertEqual(ler_valor('R$ 1.234,565'), D('1234.57'))
        eventos = [Evento(HOJE, D('0.10'), 'receita', 'teste')] * 100
        self.assertEqual(projetar(D('-0.03'), eventos, HOJE, HOJE)['final'], D('9.97'))

    def test_ajustes_recorrentes(self):
        ajustes = eventos_simulados('salario', D('-200'), date(2027, 1, 31), HOJE, FIM, mensal=True)
        self.assertEqual([(e.dia, e.valor) for e in ajustes], [(date(2027, 1, 31), D('-200')), (FIM, D('-200'))])
        reducao = eventos_simulados('reducao', D('10'), HOJE, HOJE, FIM)
        self.assertEqual(projetar(D('0'), reducao, HOJE, FIM)['final'], D('10'))


class FinanceiroMemoria:
    def setUp(self):
        self.conn = sqlite3.connect(':memory:')
        self.addCleanup(self.conn.close)
        self.conn.executescript("""
            CREATE TABLE Usuarios (UsuarioId INTEGER PRIMARY KEY);
            INSERT INTO Usuarios VALUES (1), (2);
            CREATE TABLE FIN_Carteiras (CarteiraId INT, UsuarioId INT, Ativa INT, SaldoAtual NUMERIC,
                                       DataAtualizacao TEXT);
            INSERT INTO FIN_Carteiras VALUES (1, 1, 1, 1000, NULL), (2, 1, 1, 500, NULL), (3, 2, 1, 900, NULL);
            CREATE TABLE FIN_Caixa (UsuarioId INT, MesReferencia INT, AnoReferencia INT, SaldoAtual NUMERIC,
                                    DataAtualizacao TEXT, UNIQUE (UsuarioId, MesReferencia, AnoReferencia));
            INSERT INTO FIN_Caixa VALUES (1, 12, 2026, 1500, NULL), (2, 12, 2026, 900, NULL);
            CREATE TABLE FIN_Lancamentos (
                LancamentoId INTEGER PRIMARY KEY, UsuarioId INT, ValorEstimado NUMERIC, ValorReal NUMERIC,
                Pago INT, CarteiraId INT, MesReferencia INT, AnoReferencia INT, DataVencimento TEXT,
                DataPagamento TEXT, LancamentoRecorrenteId INT);
            INSERT INTO FIN_Lancamentos VALUES (1, 1, 100, 0, 0, NULL, 1, 2027, '2027-01-01', NULL, NULL),
                                               (2, 2, 80, 0, 0, NULL, 1, 2027, '2027-01-01', NULL, NULL);
            CREATE TABLE FIN_Rendas (
                RendaId INTEGER PRIMARY KEY, UsuarioId INT, ValorPrevisto NUMERIC, ValorReal NUMERIC,
                CarteiraId INT, MesReferencia INT, AnoReferencia INT, DataRecebimento TEXT,
                DataRecebimentoEfetivo TEXT, RendaRecorrenteId INT, Descricao TEXT, CategoriaRendaId INT);
            INSERT INTO FIN_Rendas VALUES (1, 1, 200, 0, NULL, 1, 2027, '2027-01-05', NULL, NULL, 'Entrada', NULL);
            CREATE TABLE FIN_RendaRecorrenteOcorrencias (
                UsuarioId INT, RendaRecorrenteId INT, RendaId INT, MesReferencia INT, AnoReferencia INT,
                Ignorado INT DEFAULT 0);
            CREATE TABLE FIN_LancamentoRecorrenteOcorrencias (
                UsuarioId INT, LancamentoRecorrenteId INT, LancamentoId INT, MesReferencia INT,
                AnoReferencia INT, Ignorado INT DEFAULT 0, DataSincronizacao TEXT);
            CREATE TABLE FIN_AssinaturaLancamentos (UsuarioId INT, AssinaturaId INT, LancamentoId INT,
                MesReferencia INT, AnoReferencia INT, Ignorado INT DEFAULT 0, DataSincronizacao TEXT);
            CREATE TABLE FIN_Assinaturas (UsuarioId INT, AssinaturaId INT, Valor NUMERIC, Ativa INT,
                DataRenovacao TEXT, Ciclo TEXT);
            CREATE TABLE FIN_RendasRecorrentes (UsuarioId INT, RendaRecorrenteId INT, ValorPrevisto NUMERIC,
                Ativa INT, DataInicio TEXT, DataFim TEXT, DiaRecebimento INT, IntervaloMeses INT);
            CREATE TABLE FIN_LancamentosRecorrentes (UsuarioId INT, LancamentoRecorrenteId INT,
                ValorEstimado NUMERIC, Ativa INT, DataInicio TEXT, DataFim TEXT,
                DiaVencimento INT, IntervaloMeses INT, ParcelaInicial INT, ParcelaTotal INT);
            CREATE TABLE FIN_PreferenciasPlanejamento (UsuarioId INT PRIMARY KEY, ReservaMinima NUMERIC);
        """)
        self.conn.executescript("""
            ALTER TABLE FIN_Lancamentos ADD Descricao TEXT DEFAULT 'Despesa de teste';
            ALTER TABLE FIN_Assinaturas ADD Nome TEXT DEFAULT 'Assinatura de teste';
            ALTER TABLE FIN_LancamentosRecorrentes ADD Descricao TEXT DEFAULT 'Despesa fixa de teste';
            ALTER TABLE FIN_RendasRecorrentes ADD Descricao TEXT DEFAULT 'Receita fixa de teste';
        """)
        self.app = Flask(__name__, template_folder=str(Path(__file__).resolve().parents[1] / 'templates'))
        self.app.config.update(TESTING=True, SECRET_KEY='teste')
        self.app.register_blueprint(financas.financas_bp)
        self.app.url_build_error_handlers.append(lambda error, endpoint, values: '/stub')
        self.app.jinja_env.globals.update(current_user=SimpleNamespace(is_authenticated=True),
                                          usuario_tem_modulo=lambda *_: True, usuario_eh_admin=lambda: False,
                                          csrf_token=lambda: 'teste')
        self.app.jinja_env.filters['formato_real'] = lambda v: f'{v:.2f}'.replace('.', ',')
        self.client = self.app.test_client()
        self.enterContext(patch.multiple(
            financas, current_user=SimpleNamespace(is_authenticated=True, get_id=lambda: '1'),
            get_db_cursor=self.db, hoje_financeiro=lambda: HOJE,
        ))

    @contextmanager
    def db(self):
        with self.conn:
            yield CursorTeste(self.conn)


class FinanceiroIntegradoTest(FinanceiroMemoria, unittest.TestCase):
    def post(self, endpoint, json=None, data=None):
        return self.client.post('/app/financeiro/' + endpoint, json=json, data=data)

    def saldos(self):
        return [dinheiro(r[0]) for r in self.conn.execute('SELECT SaldoAtual FROM FIN_Carteiras ORDER BY CarteiraId')]

    def test_pagamento_antecipado_repetido_e_projecao(self):
        for _ in range(2):
            res = self.post('baixar-gasto/1', json={'carteira_id': 1, 'data_pagamento': HOJE.isoformat()})
            self.assertEqual(res.status_code, 200, res.json)
        self.assertEqual(self.saldos(), [D('900'), D('500'), D('900')])
        self.assertEqual(self.conn.execute("""
            SELECT Pago, ValorEstimado, ValorReal, DataVencimento, MesReferencia, DataPagamento
            FROM FIN_Lancamentos WHERE LancamentoId=1
        """).fetchone(), (1, 100, 100, JANEIRO.isoformat(), 1, HOJE.isoformat()))
        with self.db() as cursor:
            dez = financas.montar_fluxo_caixa_diario(cursor, 1, 12, 2026, D('1400'), hoje=HOJE)
            original, _ = comparar_cenarios(cursor, [1], HOJE, FIM)
        self.assertEqual(dez['total_saidas'], D('100'))
        self.assertEqual(original['meses'][1]['despesas'], D('0'))

    def test_parcial_editar_carteira_e_estornar(self):
        res = self.post('atualizar-valor-real/1', json={'valor': '30', 'carteira_id': 1, 'parcial': True})
        self.assertEqual(res.status_code, 200, res.json)
        with self.db() as cursor:
            original, _ = comparar_cenarios(cursor, [1], HOJE, FIM)
        self.assertEqual(original['meses'][1]['despesas'], D('70'))
        res = self.post('atualizar-valor-real/1', json={'valor': '90', 'carteira_id': 2})
        self.assertEqual(res.status_code, 200, res.json)
        self.assertEqual(self.saldos(), [D('1000'), D('410'), D('900')])
        self.assertEqual(self.post('atualizar-valor-real/1', json={'valor': '0'}).status_code, 200)
        self.assertEqual(self.saldos(), [D('1000'), D('500'), D('900')])
        self.assertEqual(self.conn.execute('SELECT Pago, DataPagamento FROM FIN_Lancamentos WHERE LancamentoId=1').fetchone(),
                         (0, None))

    def test_data_retroativa_corrige_caixa_do_mes_e_saldo_corrente(self):
        self.conn.execute('UPDATE FIN_Carteiras SET Ativa = 0 WHERE UsuarioId = 1')
        self.conn.execute("INSERT INTO FIN_Caixa VALUES (1, 11, 2026, 1600, NULL)")
        self.conn.commit()
        resposta = self.post('baixar-gasto/1', json={'data_pagamento': '2026-11-30'})
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(self.conn.execute(
            'SELECT MesReferencia, SaldoAtual FROM FIN_Caixa WHERE UsuarioId=1 ORDER BY MesReferencia',
        ).fetchall(), [(11, 1500), (12, 1400)])
        resposta = self.post('atualizar-valor-real/1', json={'valor': '100', 'data_pagamento': HOJE.isoformat()})
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(self.conn.execute(
            'SELECT MesReferencia, SaldoAtual FROM FIN_Caixa WHERE UsuarioId=1 ORDER BY MesReferencia',
        ).fetchall(), [(11, 1600), (12, 1400)])

    def test_excluir_reverte_e_nao_altera_outro_usuario(self):
        self.assertEqual(self.post('baixar-gasto/2', json={'carteira_id': 1}).status_code, 400)
        self.assertEqual(self.post('baixar-gasto/1', json={'carteira_id': 3}).status_code, 400)
        self.assertEqual(self.post('baixar-gasto/1', json={'carteira_id': 1}).status_code, 200)
        self.assertEqual(self.post('deletar-gasto/1').status_code, 200)
        self.assertEqual(self.saldos(), [D('1000'), D('500'), D('900')])
        self.assertEqual(self.conn.execute('SELECT LancamentoId FROM FIN_Lancamentos').fetchall(), [(2,)])

    def test_renda_antecipada_repetida_estorno_do_real_e_saldo_sem_carteira(self):
        self.conn.execute('UPDATE FIN_Carteiras SET Ativa = 0 WHERE UsuarioId = 1')
        self.conn.commit()
        for _ in range(2):
            res = self.post('receber-renda/1', data={'data_recebimento_efetivo': HOJE.isoformat()})
            self.assertEqual(res.status_code, 302)
        self.assertEqual(self.conn.execute('SELECT ValorReal, DataRecebimentoEfetivo FROM FIN_Rendas WHERE RendaId=1').fetchone(),
                         (200, HOJE.isoformat()))
        self.assertEqual(self.conn.execute('SELECT SaldoAtual FROM FIN_Caixa WHERE UsuarioId=1').fetchone(), (1700,))
        self.assertEqual(self.post('editar-renda/1', json={'descricao': 'Entrada', 'valor_previsto': '200', 'valor_real': '160'}).status_code, 200)
        self.assertEqual(self.post('reabrir-renda/1').status_code, 302)
        self.assertEqual(self.conn.execute('SELECT SaldoAtual FROM FIN_Caixa WHERE UsuarioId=1').fetchone(), (1500,))

    def test_recorrencias_materializadas_encerradas_e_simulacao_somente_leitura(self):
        self.conn.executescript("""
            INSERT INTO FIN_LancamentosRecorrentes
                (UsuarioId, LancamentoRecorrenteId, ValorEstimado, Ativa, DataInicio, DataFim, DiaVencimento,
                 IntervaloMeses, ParcelaInicial, ParcelaTotal) VALUES (1, 10, 100, 1, '2026-12-31', NULL, 31, 1, 1, 2);
            INSERT INTO FIN_LancamentoRecorrenteOcorrencias VALUES (1, 10, 1, 1, 2027, 0, NULL);
            INSERT INTO FIN_RendasRecorrentes
                (UsuarioId, RendaRecorrenteId, ValorPrevisto, Ativa, DataInicio, DataFim, DiaRecebimento, IntervaloMeses) VALUES (1, 11, 200, 1, '2027-01-05', '2027-01-05', 5, 1);
            INSERT INTO FIN_RendaRecorrenteOcorrencias VALUES (1, 11, 1, 1, 2027, 0);
            INSERT INTO FIN_Assinaturas (UsuarioId, AssinaturaId, Valor, Ativa, DataRenovacao, Ciclo) VALUES (1, 20, 10, 1, '2026-12-20', 'mensal');
            INSERT INTO FIN_AssinaturaLancamentos VALUES (1, 20, 99, 1, 2027, 1, NULL);
        """)
        alteracoes_antes = self.conn.total_changes
        ajuste = eventos_simulados('despesa', D('100'), FIM, HOJE, FIM)
        with self.db() as cursor:
            original, simulado = comparar_cenarios(cursor, [1], HOJE, FIM, D('500'), ajuste)
        self.assertEqual([m['despesas'] for m in original['meses']], [D('110'), D('100'), D('10')])
        self.assertEqual([m['receitas'] for m in original['meses']], [D('0'), D('200'), D('0')])
        self.assertEqual(simulado['final'], original['final'] - D('100'))
        self.assertEqual(self.conn.total_changes, alteracoes_antes)
        self.assertEqual(self.saldos(), [D('1000'), D('500'), D('900')])

    def test_reproduz_divergencia_e_isola_saldo_mensal_do_acumulado(self):
        self.conn.executescript("""
            UPDATE FIN_Carteiras SET SaldoAtual = 10920.53 WHERE CarteiraId = 1;
            UPDATE FIN_Caixa SET SaldoAtual = 11420.53 WHERE UsuarioId = 1;
            INSERT INTO FIN_Rendas (RendaId, UsuarioId, ValorPrevisto, ValorReal, DataRecebimento,
                                    MesReferencia, AnoReferencia, Descricao)
            VALUES (3, 1, 17432.19, 0, '2026-11-04', 11, 2026, 'Crédito antigo fictício');
            INSERT INTO FIN_Lancamentos (LancamentoId, UsuarioId, ValorEstimado, ValorReal, Pago,
                                          MesReferencia, AnoReferencia, DataVencimento, Descricao)
            VALUES (3, 1, 1680.31, 0, 0, 12, 2026, '2026-12-26', 'Despesa do mês fictícia');
        """)
        antes = self.conn.total_changes
        with self.db() as cursor:
            dados = diagnosticar(cursor, 1, 2026, 12, HOJE)
        self.assertEqual(dados['mensal']['inicial'], D('11420.53'))
        self.assertEqual(dados['mensal']['receitas'], D('0'))
        self.assertEqual(dados['mensal']['despesas'], D('1680.31'))
        self.assertEqual(dados['mensal']['final'], D('9740.22'))
        self.assertEqual(dados['projecao']['final'], D('9740.22'))
        with self.db() as cursor:
            base, simulado = comparar_cenarios(cursor, [1], HOJE, date(2026, 12, 31),
                                                incluir_receitas_atrasadas=True)
        self.assertEqual(base['disponivel'], D('9740.22'))
        self.assertEqual(simulado['final'], D('27172.41'))
        self.assertEqual(dados['saldo_com_receitas_atrasadas'], D('27172.41'))
        self.assertEqual(dados['modelo_anterior_menos_mensal'], D('17432.19'))
        excluida, = dados['receitas_atrasadas_excluidas']
        self.assertEqual((excluida.registro_id, excluida.competencia, excluida.data_original, excluida.dia),
                         (3, date(2026, 11, 1), date(2026, 11, 4), HOJE))
        self.assertEqual([f['origem'] for f in dados['fontes_saldo']], ['FIN_Carteiras', 'FIN_Carteiras'])
        self.assertEqual(self.conn.total_changes, antes)
        resposta = self.post('planejamento', data={'incluir_receitas_atrasadas': '1'})
        self.assertEqual(resposta.status_code, 200)
        html = resposta.get_data(as_text=True)
        self.assertIn('Crédito antigo fictício', html)
        self.assertIn('composicaoSimulacao', html)
        self.assertIn('Disponível para gastar', html)
        self.assertIn('data-bs-target="#composicaoPlanejamento"', html)

        self.conn.executescript("""
            ALTER TABLE FIN_Lancamentos ADD CategoriaId INT DEFAULT 1;
            ALTER TABLE FIN_Carteiras ADD Nome TEXT DEFAULT 'Carteira teste';
            ALTER TABLE FIN_Carteiras ADD Tipo TEXT DEFAULT 'banco';
            ALTER TABLE FIN_Carteiras ADD CorHex TEXT DEFAULT '#123456';
            CREATE TABLE FIN_Categorias (CategoriaId INT, UsuarioId INT, Nome TEXT, CorHex TEXT);
            INSERT INTO FIN_Categorias VALUES (1, 1, 'Teste', '#123456');
        """)
        def capturar_painel(_template, **contexto):
            self.assertEqual(contexto['saldo_bancario'], D('11420.53'))
            if contexto['mes_corrente']:
                self.assertEqual(contexto['saldo_em_caixa'], D('11420.53'))
                self.assertEqual(contexto['rendas_a_receber'], D('0'))
                self.assertEqual(contexto['pendentes'], D('1680.31'))
                self.assertEqual(contexto['sobra'], D('9740.22'))
            else:
                self.assertEqual(contexto['sobra'], D('9840.22'))
            self.assertEqual(contexto['composicao_card']['final'], contexto['sobra'])
            return 'ok'

        with patch.multiple(
            financas, render_template=capturar_painel,
            sincronizar_assinaturas_periodo=lambda *_: None,
            sincronizar_rendas_recorrentes_periodo=lambda *_: None,
            sincronizar_lancamentos_recorrentes_periodo=lambda *_: None,
            montar_resumo_assinaturas=lambda *args, **kwargs: {},
            montar_resumo_metas=lambda *args, **kwargs: {},
        ):
            self.assertEqual(self.client.get('/app/financeiro?ano=2026&mes=12').status_code, 200)
            self.assertEqual(self.client.get('/app/financeiro?ano=2027&mes=1').status_code, 200)

        def capturar_portal(_template, **contexto):
            self.assertEqual(contexto['saldo_atual'], D('11420.53'))
            self.assertEqual(contexto['rendas_a_receber'], D('0'))
            self.assertEqual(contexto['contas_pendentes'], D('1680.31'))
            self.assertEqual(contexto['saldo_previsto'], D('9740.22'))
            self.assertEqual(contexto['composicao_card']['final'], contexto['saldo_previsto'])
            return 'ok'

        with self.app.test_request_context('/admin/dashboard'), patch.multiple(
            dashboard, render_template=capturar_portal, get_db_cursor=self.db,
            current_user=SimpleNamespace(get_id=lambda: '1'),
            usuario_tem_modulo=lambda modulo: modulo == 'finance',
            sincronizar_assinaturas_periodo=lambda *_: None,
            sincronizar_rendas_recorrentes_periodo=lambda *_: None,
            sincronizar_lancamentos_recorrentes_periodo=lambda *_: None,
        ), patch.object(dashboard, 'datetime') as relogio:
            relogio.now.return_value = datetime.combine(HOJE, datetime.min.time())
            self.assertEqual(dashboard.index.__wrapped__(), 'ok')

    def test_atrasos_legado_e_familia_com_recorrencias_e_assinatura(self):
        self.conn.executescript("""
            INSERT INTO FIN_Rendas (RendaId, UsuarioId, ValorPrevisto, ValorReal, DataRecebimento,
                                    MesReferencia, AnoReferencia, Descricao)
            VALUES (3, 1, 999, 50, NULL, 11, 2026, 'Receita legada já baixada'),
                   (4, 2, 150, 0, '2026-12-20', 12, 2026, 'Receita familiar futura'),
                   (5, 2, 600, 0, '2026-11-20', 11, 2026, 'Receita familiar antiga'),
                   (6, 1, 40, 0, '2027-01-02', 11, 2026, 'Receita reprogramada');
            INSERT INTO FIN_Lancamentos (LancamentoId, UsuarioId, ValorEstimado, ValorReal, Pago,
                                          MesReferencia, AnoReferencia, DataVencimento)
            VALUES (3, 1, 30, 0, 0, 11, 2026, '2026-11-20'),
                   (4, 1, 70, 70, 1, 11, 2026, NULL),
                   (5, 1, 10, 0, 0, 12, 2026, '2026-12-20');
            INSERT INTO FIN_Assinaturas (UsuarioId, AssinaturaId, Valor, Ativa, DataRenovacao, Ciclo)
            VALUES (1, 20, 10, 1, '2026-12-20', 'mensal');
            INSERT INTO FIN_AssinaturaLancamentos VALUES (1, 20, 5, 12, 2026, 0, NULL);
        """)
        with self.db() as cursor:
            individual, _ = comparar_cenarios(cursor, [1], HOJE, FIM)
            familiar, _ = comparar_cenarios(cursor, [1, 2], HOJE, FIM, usuarios_saldo=[1])
            mensal = composicao_mensal(cursor, [1, 2], HOJE.replace(day=1), familiar['inicial'])
            with patch('commands.diagnostico_saldo_previsto.usuarios_visiveis_financeiro', return_value=[1, 2]):
                dados = diagnosticar(cursor, 1, 2026, 12, HOJE, familia=True)
        self.assertEqual(individual['inicial'], familiar['inicial'])
        self.assertEqual(familiar['despesas_anteriores'], D('30'))
        self.assertEqual(familiar['meses'][0]['despesas'], D('40'))
        self.assertEqual(familiar['meses'][0]['receitas'], D('150'))
        self.assertEqual(familiar['meses'][1]['receitas'], D('240'))
        self.assertEqual(familiar['meses'][1]['despesas'], D('190'))
        self.assertEqual([e.registro_id for e in familiar['receitas_excluidas']], [5])
        self.assertEqual(mensal['final'], D('1640'))
        self.assertEqual([r['registro'] for r in dados['historico_sem_data']], [3, 4])
        assinaturas = [l['evento'] for l in familiar['composicao']['eventos']
                       if l['evento'].fonte_regra == 'FIN_Assinaturas']
        self.assertEqual([(e.competencia.month, e.registro_id) for e in assinaturas], [(12, 5), (1, None), (2, None)])

    def test_regras_materializadas_repetidas_aparecem_uma_vez_na_projecao(self):
        self.conn.executescript("""
            INSERT INTO FIN_LancamentosRecorrentes
                (UsuarioId, LancamentoRecorrenteId, ValorEstimado, Ativa, DataInicio, DiaVencimento, IntervaloMeses)
            VALUES (1, 13, 55, 1, '2026-11-25', 25, 1);
            INSERT INTO FIN_Lancamentos (LancamentoId, UsuarioId, ValorEstimado, ValorReal, Pago,
                                          MesReferencia, AnoReferencia, DataVencimento, LancamentoRecorrenteId)
            VALUES (3, 1, 55, 0, 0, 11, 2026, '2026-11-25', 13),
                   (4, 1, 55, 0, 0, 11, 2026, '2026-11-25', 13),
                   (5, 1, 55, 0, 0, 12, 2026, '2026-12-25', 13),
                   (6, 1, 55, 0, 0, 12, 2026, '2026-12-25', NULL),
                   (7, 1, 55, 0, 0, 12, 2026, '2026-12-25', NULL),
                   (8, 1, 55, 0, 0, 11, 2026, '2026-11-25', 13);
            UPDATE FIN_Lancamentos SET Descricao = 'Ajuste legítimo da regra' WHERE LancamentoId = 8;
            INSERT INTO FIN_RendasRecorrentes
                (UsuarioId, RendaRecorrenteId, ValorPrevisto, Ativa, DataInicio, DiaRecebimento, IntervaloMeses)
            VALUES (1, 11, 200, 1, '2026-12-30', 30, 1);
            INSERT INTO FIN_Rendas (RendaId, UsuarioId, ValorPrevisto, ValorReal, DataRecebimento,
                                    MesReferencia, AnoReferencia, RendaRecorrenteId)
            VALUES (3, 1, 200, 0, '2026-12-30', 12, 2026, 11),
                   (4, 1, 200, 0, '2026-12-30', 12, 2026, 11);
        """)
        with self.db() as cursor:
            dados = diagnosticar(cursor, 1, 2026, 12, HOJE)
        self.assertEqual(dados['projecao']['receitas'], D('200'))
        self.assertEqual(dados['projecao']['despesas'], D('275'))
        self.assertEqual(dados['mensal']['receitas'], D('200'))
        self.assertEqual(dados['mensal']['despesas'], D('165'))
        self.assertEqual(dados['despesas_anteriores_no_risco'], D('110'))
        self.assertEqual({(e.origem, e.registro_id) for e in dados['duplicados_excluidos']},
                         {('FIN_Lancamentos', 4), ('FIN_Rendas', 4)})
        self.assertEqual(len(dados['ocorrencias_para_revisar']), 2)
        despesas = {l['evento'].registro_id for l in dados['projecao']['eventos'] if l['evento'].tipo == 'despesa'}
        self.assertEqual(despesas, {3, 5, 6, 7, 8})

    def test_pagina_planejamento_reserva_e_visao_familiar_limitada(self):
        resposta = self.post('planejamento', data={'acao': 'salvar_reserva', 'reserva': '500,00'})
        self.assertEqual(resposta.status_code, 302)
        self.assertEqual(self.conn.execute('SELECT * FROM FIN_PreferenciasPlanejamento').fetchall(), [(1, 500)])
        alteracoes_antes = self.conn.total_changes
        with patch.object(financas, 'usuarios_visiveis_financeiro', return_value=[1, 2]):
            resposta = self.post('planejamento?visao=familia&prazo=60', data={
                'tipo': 'despesa', 'valor': '10', 'dia': JANEIRO.isoformat(),
            })
        self.assertEqual(resposta.status_code, 200)
        conteudo = resposta.get_data(as_text=True)
        self.assertIn('Planejamento Financeiro', conteudo)
        self.assertIn('"original": [1500.0,', conteudo)
        self.assertIn('Comparar', conteudo)
        self.assertIn('Simulado', conteudo)
        self.assertEqual(self.conn.total_changes, alteracoes_antes)
