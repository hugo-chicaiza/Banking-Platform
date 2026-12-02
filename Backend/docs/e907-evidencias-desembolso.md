# E9-07 · Evidencias para desembolso

El asesor de la agencia y creador de la solicitud registra un UUID de respaldo para la versión vigente de un plan con aprobación vigente. El seguro exige además la versión de las condiciones aceptadas. Se conserva actor, agencia, fecha UTC y tipo. La escritura y el evento CRE_EVIDENCIA_DESEMBOLSO comparten transacción. El listado distingue evidencia faltante de evidencia pendiente de validación. La presencia de un UUID no acredita autenticidad ni habilita el desembolso.

## SQL para SSMS

1. En CooperativaDB, verificar DB_NAME() y la presencia de Credito.CreditoPlanDocumento. En la misma sesión ejecutar EXEC sys.sp_set_session_context @key=N'migration_database', @value=N'CooperativaDB'; y aplicar [202612020940](../migrations/cooperativa/202612020940_e907_evidencia.up.sql). Confirmar que el objeto devuelto existe y que PK_E907_Evidencia, FK_E907_EvidenciaPlan y CK_E907_EvidenciaTipo están presentes.
2. En SeguridadDB, verificar DB_NAME(). En la misma sesión ejecutar EXEC sys.sp_set_session_context @key=N'migration_database', @value=N'SeguridadDB'; y aplicar [202612020941](../migrations/seguridad/202612020941_e907_evidencia.up.sql). El resultado debe mostrar CRE_EVIDENCIA_DESEMBOLSO con Estado A y EnTransaccion 1.
3. Ambos scripts usan transacciones y admiten reejecución sobre el esquema esperado. Antes de un despliegue debe verificarse también el contrato de cualquier objeto existente. Para revertir, retirar primero el despliegue que consulta la tabla. Conservar evidencia y bitácora si existen registros. Solo en un QA aislado sin registros que deban conservarse, retirar la tabla y la fila de catálogo tras comprobar dependencias.

## Reglas pendientes

El PM debe aprobar la autoridad validadora, la fuente oficial de respaldos, las condiciones que permiten declarar que una garantía o seguro no aplica y las reglas de revocación. La validación futura debe quedar separada de la captura. E9-08 debe consultar su resultado dentro de la operación oficial de desembolso y devolver 409 REQUISITOS_INCOMPLETOS antes de mover fondos. Los instrumentos provisionales continúan siendo borradores QA.
