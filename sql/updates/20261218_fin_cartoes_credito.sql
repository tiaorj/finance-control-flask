SET XACT_ABORT ON;
BEGIN TRY
BEGIN TRANSACTION;

IF OBJECT_ID('dbo.FIN_Cartoes', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.FIN_Cartoes (
        CartaoId INT IDENTITY PRIMARY KEY, UsuarioId INT NOT NULL REFERENCES dbo.Usuarios(UsuarioId),
        RecorrenciaId INT NOT NULL REFERENCES dbo.FIN_LancamentosRecorrentes(LancamentoRecorrenteId),
        Nome NVARCHAR(100) NOT NULL, Instituicao NVARCHAR(100) NOT NULL, Bandeira NVARCHAR(40) NULL,
        UltimosDigitos CHAR(4) NULL, Cor CHAR(7) NOT NULL, Limite DECIMAL(18,2) NOT NULL CHECK (Limite > 0),
        DiaFechamento INT NOT NULL CHECK (DiaFechamento BETWEEN 1 AND 31),
        DiaVencimento INT NOT NULL CHECK (DiaVencimento BETWEEN 1 AND 31),
        Estimativa DECIMAL(18,2) NOT NULL CHECK (Estimativa >= 0),
        CategoriaId INT NOT NULL, CarteiraId INT NULL, Ativo BIT NOT NULL DEFAULT 1,
        Inicio DATE NOT NULL, Observacoes NVARCHAR(1000) NULL,
        DisponivelInformado DECIMAL(18,2) NULL CHECK (DisponivelInformado >= 0), DataLimite DATE NULL,
        CONSTRAINT UQ_FIN_Cartoes_Regra UNIQUE (RecorrenciaId),
        CONSTRAINT UQ_FIN_Cartoes_Titular UNIQUE (UsuarioId, CartaoId),
        CONSTRAINT CK_FIN_Cartoes_LimiteData CHECK (
            (DisponivelInformado IS NULL AND DataLimite IS NULL) OR
            (DisponivelInformado IS NOT NULL AND DataLimite IS NOT NULL)
        )
    );
END;

IF OBJECT_ID('dbo.FIN_CartoesFaturas', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.FIN_CartoesFaturas (
        FaturaId INT IDENTITY PRIMARY KEY, UsuarioId INT NOT NULL, CartaoId INT NOT NULL,
        Competencia DATE NOT NULL CHECK (DAY(Competencia) = 1), InicioCiclo DATE NOT NULL,
        Fechamento DATE NOT NULL, Vencimento DATE NOT NULL,
        EstimativaOriginal DECIMAL(18,2) NOT NULL CHECK (EstimativaOriginal >= 0),
        EstimativaAtual DECIMAL(18,2) NULL CHECK (EstimativaAtual >= 0),
        TotalOficial DECIMAL(18,2) NULL CHECK (TotalOficial >= 0),
        DatasConfirmadas BIT NOT NULL DEFAULT 0, Fechada BIT NOT NULL DEFAULT 0,
        Detalhada BIT NOT NULL DEFAULT 0, LancamentoId INT NULL REFERENCES dbo.FIN_Lancamentos(LancamentoId),
        CONSTRAINT FK_FIN_CartoesFaturas_Titular FOREIGN KEY (UsuarioId, CartaoId)
            REFERENCES dbo.FIN_Cartoes(UsuarioId, CartaoId),
        CONSTRAINT UQ_FIN_CartoesFaturas_Ciclo UNIQUE (UsuarioId, CartaoId, Competencia),
        CONSTRAINT CK_FIN_CartoesFaturas_Datas CHECK (InicioCiclo <= Fechamento AND Fechamento < Vencimento)
    );
    CREATE UNIQUE INDEX UX_FIN_CartoesFaturas_Lancamento
        ON dbo.FIN_CartoesFaturas(LancamentoId) WHERE LancamentoId IS NOT NULL;
END;

IF OBJECT_ID('dbo.FIN_CartoesCompras', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.FIN_CartoesCompras (
        CompraId INT IDENTITY PRIMARY KEY, UsuarioId INT NOT NULL, CartaoId INT NOT NULL,
        Estabelecimento NVARCHAR(120) NOT NULL, Descricao NVARCHAR(160) NOT NULL,
        CategoriaId INT NOT NULL, DataCompra DATE NOT NULL, ValorOriginal DECIMAL(18,2) NOT NULL CHECK (ValorOriginal > 0),
        Quantidade INT NOT NULL CHECK (Quantidade BETWEEN 1 AND 60),
        PrimeiraParcela INT NOT NULL,
        Incluida BIT NOT NULL, Cancelada BIT NOT NULL DEFAULT 0, Observacoes NVARCHAR(1000) NULL,
        CONSTRAINT FK_FIN_CartoesCompras_Titular FOREIGN KEY (UsuarioId, CartaoId)
            REFERENCES dbo.FIN_Cartoes(UsuarioId, CartaoId),
        CONSTRAINT UQ_FIN_CartoesCompras_Titular UNIQUE (UsuarioId, CartaoId, CompraId),
        CONSTRAINT CK_FIN_CartoesCompras_Primeira CHECK (PrimeiraParcela BETWEEN 1 AND Quantidade)
    );
END;

IF OBJECT_ID('dbo.FIN_CartoesParcelas', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.FIN_CartoesParcelas (
        UsuarioId INT NOT NULL, CartaoId INT NOT NULL, CompraId INT NOT NULL,
        Numero INT NOT NULL CHECK (Numero BETWEEN 1 AND 60),
        Competencia DATE NOT NULL CHECK (DAY(Competencia) = 1),
        Valor DECIMAL(18,2) NOT NULL CHECK (Valor > 0), Cancelada BIT NOT NULL DEFAULT 0,
        CONSTRAINT PK_FIN_CartoesParcelas PRIMARY KEY (CompraId, Numero),
        CONSTRAINT FK_FIN_CartoesParcelas_Compra FOREIGN KEY (UsuarioId, CartaoId, CompraId)
            REFERENCES dbo.FIN_CartoesCompras(UsuarioId, CartaoId, CompraId),
        CONSTRAINT FK_FIN_CartoesParcelas_Fatura FOREIGN KEY (UsuarioId, CartaoId, Competencia)
            REFERENCES dbo.FIN_CartoesFaturas(UsuarioId, CartaoId, Competencia)
    );
    CREATE INDEX IX_FIN_CartoesParcelas_Ciclo ON dbo.FIN_CartoesParcelas(UsuarioId, CartaoId, Competencia);
END;

IF OBJECT_ID('dbo.FIN_CartoesAjustes', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.FIN_CartoesAjustes (
        AjusteId INT IDENTITY PRIMARY KEY, UsuarioId INT NOT NULL, CartaoId INT NOT NULL,
        Competencia DATE NOT NULL, CompraId INT NULL, Descricao NVARCHAR(160) NOT NULL,
        Valor DECIMAL(18,2) NOT NULL CHECK (Valor < 0), Incluida BIT NOT NULL,
        CriadoEm DATETIME2 NOT NULL DEFAULT SYSUTCDATETIME(),
        CONSTRAINT FK_FIN_CartoesAjustes_Fatura FOREIGN KEY (UsuarioId, CartaoId, Competencia)
            REFERENCES dbo.FIN_CartoesFaturas(UsuarioId, CartaoId, Competencia),
        CONSTRAINT FK_FIN_CartoesAjustes_Compra FOREIGN KEY (UsuarioId, CartaoId, CompraId)
            REFERENCES dbo.FIN_CartoesCompras(UsuarioId, CartaoId, CompraId)
    );
    CREATE INDEX IX_FIN_CartoesAjustes_Ciclo ON dbo.FIN_CartoesAjustes(UsuarioId, CartaoId, Competencia);
END;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
