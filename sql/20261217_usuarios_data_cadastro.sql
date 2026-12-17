-- Sem WITH VALUES: contas anteriores permanecem sem data conhecida.
IF COL_LENGTH('dbo.Usuarios', 'DataCadastro') IS NULL
BEGIN
    ALTER TABLE dbo.Usuarios ADD DataCadastro DATETIME2(0) NULL
        CONSTRAINT DF_Usuarios_DataCadastro DEFAULT
        (CONVERT(datetime2(0), SYSDATETIMEOFFSET() AT TIME ZONE 'E. South America Standard Time'));
END;
