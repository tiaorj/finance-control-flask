from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from flask import Blueprint, render_template, request
from flask_login import current_user, login_required

from database import get_db_cursor
from helpers.modulos import usuario_tem_modulo
from helpers.sql import placeholders_sql
from helpers.workspaces import usuarios_visiveis_financeiro
from routes.financeiro_integracoes import sincronizar_assinaturas_periodo
from routes.financas import (
    listar_carteiras_ativas,
    obter_resumo_carteiras,
    sincronizar_lancamentos_recorrentes_periodo,
    sincronizar_rendas_recorrentes_periodo,
)
from services.financeiro.calculos import dinheiro
from services.financeiro.cartoes_dados import contexto_cartoes, faturas_periodo
from services.financeiro.fluxo_caixa import resumo_competencia
from services.financeiro.projecoes import comparar_cenarios, composicao_mensal
from services.financeiro.reservas import obter_reserva
from routes.tarefas import montar_resumo_tarefas
from routes.veiculos import montar_resumo_veiculos
from routes.garantias import montar_resumo_garantias


dashboard_bp = Blueprint('dashboard', __name__, url_prefix='/admin')


def _perfil_status(cursor, usuario_id):
    checks = [
        ("Experi&ecirc;ncias", "SELECT COUNT(*) FROM ExperienciaProfissional WHERE UsuarioId = ?"),
        ("Forma&ccedil;&atilde;o", "SELECT COUNT(*) FROM FormacaoAcademica WHERE UsuarioId = ?"),
        ("Projetos", "SELECT COUNT(*) FROM Projeto WHERE UsuarioId = ?"),
        ("Certifica&ccedil;&otilde;es", "SELECT COUNT(*) FROM Certificacoes WHERE UsuarioId = ?"),
    ]
    concluidos = 0
    detalhes = []

    for label, query in checks:
        cursor.execute(query, (usuario_id,))
        total = cursor.fetchone()[0]
        ativo = total > 0
        concluidos += 1 if ativo else 0
        detalhes.append({"label": label, "ativo": ativo})

    percentual = int((concluidos / len(checks)) * 100)
    return percentual, detalhes


