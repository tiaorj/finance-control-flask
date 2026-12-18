import json
from datetime import timezone
from zoneinfo import ZoneInfo

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from database import get_db_cursor
from helpers.modulos import usuario_tem_modulo
from helpers.workspaces import usuarios_visiveis_financeiro
from services.financeiro.calculos import hoje_financeiro
from services.financeiro.cartoes_dados import contexto_cartoes
from services.financeiro.cartoes_simulacao import CartoesSimulacao
from services.financeiro.compras import (
    IMPREVISTOS, MAX_PARCELAS, MAX_PROPOSTAS, PAGAMENTOS, analisar, horizonte, ler_compra,
)
from services.financeiro.projecoes import comparar_cenarios, eventos_efetivos
from services.financeiro.recorrencias import somar_meses
from services.financeiro.reservas import obter_reserva
from services.financeiro.simulacoes_compra import (
    SimulacaoDesatualizada, arquivar_simulacao, carregar_simulacao, criar_simulacao, excluir_simulacao,
    listar_simulacoes, registrar_analise, salvar_simulacao,
)

compras_bp = Blueprint('compras', __name__, url_prefix='/app/financeiro/compras')
CAMPOS = (
    'nome', 'categoria', 'data', 'referencia_pix', 'reserva', 'margem', 'observacoes', 'visao',
    'cobertura_confirmada', 'favorita', 'comparar_datas', 'data_alternativa', 'estimar',
    'tipo_estimativa', 'taxa_fator', 'tipo_imprevisto', 'data_imprevisto', 'valor_imprevisto',
    'meses_imprevisto', 'dias_atraso', 'receita_atrasada',
)
CAMPOS_PROPOSTA = ('fornecedor', 'pagamento', 'modo', 'vista', 'entrada', 'data_entrada',
                   'quantidade', 'valor_parcela', 'primeira', 'total_loja', 'tipo_total',
                   'cartao_id', 'incluida_estimativa', 'vencimento_manual', 'ciclo_tardio')


@compras_bp.before_request
@login_required
def exigir_financeiro():
    if not usuario_tem_modulo('finance'):
        abort(403)


@compras_bp.app_template_filter('data_analise_compra')
def data_analise_compra(valor):
    if not valor:
        return 'Ainda não analisada'
    utc = valor if valor.tzinfo else valor.replace(tzinfo=timezone.utc)
    return utc.astimezone(ZoneInfo('America/Sao_Paulo')).strftime('%d/%m/%Y às %H:%M')


def ler_formulario():
    dados = {campo: request.form.get(campo, '') for campo in CAMPOS}
    bruto = request.form.get('propostas_json', '').strip()
    if len(bruto) > 110_000:
        raise ValueError('As propostas excedem o tamanho permitido.')
    try:
        propostas = json.loads(bruto)
    except (ValueError, RecursionError) as erro:
        raise ValueError('Informe pelo menos uma proposta válida.') from erro
    if not isinstance(propostas, list) or not 1 <= len(propostas) <= MAX_PROPOSTAS:
        raise ValueError(f'Informe de uma a {MAX_PROPOSTAS} propostas.')
    dados['propostas'] = []
    for item in propostas:
        if not isinstance(item, dict):
            raise ValueError('Proposta inválida.')
        proposta = {campo: item.get(campo, '') for campo in CAMPOS_PROPOSTA}
        if not all(isinstance(v, str) and len(v) <= 250 for v in proposta.values()):
            raise ValueError('Confira os campos da proposta.')
        proposta['personalizado'] = item.get('personalizado') is True
        parcelas = item.get('parcelas', [])
        if (not isinstance(parcelas, list) or len(parcelas) > MAX_PARCELAS or
                not all(isinstance(p, dict) and all(isinstance(p.get(c), str) and len(p[c]) <= 32
                           for c in ('data', 'valor')) for p in parcelas)):
            raise ValueError('Cronograma de parcelas inválido.')
        proposta['parcelas'] = [{c: p[c] for c in ('data', 'valor')} for p in parcelas] if proposta['personalizado'] else []
        dados['propostas'].append(proposta)
    return dados


def revisao_enviada(registro):
    if request.form.get('revisao') != str(registro.Revisao):
        raise SimulacaoDesatualizada('A simulação mudou em outra aba. Abra a versão atual e tente novamente.')
    return registro.Revisao


