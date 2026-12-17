from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

# Identificadores fixos. Nenhum nome de tabela ou coluna vem da requisição.
MODULOS = (
    ('Fluxo financeiro / Lançamentos', 'Lanç', 'FIN_Lancamentos'),
    ('Entradas', 'Entr', 'FIN_Rendas'),
    ('Despesas fixas', 'Fixas', 'FIN_LancamentosRecorrentes'),
    ('Carteiras', 'Cart', 'FIN_Carteiras'),
    ('Assinaturas', 'Assin', 'FIN_Assinaturas'),
    ('Metas', 'Metas', 'FIN_Metas'),
    ('Agenda / Tarefas', 'Agenda', 'APP_TarefasRecorrentes'),
)


def consultar_uso(cursor):
    cursor.execute("SELECT COL_LENGTH('dbo.Usuarios', 'DataCadastro')")
    cadastro = 'u.DataCadastro' if cursor.fetchone()[0] is not None else 'NULL'
    # Cada tabela retorna no máximo uma linha por usuário antes dos JOINs.
    colunas = []
    joins = []
    for i, (_, _, tabela) in enumerate(MODULOS):
        colunas.append(f'COALESCE(m{i}.Quantidade, 0) AS Qtd{i}')
        joins.append(f"""
            LEFT JOIN (
                SELECT UsuarioId, COUNT_BIG(*) AS Quantidade
                FROM dbo.{tabela}
                GROUP BY UsuarioId
            ) m{i} ON m{i}.UsuarioId = u.UsuarioId
        """)
    cursor.execute(f"""
        SELECT u.Nome, COALESCE(NULLIF(LTRIM(RTRIM(u.Email)), ''),
                   CASE WHEN CHARINDEX('@', u.Username) > 1 THEN u.Username END) AS Email,
               {cadastro} AS Cadastro, u.UltimoAcesso, {', '.join(colunas)}
        FROM dbo.Usuarios u
        {''.join(joins)}
        ORDER BY u.UltimoAcesso DESC, u.Nome, u.UsuarioId
    """)
    return cursor.fetchall()


def resumo_uso(linhas, agora=None):
    agora = agora or datetime.now(ZoneInfo('America/Sao_Paulo')).replace(tzinfo=None)
    modulos = [dict(nome=nome, sigla=sigla, usuarios=0, registros=0) for nome, sigla, _ in MODULOS]
    usuarios = []
    ativos7 = ativos30 = sem_uso = 0
    for linha in linhas:
        acesso = linha.UltimoAcesso
        status = 'Inativo'
        if acesso and agora - timedelta(days=30) <= acesso <= agora:
            ativos30 += 1
            status = 'Recente'
            if acesso >= agora - timedelta(days=7):
                ativos7 += 1
                status = 'Ativo'

        usados = []
        for i, modulo in enumerate(modulos):
            quantidade = getattr(linha, f'Qtd{i}')
            if quantidade:
                modulo['usuarios'] += 1
                modulo['registros'] += quantidade
                usados.append((modulo['sigla'], modulo['nome'], quantidade))
        if not usados:
            sem_uso += 1
        usuarios.append(dict(nome=linha.Nome, email=linha.Email, cadastro=linha.Cadastro,
                             acesso=acesso, usados=usados, status=status))

    for modulo in modulos:
        modulo['percentual'] = 100 * modulo['usuarios'] / len(usuarios) if usuarios else 0
    modulos.sort(key=lambda m: (m['usuarios'], m['registros']), reverse=True)
    lider = modulos[0]['nome'] if modulos[0]['usuarios'] else 'Sem registros'
    return dict(usuarios=usuarios, modulos=modulos, ativos7=ativos7, ativos30=ativos30,
                sem_uso=sem_uso, lider=lider)
