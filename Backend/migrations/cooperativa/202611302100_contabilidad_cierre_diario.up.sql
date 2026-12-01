/* E4-06 (#384), PR 1 · Estado del día contable: bloqueo de asientos y fecha modificable.
   - Contabilidad.CierreDiario: una fila por día en cierre. EN_CIERRE = el cierre empezó;
     CERRADO = día cerrado; sin fila = día abierto. Los totales del issue van nullable
     para que el proceso de cierre (PR 2) no necesite otra migración.
   - Contabilidad.trg_AsientoContable_DiaCerrado: rechaza (THROW 56110) tocar asientos
     de un día CERRADO, o EN_CIERRE salvo Origen = 'CIERRE'. El paso CONTABILIZADO ->
     REVERSADO siempre se permite, igual que trg_AsientoContable_PeriodoAC01.
   - Contabilidad.fn_FechaModificable(@Fecha): si un día del calendario se puede cambiar
     (feriados) y, si no, por qué.
   Un solo lote y una transacción; trigger y función con sp_executesql (deben ser la
   primera sentencia de su lote). Idempotente: CREATE OR ALTER y tabla solo si falta. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57850, 'Confirme la base destino (estado del dia contable E4-06).', 1;
IF OBJECT_ID(N'Contabilidad.FechaContable', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.PeriodoContable', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.AsientoContable', N'U') IS NULL
   OR OBJECT_ID(N'Contabilidad.fn_IdFechaContable', N'FN') IS NULL
    THROW 57850, 'Faltan el calendario, los periodos, los asientos o fn_IdFechaContable.', 1;

BEGIN TRANSACTION;

IF OBJECT_ID(N'Contabilidad.CierreDiario', N'U') IS NULL
    CREATE TABLE Contabilidad.CierreDiario (
        IdFechaContable int NOT NULL
            CONSTRAINT PK_CierreDiario PRIMARY KEY
            CONSTRAINT FK_CierreDiario_FechaContable
            REFERENCES Contabilidad.FechaContable (IdFechaContable),
        Estado varchar(10) NOT NULL
            CONSTRAINT CK_CierreDiario_Estado CHECK (Estado IN ('EN_CIERRE', 'CERRADO')),
        FechaInicio datetime2(7) NOT NULL
            CONSTRAINT DF_CierreDiario_FechaInicio DEFAULT (SYSUTCDATETIME()),
        IniciadoPor int NOT NULL,
        FechaCierre datetime2(7) NULL,
        CerradoPor int NULL,
        -- Totales del cierre (issue #384); los llena el proceso de cierre (PR 2)
        NumeroAsientos int NULL,
        TotalDebitos decimal(18, 2) NULL,
        TotalCreditos decimal(18, 2) NULL,
        EfectivoBoveda decimal(18, 2) NULL,
        FisicoBoveda decimal(18, 2) NULL,
        EfectivoVentanilla decimal(18, 2) NULL,
        FisicoVentanilla decimal(18, 2) NULL,
        EfectivoATM decimal(18, 2) NULL,
        FisicoATM decimal(18, 2) NULL,
        Observacion varchar(300) NULL,
        CONSTRAINT CK_CierreDiario_Cerrado CHECK (
            (Estado = 'EN_CIERRE' AND FechaCierre IS NULL AND CerradoPor IS NULL)
            OR (Estado = 'CERRADO' AND FechaCierre IS NOT NULL AND CerradoPor IS NOT NULL)
        ),
        CONSTRAINT CK_CierreDiario_Cuadre CHECK (
            TotalDebitos IS NULL OR TotalCreditos IS NULL OR TotalDebitos = TotalCreditos
        ),
        CONSTRAINT CK_CierreDiario_NumeroAsientos CHECK (
            NumeroAsientos IS NULL OR NumeroAsientos >= 0
        )
    );

-- Tablas que referencian un día contable (FK a FechaContable o columna IdFechaContable).
-- Un día con filas en cualquiera de ellas ya no se puede cambiar (feriados). Solo se
-- incluyen las que existen en esta base; una tabla ausente no tiene filas.
-- Tabla solo pasa por OBJECT_ID, COL_LENGTH, PARSENAME y QUOTENAME (no se compara con
-- columnas reales); declara la intercalación de la base igual, para no depender de la
-- de tempdb (error 468 en seguridad/202611302010).
DECLARE @Referencias table (
    Tabla nvarchar(128) COLLATE SQL_Latin1_General_CP1_CI_AS PRIMARY KEY
);
INSERT INTO @Referencias VALUES
    (N'Contabilidad.AsientoContable'),   -- FK_AsientoContable_FechaContable
    (N'Boveda.MovimientoBoveda'),        -- FK_MovimientoBoveda_FechaContable
    (N'Caja.SolicitudDotacion'),         -- FK de la migración 202611261800
    (N'Caja.CuadreCaja'),                -- columna IdFechaContable
    (N'Transacciones.Transaccion'),      -- columna IdFechaContable
    (N'Cuentas.MovimientoTransaccion'),  -- columna IdFechaContable
    (N'Credito.CreditoSolicitud');       -- columna IdFechaContable

DECLARE @movimientos nvarchar(max) = (
    SELECT STRING_AGG(
               CONVERT(nvarchar(max),
                   N' OR EXISTS (SELECT 1 FROM '
                   + QUOTENAME(PARSENAME(r.Tabla, 2)) + N'.' + QUOTENAME(PARSENAME(r.Tabla, 1))
                   + N' AS r WHERE r.IdFechaContable = d.IdFechaContable)'),
               N'') WITHIN GROUP (ORDER BY r.Tabla)
    FROM @Referencias AS r
    WHERE OBJECT_ID(r.Tabla, N'U') IS NOT NULL
      AND COL_LENGTH(r.Tabla, N'IdFechaContable') IS NOT NULL
);
SET @movimientos = COALESCE(@movimientos, N'');

DECLARE @funcion nvarchar(max) = N'
CREATE OR ALTER FUNCTION Contabilidad.fn_FechaModificable (@Fecha date)
RETURNS TABLE
AS
/* E4-06 (#384): si un dia del calendario contable se puede cambiar (por ejemplo, marcarlo
   o desmarcarlo como feriado). Motivos, en este orden: FECHA_NO_ENCONTRADA, FECHA_EN_CURSO
   (no es posterior a la fecha contable vigente, o el calendario no tiene fecha vigente),
   DIA_CERRADO (tiene fila en CierreDiario), PERIODO_CERRADO (su mes esta CERRADO) y
   FECHA_CON_MOVIMIENTOS (lo referencia un asiento u otra operacion). Modificable = 1 y
   Motivo NULL si todo pasa. Quien cambia el calendario debe llamarla con el applock de
   contabilizacion tomado. */
