"""Leitura das faturas e identidade da obrigação financeira."""
from collections import defaultdict
from datetime import date, timedelta
from types import SimpleNamespace

from helpers.sql import placeholders_sql
from services.financeiro.calculos import ZERO, dinheiro
from services.financeiro.cartoes import calendario, competencia, compor_fatura
from services.financeiro.recorrencias import data_vencimento_recorrente, normalizar_data, somar_meses


def esquema_cartoes(cursor):
    cursor.execute("SELECT OBJECT_ID('dbo.FIN_Cartoes', 'U')")
    row = cursor.fetchone()
    return bool(row and isinstance(row[0], int) and row[0])


def _linhas(cursor, ids, consulta):
    cursor.execute(consulta.format(ids=placeholders_sql(ids)), tuple(ids))
    return cursor.fetchall()


def listar_cartoes(cursor, ids):
    if not ids or not esquema_cartoes(cursor):
        return []
    return _linhas(cursor, ids, """
        SELECT C.*, R.Ativa AS RegraAtiva, R.DataInicio AS InicioRegra, R.DataFim AS FimRegra,
               R.DiaVencimento AS DiaRegra, R.IntervaloMeses, R.ParcelaInicial, R.ParcelaTotal,
               R.ValorEstimado AS ValorRegra
        FROM FIN_Cartoes C JOIN FIN_LancamentosRecorrentes R
          ON R.LancamentoRecorrenteId = C.RecorrenciaId AND R.UsuarioId = C.UsuarioId
        WHERE C.UsuarioId IN ({ids}) ORDER BY C.Ativo DESC, C.Nome, C.CartaoId
    """)


def _recorrencia_no_mes(cartao, mes):
    regra = SimpleNamespace(DataInicio=cartao.InicioRegra, DataFim=cartao.FimRegra,
                            DiaVencimento=cartao.DiaRegra, IntervaloMeses=cartao.IntervaloMeses,
                            ParcelaInicial=cartao.ParcelaInicial, ParcelaTotal=cartao.ParcelaTotal)
    return cartao.RegraAtiva and data_vencimento_recorrente(regra, mes.month, mes.year)


def contexto_cartoes(cursor, ids):
    cartoes = listar_cartoes(cursor, ids)
    if not cartoes:
        return {}
    contexto = {c.CartaoId: dict(cartao=c, faturas={}, componentes=defaultdict(list),
                                diretos=defaultdict(list), ocorrencias={}, lancamentos={}) for c in cartoes}
    por_regra = {(c.UsuarioId, c.RecorrenciaId): contexto[c.CartaoId] for c in cartoes}
    for f in _linhas(cursor, ids, """
        SELECT F.* FROM FIN_CartoesFaturas F WHERE F.UsuarioId IN ({ids})
    """):
        if f.CartaoId in contexto:
            contexto[f.CartaoId]['faturas'][normalizar_data(f.Competencia)] = f
    for o in _linhas(cursor, ids, """
        SELECT O.UsuarioId, O.LancamentoRecorrenteId, O.MesReferencia, O.AnoReferencia,
               O.Ignorado, O.LancamentoId
        FROM FIN_LancamentoRecorrenteOcorrencias O JOIN FIN_Cartoes C
          ON C.UsuarioId = O.UsuarioId AND C.RecorrenciaId = O.LancamentoRecorrenteId
        WHERE O.UsuarioId IN ({ids})
    """):
        por_regra[o.UsuarioId, o.LancamentoRecorrenteId]['ocorrencias'][date(o.AnoReferencia, o.MesReferencia, 1)] = o

    for l in _linhas(cursor, ids, """
        SELECT L.LancamentoId, L.UsuarioId, L.LancamentoRecorrenteId, L.Descricao, L.ValorEstimado, L.ValorReal,
               L.Pago, L.CarteiraId, L.DataVencimento, L.DataPagamento, L.MesReferencia, L.AnoReferencia,
               C.CartaoId AS CartaoVinculado
        FROM FIN_Lancamentos L JOIN FIN_Cartoes C ON C.UsuarioId = L.UsuarioId
        WHERE L.UsuarioId IN ({ids}) AND (
            L.LancamentoRecorrenteId = C.RecorrenciaId
            OR EXISTS (SELECT 1 FROM FIN_CartoesFaturas F WHERE F.UsuarioId = C.UsuarioId
                         AND F.CartaoId = C.CartaoId AND F.LancamentoId = L.LancamentoId)
            OR EXISTS (SELECT 1 FROM FIN_LancamentoRecorrenteOcorrencias O WHERE O.UsuarioId = C.UsuarioId
                         AND O.LancamentoRecorrenteId = C.RecorrenciaId AND O.LancamentoId = L.LancamentoId)
        ) ORDER BY L.LancamentoId
    """):
        c = contexto[l.CartaoVinculado]
        c['lancamentos'][l.LancamentoId] = l
        if l.LancamentoRecorrenteId == c['cartao'].RecorrenciaId:
            c['diretos'][date(l.AnoReferencia, l.MesReferencia, 1)].append(l)
    for p in _linhas(cursor, ids, """
        SELECT CartaoId, Competencia, Valor, Incluida, Descricao, Numero, CompraId, OrigemId
        FROM (
            SELECT P.UsuarioId, P.CartaoId, P.Competencia, P.Valor, C.Incluida, C.Descricao, P.Numero,
                   P.CompraId, P.CompraId AS OrigemId
            FROM FIN_CartoesParcelas P JOIN FIN_CartoesCompras C
              ON C.UsuarioId = P.UsuarioId AND C.CompraId = P.CompraId
            WHERE P.Cancelada = 0
            UNION ALL
            SELECT A.UsuarioId, A.CartaoId, A.Competencia, A.Valor, A.Incluida, A.Descricao, NULL, A.CompraId, A.AjusteId
            FROM FIN_CartoesAjustes A
        ) Componentes WHERE UsuarioId IN ({ids}) ORDER BY Competencia, CompraId, Numero
    """):
        if p.CartaoId in contexto:
            contexto[p.CartaoId]['componentes'][normalizar_data(p.Competencia)].append(
                dict(valor=p.Valor, incluida=p.Incluida, descricao=p.Descricao, numero=p.Numero,
                     compra_id=p.CompraId, id=p.OrigemId,
                     origem=f'Parcela {p.Numero} da compra' if p.Numero else 'Crédito em fatura')
            )
    return contexto


