# E0-06 · Tareas programadas

## Cómo funciona
Cada tarea es un comando del backend:

```bash
python -m app.core.tareas ejecutar <CODIGO>
python -m app.core.tareas ejecutar <CODIGO> --por <usuario> --motivo "<por qué>"   # ejecución manual
```

- **Bloqueo**: una sola instancia a la vez por código (`sp_getapplock`). Si otra la tiene, sale `EN_CURSO` con código 0, sin hacer nada.
- **Registro**: cada ejecución queda en `Sistema.TareaEjecucion` (inicio, fin, `Exitoso`/`Parcial`/`Fallido`, procesados, modificados, código de error, quién y motivo si fue manual). Sin datos personales.
- **Manual**: exige motivo y que la tarea tenga `PermiteManual = 1`.
- **Catálogo**: `Sistema.Tarea` (descripción, programación, `VentanaEsperadaMin`, estado). Desactivar una tarea = `Estado = 'I'`.

## Estandar unico: planificador dentro de la app
Todas las tareas las dispara `app/core/tareas/planificador.py`, dentro del proceso FastAPI (arranca en el
`lifespan`). No hay web jobs. Cada 60 s:
1. Lee `Sistema.Tarea` y toma solo las de `Estado = 'A'` (una inactiva nunca corre; se relee en cada ciclo, sin reiniciar).
2. Para cada una, compara su cadencia (`registro.CADENCIAS`) con la ultima fila de `Sistema.TareaEjecucion`: si la ventana
   esta vencida, la corre en un hilo (maximo 4 a la vez) con el ejecutor existente (bloqueo `sp_getapplock` y registro).
3. Un error se registra como `tarea <codigo> no completada tipo=<Excepcion>` (sin SQL, parametros ni datos) y no afecta a las demas.

La ultima ejecucion sale de SQL, no de la memoria: un reinicio no relanza lo que ya corrio en su ventana y varias instancias
no se duplican (ademas el bloqueo por codigo deja pasar solo a una). Las tareas diarias y la anual se recuperan si la app
estuvo apagada a su hora: corren en el primer ciclo posterior (y una sola vez por ventana).

## Cadencias (hora de Ecuador)
| Codigo | Cadencia |
|---|---|
| `APR_RECUPERACION`, `APR_AUD_RELEVO`, `TIB_RECUPERACION`, `TIB_RESULTADOS`, `ATM06_RECUPERACION`, `NOT_DESPACHAR`, `TRX_VENCER_INUSUALES` | cada 60 s |
| `TIB_RECORDATORIO_NO_ENVIADAS`, `SIS_VIGILANTE`, `AUD_EVALUAR_ALERTAS`, `NOT_EVALUAR_REGLAS` | cada 300 s |
| `TIB_CONCILIACION`, `TIB_CONCILIACION_TRANSITO` | cada 900 s |
| `APR_RESUMEN_ANTIGUAS` 00:01, `CTA_ANULAR_SIN_DEPOSITO` 00:02, `CTA_INACTIVIDAD` y `CTA_LIBERAR_RETENCIONES` 00:05 | diaria |
| `TAR_VENCER` 00:10, `TAR_ANULAR_NO_RETIRADAS` 00:15, `CLI_*` 00:20-00:30 y 03:00 | diaria |
| `CRE_VENCER_APROBACIONES` 00:35, `CRE_CUOTAS_VENCIDAS` 00:40, `CRE_DEBITO_AUTOMATICO` 00:45, `CRE_MORA` 00:50, `CRE_DEVENGO` 00:55 | diaria |
| `AUD_VERIFICAR_INTEGRIDAD` 01:00, `CTA_APORTE_AUTOMATICO` 01:05, `CON_VERIFICAR_SALDOS` 01:15 | diaria |
| `AUD_ARCHIVAR` 1 de enero 02:00 | anual |

Casos especiales: `ATM06_RECUPERACION` solo se planifica con `ATM_PIN_RECOVERY_ENABLED` encendido (`registro.CONDICIONES`).
Las `CRE_*` nacen inactivas (`Estado = 'I'`); el planificador las corre cuando se activan. `CRE_MORA` exige antes
`CRE_DEBITO_AUTOMATICO` sin errores si esta activa.
`CTA_APORTE_AUTOMATICO` tambien nace inactiva y exige antes su plantilla contable ([GOB-I03](GOB-I03-aportes-automaticos.md)).
`NOT_DESPACHAR` tambien nace inactiva. Sin ella cada aviso se envia al confirmar la operacion, con sus reintentos y canal
alterno durante 20 s como maximo; lo que quede pendiente (rondas posteriores, cobranza fuera de horario o un reinicio a
mitad del envio) espera a que se active.

