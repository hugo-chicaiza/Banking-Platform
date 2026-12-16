-- Textos con tildes y signos correctos en reglas de alerta y tareas programadas.
-- Solo cambia filas que aun tienen el valor original (no pisa ediciones).
SET XACT_ABORT ON;
IF COALESCE(CONVERT(nvarchar(128),SESSION_CONTEXT(N'migration_database')),N'')<>DB_NAME()
 THROW 57621,'Confirme la base destino de los textos de auditoria.',1;
BEGIN TRY
 BEGIN TRANSACTION;
 UPDATE Auditoria.ReglaAlerta SET Descripcion=N'Detecta múltiples respuestas 401/403 asociadas al mismo usuario en una ventana corta.' WHERE Codigo=N'ACCESOS_DENEGADOS_USUARIO' AND Descripcion=N'Detecta multiples respuestas 401/403 asociadas al mismo usuario en una ventana corta.' COLLATE Latin1_General_100_CS_AS;
 UPDATE Auditoria.ReglaAlerta SET Nombre=N'Ráfaga de autenticaciones fallidas en un terminal' WHERE Codigo=N'ATM_AUTH_FALLIDA_RAFAGA' AND Nombre=N'Rafaga de autenticaciones fallidas en un terminal' COLLATE Latin1_General_100_CS_AS;
 UPDATE Auditoria.ReglaAlerta SET Descripcion=N'Detecta intentos repetidos de tarjeta o PIN fallidos desde la misma dirección IP.' WHERE Codigo=N'ATM_AUTH_FALLIDA_RAFAGA' AND Descripcion=N'Detecta intentos repetidos de tarjeta o PIN fallidos desde la misma direccion IP.' COLLATE Latin1_General_100_CS_AS;
 UPDATE Auditoria.ReglaAlerta SET Descripcion=N'Detecta varios reversos de ATM desde la misma dirección IP en una hora.' WHERE Codigo=N'ATM_REVERSOS_REPETIDOS' AND Descripcion=N'Detecta varios reversos de ATM desde la misma direccion IP en una hora.' COLLATE Latin1_General_100_CS_AS;
 UPDATE Auditoria.ReglaAlerta SET Nombre=N'Intento de autoaprobación' WHERE Codigo=N'AUTOAPROBACION_INTENTO' AND Nombre=N'Intento de autoaprobacion' COLLATE Latin1_General_100_CS_AS;
 UPDATE Auditoria.ReglaAlerta SET Nombre=N'Fallo de verificación de integridad' WHERE Codigo=N'INTEGRIDAD_BITACORA_ROTA' AND Nombre=N'Fallo de verificacion de integridad' COLLATE Latin1_General_100_CS_AS;
 UPDATE Auditoria.ReglaAlerta SET Descripcion=N'Alerta inmediata ante cualquier ruptura detectada en la cadena de hash de la bitácora.' WHERE Codigo=N'INTEGRIDAD_BITACORA_ROTA' AND Descripcion=N'Alerta inmediata ante cualquier ruptura detectada en la cadena de hash de la bitacora.' COLLATE Latin1_General_100_CS_AS;
 UPDATE Auditoria.ReglaAlerta SET Nombre=N'Inicios de sesión fallidos desde un origen' WHERE Codigo=N'LOGIN_FALLIDO_ORIGEN' AND Nombre=N'Inicios de sesion fallidos desde un origen' COLLATE Latin1_General_100_CS_AS;
 UPDATE Auditoria.ReglaAlerta SET Descripcion=N'Detecta intentos repetidos de inicio de sesión fallidos desde la misma dirección IP.' WHERE Codigo=N'LOGIN_FALLIDO_ORIGEN' AND Descripcion=N'Detecta intentos repetidos de inicio de sesion fallidos desde la misma direccion IP.' COLLATE Latin1_General_100_CS_AS;
 UPDATE Auditoria.ReglaAlerta SET Nombre=N'Ráfaga de operaciones rechazadas por límite' WHERE Codigo=N'RAFAGA_RECHAZOS_LIMITE' AND Nombre=N'Rafaga de operaciones rechazadas por limite' COLLATE Latin1_General_100_CS_AS;
 UPDATE Auditoria.ReglaAlerta SET Descripcion=N'Detecta ráfagas de transacciones rechazadas por exceder límites institucionales (código 61).' WHERE Codigo=N'RAFAGA_RECHAZOS_LIMITE' AND Descripcion=N'Detecta rafagas de transacciones rechazadas por exceder limites institucionales (codigo 61).' COLLATE Latin1_General_100_CS_AS;
 UPDATE Auditoria.ReglaAlerta SET Descripcion=N'Detecta múltiples reversos de transacciones registrados en una jornada diaria por usuario.' WHERE Codigo=N'REVERSOS_CAJERO_DIA' AND Descripcion=N'Detecta multiples reversos de transacciones registrados en una jornada diaria por usuario.' COLLATE Latin1_General_100_CS_AS;
 UPDATE Sistema.Tarea SET Descripcion=N'Evalúa reglas de alertas de seguridad sobre la bitácora de auditoría.' WHERE Codigo=N'AUD_EVALUAR_ALERTAS' AND Descripcion=N'Evalua reglas de alertas de seguridad sobre la bitacora de auditoria.' COLLATE Latin1_General_100_CS_AS;
 UPDATE Sistema.Tarea SET Descripcion=N'Relevo idempotente de auditoría E0-08' WHERE Codigo=N'APR_AUD_RELEVO' AND Descripcion=N'Relevo idempotente de auditoria E0-08' COLLATE Latin1_General_100_CS_AS;
 UPDATE Sistema.Tarea SET Descripcion=N'Marca cuotas vencidas y actualiza días de mora' WHERE Codigo=N'CRE_CUOTAS_VENCIDAS' AND Descripcion=N'Marca cuotas vencidas y actualiza dias de mora' COLLATE Latin1_General_100_CS_AS;
 UPDATE Sistema.Tarea SET Descripcion=N'Debita íntegramente la cuota exigible de un crédito autorizado' WHERE Codigo=N'CRE_DEBITO_AUTOMATICO' AND Descripcion=N'Debita ?ntegramente la cuota exigible de un cr?dito autorizado' COLLATE Latin1_General_100_CS_AS;
 UPDATE Sistema.Tarea SET Descripcion=N'Recupera el devengo ordinario de créditos por fecha contable' WHERE Codigo=N'CRE_DEVENGO' AND Descripcion=N'Recupera el devengo ordinario de creditos por fecha contable' COLLATE Latin1_General_100_CS_AS;
 UPDATE Sistema.Tarea SET Descripcion=N'Vence aprobaciones de crédito no desembolsadas' WHERE Codigo=N'CRE_VENCER_APROBACIONES' AND Descripcion=N'Vence aprobaciones de credito no desembolsadas' COLLATE Latin1_General_100_CS_AS;
 COMMIT TRANSACTION;
END TRY
BEGIN CATCH
 IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;
 THROW;
END CATCH;
