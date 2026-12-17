SET XACT_ABORT ON;
BEGIN TRANSACTION;

IF COL_LENGTH('dbo.FIN_Lancamentos', 'DataPagamento') IS NULL
    ALTER TABLE dbo.FIN_Lancamentos ADD DataPagamento DATE NULL;

IF COL_LENGTH('dbo.FIN_Rendas', 'DataRecebimentoEfetivo') IS NULL
    ALTER TABLE dbo.FIN_Rendas ADD DataRecebimentoEfetivo DATE NULL;

IF EXISTS (
    SELECT 1 FROM sys.columns WHERE object_id = OBJECT_ID('dbo.FIN_RendaRecorrenteOcorrencias')
      AND name = 'RendaId' AND is_nullable = 0
)
    ALTER TABLE dbo.FIN_RendaRecorrenteOcorrencias ALTER COLUMN RendaId INT NULL;

IF COL_LENGTH('dbo.FIN_RendaRecorrenteOcorrencias', 'Ignorado') IS NULL
    ALTER TABLE dbo.FIN_RendaRecorrenteOcorrencias ADD Ignorado BIT NOT NULL
        CONSTRAINT DF_FIN_RendaRecorrenteOcorrencias_Ignorado DEFAULT 0;

COMMIT TRANSACTION;
