import re
from collections import Counter
from datetime import datetime, timedelta
from smtplib import (SMTPAuthenticationError, SMTPConnectError, SMTPDataError,
                     SMTPNotSupportedError, SMTPRecipientsRefused, SMTPSenderRefused)
from socket import gaierror
from zoneinfo import ZoneInfo

import click
from flask import current_app, render_template
from flask_mail import Message

from database import get_db_cursor

FUSO = ZoneInfo('America/Sao_Paulo')
# Apenas falhas em que o SMTP não aceitou a mensagem liberam nova tentativa.
REJEICOES = (SMTPAuthenticationError, SMTPConnectError, SMTPDataError,
             SMTPRecipientsRefused, SMTPSenderRefused, SMTPNotSupportedError,
             ConnectionRefusedError, gaierror)


def dia_local():
    return datetime.now(FUSO).date()


def smtp_configurado():
    cfg = current_app.config
    return (current_app.extensions.get('mail') is not None
            and not cfg.get('MAIL_SUPPRESS_SEND', current_app.testing)
            and cfg.get('MAIL_SERVER') != 'smtp.example.com'
            and all(cfg.get(k) for k in ('MAIL_SERVER', 'MAIL_PORT', 'MAIL_USERNAME',
                                        'MAIL_PASSWORD', 'MAIL_DEFAULT_SENDER')))


def destinatario(usuario):
    # Contas antigas usam o próprio e-mail como login.
    email = (usuario.Email or '').strip() or (usuario.Username or '').strip()
    if len(email) <= 255 and re.fullmatch(r'[^\s@,;<>]+@[^\s@,;<>]+', email):
        return email


def buscar_itens(cursor, usuario_id, hoje):
    fim = hoje + timedelta(days=2)
    cursor.execute("""
        SELECT 'Tarefa' AS Origem, Titulo, ProximaData AS Prazo, NULL AS Detalhe
        FROM APP_TarefasRecorrentes
        WHERE UsuarioId = ? AND Ativa = 1 AND ProximaData < ?
        UNION ALL
        SELECT 'Financeiro', Descricao, DataVencimento, CONVERT(nvarchar(60), ValorEstimado)
        FROM FIN_Lancamentos
        WHERE UsuarioId = ? AND Pago = 0 AND DataVencimento < ?
        UNION ALL
        SELECT N'Veículo', L.Titulo, L.DataVencimento, V.Apelido
        FROM APP_VeiculoLembretes L
        LEFT JOIN APP_Veiculos V ON V.VeiculoId = L.VeiculoId AND V.UsuarioId = L.UsuarioId
        WHERE L.UsuarioId = ? AND L.Concluido = 0 AND L.DataVencimento < ?
        ORDER BY Prazo, Titulo
    """, (usuario_id, fim) * 3)
    grupos = {'Vencendo hoje': [], 'Próximos (amanhã)': [], 'Atrasados': []}
    for row in cursor.fetchall():
        prazo = row.Prazo
        if isinstance(prazo, datetime):
            prazo = prazo.date()
        elif isinstance(prazo, str):
            prazo = datetime.strptime(prazo[:10], '%Y-%m-%d').date()
        grupo = 'Atrasados' if prazo < hoje else 'Vencendo hoje' if prazo == hoje else 'Próximos (amanhã)'
        detalhe = row.Detalhe
        if detalhe and row.Origem == 'Financeiro':
            detalhe = f'R$ {float(detalhe):,.2f}'.translate(str.maketrans(',.', '.,'))
        grupos[grupo].append(dict(origem=row.Origem, titulo=row.Titulo or 'Sem título',
                                  data=prazo.strftime('%d/%m/%Y'), detalhe=detalhe))
    return grupos


def reservar(usuario_id, hoje):
    # A reserva é confirmada antes de abrir o SMTP, inclusive entre workers.
    with get_db_cursor() as cursor:
        cursor.execute("""
            INSERT INTO APP_AgendaAlertas (UsuarioId, DiaLocal, Estado)
            OUTPUT INSERTED.UsuarioId
            SELECT ?, ?, 'reservado'
            WHERE NOT EXISTS (
                SELECT 1 FROM APP_AgendaAlertas WITH (UPDLOCK, HOLDLOCK)
                WHERE UsuarioId = ? AND DiaLocal = ?
            )
        """, (usuario_id, hoje, usuario_id, hoje))
        return cursor.fetchone() is not None