def fatura_do_mes(contexto, mes, hoje):
    cartao = contexto['cartao']
    registro = contexto['faturas'].get(mes)
    ocorrencia = contexto['ocorrencias'].get(mes)
    l = contexto['lancamentos'].get(registro.LancamentoId) if registro else None
    l = l or (contexto['lancamentos'].get(ocorrencia.LancamentoId) if ocorrencia else None)
    diretos = contexto['diretos'].get(mes, [])
    ambiguo = len(diretos) > 1 and l is None
    if not l and len(diretos) == 1:
        l = diretos[0]
    inicio, fechamento, vencimento = calendario(mes, cartao.DiaFechamento, cartao.DiaVencimento)
    vigente_regra = _recorrencia_no_mes(cartao, mes)
    data_lancamento = normalizar_data(l.DataVencimento) if l else vigente_regra
    if data_lancamento:
        vencimento = data_lancamento
        fechamento = min(fechamento, vencimento - timedelta(days=1))
        inicio = min(inicio, fechamento)
    componentes = contexto['componentes'].get(mes, [])
    base = dinheiro(l.ValorEstimado if l else cartao.ValorRegra if vigente_regra else ZERO)
    if registro:
        inicio, fechamento, vencimento = (normalizar_data(registro.InicioCiclo), normalizar_data(registro.Fechamento),
                                            normalizar_data(registro.Vencimento))
        original = dinheiro(registro.EstimativaOriginal)
        vigente = dinheiro(registro.EstimativaAtual) if registro.EstimativaAtual is not None else (
            base if l or vigente_regra else original
        )
    else:
        original = vigente = base
    dados = compor_fatura(original, vigente, componentes, registro.TotalOficial if registro else None,
                          real=l.ValorReal if l else ZERO, quitada=bool(l and l.Pago),
                          data_pagamento=normalizar_data(l.DataPagamento) if l else None,
                          hoje=hoje, vencimento=vencimento, inicio=inicio, fechada=bool(registro and registro.Fechada))
    if ambiguo:
        dados.update(status='Vínculo ambíguo', cor='warning')
    ignorada = bool(ocorrencia and ocorrencia.Ignorado and not l and not registro)
    if ignorada:
        dados.update(status='Ignorada', cor='secondary', total=ZERO, restante=ZERO)
    return dict(dados, cartao=cartao, registro=registro, mes=mes, inicio=inicio, fechamento=fechamento,
                vencimento=vencimento, lancamento=l, componentes=componentes, ambiguo=ambiguo,
                fechada_flag=bool(registro and registro.Fechada), ignorada=ignorada)


