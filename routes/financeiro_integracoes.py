from datetime import datetime
from zoneinfo import ZoneInfo

from services.financeiro.calculos import dinheiro
from services.financeiro.fluxo_caixa import ajustar_caixa as ajustar_caixa
from services.financeiro.fluxo_caixa import bloquear_usuario
from services.financeiro.recorrencias import data_vencimento_assinatura, normalizar_data


def periodo_atual():
    hoje = datetime.now(ZoneInfo('America/Sao_Paulo'))
    return hoje.month, hoje.year


def garantir_categoria_financeira(cursor, usuario_id, nome, cor_hex):
    cursor.execute("""
        SELECT CategoriaId
        FROM FIN_Categorias
        WHERE UsuarioId = ? AND Nome = ?
    """, (usuario_id, nome))
    categoria = cursor.fetchone()

    if categoria:
        return categoria.CategoriaId

    cursor.execute("""
        INSERT INTO FIN_Categorias (UsuarioId, Nome, CorHex)
        OUTPUT INSERTED.CategoriaId
        VALUES (?, ?, ?)
    """, (usuario_id, nome, cor_hex))
    return int(cursor.fetchone()[0])


def criar_lancamento_assinatura(cursor, usuario_id, assinatura, categoria_id, data_vencimento, mes, ano):
    descricao = f"Assinatura - {assinatura.Nome}"
    valor = dinheiro(assinatura.Valor)

    cursor.execute("""
        INSERT INTO FIN_Lancamentos
        (UsuarioId, CategoriaId, Descricao, ValorEstimado, ValorReal,
         DataVencimento, MesReferencia, AnoReferencia, Pago)
        OUTPUT INSERTED.LancamentoId
        VALUES (?, ?, ?, ?, 0, ?, ?, ?, 0)
    """, (usuario_id, categoria_id, descricao, valor, data_vencimento, mes, ano))
    return int(cursor.fetchone()[0])


def sincronizar_assinaturas_periodo(cursor, usuario_id, mes, ano, assinatura_id=None):
    bloquear_usuario(cursor, usuario_id)
    categoria_id = garantir_categoria_financeira(cursor, usuario_id, 'Assinaturas', '#7c3aed')

    params = [usuario_id]
    filtro_assinatura = ''
    if assinatura_id:
        filtro_assinatura = ' AND AssinaturaId = ?'
        params.append(assinatura_id)

    cursor.execute(f"""
        SELECT AssinaturaId, Nome, Valor, Ciclo, DataRenovacao, Ativa
        FROM FIN_Assinaturas
        WHERE UsuarioId = ? AND Ativa = 1{filtro_assinatura}
        ORDER BY Nome ASC
    """, tuple(params))
    assinaturas = cursor.fetchall()

    for assinatura in assinaturas:
        data_vencimento = data_vencimento_assinatura(assinatura.DataRenovacao, assinatura.Ciclo, mes, ano)
        if not data_vencimento:
            continue

        cursor.execute("""
            SELECT M.AssinaturaLancamentoId, M.LancamentoId, L.Pago, L.DataPagamento,
                   ISNULL(M.Ignorado, 0) AS Ignorado
            FROM FIN_AssinaturaLancamentos M WITH (UPDLOCK, HOLDLOCK)
            LEFT JOIN FIN_Lancamentos L
                ON L.LancamentoId = M.LancamentoId AND L.UsuarioId = M.UsuarioId
            WHERE M.UsuarioId = ? AND M.AssinaturaId = ?
              AND M.MesReferencia = ? AND M.AnoReferencia = ?
        """, (usuario_id, assinatura.AssinaturaId, mes, ano))
        vinculo = cursor.fetchone()

        if vinculo and vinculo.Ignorado:
            continue

        if vinculo and vinculo.Pago is not None:
            if not vinculo.Pago and not vinculo.DataPagamento:
                cursor.execute("""
                    UPDATE FIN_Lancamentos
                    SET CategoriaId = ?, Descricao = ?, ValorEstimado = ?, DataVencimento = ?
                    WHERE LancamentoId = ? AND UsuarioId = ? AND Pago = 0 AND DataPagamento IS NULL
                """, (
                    categoria_id,
                    f"Assinatura - {assinatura.Nome}",
                    dinheiro(assinatura.Valor),
                    data_vencimento,
                    vinculo.LancamentoId,
                    usuario_id,
                ))
            continue

        lancamento_id = criar_lancamento_assinatura(
            cursor, usuario_id, assinatura, categoria_id, data_vencimento, mes, ano
        )

        if vinculo:
            cursor.execute("""
                UPDATE FIN_AssinaturaLancamentos
                SET LancamentoId = ?, Ignorado = 0, DataSincronizacao = SYSUTCDATETIME()
                WHERE AssinaturaLancamentoId = ? AND UsuarioId = ?
            """, (lancamento_id, vinculo.AssinaturaLancamentoId, usuario_id))
        else:
            cursor.execute("""
                INSERT INTO FIN_AssinaturaLancamentos
                (UsuarioId, AssinaturaId, LancamentoId, MesReferencia, AnoReferencia)
                VALUES (?, ?, ?, ?, ?)
            """, (usuario_id, assinatura.AssinaturaId, lancamento_id, mes, ano))


def sincronizar_assinatura_primeiro_periodo(cursor, usuario_id, assinatura_id):
    cursor.execute("""
        SELECT DataRenovacao
        FROM FIN_Assinaturas
        WHERE UsuarioId = ? AND AssinaturaId = ? AND Ativa = 1
    """, (usuario_id, assinatura_id))
    assinatura = cursor.fetchone()

    if not assinatura:
        return

    data_renovacao = normalizar_data(assinatura.DataRenovacao)
    if data_renovacao:
        sincronizar_assinaturas_periodo(cursor, usuario_id, data_renovacao.month, data_renovacao.year, assinatura_id)


def remover_lancamentos_assinatura_pendentes(cursor, usuario_id, assinatura_id, remover_mapeamentos_pagos=False):
    bloquear_usuario(cursor, usuario_id)
    cursor.execute("""
        SELECT M.AssinaturaLancamentoId, M.LancamentoId, L.Pago, L.DataPagamento
        FROM FIN_AssinaturaLancamentos M
        LEFT JOIN FIN_Lancamentos L
            ON L.LancamentoId = M.LancamentoId AND L.UsuarioId = M.UsuarioId
        WHERE M.UsuarioId = ? AND M.AssinaturaId = ?
    """, (usuario_id, assinatura_id))
    vinculos = cursor.fetchall()

    for vinculo in vinculos:
        if not vinculo.Pago and not vinculo.DataPagamento:
            cursor.execute("""
                DELETE FROM FIN_Lancamentos
                WHERE LancamentoId = ? AND UsuarioId = ? AND Pago = 0 AND DataPagamento IS NULL
            """, (vinculo.LancamentoId, usuario_id))
            cursor.execute("""
                DELETE FROM FIN_AssinaturaLancamentos
                WHERE AssinaturaLancamentoId = ? AND UsuarioId = ?
            """, (vinculo.AssinaturaLancamentoId, usuario_id))
        elif remover_mapeamentos_pagos:
            cursor.execute("""
                DELETE FROM FIN_AssinaturaLancamentos
                WHERE AssinaturaLancamentoId = ? AND UsuarioId = ?
            """, (vinculo.AssinaturaLancamentoId, usuario_id))
