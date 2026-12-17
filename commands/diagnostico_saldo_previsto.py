"""Diagnóstico somente leitura em banco explícito do SQL Server LocalDB."""
import argparse
from calendar import monthrange
from collections import Counter
from dataclasses import asdict
from datetime import date
import json
import re

from helpers.sql import placeholders_sql
from helpers.workspaces import usuarios_visiveis_financeiro
from services.financeiro.calculos import ZERO
from services.financeiro.fluxo_caixa import fontes_saldo_disponivel
from services.financeiro.projecoes import (
    comparar_cenarios, composicao_mensal, eventos_efetivos, pendencias_materializadas,
)


def diagnosticar(cursor, usuario_id, ano, mes, corte, familia=False):
    inicio = date(ano, mes, 1)
    fim = date(ano, mes, monthrange(ano, mes)[1])
    ids = usuarios_visiveis_financeiro(cursor, usuario_id) if familia else [usuario_id]
    fontes = fontes_saldo_disponivel(cursor, [usuario_id], corte)
    saldo = sum((item['saldo'] for item in fontes), ZERO)
    mensal = composicao_mensal(cursor, ids, inicio, saldo)
    pendencias = pendencias_materializadas(cursor, ids)
    anteriores = [e for e in pendencias if e.competencia < inicio]
    efetivos = eventos_efetivos(cursor, ids, inicio, min(corte, fim)) if inicio <= corte else []
    marcas = placeholders_sql(ids)
    cursor.execute(f"""
        SELECT 'FIN_Rendas' AS Origem, RendaId AS RegistroId, UsuarioId, Descricao,
               MesReferencia, AnoReferencia, ValorReal
        FROM FIN_Rendas WHERE UsuarioId IN ({marcas}) AND DataRecebimentoEfetivo IS NULL
          AND ValorReal > 0 AND (AnoReferencia < ? OR (AnoReferencia = ? AND MesReferencia <= ?))
        UNION ALL
        SELECT 'FIN_Lancamentos', LancamentoId, UsuarioId, Descricao, MesReferencia, AnoReferencia, -ValorReal
        FROM FIN_Lancamentos WHERE UsuarioId IN ({marcas}) AND DataPagamento IS NULL AND Pago = 1
          AND ISNULL(ValorReal, 0) <> 0 AND (AnoReferencia < ? OR (AnoReferencia = ? AND MesReferencia <= ?))
    """, (tuple(ids) + (ano, ano, mes)) * 2)
    historico_sem_data = [dict(origem=r.Origem, registro=r.RegistroId, usuario=r.UsuarioId,
                               descricao=r.Descricao, competencia=date(r.AnoReferencia, r.MesReferencia, 1),
                               valor=r.ValorReal) for r in cursor.fetchall()]
    resultado = dict(
        data_corte=corte, competencia=inicio, usuarios_visiveis=ids, fontes_saldo=fontes,
        mensal=mensal, pendencias_anteriores=anteriores, eventos_efetivos=efetivos,
        historico_sem_data=historico_sem_data,
    )
    if corte <= fim:
        original, com_atrasadas = comparar_cenarios(
            cursor, ids, corte, fim, usuarios_saldo=[usuario_id],
            incluir_receitas_atrasadas=True, bloquear=False,
        )
        materializados = [l['evento'] for l in original['composicao']['eventos']]
        materializados += original['receitas_excluidas'] + original['duplicados_excluidos']
        contagem = Counter(
            (e.usuario_id, e.fonte_regra, e.regra_id, e.competencia) for e in materializados
            if e.registro_id is not None and e.regra_id is not None
        )
        saldo_modelo_anterior = com_atrasadas['final'] + sum(
            (e.valor for e in original['duplicados_excluidos']), ZERO,
        )
        resultado.update(
            projecao=original['composicao'],
            receitas_atrasadas_excluidas=original['receitas_excluidas'],
            despesas_anteriores_no_risco=original['despesas_anteriores'],
            projecao_menos_mensal=original['final'] - mensal['final'],
            saldo_com_receitas_atrasadas=com_atrasadas['final'],
            duplicados_excluidos=original['duplicados_excluidos'],
            saldo_modelo_anterior=saldo_modelo_anterior,
            modelo_anterior_menos_mensal=saldo_modelo_anterior - mensal['final'],
            ocorrencias_para_revisar=[
                dict(usuario=chave[0], origem=chave[1], regra=chave[2], competencia=chave[3], quantidade=n)
                for chave, n in contagem.items() if n > 1
            ],
        )
    return resultado


def _serializar(objeto):
    if hasattr(objeto, '__dataclass_fields__'):
        return asdict(objeto)
    return str(objeto)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--banco', required=True, help='Nome da cópia de testes no MSSQLLocalDB')
    parser.add_argument('--usuario', required=True, type=int)
    parser.add_argument('--ano', required=True, type=int)
    parser.add_argument('--mes', required=True, type=int, choices=range(1, 13))
    parser.add_argument('--data-corte', required=True, type=date.fromisoformat)
    parser.add_argument('--familia', action='store_true')
    args = parser.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9_-]+', args.banco):
        parser.error('Informe um nome de banco local com letras, números, hífen ou sublinhado.')
    if not 1 <= args.ano <= 9999 or args.usuario < 1:
        parser.error('Informe um ano e um identificador de usuário válidos.')

    import pyodbc

    conn = pyodbc.connect(
        r'DRIVER={ODBC Driver 17 for SQL Server};SERVER=(localdb)\MSSQLLocalDB;Trusted_Connection=yes;'
        f'DATABASE={args.banco};ApplicationIntent=ReadOnly;',
        autocommit=True,
        timeout=10,
        readonly=True,
    )
    try:
        cursor = conn.cursor()
        diagnostico = diagnosticar(cursor, args.usuario, args.ano, args.mes, args.data_corte, args.familia)
        print(json.dumps(diagnostico, ensure_ascii=True, default=_serializar, indent=2))
    finally:
        conn.close()


if __name__ == '__main__':
    main()