def finalizar(usuario_id, hoje, email, assunto, estado, erro=None):
    with get_db_cursor() as cursor:
        if estado == 'erro':
            cursor.execute("""
                DELETE FROM APP_AgendaAlertas
                WHERE UsuarioId = ? AND DiaLocal = ? AND Estado = 'reservado'
            """, (usuario_id, hoje))
        else:
            cursor.execute("""
                UPDATE APP_AgendaAlertas SET Estado = ?, AtualizadoEm = SYSUTCDATETIME()
                WHERE UsuarioId = ? AND DiaLocal = ?
            """, (estado, usuario_id, hoje))
        cursor.execute("""
            INSERT INTO APP_NotificacaoLogs
                (UsuarioId, Tipo, EmailDestino, Assunto, Status, MensagemErro)
            VALUES (?, 'resumo_diario', ?, ?, ?, ?)
        """, (usuario_id, email, assunto, estado, erro))


def enviar_usuario(usuario_id, hoje, manual):
    with get_db_cursor() as cursor:
        cursor.execute("SELECT Nome, Email, Username FROM Usuarios WHERE UsuarioId = ?", (usuario_id,))
        usuario = cursor.fetchone()
        email = destinatario(usuario) if usuario else None
        if not email:
            return 'sem_email'
        grupos = buscar_itens(cursor, usuario_id, hoje)
    if not manual and not any(grupos.values()):
        return 'sem_itens'

    data = hoje.strftime('%d/%m/%Y')
    assunto = f'Finance Control — Lembretes da sua Agenda ({data})'
    caminho = current_app.url_map.bind('localhost').build('agenda.calendario')
    contexto = dict(nome=usuario.Nome or 'usuário', data=data, grupos=grupos,
                    link=current_app.config['APP_URL'].rstrip('/') + caminho)
    mensagem = Message(subject=assunto, recipients=[email],
                       body=render_template('agenda/resumo.txt', **contexto),
                       html=render_template('agenda/resumo.html', **contexto))
    if not reservar(usuario_id, hoje):
        return 'duplicado'

    try:
        current_app.extensions['mail'].send(mensagem)
    except Exception as exc:
        estado = 'erro' if isinstance(exc, REJEICOES) else 'incerto'
        tipo = type(exc).__name__
        current_app.logger.error('Agenda: falha SMTP usuario=%s estado=%s tipo=%s', usuario_id, estado, tipo)
        finalizar(usuario_id, hoje, email, assunto, estado, tipo)
        return estado

    current_app.logger.info('Agenda: envio aceito usuario=%s dia=%s', usuario_id, hoje)
    try:
        finalizar(usuario_id, hoje, email, assunto, 'enviado')
    except Exception as exc:
        # Mesmo sem o log final, a reserva persistida impede reenvio.
        current_app.logger.error('Agenda: falha no registro usuario=%s tipo=%s', usuario_id, type(exc).__name__)
    return 'enviado'


def enviar_resumos(usuario_id=None):
    manual = usuario_id is not None
    if not smtp_configurado():
        current_app.logger.warning('Agenda: SMTP não configurado ou envio desabilitado.')
        return Counter(smtp=1)
    hoje = dia_local()
    if manual:
        ids = [usuario_id]
    else:
        with get_db_cursor() as cursor:
            cursor.execute("SELECT UsuarioId FROM Usuarios ORDER BY UsuarioId")
            ids = [row.UsuarioId for row in cursor.fetchall()]
    resultados = Counter()
    for uid in ids:
        try:
            estado = enviar_usuario(uid, hoje, manual)
        except Exception as exc:
            current_app.logger.error('Agenda: falha usuario=%s tipo=%s', uid, type(exc).__name__)
            estado = 'erro'
        resultados[estado] += 1
    current_app.logger.info('Agenda: resumo diário %s', dict(resultados))
    return resultados


def registrar_comandos(app):
    @app.cli.command('enviar-resumo-diario')
    def enviar_resumo_diario():
        """Envia lembretes da Agenda respeitando a reserva diária."""
        resultados = enviar_resumos()
        click.echo(f'Resumo diário: {dict(resultados)}')
        if any(resultados[key] for key in ('smtp', 'erro', 'incerto')):
            raise click.ClickException('Falha no envio. Consulte os logs da Agenda.')
