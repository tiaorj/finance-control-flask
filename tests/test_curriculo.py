import os
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from routes import dashboard
from routes.admin import User
from services.financeiro.projecoes import projetar

with patch.dict(os.environ, ENABLE_SCHEDULER='false'):
    from app import app, login_manager


class CurriculoTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(app.config, TESTING=True, ENABLE_CURRICULO_MODULE=False,
                                     SECRET_KEY='teste', SESSION_COOKIE_SECURE=False))
        self.client = app.test_client()
        self.enterContext(patch.object(login_manager, '_user_callback', return_value=User(1, 'Teste')))
        self.enterContext(patch('app.usuario_eh_admin', return_value=False))
        # Simula usuário com todos os módulos, inclusive Careers.
        modulos = self.enterContext(patch('helpers.modulos.get_db_cursor'))
        modulos.return_value.__enter__.return_value.fetchone.return_value = None

    def login(self):
        with self.client.session_transaction() as sess:
            sess.update(_user_id='1', usuario_nome='Teste', usa_curriculo=True)

    def test_acesso_direto(self):
        urls = ('/especialista', '/gerar-pdf', '/admin/curriculo/perfil', '/projetos',
                '/admin/projetos/publico', '/admin/experiencias/trajetoria',
                '/admin/formacao/', '/admin/habilidades/', '/admin/certificacoes/',
                '/experiencia/editar/1')
        for autenticado in (False, True):
            if autenticado:
                self.login()
            for url in urls:
                with self.subTest(url=url, autenticado=autenticado):
                    self.assertEqual(self.client.get(url).status_code, 404)
            for url in ('/admin/curriculo/perfil', '/experiencia/detalhe/adicionar/1',
                        '/experiencia/detalhe/excluir/1/2', '/admin/habilidades/add'):
                self.assertEqual(self.client.post(url).status_code, 404)
        self.assertEqual(self.client.get('/health').status_code, 200)

    def test_painel_e_menu(self):
        self.login()
        db = MagicMock()
        cursor = db.return_value.__enter__.return_value
        self.enterContext(patch('services.financeiro.cartoes_dados.esquema_cartoes', return_value=False))
        cursor.fetchone.return_value = SimpleNamespace(SaldoAtual=0, RendasRecebidas=0,
                                                       RendasAReceber=0, ContasPendentes=0)
        cursor.fetchall.return_value = []
        perfil = MagicMock(return_value=(50, []))
        self.enterContext(patch.multiple(
            dashboard, get_db_cursor=db, _perfil_status=perfil,
            sincronizar_assinaturas_periodo=MagicMock(), sincronizar_rendas_recorrentes_periodo=MagicMock(),
            sincronizar_lancamentos_recorrentes_periodo=MagicMock(),
            obter_reserva=MagicMock(return_value=0),
            comparar_cenarios=lambda cursor, ids, inicio, fim, reserva, **kwargs: (projetar(0, [], inicio, fim), None),
            listar_carteiras_ativas=MagicMock(return_value=[]),
            obter_resumo_carteiras=MagicMock(return_value={'ativas': 0}),
            montar_resumo_tarefas=MagicMock(return_value={'proximas': []}),
            montar_resumo_garantias=MagicMock(return_value={'proximas': []}),
            montar_resumo_veiculos=MagicMock(return_value={'proximos': []})))
        resposta = self.client.get('/admin/dashboard')
        self.assertEqual(resposta.status_code, 200)
        html = resposta.get_data(as_text=True)
        self.assertIn('Fluxo financeiro', html)
        self.assertIn('Abrir financeiro', html)
        self.assertIn('data-bs-target="#composicaoSaldoPortal"', html)
        self.assertIn('data-bs-target="#composicaoPlanejamentoPortal"', html)
        for termo in ('Perfil profissional', 'Status do perfil', '/especialista', 'servico=curriculo',
                      'curr&iacute;culo', '/admin/projetos', 'Carreira'):
            self.assertNotIn(termo, html)
        perfil.assert_not_called()
        app.config['ENABLE_CURRICULO_MODULE'] = True
        html = self.client.get('/admin/dashboard').get_data(as_text=True)
        self.assertIn('Perfil profissional', html)
        self.assertIn('Status do perfil', html)
        perfil.assert_called_once()

    def test_cadastro_e_reativacao(self):
        self.assertNotIn(b'careers', self.client.get('/cadastro').data)
        app.config['ENABLE_CURRICULO_MODULE'] = True
        self.assertIn(b'careers', self.client.get('/cadastro').data)
        self.assertEqual(self.client.get('/admin/curriculo/perfil').status_code, 302)
