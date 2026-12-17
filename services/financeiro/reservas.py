from services.financeiro.calculos import ZERO, dinheiro


def obter_reserva(cursor, usuario_id):
    cursor.execute("""
        SELECT ReservaMinima FROM FIN_PreferenciasPlanejamento WHERE UsuarioId = ?
    """, (usuario_id,))
    row = cursor.fetchone()
    return dinheiro(row.ReservaMinima) if row else ZERO


def salvar_reserva(cursor, usuario_id, reserva):
    if not ZERO <= reserva <= dinheiro('9999999999999999.99'):
        raise ValueError('Informe um valor válido para a reserva.')
    cursor.execute("""
        UPDATE FIN_PreferenciasPlanejamento WITH (UPDLOCK, HOLDLOCK)
        SET ReservaMinima = ? WHERE UsuarioId = ?
    """, (reserva, usuario_id))
    if cursor.rowcount == 0:
        cursor.execute("""
            INSERT INTO FIN_PreferenciasPlanejamento (UsuarioId, ReservaMinima) VALUES (?, ?)
        """, (usuario_id, reserva))
