from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal

from helpers.sql import placeholders_sql
from services.financeiro.calculos import ZERO, dinheiro, restante_renda
from services.financeiro.cartoes_dados import ajustar_eventos_cartoes
from services.financeiro.fluxo_caixa import bloquear_usuario, fontes_saldo_disponivel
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
    competencia: date | None = None
    descricao: str = ''
    data_original: date | None = None
    usuario_id: int | None = None
    registro_id: int | None = None
    regra_id: int | None = None
    fonte_regra: str | None = None
    efetivo: bool = False

    @property
    def anterior(self):
        return self.competencia is not None and self.competencia < self.dia.replace(day=1)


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


def _itens(cursor, ids, tabela, colunas, condicao='', outros=()):
    cursor.execute(f"""
        SELECT {colunas} FROM {tabela}
        WHERE UsuarioId IN ({placeholders_sql(ids)}) {condicao}
    """, tuple(ids) + outros)
    return cursor.fetchall()


def pendencias_materializadas(cursor, ids, fim=None, competencia=None):
    """Lê somente o valor ainda aberto. Datas efetivas não são inferidas."""
    periodo = ' AND MesReferencia = ? AND AnoReferencia = ?' if competencia else ''
    params_periodo = (competencia.month, competencia.year) if competencia else ()
    eventos = []
    for tabela, item, regra, campo, tipo, restante, filtro in (
        ('FIN_Rendas', 'RendaId', 'RendaRecorrenteId', 'DataRecebimento', 'receita', 'ValorPrevisto',
         '(ISNULL(ValorReal, 0) <= 0 OR (DataRecebimentoEfetivo IS NOT NULL AND ValorReal < ValorPrevisto))'),
        ('FIN_Lancamentos', 'LancamentoId', 'LancamentoRecorrenteId', 'DataVencimento', 'despesa', 'ValorEstimado',
         'Pago = 0'),
    ):
        efetiva = 'DataRecebimentoEfetivo' if tipo == 'receita' else 'DataPagamento'
        condicao_data = f' AND ({campo} <= ? OR {campo} IS NULL)' if fim else ''
        for row in _itens(
            cursor, ids, tabela,
            f'UsuarioId, {item} AS RegistroId, {regra} AS RegraId, Descricao, '
            f'{restante} AS Estimativa, ValorReal, {campo} AS Prevista, {efetiva} AS Efetiva, '
            'MesReferencia, AnoReferencia',
            f'AND {filtro}{periodo}{condicao_data}', params_periodo + ((fim,) if fim else ()),
        ):
            mes = date(row.AnoReferencia, row.MesReferencia, 1)
            original = normalizar_data(row.Prevista)
            dia = original or mes
            if fim and dia > fim:
                continue
            if tipo == 'receita':
                valor = restante_renda(row.Estimativa, row.ValorReal, row.Efetiva)
            else:
                aplicado = dinheiro(row.ValorReal) if row.Efetiva else ZERO
                valor = -max(dinheiro(row.Estimativa) - aplicado, ZERO)
            if valor:
                eventos.append(Evento(dia, valor, tipo, tabela, mes, row.Descricao or '',
                                      original, row.UsuarioId, row.RegistroId, row.RegraId))
    return eventos


def eventos_efetivos(cursor, ids, inicio, fim):
    eventos = []
    for tabela, item, campo, tipo, sinal in (
        ('FIN_Rendas', 'RendaId', 'DataRecebimentoEfetivo', 'receita', 1),
        ('FIN_Lancamentos', 'LancamentoId', 'DataPagamento', 'despesa', -1),
    ):
        for row in _itens(cursor, ids, tabela,
                          f'UsuarioId, {item} AS RegistroId, Descricao, {campo} AS Dia, '
                          'ValorReal, MesReferencia, AnoReferencia',
                          f'AND {campo} BETWEEN ? AND ? AND ISNULL(ValorReal, 0) <> 0', (inicio, fim)):
            dia = normalizar_data(row.Dia)
            mes = date(row.AnoReferencia, row.MesReferencia, 1)
            eventos.append(Evento(dia, sinal * dinheiro(row.ValorReal), tipo, tabela,
                                  mes, row.Descricao or '', dia, row.UsuarioId, row.RegistroId, efetivo=True))
    return eventos


