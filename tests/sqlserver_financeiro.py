"""Smoke test em banco descartável, fixo no SQL Server LocalDB do Windows.

Execute da raiz com python -m tests.sqlserver_financeiro.
"""
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4
from types import SimpleNamespace
from unittest.mock import patch

import pyodbc
from flask import Flask
from flask_login import LoginManager, UserMixin
from jinja2 import ChoiceLoader, DictLoader, FileSystemLoader

os.environ['FLASK_SECRET_KEY'] = 'local-sql-fixture'
os.environ['DB_SERVER'] = '(localdb)\\MSSQLLocalDB'
os.environ['DB_BACKEND'] = 'pyodbc'
import database
from routes import cartoes, financas, financeiro_integracoes
from services.financeiro.cartoes_dados import contexto_cartoes, fatura_do_mes
from services.financeiro.cartoes_operacoes import cadastrar_compra, cancelar_compra, registrar_credito
from services.financeiro.cartoes_simulacao import CartoesSimulacao
from services.financeiro.compras import ler_compra, eventos_compra
from services.financeiro.fluxo_caixa import resumo_competencia
from services.financeiro.projecoes import comparar_cenarios, composicao_mensal
from services.financeiro.reservas import obter_reserva, salvar_reserva

from services.financeiro.simulacoes_compra import (
    arquivar_simulacao, carregar_simulacao, criar_simulacao, excluir_simulacao, listar_simulacoes,
    registrar_analise, salvar_simulacao,
)

PREFIX = r'DRIVER={ODBC Driver 17 for SQL Server};SERVER=(localdb)\MSSQLLocalDB;Trusted_Connection=yes;'
nome = 'FinanceiroF1F2_' + uuid4().hex
hoje = date(2026, 12, 17)
fim = date(2027, 2, 28)


def conectar(**kwargs):
    return pyodbc.connect(PREFIX + 'DATABASE=' + nome, timeout=10, **kwargs)


fixture = """
CREATE TABLE dbo.Usuarios (UsuarioId INT PRIMARY KEY);
INSERT INTO dbo.Usuarios VALUES (1), (2);
CREATE TABLE dbo.FIN_Caixa (
    UsuarioId INT, MesReferencia INT, AnoReferencia INT, SaldoAtual DECIMAL(18,2), DataAtualizacao DATETIME2,
    PRIMARY KEY(UsuarioId, MesReferencia, AnoReferencia)
);
INSERT INTO dbo.FIN_Caixa VALUES (1, 12, 2026, 1500, NULL);
CREATE TABLE dbo.FIN_Carteiras (
    UsuarioId INT, CarteiraId INT PRIMARY KEY, SaldoAtual DECIMAL(18,2), Ativa BIT, DataAtualizacao DATETIME2,
    Nome NVARCHAR(100) NULL
);
INSERT INTO dbo.FIN_Carteiras VALUES (1, 1, 1000, 1, NULL, 'Teste A'), (1, 2, 500, 1, NULL, 'Teste B'),
                                 (2, 3, 900, 1, NULL, 'Teste C');
CREATE TABLE dbo.FIN_Categorias (
    UsuarioId INT, CategoriaId INT IDENTITY PRIMARY KEY, Nome NVARCHAR(100), CorHex NVARCHAR(10)
);
CREATE TABLE dbo.FIN_Lancamentos (
    UsuarioId INT, LancamentoId INT IDENTITY PRIMARY KEY, ValorEstimado DECIMAL(18,2),
    ValorReal DECIMAL(18,2) DEFAULT 0, CategoriaId INT, Descricao NVARCHAR(150),
    Pago BIT, DataVencimento DATE, MesReferencia INT, AnoReferencia INT, CarteiraId INT
);
INSERT INTO dbo.FIN_Lancamentos (UsuarioId, ValorEstimado, Pago, DataVencimento, MesReferencia, AnoReferencia)
VALUES (1, 125.65, 0, '2027-01-01', 1, 2027);
CREATE TABLE dbo.FIN_Rendas (
    UsuarioId INT, RendaId INT IDENTITY PRIMARY KEY, ValorPrevisto DECIMAL(18,2), ValorReal DECIMAL(18,2),
    DataRecebimento DATE, MesReferencia INT, AnoReferencia INT, CarteiraId INT, RendaRecorrenteId INT,
    Descricao NVARCHAR(140)
);
INSERT INTO dbo.FIN_Rendas VALUES (1, 500.50, 0, '2027-01-05', 1, 2027, NULL, NULL, 'Receita de teste');
CREATE TABLE dbo.FIN_RendasRecorrentes (
    UsuarioId INT, RendaRecorrenteId INT PRIMARY KEY, Ativa BIT, ValorPrevisto DECIMAL(18,2),
    DataInicio DATE, DataFim DATE, DiaRecebimento INT, IntervaloMeses INT, Descricao NVARCHAR(140)
);
CREATE TABLE dbo.APP_Workspaces (WorkspaceId INT, Ativo BIT);
CREATE TABLE dbo.APP_WorkspaceUsuarios (WorkspaceId INT, UsuarioId INT, Ativo BIT);
CREATE TABLE dbo.FIN_RendaRecorrenteOcorrencias (
    OcorrenciaId INT IDENTITY PRIMARY KEY, UsuarioId INT, RendaRecorrenteId INT,
    RendaId INT NOT NULL REFERENCES dbo.FIN_Rendas(RendaId), MesReferencia INT, AnoReferencia INT
);
"""

