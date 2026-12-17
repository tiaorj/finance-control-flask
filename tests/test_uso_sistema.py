import os
import sqlite3
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta
from unittest.mock import patch

from database import DbRow
from helpers.uso_sistema import MODULOS, consultar_uso, resumo_uso
from routes.admin import User

with patch.dict(os.environ, ENABLE_SCHEDULER='false'):
    from app import app, login_manager


class CursorUso:
    """Adapta somente sintaxe do SQL Server para os dados locais da suíte."""
    def __init__(self, db, cadastro):
        self.cursor = db.cursor()
        self.cadastro = cadastro

    def execute(self, sql):
        if 'COL_LENGTH' in sql:
            self.cursor.execute('SELECT ?', (8 if self.cadastro else None,))
        else:
            self.cursor.execute(sql.replace('dbo.', '').replace('COUNT_BIG', 'COUNT'))

    def fetchone(self):
        return self.cursor.fetchone()

    def fetchall(self):
        nomes = [c[0] for c in self.cursor.description]
        return [DbRow(nomes, linha) for linha in self.cursor.fetchall()]


class UsoSistemaTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(app.config, TESTING=True, SECRET_KEY='teste',
                                     SESSION_COOKIE_SECURE=False, ENABLE_CURRICULO_MODULE=False))
        self.client = app.test_client()
        self.enterContext(patch.object(login_manager, '_user_callback', return_value=User(1, 'Ana')))
        self.admin = self.enterContext(patch('helpers.admin_auth.get_db_cursor'))
        self.permissao = self.admin.return_value.__enter__.return_value
        self.permissao.fetchone.return_value = (1,)
        self.enterContext(patch('app.usuario_tem_modulo', return_value=True))
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.create_function('CHARINDEX', 2, lambda a, b: b.find(a) + 1)
        self.db.executescript("""
            CREATE TABLE Usuarios(UsuarioId, Nome, Email, Username, DataCadastro, UltimoAcesso);
            INSERT INTO Usuarios VALUES (1,'Ana','ana@example.org','ana',NULL,NULL),
                                        (2,'João',NULL,'joao@example.org',NULL,NULL),
                                        (3,'Maria',NULL,'login-privado',NULL,NULL);
        """)
        for _, _, tabela in MODULOS:
            self.db.execute(f'CREATE TABLE {tabela}(UsuarioId, Valor, SaldoAtual, Nome, Descricao, Titulo)')
        for tabela, uid in [('FIN_Lancamentos', 1), ('FIN_Lancamentos', 1), ('FIN_Lancamentos', 2),
                            ('FIN_Carteiras', 1), ('APP_TarefasRecorrentes', 1)]:
            self.db.execute(f"INSERT INTO {tabela} VALUES (?,98765.43,12345.67,'Banco privado','Compra privada','Tarefa privada')", (uid,))
        self.consulta = self.enterContext(patch('routes.sistema_admin.get_db_cursor', side_effect=self.cursor))

    @contextmanager
    def cursor(self):
        yield CursorUso(self.db, True)

    def login(self):
        with self.client.session_transaction() as sess:
            sess.update(_user_id='1', admin_logado=True)

    def test_sem_permissao(self):
        anonimo = self.client.get('/admin/sistema/uso')
        self.assertEqual(anonimo.status_code, 302)
        self.assertIn('/login', anonimo.location)
        self.login()
        self.permissao.fetchone.return_value = (0,)
        comum = self.client.get('/admin/sistema/uso')
        self.assertEqual(comum.status_code, 302)
        self.assertEqual(comum.location, '/admin/dashboard')
        self.consulta.assert_not_called()
        self.assertNotIn('/admin/sistema/uso', self.client.get('/app/agenda').get_data(as_text=True))

    def test_admin_privacidade_e_contagens(self):
        self.login()
        resposta = self.client.get('/admin/sistema/uso')
        self.assertEqual(resposta.status_code, 200)
        self.assertTrue(resposta.cache_control.no_store)
        html = resposta.get_data(as_text=True)
        for texto in ('Uso do sistema', 'href="/admin/sistema/uso"', 'ana@example.org',
                      'joao@example.org', 'Lanç: 2', 'Cart: 1', 'Agenda: 1', '66,7%', 'Nunca'):
            self.assertIn(texto, html)
        for privado in ('R$', '98765', '98.765', '12345', '12.345', 'Banco privado',
                        'Compra privada', 'Tarefa privada', 'login-privado'):
            self.assertNotIn(privado, html)

    def test_atividade_e_banco_anterior_a_migracao(self):
        self.db.execute('ALTER TABLE Usuarios DROP COLUMN DataCadastro')
        linhas = consultar_uso(CursorUso(self.db, False))
        agora = datetime(2026, 12, 17, 12)
        for linha, dias in zip(linhas, [7, 30, 31]):
            linha.UltimoAcesso = agora - timedelta(days=dias)
        resumo = resumo_uso(linhas, agora)
        self.assertEqual([u['status'] for u in resumo['usuarios']], ['Ativo', 'Recente', 'Inativo'])
        self.assertEqual((resumo['ativos7'], resumo['ativos30'], resumo['sem_uso']), (1, 2, 1))
        self.assertEqual(resumo['lider'], 'Fluxo financeiro / Lançamentos')
        self.assertEqual(resumo['modulos'][0]['registros'], 3)
        self.assertEqual(resumo_uso([])['lider'], 'Sem registros')
