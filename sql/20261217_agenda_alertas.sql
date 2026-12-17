-- Aplicar após 20260522_create_app_notificacao_logs.sql, antes de habilitar o job.
SET XACT_ABORT ON;
BEGIN TRANSACTION;
IF OBJECT_ID('dbo.APP_AgendaAlertas', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.APP_AgendaAlertas (
        UsuarioId INT NOT NULL REFERENCES dbo.Usuarios(UsuarioId),
        DiaLocal DATE NOT NULL,
        Estado VARCHAR(12) NOT NULL CHECK (Estado IN ('reservado', 'enviado', 'incerto')),
        AtualizadoEm DATETIME2 NOT NULL DEFAULT SYSUTCDATETIME(),
        CONSTRAINT PK_APP_AgendaAlertas PRIMARY KEY (UsuarioId, DiaLocal)
    );

    -- Evita repetir um envio do comando antigo no dia da implantação.
    DECLARE @Hoje DATE = CONVERT(date, SYSDATETIMEOFFSET() AT TIME ZONE 'E. South America Standard Time');
    INSERT INTO dbo.APP_AgendaAlertas (UsuarioId, DiaLocal, Estado)
    SELECT DISTINCT UsuarioId, @Hoje, 'enviado'
    FROM dbo.APP_NotificacaoLogs
    WHERE Tipo = 'resumo_diario' AND Status = 'enviado'
      AND CONVERT(date, DataEnvio AT TIME ZONE 'UTC' AT TIME ZONE 'E. South America Standard Time') = @Hoje;
END;
COMMIT TRANSACTION;