scripts = [
    'sql/20260509_create_fin_assinaturas.sql',
    'sql/20260510_create_fin_assinatura_lancamentos.sql',
    'sql/20260522_create_fin_lancamentos_recorrentes.sql',
    'sql/updates/20260602_fin_lancamentos_parcelas.sql',
    'sql/updates/20261217_fin_datas_efetivas.sql',
    'sql/updates/20261217_fin_planejamento.sql',
    'sql/updates/20261217_fin_simulador_compras.sql',
    'sql/updates/20261218_fin_cartoes_credito.sql',
]

app = Flask(__name__)
app.config.update(TESTING=True, SECRET_KEY='local-sql-fixture')
app.jinja_loader = ChoiceLoader([
    DictLoader({'base.html': '{% block content %}{% endblock %}'}),
    FileSystemLoader('templates'),
])
app.jinja_env.globals['csrf_token'] = lambda: 'local-sql-fixture'
app.jinja_env.filters['formato_real'] = lambda valor: f'{valor:.2f}'
app.register_blueprint(financas.financas_bp)
app.register_blueprint(cartoes.cartoes_bp)
login = LoginManager(app)


class Titular(UserMixin):
    def __init__(self, id):
        self.id = id


@login.user_loader
def carregar_titular(id):
    return Titular(id)


usuario = SimpleNamespace(is_authenticated=True, get_id=lambda: '1')


def baixar(_):
    with app.test_client() as client:
        return client.post('/app/financeiro/baixar-gasto/1', json={'carteira_id': 1}).status_code


