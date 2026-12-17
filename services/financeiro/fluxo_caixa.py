from helpers.sql import placeholders_sql
from services.financeiro.calculos import ZERO, dinheiro


def bloquear_usuario(cursor, usuario_id):
    # Serializa transações financeiras que alteram mais de um saldo ou ocorrência.
    cursor.execute("""
        SELECT UsuarioId FROM Usuarios WITH (UPDLOCK, HOLDLOCK) WHERE UsuarioId = ?
    """, (usuario_id,))
    cursor.fetchone()


def resumo_competencia(cursor, usuarios, mes, ano):
    marcas = placeholders_sql(usuarios)
    periodo = (*usuarios, mes, ano)
    cursor.execute(f"""
        SELECT R.RendasRecebidas, R.RendasAReceber, L.PagasMes, L.ContasPendentes
        FROM (
            SELECT SUM(CASE WHEN ValorReal > 0 THEN ValorReal ELSE 0 END) AS RendasRecebidas,
                   SUM(CASE WHEN (ISNULL(ValorReal, 0) <= 0 OR DataRecebimentoEfetivo IS NOT NULL)
                              AND ValorPrevisto > ISNULL(ValorReal, 0)
                            THEN ValorPrevisto - ISNULL(ValorReal, 0) ELSE 0 END) AS RendasAReceber
            FROM FIN_Rendas
            WHERE UsuarioId IN ({marcas}) AND MesReferencia = ? AND AnoReferencia = ?
        ) R
        CROSS JOIN (
            SELECT SUM(CASE WHEN Pago = 1 OR DataPagamento IS NOT NULL THEN ValorReal ELSE 0 END) AS PagasMes,
                   SUM(CASE WHEN Pago = 0 AND ValorEstimado > RealAplicado
                            THEN ValorEstimado - RealAplicado ELSE 0 END) AS ContasPendentes
            FROM (
                SELECT ValorEstimado, ValorReal, Pago, DataPagamento,
                       CASE WHEN DataPagamento IS NULL THEN 0 ELSE ISNULL(ValorReal, 0) END AS RealAplicado
                FROM FIN_Lancamentos
                WHERE UsuarioId IN ({marcas}) AND MesReferencia = ? AND AnoReferencia = ?
            ) Lancamentos
        ) L
    """, periodo + periodo)
    return cursor.fetchone()


def ultimo_caixa(cursor, usuario_id, mes, ano):
    cursor.execute("""
        SELECT TOP 1 SaldoAtual, MesReferencia, AnoReferencia
        FROM FIN_Caixa
        WHERE UsuarioId = ? AND (AnoReferencia < ? OR (AnoReferencia = ? AND MesReferencia <= ?))
        ORDER BY AnoReferencia DESC, MesReferencia DESC, DataAtualizacao DESC
    """, (usuario_id, ano, ano, mes))
    return cursor.fetchone()


def fontes_saldo_disponivel(cursor, usuario_ids, hoje):
    fontes = []
    for usuario_id in usuario_ids:
        cursor.execute("""
            SELECT CarteiraId, SaldoAtual FROM FIN_Carteiras
            WHERE UsuarioId = ? AND Ativa = 1
            ORDER BY CarteiraId
        """, (usuario_id,))
        carteiras = cursor.fetchall()
        if carteiras:
            fontes.extend(dict(origem='FIN_Carteiras', id=c.CarteiraId, saldo=dinheiro(c.SaldoAtual),
                               usuario_id=usuario_id) for c in carteiras)
        else:
            caixa = ultimo_caixa(cursor, usuario_id, hoje.month, hoje.year)
            if caixa:
                fontes.append(dict(origem='FIN_Caixa', saldo=dinheiro(caixa.SaldoAtual), usuario_id=usuario_id,
                                   competencia=f'{caixa.MesReferencia:02d}/{caixa.AnoReferencia}'))
    return fontes


def saldo_disponivel(cursor, usuario_ids, hoje):
    return sum((fonte['saldo'] for fonte in fontes_saldo_disponivel(cursor, usuario_ids, hoje)), ZERO)


def definir_caixa(cursor, usuario_id, mes, ano, saldo):
    cursor.execute("""
        UPDATE FIN_Caixa WITH (UPDLOCK, HOLDLOCK)
        SET SaldoAtual = ?, DataAtualizacao = GETDATE()
        WHERE UsuarioId = ? AND MesReferencia = ? AND AnoReferencia = ?
    """, (saldo, usuario_id, mes, ano))
    if cursor.rowcount == 0:
        cursor.execute("""
            INSERT INTO FIN_Caixa (UsuarioId, MesReferencia, AnoReferencia, SaldoAtual, DataAtualizacao)
            VALUES (?, ?, ?, ?, GETDATE())
        """, (usuario_id, mes, ano, saldo))


def ajustar_caixa(cursor, usuario_id, mes, ano, delta):
    delta = dinheiro(delta)
    if not delta:
        return

    cursor.execute("""
        UPDATE FIN_Caixa WITH (UPDLOCK, HOLDLOCK)
        SET SaldoAtual = ISNULL(SaldoAtual, 0) + ?, DataAtualizacao = GETDATE()
        WHERE UsuarioId = ? AND MesReferencia = ? AND AnoReferencia = ?
    """, (delta, usuario_id, mes, ano))
    if cursor.rowcount == 0:
        anterior = ultimo_caixa(cursor, usuario_id, mes, ano)
        saldo = dinheiro(anterior.SaldoAtual) if anterior else ZERO
        definir_caixa(cursor, usuario_id, mes, ano, saldo + delta)


def periodo_efetivo(dia, registro):
    if dia:
        return dia.month, dia.year
    return registro.MesReferencia, registro.AnoReferencia


def aplicar_liquidacao(cursor, usuario_id, anterior, nova, hoje, mover, ajustar=ajustar_caixa):
    """Aplica a diferença entre liquidações assinadas (valor, carteira, mês/ano)."""
    carteiras = {}
    caixa = {}
    for sinal, (valor, carteira, periodo) in ((-1, anterior), (1, nova)):
        if not valor:
            continue
        if carteira:
            carteiras[carteira] = carteiras.get(carteira, ZERO) + sinal * valor
        caixa[periodo] = caixa.get(periodo, ZERO) + sinal * valor

    # A posição mais recente reflete também correções feitas em meses anteriores.
    # O delta líquido usa a posição atual registrada antes de ajustar os saldos históricos.
    periodo_atual = hoje.month, hoje.year
    atualizar_atual = any(delta and periodo != periodo_atual for periodo, delta in caixa.items())
    saldo_atual = ZERO
    if atualizar_atual:
        base = ultimo_caixa(cursor, usuario_id, *periodo_atual)
        saldo_atual = dinheiro(base.SaldoAtual) if base else ZERO
        saldo_atual += sum(caixa.values(), ZERO)

    for carteira, delta in sorted(carteiras.items()):
        if delta:
            mover(cursor, usuario_id, carteira, delta)
    for periodo, delta in caixa.items():
        if delta and (periodo != periodo_atual or not atualizar_atual):
            ajustar(cursor, usuario_id, *periodo, delta)
    if atualizar_atual:
        definir_caixa(cursor, usuario_id, *periodo_atual, saldo_atual)
