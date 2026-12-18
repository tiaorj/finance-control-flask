"""Persistência do documento de simulação, sempre no escopo do proprietário."""
import json


class SimulacaoDesatualizada(ValueError):
    pass


def listar_simulacoes(cursor, usuario_id):
    cursor.execute("""
        SELECT SimulacaoCompraId, Nome, Arquivada, AnalisadaEm, Revisao
        FROM FIN_SimulacoesCompra
        WHERE UsuarioId = ?
        ORDER BY Arquivada, AtualizadaEm DESC, SimulacaoCompraId DESC
    """, (usuario_id,))
    return cursor.fetchall()


def carregar_simulacao(cursor, usuario_id, id):
    cursor.execute("""
        SELECT SimulacaoCompraId, Nome, Dados, Arquivada, AnalisadaEm, Revisao
        FROM FIN_SimulacoesCompra WHERE SimulacaoCompraId = ? AND UsuarioId = ?
    """, (id, usuario_id))
    return cursor.fetchone()


def criar_simulacao(cursor, usuario_id, dados, analisada=True):
    cursor.execute("""
        INSERT INTO FIN_SimulacoesCompra (UsuarioId, Nome, Dados, AnalisadaEm)
        OUTPUT INSERTED.SimulacaoCompraId
        VALUES (?, ?, ?, CASE WHEN ? = 1 THEN SYSUTCDATETIME() ELSE NULL END)
    """, (usuario_id, dados['nome'], json.dumps(dados, ensure_ascii=False), int(analisada)))
    return cursor.fetchone()[0]


def _verificar_revisao(cursor):
    if cursor.rowcount != 1:
        raise SimulacaoDesatualizada('A simulação mudou em outra aba. Abra a versão atual e tente novamente.')


def salvar_simulacao(cursor, usuario_id, id, revisao, dados):
    cursor.execute("""
        UPDATE FIN_SimulacoesCompra
        SET Nome = ?, Dados = ?, AnalisadaEm = SYSUTCDATETIME(),
            AtualizadaEm = SYSUTCDATETIME(), Revisao = Revisao + 1
        WHERE SimulacaoCompraId = ? AND UsuarioId = ? AND Revisao = ? AND Arquivada = 0
    """, (dados['nome'], json.dumps(dados, ensure_ascii=False), id, usuario_id, revisao))
    _verificar_revisao(cursor)


def registrar_analise(cursor, usuario_id, id, revisao):
    cursor.execute("""
        UPDATE FIN_SimulacoesCompra
        SET AnalisadaEm = SYSUTCDATETIME()
        WHERE SimulacaoCompraId = ? AND UsuarioId = ? AND Revisao = ?
    """, (id, usuario_id, revisao))
    _verificar_revisao(cursor)


def arquivar_simulacao(cursor, usuario_id, id, revisao, arquivada):
    cursor.execute("""
        UPDATE FIN_SimulacoesCompra
        SET Arquivada = ?, Revisao = Revisao + 1, AtualizadaEm = SYSUTCDATETIME()
        WHERE SimulacaoCompraId = ? AND UsuarioId = ? AND Revisao = ?
    """, (int(arquivada), id, usuario_id, revisao))
    _verificar_revisao(cursor)


def excluir_simulacao(cursor, usuario_id, id, revisao):
    cursor.execute("""
        DELETE FROM FIN_SimulacoesCompra
        WHERE SimulacaoCompraId = ? AND UsuarioId = ? AND Revisao = ?
    """, (id, usuario_id, revisao))
    _verificar_revisao(cursor)