def verificar_cartoes():
    mes = hoje.replace(day=1)
    carteira = 1
    with database.get_db_cursor() as cursor:
        cursor.execute("INSERT INTO FIN_Categorias (UsuarioId, Nome) OUTPUT INSERTED.CategoriaId VALUES (1, 'Faturas de teste')")
        categoria = cursor.fetchone()[0]
        cursor.execute("""
            INSERT INTO FIN_LancamentosRecorrentes
                (UsuarioId,CategoriaId,Descricao,ValorEstimado,DiaVencimento,DataInicio,Ativa)
            OUTPUT INSERTED.LancamentoRecorrenteId VALUES (1, ?, 'Regra legada', 4000, 27, '2026-11-01', 1)
        """, (categoria,))
        regra = cursor.fetchone()[0]
        cursor.execute("""
            INSERT INTO FIN_Lancamentos
                (UsuarioId,CategoriaId,Descricao,ValorEstimado,ValorReal,DataVencimento,MesReferencia,AnoReferencia,Pago,DataPagamento,LancamentoRecorrenteId)
            OUTPUT INSERTED.LancamentoId
            VALUES (1, ?,'Fatura atual legada',4000,0,'2026-12-27',12,2026,0,NULL,?)
        """, (categoria, regra))
        lancamento = cursor.fetchone()[0]
        cursor.execute("""
            INSERT INTO FIN_Lancamentos
                (UsuarioId,CategoriaId,Descricao,ValorEstimado,ValorReal,DataVencimento,MesReferencia,AnoReferencia,Pago,DataPagamento,LancamentoRecorrenteId)
            VALUES (1, ?,'Fatura histórica',3800,3750,'2026-11-28',11,2026,1,'2026-11-24',?)
        """, (categoria, regra))
        cursor.execute("UPDATE FIN_Carteiras SET SaldoAtual=10000 WHERE CarteiraId=? AND UsuarioId=1", (carteira,))

    def cliente(client, titular=1):
        with client.session_transaction() as sess:
            sess['_user_id'] = str(titular)

    cadastro = dict(nome='Cartão sintético', instituicao='Banco de teste', cor='#155e75', limite='12000',
                    fechamento='20', vencimento='26', estimativa='0', categoria=categoria, carteira=carteira,
                    recorrencia=regra, ativo='1')
    caminho = '/app/financeiro/cartoes'
    with database.get_db_cursor() as cursor:
        corte_antes_do_vencimento = date(2027, 1, 26)
        projecao_antes, _ = comparar_cenarios(cursor, [1], hoje, corte_antes_do_vencimento, 0)
    with app.test_client() as client:
        cliente(client)
        previa = client.post(caminho + '/novo', data=cadastro)
        assert previa.status_code == 200 and 'Regra legada' in previa.get_data(as_text=True)
        assert 'Fatura histórica' in previa.get_data(as_text=True)
        with database.get_db_cursor() as cursor:
            assert not contexto_cartoes(cursor, [1])
        criado = client.post(caminho + '/novo', data=dict(cadastro, confirmar='1'))
        assert criado.status_code == 302
        id = int(criado.headers['Location'].rsplit('/', 1)[-1])
        assert client.get(caminho).status_code == 200
        assert client.get(criado.headers['Location']).status_code == 200
        assert client.get(criado.headers['Location'] + '/editar').status_code == 200
        comparacao = client.post(caminho + '/melhor', data={'data_compra': '2026-12-20', 'valor': '587.84', 'quantidade': 1})
        assert comparacao.status_code == 200 and 'Maior prazo' in comparacao.get_data(as_text=True)
        repetido = client.post(caminho + '/novo', data=dict(cadastro, confirmar='1'))
        assert repetido.status_code == 200
        with database.get_db_cursor() as cursor:
            assert list(contexto_cartoes(cursor, [1])) == [id]
            projecao_depois, _ = comparar_cenarios(cursor, [1], hoje, corte_antes_do_vencimento, 0)
            assert projecao_antes['dias'] == projecao_depois['dias']
            cursor.execute('SELECT COUNT(*) FROM FIN_LancamentosRecorrentes WHERE UsuarioId=1')
            assert cursor.fetchone()[0] == 1

    with database.get_db_cursor() as cursor:
        def contexto():
            return contexto_cartoes(cursor, [1])[id]

        def auditar(esperado):
            fatura = fatura_do_mes(contexto(), mes, hoje)
            assert fatura['lancamento'].LancamentoId == lancamento
            assert fatura['restante'] == Decimal(esperado)
            mensal = composicao_mensal(cursor, [1], mes, 10000)
            projecao, _ = comparar_cenarios(cursor, [1, 2], hoje, fim, 0)
            for dados in (mensal, projecao['composicao']):
                eventos = [l['evento'] for l in dados['eventos'] if l['evento'].competencia == mes
                           and l['evento'].registro_id == lancamento and l['evento'].tipo == 'despesa']
                assert [e.valor for e in eventos] == ([-Decimal(esperado)] if Decimal(esperado) else [])
            return fatura

        def compra(total, incluida, qtd=1):
            return cadastrar_compra(cursor, contexto(), hoje, dict(
                total=Decimal(total), quantidade=qtd, padrao=None, primeira=mes, atual=1,
                estabelecimento='Loja fictícia', descricao='Compra sintética', categoria=categoria,
                data=hoje, incluida=incluida, obs='',
            ))

        assert not contexto_cartoes(cursor, [2])
        auditar('4000')
        compra('2300', True)
        auditar('4000')
        simulador = CartoesSimulacao({id: contexto()}, hoje)
        for dentro, impacto in (('', '-587.84'), ('1', '0')):
            dados = dict(nome='Compra de teste', data=hoje.isoformat(), reserva='0', referencia_pix='587.84',
                         propostas=[dict(fornecedor='Loja de teste', modo='vista', pagamento='credito',
                                         vista='587.84', cartao_id=str(id), incluida_estimativa=dentro)])
            compra_teste = ler_compra(simulador.preparar(dados), hoje, Decimal('0'))
            proposta = compra_teste.propostas[0]
            eventos = simulador.impacto(proposta, eventos_compra(compra_teste, proposta))
            assert [(e.dia, e.valor) for e in eventos] == [(date(2026, 12, 27), Decimal(impacto))]
        estranho = compra('100.01', False, 2)
        auditar('4050.01')
        cancelar_compra(cursor, contexto(), hoje, estranho)
        auditar('4000')
        adicional = compra('587.84', False)
        auditar('4587.84')
        registrar_credito(cursor, contexto(), hoje, mes, Decimal('20.00'), 'Estorno sintético', adicional)
        auditar('4567.84')
        cursor.execute('UPDATE FIN_CartoesFaturas SET TotalOficial=4350, Fechada=1 WHERE CartaoId=? AND Competencia=?',
                       (id, mes))
        assert auditar('4350')['original'] == Decimal('4000')

    def enviar(titular, acao, **kwargs):
        with app.test_client() as client:
            cliente(client, titular)
            return client.post(f'/app/financeiro/cartoes/{id}/fatura', data=dict(
                acao=acao, mes='2026-12', data_pagamento=hoje.isoformat(), **kwargs,
            )).status_code

    assert enviar(2, 'pagar') == 404
    assert enviar(1, 'parcial', valor='1000') == 302
    with database.get_db_cursor() as cursor:
        assert auditar('3350')['pago'] == Decimal('1000')
        cursor.execute('SELECT SaldoAtual FROM FIN_Carteiras WHERE CarteiraId=?', (carteira,))
        assert cursor.fetchone()[0] == 9000

    def quitar(i):
        if i % 2:
            return enviar(1, 'pagar')
        with app.test_client() as client:
            return client.post(f'/app/financeiro/baixar-gasto/{lancamento}', json={'carteira_id': carteira}).status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        assert list(pool.map(quitar, range(12))) == [200, 302]*6
    with database.get_db_cursor() as cursor:
        assert auditar('0')['pagamento'] == hoje
        cursor.execute('SELECT SaldoAtual FROM FIN_Carteiras WHERE CarteiraId=?', (carteira,))
        assert cursor.fetchone()[0] == 5650
        cursor.execute('SELECT COUNT(*) FROM FIN_Lancamentos WHERE LancamentoRecorrenteId=?', (regra,))
        assert cursor.fetchone()[0] == 2
        cursor.execute("SELECT ValorEstimado, ValorReal, DataPagamento FROM FIN_Lancamentos WHERE Descricao='Fatura histórica'")
        assert tuple(cursor.fetchone()) == (Decimal('3800'), Decimal('3750'), date(2026, 11, 24))
    assert enviar(1, 'estornar') == 302
    with database.get_db_cursor() as cursor:
        auditar('4350')
        cursor.execute('SELECT SaldoAtual FROM FIN_Carteiras WHERE CarteiraId=?', (carteira,))
        assert cursor.fetchone()[0] == 10000
        # Mesmo valor e descrição só são consolidados quando a recorrência também coincide.
        for vinculo in (regra, None):
            cursor.execute("""
                INSERT INTO FIN_Lancamentos
                    (UsuarioId, CategoriaId, Descricao, ValorEstimado, ValorReal, DataVencimento,
                     MesReferencia, AnoReferencia, Pago, LancamentoRecorrenteId)
                VALUES (1, ?, 'Fatura atual legada', 4000, 0, '2026-12-27', 12, 2026, 0, ?)
            """, (categoria, vinculo))
        mensal = composicao_mensal(cursor, [1], mes, 10000)
        assert len(mensal['duplicados']) == 1
        eventos = [l['evento'] for l in mensal['eventos'] if l['evento'].descricao in (
            'Fatura atual legada', 'Fatura · Cartão sintético',
        )]
        assert sorted(e.valor for e in eventos) == [Decimal('-4350'), Decimal('-4000')]