@dashboard_bp.route('/dashboard')
@login_required
def index():
    usuario_id = int(current_user.get_id())
    hoje = datetime.now(ZoneInfo('America/Sao_Paulo'))
    modulo_financeiro = usuario_tem_modulo('finance')
    modulo_life = usuario_tem_modulo('life')
    modulo_carreiras = usuario_tem_modulo('careers')
    visao_financeira = 'familia' if request.args.get('visao') == 'familia' else 'individual'
    modo_familia = visao_financeira == 'familia'

    saldo_atual = 0.0
    saldo_previsto = 0.0
    rendas_recebidas = 0.0
    rendas_a_receber = 0.0
    contas_pendentes = 0.0
    proximas_contas = []
    resumo_planejamento = None
    composicao_card = None
    perfil_percentual = 0
    perfil_itens = []
    resumo_tarefas = {'proximas': []}
    resumo_veiculos = {'proximos': []}
    resumo_garantias = {'proximas': []}
    carteiras = []
    resumo_carteiras = {'ativas': 0, 'saldo_total': 0.0}

    if modulo_financeiro:
        with get_db_cursor() as cursor:
            sincronizar_assinaturas_periodo(cursor, usuario_id, hoje.month, hoje.year)
            sincronizar_rendas_recorrentes_periodo(cursor, usuario_id, hoje.month, hoje.year)
            sincronizar_lancamentos_recorrentes_periodo(cursor, usuario_id, hoje.month, hoje.year)

    if modulo_financeiro or modulo_life or modulo_carreiras:
        with get_db_cursor() as cursor:
            if modulo_financeiro:
                usuarios_financeiro = (
                    usuarios_visiveis_financeiro(cursor, usuario_id)
                    if modo_familia
                    else [usuario_id]
                ) or [usuario_id]
                usuarios_placeholders = placeholders_sql(usuarios_financeiro)

                reserva = obter_reserva(cursor, usuario_id)
                resumo_planejamento, _ = comparar_cenarios(
                    cursor, usuarios_financeiro, hoje.date(), hoje.date() + timedelta(days=30),
                    reserva, usuarios_saldo=[usuario_id],
                )
                financeiro = resumo_competencia(cursor, usuarios_financeiro, hoje.month, hoje.year)
                carteiras = listar_carteiras_ativas(cursor, usuario_id)
                resumo_carteiras = obter_resumo_carteiras(cursor, usuario_id)

                cursor.execute(f"""
                    SELECT TOP 4 L.LancamentoId, L.Descricao, L.UsuarioId, L.DataVencimento,
                           L.DataPagamento,
                           L.ValorEstimado - CASE WHEN L.DataPagamento IS NULL THEN 0 ELSE ISNULL(L.ValorReal, 0) END AS ValorPendente,
                           C.Nome AS CategoriaNome
                    FROM FIN_Lancamentos L
                    LEFT JOIN FIN_Categorias C ON L.CategoriaId = C.CategoriaId
                    WHERE L.UsuarioId IN ({usuarios_placeholders})
                    AND L.Pago = 0
                    ORDER BY L.DataVencimento ASC
                """, tuple(usuarios_financeiro))
                proximas_contas = cursor.fetchall()
                hoje_local = hoje.date()
                faturas = faturas_periodo(contexto_cartoes(cursor, usuarios_financeiro),
                                         hoje_local, hoje_local + timedelta(days=30), hoje_local, anteriores=True)
                faturas_por_obrigacao = {f['lancamento'].LancamentoId: f for f in faturas if f['lancamento']}
                if faturas_por_obrigacao:
                    contas = []
                    for c in proximas_contas:
                        fatura = faturas_por_obrigacao.get(c.LancamentoId)
                        if fatura and not fatura['restante']:
                            continue
                        contas.append(dict(
                            LancamentoId=c.LancamentoId, Descricao=c.Descricao, UsuarioId=c.UsuarioId,
                            CategoriaNome=c.CategoriaNome, DataPagamento=c.DataPagamento,
                            DataVencimento=fatura['vencimento'] if fatura else c.DataVencimento,
                            ValorPendente=fatura['restante'] if fatura else c.ValorPendente,
                        ))
                    proximas_contas = contas
                    proximas_contas.sort(key=lambda c: c['DataVencimento'] or hoje_local)

                saldo_atual = resumo_planejamento['inicial']
                composicao_card = composicao_mensal(
                    cursor, usuarios_financeiro, hoje.date().replace(day=1), saldo_atual,
                )
                fontes = resumo_planejamento['composicao'].get('fontes', [])
                composicao_card['fontes'] = fontes
                saldo_previsto = composicao_card['final']
                rendas_recebidas = dinheiro(financeiro.RendasRecebidas)
                rendas_a_receber = composicao_card['receitas']
                contas_pendentes = composicao_card['despesas']

            if modulo_carreiras:
                perfil_percentual, perfil_itens = _perfil_status(cursor, usuario_id)

            if modulo_life:
                resumo_tarefas = montar_resumo_tarefas(cursor, usuario_id)
                resumo_veiculos = montar_resumo_veiculos(cursor, usuario_id)
                resumo_garantias = montar_resumo_garantias(cursor, usuario_id)

    servicos = [
        {
            "titulo": "Cofre de garantias",
            "texto": "Notas fiscais, prazos de garantia e bens importantes em um so lugar.",
            "icone": "bi-shield-check",
            "url": "garantias.lista",
            "anchor": "",
        },
        {
            "titulo": "Gestor de ve&iacute;culos",
            "texto": "Manuten&ccedil;&otilde;es, documentos e alertas por data ou quilometragem.",
            "icone": "bi-car-front",
            "url": "veiculos.lista",
            "anchor": "",
        },
        {
            "titulo": "Checklist dom&eacute;stico",
            "texto": "Tarefas recorrentes, documentos e lembretes que voltam no m&ecirc;s certo.",
            "icone": "bi-calendar2-check",
            "url": "tarefas.lista",
            "anchor": "",
        },
        {
            "titulo": "Upgrade financeiro",
            "texto": "Relat&oacute;rios, indicadores avan&ccedil;ados e acompanhamento mensal.",
            "icone": "bi-graph-up-arrow",
            "url": "main.index",
            "anchor": "#planos",
        },
        {
            "titulo": "Consultoria de curr&iacute;culo",
            "texto": "Revis&atilde;o de posicionamento profissional, curr&iacute;culo e LinkedIn.",
            "icone": "bi-person-vcard",
            "url": "empresa.contato",
            "anchor": "?servico=curriculo",
        },
        {
            "titulo": "Solicitar suporte",
            "texto": "Abra uma demanda para ajustes, d&uacute;vidas ou desenvolvimento sob medida.",
            "icone": "bi-headset",
            "url": "empresa.contato",
            "anchor": "?servico=suporte",
        },
    ]

    artigos = [
        {
            "titulo": "Como separar finan&ccedil;as pessoais e opera&ccedil;&atilde;o",
            "categoria": "Finan&ccedil;as",
            "tempo": "5 min",
        },
        {
            "titulo": "O que um bom perfil profissional precisa mostrar",
            "categoria": "Carreira",
            "tempo": "4 min",
        },
        {
            "titulo": "Quando trocar planilhas por um portal interno",
            "categoria": "Tecnologia",
            "tempo": "6 min",
        },
    ]

    return render_template(
        'admin/dashboard.html',
        modulo_financeiro=modulo_financeiro,
        modulo_life=modulo_life,
        modulo_carreiras=modulo_carreiras,
        visao_financeira=visao_financeira,
        modo_familia=modo_familia,
        mes_atual=hoje.strftime('%m/%Y'),
        saldo_atual=saldo_atual,
        resumo_planejamento=resumo_planejamento,
        hoje_financeiro=hoje.date(),
        usuario_id=usuario_id,
        saldo_previsto=saldo_previsto,
        composicao_card=composicao_card,
        rendas_recebidas=rendas_recebidas,
        rendas_a_receber=rendas_a_receber,
        contas_pendentes=contas_pendentes,
        proximas_contas=proximas_contas,
        perfil_percentual=perfil_percentual,
        perfil_itens=perfil_itens,
        resumo_tarefas=resumo_tarefas,
        resumo_veiculos=resumo_veiculos,
        resumo_garantias=resumo_garantias,
        carteiras=carteiras,
        resumo_carteiras=resumo_carteiras,
        servicos=servicos,
        artigos=artigos,
    )