@compras_bp.route('', methods=['GET', 'POST'], strict_slashes=False, defaults={'id': None})
@compras_bp.route('/<int:id>', methods=['GET', 'POST'])
def index(id):
    usuario_id = int(current_user.get_id())
    hoje = hoje_financeiro()
    resultado = compra = fim = None
    with get_db_cursor() as cursor:
        registro = carregar_simulacao(cursor, usuario_id, id) if id is not None else None
        if id is not None and not registro:
            abort(404)
        reserva_padrao = obter_reserva(cursor, usuario_id)
        cartoes = CartoesSimulacao(contexto_cartoes(cursor, [usuario_id]), hoje)
        if registro:
            dados = json.loads(registro.Dados)
        else:
            dados = dict(data=hoje.isoformat(), margem='0', reserva=str(reserva_padrao), favorita='0',
                         visao='familia' if request.args.get('visao') == 'familia' else 'individual',
                         propostas=[{'modo': 'vista', 'pagamento': 'pix', 'tipo_total': 'compra'}])
        post = request.method == 'POST'
        acao = request.form.get('acao') if post else None
        if post and acao not in ('simular', 'salvar', 'recalcular'):
            abort(400)
        if post or (registro and request.args.get('resultado') == '1'):
            try:
                if post:
                    if acao == 'recalcular' and not registro:
                        abort(404)
                    if registro:
                        revisao = revisao_enviada(registro)
                    if acao != 'recalcular':
                        dados = ler_formulario()
                parametros = dict(dados, cobertura_confirmada='') if acao == 'recalcular' else dados
                compra = ler_compra(cartoes.preparar(parametros), hoje, reserva_padrao)
                fim, variantes = horizonte(compra, hoje, cartoes)
                familia = compra.visao == 'familia'
                ids = (usuarios_visiveis_financeiro(cursor, usuario_id) if familia else []) or [usuario_id]
                # O caixa da visão família segue a regra da F2, sempre individual.
                base, _ = comparar_cenarios(cursor, ids, hoje, fim, compra.reserva, usuarios_saldo=[usuario_id])
                efetivos = eventos_efetivos(cursor, ids, hoje.replace(day=1), hoje)
                resultado = analisar(compra, base, hoje, fim, variantes, efetivos, cartoes)
                if acao == 'salvar':
                    dados['nome'] = compra.nome
                    dados['reserva'] = str(compra.reserva)
                    if id is None:
                        id = criar_simulacao(cursor, usuario_id, dados)
                    else:
                        salvar_simulacao(cursor, usuario_id, id, revisao, dados)
                    flash('Simulação salva.', 'success')
                    return redirect(url_for('compras.index', id=id, resultado=1), code=303)
                elif acao == 'recalcular':
                    registrar_analise(cursor, usuario_id, id, revisao)
                    registro = carregar_simulacao(cursor, usuario_id, id)
                    flash('Análise recalculada com o saldo disponível atualizado.', 'success')
            except SimulacaoDesatualizada as erro:
                flash(str(erro), 'warning')
                return redirect(url_for('compras.index', id=id))
            except ValueError as erro:
                flash(str(erro), 'warning')
        salvas = listar_simulacoes(cursor, usuario_id)

    cartoes_ativos = [c['cartao'] for c in cartoes.contextos.values() if c['cartao'].Ativo]
    return render_template(
        'financas/compras.html', dados=dados, salvas=salvas, registro=registro,
        compra=compra, resultado=resultado, hoje=hoje, fim=fim, limite=somar_meses(hoje, 60),
        cartoes=cartoes_ativos, nomes_cartoes={c.CartaoId: c.Nome for c in cartoes_ativos},
        pagamentos=PAGAMENTOS, imprevistos=IMPREVISTOS, max_propostas=MAX_PROPOSTAS, max_parcelas=MAX_PARCELAS,
    )


@compras_bp.post('/<int:id>/gerenciar')
def gerenciar(id):
    usuario_id = int(current_user.get_id())
    destino = url_for('compras.index', id=id)
    try:
        with get_db_cursor() as cursor:
            registro = carregar_simulacao(cursor, usuario_id, id)
            if not registro:
                abort(404)
            acao = request.form.get('acao')
            revisao = revisao_enviada(registro)
            if acao == 'duplicar':
                dados = json.loads(registro.Dados)
                dados['nome'] = ('Cópia de ' + registro.Nome)[:140]
                novo_id = criar_simulacao(cursor, usuario_id, dados, analisada=False)
                destino = url_for('compras.index', id=novo_id)
                flash('Cópia salva com os parâmetros originais.', 'success')
            elif acao in ('arquivar', 'restaurar'):
                arquivar_simulacao(cursor, usuario_id, id, revisao, acao == 'arquivar')
                flash('Simulação arquivada.' if acao == 'arquivar' else 'Simulação restaurada.', 'success')
            elif acao == 'excluir' and request.form.get('confirmar') == '1':
                excluir_simulacao(cursor, usuario_id, id, revisao)
                destino = url_for('compras.index')
                flash('Simulação excluída.', 'success')
            else:
                abort(400)
    except SimulacaoDesatualizada as erro:
        flash(str(erro), 'warning')
    return redirect(destino)