def faturas_periodo(contexto, inicio, fim, hoje, anteriores=False):
    periodos = set()
    mes = competencia(inicio)
    while mes <= fim:
        periodos.add(mes)
        if mes == competencia(fim):
            break
        mes = somar_meses(mes, 1)
    resultado = []
    for c in contexto.values():
        chaves = periodos
        if anteriores:
            extras = set(c['faturas']) | set(c['diretos']) | set(c['ocorrencias'])
            chaves = chaves | {mes for mes in extras if mes < inicio}
        for mes in sorted(chaves):
            if (mes >= competencia(normalizar_data(c['cartao'].Inicio)) or mes in c['faturas']
                    or mes in c['diretos'] or mes in c['ocorrencias']):
                resultado.append(fatura_do_mes(c, mes, hoje))
    return resultado


def ajustar_eventos_cartoes(cursor, ids, eventos, inicio, fim, *, mensal=False, duplicados=None):
    """Substitui a obrigação vinculada antes de agrupar o fluxo. O detalhamento não vira evento."""
    from services.financeiro.projecoes import Evento

    contexto = contexto_cartoes(cursor, ids)
    if not contexto:
        return eventos
    hoje = inicio
    faturas = faturas_periodo(contexto, inicio, fim, hoje, anteriores=not mensal)
    ids_substituidos = set()
    ciclos_substituidos = set()
    ids_duplicados = set()
    novos = []

    for f in faturas:
        c, mes, l = f['cartao'], f['mes'], f['lancamento']
        if f['ambiguo']:
            continue
        if l:
            ids_substituidos.add((c.UsuarioId, l.LancamentoId))
            # Duplicatas exatas da mesma recorrência continuam consolidadas após uma baixa parcial ou total.
            for outro in contexto[c.CartaoId]['diretos'].get(mes, ()):
                if (outro.LancamentoId != l.LancamentoId and not outro.Pago and not outro.DataPagamento
                        and not outro.ValorReal and outro.DataVencimento == l.DataVencimento
                        and outro.ValorEstimado == l.ValorEstimado and outro.Descricao == l.Descricao):
                    ids_duplicados.add((c.UsuarioId, outro.LancamentoId))
        ciclos_substituidos.add((c.UsuarioId, c.RecorrenciaId, mes))
        if f['ignorada'] or not f['restante'] or (not mensal and f['vencimento'] > fim):
            continue
        if not mensal and mes < competencia(inicio) and not (l or f['registro'] or f['componentes']):
            continue
        dia = f['vencimento'] if mensal else max(f['vencimento'], inicio)
        novos.append(Evento(dia, -f['restante'], 'despesa', 'FIN_CartoesFaturas', mes,
                            f'Fatura · {c.Nome}', f['vencimento'], c.UsuarioId,
                            l.LancamentoId if l else None, c.CartaoId, 'FIN_Cartoes'))
    preservados = []
    for e in eventos:
        if e.origem == 'FIN_Lancamentos':
            chave = (e.usuario_id, e.registro_id)
            if chave in ids_substituidos:
                continue
            if chave in ids_duplicados:
                if duplicados is not None:
                    duplicados.append(e)
                continue
        if (e.registro_id is None and e.fonte_regra == 'FIN_LancamentosRecorrentes'
                and (e.usuario_id, e.regra_id, e.competencia) in ciclos_substituidos):
            continue
        preservados.append(e)
    return preservados + novos


def fatura_vinculada(cursor, usuario_id, lancamento_id, mes, hoje):
    if not esquema_cartoes(cursor):
        return None
    for c in contexto_cartoes(cursor, [usuario_id]).values():
        if lancamento_id in c['lancamentos']:
            registro = next((f for f in c['faturas'].values() if f.LancamentoId == lancamento_id), None)
            ciclo = normalizar_data(registro.Competencia) if registro else mes
            fatura = fatura_do_mes(c, ciclo, hoje)
            if fatura['lancamento'] and fatura['lancamento'].LancamentoId == lancamento_id:
                return fatura
    return None
