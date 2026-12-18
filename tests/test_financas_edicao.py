"""Regressões da edição, com SQL executado em banco isolado em memória.

O adaptador traduz somente sintaxe de SQL Server; não valida seus locks.
"""
import re
import sqlite3
import unittest
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from flask import Flask

from database import DbRow
from routes import financas


class CursorTeste:
    def __init__(self, conn):
        conn.create_function('OBJECT_ID', 2, lambda nome, _: (
            1 if conn.execute('SELECT 1 FROM sqlite_master WHERE name = ?', (nome.split('.')[-1],)).fetchone() else None
        ))
        self.cursor = conn.cursor()

    @property
    def rowcount(self):
        return self.cursor.rowcount

    def execute(self, sql, params=()):
        sql = re.sub(r'WITH \(UPDLOCK, HOLDLOCK\)', '', sql)
        sql = re.sub(r'\bTOP \d+ ', '', sql).replace('ISNULL(', 'IFNULL(')
        sql = sql.replace('SYSUTCDATETIME()', "datetime('now')").replace('GETDATE()', "datetime('now')")
        self.cursor.execute(sql, tuple(str(value) if isinstance(value, (date, Decimal)) else value for value in params))
        return self

    def _row(self, row):
        return DbRow([col[0] for col in self.cursor.description], row) if row else None

    def fetchone(self):
        return self._row(self.cursor.fetchone())

    def fetchall(self):
        return [self._row(row) for row in self.cursor.fetchall()]