RETURN
    WITH dia AS (
        SELECT f.IdFechaContable, f.Anio, f.Mes
        FROM Contabilidad.FechaContable AS f
        WHERE f.Fecha = @Fecha
    ),
    vigente AS (
        SELECT v.Fecha
        FROM Contabilidad.FechaContable AS v
        WHERE v.IdFechaContable = Contabilidad.fn_IdFechaContable(
            CONVERT(datetime2, SYSDATETIMEOFFSET() AT TIME ZONE ''SA Pacific Standard Time''))
    ),
    resultado AS (
        SELECT CASE
            WHEN NOT EXISTS (SELECT 1 FROM dia) THEN ''FECHA_NO_ENCONTRADA''
            WHEN NOT EXISTS (SELECT 1 FROM vigente AS v WHERE @Fecha > v.Fecha)
                THEN ''FECHA_EN_CURSO''
            WHEN EXISTS (
                SELECT 1 FROM dia AS d
                JOIN Contabilidad.CierreDiario AS c ON c.IdFechaContable = d.IdFechaContable
            ) THEN ''DIA_CERRADO''
            WHEN EXISTS (
                SELECT 1 FROM dia AS d
                JOIN Contabilidad.PeriodoContable AS p ON p.Anio = d.Anio AND p.Mes = d.Mes
                WHERE p.Estado = ''CERRADO''
            ) THEN ''PERIODO_CERRADO''
            WHEN EXISTS (
                SELECT 1 FROM dia AS d WHERE 1 = 0' + @movimientos + N'
            ) THEN ''FECHA_CON_MOVIMIENTOS''
        END AS Motivo
    )
    SELECT CAST(CASE WHEN r.Motivo IS NULL THEN 1 ELSE 0 END AS bit) AS Modificable,
           CAST(r.Motivo AS varchar(30)) AS Motivo
    FROM resultado AS r;';
EXEC sys.sp_executesql @funcion;

EXEC sys.sp_executesql N'
CREATE OR ALTER TRIGGER Contabilidad.trg_AsientoContable_DiaCerrado
ON Contabilidad.AsientoContable
AFTER INSERT, UPDATE, DELETE
AS
/* E4-06 (#384): ningun asiento se crea, cambia ni borra en un dia CERRADO, ni en uno
   EN_CIERRE salvo los del propio cierre (Origen = ''CIERRE''). El paso CONTABILIZADO ->
   REVERSADO siempre se permite: el reverso de un asiento de un dia cerrado se registra
   en el dia vigente. HOLDLOCK sobre CierreDiario: un cierre que empieza espera a las
   transacciones que ya leyeron el dia abierto, y viceversa. */
BEGIN
    SET NOCOUNT ON;
    IF EXISTS (
        SELECT 1
        FROM (
            SELECT i.IdFechaContable, i.Origen
            FROM inserted AS i
            LEFT JOIN deleted AS d ON d.IdAsientoContable = i.IdAsientoContable
            WHERE d.IdAsientoContable IS NULL
               OR d.Estado <> ''CONTABILIZADO'' OR i.Estado <> ''REVERSADO''
            UNION ALL
            SELECT d.IdFechaContable, d.Origen
            FROM deleted AS d
            LEFT JOIN inserted AS i ON i.IdAsientoContable = d.IdAsientoContable
            WHERE i.IdAsientoContable IS NULL
               OR d.Estado <> ''CONTABILIZADO'' OR i.Estado <> ''REVERSADO''
        ) AS dias
        JOIN Contabilidad.CierreDiario AS c WITH (HOLDLOCK)
            ON c.IdFechaContable = dias.IdFechaContable
        WHERE c.Estado = ''CERRADO''
           OR (c.Estado = ''EN_CIERRE'' AND dias.Origen <> ''CIERRE'')
    )
        THROW 56110, N''El dia contable esta cerrado o en cierre: registre el asiento en un dia abierto.'', 1;
END;';

COMMIT TRANSACTION;
