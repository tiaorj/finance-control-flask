from datetime import date, timedelta
from decimal import Decimal
import re

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from database import get_db_cursor
from helpers.modulos import usuario_tem_modulo
from helpers.workspaces import usuarios_visiveis_financeiro
from routes.financas import gravar_pagamento, quitar_gasto, selecionar_gasto
from services.financeiro.calculos import ZERO, dinheiro, hoje_financeiro, ler_valor
from services.financeiro.cartoes import calendario, calcular_limite, competencia, dividir_parcelas, opcoes_ciclo
from services.financeiro.cartoes_dados import contexto_cartoes, esquema_cartoes, fatura_do_mes, faturas_periodo
from services.financeiro.cartoes_operacoes import (
    cadastrar_compra, cancelar_compra, editar_parcela, garantir_fatura, garantir_lancamento, registrar_credito,
)
from services.financeiro.compras import classificar
from services.financeiro.fluxo_caixa import bloquear_usuario, resumo_competencia
from services.financeiro.projecoes import Evento, comparar_cenarios, projetar
from services.financeiro.recorrencias import data_vencimento_recorrente, normalizar_data, somar_meses
from services.financeiro.reservas import obter_reserva

cartoes_bp = Blueprint('cartoes', __name__, url_prefix='/app/financeiro/cartoes')


@cartoes_bp.before_request
@login_required
def exigir_financeiro():
    if not usuario_tem_modulo('finance'):
        abort(403)
    with get_db_cursor() as cursor:
        if not esquema_cartoes(cursor):
            abort(503, 'A gestão de cartões requer a migration da F4.')


def usuario():
    return int(current_user.get_id())


def texto(nome, limite, obrigatorio=True):
    valor = request.form.get(nome, '').strip()
    if len(valor) > limite or (obrigatorio and not valor):
        raise ValueError(f'Confira {nome.replace("_", " ")}.')
    return valor


def valor(nome, *, opcional=False, positivo=False):
    bruto = request.form.get(nome, '').strip()
    if opcional and not bruto:
        return None
    if not re.fullmatch(r'(?:[0-9]+(?:\.[0-9]{1,2})?|(?:[0-9]+|[0-9]{1,3}(?:\.[0-9]{3})+),[0-9]{1,2})', bruto):
        raise ValueError(f'Informe um valor válido para {nome.replace("_", " ")}.')
    numero = ler_valor(bruto)
    if numero < ZERO or (positivo and not numero) or numero >= Decimal('10000000000000000'):
        raise ValueError(f'Confira {nome.replace("_", " ")}.')
    return numero


def inteiro(nome, minimo=1, maximo=2147483647, opcional=False):
    bruto = request.form.get(nome, '').strip()
    if opcional and not bruto:
        return None
    if not re.fullmatch(r'[0-9]{1,10}', bruto) or not minimo <= int(bruto) <= maximo:
        raise ValueError(f'Confira {nome.replace("_", " ")}.')
    return int(bruto)


def dia(nome, *, fonte=None, opcional=False):
    bruto = (request.form if fonte is None else fonte).get(nome, '')
    if opcional and not bruto:
        return None
    try:
        return date.fromisoformat(bruto)
    except (ValueError, TypeError) as erro:
        raise ValueError(f'Informe uma data válida para {nome.replace("_", " ")}.') from erro


def mes_parametro(nome='mes', *, fonte=None, padrao=None):
    bruto = (request.form if fonte is None else fonte).get(nome, '')
    if not bruto and padrao:
        return padrao
    try:
        if not re.fullmatch(r'[0-9]{4}-[0-9]{2}', bruto):
            raise ValueError()
        return date.fromisoformat(bruto + '-01')
    except ValueError as erro:
        raise ValueError('Informe uma competência válida.') from erro


def validar_origem(cursor, uid, categoria, carteira=None):
    cursor.execute('SELECT CategoriaId FROM FIN_Categorias WHERE UsuarioId = ? AND CategoriaId = ?', (uid, categoria))
    if not cursor.fetchone():
        raise ValueError('Selecione uma categoria sua.')
    if carteira:
        cursor.execute('SELECT CarteiraId FROM FIN_Carteiras WHERE UsuarioId = ? AND CarteiraId = ? AND Ativa = 1',
                       (uid, carteira))
        if not cursor.fetchone():
            raise ValueError('Selecione uma carteira ativa sua.')


