# E9-06, E9-07 y E9-11 — verificación de migraciones manuales

Fecha confirmada por el operador: 2026-12-01. Fecha de verificación: 2026-12-01, Ecuador. Se consultaron CooperativaDB y SeguridadDB en solo lectura, sin ejecutar de nuevo scripts de migración. Las horas de creación siguientes son valores de sys.objects en el reloj del servidor. Para los eventos y la tarea se comprobó el estado actual, porque sus filas no acreditan la hora exacta de aplicación.

| Migración | Base | Evidencia |
|---|---|---|
| 202612020900_e906_resolucion | CooperativaDB | CreditoAprobacion, CreditoCondicionesAprobacion, CreditoPlanDocumento y CreditoPlanPendiente presentes. InicioVigenciaAprobacion existe como date de 3 bytes. UQ_E906_Voto activo en (IdSolicitud, UsuarioID); PK_E906_Plan activa en (IdSolicitud, VersionPlan); clave documental única, varchar(32), y SHA-256 binary(32). FK y CHECK habilitados y confiables. trg_E906_VotoInmutable habilitado. CRE_APROBACIONES_SOBRE_MAXIMO es entero global activo, con valor 2 activo y vigente desde 2026-01-01. |
| 202612012300_e906_expediente | SeguridadDB | CRE_EXPEDIENTE_CONSULTADO activo, Sensible y EnTransaccion=1. |
| 202612020901_e906_resolucion | SeguridadDB | CRE_DECISION, CRE_PLAN_GUARDADO y CRE_PLAN_DESCARGADO activos, Sensible y EnTransaccion=1. |
| 202612020920_e907_firmas | CooperativaDB | CreditoFirmaSolicitud presente. PK_E907_Firma activa en (IdSolicitud, VersionPlan, Tipo). FK_E907_FirmaPlan apunta a CreditoPlanDocumento y CK_E907_Soporte está habilitada y es confiable. |
| 202612020921_e907_firmas | SeguridadDB | CRE_DOCUMENTO_FIRMADO activo, Sensible y EnTransaccion=1. |
| 202612020930_e911_vencimiento_aprobaciones | SeguridadDB | CRE_APROBACION_VENCIDA activo, Sensible y EnTransaccion=1. CRE_VENCER_APROBACIONES está I, PermiteManual=1, ventana 1440 y cero ejecuciones. Se mantiene inactiva. |

Objetos observados en CooperativaDB: CreditoAprobacion, 2026-12-01 22:43:43.377; trg_E906_VotoInmutable, 22:43:43.390; CreditoFirmaSolicitud, 22:46:55.510.

## Evidencia reproducible en SSMS

```sql
-- CooperativaDB
SELECT DB_NAME() AS BaseActual;
SELECT s.name AS Esquema, o.name AS Objeto, o.create_date, o.modify_date
FROM sys.objects o JOIN sys.schemas s ON s.schema_id=o.schema_id
WHERE s.name='Credito' AND o.name IN
 ('CreditoAprobacion','CreditoCondicionesAprobacion','CreditoPlanDocumento',
  'CreditoPlanPendiente','CreditoFirmaSolicitud','trg_E906_VotoInmutable');
SELECT COL_LENGTH('Credito.CreditoSolicitud','InicioVigenciaAprobacion') AS VigenciaBytes;
SELECT OBJECT_NAME(i.object_id) AS Tabla, i.name AS Indice, i.is_unique,i.is_disabled,
       c.name AS Columna,k.key_ordinal
FROM sys.indexes i JOIN sys.index_columns k ON k.object_id=i.object_id AND k.index_id=i.index_id
JOIN sys.columns c ON c.object_id=k.object_id AND c.column_id=k.column_id
WHERE i.name IN ('UQ_E906_Voto','PK_E906_Plan','PK_E907_Firma')
ORDER BY i.name,k.key_ordinal;
SELECT name,is_disabled FROM sys.triggers WHERE name='trg_E906_VotoInmutable';
SELECT name,is_disabled,is_not_trusted FROM sys.foreign_keys WHERE name='FK_E907_FirmaPlan';
SELECT name,is_disabled,is_not_trusted,definition FROM sys.check_constraints WHERE name='CK_E907_Soporte';
SELECT p.Clave,p.TipoDato,p.Estado,p.AdmiteAgencia,v.Valor,v.Estado,v.VigenciaDesde,v.VigenciaHasta
FROM Parametros.Parametro p JOIN Parametros.ParametroValor v ON v.IdParametro=p.IdParametro
WHERE p.Clave='CRE_APROBACIONES_SOBRE_MAXIMO';
```

```sql
-- SeguridadDB
SELECT DB_NAME() AS BaseActual;
SELECT CodigoEvento,Modulo,Severidad,Estado,EnTransaccion
FROM Auditoria.TipoEvento WHERE CodigoEvento IN
 ('CRE_EXPEDIENTE_CONSULTADO','CRE_DECISION','CRE_PLAN_GUARDADO',
  'CRE_PLAN_DESCARGADO','CRE_DOCUMENTO_FIRMADO','CRE_APROBACION_VENCIDA');
SELECT t.Codigo,t.Estado,t.PermiteManual,t.VentanaEsperadaMin,
       (SELECT COUNT(*) FROM Sistema.TareaEjecucion e WHERE e.Codigo=t.Codigo) AS Ejecuciones
FROM Sistema.Tarea t WHERE t.Codigo='CRE_VENCER_APROBACIONES';
```

El bloqueo de esquema del despliegue se levantó. La revisión de WorkOS encontró 17 membresías activas y ninguna con cre-solicitar:aprobar o cre-documento; la segunda organización consultada no tenía membresías activas. La certificación aún necesita un entorno aislado con las dos bases, MongoDB, ClamAV y actores QA. No se ejecutaron escrituras de ensayo en las bases compartidas.

En QA, ejecutar simultáneamente dos POST de resolución con sesiones distintas, primero sobre un tramo de un voto y luego sobre uno de dos. En el primero debe persistir una decisión y el segundo debe recibir 409; en el segundo deben persistir dos votos únicos, una aprobación final y un solo plan. Verificar el mismo IdSolicitud y ambos X-Request-Id en aprobación, plan y relay. Repetir un voto, probar un actor de agencia ajena y probar una reducción aprobada que no pasa a APROBADA hasta registrar la aceptación. Interrumpir MongoDB antes de la escritura y forzar rollback SQL después de guardar el PDF en la copia aislada. La aprobación debe quedar sin confirmar y la reserva debe permitir la limpieza segura.

Las plantillas institucionales vigentes de pagaré y contrato, las fuentes oficiales de garantía y seguro y la integración con el desembolso oficial siguen pendientes para E9-07.


## Registro separado de las 15 migraciones posteriores

El operador reporto su ejecucion manual via SSMS en Azure SQL. La confirmacion no incluye resultados posteriores ni equivale a verificacion independiente. Ver [e9-migraciones-confirmadas-operador-2026-12-07.md](e9-migraciones-confirmadas-operador-2026-12-07.md). No reejecutar esos scripts.
