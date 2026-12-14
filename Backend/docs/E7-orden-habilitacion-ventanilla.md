# E7 · Orden de configuración y habilitación de ventanilla

Estado al 12-12-2026, contra `origin/develop` `5a7a970a`. E7-13 (#713), E7-10 (#715) y E0-08 (#717) están integradas y desplegadas. Las 20 migraciones están aplicadas en Azure y las siete banderas siguen en `false`.

Este documento ordena **lo que ya existe** en el repositorio. No agrega scripts ni valores. Cada paso que escribe en Azure lo ejecuta una persona autorizada, en SSMS o por la API, con su decisión documentada.

## Rutas

Las rutas absolutas usan dos copias locales del repositorio:
- `DEV` = `C:\Users\User\Downloads\Banking-Platform\.local-labs\develop-5a7a970a\Backend\scripts\sql`: copia de `develop` `5a7a970a`.
- `AUD` = `C:\Users\User\Downloads\Banking-Platform\.local-labs\e7-cierre\Backend\scripts\sql`: rama de auditoría, con los dos verificadores generales de E7.

Cuando la rama de auditoría esté integrada, ambas rutas existirán en cualquier copia de `develop`, bajo `Backend/scripts/sql`.

## Separación de conceptos

| Concepto | Qué significa | Estado hoy |
| --- | --- | --- |
| Implementación | El backend cumple los criterios del issue y tiene pruebas | E7-01 a E7-13. E7-17 es parcial |
| Despliegue | El código está en el App Service | Todo lo de `develop` `5a7a970a` |
| Migración | El esquema y los catálogos están en Azure | 20 de 20 controles |
| Configuración | Datos institucionales: códigos de procesamiento, parámetros, horarios, filas VENT | **Pendiente**; ver abajo |
| Habilitación | Bandera en `'true'` y fila VENT con `Permitido=1` | **Ninguna** |
| Certificación funcional | QA en el ambiente con evidencia | **Ninguna** |

## Decisiones institucionales pendientes

No se asumen valores. Cada decisión se conserva como respaldo de la aprobación.

| # | Decisión | Quién decide | Dónde se usa |
| --- | --- | --- | --- |
| D1 | Responsable (`user_...`) y fecha de vigencia de cada cambio | Quien aprueba la habilitación | Todos los scripts de configuración |
| D2 | Agencia piloto o alcance global | Operaciones | Depósito, retiro, horarios y banderas |
| D3 | Monto de declaración de origen de fondos (`CAJ_MONTO_ORIGEN_FONDOS`) | Cumplimiento | Depósito |
| D4 | Billetes con serie obligatoria (`CAJ_SERIES_DENOMINACIONES`) y aceptación del impacto en E9-09 | Operaciones, cumplimiento y créditos | Depósito; opcional |
| D5 | Ocho horarios por agencia y sus excepciones, con acta | Operaciones | E7-02 |
| D6 | Tratamiento del impuesto por comisión, porcentaje y cuenta (D-18) | Contabilidad | E7-05; opcional para habilitar la ventanilla |
| D7 | Códigos de procesamiento de 6 dígitos para transferencia enviada y recibida | Transacciones | E7-11 |
| D8 | Códigos de procesamiento de 6 dígitos para aporte y pago de redención | Transacciones | E7-10 |
| D9 | Confirmar la cuenta `3103` como hoja de CAPITAL de `CERTIFICADO_APORTACION`, y el cierre mensual con saldo | Contabilidad | Aporte (E7-10) |
| D11 | Permisos por rol: `trx-reversar`, `trx-aprobar-reverso`, `trx-comprobante` y `caja:aprobar-monetaria` | Seguridad | E7-06, E7-07 y E7-08 |

**Mecanismo implementado en D10.** Una vez aplicadas las migraciones de D10,
`configurar_e710_aportes.sql` y `configurar_e711_vent.sql` dejan las filas VENT de E7-10
y E7-11 con `Permitido=1` si la bandera correspondiente es sensible y no tiene ningún
valor `true` vigente ni programado en ningún alcance. La habilitación se solicita después
por la API de parámetros y requiere aprobación independiente.

## Orden

Cada paso empieza cuando el anterior pasó su criterio de aceptación. Las banderas se encienden de una en una, primero en una agencia piloto si la bandera admite alcance por agencia. Con D10 todas las banderas de este orden son sensibles: se encienden y se apagan solo por la API de parámetros (`POST /api/v1/parametros/{clave}/valores`, `PAR-EDITAR`) y otra persona con `parametros:aprobar` lo aprueba en la bandeja E0-08. Ningún script de SSMS las escribe; ver `docs/D10-banderas-sensibles.md`.

### 0 · Línea base (solo lectura)

| Script | Base | Criterio de aceptación |
| --- | --- | --- |
| `AUD\verificacion\e7_habilitacion_cooperativa.sql` | CooperativaDB | Resultado 1 sin `Falta`; resultado 9 = `10` |
| `AUD\verificacion\e7_e008_verificacion_seguridad.sql` | SeguridadDB | Resultados 5 a 8 vacíos; tareas de aprobaciones con ejecución exitosa reciente |
| `DEV\verificacion\e7_esquema_ventanilla.sql` | CooperativaDB | Todos los objetos presentes |
| `DEV\e7\habilitacion_ventanilla\semaforo_habilitacion.sql` | CooperativaDB | Solo quedan filas `DECISION` o `INFO`; ninguna `REVISAR` |
| `DEV\e7\habilitacion_ventanilla\verificar_agencia_piloto.sql` | CooperativaDB; la parte 2, en SeguridadDB | Todas las filas `LISTO` o `INFO`, y al menos un CAJERO asignado |

Estado al 12-12-2026: se cumplen los dos primeros. El semáforo todavía no se ejecutó en Azure.

### 1 · Depósito y retiro (E7-03, E7-04, con E7-01)

Las instrucciones están en `DEV\e7\habilitacion_ventanilla\LEEME.md`; no se repiten aquí.

1. Si el semáforo marca `REVISAR` en el cobro por SIS: `DEV\e7\configurar_azure_e705_cobro_sis.sql`.
2. `DEV\e7\configurar_azure_e703_deposito.sql`. Decisiones D1 a D4. Escribe `CAJ_MONTO_ORIGEN_FONDOS` y, de forma opcional, las series. Con D10 ya no escribe `FUNCION_CAJA_DEPOSITO` (se detiene con 57807 si se le pide).
3. `FUNCION_CAJA_DEPOSITO` y `FUNCION_CAJA_RETIRO` en `true` para la agencia piloto, por la API de parámetros con aprobación `PAR-EDITAR`. `DEV\e7\configurar_azure_e704_retiro.sql` ya no se usa: con D10 se detiene (57807).

Los scripts se niegan a correr sin todas las decisiones y sin `@Confirmar = 1`.

**Aceptación:**
- El semáforo indica «Habilitada» en el alcance decidido y ninguna fila `REVISAR`.
- La sección 10 de `DEV\verificacion\e703_bloqueos_ventanilla.sql` está correcta.
- En el ambiente: un depósito y un retiro con comprobante, asiento con `CAJA_DEPOSITO` y `RET_EFECTIVO_CAJA`, y cuadre de la jornada.

**Dependencia:** E7-10 y E7-11 toman el prefijo común de las filas `Deposito` y `Retiro` con `Permitido=1`. Este paso va antes.

### 2 · Horarios (E7-02)

1. `DEV\e7\verificar_e702_horarios.sql` (solo lectura).
2. `DEV\e7\configurar_e702_horarios.sql` con `@Accion='CARGAR'` (decisión D5). Solo la carga inicial por acta, para claves que nunca tuvieron valor; no toca la función. Todo cambio posterior, incluido un horario propio de agencia, va por la API (`PAR-EDITAR` o `PAR-CANCELAR`).
3. `DEV\e7\verificar_e702_horarios.sql`: cada agencia con sus ocho horarios en `OK (acta)` u `OK (E0-08)`.
4. El mismo script con `@Accion='COMPROBAR'` (solo lectura) para la agencia piloto. Si responde `LISTO`, pedir `FUNCION_CAJA_HORARIO` en `true` por la API con aprobación `PAR-EDITAR`. `ACTIVAR` y `APAGAR` ya no existen (D10).

**Aceptación:**
- `FUNCION_CAJA_HORARIO` `ENCENDIDA` solo en el alcance decidido.
- Una operación fuera de horario se rechaza en el ambiente.

### 3 · Transferencia interna (E7-11)

1. `DEV\e7\verificar_e711_vent_cooperativa.sql` y `DEV\e7\verificar_e711_vent_seguridad.sql` (solo lectura).
2. En CooperativaDB:
   ```sql
   EXEC sp_set_session_context N'migration_database', N'CooperativaDB';
   EXEC sp_set_session_context N'e711_procesamiento_envio', N'<D7>';
   EXEC sp_set_session_context N'e711_procesamiento_recepcion', N'<D7>';
   ```
   Luego `DEV\e7\configurar_e711_vent.sql`. Con D10 (bandera `FUNCION_CAJA_TRANSFERENCIA` sensible y sin ningún `true`) crea las filas con `Permitido=1`; sin D10, con `Permitido=0`.
3. Encender `FUNCION_CAJA_TRANSFERENCIA` en la agencia piloto por la API con aprobación `PAR-EDITAR`. Se consulta en la agencia de origen de la transferencia.

Con D10, E7-11 tiene su bandera. El frontend no tiene pantalla de transferencia; certificar requiere esa pantalla o pruebas por la API.

**Aceptación:**
- Las filas `Transferencia_Enviada` y `Transferencia_Recibida` tienen los códigos aprobados.
- En el ambiente: una transferencia con su asiento `CUENTAS_TRANSFERENCIA_INTERNA` y el comprobante.

### 4 · Autorización por monto y comprobante (E7-06, E7-07)

No tienen script. Antes de abrir la ventanilla, por la administración:
- límites VENT (E1-11), verificables en el resultado 7 de `AUD\verificacion\e7_habilitacion_cooperativa.sql`;
- permisos `caja:aprobar-monetaria` y `trx-comprobante` (D11).

**Aceptación:**
- Una operación sobre el monto queda en espera (`202`).
- Otra persona con el permiso la aprueba y se aplica una sola vez.
- El resultado 6 de SeguridadDB no deja solicitudes `Aprobada` antiguas.
- El frontend todavía no muestra la espera (E7-06).

### 5 · Reverso (E7-08)

**Requisitos:**
- E0-08 desplegada: ya cumplido.
- Permisos `trx-reversar` y `trx-aprobar-reverso` (D11).
- Jornadas con inventario trazable (ver `docs/E7-08-reverso-transacciones.md`).

**Pasos:**
1. Verificar con `DEV\verificacion\e708_cooperativa.sql` y `DEV\verificacion\e708_seguridad.sql`.
2. Encender `FUNCION_TRANSACCION_REVERSO` por la API de parámetros, con aprobación `PAR-EDITAR`.

**Aceptación:**
- Un reverso aprobado invierte el asiento, el efectivo y la cuenta, y emite el comprobante de reverso.
- Un segundo reverso de la misma transacción se rechaza.
- Un rechazo definitivo deja `Fallida` con su código. Aparece en el resultado 9 de SeguridadDB y no en el 8.

### 6 · Aporte y pago de redención (E7-10)

**Requisitos:**
- Paso 1 hecho.
- Plantillas `APORTE_CERTIFICADO` y `APORTE_REDENCION_CAJA` vigentes: ya cumplido.
- Parámetros de aportes y redenciones: ya cumplido (5 %).
- Decisiones D8 y D9, y migraciones de D10 aplicadas.
- Subproducto `APO001-STD` activo con cupo VENT.

**Pasos:**
1. En CooperativaDB:
   ```sql
   EXEC sp_set_session_context N'migration_database', N'CooperativaDB';
   EXEC sp_set_session_context N'e710_procesamiento_aporte', N'<D8>';
   EXEC sp_set_session_context N'e710_procesamiento_redencion', N'<D8>';
   ```
   Luego `DEV\e7\configurar_e710_aportes.sql`. Con D10 las filas VENT quedan con `Permitido=1` mientras las banderas sigan apagadas; sin D10, con `Permitido=0`.
2. Verificar con `DEV\verificacion\e710_cooperativa.sql` y `DEV\verificacion\e710_seguridad.sql`.
3. Encender `FUNCION_CAJA_APORTE` y `FUNCION_CAJA_PAGO_REDENCION` por la API de parámetros, por agencia y con aprobación `PAR-EDITAR`.

**Aceptación:**
- Un aporte dentro del tope se registra con su asiento y su comprobante.
- Uno sobre el tope se rechaza.
- Una redención aprobada se paga una sola vez.
- El reverso de un aporte con liquidación aprobada queda `Fallida` con `REVERSO_NO_SOPORTADO`.

### 7 · Impuesto de comisiones (E7-05), cuando Contabilidad decida D-18

1. `DEV\e7\verificar_e705_impuesto.sql` (solo lectura).
2. `DEV\e7\configurar_e705_impuesto.sql` con `CARGAR`: solo la carga inicial por acta (porcentaje y tratamientos que nunca tuvieron valor, ni siquiera cancelado). La plantilla la aprueba Contabilidad por la API (E4-03).
3. Volver a ejecutar el verificador.
4. El mismo script con `COMPROBAR` (solo lectura). Si responde `LISTO`, pedir `FUNCION_COMISION_IMPUESTO` en `true` por la API con aprobación `PAR-EDITAR`. `ACTIVAR` y `APAGAR` ya no existen (D10).

**Aceptación:** toda comisión cobrable tiene tratamiento; si alguna es gravada, el asiento incluye el impuesto.

### 8 · Cierre

1. Repetir el paso 0. El resultado 2 de CooperativaDB debe mostrar `'true'` solo en las banderas encendidas.
2. QA funcional por historia, con evidencia (comprobante, asiento, auditoría y cuadre de jornada).
3. Solo entonces marcar la historia como **Certificada** en la [matriz](E7-matriz-habilitacion.md) y cerrar su issue.

## Fuera de este orden

- E7-14 y E7-15: implementadas en el worktree local, con migraciones, configuración y certificación pendientes en el ambiente. E7-16: falta la ejecución judicial y la definición de `CUENTAS_RETENCION_PAGO`. [Revisión de backend y base de datos](E7-interbancarias-revision-final.md).
- E7-17: implementación parcial. Falta el testigo, la aprobación de un tercero antes del ajuste y el 403 (criterios 1 a 3 de #64); después, el paquete ARQUEO de Contabilidad.
- E1-04, la cola de roles `SEG-USUARIO-ROLES`: opcional y fuera de E7.
