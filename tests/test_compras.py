import json
import re
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal
import unittest
from unittest.mock import patch

from flask_login import LoginManager, UserMixin
from flask_wtf.csrf import CSRFProtect, generate_csrf

from database import PymssqlCursorAdapter
from routes import compras
from services.financeiro.compras import analisar, eventos_compra, horizonte, ler_compra
from services.financeiro.projecoes import Evento, projetar
from services.financeiro.recorrencias import somar_meses
from test_financas_edicao import CursorTeste
import test_planejamento_financeiro as planejamento

D = Decimal
HOJE = date(2026, 12, 17)


def proposta(**alteracoes):
    return dict(dict(fornecedor='Loja de teste', pagamento='credito', modo='parcelado',
                     vista='8800', entrada='2500', data_entrada='2027-02-03',
                     quantidade='12', valor_parcela='587,84', primeira='2027-03-10',
                     total_loja='7054,09', tipo_total='parcelas', personalizado=False), **alteracoes)


def pedido(propostas, **alteracoes):
    return dict(dict(nome='Eletrônico de teste', categoria='Eletrônicos', visao='individual',
                     data='2027-02-03', referencia_pix='8800', reserva='5000', margem='0',
                     favorita='0', propostas=propostas), **alteracoes)


def analisar_fixture(compra, saldo, eventos, fontes=True):
    fim, datas = horizonte(compra, HOJE)
    panorama = projetar(saldo, eventos, HOJE, fim, compra.reserva)
    if fontes:
        panorama['composicao']['fontes'] = [dict(origem='FIN_Carteiras', id=1, saldo=saldo)]
    return analisar(compra, panorama, HOJE, fim, datas)


