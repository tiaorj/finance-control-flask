"""Calendário, composição híbrida e limite, sem acesso ao banco."""
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal

from services.financeiro.calculos import CENTAVO, ZERO, dinheiro
from services.financeiro.recorrencias import somar_meses


def competencia(dia):
    return dia.replace(day=1)


def dia_mes(mes, dia):
    return mes.replace(day=min(dia, monthrange(mes.year, mes.month)[1]))


def calendario(mes, fechamento, vencimento):
    """A competência é o mês de vencimento. Dias iguais fecham no mês anterior."""
    mes = competencia(mes)

    def datas_do(mes_vencimento):
        vence = dia_mes(mes_vencimento, vencimento)
        mes_fecha = somar_meses(mes_vencimento, -1) if fechamento >= vencimento else mes_vencimento
        fecha = min(dia_mes(mes_fecha, fechamento), vence - timedelta(days=1))
        return fecha, vence

    anterior, _ = datas_do(somar_meses(mes, -1))
    fecha, vence = datas_do(mes)
    return anterior + timedelta(days=1), fecha, vence


def opcoes_ciclo(cartao, dia, ciclos):
    candidatos = []
    for i in range(4):
        mes = somar_meses(competencia(dia), i)
        _, fechamento, vencimento = calendario(mes, cartao.DiaFechamento, cartao.DiaVencimento)
        atual = ciclos.get(mes)
        if atual:
            fechamento, vencimento = atual['fechamento'], atual['vencimento']
        candidatos.append((mes, fechamento, vencimento))
    candidatos.sort(key=lambda item: (item[1], item[0]))
    proximo = next(i for i, item in enumerate(candidatos) if item[1] >= dia)
    opcoes = [candidatos[proximo]]
    if (proximo and candidatos[proximo - 1][2] >= dia
            and (dia - candidatos[proximo - 1][1]).days <= 2):
        opcoes.insert(0, candidatos[proximo - 1])
    elif (candidatos[proximo][1] - dia).days <= 2:
        opcoes.append(candidatos[proximo + 1])
    return opcoes


def compor_fatura(original, vigente, componentes=(), oficial=None, real=ZERO, quitada=False,
                 data_pagamento=None, hoje=None, vencimento=None, inicio=None, fechada=False):
    original, estimativa = dinheiro(original), dinheiro(vigente)
    incluido = sum((dinheiro(p['valor']) for p in componentes if p['incluida']), ZERO)
    incremental = sum((dinheiro(p['valor']) for p in componentes if not p['incluida']), ZERO)
    conhecido = incluido + incremental
    projetado = max(max(estimativa, incluido) + incremental, ZERO)
    oficial = dinheiro(oficial) if oficial is not None else None
    total = oficial if oficial is not None else projetado
    pago = dinheiro(real) if quitada or data_pagamento else ZERO
    # Uma baixa legada completa quita a obrigação mesmo com desconto.
    restante = ZERO if quitada else max(total - pago, ZERO)
    if quitada or (pago and not restante):
        status, cor = 'Paga', 'success'
    elif restante and hoje and vencimento and vencimento < hoje:
        status, cor = 'Vencida', 'danger'
    elif pago:
        status, cor = 'Parcialmente paga', 'warning'
    elif fechada:
        status, cor = 'Fechada', 'primary'
    elif hoje and inicio and inicio <= hoje:
        status, cor = 'Aberta', 'info'
    else:
        status, cor = 'Prevista', 'secondary'
    diferenca = oficial - original if oficial is not None else None
    return dict(original=original, estimativa=estimativa, incluido=incluido, incremental=incremental,
                conhecido=conhecido, nao_detalhado=max(total - conhecido, ZERO),
                divergencia=max(conhecido - total, ZERO) if oficial is not None else ZERO,
                excesso=max(conhecido - estimativa, ZERO), oficial=oficial, total=total, pago=pago,
                restante=restante, status=status, cor=cor, pagamento=data_pagamento, diferenca=diferenca,
                percentual=dinheiro(diferenca * 100 / original) if diferenca is not None and original else None)


def dividir_parcelas(total, quantidade, padrao=None):
    total = dinheiro(total)
    if not 1 <= quantidade <= 60 or total < CENTAVO * quantidade:
        raise ValueError('Informe de 1 a 60 parcelas positivas compatíveis com o valor total.')
    if padrao is None:
        partes, extra = divmod(int(total / CENTAVO), quantidade)
        return tuple(CENTAVO * (partes + (i < extra)) for i in range(quantidade))
    padrao = dinheiro(padrao)
    ultima = total - padrao * (quantidade - 1)
    if padrao <= ZERO or ultima <= ZERO:
        raise ValueError('Os valores informados deixariam uma parcela sem saldo.')
    return (padrao,) * (quantidade - 1) + (ultima,)


def calcular_limite(limite, faturas, informado=None, data=None):
    comprometido = sum((min(max(f['conhecido'] - f['pago'], ZERO), f['restante']) for f in faturas), ZERO)
    estimado = max(dinheiro(limite) - comprometido, ZERO)
    return dict(total=dinheiro(limite), comprometido=comprometido, estimado=estimado,
                percentual=dinheiro(comprometido * 100 / limite) if limite else ZERO,
                informado=dinheiro(informado) if informado is not None else None, data=data,
                diferenca=dinheiro(informado) - estimado if informado is not None else None)
