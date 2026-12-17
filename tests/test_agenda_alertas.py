"""Exercita as consultas com SQLite isolado. Locks de produção dependem do SQL Server."""
import os
import re
import sqlite3
import unittest
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from smtplib import SMTPAuthenticationError, SMTPServerDisconnected
from types import SimpleNamespace
from unittest.mock import patch

from flask import Flask
from flask_mail import Mail
from flask_wtf import CSRFProtect

import scheduler
from commands import notificacoes as n
from routes import agenda


class Cursor:
    def __init__(self, db):
        self.cursor = db.cursor()

    def execute(self, sql, params=()):
        sql = (sql.replace(' WITH (UPDLOCK, HOLDLOCK)', '')
               .replace("N'Veículo'", "'Veículo'")
               .replace('CONVERT(nvarchar(60), ValorEstimado)', 'ValorEstimado')
               .replace('SYSUTCDATETIME()', 'CURRENT_TIMESTAMP'))
        if 'OUTPUT INSERTED.UsuarioId' in sql:
            sql = sql.replace('OUTPUT INSERTED.UsuarioId', '') + ' RETURNING UsuarioId'
        self.cursor.execute(sql, tuple(x.isoformat() if isinstance(x, date) else x for x in params))

    def fetchall(self):
        return self.cursor.fetchall()

    def fetchone(self):
        return self.cursor.fetchone()