class ComprasTest(unittest.TestCase):
    def test_cenario_obrigatorio_ate_a_ultima_parcela_com_centavo_e_imprevisto(self):
        # Ajusta o saldo inicial e a primeira despesa pelo mesmo valor, mantendo os fechamentos pedidos.
        fluxos = [('2026-12-18', '-5041.64'), ('2026-12-20', '3276.92'),
                  ('2027-01-05', '7000'), ('2027-01-12', '-9334.19'),
                  ('2027-02-05', '7000'), ('2027-02-12', '-11578.89')]
        eventos = [Evento(date.fromisoformat(dia), D(valor), 'despesa' if valor[0] == '-' else 'receita', 'Teste')
                   for dia, valor in fluxos]
        for i in range(12):
            mes = somar_meses(date(2027, 3, 1), i)
            eventos.extend((Evento(mes.replace(day=5), D('2000'), 'receita', 'Teste'),
                            Evento(mes.replace(day=8), D('-1700'), 'despesa', 'Teste')))
        saldo = D('16321.22')
        compra = ler_compra(pedido([proposta()], tipo_imprevisto='extra', data_imprevisto='2027-02-15',
                                  valor_imprevisto='500'), HOJE, D('5000'))
        analise = analisar_fixture(compra, saldo, eventos)
        self.assertEqual([m['final'] for m in analise['original']['meses'][:3]],
                         [D('14556.50'), D('12222.31'), D('7643.42')])
        resultado = analise['resultados'][0]
        self.assertEqual(resultado['diferenca_loja'], D('-0.01'))
        self.assertEqual(resultado['meses'][2]['saldo'], D('5143.42'))
        self.assertEqual(resultado['meses'][2]['margem'], D('143.42'))
        self.assertEqual(analise['imprevisto']['projecao']['meses'][2]['final'], D('4643.42'))
        self.assertEqual(analise['imprevisto']['projecao']['primeiro_abaixo'], date(2027, 2, 15))
        self.assertEqual(resultado['ultimo'], date(2028, 2, 10))
        self.assertLess(resultado['projecao']['minimo'], compra.reserva)

        cronograma = [dict(data=p.data.isoformat(), valor=str(p.valor)) for p in compra.propostas[0].parcelas]
        cronograma[-1]['valor'] = '587,85'
        compra = ler_compra(pedido([proposta(personalizado=True, parcelas=cronograma)]), HOJE, D('5000'))
        reconciliada = analisar_fixture(compra, saldo, eventos)['resultados'][0]
        self.assertEqual(reconciliada['diferenca_loja'], D('0'))
        self.assertEqual(reconciliada['proposta'].total_parcelas, D('7054.09'))
        self.assertEqual(reconciliada['acrescimo'], D('754.09'))
        self.assertEqual(reconciliada['classificacao']['estado'], 'amarelo')
        self.assertEqual(len(eventos_compra(compra, compra.propostas[0])), 13)

    def test_custos_e_destaques_preservam_diferencas_entre_ofertas(self):
        dados = pedido([
            proposta(pagamento='pix', modo='vista', total_loja='8800', tipo_total='compra'),
            proposta(entrada='0', valor_parcela='900', quantidade='12', total_loja=''),
            proposta(entrada='0', valor_parcela='600', quantidade='18', total_loja=''),
        ], cobertura_confirmada='1')
        compra = ler_compra(dados, HOJE, D('5000'))
        analise = analisar_fixture(compra, D('20000'), [])
        self.assertEqual(analise['destaques']['custo'], 0)
        self.assertEqual(analise['destaques']['parcela'], 2)
        self.assertEqual(analise['destaques']['equilibrio'], 0)
        self.assertEqual(analise['resultados'][0]['proposta'].entrada, D('0'))
        self.assertEqual(len(eventos_compra(compra, compra.propostas[0])), 1)
        self.assertIsNotNone(analise['resultados'][1]['taxa'])
        self.assertEqual(analise['resultados'][1]['proposta'].total, D('10800'))
        self.assertEqual(len({r['projecao']['dias'][-1]['data'] for r in analise['resultados']}), 1)

    def test_entrada_maxima_considera_futuro_e_converte_taxa_ou_fator(self):
        p = proposta(entrada='0', quantidade='2', vista='1000', valor_parcela='550',
                     primeira='2027-03-10', total_loja='')
        for tipo, numero in [('fator', '1,1'), ('taxa', '1')]:
            with self.subTest(tipo=tipo):
                compra = ler_compra(pedido([p], data='2027-02-03', referencia_pix='1000', reserva='100',
                                         estimar='1', tipo_estimativa=tipo, taxa_fator=numero,
                                         cobertura_confirmada='1'), HOJE, D('100'))
                eventos = [Evento(date(2027, 2, 28), D('1000'), 'receita', 'Teste')]
                r = analisar_fixture(compra, D('450'), eventos)
                self.assertEqual(r['estimada']['entrada'], D('350'))
                self.assertGreaterEqual(r['estimada']['margem'], D('0'))
        compra = ler_compra(pedido([p], referencia_pix='1000', reserva='100', estimar='1',
                                 tipo_estimativa='fator', taxa_fator='1,1', cobertura_confirmada='1'), HOJE, D('100'))
        sem_entrada_viavel = analisar_fixture(compra, D('1150'), [])
        self.assertEqual(sem_entrada_viavel['estimada']['entrada'], D('1000'))
        self.assertIsNone(sem_entrada_viavel['entrada_real'])  # A única oferta cadastrada custa 1100.

    def test_meses_curtos_datas_alternativas_e_classificacao(self):
        p = proposta(entrada='0', quantidade='3', primeira='2028-01-31', valor_parcela='100')
        p['total_loja'] = ''
        compra = ler_compra(pedido([p], data='2027-12-31', comparar_datas='1',
                                 data_alternativa='2027-01-31', referencia_pix='300', reserva='500'), HOJE, D('500'))
        self.assertEqual([p.data.isoformat() for p in compra.propostas[0].parcelas],
                         ['2028-01-31', '2028-02-29', '2028-03-31'])
        r = analisar_fixture(compra, D('1000'), [])
        self.assertEqual(r['resultados'][0]['classificacao']['estado'], 'cinza')
        self.assertEqual(len(r['datas']), 6)
        segura = analisar_fixture(ler_compra(pedido([p], data='2027-12-31', comparar_datas='1',
                                                  cobertura_confirmada='1', reserva='500'), HOJE, D('500')),
                                  D('1000'), [])
        self.assertEqual(segura['primeira_data'], HOJE)
        vermelho = analisar_fixture(compra, D('200'), [])
        self.assertEqual(vermelho['resultados'][0]['classificacao']['estado'], 'vermelho')

    def test_imprevistos_substituem_receita_e_nao_duplicam_compromissos(self):
        p = proposta(modo='vista', pagamento='pix', vista='100', total_loja='', tipo_total='compra')
        e = Evento(date(2027, 2, 5), D('500'), 'receita', 'Real', descricao='Salário')
        for tipo, saldo in [('atraso', D('900')), ('renda', D('1300')), ('aumento', D('1300'))]:
            compra = ler_compra(pedido([p], referencia_pix='100', reserva='0', tipo_imprevisto=tipo,
                                     data_imprevisto='2027-02-05', dias_atraso='30', receita_atrasada='Salário',
                                     valor_imprevisto='100' if tipo != 'atraso' else '', meses_imprevisto='1'), HOJE, D('0'))
            r = analisar_fixture(compra, D('1000'), [e])['imprevisto']['projecao']
            self.assertEqual(r['meses'][2]['final'], saldo)
            if tipo == 'atraso':
                salario = [l['evento'] for l in r['composicao']['eventos'] if l['evento'].tipo == 'receita']
                self.assertEqual([(ev.dia, ev.valor) for ev in salario], [(date(2027, 3, 7), D('500'))])

    def test_primeira_data_viavel_e_margem_adicional(self):
        p = proposta(modo='vista', pagamento='pix', vista='700', tipo_total='compra', total_loja='')
        compra = ler_compra(pedido([p], data=HOJE.isoformat(), reserva='500', margem='150',
                                 referencia_pix='700', comparar_datas='1',
                                 cobertura_confirmada='1'), HOJE, D('500'))
        eventos = [Evento(HOJE + timedelta(days=10), D('200'), 'receita', 'Teste')]
        r = analisar_fixture(compra, D('1100'), eventos)
        self.assertEqual(r['primeira_data'], HOJE + timedelta(days=15))
        self.assertEqual(r['datas'][1]['classificacao']['estado'], 'amarelo')
        self.assertTrue(r['datas'][1]['preserva'])
        sem_fonte = analisar_fixture(compra, D('0'), eventos, fontes=False)
        self.assertEqual(sem_fonte['resultados'][0]['classificacao']['estado'], 'cinza')

    def test_rejeita_valores_invalidos_e_horizonte_excedido(self):
        casos = [
            proposta(vista='-1'), proposta(valor_parcela='587.841'), proposta(total_loja='nan'),
            proposta(primeira='2031-12-17', quantidade='2'), proposta(pagamento=[]),
            proposta(primeira='2027-01-01'), proposta(personalizado=True, parcelas=[]),
        ]
        for p in casos:
            with self.subTest(p=p), self.assertRaisesRegex(ValueError, 'Proposta 1'):
                ler_compra(pedido([p]), HOJE, D('5000'))
        with self.assertRaises(ValueError):
            ler_compra(pedido([proposta()], margem='-0,01'), HOJE, D('5000'))


