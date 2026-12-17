"""GETs reais com autenticação e acesso aos dados isolados."""
import json
import re
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from flask import Flask, url_for
from routes import assinaturas, financas, metas


class ListasFinanceirasTest(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__, template_folder=str(Path(__file__).resolve().parents[1] / 'templates'))
        app.config.update(TESTING=True, SECRET_KEY='test')
        user = SimpleNamespace(is_authenticated=True, nome='Teste')
        app.jinja_env.globals.update(current_user=user, csrf_token=lambda: 'token',
                                    usuario_tem_modulo=lambda key: key == 'finance',
                                    usuario_eh_admin=lambda: False)
        app.jinja_env.filters['formato_real'] = lambda v: f'{v:.2f}'.replace('.', ',')
        # Links da navegação de módulos externos à suíte.
        def external(error, endpoint, values):
            if not endpoint.startswith(('financas.', 'metas.', 'assinaturas.')):
                return '/stub'
        app.url_build_error_handlers.append(external)
        self.db = MagicMock()
        self.cursor = self.db.return_value.__enter__.return_value
        self.cursor.fetchone.return_value = None
        for module, blueprint in [(financas, financas.financas_bp), (assinaturas, assinaturas.assinaturas_bp),
                                  (metas, metas.metas_bp)]:
            app.register_blueprint(blueprint)
            self.enterContext(patch.multiple(module, current_user=user, usuario_atual_id=lambda: 1,
                                             get_db_cursor=self.db))
        self.enterContext(patch.multiple(financas, sincronizar_rendas_recorrentes_periodo=MagicMock(),
                                         listar_carteiras_ativas=lambda *_: self.rows, saldo_disponivel=lambda *_: 100,
                                         obter_resumo_carteiras=lambda *_: dict(ativas=len(self.rows), saldo_total=100)))
        self.app = app

    def test_listas(self):
        row = SimpleNamespace(
            Nome="Água d'Ávila", Descricao="Água d'Ávila", Ativa=True, CorHex='#112233',
            CategoriaId=1, CategoriaRendaId=2, CategoriaNome='Casa', CategoriaCorHex=None,
            CarteiraId=3, CarteiraNome='Banco', CarteiraCorHex=None, Tipo='poupanca',
            TotalLancamentos=0, TotalRendas=0, Pendentes=0, Pagos=0, SaldoAtual=100,
            TotalPrevisto=100, TotalReal=10, RendaId=4, RendaRecorrenteId=5, ValorPrevisto=100,
            ValorReal=10, DataRecebimento=date.today(), DataRecebimentoEfetivo=None, RecorrenciaPeriodicidade='mensal', RecorrenciaIntervaloMeses=1,
            DiaRecebimento=10, Periodicidade='personalizado', IntervaloMeses=2,
            DataInicio=date.today(), DataFim=None, TotalOcorrencias=1, Recebidas=0,
            AssinaturaId=6, Categoria=None, Ciclo='anual', Valor=120, DataRenovacao=date.today(),
            Observacoes=None, MetaId=7, ValorAlvo=300, ValorAtual=80, DataAlvo=None,
            Observacao=None, DataMovimentacao=date.today())
        with self.app.test_request_context():
            for endpoint in ('financas.categorias', 'financas.categorias_rendas', 'financas.carteiras',
                             'financas.rendas_recorrentes', 'financas.gerenciar_rendas',
                             'metas.lista', 'assinaturas.lista'):
                for self.rows in ([], [row]):
                    with self.subTest(endpoint=endpoint, count=len(self.rows)):
                        self.cursor.fetchall.return_value = self.rows
                        response = self.app.test_client().get(url_for(endpoint))
                        self.assertEqual(response.status_code, 200)
                        html = response.get_data(as_text=True)
                        self.assertIn('class="collapse" id="cadastro"', html)
                        self.assertIn('data-busca', html)
                        self.assertEqual(html.count('<tr data-nome='), len(self.rows))
                        if self.rows and 'categorias' not in endpoint:
                            data = re.search(r"""data-bs-target="#editar"[^>]+data-campos='([^']+)'""", html)
                            modal = html.split('id="editar"', 1)[1].split('</form>', 1)[0]
                            fields = set(re.findall(r' name="([^"]+)"', modal)) - {'csrf_token'}
                            self.assertEqual(set(json.loads(data[1])), fields)
