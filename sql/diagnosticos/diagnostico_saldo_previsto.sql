-- Somente leitura. Execute em uma cópia local ou de homologação já migrada.
-- Preencha @UsuarioId. @DataCorte representa a data do saldo disponível consultado.
DECLARE @UsuarioId INT = NULL, @Mes INT = 12, @Ano INT = 2026,
        @DataCorte DATE = '2026-12-17', @VisaoFamilia BIT = 0;

IF @UsuarioId IS NULL OR @Mes IS NULL OR @Ano IS NULL OR @Mes NOT BETWEEN 1 AND 12
   OR @Ano NOT BETWEEN 1 AND 9999 OR @DataCorte IS NULL
    THROW 50001, 'Informe UsuarioId, mes, ano e data de corte validos.', 1;

DECLARE @InicioMes DATE = DATEFROMPARTS(@Ano, @Mes, 1);
DECLARE @FimMes DATE = EOMONTH(@InicioMes);
DECLARE @MesCorte DATE = DATEFROMPARTS(YEAR(@DataCorte), MONTH(@DataCorte), 1);

;WITH Escopo AS (
    SELECT @UsuarioId AS UsuarioId
    UNION
    SELECT Outro.UsuarioId
    FROM dbo.APP_WorkspaceUsuarios Eu
    JOIN dbo.APP_Workspaces W ON W.WorkspaceId = Eu.WorkspaceId
    JOIN dbo.APP_WorkspaceUsuarios Outro ON Outro.WorkspaceId = W.WorkspaceId
    WHERE @VisaoFamilia = 1 AND Eu.UsuarioId = @UsuarioId
      AND ISNULL(Eu.Ativo, 1) = 1 AND ISNULL(Outro.Ativo, 1) = 1 AND ISNULL(W.Ativo, 1) = 1
),
CaixaRecente AS (
    SELECT TOP (1) C.SaldoAtual, C.MesReferencia, C.AnoReferencia,
           COUNT(*) OVER (PARTITION BY C.AnoReferencia, C.MesReferencia) AS PosicoesNoMes
    FROM dbo.FIN_Caixa C WHERE C.UsuarioId = @UsuarioId
      AND (C.AnoReferencia < YEAR(@DataCorte)
           OR (C.AnoReferencia = YEAR(@DataCorte) AND C.MesReferencia <= MONTH(@DataCorte)))
    ORDER BY C.AnoReferencia DESC, C.MesReferencia DESC, C.DataAtualizacao DESC
),
FontesCaixa AS (
    SELECT 'FIN_Carteiras' AS Origem, CarteiraId AS RegistroId, CAST(NULL AS DATE) AS Competencia,
           CAST(ISNULL(SaldoAtual, 0) AS DECIMAL(19,2)) AS Valor,
           CAST(NULL AS INT) AS PosicoesNoMes
    FROM dbo.FIN_Carteiras WHERE UsuarioId = @UsuarioId AND Ativa = 1
    UNION ALL
    SELECT 'FIN_Caixa', NULL, DATEFROMPARTS(AnoReferencia, MesReferencia, 1), ISNULL(SaldoAtual, 0), PosicoesNoMes
    FROM CaixaRecente
    WHERE NOT EXISTS (SELECT 1 FROM dbo.FIN_Carteiras WHERE UsuarioId = @UsuarioId AND Ativa = 1)
),
Meses AS (
    SELECT @MesCorte AS Competencia WHERE @MesCorte <= @FimMes
    UNION ALL
    SELECT DATEADD(MONTH, 1, Competencia)
    FROM Meses WHERE Competencia < @InicioMes
),
Vinculos AS (
    SELECT V.UsuarioId, 'FIN_RendasRecorrentes' AS Regra, V.RendaRecorrenteId AS RegraId,
           V.RendaId AS RegistroId, V.MesReferencia, V.AnoReferencia, V.Ignorado,
           R.RendaId AS RegistroExistente
    FROM dbo.FIN_RendaRecorrenteOcorrencias V JOIN Escopo E ON E.UsuarioId = V.UsuarioId
    LEFT JOIN dbo.FIN_Rendas R ON R.RendaId = V.RendaId AND R.UsuarioId = V.UsuarioId
    UNION ALL
    SELECT V.UsuarioId, 'FIN_LancamentosRecorrentes', V.LancamentoRecorrenteId, V.LancamentoId,
           V.MesReferencia, V.AnoReferencia, V.Ignorado, L.LancamentoId
    FROM dbo.FIN_LancamentoRecorrenteOcorrencias V JOIN Escopo E ON E.UsuarioId = V.UsuarioId
    LEFT JOIN dbo.FIN_Lancamentos L ON L.LancamentoId = V.LancamentoId AND L.UsuarioId = V.UsuarioId
    UNION ALL
    SELECT V.UsuarioId, 'FIN_Assinaturas', V.AssinaturaId, V.LancamentoId,
           V.MesReferencia, V.AnoReferencia, V.Ignorado, L.LancamentoId
    FROM dbo.FIN_AssinaturaLancamentos V JOIN Escopo E ON E.UsuarioId = V.UsuarioId
    LEFT JOIN dbo.FIN_Lancamentos L ON L.LancamentoId = V.LancamentoId AND L.UsuarioId = V.UsuarioId
),
Materializados AS (
    SELECT R.UsuarioId, 'FIN_Rendas' AS Origem, R.RendaId AS RegistroId, R.Descricao, 'Receita' AS Tipo,
           DATEFROMPARTS(R.AnoReferencia, R.MesReferencia, 1) AS Competencia,
           CAST(R.DataRecebimento AS DATE) AS DataPrevista, CAST(R.DataRecebimentoEfetivo AS DATE) AS DataEfetiva,
           CAST(ISNULL(R.ValorReal, 0) AS DECIMAL(19,2)) AS Efetivo,
           CAST(CASE WHEN R.ValorPrevisto > ISNULL(R.ValorReal, 0)
                      AND (ISNULL(R.ValorReal, 0) <= 0 OR R.DataRecebimentoEfetivo IS NOT NULL)
                     THEN R.ValorPrevisto - ISNULL(R.ValorReal, 0) ELSE 0 END AS DECIMAL(19,2)) AS Pendente,
           COALESCE(V.Regra, CASE WHEN R.RendaRecorrenteId IS NOT NULL THEN 'FIN_RendasRecorrentes' END) AS Regra,
           COALESCE(V.RegraId, R.RendaRecorrenteId) AS RegraId
    FROM dbo.FIN_Rendas R JOIN Escopo E ON E.UsuarioId = R.UsuarioId
    OUTER APPLY (
        SELECT TOP (1) Regra, RegraId FROM Vinculos
        WHERE UsuarioId = R.UsuarioId AND RegistroExistente = R.RendaId AND Regra = 'FIN_RendasRecorrentes'
        ORDER BY RegraId
    ) V
    UNION ALL
    SELECT L.UsuarioId, 'FIN_Lancamentos', L.LancamentoId, L.Descricao, 'Despesa',
           DATEFROMPARTS(L.AnoReferencia, L.MesReferencia, 1), CAST(L.DataVencimento AS DATE),
           CAST(L.DataPagamento AS DATE),
           CASE WHEN L.Pago = 1 OR L.DataPagamento IS NOT NULL THEN -ISNULL(L.ValorReal, 0) ELSE 0 END,
           CASE WHEN L.Pago = 0 AND L.ValorEstimado > P.Aplicado THEN P.Aplicado - L.ValorEstimado ELSE 0 END,
           COALESCE(V.Regra, CASE WHEN L.LancamentoRecorrenteId IS NOT NULL THEN 'FIN_LancamentosRecorrentes' END),
           COALESCE(V.RegraId, L.LancamentoRecorrenteId)
    FROM dbo.FIN_Lancamentos L JOIN Escopo E ON E.UsuarioId = L.UsuarioId
    CROSS APPLY (SELECT CASE WHEN L.DataPagamento IS NOT NULL THEN ISNULL(L.ValorReal, 0) ELSE 0 END) P(Aplicado)
    OUTER APPLY (
        SELECT TOP (1) Regra, RegraId FROM Vinculos
        WHERE UsuarioId = L.UsuarioId AND RegistroExistente = L.LancamentoId AND Regra <> 'FIN_RendasRecorrentes'
        ORDER BY Regra, RegraId
    ) V
),
Regras AS (
    SELECT R.UsuarioId, 'FIN_RendasRecorrentes' AS Regra, R.RendaRecorrenteId AS RegraId,
           R.Descricao, 'Receita' AS Tipo, R.DataInicio, R.DataFim, R.DiaRecebimento AS Dia,
           R.IntervaloMeses AS Intervalo, CAST(NULL AS INT) AS ParcelaInicial,
           CAST(NULL AS INT) AS ParcelaTotal, R.ValorPrevisto AS Valor
    FROM dbo.FIN_RendasRecorrentes R JOIN Escopo E ON E.UsuarioId = R.UsuarioId WHERE R.Ativa = 1
    UNION ALL
    SELECT L.UsuarioId, 'FIN_LancamentosRecorrentes', L.LancamentoRecorrenteId, L.Descricao, 'Despesa',
           L.DataInicio, L.DataFim, L.DiaVencimento, L.IntervaloMeses, L.ParcelaInicial, L.ParcelaTotal, -L.ValorEstimado
    FROM dbo.FIN_LancamentosRecorrentes L JOIN Escopo E ON E.UsuarioId = L.UsuarioId WHERE L.Ativa = 1
    UNION ALL
    SELECT A.UsuarioId, 'FIN_Assinaturas', A.AssinaturaId, A.Nome, 'Despesa',
           A.DataRenovacao, NULL, DAY(A.DataRenovacao),
           CASE WHEN LOWER(A.Ciclo) = 'anual' THEN 12 ELSE 1 END, NULL, NULL, -A.Valor
    FROM dbo.FIN_Assinaturas A JOIN Escopo E ON E.UsuarioId = A.UsuarioId WHERE A.Ativa = 1
),
Virtuais AS (
    SELECT R.UsuarioId, R.Regra AS Origem, CAST(NULL AS INT) AS RegistroId, R.Descricao, R.Tipo,
           M.Competencia, D.DataPrevista, R.Valor, R.Regra, R.RegraId
    FROM Regras R CROSS JOIN Meses M
    CROSS APPLY (SELECT DATEDIFF(MONTH, R.DataInicio, M.Competencia),
                        CASE WHEN R.Intervalo > 0 THEN R.Intervalo ELSE 1 END,
                        COALESCE(NULLIF(R.Dia, 0), DAY(R.DataInicio)), DAY(EOMONTH(M.Competencia)))
         I(MesesPassados, Intervalo, DiaRegra, UltimoDia)
    CROSS APPLY (SELECT DATEADD(DAY, CASE WHEN I.DiaRegra > I.UltimoDia THEN I.UltimoDia ELSE I.DiaRegra END - 1,
                                M.Competencia)) D(DataPrevista)
    WHERE I.MesesPassados >= 0 AND I.MesesPassados % I.Intervalo = 0 AND D.DataPrevista <= @FimMes
      AND (R.Regra = 'FIN_Assinaturas' OR D.DataPrevista >= R.DataInicio)
      AND (R.DataFim IS NULL OR D.DataPrevista <= R.DataFim)
      AND (ISNULL(R.ParcelaTotal, 0) = 0
           OR COALESCE(NULLIF(R.ParcelaInicial, 0), 1) + I.MesesPassados / I.Intervalo <= R.ParcelaTotal)
      AND NOT EXISTS (
          SELECT 1 FROM Vinculos V WHERE V.UsuarioId = R.UsuarioId AND V.Regra = R.Regra AND V.RegraId = R.RegraId
            AND V.MesReferencia = MONTH(M.Competencia) AND V.AnoReferencia = YEAR(M.Competencia)
            AND (V.Ignorado = 1 OR V.RegistroExistente IS NOT NULL)
      )
      AND NOT EXISTS (
          SELECT 1 FROM Materializados A WHERE R.Regra <> 'FIN_Assinaturas' AND A.UsuarioId = R.UsuarioId
            AND A.Regra = R.Regra AND A.RegraId = R.RegraId AND A.Competencia = M.Competencia
      )
),
Candidatos AS (
    SELECT UsuarioId, Origem, RegistroId, Descricao, Tipo, Competencia, DataPrevista, Pendente AS Valor,
           Regra, RegraId, CAST(0 AS BIT) AS Virtual
    FROM Materializados WHERE Pendente <> 0
      AND (Competencia <= @InicioMes OR COALESCE(DataPrevista, Competencia) <= @FimMes)
    UNION ALL
    SELECT UsuarioId, Origem, RegistroId, Descricao, Tipo, Competencia, DataPrevista, Valor, Regra, RegraId, 1
    FROM Virtuais WHERE Valor <> 0
),
Classificados AS (
    SELECT C.*, ROW_NUMBER() OVER (PARTITION BY UsuarioId, Regra, RegraId, Competencia, DataPrevista, Valor,
                                                CONVERT(VARBINARY(8000), ISNULL(Descricao, ''))
                                   ORDER BY RegistroId) AS OrdemDuplicado
    FROM Candidatos C
),
Marcados AS (
    SELECT C.*, CASE WHEN D.Prevista < @DataCorte THEN @DataCorte ELSE D.Prevista END AS DataUsada,
           CASE WHEN C.Virtual = 0 AND C.Competencia = @InicioMes
                     AND (C.RegraId IS NULL OR C.OrdemDuplicado = 1) THEN 1 ELSE 0 END AS EntraMensal,
           CASE WHEN @DataCorte <= @FimMes AND D.Prevista <= @FimMes THEN 1 ELSE 0 END AS EntraModeloAnterior,
           CASE WHEN @DataCorte <= @FimMes AND D.Prevista <= @FimMes
                     AND (C.RegraId IS NULL OR C.Virtual = 1 OR C.OrdemDuplicado = 1)
                     AND NOT (C.Tipo = 'Receita' AND C.Competencia < @MesCorte AND D.Prevista < @DataCorte)
                THEN 1 ELSE 0 END AS EntraProjecao,
           COUNT(RegistroId) OVER (PARTITION BY UsuarioId, Regra, RegraId, Competencia) AS OcorrenciasMaterializadas
    FROM Classificados C CROSS APPLY (SELECT COALESCE(C.DataPrevista, C.Competencia)) D(Prevista)
),
Totais AS (
    SELECT ISNULL((SELECT SUM(Valor) FROM FontesCaixa), 0) AS SaldoInicial,
           ISNULL(SUM(CASE WHEN EntraMensal = 1 AND Tipo = 'Receita' THEN Valor ELSE 0 END), 0) AS ReceitasDoMes,
           ISNULL(SUM(CASE WHEN Virtual = 0 AND Competencia < @InicioMes AND Tipo = 'Receita' THEN Valor ELSE 0 END), 0) AS ReceitasAnteriores,
           -ISNULL(SUM(CASE WHEN EntraMensal = 1 AND Tipo = 'Despesa' THEN Valor ELSE 0 END), 0) AS DespesasDoMes,
           -ISNULL(SUM(CASE WHEN Virtual = 0 AND Competencia < @InicioMes AND Tipo = 'Despesa' THEN Valor ELSE 0 END), 0) AS DespesasAnteriores,
           ISNULL(SUM(CASE WHEN EntraProjecao = 1 THEN Valor ELSE 0 END), 0) AS MovimentoProjecao,
           ISNULL(SUM(CASE WHEN EntraModeloAnterior = 1 THEN Valor ELSE 0 END), 0) AS MovimentoModeloAnterior
    FROM Marcados
)
SELECT @UsuarioId AS UsuarioId, @InicioMes AS MesConsultado, @DataCorte AS DataCorte, T.*,
       T.SaldoInicial + T.ReceitasDoMes - T.DespesasDoMes AS SaldoPrevistoMensal,
       CASE WHEN @DataCorte <= @FimMes THEN T.SaldoInicial + T.MovimentoProjecao END AS ProjecaoAteFimDoMes,
       CASE WHEN @DataCorte <= @FimMes THEN T.MovimentoProjecao - T.ReceitasDoMes + T.DespesasDoMes END AS ProjecaoMenosMensal,
       CASE WHEN @DataCorte <= @FimMes THEN T.SaldoInicial + T.MovimentoModeloAnterior END AS SaldoModeloAnterior,
       CASE WHEN @DataCorte <= @FimMes THEN T.MovimentoModeloAnterior - T.ReceitasDoMes + T.DespesasDoMes END AS ModeloAnteriorMenosMensal,
       (SELECT * FROM FontesCaixa FOR JSON PATH, INCLUDE_NULL_VALUES) AS OrigensDoSaldo,
       (SELECT M.*,
               CASE WHEN M.EntraProjecao = 1 THEN T.SaldoInicial +
                    SUM(CASE WHEN M.EntraProjecao = 1 THEN M.Valor ELSE 0 END) OVER
                    (ORDER BY M.DataUsada, M.Tipo DESC, M.Origem, M.UsuarioId, COALESCE(M.RegistroId, M.RegraId)
                     ROWS UNBOUNDED PRECEDING) END AS SaldoAcumulado,
               CASE WHEN M.RegraId IS NOT NULL AND M.OcorrenciasMaterializadas > 1 THEN 1 ELSE 0 END AS RevisarDuplicidade
        FROM Marcados M
        ORDER BY M.DataUsada, M.Tipo DESC, M.Origem, M.UsuarioId, COALESCE(M.RegistroId, M.RegraId)
        FOR JSON PATH, INCLUDE_NULL_VALUES) AS PendenciasEEventosVirtuais,
       (SELECT UsuarioId, Origem, RegistroId, Descricao, Competencia, DataEfetiva, Efetivo, Regra, RegraId,
               CASE WHEN DataEfetiva IS NULL THEN 1 ELSE 0 END AS HistoricoSemData
        FROM Materializados WHERE Efetivo <> 0 AND
             (Competencia <= @InicioMes OR DataEfetiva BETWEEN @InicioMes AND @FimMes)
        ORDER BY DataEfetiva, UsuarioId, Origem, RegistroId
        FOR JSON PATH, INCLUDE_NULL_VALUES) AS MovimentacoesEfetivas
FROM Totais T
OPTION (MAXRECURSION 0);