FONTES_REGRAS = (
    ('FIN_RendasRecorrentes', 'FIN_RendaRecorrenteOcorrencias', 'RendaRecorrenteId',
     'RendaId', 'FIN_Rendas', 'receita', 'ValorPrevisto', data_recebimento_recorrente),
    ('FIN_LancamentosRecorrentes', 'FIN_LancamentoRecorrenteOcorrencias', 'LancamentoRecorrenteId',
     'LancamentoId', 'FIN_Lancamentos', 'despesa', 'ValorEstimado', data_vencimento_recorrente),
    ('FIN_Assinaturas', 'FIN_AssinaturaLancamentos', 'AssinaturaId',
     'LancamentoId', 'FIN_Lancamentos', 'despesa', 'Valor',
     lambda regra, mes, ano: data_vencimento_assinatura(regra.DataRenovacao, regra.Ciclo, mes, ano)),
)


def _vinculos_regra(cursor, ids, vinculos, chave, item, materializados):
    cursor.execute(f"""
        SELECT V.UsuarioId, V.{chave} AS RegraId, V.MesReferencia, V.AnoReferencia, M.{item} AS RegistroId
        FROM {vinculos} V
        LEFT JOIN {materializados} M ON M.{item} = V.{item} AND M.UsuarioId = V.UsuarioId
        WHERE V.UsuarioId IN ({placeholders_sql(ids)})
          AND (V.Ignorado = 1 OR M.{item} IS NOT NULL)
        ORDER BY V.{chave}, V.MesReferencia, V.AnoReferencia
    """, tuple(ids))
    return cursor.fetchall()


def carregar_eventos(cursor, ids, inicio, fim, *, receitas_excluidas=None, duplicados=None):
    """Lê pendências e expande regras sem materializar registros."""
    eventos = []
    corte = inicio.replace(day=1)
    vinculados = {}
    for evento in pendencias_materializadas(cursor, ids, fim=fim):
        programado = replace(evento, dia=max(evento.dia, inicio))
        if evento.tipo == 'receita' and evento.competencia < corte and evento.dia < inicio:
            if receitas_excluidas is not None:
                receitas_excluidas.append(programado)
        else:
            eventos.append(programado)

    for tabela, vinculos, chave, item, materializados, tipo, campo, calcular_data in FONTES_REGRAS:
        regras = _itens(cursor, ids, tabela, '*', 'AND Ativa = 1')
        vinculos_regra = _vinculos_regra(cursor, ids, vinculos, chave, item, materializados)
        existentes = {(r.UsuarioId, r.RegraId, r.MesReferencia, r.AnoReferencia) for r in vinculos_regra}
        _mapear_vinculos(vinculados, vinculos_regra, materializados, tabela)
        if not regras:
            continue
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
                if dia and dia <= fim:
                    valor = dinheiro(getattr(regra, campo))
                    if valor:
                        descricao = getattr(regra, 'Nome' if chave == 'AssinaturaId' else 'Descricao')
                        eventos.append(Evento(max(dia, inicio), valor if tipo == 'receita' else -valor,
                                              tipo, tabela, mes, descricao, dia, regra.UsuarioId,
                                              regra_id=getattr(regra, chave), fonte_regra=tabela))
            if (mes.year, mes.month) == (fim.year, fim.month):
                break
            mes = somar_meses(mes, 1)
    _identificar_origens(eventos, vinculados)
    if receitas_excluidas is not None:
        _identificar_origens(receitas_excluidas, vinculados)
        receitas_excluidas[:] = _sem_duplicados_exatos(receitas_excluidas, duplicados)
    eventos = ajustar_eventos_cartoes(cursor, ids, eventos, inicio, fim, duplicados=duplicados)
    return _sem_duplicados_exatos(eventos, duplicados)


def _mapear_vinculos(mapa, linhas, materializados, tabela):
    for linha in linhas:
        if linha.RegistroId is not None:
            mapa.setdefault((materializados, linha.UsuarioId, linha.RegistroId), (tabela, linha.RegraId))