class CursorCompras(CursorTeste):
    def execute(self, sql, params=()):
        if 'OUTPUT INSERTED.SimulacaoCompraId' in sql:
            sql = sql.replace('OUTPUT INSERTED.SimulacaoCompraId', '') + ' RETURNING SimulacaoCompraId'
        return super().execute(sql, params)

    def _row(self, row):
        if row and any(c[0] == 'AnalisadaEm' for c in self.cursor.description):
            row = [datetime.fromisoformat(v) if v and c[0] == 'AnalisadaEm' else v
                   for c, v in zip(self.cursor.description, row)]
        return super()._row(row)


class ComprasRotasTest(planejamento.FinanceiroMemoria, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.app.register_blueprint(compras.compras_bp)
        CSRFProtect(self.app)
        self.app.jinja_env.globals['csrf_token'] = generate_csrf
        login = LoginManager(self.app)

        @login.user_loader
        def usuario(id):
            user = UserMixin()
            user.id = id
            return user

        self.conn.executescript("""
            INSERT INTO FIN_PreferenciasPlanejamento VALUES (1, 700.25);
            CREATE TABLE FIN_SimulacoesCompra (
                SimulacaoCompraId INTEGER PRIMARY KEY AUTOINCREMENT, UsuarioId INT, Nome TEXT, Dados TEXT,
                Arquivada INT DEFAULT 0, Revisao INT DEFAULT 1, AtualizadaEm TEXT DEFAULT CURRENT_TIMESTAMP,
                AnalisadaEm TEXT
            );
        """)
        self.enterContext(patch.multiple(compras, get_db_cursor=self.db_compras, hoje_financeiro=lambda: HOJE,
                                         usuario_tem_modulo=lambda *_: True))
        self.logar('1')

    @contextmanager
    def db_compras(self):
        with self.conn:
            yield CursorCompras(self.conn)

    def logar(self, usuario):
        with self.client.session_transaction() as sessao:
            sessao['_user_id'] = usuario
            sessao['_fresh'] = True

    def enviar(self, acao, caminho='', csrf=True, **dados):
        url = '/app/financeiro/compras' + caminho
        if csrf:
            pagina = self.client.get('/app/financeiro/compras')
            self.assertEqual(pagina.status_code, 200)
            dados['csrf_token'] = re.search(r'name="csrf_token" value="([^"]+)"', pagina.get_data(as_text=True))[1]
        return self.client.post(url, data=dict(acao=acao, **dados))

    def test_isolamento_csrf_salvar_recalcular_duplicar_arquivar_e_excluir(self):
        self.assertEqual(self.enviar('salvar', csrf=False).status_code, 400)
        r = self.client.get('/app/financeiro/compras')
        self.assertIn(b'value="700.25"', r.data)
        p = proposta(fornecedor='<script>loja</script>', vista='100', modo='vista', pagamento='pix',
                     tipo_total='compra', total_loja='')
        dados = pedido([p], data=HOJE.isoformat(), referencia_pix='100', reserva='', cobertura_confirmada='1')
        dados['propostas_json'] = json.dumps(dados.pop('propostas'))
        snapshot = self.conn.total_changes
        r = self.enviar('simular', **dados)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.conn.total_changes, snapshot)
        self.assertIn('Comparação de propostas'.encode(), r.data)
        self.assertIn(b'&lt;script&gt;loja&lt;/script&gt;', r.data)
        self.assertNotIn(b'<script>loja</script>', r.data)
        self.assertIn(b'Ver composi', r.data)

        r = self.enviar('salvar', **dados)
        self.assertEqual(r.status_code, 303)
        self.assertIn('Comparação de propostas', self.client.get(r.location).get_data(as_text=True))
        self.assertEqual(self.conn.total_changes, snapshot + 1)
        original = self.conn.execute('SELECT Dados FROM FIN_SimulacoesCompra WHERE UsuarioId=1').fetchone()[0]
        self.assertEqual(json.loads(original)['reserva'], '700.25')
        self.conn.execute('UPDATE FIN_Carteiras SET SaldoAtual = 200 WHERE CarteiraId = 1')
        self.conn.commit()
        r = self.enviar('recalcular', '/1', revisao='1')
        self.assertEqual(r.status_code, 200)
        self.assertIn(b'600,00', r.data)
        self.assertEqual(self.conn.execute('SELECT Dados FROM FIN_SimulacoesCompra WHERE UsuarioId=1').fetchone()[0], original)
        self.assertEqual(self.conn.execute('SELECT ValorReal FROM FIN_Lancamentos ORDER BY LancamentoId').fetchall(), [(0,), (0,)])
        self.assertEqual(self.conn.execute('SELECT ValorReal FROM FIN_Rendas').fetchall(), [(0,)])
        self.assertEqual(self.conn.execute('SELECT SaldoAtual FROM FIN_Caixa WHERE UsuarioId=1').fetchone(), (1500,))

        self.logar('2')
        self.assertEqual(self.client.get('/app/financeiro/compras/1').status_code, 404)
        self.assertEqual(self.enviar('excluir', '/1/gerenciar', revisar='1', confirmar='1').status_code, 404)
        self.logar('1')
        dados['nome'] = 'Eletrônico editado'
        self.assertEqual(self.enviar('salvar', '/1', revisao='1', **dados).status_code, 303)
        self.assertEqual(self.conn.execute('SELECT Nome, Revisao FROM FIN_SimulacoesCompra').fetchone(),
                         ('Eletrônico editado', 2))
        self.assertEqual(self.enviar('duplicar', '/1/gerenciar', revisao='1').status_code, 302)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM FIN_SimulacoesCompra').fetchone()[0], 1)
        self.assertEqual(self.enviar('duplicar', '/1/gerenciar', revisao='2').status_code, 302)
        self.assertEqual(self.enviar('arquivar', '/1/gerenciar', revisao='2').status_code, 302)
        self.assertEqual(self.enviar('restaurar', '/1/gerenciar', revisao='3').status_code, 302)
        self.assertEqual(self.enviar('excluir', '/1/gerenciar', revisao='4').status_code, 400)
        self.assertEqual(self.enviar('excluir', '/1/gerenciar', revisao='4', confirmar='1').status_code, 302)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM FIN_SimulacoesCompra').fetchone()[0], 1)

    def test_visao_familiar_usa_caixa_individual_e_exclui_renda_antiga(self):
        self.conn.executescript("""
            INSERT INTO FIN_Rendas (RendaId, UsuarioId, ValorPrevisto, ValorReal, DataRecebimento,
                                    MesReferencia, AnoReferencia, Descricao)
            VALUES (3, 1, 900, 0, '2026-11-10', 11, 2026, 'Receita antiga pendente');
            INSERT INTO FIN_Lancamentos (LancamentoId, UsuarioId, ValorEstimado, ValorReal, Pago,
                                         MesReferencia, AnoReferencia, DataVencimento)
            VALUES (3, 1, 10, 0, 0, 11, 2026, '2026-11-10');
        """)
        p = proposta(modo='vista', pagamento='pix', vista='100', tipo_total='compra', total_loja='')
        dados = pedido([p], data='2027-01-01', referencia_pix='100', reserva='0', cobertura_confirmada='1')
        dados['propostas_json'] = json.dumps(dados.pop('propostas'))
        antes = self.conn.total_changes
        with patch.object(compras, 'usuarios_visiveis_financeiro', return_value=[1, 2]) as escopo:
            individual = self.enviar('simular', **dados).get_data(as_text=True)
            familia = self.enviar('simular', **dict(dados, visao='familia')).get_data(as_text=True)
        escopo.assert_called_once()
        self.assertIn('1590,00', individual)
        self.assertIn('1490,00', individual)
        self.assertIn('1510,00', familia)
        self.assertIn('1410,00', familia)
        self.assertIn('1500,00', familia)
        self.assertIn('Receita antiga pendente', familia)  # Apenas na lista de exclusões.
        self.assertEqual(self.conn.total_changes, antes)

    def test_armazenamento_usa_adapter_pymssql(self):
        class CursorFormatoPymssql:
            def __init__(self, conexao):
                self.cursor = CursorCompras(conexao)
                self.parametros = None

            @property
            def description(self):
                return self.cursor.cursor.description

            def execute(self, sql, params):
                self.parametros = (sql, params)
                self.cursor.execute(sql.replace('%s', '?'), params)

            def fetchone(self):
                return self.cursor.cursor.fetchone()

        from services.financeiro.simulacoes_compra import carregar_simulacao, criar_simulacao

        cursor_driver = CursorFormatoPymssql(self.conn)
        cursor = PymssqlCursorAdapter(cursor_driver)
        id = criar_simulacao(cursor, 1, dict(nome='Simulação d’Água', propostas=[]))
        self.assertEqual(carregar_simulacao(cursor, 1, id).Nome, 'Simulação d’Água')
        self.assertIn('UsuarioId = %s', cursor_driver.parametros[0])
        self.assertEqual(cursor_driver.parametros[1], (id, 1))
