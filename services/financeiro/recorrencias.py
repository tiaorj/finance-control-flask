import calendar
from datetime import date, datetime


def chave_periodo(mes, ano):
    return ano * 12 + mes


def periodo_por_chave(chave):
    ano, mes_base_zero = divmod(chave - 1, 12)
    return mes_base_zero + 1, ano


def normalizar_data(valor):
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    if isinstance(valor, str) and valor:
        return datetime.strptime(valor[:10], '%Y-%m-%d').date()
    return None


def somar_meses(data_base, meses):
    total_meses = data_base.month - 1 + int(meses or 0)
    ano = data_base.year + total_meses // 12
    mes = total_meses % 12 + 1
    dia = min(data_base.day, calendar.monthrange(ano, mes)[1])
    return date(ano, mes, dia)


def data_fim_por_parcelas(data_inicio, parcela_inicial, parcela_total, intervalo_meses=1):
    if not data_inicio or not parcela_inicial or not parcela_total:
        return None
    meses_ate_ultima = (int(parcela_total) - int(parcela_inicial)) * max(int(intervalo_meses or 1), 1)
    return somar_meses(data_inicio, meses_ate_ultima)


def numero_parcela_recorrente(lancamento_recorrente, mes, ano):
    parcela_total = getattr(lancamento_recorrente, 'ParcelaTotal', None)
    if not parcela_total:
        return None

    data_inicio = normalizar_data(lancamento_recorrente.DataInicio)
    if not data_inicio:
        return None

    periodo_inicio = chave_periodo(data_inicio.month, data_inicio.year)
    periodo_destino = chave_periodo(mes, ano)
    delta_periodos = periodo_destino - periodo_inicio
    intervalo = max(int(lancamento_recorrente.IntervaloMeses or 1), 1)
    if delta_periodos < 0 or delta_periodos % intervalo != 0:
        return None

    parcela_inicial = int(getattr(lancamento_recorrente, 'ParcelaInicial', None) or 1)
    parcela_numero = parcela_inicial + (delta_periodos // intervalo)
    if parcela_numero > int(parcela_total):
        return None
    return parcela_numero


def data_recebimento_recorrente(renda_recorrente, mes, ano):
    data_inicio = normalizar_data(renda_recorrente.DataInicio)
    if not data_inicio:
        return None

    periodo_inicio = chave_periodo(data_inicio.month, data_inicio.year)
    periodo_destino = chave_periodo(mes, ano)
    if periodo_destino < periodo_inicio:
        return None

    intervalo = max(int(renda_recorrente.IntervaloMeses or 1), 1)
    if (periodo_destino - periodo_inicio) % intervalo != 0:
        return None

    dia = min(int(renda_recorrente.DiaRecebimento or data_inicio.day), calendar.monthrange(ano, mes)[1])
    data_ocorrencia = date(ano, mes, dia)
    data_fim = normalizar_data(renda_recorrente.DataFim)
    if data_ocorrencia < data_inicio or (data_fim and data_ocorrencia > data_fim):
        return None

    return data_ocorrencia


def data_vencimento_recorrente(lancamento_recorrente, mes, ano):
    data_inicio = normalizar_data(lancamento_recorrente.DataInicio)
    if not data_inicio:
        return None

    periodo_inicio = chave_periodo(data_inicio.month, data_inicio.year)
    periodo_destino = chave_periodo(mes, ano)
    if periodo_destino < periodo_inicio:
        return None

    intervalo = max(int(lancamento_recorrente.IntervaloMeses or 1), 1)
    if (periodo_destino - periodo_inicio) % intervalo != 0:
        return None

    dia = min(int(lancamento_recorrente.DiaVencimento or data_inicio.day), calendar.monthrange(ano, mes)[1])
    data_ocorrencia = date(ano, mes, dia)
    data_fim = normalizar_data(lancamento_recorrente.DataFim)
    if data_ocorrencia < data_inicio or (data_fim and data_ocorrencia > data_fim):
        return None

    if getattr(lancamento_recorrente, 'ParcelaTotal', None) and numero_parcela_recorrente(lancamento_recorrente, mes, ano) is None:
        return None

    return data_ocorrencia


def data_vencimento_assinatura(data_renovacao, ciclo, mes, ano):
    data_base = normalizar_data(data_renovacao)
    if not data_base:
        return None

    ciclo = (ciclo or 'mensal').lower()
    periodo_base = chave_periodo(data_base.month, data_base.year)
    periodo_destino = chave_periodo(mes, ano)

    if periodo_destino < periodo_base:
        return None

    if ciclo == 'anual' and mes != data_base.month:
        return None

    ultimo_dia = calendar.monthrange(ano, mes)[1]
    return date(ano, mes, min(data_base.day, ultimo_dia))