class AlertasTest(unittest.TestCase):
    def setUp(self):
        self.app = app = Flask(__name__, template_folder=str(Path(__file__).resolve().parents[1] / 'templates'))
        app.config.update(TESTING=True, SECRET_KEY='test', MAIL_SUPPRESS_SEND=False,
                          APP_URL='https://app.test/', MAIL_USERNAME='smtp', MAIL_PASSWORD='segredo',
                          MAIL_PORT=587, MAIL_SERVER='smtp.test', MAIL_DEFAULT_SENDER='app@example.org')
        app.register_blueprint(agenda.agenda_bp)
        n.registrar_comandos(app)
        CSRFProtect(app)
        user = SimpleNamespace(is_authenticated=True, get_id=lambda: '1', nome='Ana')
        self.enterContext(patch.object(agenda, 'current_user', user))
        app.jinja_env.globals.update(current_user=user, usuario_tem_modulo=lambda *_: False,
                                    usuario_eh_admin=lambda: False)
        app.url_build_error_handlers.append(lambda *args: '/stub')
        app.extensions['mail'] = Mail(app)
        self.send = self.enterContext(patch.object(app.extensions['mail'], 'send'))
        self.enterContext(app.app_context())
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory = lambda cur, row: SimpleNamespace(**dict(zip([c[0] for c in cur.description], row)))
        self.db.executescript("""
            CREATE TABLE Usuarios(UsuarioId, Nome, Email, Username);
            INSERT INTO Usuarios VALUES (1,'Ana','ana@example.org','login'),(2,'Bia',NULL,'bia@example.org');
            CREATE TABLE APP_TarefasRecorrentes(UsuarioId, Titulo, ProximaData DATE, Ativa);
            CREATE TABLE FIN_Lancamentos(UsuarioId, Descricao, DataVencimento DATE, Pago, ValorEstimado);
            CREATE TABLE APP_VeiculoLembretes(UsuarioId, Titulo, DataVencimento DATE, Concluido, VeiculoId);
            CREATE TABLE APP_Veiculos(UsuarioId, VeiculoId, Apelido);
            CREATE TABLE APP_AgendaAlertas(UsuarioId, DiaLocal, Estado, AtualizadoEm, PRIMARY KEY(UsuarioId,DiaLocal));
            CREATE TABLE APP_NotificacaoLogs(UsuarioId, Tipo, EmailDestino, Assunto, Status, MensagemErro);
        """)
        self.enterContext(patch.object(n, 'get_db_cursor', self.cursor))
        self.hoje = date(2026, 12, 17)
        self.clock = self.enterContext(patch.object(n, 'dia_local', return_value=self.hoje))

    @contextmanager
    def cursor(self):
        with self.db:
            yield Cursor(self.db)

    def tarefa(self, uid=1, titulo='Revisão', dias=0, ativa=1):
        self.db.execute('INSERT INTO APP_TarefasRecorrentes VALUES (?,?,?,?)',
                        (uid, titulo, (self.hoje + timedelta(days=dias)).isoformat(), ativa))

    def test_grupos_isolamento_e_reserva(self):
        self.tarefa(titulo='A < B')
        self.tarefa(2, 'Privado')
        self.tarefa(1, 'Futura', 2)
        self.tarefa(1, 'Inativa', 0, 0)
        self.db.executescript("""
            INSERT INTO FIN_Lancamentos VALUES (1,'Luz','2026-12-18',0,1250),(1,'Quitada','2026-12-17',1,12);
            INSERT INTO APP_VeiculoLembretes VALUES (1,'Óleo','2026-12-15',0,1),(1,'Feita','2026-12-17',1,1);
        """)
        self.assertEqual(n.enviar_resumos(), {'enviado': 2})
        self.clock.assert_called_once()
        msg, outra = [call.args[0] for call in self.send.call_args_list]
        self.assertEqual(msg.recipients, ['ana@example.org'])
        self.assertEqual(outra.recipients, ['bia@example.org'])
        self.assertIn('A &lt; B', msg.html)
        self.assertIn('multipart/alternative', msg.as_string())
        for trecho in ('Vencendo hoje', 'Próximos (amanhã)', 'Atrasados', 'Óleo', 'Luz',
                       'R$ 1.250,00', 'https://app.test/app/agenda'):
            self.assertIn(trecho, msg.body)
            self.assertIn(trecho, msg.html)
        for trecho in ('Privado', 'Futura', 'Inativa', 'Quitada', 'Feita'):
            self.assertNotIn(trecho, msg.body)
        self.assertEqual(n.enviar_resumos(1), {'duplicado': 1})
        self.assertEqual(n.enviar_resumos(), {'duplicado': 2})
        self.assertEqual(self.send.call_count, 2)
        self.clock.return_value += timedelta(days=1)
        self.assertEqual(n.enviar_resumos(1), {'enviado': 1})

    def test_rejeicao_permite_retry_e_resultado_incerto_bloqueia(self):
        self.send.side_effect = SMTPAuthenticationError(535, b'segredo')
        with self.assertLogs(self.app.logger, 'ERROR') as logs:
            self.assertEqual(n.enviar_resumos(1), {'erro': 1})
        self.assertNotIn('segredo', str(logs.output))
        self.send.side_effect = SMTPServerDisconnected()
        self.assertEqual(n.enviar_resumos(1), {'incerto': 1})
        self.assertEqual(n.enviar_resumos(1), {'duplicado': 1})
        self.assertEqual(self.send.call_count, 2)

    def test_manual_csrf_e_usuario_logado(self):
        self.assertEqual(n.enviar_resumos(), {'sem_itens': 2})
        client = self.app.test_client()
        path = '/app/agenda/enviar-resumo'
        html = client.get('/app/agenda').get_data(as_text=True)
        self.assertIn('data-loading-text="Enviando..."', html)
        token = re.search('name="csrf_token" value="([^"]+)"', html)[1]
        self.assertEqual(client.post(path).status_code, 400)
        data = dict(csrf_token=token, usuario_id=2)
        self.app.config['MAIL_PASSWORD'] = ''
        self.assertIn('SMTP não configurado', client.post(path, data=data, follow_redirects=True).get_data(as_text=True))
        self.send.assert_not_called()
        self.app.config['MAIL_PASSWORD'] = 'test'
        self.assertIn('Resumo enviado', client.post(path, data=data, follow_redirects=True).get_data(as_text=True))
        self.assertEqual(self.send.call_args.args[0].recipients, ['ana@example.org'])
        self.tarefa()
        result = self.app.test_cli_runner().invoke(args=['enviar-resumo-diario'])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn('duplicado', result.output)
        self.send.assert_called_once()

    def test_reserva_ja_visivel_durante_envio(self):
        self.tarefa()
        resultados = []
        self.send.side_effect = lambda msg: resultados.append(n.enviar_resumos(1))
        self.assertEqual(n.enviar_resumos(), {'enviado': 1, 'sem_itens': 1})
        self.assertEqual(resultados, [{'duplicado': 1}])
        self.send.assert_called_once()

    def test_email_invalido_nao_envia(self):
        self.db.execute("UPDATE Usuarios SET Email = 'invalido' WHERE UsuarioId = 1")
        self.assertEqual(n.enviar_resumos(1), {'sem_email': 1})
        self.send.assert_not_called()

    def test_scheduler(self):
        self.app.debug = True
        with patch.dict(os.environ, ENABLE_SCHEDULER='false', WERKZEUG_RUN_MAIN='', AGENDA_ALERT_HOUR='9'), \
                patch('apscheduler.schedulers.background.BackgroundScheduler') as factory:
            self.assertIsNone(scheduler.configurar_scheduler(self.app))
            os.environ['ENABLE_SCHEDULER'] = 'true'
            self.assertIsNone(scheduler.configurar_scheduler(self.app))
            os.environ['WERKZEUG_RUN_MAIN'] = 'true'
            job = scheduler.configurar_scheduler(self.app)
            scheduler.configurar_scheduler(self.app)
            job.start.assert_called_once()
            trigger = job.add_job.call_args.kwargs['trigger']
            self.assertEqual(str(trigger.timezone), 'America/Sao_Paulo')
            self.assertEqual(trigger.get_next_fire_time(None, datetime(2026, 1, 1, tzinfo=n.FUSO)).hour, 9)
