SET XACT_ABORT ON;
BEGIN TRANSACTION;

IF OBJECT_ID('dbo.FIN_PreferenciasPlanejamento', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.FIN_PreferenciasPlanejamento (
        UsuarioId INT NOT NULL PRIMARY KEY,
        ReservaMinima DECIMAL(18,2) NOT NULL,
        CONSTRAINT FK_FIN_PreferenciasPlanejamento_Usuarios
            FOREIGN KEY (UsuarioId) REFERENCES dbo.Usuarios(UsuarioId),
        CONSTRAINT CK_FIN_PreferenciasPlanejamento_Reserva CHECK (ReservaMinima >= 0)
    );
END;

COMMIT TRANSACTION;