`CON_VERIFICAR_SALDOS` solo reporta (evento `CON_SALDO_DIFERENCIA` por cuenta y ejecucion `Parcial`). La correccion la lanza
una persona: `python -m app.modules.contabilidad.verificacion_saldos --por <id WorkOS> --motivo "<por que>"` muestra lo que
cambiaria y con `--aplicar` lo guarda, con el antes y el despues en la bitacora (`CON_SALDO_CORREGIDO`).

## Activar o desactivar
`Sistema.Tarea.Estado`: `'A'` corre, `'I'` no corre. Aplica en el siguiente ciclo (maximo 60 s). La ejecucion manual
(`python -m app.core.tareas ejecutar <CODIGO> --por <usuario> --motivo "<por que>"`) sigue disponible y tambien exige `Estado = 'A'`.

## Editar horario
`PATCH /api/v1/sistema/tareas/{codigo}/horario` (solo ADMIN; Auditoria > Monitor de tareas > Editar horario): `hora` (HH:MM, Ecuador)
en las diarias y la anual, o `intervaloSegundos` (60 a 86400, sin superar la ventana esperada) en las periodicas. Se guarda en
`Sistema.Tarea.HorarioHora` / `HorarioIntervaloSeg` (NULL = el horario del codigo), actualiza `Programacion`, queda auditado
(`SIS_TAREA_HORARIO`, con motivo) y rige en el siguiente ciclo. Las tareas criticas exigen `confirmarCritica`.
Migracion `202612162110_tareas_horario_editable` (aplicada en Azure dev).

## Alerta de tarea atrasada
Si la última ejecución correcta de una tarea es más antigua que su ventana (o nunca corrió), el vigilante escribe `TAREA_SIN_EJECUTAR` en el registro (nivel ERROR) y el evento `SIS_TAREA_SIN_EJECUTAR` en la bitácora, como máximo una vez por tarea y hora.

## Agregar una tarea
1. Funcion que devuelve `Conteo` y entrada en `TAREAS` de `app/core/tareas/registro.py`.
2. Su cadencia en `CADENCIAS` (mismo archivo): `cada(segundos)`, `diaria("HH:MM")` o `anual(mes, dia, "HH:MM")`. Una prueba exige que toda tarea tenga cadencia.
3. Fila en `Sistema.Tarea` por migracion (la prueba `test_cada_tarea_tiene_fila_en_la_migracion` lo exige), con el `Estado` inicial.
4. Opcional: condicion de configuracion en `CONDICIONES`.

## Estado
- Migracion `202611191200_tareas_programadas` **aplicada** en SeguridadDB.
- Los web jobs (`App_Data/jobs/triggered/*`) se retiraron: nunca corrieron en Azure. El planificador exige que la app este
  encendida (Always On, ver `E0-azure.md`): si Azure la duerme, las tareas se retrasan y se recuperan al despertar.

## Varias entidades

- El planificador, el comando y el vigilante recorren las entidades activas; cada una tiene sus
  ejecuciones, sus intentos y su bloqueo (la entidad 1 conserva los nombres de siempre). El fallo
  de una no detiene a las demás. `--entidad <id>` limita el comando a una.
- Globales (`app/core/tareas/catalogo.py`): `CLI_ARCHIVOS_HUERFANOS` (un solo almacén; conserva lo
  referido por cualquier entidad registrada) y `SES_CIERRE_VENCIDAS` (actividad de sesión sin
  `IdEntidad`; aplica los límites de la entidad 1). Corren una vez, en la entidad 1.
- `Sistema.Tarea` es el catálogo común. Estado y horario que cambia una entidad van en
  `Sistema.TareaEntidad` (migración `202612251430`); sin fila, vale el catálogo.
- Desplegar el código **después** de aplicar `202612251430`. Con el aislamiento (fase 4) activo,
  regenerar y aplicar la política y el rol del esquema `Sistema`.

Una tarea de un módulo que la entidad no tiene contratado no se planifica, no cuenta como
atraso y el comando la informa como `OMITIDA`; a mano por la API responde 403
`MODULO_NO_CONTRATADO`. Las base y las globales corren siempre.
