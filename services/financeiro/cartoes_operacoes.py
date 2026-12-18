"""Gravação da F4. O chamador mantém a transação e o lock do titular."""
from services.financeiro.calculos import ZERO
from services.financeiro.cartoes import competencia, dividir_parcelas
from services.financeiro.cartoes_dados import fatura_do_mes
from services.financeiro.recorrencias import normalizar_data, somar_meses


def garantir_fatura(cursor, contexto, mes, hoje, *, associar=None):
    fatura = fatura_do_mes(contexto, mes, hoje)
    if fatura['ambiguo'] and associar is None:
        raise ValueError('Há mais de um lançamento para este mês. Escolha explicitamente a obrigação.')
    c = fatura['cartao']
    l = fatura['lancamento']
    lancamento_id = associar or (l.LancamentoId if l else None)
    registro = fatura['registro']
    if not registro:
        cursor.execute("""
            INSERT INTO FIN_CartoesFaturas
                (UsuarioId, CartaoId, Competencia, InicioCiclo, Fechamento, Vencimento, EstimativaOriginal, LancamentoId)
            OUTPUT INSERTED.FaturaId
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (c.UsuarioId, c.CartaoId, mes, fatura['inicio'], fatura['fechamento'], fatura['vencimento'],
              fatura['original'], lancamento_id))
        return cursor.fetchone()[0]
    if lancamento_id and not registro.LancamentoId:
        cursor.execute("""
            UPDATE FIN_CartoesFaturas SET LancamentoId = ?
            WHERE UsuarioId = ? AND FaturaId = ? AND LancamentoId IS NULL
        """, (lancamento_id, c.UsuarioId, registro.FaturaId))
    return registro.FaturaId


def garantir_lancamento(cursor, contexto, mes, hoje):
    fatura = fatura_do_mes(contexto, mes, hoje)
    c = fatura['cartao']
    fatura_id = garantir_fatura(cursor, contexto, mes, hoje)
    if fatura['lancamento']:
        return fatura['lancamento'].LancamentoId
    cursor.execute("""
        INSERT INTO FIN_Lancamentos
            (UsuarioId, CategoriaId, LancamentoRecorrenteId, Descricao, ValorEstimado,
             ValorReal, DataVencimento, MesReferencia, AnoReferencia, Pago)
        OUTPUT INSERTED.LancamentoId
        VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?, 0)
    """, (c.UsuarioId, c.CategoriaId, c.RecorrenciaId, f'Fatura · {c.Nome}'[:140], fatura['original'],
          fatura['vencimento'], mes.month, mes.year))
    lancamento_id = cursor.fetchone()[0]
    cursor.execute("""
        UPDATE FIN_CartoesFaturas SET LancamentoId = ?
        WHERE UsuarioId = ? AND FaturaId = ? AND LancamentoId IS NULL
    """, (lancamento_id, c.UsuarioId, fatura_id))
    return lancamento_id


def exigir_aberta(fatura):
    if fatura['ambiguo'] or fatura['ignorada'] or fatura['fechada_flag'] or fatura['oficial'] is not None or fatura['pago'] or (
        fatura['lancamento'] and fatura['lancamento'].Pago
    ):
        raise ValueError(f'A fatura de {fatura["mes"]:%m/%Y} já está fechada, paga, parcial ou requer conciliação.')


def cadastrar_compra(cursor, contexto, hoje, dados):
    c = contexto['cartao']
    valores = dividir_parcelas(dados['total'], dados['quantidade'], dados['padrao'])
    cronograma = [
        (n, somar_meses(dados['primeira'], n - dados['atual']), valor)
        for n, valor in enumerate(valores, 1) if n >= dados['atual']
    ]
    for _, mes, _ in cronograma:
        exigir_aberta(fatura_do_mes(contexto, mes, hoje))
    cursor.execute("""
        INSERT INTO FIN_CartoesCompras
          (UsuarioId, CartaoId, Estabelecimento, Descricao, CategoriaId, DataCompra, ValorOriginal,
           Quantidade, PrimeiraParcela, Incluida, Observacoes)
        OUTPUT INSERTED.CompraId
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (c.UsuarioId, c.CartaoId, dados['estabelecimento'], dados['descricao'], dados['categoria'],
          dados['data'], dados['total'], dados['quantidade'], dados['atual'], dados['incluida'], dados['obs']))
    id = cursor.fetchone()[0]
    for numero, mes, valor in cronograma:
        garantir_fatura(cursor, contexto, mes, hoje)
        cursor.execute("""
            INSERT INTO FIN_CartoesParcelas (UsuarioId, CartaoId, CompraId, Numero, Competencia, Valor)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (c.UsuarioId, c.CartaoId, id, numero, mes, valor))
    return id


def parcelas_da_compra(cursor, cartao, id):
    cursor.execute("""
        SELECT P.Numero, P.Competencia, P.Valor, P.Cancelada, C.Incluida, C.Descricao, C.ValorOriginal
        FROM FIN_CartoesParcelas P JOIN FIN_CartoesCompras C
          ON C.UsuarioId = P.UsuarioId AND C.CompraId = P.CompraId
        WHERE P.UsuarioId = ? AND P.CartaoId = ? AND P.CompraId = ? ORDER BY P.Numero
    """, (cartao.UsuarioId, cartao.CartaoId, id))
    return cursor.fetchall()


def editar_parcela(cursor, contexto, hoje, id, numero, novo_mes, valor):
    c = contexto['cartao']
    anterior = next((p for p in parcelas_da_compra(cursor, c, id) if p.Numero == numero and not p.Cancelada), None)
    if anterior is None:
        raise ValueError('Parcela não encontrada.')
    mes_anterior = normalizar_data(anterior.Competencia)
    for mes in {mes_anterior, novo_mes}:
        fatura = fatura_do_mes(contexto, mes, hoje)
        exigir_aberta(fatura)
        if fatura['vencimento'] < hoje:
            raise ValueError('A edição é permitida apenas para parcelas com vencimento ainda não passado.')
    garantir_fatura(cursor, contexto, novo_mes, hoje)
    cursor.execute("""
        UPDATE FIN_CartoesParcelas SET Competencia = ?, Valor = ?
        WHERE UsuarioId = ? AND CartaoId = ? AND CompraId = ? AND Numero = ? AND Cancelada = 0
    """, (novo_mes, valor, c.UsuarioId, c.CartaoId, id, numero))


def cancelar_compra(cursor, contexto, hoje, id):
    c = contexto['cartao']
    canceladas = 0
    for p in parcelas_da_compra(cursor, c, id):
        if p.Cancelada:
            continue
        fatura = fatura_do_mes(contexto, normalizar_data(p.Competencia), hoje)
        try:
            exigir_aberta(fatura)
        except ValueError:
            continue
        if fatura['vencimento'] >= hoje:
            cursor.execute("""
                UPDATE FIN_CartoesParcelas SET Cancelada = 1
                WHERE UsuarioId = ? AND CartaoId = ? AND CompraId = ? AND Numero = ?
            """, (c.UsuarioId, c.CartaoId, id, p.Numero))
            canceladas += 1
    if not canceladas:
        raise ValueError('Nenhuma parcela futura em aberto para cancelar. Use crédito para estornar valores já faturados.')
    cursor.execute("""
        UPDATE FIN_CartoesCompras SET Cancelada = 1 WHERE UsuarioId = ? AND CartaoId = ? AND CompraId = ?
    """, (c.UsuarioId, c.CartaoId, id))
    return canceladas


def registrar_credito(cursor, contexto, hoje, mes, valor, descricao, compra_id=None):
    c = contexto['cartao']
    exigir_aberta(fatura_do_mes(contexto, mes, hoje))
    if compra_id:
        parcelas = parcelas_da_compra(cursor, c, compra_id)
        if not parcelas:
            raise ValueError('Compra inválida para o estorno.')
        cursor.execute("""
            SELECT SUM(-Valor) FROM FIN_CartoesAjustes WHERE UsuarioId = ? AND CartaoId = ? AND CompraId = ?
        """, (c.UsuarioId, c.CartaoId, compra_id))
        creditado = cursor.fetchone()[0] or ZERO
        if valor + creditado > sum((p.Valor for p in parcelas if not p.Cancelada), ZERO):
            raise ValueError('O estorno ultrapassa o total das parcelas registradas dessa compra.')
    garantir_fatura(cursor, contexto, mes, hoje)
    cursor.execute("""
        INSERT INTO FIN_CartoesAjustes (UsuarioId, CartaoId, Competencia, CompraId, Descricao, Valor, Incluida)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (c.UsuarioId, c.CartaoId, mes, compra_id, descricao, -valor, 0))