class CursorTransporteLocal:
    """Simula o cursor do pymssql usando o SQL Server descartável como transporte."""

    def __init__(self, cursor):
        self.cursor = cursor

    def execute(self, consulta, parametros):
        self.cursor.execute(consulta.replace('%s', '?'), parametros)

    def __getattr__(self, nome):
        return getattr(self.cursor, nome)


class ConexaoTransporteLocal:
    def __init__(self):
        self.conexao = conectar()

    def cursor(self):
        return CursorTransporteLocal(self.conexao.cursor())

    def __getattr__(self, nome):
        return getattr(self.conexao, nome)


def executar(adaptador_pymssql=False):
    with pyodbc.connect(PREFIX + 'DATABASE=master', timeout=10, autocommit=True) as cadastro:
        cadastro.execute(f'CREATE DATABASE [{nome}]')
        try:
            conn = conectar(autocommit=True)
            try:
                conn.execute(fixture)
                for arquivo in scripts + scripts[-4:]:
                    codigo = Path(arquivo).read_text(encoding='utf-8-sig')
                    if arquivo == scripts[-1] and not conn.execute("SELECT OBJECT_ID('dbo.FIN_Cartoes')").fetchone()[0]:
                        falha = codigo.replace('COMMIT TRANSACTION;', "THROW 51001, 'Falha de teste no fim da migration', 1;")
                        try:
                            conn.execute(falha)
                        except pyodbc.Error as erro:
                            assert '51001' in str(erro), erro
                        else:
                            raise AssertionError('A falha de teste deve reverter as tabelas da F4.')
                        estado = conn.execute("""
                            SELECT (SELECT COUNT(*) FROM sys.tables WHERE name LIKE 'FIN[_]Cartoes%'), @@TRANCOUNT
                        """).fetchone()
                        assert tuple(estado) == (0, 0), estado
                    # SQLCMD batches supplied by older migrations.
                    for lote in re.split(r'^\s*GO\s*$', codigo, flags=re.M | re.I):
                        if lote.strip():
                            conn.execute(lote)
            finally:
                conn.close()

            with ExitStack() as testes:
                if adaptador_pymssql:
                    testes.enter_context(patch.object(database.Config, 'DB_BACKEND', 'pymssql'))
                    testes.enter_context(patch.object(database.pymssql, 'connect', side_effect=lambda **_: ConexaoTransporteLocal()))
                else:
                    testes.enter_context(patch.object(database, 'get_db_connection', side_effect=conectar))
                testes.enter_context(patch.multiple(
                    financas, current_user=usuario, hoje_financeiro=lambda: hoje, periodo_atual=lambda: (12, 2026),
                ))
                with ThreadPoolExecutor(max_workers=6) as pool:
                    assert list(pool.map(baixar, range(12))) == [200]*12
                with app.test_client() as client:
                    assert client.post('/app/financeiro/receber-renda/1', data={'carteira_id': 2}).status_code == 302
                with database.get_db_cursor() as cursor:
                    cursor.execute('SELECT SaldoAtual FROM dbo.FIN_Carteiras WHERE CarteiraId IN (1,2) ORDER BY CarteiraId')
                    assert [r[0] for r in cursor.fetchall()] == [Decimal('874.35'), Decimal('1000.50')]
                    cursor.execute('SELECT DataPagamento, MesReferencia, ValorEstimado FROM dbo.FIN_Lancamentos')
                    assert tuple(cursor.fetchone()) == (hoje, 1, Decimal('125.65'))
                    cursor.execute('SELECT DataRecebimentoEfetivo FROM dbo.FIN_Rendas')
                    assert cursor.fetchone()[0] == hoje
                    cursor.execute("""
                        INSERT INTO dbo.FIN_Assinaturas (UsuarioId, Nome, Valor, Ciclo, DataRenovacao, Ativa)
                        VALUES (1, 'Teste', 10, 'mensal', '2026-12-20', 1)
                    """)
                    financeiro_integracoes.sincronizar_assinaturas_periodo(cursor, 1, 12, 2026)
                    financeiro_integracoes.sincronizar_assinaturas_periodo(cursor, 1, 12, 2026)
                    cursor.execute('SELECT COUNT(*) FROM dbo.FIN_AssinaturaLancamentos')
                    assert cursor.fetchone()[0] == 1
                    salvar_reserva(cursor, 1, Decimal('500'))
                    salvar_reserva(cursor, 1, Decimal('600'))
                    projecao, _ = comparar_cenarios(cursor, [1], hoje, fim, obter_reserva(cursor, 1))
                    assert projecao['inicial'] == Decimal('1874.85')
                    assert projecao['final'] == Decimal('1844.85')
                    assert projecao['reserva'] == Decimal('600')
                    janeiro = resumo_competencia(cursor, [1], 1, 2027)
                    assert janeiro.PagasMes == Decimal('125.65')
                    assert janeiro.RendasRecebidas == Decimal('500.50')
                    assert janeiro.ContasPendentes == janeiro.RendasAReceber == 0
                    cursor.execute("""
                        INSERT INTO dbo.FIN_RendasRecorrentes (UsuarioId, RendaRecorrenteId, Ativa) VALUES (1, 10, 1);
                        INSERT INTO dbo.FIN_RendaRecorrenteOcorrencias
                            (UsuarioId, RendaRecorrenteId, RendaId, MesReferencia, AnoReferencia)
                        VALUES (1, 10, 1, 1, 2027);
                    """)
                    cursor.execute("""
                        INSERT INTO dbo.FIN_Rendas
                            (UsuarioId, ValorPrevisto, ValorReal, DataRecebimento, MesReferencia, AnoReferencia, Descricao)
                        VALUES (1, 17432.19, 0, '2026-11-04', 11, 2026, 'Receita histórica de teste');
                    """)
                    script = Path('sql/diagnosticos/diagnostico_saldo_previsto.sql').read_text(encoding='utf-8-sig')
                    cursor.execute(script.replace('@UsuarioId INT = NULL', '@UsuarioId INT = 1', 1))
                    auditoria = cursor.fetchone()
                    assert auditoria.SaldoPrevistoMensal == Decimal('1864.85')
                    assert auditoria.ProjecaoAteFimDoMes == Decimal('1864.85')
                    assert auditoria.ModeloAnteriorMenosMensal == Decimal('17432.19')
                    eventos = json.loads(auditoria.PendenciasEEventosVirtuais)
                    assert any(e['EntraProjecao'] == 0 and e['EntraModeloAnterior'] == 1 for e in eventos)
                with app.test_client() as client:
                    assert client.post('/app/financeiro/deletar-renda/1').status_code == 200
                with database.get_db_cursor() as cursor:
                    cursor.execute('SELECT Ignorado, RendaId FROM dbo.FIN_RendaRecorrenteOcorrencias')
                    assert tuple(cursor.fetchone()) == (True, None)
                    cursor.execute('SELECT SaldoAtual FROM dbo.FIN_Carteiras WHERE CarteiraId = 2')
                    assert cursor.fetchone()[0] == Decimal('500')
                with database.get_db_cursor() as cursor:
                    condicoes = dict(nome='Produto de teste', propostas=[dict(total_loja='510,09',
                                                                              parcelas=[{'valor': '510,08'}])])
                    compra_id = criar_simulacao(cursor, 1, condicoes)
                    assert carregar_simulacao(cursor, 2, compra_id) is None
                    original = carregar_simulacao(cursor, 1, compra_id)
                    assert json.loads(original.Dados) == condicoes
                    registrar_analise(cursor, 1, compra_id, original.Revisao)
                    assert json.loads(carregar_simulacao(cursor, 1, compra_id).Dados) == condicoes
                    condicoes['nome'] = 'Nova descrição'
                    salvar_simulacao(cursor, 1, compra_id, original.Revisao, condicoes)
                    assert carregar_simulacao(cursor, 1, compra_id).Nome == condicoes['nome']
                    arquivar_simulacao(cursor, 1, compra_id, original.Revisao + 1, True)
                    assert listar_simulacoes(cursor, 1)[0].Arquivada
                    excluir_simulacao(cursor, 1, compra_id, original.Revisao + 2)
                    assert not listar_simulacoes(cursor, 1)
                with patch.multiple(cartoes, usuario_tem_modulo=lambda _: True, hoje_financeiro=lambda: hoje):
                    verificar_cartoes()
            modo = 'adaptador pymssql com transporte simulado' if adaptador_pymssql else 'pyodbc nativo'
            print(f'SQL Server LocalDB ({modo}): migrations reaplicadas; F1 a F4 aprovadas.')
        finally:
            cadastro.execute(f'ALTER DATABASE [{nome}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE')
            cadastro.execute(f'DROP DATABASE [{nome}]')


if __name__ == '__main__':
    executar(adaptador_pymssql='--adaptador-pymssql' in sys.argv[1:])