class EdicaoLancamentoTest(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(':memory:')
        self.addCleanup(self.conn.close)
        self.conn.executescript('''
            CREATE TABLE Usuarios (UsuarioId INT);
            INSERT INTO Usuarios VALUES (1), (2);
            CREATE TABLE FIN_Categorias (CategoriaId INT, UsuarioId INT);
            INSERT INTO FIN_Categorias VALUES (1, 1);
            CREATE TABLE FIN_LancamentosRecorrentes (
                LancamentoRecorrenteId INT, UsuarioId INT, Ativa INT, DataAtualizacao TEXT);
            INSERT INTO FIN_LancamentosRecorrentes VALUES (10, 1, 1, NULL), (20, 2, 1, NULL);
            CREATE TABLE FIN_Lancamentos (
                LancamentoId INT PRIMARY KEY, UsuarioId INT, CategoriaId INT DEFAULT 1,
                Descricao TEXT DEFAULT 'Conta', ValorEstimado REAL DEFAULT 100,
                ValorReal REAL DEFAULT 0, Pago INT DEFAULT 0, CarteiraId INT,
                MesReferencia INT, AnoReferencia INT, DataVencimento TEXT, DataPagamento TEXT,
                LancamentoRecorrenteId INT, ParcelaNumero INT, ParcelaTotal INT);
            CREATE TABLE FIN_LancamentoRecorrenteOcorrencias (
                LancamentoId INT, UsuarioId INT, LancamentoRecorrenteId INT);
            CREATE TABLE FIN_Rendas (
                RendaId INT, UsuarioId INT, Descricao TEXT, ValorPrevisto REAL,
                ValorReal REAL, DataRecebimento TEXT, DataRecebimentoEfetivo TEXT, MesReferencia INT, AnoReferencia INT);
        ''')
        self.app = Flask(__name__)
        self.app.secret_key = 'test-only'
        self.app.config['TESTING'] = True
        self.app.register_blueprint(financas.financas_bp)
        self.client = self.app.test_client()
        patches = {
            'current_user': SimpleNamespace(is_authenticated=True, get_id=lambda: '1'),
            'get_db_cursor': self.db_cursor,
            'obter_resumo_carteiras': {'ativas': 1},
            'carteira_ativa_existe': True,
            'movimentar_carteira': None,
            'ajustar_caixa': None,
            'ignorar_sincronizacao_assinatura_lancamento': None,
            'criar_regra_recorrente_a_partir_lancamento': 10,
        }
        self.mocks = {}
        for name, value in patches.items():
            p = patch.object(financas, name, value) if name in ('current_user', 'get_db_cursor') else patch.object(financas, name, return_value=value)
            self.mocks[name] = p.start()
            self.addCleanup(p.stop)
        self.add_entry(1, 12, 2026)
        self.enterContext(patch.object(financas, 'hoje_financeiro', return_value=date(2026, 12, 17)))

    @contextmanager
    def db_cursor(self):
        try:
            yield CursorTeste(self.conn)
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    def add_entry(self, id, mes, ano, pago=0, regra=10, usuario=1, real=0):
        self.conn.execute('''INSERT INTO FIN_Lancamentos
            (LancamentoId, UsuarioId, MesReferencia, AnoReferencia, DataVencimento,
             Pago, LancamentoRecorrenteId, ValorReal, CarteiraId, ParcelaNumero, ParcelaTotal)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 5, 2, 12)''',
            (id, usuario, mes, ano, f'{ano}-{mes:02d}-06', pago, regra, real))
        self.conn.execute('INSERT INTO FIN_LancamentoRecorrenteOcorrencias VALUES (?, ?, ?)', (id, usuario, regra or 10))

    def save(self, **changes):
        data = dict(descricao='Conta', categoria_id=1, data_vencimento='2026-12-06',
                    valor_estimado='100,00', valor_real='0,00', pago=0, carteira_id=5,
                    recorrente=0, parcela_numero=None, parcela_total=None)
        data.update(changes)
        return self.client.post('/app/financeiro/editar-gasto/1', json=data)

    def test_zero_formats_are_saved_without_debit(self):
        for zero in (0, '0', '0,00', '0.00'):
            with self.subTest(zero=zero):
                response = self.save(valor_estimado=zero, valor_real=zero, pago=1)
                self.assertEqual(response.status_code, 200, response.json)
                self.assertEqual(self.conn.execute('SELECT ValorEstimado, ValorReal, Pago FROM FIN_Lancamentos WHERE LancamentoId=1').fetchone(), (0, 0, 1))
        self.mocks['movimentar_carteira'].assert_not_called()
        self.mocks['ajustar_caixa'].assert_not_called()

    def test_negative_and_nonfinite_values_are_rejected(self):
        for field in ('valor_estimado', 'valor_real'):
            for value in ('-0,01', 'nan', 'inf', ''):
                with self.subTest(field=field, value=value):
                    self.assertEqual(self.save(pago=1, **{field: value}).status_code, 400)

    def test_stop_only_deletes_future_pending_of_same_user_and_rule(self):
        self.add_entry(2, 11, 2026)  # passado
        self.add_entry(3, 12, 2026)  # mesmo mês
        self.add_entry(4, 1, 2027)   # futuro pendente
        self.add_entry(5, 2, 2027, pago=1, real=100)  # futuro pago
        self.add_entry(6, 1, 2027, regra=20)  # outra regra
        self.add_entry(7, 1, 2027, usuario=2)  # outro usuário
        self.add_entry(8, 3, 2027, regra=None)  # vínculo só na ocorrência
        self.conn.commit()
        response = self.save(recorrencia_data_fim='2025-01-01', parcela_numero='invalido')
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual([row[0] for row in self.conn.execute('SELECT LancamentoId FROM FIN_Lancamentos ORDER BY LancamentoId')], [1, 2, 3, 5, 6, 7])
        self.assertEqual([row[0] for row in self.conn.execute('SELECT LancamentoId FROM FIN_LancamentoRecorrenteOcorrencias ORDER BY LancamentoId')], [1, 2, 3, 5, 6, 7])
        self.assertEqual(self.conn.execute('SELECT Ativa FROM FIN_LancamentosRecorrentes WHERE UsuarioId=1').fetchone()[0], 0)
        self.assertEqual(self.conn.execute('SELECT Ativa FROM FIN_LancamentosRecorrentes WHERE UsuarioId=2').fetchone()[0], 1)
        self.assertEqual(self.conn.execute('SELECT ParcelaNumero, ParcelaTotal FROM FIN_Lancamentos WHERE LancamentoId=1').fetchone(), (2, 12))
        self.mocks['movimentar_carteira'].assert_not_called()

    def test_keep_recurring_does_not_delete_future(self):
        self.add_entry(2, 1, 2027)
        self.assertEqual(self.save(recorrente=1).status_code, 200)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM FIN_Lancamentos').fetchone()[0], 2)
        self.mocks['criar_regra_recorrente_a_partir_lancamento'].assert_called_once()

    def test_missing_recurring_flag_does_not_stop_rule(self):
        self.add_entry(2, 1, 2027)
        response = self.client.post('/app/financeiro/editar-gasto/1', json=dict(
            descricao='Conta', categoria_id=1, data_vencimento='2026-12-06',
            valor_estimado=0, valor_real=0, pago=0))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM FIN_Lancamentos').fetchone()[0], 2)
        self.assertEqual(self.conn.execute('SELECT Ativa FROM FIN_LancamentosRecorrentes WHERE UsuarioId=1').fetchone()[0], 1)

    def test_failure_rolls_back_edit_rule_and_deletions(self):
        self.add_entry(2, 1, 2027)
        self.conn.commit()
        self.mocks['ignorar_sincronizacao_assinatura_lancamento'].side_effect = RuntimeError('falha simulada')
        with self.assertRaises(RuntimeError):
            self.save(valor_estimado=0)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM FIN_Lancamentos').fetchone()[0], 2)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM FIN_LancamentoRecorrenteOcorrencias').fetchone()[0], 2)
        self.assertEqual(self.conn.execute('SELECT Ativa FROM FIN_LancamentosRecorrentes WHERE UsuarioId=1').fetchone()[0], 1)
        self.assertEqual(self.conn.execute('SELECT ValorEstimado FROM FIN_Lancamentos WHERE LancamentoId=1').fetchone()[0], 100)

    def test_paid_value_changed_to_zero_reverses_previous_payment_only(self):
        self.conn.execute('UPDATE FIN_Lancamentos SET Pago=1, ValorReal=100 WHERE LancamentoId=1')
        self.assertEqual(self.save(pago=1, valor_real=0).status_code, 200)
        self.mocks['movimentar_carteira'].assert_called_once_with(unittest.mock.ANY, 1, 5, 100)
        self.mocks['ajustar_caixa'].assert_called_once_with(unittest.mock.ANY, 1, 12, 2026, 100)

    def test_paid_zero_does_not_use_estimate_in_daily_projection(self):
        self.conn.execute('UPDATE FIN_Lancamentos SET Pago=1, ValorReal=0 WHERE LancamentoId=1')
        summary = financas.montar_fluxo_caixa_diario(CursorTeste(self.conn), 1, 12, 2026, 500, hoje=date(2027, 1, 1))
        self.assertEqual(summary['total_saidas'], 0)
        self.assertEqual(summary['saldo_final'], 500)

    def test_anonymous_routes_redirect_to_login(self):
        self.app.add_url_rule('/login', endpoint='admin.login', view_func=lambda: 'login')
        with patch.object(financas, 'current_user', SimpleNamespace(is_authenticated=False)):
            for path in ('/app/financeiro', '/app/financeiro/lancamentos/recorrentes', '/app/financeiro/adicionar-gasto'):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 302)
                self.assertIn('/login?next=', response.location)


if __name__ == '__main__':
    unittest.main()
