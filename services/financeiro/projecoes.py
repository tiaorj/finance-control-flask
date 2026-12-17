from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from helpers.sql import placeholders_sql
from services.financeiro.calculos import ZERO, dinheiro, restante_renda
from services.financeiro.fluxo_caixa import bloquear_usuario, saldo_disponivel
from services.financeiro.recorrencias import (
    data_recebimento_recorrente, data_vencimento_assinatura, data_vencimento_recorrente,
    normalizar_data, somar_meses,
)


@dataclass(frozen=True)
class Evento:
    dia: date
    valor: Decimal
    tipo: str  # receita ou despesa; valor positivo para entrada, negativo para saída
    origem: str


PRAZOS = {'30': '30 dias', '60': '60 dias', '90': '90 dias', '6m': '6 meses',
          '12m': '12 meses', 'custom': 'Personalizado'}


def fim_projecao(hoje, prazo, data_final=None):
    if prazo in {'30', '60', '90'}:
        return hoje + timedelta(days=int(prazo))
    if prazo in {'6m', '12m'}:
        return somar_meses(hoje, int(prazo[:-1]))
    if prazo == 'custom' and data_final and hoje <= data_final <= somar_meses(hoje, 60):
        return data_final
    raise ValueError('Informe uma data final entre hoje e cinco anos a partir de hoje.')


def _data_prevista(data, mes, ano):
    return normalizar_data(data) or date(ano, mes, 1)


def _itens(cursor, ids, tabela, colunas, condicao='', outros=()):
    cursor.execute(f"""
        SELECT {colunas} FROM {tabela}
        WHERE UsuarioId IN ({placeholders_sql(ids)}) {condicao}
    """, tuple(ids) + outros)
    return cursor.fetchall()


def carregar_eventos(cursor, ids, inicio, fim):
    """Lê pendências existentes e expande regras sem materializar lançamentos."""
    eventos = []

    def adicionar(dia, valor, tipo, origem):
        if valor and dia <= fim:
            eventos.append(Evento(max(dia, inicio), valor, tipo, origem))

    for renda in _itens(
        cursor, ids, 'FIN_Rendas',
        'ValorPrevisto, ValorReal, DataRecebimento, DataRecebimentoEfetivo, MesReferencia, AnoReferencia',
        'AND (ISNULL(ValorReal, 0) <= 0 OR (DataRecebimentoEfetivo IS NOT NULL AND ValorReal < ValorPrevisto))'
        ' AND (DataRecebimento <= ? OR DataRecebimento IS NULL)', (fim,),
    ):
        adicionar(_data_prevista(renda.DataRecebimento, renda.MesReferencia, renda.AnoReferencia),
                  restante_renda(renda.ValorPrevisto, renda.ValorReal, renda.DataRecebimentoEfetivo),
                  'receita', 'materializado')

    for gasto in _itens(
        cursor, ids, 'FIN_Lancamentos',
        'ValorEstimado, ValorReal, DataVencimento, DataPagamento, MesReferencia, AnoReferencia',
        'AND Pago = 0 AND (DataVencimento <= ? OR DataVencimento IS NULL)', (fim,),
    ):
        pago = dinheiro(gasto.ValorReal) if gasto.DataPagamento else ZERO
        adicionar(_data_prevista(gasto.DataVencimento, gasto.MesReferencia, gasto.AnoReferencia),
                  -max(dinheiro(gasto.ValorEstimado) - pago, ZERO), 'despesa', 'materializado')

    fontes = (
        ('FIN_RendasRecorrentes', 'FIN_RendaRecorrenteOcorrencias', 'RendaRecorrenteId',
         'RendaId', 'FIN_Rendas', 'receita', 'ValorPrevisto', data_recebimento_recorrente),
        ('FIN_LancamentosRecorrentes', 'FIN_LancamentoRecorrenteOcorrencias', 'LancamentoRecorrenteId',
         'LancamentoId', 'FIN_Lancamentos', 'despesa', 'ValorEstimado', data_vencimento_recorrente),
        ('FIN_Assinaturas', 'FIN_AssinaturaLancamentos', 'AssinaturaId',
         'LancamentoId', 'FIN_Lancamentos', 'despesa', 'Valor',
         lambda regra, mes, ano: data_vencimento_assinatura(regra.DataRenovacao, regra.Ciclo, mes, ano)),
    )
    for tabela, vinculos, chave, item, materializados, tipo, campo, calcular_data in fontes:
        regras = _itens(cursor, ids, tabela, '*', 'AND Ativa = 1')
        if not regras:
            continue
        cursor.execute(f"""
            SELECT V.UsuarioId, V.{chave} AS RegraId, V.MesReferencia, V.AnoReferencia
            FROM {vinculos} V
            LEFT JOIN {materializados} M ON M.{item} = V.{item} AND M.UsuarioId = V.UsuarioId
            WHERE V.UsuarioId IN ({placeholders_sql(ids)})
              AND V.AnoReferencia BETWEEN ? AND ?
              AND (V.Ignorado = 1 OR M.{item} IS NOT NULL)
        """, tuple(ids) + (inicio.year, fim.year))
        existentes = {(r.UsuarioId, r.RegraId, r.MesReferencia, r.AnoReferencia) for r in cursor.fetchall()}
        if chave != 'AssinaturaId':
            for row in _itens(
                cursor, ids, materializados, f'UsuarioId, {chave} AS RegraId, MesReferencia, AnoReferencia',
                f'AND {chave} IS NOT NULL AND AnoReferencia BETWEEN ? AND ?', (inicio.year, fim.year),
            ):
                existentes.add((row.UsuarioId, row.RegraId, row.MesReferencia, row.AnoReferencia))

        mes = inicio.replace(day=1)
        while mes <= fim:
            for regra in regras:
                if (regra.UsuarioId, getattr(regra, chave), mes.month, mes.year) in existentes:
                    continue
                dia = calcular_data(regra, mes.month, mes.year)
                if dia:
                    valor = dinheiro(getattr(regra, campo))
                    adicionar(dia, valor if tipo == 'receita' else -valor, tipo, tabela)
            if (mes.year, mes.month) == (fim.year, fim.month):
                break
            mes = somar_meses(mes, 1)
    return eventos


