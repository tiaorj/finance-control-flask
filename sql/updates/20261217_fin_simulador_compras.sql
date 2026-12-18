SET XACT_ABORT ON;
BEGIN TRANSACTION;

-- Um documento por simulação mantém as propostas e o cronograma original na mesma transação.
IF OBJECT_ID('dbo.FIN_SimulacoesCompra', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.FIN_SimulacoesCompra (
        SimulacaoCompraId INT IDENTITY(1,1) NOT NULL
            CONSTRAINT PK_FIN_SimulacoesCompra PRIMARY KEY,
        UsuarioId INT NOT NULL
            CONSTRAINT FK_FIN_SimulacoesCompra_Usuarios REFERENCES dbo.Usuarios (UsuarioId),
        Nome NVARCHAR(140) NOT NULL,
        Dados NVARCHAR(MAX) NOT NULL,
        Arquivada BIT NOT NULL CONSTRAINT DF_FIN_SimulacoesCompra_Arquivada DEFAULT (0),
        Revisao INT NOT NULL CONSTRAINT DF_FIN_SimulacoesCompra_Revisao DEFAULT (1),
        CriadaEm DATETIME2(0) NOT NULL CONSTRAINT DF_FIN_SimulacoesCompra_CriadaEm DEFAULT SYSUTCDATETIME(),
        AtualizadaEm DATETIME2(0) NOT NULL CONSTRAINT DF_FIN_SimulacoesCompra_AtualizadaEm DEFAULT SYSUTCDATETIME(),
        AnalisadaEm DATETIME2(0) NULL,
        CONSTRAINT CK_FIN_SimulacoesCompra_Dados CHECK (ISJSON(Dados) = 1)
    );
END;

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('dbo.FIN_SimulacoesCompra') AND name = 'IX_FIN_SimulacoesCompra_Usuario'
)
    CREATE INDEX IX_FIN_SimulacoesCompra_Usuario
        ON dbo.FIN_SimulacoesCompra (UsuarioId, Arquivada, AtualizadaEm DESC, SimulacaoCompraId DESC)
        INCLUDE (Nome, AnalisadaEm, Revisao);

COMMIT TRANSACTION;
