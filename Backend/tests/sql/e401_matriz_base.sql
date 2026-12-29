-- Datos ficticios de la matriz E4-01. Aplicar después de boveda_schema.sql.
CREATE SCHEMA Transacciones;
GO
CREATE TABLE Transacciones.Transaccion (
    IdTransaccion bigint NOT NULL PRIMARY KEY,
    TipoOperacion varchar(10) NOT NULL,
    IdTransaccionRelacionada bigint NULL REFERENCES Transacciones.Transaccion(IdTransaccion),
    IdFechaContable int NULL REFERENCES Contabilidad.FechaContable(IdFechaContable)
);
CREATE TABLE Transacciones.Comisiones (
    IdComision int NOT NULL PRIMARY KEY,
    IdCuentaContableIngreso int NULL
);
CREATE TABLE Contabilidad.ConceptoContable (
    IdConceptoContable int IDENTITY PRIMARY KEY,
    CodigoConcepto varchar(40) NOT NULL UNIQUE,
    ConceptoDetalle varchar(100) NOT NULL,
    Estado varchar(10) NOT NULL
);
ALTER TABLE Contabilidad.CuentasContables ADD
    SoloAutomatica bit NOT NULL DEFAULT 0,
    EsCatalogoRegulador bit NOT NULL DEFAULT 0;
INSERT Organizacion.Agencia
    (IdAgencia,Codigo,TipoAgencia,Estado,FechaCreacion,IdCiudad,IdEntidad)
VALUES ('001','E401','Matriz','A',SYSDATETIME(),1,1);
INSERT Contabilidad.PeriodoContable (Anio,Mes,Estado) VALUES (2026,11,'ABIERTO');
INSERT Contabilidad.FechaContable
    (Fecha,NumeroDiaSemana,NombreDiaSemana,EsFeriado,FechaRegistro,HoraCorte)
VALUES ('20261126',4,'Jueves',0,SYSDATETIME(),'19:00'),
       ('20261127',5,'Viernes',0,SYSDATETIME(),'19:00'),
       ('20261130',1,'Lunes',0,SYSDATETIME(),'19:00');
DECLARE @Base sysname = DB_NAME();
EXEC sys.sp_set_session_context @key=N'migration_database', @value=@Base;