def situacao(saldo, reserva):
    if saldo < ZERO:
        return 'Negativo', 'danger'
    if saldo < reserva:
        return 'Abaixo da reserva', 'warning'
    return 'Na reserva ou acima', 'success'


def projetar(saldo_inicial, eventos, inicio, fim, reserva=ZERO):
    saldo = dinheiro(saldo_inicial)
    reserva = dinheiro(reserva)
    agrupados = defaultdict(lambda: {'receita': ZERO, 'despesa': ZERO})
    for evento in eventos:
        if inicio <= evento.dia <= fim:
            agrupados[evento.dia][evento.tipo] += evento.valor
    minimo, data_minimo = saldo, inicio
    abaixo = inicio if saldo < reserva else None
    negativo = inicio if saldo < ZERO else None
    dias = []
    meses = []
    for deslocamento in range((fim - inicio).days + 1):
        dia = inicio + timedelta(days=deslocamento)
        entradas = agrupados[dia]['receita']
        saidas = -agrupados[dia]['despesa']
        chave = dia.replace(day=1)
        if not meses or meses[-1]['mes'] != chave:
            meses.append(dict(mes=chave, inicial=saldo, receitas=ZERO, despesas=ZERO, minimo=saldo))
        mensal = meses[-1]
        mensal['receitas'] += entradas
        mensal['despesas'] += saidas
        saldo += entradas - saidas
        mensal.update(final=saldo, minimo=min(mensal['minimo'], saldo), reserva=reserva, margem=saldo-reserva)
        dias.append(dict(data=dia, saldo=saldo, entradas=entradas, saidas=saidas))
        if saldo < minimo:
            minimo, data_minimo = saldo, dia
        if abaixo is None and saldo < reserva:
            abaixo = dia
        if negativo is None and saldo < ZERO:
            negativo = dia
    for mes in meses:
        mes['situacao'], mes['cor'] = situacao(mes['minimo'], reserva)
    receitas = sum((mes['receitas'] for mes in meses), ZERO)
    despesas = sum((mes['despesas'] for mes in meses), ZERO)
    return dict(
        inicial=dinheiro(saldo_inicial), final=saldo, reserva=reserva, minimo=minimo, data_minimo=data_minimo,
        margem=minimo-reserva, disponivel=max(minimo-reserva, ZERO), primeiro_abaixo=abaixo,
        primeiro_negativo=negativo, comprometimento=dinheiro(max(despesas, ZERO)*100/receitas) if receitas > ZERO else None,
        dias=dias, meses=meses,
    )


def comparar_cenarios(cursor, ids, inicio, fim, reserva=ZERO, simulacoes=(), usuarios_saldo=None):
    # Mantém o saldo e as pendências na mesma versão enquanto baixas acontecem.
    for usuario_id in sorted(set(ids) | set(usuarios_saldo or [])):
        bloquear_usuario(cursor, usuario_id)
    saldo = saldo_disponivel(cursor, usuarios_saldo or ids, inicio)
    eventos = carregar_eventos(cursor, ids, inicio, fim)
    base = projetar(saldo, eventos, inicio, fim, reserva)
    simulado = projetar(saldo, eventos + list(simulacoes), inicio, fim, reserva) if simulacoes else None
    return base, simulado
