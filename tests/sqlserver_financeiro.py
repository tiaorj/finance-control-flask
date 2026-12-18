"""Smoke test em banco descartável, fixo no SQL Server LocalDB do Windows.

Execute da raiz com python -m tests.sqlserver_financeiro.
"""
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4
from types import SimpleNamespace
from unittest.mock import patch

import pyodbc
from flask import Flask

os.environ['FLASK_SECRET_KEY'] = 'local-sql-fixture'
os.environ['DB_SERVER'] = '(localdb)\\MSSQLLocalDB'
os.environ['DB_BACKEND'] = 'pyodbc'
import database
from routes import financas, financeiro_integracoes
from services.financeiro.fluxo_caixa import resumo_competencia
from services.financeiro.projecoes import comparar_cenarios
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
    UsuarioId INT, CarteiraId INT PRIMARY KEY, SaldoAtual DECIMAL(18,2), Ativa BIT, DataAtualizacao DATETIME2
);
INSERT INTO dbo.FIN_Carteiras VALUES (1, 1, 1000, 1, NULL), (1, 2, 500, 1, NULL), (2, 3, 900, 1, NULL);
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
]

app = Flask(__name__)
app.config.update(TESTING=True, SECRET_KEY='local-sql-fixture')
app.register_blueprint(financas.financas_bp)
usuario = SimpleNamespace(is_authenticated=True, get_id=lambda: '1')


def baixar(_):
    with app.test_client() as client:
        return client.post('/app/financeiro/baixar-gasto/1', json={'carteira_id': 1}).status_code


def executar():
    with pyodbc.connect(PREFIX + 'DATABASE=master', timeout=10, autocommit=True) as cadastro:
        cadastro.execute(f'CREATE DATABASE [{nome}]')
        try:
            conn = conectar(autocommit=True)
            try:
                conn.execute(fixture)
                for arquivo in scripts + scripts[-3:]:
                    codigo = Path(arquivo).read_text(encoding='utf-8-sig')
                    # SQLCMD batches supplied by older migrations.
                    for lote in re.split(r'^\s*GO\s*$', codigo, flags=re.M | re.I):
                        if lote.strip():
                            conn.execute(lote)
            finally:
                conn.close()

            with patch.object(database, 'get_db_connection', side_effect=conectar), patch.multiple(
                financas, current_user=usuario, hoje_financeiro=lambda: hoje, periodo_atual=lambda: (12, 2026),
            ):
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
            print('SQL Server LocalDB/pyodbc: migrations reaplicadas; 12 baixas concorrentes, recebimento, recorrência, projeção e persistência F3 aprovados.')
        finally:
            cadastro.execute(f'ALTER DATABASE [{nome}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE')
            cadastro.execute(f'DROP DATABASE [{nome}]')


if __name__ == '__main__':
    executar()
