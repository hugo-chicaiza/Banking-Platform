/* Ejecutar después de 008.down, con las solicitudes E201 en pausa. */
SET XACT_ABORT ON;
IF DB_NAME() <> N'CooperativaDB' AND DB_NAME() NOT LIKE N'CooperativaDB_E201_Lab[_]%'
    THROW 56420,N'Base fuera del alcance E201.',1;
IF @@TRANCOUNT <> 0 OR CHARINDEX(N'/* E201-008 BEGIN */',
    COALESCE(OBJECT_DEFINITION(OBJECT_ID(N'E201.usp_EjecutarCorte',N'P')),N'')) > 0
    THROW 56420,N'Revierta primero 008, sin una transacción externa.',1;
IF OBJECT_ID(N'E201.usp_PlanWorkOS',N'P') IS NULL
 OR DATABASE_PRINCIPAL_ID(N'E201_ServicioWorkOS') IS NULL
    THROW 56420,N'Falta E201 006.',1;

BEGIN TRANSACTION;
DROP PROCEDURE IF EXISTS E201.usp_PlanWorkOSAuditado;
REVOKE EXECUTE ON OBJECT::E201.usp_PlanWorkOS FROM E201_ServicioWorkOS;
GRANT EXECUTE ON OBJECT::E201.usp_PlanWorkOS TO E201_ServicioWorkOS;
COMMIT TRANSACTION;