def _identificar_origens(eventos, mapa):
    for indice, evento in enumerate(eventos):
        if evento.registro_id is None:
            continue
        regra = mapa.get((evento.origem, evento.usuario_id, evento.registro_id))
        if regra:
            eventos[indice] = replace(evento, fonte_regra=regra[0], regra_id=regra[1])
        elif evento.regra_id is not None:
            fonte = 'FIN_RendasRecorrentes' if evento.tipo == 'receita' else 'FIN_LancamentosRecorrentes'
            eventos[indice] = replace(evento, fonte_regra=fonte)


def _sem_duplicados_exatos(eventos, duplicados=None):
    vistos = set()
    distintos = []
    for evento in sorted(eventos, key=lambda e: e.registro_id or 0):
        # Uma ocorrência repetida deve coincidir também em data, valor e descrição.
        if evento.registro_id is not None and evento.regra_id is not None:
            chave = (evento.usuario_id, evento.fonte_regra, evento.regra_id, evento.competencia,
                     evento.data_original, evento.valor, evento.descricao)
            if chave in vistos:
                if duplicados is not None:
                    duplicados.append(evento)
                continue
            vistos.add(chave)
        distintos.append(evento)
    return distintos


def composicao(saldo_inicial, eventos):
    saldo = dinheiro(saldo_inicial)
    receitas, despesas = ZERO, ZERO
    linhas = []
    for evento in sorted(eventos, key=lambda e: (e.dia, e.tipo != 'receita', e.origem,
                                                  e.usuario_id or 0, e.registro_id or e.regra_id or 0)):
        saldo += evento.valor
        if evento.tipo == 'receita':
            receitas += evento.valor
        else:
            despesas -= evento.valor
        linhas.append(dict(evento=evento, saldo=saldo))
    return dict(inicial=dinheiro(saldo_inicial), eventos=linhas, receitas=receitas, despesas=despesas, final=saldo)


def composicao_mensal(cursor, ids, competencia, saldo_inicial):
    eventos = pendencias_materializadas(cursor, ids, competencia=competencia)
    origens = {evento.origem for evento in eventos}
    mapa = {}
    for tabela, vinculos, chave, item, materializados, *_ in FONTES_REGRAS:
        if materializados in origens:
            linhas = _vinculos_regra(cursor, ids, vinculos, chave, item, materializados)
            _mapear_vinculos(mapa, linhas, materializados, tabela)
    _identificar_origens(eventos, mapa)
    duplicados = []
    eventos = ajustar_eventos_cartoes(cursor, ids, eventos, competencia, competencia,
                                      mensal=True, duplicados=duplicados)
    dados = composicao(saldo_inicial, _sem_duplicados_exatos(eventos, duplicados))
    dados['duplicados'] = duplicados
    return dados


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
    eventos = [evento for evento in eventos if inicio <= evento.dia <= fim]
    for evento in eventos:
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
        dias=dias, meses=meses, composicao=composicao(saldo_inicial, eventos),
    )


def comparar_cenarios(cursor, ids, inicio, fim, reserva=ZERO, simulacoes=(), usuarios_saldo=None,
                       incluir_receitas_atrasadas=False, bloquear=True):
    usuarios_saldo = usuarios_saldo or ids
    if bloquear:
        for usuario_id in sorted(set(ids) | set(usuarios_saldo)):
            bloquear_usuario(cursor, usuario_id)
    fontes = fontes_saldo_disponivel(cursor, usuarios_saldo, inicio)
    saldo = sum((fonte['saldo'] for fonte in fontes), ZERO)
    excluidas, duplicados = [], []
    eventos = carregar_eventos(cursor, ids, inicio, fim, receitas_excluidas=excluidas, duplicados=duplicados)
    base = projetar(saldo, eventos, inicio, fim, reserva)
    base['composicao'].update(fontes=fontes, duplicados=duplicados)
    base['receitas_excluidas'] = excluidas
    base['duplicados_excluidos'] = duplicados
    base['despesas_anteriores'] = -sum(
        (e.valor for e in eventos if e.tipo == 'despesa' and e.competencia < inicio.replace(day=1)
         and (e.data_original or e.competencia) < inicio), ZERO,
    )
    simulado = None
    if simulacoes or incluir_receitas_atrasadas:
        ajustes = list(simulacoes) + (excluidas if incluir_receitas_atrasadas else [])
        simulado = projetar(saldo, eventos + ajustes, inicio, fim, reserva)
        simulado['composicao']['fontes'] = fontes
    return base, simulado
