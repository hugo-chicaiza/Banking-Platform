# E9-05 · Garantes y bienes

En **Clientes → Ficha → Solicitudes de crédito → Registrar garantes y bienes**, el asesor puede seleccionar a un cliente existente o registrar a una persona externa. Para el externo se registra el consentimiento y se valida el documento con el catálogo de identidad. Si después se hace cliente, conserva su registro de garante, enlazado a su ficha (`CLI-I02-identidad-fusiones.md`). Los bienes inmuebles requieren los datos de escritura.

Al registrar una solicitud o desde su detalle se puede vincular un garante. El backend verifica el alcance de agencia, que el garante sea distinto del deudor, mayor de edad, tenga consentimiento vigente y esté por debajo del límite de solicitudes o créditos activos respaldados. La evaluación y el vínculo de una solicitud nueva se guardan juntos. El garante no cambia el límite de capacidad de pago. Las escrituras quedan auditadas con el ID de traza de la petición.

## Orden de despliegue

Con E9-04 ya migrada:

1. En **CooperativaDB**, ejecutar `202612012100_creditos_garantes.up.sql`.
2. En **SeguridadDB**, ejecutar `202612012100_creditos_garantes_eventos.up.sql`.
3. Desplegar el backend y luego el frontend.

En SSMS, fijar el contexto en la misma pestaña antes de ejecutar cada archivo completo.

```sql
EXEC sys.sp_set_session_context @key=N'migration_database', @value=N'CooperativaDB';
```

Para el segundo archivo, usar `@value=N'SeguridadDB'` en la conexión a SeguridadDB.

El límite inicial es dos respaldos activos. El porcentaje de depósito en garantía se configura con valor inicial 0. La retención se aplica en el desembolso de E9-08. Los garantes externos históricos necesitan evidencia de nacimiento y consentimiento antes de reutilizarse. El proceso de liberación y sustitución requiere la operación de crédito correspondiente.