def contexto_proprio(cursor, id):
    c = contexto_cartoes(cursor, [usuario()]).get(id)
    if not c:
        abort(404)
    return c


def opcoes_form(cursor, uid):
    cursor.execute('SELECT CategoriaId, Nome FROM FIN_Categorias WHERE UsuarioId = ? ORDER BY Nome', (uid,))
    categorias = cursor.fetchall()
    cursor.execute('SELECT CarteiraId, Nome FROM FIN_Carteiras WHERE UsuarioId = ? AND Ativa = 1 ORDER BY Nome', (uid,))
    return categorias, cursor.fetchall()


def ciclos_futuros(contexto, hoje, n=12):
    mes = competencia(hoje)
    return [fatura_do_mes(contexto, somar_meses(mes, i), hoje) for i in range(n)]


def obter_compras(cursor, c, hoje):
    cartao = c['cartao']
    cursor.execute("""
        SELECT C.*, P.Numero, P.Competencia, P.Valor, P.Cancelada AS ParcelaCancelada
        FROM FIN_CartoesCompras C JOIN FIN_CartoesParcelas P
          ON P.UsuarioId = C.UsuarioId AND P.CompraId = C.CompraId
        WHERE C.UsuarioId = ? AND C.CartaoId = ?
        ORDER BY C.DataCompra DESC, C.CompraId DESC, P.Numero
    """, (cartao.UsuarioId, cartao.CartaoId))
    compras = {}
    estados = {}
    for p in cursor.fetchall():
        mes = normalizar_data(p.Competencia)
        if mes not in estados:
            estados[mes] = fatura_do_mes(c, mes, hoje)
        f = estados[mes]
        compra = compras.setdefault(p.CompraId, dict(dados=p, parcelas=[], abertas=[], saldo=ZERO, terminando=ZERO))
        compra['parcelas'].append((p, mes, f))
        if not p.ParcelaCancelada and f['status'] != 'Paga':
            compra['abertas'].append((p, f['vencimento']))
            compra['saldo'] += dinheiro(p.Valor)
    for compra in compras.values():
        if compra['abertas']:
            ultima, data = max(compra['abertas'], key=lambda par: (par[1], par[0].Numero))
            compra['fim'] = data
            compra['atual'] = min(p.Numero for p, _ in compra['abertas'])
            if hoje <= data <= hoje + timedelta(days=90):
                compra['terminando'] = dinheiro(ultima.Valor)
    return list(compras.values())


@cartoes_bp.get('')
def index():
    uid, hoje = usuario(), hoje_financeiro()
    mes = competencia(hoje)
    familia = request.args.get('visao') == 'familia'
    with get_db_cursor() as cursor:
        ids = usuarios_visiveis_financeiro(cursor, uid) if familia else [uid]
        contextos = contexto_cartoes(cursor, ids)
        cards, faturas, terminando = [], [], []
        for c in contextos.values():
            cartao = c['cartao']
            previstas = ciclos_futuros(c, hoje)
            atual = previstas[0]
            limite = calcular_limite(cartao.Limite,
                                     faturas_periodo({cartao.CartaoId: c}, mes, somar_meses(mes, 60), hoje, True),
                                     cartao.DisponivelInformado, normalizar_data(cartao.DataLimite))
            melhores_dias = (f['fechamento'] + timedelta(days=1) for f in previstas)
            melhor_dia = next((dia for dia in melhores_dias if dia >= hoje), None)
            cards.append(dict(cartao=cartao, fatura=atual, limite=limite, melhor_dia=melhor_dia))
            faturas.extend(previstas)
            terminando.extend((compra, cartao) for compra in obter_compras(cursor, c, hoje) if compra['terminando'])
        renda = resumo_competencia(cursor, ids, mes.month, mes.year)
    atual = sum((f['total'] for f in faturas if f['mes'] == mes), ZERO)
    receitas = dinheiro(renda.RendasRecebidas) + dinheiro(renda.RendasAReceber)
    grafico = dict(meses=[somar_meses(mes, i).strftime('%m/%Y') for i in range(12)],
                  valores=[float(sum((f['restante'] for f in faturas if f['mes'] == somar_meses(mes, i)), ZERO))
                           for i in range(12)])
    return render_template('financas/cartoes.html', cards=cards, faturas=faturas, uid=uid,
                           familia=familia, atual=atual, receitas=receitas, hoje=hoje,
                           comprometimento=dinheiro(atual*100/receitas) if receitas else None,
                           proximas=sum((f['restante'] for f in faturas if f['mes'] > mes), ZERO),
                           conhecido=sum((c['limite']['comprometido'] for c in cards), ZERO),
                           terminando=terminando, grafico=grafico)


@cartoes_bp.route('/novo', methods=['GET', 'POST'])
@cartoes_bp.route('/<int:id>/editar', methods=['GET', 'POST'])
def editar(id=None):
    uid, hoje = usuario(), hoje_financeiro()
    previa = None
    with get_db_cursor() as cursor:
        c = contexto_proprio(cursor, id)['cartao'] if id else None
        categorias, carteiras = opcoes_form(cursor, uid)
        cursor.execute("""
            SELECT R.*, K.Nome AS Categoria, C.CartaoId AS CartaoVinculado
            FROM FIN_LancamentosRecorrentes R
            LEFT JOIN FIN_Categorias K ON K.UsuarioId = R.UsuarioId AND K.CategoriaId = R.CategoriaId
            LEFT JOIN FIN_Cartoes C ON C.RecorrenciaId = R.LancamentoRecorrenteId
            WHERE R.UsuarioId = ? ORDER BY R.Descricao
        """, (uid,))
        regras = cursor.fetchall()
        if request.method == 'POST':
            try:
                bloquear_usuario(cursor, uid)
                nome, instituicao = texto('nome', 100), texto('instituicao', 100)
                cor = texto('cor', 7)
                digitos = texto('digitos', 4, False)
                if not re.fullmatch(r'#[A-Fa-f0-9]{6}', cor) or (digitos and not re.fullmatch(r'[0-9]{4}', digitos)):
                    raise ValueError('Use uma cor hexadecimal e informe apenas os últimos quatro dígitos.')
                data_limite = dia('data_limite', opcional=True)
                disponivel = valor('disponivel', opcional=True)
                if (data_limite is None) != (disponivel is None) or (data_limite and data_limite > hoje):
                    raise ValueError('Informe o limite disponível e uma data de referência até hoje.')
                categoria, carteira = inteiro('categoria'), inteiro('carteira', opcional=True)
                validar_origem(cursor, uid, categoria, carteira)
                fecha, vence = inteiro('fechamento', 1, 31), inteiro('vencimento', 1, 31)
                estimativa = valor('estimativa')
                dados = (nome, instituicao, texto('bandeira', 40, False) or None, digitos or None, cor,
                         valor('limite', positivo=True), fecha, vence, estimativa, categoria, carteira,
                         int(request.form.get('ativo') == '1'), texto('observacoes', 1000, False), disponivel, data_limite)
                if c:
                    cursor.execute("""
                        UPDATE FIN_Cartoes SET Nome=?, Instituicao=?, Bandeira=?, UltimosDigitos=?, Cor=?,
                          Limite=?, DiaFechamento=?, DiaVencimento=?, Estimativa=?, CategoriaId=?, CarteiraId=?,
                          Ativo=?, Observacoes=?, DisponivelInformado=?, DataLimite=?
                        WHERE UsuarioId=? AND CartaoId=?
                    """, (*dados, uid, id))
                    if estimativa != dinheiro(c.Estimativa):
                        cursor.execute("""
                            UPDATE FIN_LancamentosRecorrentes SET ValorEstimado=?, DataAtualizacao=SYSUTCDATETIME()
                            WHERE UsuarioId=? AND LancamentoRecorrenteId=?
                        """, (estimativa, uid, c.RecorrenciaId))
                    return redirect(url_for('cartoes.detalhe', id=id))
                regra_id = inteiro('recorrencia', opcional=True)
                regra = next((r for r in regras if r.LancamentoRecorrenteId == regra_id), None)
                if regra_id:
                    cursor.execute("SELECT CartaoId FROM FIN_Cartoes WHERE RecorrenciaId=? AND UsuarioId=?", (regra_id, uid))
                    if not regra or cursor.fetchone():
                        raise ValueError('Escolha uma recorrência sua ainda sem cartão.')
                    dados = (*dados[:8], dinheiro(regra.ValorEstimado), *dados[9:])
                if request.form.get('confirmar') != '1':
                    previa = dict(regra=regra, estimativa=dados[8],
                                  ciclos=[calendario(somar_meses(competencia(hoje), i), fecha, vence)
                                          for i in range(3)])
                    if regra and regra.Ativa:
                        meses = (somar_meses(competencia(hoje), i) for i in range(60))
                        ocorrencias = (data_vencimento_recorrente(regra, m.month, m.year) for m in meses)
                        previa['ocorrencias'] = [d for d in ocorrencias if d and d >= hoje][:3]
                    if regra:
                        cursor.execute("""
                            SELECT TOP 6 L.LancamentoId, L.Descricao, L.MesReferencia, L.AnoReferencia,
                                   L.DataVencimento, L.ValorEstimado, L.ValorReal, L.Pago, L.DataPagamento
                            FROM FIN_Lancamentos L
                            WHERE L.UsuarioId=? AND (
                                L.LancamentoRecorrenteId=? OR EXISTS (
                                    SELECT 1 FROM FIN_LancamentoRecorrenteOcorrencias O
                                    WHERE O.UsuarioId=L.UsuarioId AND O.LancamentoId=L.LancamentoId
                                      AND O.LancamentoRecorrenteId=?
                                )
                            )
                            ORDER BY L.AnoReferencia DESC, L.MesReferencia DESC, L.LancamentoId DESC
                        """, (uid, regra_id, regra_id))
                        previa['lancamentos'] = cursor.fetchall()
                else:
                    if not regra_id:
                        cursor.execute("""
                            INSERT INTO FIN_LancamentosRecorrentes
                              (UsuarioId, CategoriaId, Descricao, ValorEstimado, DiaVencimento,
                               Periodicidade, IntervaloMeses, DataInicio, Ativa)
                            OUTPUT INSERTED.LancamentoRecorrenteId
                            VALUES (?, ?, ?, ?, ?, 'mensal', 1, ?, 1)
                        """, (uid, categoria, f'Fatura · {nome}', estimativa, vence, competencia(hoje)))
                        regra_id = cursor.fetchone()[0]
                    cursor.execute("""
                        INSERT INTO FIN_Cartoes
                          (Nome, Instituicao, Bandeira, UltimosDigitos, Cor, Limite, DiaFechamento,
                           DiaVencimento, Estimativa, CategoriaId, CarteiraId, Ativo, Observacoes,
                           DisponivelInformado, DataLimite, UsuarioId, RecorrenciaId, Inicio)
                        OUTPUT INSERTED.CartaoId
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (*dados, uid, regra_id, competencia(hoje)))
                    return redirect(url_for('cartoes.detalhe', id=cursor.fetchone()[0]))
            except ValueError as erro:
                flash(str(erro), 'warning')
    return render_template('financas/cartao_form.html', cartao=c, categorias=categorias,
                           carteiras=carteiras, regras=regras, previa=previa, hoje=hoje)


@cartoes_bp.get('/<int:id>')
def detalhe(id):
    hoje = hoje_financeiro()
    try:
        mes = mes_parametro(fonte=request.args, padrao=competencia(hoje))
        if not somar_meses(competencia(hoje), -600) <= mes <= somar_meses(competencia(hoje), 60):
            raise ValueError('Competência fora do intervalo disponível.')
    except ValueError as erro:
        flash(str(erro), 'warning')
        return redirect(url_for('cartoes.detalhe', id=id))
    with get_db_cursor() as cursor:
        c = contexto_proprio(cursor, id)
        f = fatura_do_mes(c, mes, hoje)
        compras = obter_compras(cursor, c, hoje)
        categorias, carteiras = opcoes_form(cursor, usuario())
        cursor.execute("""
            SELECT LancamentoId, Descricao, ValorEstimado, Pago FROM FIN_Lancamentos
            WHERE UsuarioId=? AND MesReferencia=? AND AnoReferencia=? ORDER BY LancamentoId
        """, (usuario(), mes.month, mes.year))
        candidatos = cursor.fetchall()
    return render_template('financas/cartao_detalhe.html', cartao=c['cartao'], f=f, hoje=hoje, mes=mes,
                           compras=compras, categorias=categorias, carteiras=carteiras, candidatos=candidatos,
                           anterior=somar_meses(mes, -1), proximo=somar_meses(mes, 1))


@cartoes_bp.post('/<int:id>/fatura')
def fatura(id):
    uid, hoje = usuario(), hoje_financeiro()
    mes = competencia(hoje)
    try:
        mes = mes_parametro()
        if not somar_meses(competencia(hoje), -600) <= mes <= somar_meses(competencia(hoje), 60):
            raise ValueError('Competência fora do intervalo disponível.')
        with get_db_cursor() as cursor:
            bloquear_usuario(cursor, uid)
            c = contexto_proprio(cursor, id)
            f = fatura_do_mes(c, mes, hoje)
            acao = request.form.get('acao')
            if acao == 'associar':
                associar_fatura(cursor, c, f, inteiro('lancamento'), hoje)
            elif acao == 'atualizar':
                atualizar_fatura(cursor, c, f, hoje)
            elif acao in ('pagar', 'parcial', 'estornar'):
                pagar_fatura(cursor, c, f, acao, hoje)
            else:
                abort(400)
        flash('Fatura atualizada.', 'success')
    except ValueError as erro:
        flash(str(erro), 'warning')
    if request.form.get('retorno') == 'dashboard':
        return redirect(url_for('financas.dashboard', mes=mes.month, ano=mes.year))
    return redirect(url_for('cartoes.detalhe', id=id, mes=mes.strftime('%Y-%m')))


def associar_fatura(cursor, contexto, f, lancamento_id, hoje):
    uid = contexto['cartao'].UsuarioId
    mes = f['mes']
    if f['lancamento']:
        raise ValueError('A fatura já tem um lançamento vinculado.')
    cursor.execute("""
        SELECT L.LancamentoId, L.LancamentoRecorrenteId, L.ValorEstimado, L.DataVencimento FROM FIN_Lancamentos L
        WHERE L.UsuarioId=? AND L.LancamentoId=? AND L.MesReferencia=? AND L.AnoReferencia=?
        AND NOT EXISTS (SELECT 1 FROM FIN_CartoesFaturas F WHERE F.LancamentoId=L.LancamentoId)
        AND NOT EXISTS (SELECT 1 FROM FIN_AssinaturaLancamentos A WHERE A.UsuarioId=L.UsuarioId AND A.LancamentoId=L.LancamentoId)
        AND NOT EXISTS (SELECT 1 FROM FIN_LancamentoRecorrenteOcorrencias O WHERE O.UsuarioId=L.UsuarioId
                         AND O.LancamentoId=L.LancamentoId AND O.LancamentoRecorrenteId<>?)
    """, (uid, lancamento_id, mes.month, mes.year, contexto['cartao'].RecorrenciaId))
    l = cursor.fetchone()
    if not l or (l.LancamentoRecorrenteId and l.LancamentoRecorrenteId != contexto['cartao'].RecorrenciaId):
        raise ValueError('Selecione uma obrigação sua e deste mês sem outro vínculo.')
    fatura_id = garantir_fatura(cursor, contexto, mes, hoje, associar=lancamento_id)
    if not f['registro']:
        vence = normalizar_data(l.DataVencimento) or f['vencimento']
        fecha = min(f['fechamento'], vence - timedelta(days=1))
        cursor.execute("""
            UPDATE FIN_CartoesFaturas SET EstimativaOriginal=?, InicioCiclo=?, Fechamento=?, Vencimento=?
            WHERE UsuarioId=? AND FaturaId=?
        """, (l.ValorEstimado, min(f['inicio'], fecha), fecha, vence, uid, fatura_id))


def atualizar_fatura(cursor, contexto, f, hoje):
    if f['status'] == 'Paga' or f['pago']:
        raise ValueError('Estorne a baixa antes de alterar uma fatura com pagamento.')
    if f['fechada_flag'] and request.form.get('confirmar') != '1':
        raise ValueError('Confirme a alteração da fatura fechada.')
    estimativa, oficial = valor('estimativa', opcional=True), valor('oficial', opcional=True)
    inicio, fecha, vence = dia('inicio'), dia('fechamento'), dia('vencimento')
    if not inicio <= fecha < vence or not competencia(vence) == f['mes']:
        raise ValueError('O início, o fechamento e o vencimento devem estar em ordem. O vencimento deve cair na competência.')
    fechada = request.form.get('fechada') == '1'
    if fechada and oficial is None:
        raise ValueError('Informe o total oficial para fechar a fatura.')
    fatura_id = garantir_fatura(cursor, contexto, f['mes'], hoje)
    cursor.execute("""
        UPDATE FIN_CartoesFaturas SET InicioCiclo=?, Fechamento=?, Vencimento=?, EstimativaAtual=?,
          TotalOficial=?, DatasConfirmadas=?, Fechada=?, Detalhada=?
        WHERE UsuarioId=? AND FaturaId=?
    """, (inicio, fecha, vence, estimativa, oficial, int(request.form.get('datas_confirmadas') == '1'),
          int(fechada), int(request.form.get('detalhada') == '1'), contexto['cartao'].UsuarioId, fatura_id))


def pagar_fatura(cursor, contexto, f, acao, hoje):
    uid = contexto['cartao'].UsuarioId
    if acao == 'estornar' and not f['lancamento']:
        raise ValueError('A fatura ainda não tem pagamento para estornar.')
    if acao == 'pagar' and not f['restante']:
        return
    carteira = inteiro('carteira', opcional=True)
    data_pagamento = dia('data_pagamento') if acao != 'estornar' else None
    if data_pagamento and data_pagamento > hoje:
        raise ValueError('A data efetiva não pode ser futura.')
    parcial = valor('valor', positivo=True) if acao == 'parcial' else ZERO
    if acao == 'parcial' and not f['pago'] < parcial < f['total']:
        raise ValueError('Informe o novo total pago, maior que o já pago e menor que o total da fatura.')
    id = garantir_lancamento(cursor, contexto, f['mes'], hoje)
    gasto = selecionar_gasto(cursor, id, uid)
    if acao == 'pagar':
        quitar_gasto(cursor, id, uid, gasto, carteira, data_pagamento.isoformat())
    else:
        gravar_pagamento(cursor, id, uid, gasto, parcial, False, carteira or gasto.CarteiraId,
                         data_pagamento.isoformat() if data_pagamento else None)


@cartoes_bp.post('/<int:id>/compras')
def compras(id):
    uid, hoje = usuario(), hoje_financeiro()
    try:
        with get_db_cursor() as cursor:
            bloquear_usuario(cursor, uid)
            c = contexto_proprio(cursor, id)
            acao = request.form.get('acao')
            if acao == 'cadastrar':
                if not c['cartao'].Ativo:
                    raise ValueError('Ative o cartão antes de cadastrar uma compra.')
                data = dia('data_compra')
                quantidade = inteiro('quantidade', 1, 60)
                atual = inteiro('parcela_atual', 1, quantidade)
                padrao = valor('parcela', opcional=True, positivo=True)
                if data > hoje or data.year < hoje.year - 50:
                    raise ValueError('Informe uma data de compra passada ou igual a hoje.')
                ciclos = {mes: fatura_do_mes(c, mes, hoje) for mes in c['faturas']}
                primeira = mes_parametro('primeira', padrao=opcoes_ciclo(c['cartao'], data, ciclos)[0][0])
                limite = somar_meses(competencia(hoje), 60 - (quantidade-atual))
                if not competencia(data) <= primeira <= limite:
                    raise ValueError('Escolha a primeira fatura a partir da data da compra e dentro do horizonte de cinco anos.')
                categoria = inteiro('categoria')
                validar_origem(cursor, uid, categoria)
                cadastrar_compra(cursor, c, hoje, dict(
                    total=valor('total', positivo=True), quantidade=quantidade, padrao=padrao, primeira=primeira,
                    atual=atual, estabelecimento=texto('estabelecimento', 120), descricao=texto('descricao', 160),
                    categoria=categoria, data=data, incluida=int(request.form.get('incluida') == '1'),
                    obs=texto('observacoes', 1000, False),
                ))
            elif acao == 'parcela':
                mes = mes_parametro()
                if not competencia(hoje) <= mes <= somar_meses(competencia(hoje), 60):
                    raise ValueError('Nova competência fora do horizonte.')
                editar_parcela(cursor, c, hoje, inteiro('compra'), inteiro('numero', 1, 60), mes,
                               valor('valor', positivo=True))
            elif acao == 'cancelar' and request.form.get('confirmar') == '1':
                cancelar_compra(cursor, c, hoje, inteiro('compra'))
            elif acao == 'credito':
                mes = mes_parametro()
                if not competencia(hoje) <= mes <= somar_meses(competencia(hoje), 60):
                    raise ValueError('Competência do crédito fora do horizonte.')
                registrar_credito(cursor, c, hoje, mes, valor('valor', positivo=True), texto('descricao', 160),
                                  inteiro('compra', opcional=True))
            else:
                abort(400)
        flash('Detalhamento atualizado.', 'success')
    except ValueError as erro:
        flash(str(erro), 'warning')
    return redirect(url_for('cartoes.detalhe', id=id))


@cartoes_bp.route('/melhor', methods=['GET', 'POST'])
def melhor():
    uid, hoje = usuario(), hoje_financeiro()
    resultado = []
    compra = None
    base = None
    fim = None
    if request.method == 'POST':
        try:
            compra, total, quantidade = dia('data_compra'), valor('valor', positivo=True), inteiro('quantidade', 1, 60)
            if not hoje <= compra <= somar_meses(hoje, 60):
                raise ValueError('Informe uma data de compra futura dentro do horizonte de cinco anos.')
            parcelas = dividir_parcelas(total, quantidade)
            with get_db_cursor() as cursor:
                contextos = contexto_cartoes(cursor, [uid])
                candidatos = []
                for c in contextos.values():
                    cartao = c['cartao']
                    if not cartao.Ativo:
                        continue
                    ciclos = {mes: fatura_do_mes(c, mes, hoje) for mes in c['faturas']}
                    opcoes = opcoes_ciclo(cartao, compra, ciclos)
                    limite = calcular_limite(
                        cartao.Limite, faturas_periodo({cartao.CartaoId: c}, competencia(hoje),
                                                       somar_meses(competencia(hoje), 60), hoje, True),
                        cartao.DisponivelInformado, normalizar_data(cartao.DataLimite),
                    )
                    for mes, fecha, _ in opcoes:
                        previstas = [fatura_do_mes(c, somar_meses(mes, i), hoje) for i in range(quantidade)]
                        if previstas[-1]['vencimento'] > somar_meses(hoje, 60):
                            continue
                        candidatos.append((cartao, previstas, fecha, limite, len(opcoes) > 1))
                if not candidatos:
                    raise ValueError('Nenhum cronograma de cartão ativo cabe no horizonte escolhido.')
                fim = max(c[1][-1]['vencimento'] for c in candidatos)
                reserva = obter_reserva(cursor, uid)
                base, _ = comparar_cenarios(cursor, [uid], hoje, fim, reserva)
                eventos_base = [l['evento'] for l in base['composicao']['eventos']]
                from services.financeiro.compras import cobertura
                from services.financeiro.projecoes import eventos_efetivos
                qualidade = cobertura(base, eventos_efetivos(cursor, [uid], competencia(hoje), hoje),
                                      base['composicao']['fontes'], False)
                for cartao, previstas, fecha, limite, incerto in candidatos:
                    eventos = [Evento(f['vencimento'], -v, 'despesa', 'Simulação de cartão', f['mes'],
                                      f'Parcela {i} · {cartao.Nome}', f['vencimento'])
                               for i, (f, v) in enumerate(zip(previstas, parcelas), 1)]
                    simulacao = projetar(base['inicial'], eventos_base + eventos, hoje, fim, reserva)
                    simulacao['composicao']['fontes'] = base['composicao']['fontes']
                    risco = classificar(simulacao, reserva, ZERO, qualidade['faltas'], qualidade['saldo_conhecido'])
                    limite_conhecido = limite['informado'] if limite['informado'] is not None else limite['estimado']
                    excede = total > limite_conhecido
                    if excede and risco['estado'] == 'verde':
                        risco.update(estado='amarelo', rotulo='Exige atenção', cor='warning')
                    primeiro = previstas[0]
                    resultado.append(dict(cartao=cartao, mes=primeiro['mes'], vencimento=primeiro['vencimento'],
                                          prazo=(primeiro['vencimento'] - compra).days, fecha=fecha, incerto=incerto,
                                          impacto=parcelas[0], total_fatura=primeiro['total']+parcelas[0],
                                          limite=limite, excede=excede, risco=risco, simulacao=simulacao))
        except ValueError as erro:
            flash(str(erro), 'warning')
    destaques = {}
    if resultado:
        destaques = {
            'prazo': max(range(len(resultado)), key=lambda i: resultado[i]['prazo']),
            'impacto': min(range(len(resultado)), key=lambda i: resultado[i]['total_fatura']),
            'reserva': max(range(len(resultado)), key=lambda i: resultado[i]['simulacao']['margem']),
        }
    return render_template('financas/cartoes_melhor.html', resultados=resultado, hoje=hoje, compra=compra,
                           base=base, fim=fim, destaques=destaques)
