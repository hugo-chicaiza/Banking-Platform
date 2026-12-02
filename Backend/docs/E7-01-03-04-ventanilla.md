# E7-01 · E7-03 · E7-04 — Núcleo monetario, depósito y retiro en ventanilla

Estado del backend y la base de datos al 2026-12-01 en `feat/e7-ventanilla-deposito-contable`.
Alcance: solo E7-01, E7-03 y E7-04. De E6 (E6-01, E6-07) se **consume** lo que existe en
develop, sin modificarlo. Complementa `CAJ-09-deposito-contable.md`.

Evidencia **SQL** = prueba contra SQL Server local con el esquema institucional exportado
(`CooperativaDB_E7_Actual_Lab`), sin dobles. **Unit** = prueba unitaria. Un criterio solo figura
como *Cumplido* si está implementado completo; si no, *Parcial*, *Pendiente* o *Bloqueado*.

## 1. Núcleo `ejecutar_operacion` (E7-01)

`transacciones/nucleo.py` decide el orden y la frontera transaccional de toda operación de dinero.
Los adaptadores aportan solo lo propio del canal:

| Fase | Núcleo (una sola implementación) | Ventanilla (`caja/service.AdaptadorVentanilla`) | SIS (`transacciones/sistema.AdaptadorSistema`) |
| --- | --- | --- | --- |
| Canal | `verificar_canal`: el Id debe ser del canal del adaptador | — | — |
| Reloj | Una lectura del reloj SQL (Ecuador continental) | — | — |
| Habilitación | Llama al adaptador | Bandera `FUNCION_CAJA_*` | Catálogo SIS |
| Idempotencia | Clave por (canal, clave), huella y resultado; tipo, cuenta y monto (`validar_repeticion`) | + jornada y cajero | — |
| Bloqueos | Contexto → cliente titular → cuenta → contadores → cuentas contables | Jornada y alcance (rol, dueño) | Ninguno propio |
| Fecha contable | `fecha_contable`: una vez, con `resolver_id_fecha_contable` | — | — |
| Validaciones comunes | Tipo, estado de cuenta, `cuenta_operable`, permitido en el canal, activación (servicio E6 sin cambios) | Desglose, persona presente (E6-01) | — |
| Tres capas y autorización | `usp_AutorizarOperacion` con fecha contable, institución (E1-11), subproducto y cuenta, cliente presente, fondos, saldo mínimo, comisiones | Efectivo de la caja | Sin cupos (exención en el SP) |
| Segunda persona | `RequiereAprobacion` del autorizador → el adaptador solicita (202) | Solicitud E0-08 | No admite |
| Catálogo | `configuracion_canal` (procesamiento, asiento, movimiento, prefijo) | + movimiento y asiento esperados | + canal sin jornada |
| Registro | Numeración (adaptador), transacción, movimiento, comisiones, `contabilizar_por_plantilla`, auditoría | Persona presente, efectivo, comprobante | Resultado propio, evento `TRX_OPERACION` |
| Rechazos | `Rechazada` en commit propio con `TRX_RECHAZADA` | Rechazo sin cuenta | — |
| Prevalidación | `prevalidar`: mismas validaciones, transacción siempre revertida | — | — |

**¿Quedan duplicados entre ventanilla y SIS?** No en idempotencia, validaciones comunes, fecha
contable, bloqueos, tres capas, catálogo ni contabilización: se eliminaron la fecha contable propia
de cada adaptador, las comparaciones de tipo/cuenta/monto, la lectura del catálogo y la
contabilización repetidas. Lo que sigue separado es política de canal deliberada: la numeración
(ventanilla emite comprobante por agencia `VEN-001-…`; SIS, `SIS-fecha-secuencial`) y el
resultado (comprobante de caja vs. resultado interno).

## 2. `usp_AutorizarOperacion` (202612021400, autorizado solo en el laboratorio)

**Consumidores** (todos por `transacciones/repository.autorizar_operacion`; ningún objeto SQL lo
llama, ni en el laboratorio ni en Azure): núcleo E7 (ventanilla, SIS, prevalidación), ATM
prevalidación de retiro, ATM consulta de saldo (`Consulta`, monto 0) y ATM transferencias.

**Compatibilidad:** los parámetros nuevos son opcionales; los consumidores ATM llaman igual que
antes. Prueba de regresión SQL: 10 escenarios con la forma de llamada ATM (consulta 0, depósito,
retiro, 61, 51, 05, 14, comisión aplicada, `Cobro_Comision`, SIS sin catálogo) dan **exactamente**
la misma respuesta con la versión nueva y con la anterior, restaurada por el `.down.sql`.
La lógica del SP en el laboratorio es la de Azure más 202612011500 (comparado en solo lectura:
solo difieren corchetes, espacios y ese parche); la migración verifica los bloques esperados y
aborta si no coinciden.

**Capas nuevas:**

- Fecha contable (`@IdFechaContable`): ventanas de día y mes de los cupos por día contable.
- Institución (E1-11, `Parametros.LimiteOperacion`): máximo por operación y diario; umbral de
  segunda persona (`@RequiereAprobacion`). La precedencia (agencia > grupo > global) replica la de
  `cuentas.repository.limite_institucional` de E1-11; una prueba SQL compara ambas en 5
  combinaciones. Si E1-11 cambia la precedencia, hay que cambiar ambas (ver §7).
- Subproducto y cuenta: `fn_CupoVigenteFecha` (el menor de ambos); `@CapaLimite` indica cuál.
- Cliente presente (`@IdClientePresentante`, débitos): titular y presentante deben estar
  `Activo`. Que el presentante sea titular o autorizado vigente lo decide E6-01 en la aplicación.
- SIS: sin cupos de subproducto, cuenta ni institución **solo** si el canal es SIS sin jornada y el
  tipo está permitido para SIS en `TipoTransaccionCanal`. Fondos, saldo mínimo, restricciones y
  estado se aplican igual (SQL).

**Nadie puede usar SIS desde una operación externa:** el cuerpo de ventanilla rechaza cualquier
campo extra (`idCanal` incluido); el canal sale de la configuración y el núcleo verifica que su
código sea el del adaptador (ventanilla con el Id de SIS → 503 sin tocar nada); `ejecutar_interna`
no tiene ruta HTTP; el SP exige el tipo en el catálogo SIS.

## 3. Matriz de criterios de aceptación

### E7-01 (#401)

| # | Criterio | Estado | Evidencia |
| --- | --- | --- | --- |
| 1 | Depósito de 100,00 completo en un commit con comprobante de agencia | Cumplido | SQL `test_caj09_contabiliza_deposito_sql` |
| 2 | Misma clave y contenido → primer resultado | Cumplido | SQL |
| 3 | Sin plantilla → nada cambia | Cumplido | SQL |
| 4 | 1.000 / 800 / 500 → retiro de 600 rechazado | Cumplido | SQL (`Rechazada`, 61) con las capas en el SP |
| 5 | Rechazada visible con código, sin movimientos | Cumplido | SQL + Unit `solo_rechazos` |
| 6 | Auditoría no disponible → no ocurre | Cumplido | SQL |
| 7 | Campos del sistema (incluido el canal) en el cuerpo → rechazo | Cumplido | Unit |
| 8 | Dos cajeros → comprobantes consecutivos | Cumplido | SQL |
| — | `ejecutar_operacion` centraliza idempotencia, fecha, validaciones, autorización, bloqueos, registro, asiento, auditoría | Cumplido | §1 |
| — | Concurrencia: dos retiros; depósito y retiro simultáneos | Cumplido | SQL |
| — | Canal `SIS` sin jornada ni cupos | Cumplido en el laboratorio | SQL `test_operacion_interna_sis_sql`, `test_sis_sin_cupos_solo_con_el_tipo_permitido`. En Azure requiere aplicar 202612021400 (autorización) |
| — | `usp_AutorizarOperacion`: tres capas por fecha contable, cliente, autorizado, comisiones | Cumplido en el laboratorio | SQL `test_autorizador_sql_local.py` (4 pruebas, regresión incluida). Autorizado: lo decide E6-01 (no se reconstruye en SQL). Comisión con su Id: E7-05 en la aplicación |

### E7-03 (#60)

| # | Criterio | Estado | Evidencia |
| --- | --- | --- | --- |
| 1 | Pendiente mínimo 20: activa; 10 → `MONTO_BAJO_APERTURA` | Cumplido | SQL |
| 2 | Tercero con nombre y documento; origen de fondos sobre el parámetro | Cumplido (valor del parámetro pendiente, §6) | SQL |
| 3 | Sobre el límite de efectivo: se acepta y se pide devolver | Cumplido (backend) | SQL |
| 4 | Pantalla "este depósito activa la cuenta" | Fuera de alcance (frontend) | Backend: `activaCuenta` |
| — | Prevalidación sin efectos | Cumplido | SQL (11 contadores y estado intactos); Unit |
| — | Prevalidación solo para el CAJERO dueño de la jornada | Cumplido | Matriz de roles + Unit (403/404/401) |
| — | Series por `CAJ_SERIES_DENOMINACIONES` | Cumplido (backend; valor pendiente, §6) | SQL + Unit |

### E7-04 (#61)

| # | Criterio | Estado | Evidencia |
| --- | --- | --- | --- |
| 1 | Ni titular ni autorizado → 422 `PERSONA_NO_AUTORIZADA` | Cumplido | SQL (tercero y autorizado revocado) |
| 2 | Disponible 50 y comisión 0,45 → rechazo con el total | Cumplido | SQL + Unit |
| 3 | Ventanilla sin efectivo → 409 | Cumplido (código vigente `EFECTIVO_INSUFICIENTE_EN_CAJA`) | SQL |
| 4 | Dos retiros simultáneos | Cumplido | SQL |
| — | Retira un autorizado vigente con **su propio** documento | Cumplido | SQL `test_persona_origen_fondos_exceso_y_documento_sql`: autorizado `Firmante` vigente retira con su tipo y número → 201, persona `Autorizado`; con el documento del titular → `DOCUMENTO_NO_COINCIDE` |
| — | Autorizados por el servicio de E6-01 | Cumplido | `cuentas.service.listar_autorizados` (sin consulta propia) |
| — | Retiro final de cierre sin saldo mínimo | **Bloqueado** (E6-07) | §5 |

## 4. Idempotencia multicanal (sin `ClaveIdempotencia uniqueidentifier` ni `HashContenido`)

`Transaccion.ClaveIdempotencia varchar(64)` única por (IdCanal, clave) admite el `registroUnico` de
12 caracteres y claves UUID de otros canales sin cambiar el contrato. La huella y el resultado van
juntos en `ReintentoVentanilla` (ya desplegada; su llave es la transacción, no el canal). Una
`HashContenido` en `Transaccion` duplicaría esa huella; la clave `uniqueidentifier` obligaba a
cambiar el contrato. SIS usa el mismo mecanismo (prueba SQL de replay y 409).

## 5. Retiro final de cierre — bloqueado por E6-07

**Dependencia.** El cierre E6-07 (`cuentas/cierre.py`, `CTA-CERRAR`) exige saldo cero en
`preparar` y en `cerrar`; no tiene paso de liquidación. Sin un artefacto de E6-07 que acredite
"retiro final autorizado", E7 no puede exceptuar el saldo mínimo sin confiar en el cliente. No se
implementó nada en E6 ni una excepción en E7.

**Lo que necesitaría de E6-07 (decisión de su responsable):**

1. Liquidación aprobada por segunda persona, ligada a la solicitud `CTA-CERRAR`, con monto fijado
   al aprobar, vencimiento y uso único. Por ejemplo, una tabla propia de E6-07:

   ```sql
   CREATE TABLE Cuentas.LiquidacionCierre (
       IdLiquidacion bigint IDENTITY PRIMARY KEY,
       IdCuenta int NOT NULL REFERENCES Cuentas.Cuenta(IdCuenta),
       IdSolicitudCierre bigint NOT NULL UNIQUE,
       Monto decimal(18,2) NOT NULL CHECK (Monto > 0),
       Estado varchar(10) NOT NULL CHECK (Estado IN ('Aprobada','Ejecutada','Anulada')),
       IdTransaccion bigint NULL, AprobadoPor int NOT NULL,
       FechaAprobacion datetime2 NOT NULL, VenceEn datetime2 NOT NULL);
   CREATE UNIQUE INDEX UX_LiquidacionCierre_Vigente
       ON Cuentas.LiquidacionCierre(IdCuenta) WHERE Estado = 'Aprobada';
   ```

2. `lista_cierre` que admita saldo positivo solo como "liquidable" (retenido en cero y las demás
   verificaciones en `Cumple`), y el cierre definitivo cuando el saldo quede en cero.
3. Un servicio que E7 pueda consumir: obtener la liquidación aprobada y vigente de una cuenta con
   bloqueo y marcarla ejecutada una sola vez.

**Integración que haría E7 cuando exista (diseño, sin código hasta que E6-07 lo entregue):**

- El adaptador de ventanilla consulta ese servicio por la cuenta (nunca por un dato del cuerpo; el
  cuerpo ya rechaza campos extra, prueba `test_retiro_no_acepta_banderas_de_cierre_desde_el_cuerpo`).
- Con liquidación: solo el titular, solo el monto exacto que deja la cuenta en cero; cualquier otro
  débito de esa cuenta se rechaza.
- El SP recibiría `@IdLiquidacionCierre` y omitiría **solo** `SALDO_MINIMO` tras validar la fila;
  E7 marca la liquidación ejecutada en la misma transacción del retiro.

## 6. Valores institucionales — evidencia encontrada (no configurados)

| Valor | Evidencia | Estado |
| --- | --- | --- |
| `CAJ_MONTO_ORIGEN_FONDOS` | Issue #60: 10.000 USD "a confirmar". Normativa: la JPRF/SEPS exige debida diligencia en depósitos de cooperativas **superiores a** USD 10.000 y la UAFE recibe el RESU por operaciones **iguales o superiores** al umbral ([Primicias](https://primicias.ec/noticias/economia/cooperativas-control-lavado-activos), [Norma PLA SEPS](https://www.seps.gob.ec/wp-content/uploads/NORMA-CONTROL-EN-PLA-PARA-OEPS.pdf), [análisis RFD](https://rfd.org.ec/repo/analisis-ley-activos.pdf)). Fuentes secundarias; no se encontró el texto oficial de la declaración de licitud | Propuesta: 10.000 USD. El código exige la declaración con monto **≥** umbral; cumplimiento debe confirmar valor y si es ≥ o > |
| Código de procesamiento de `Cobro_Comision` por SIS | Sin evidencia: Azure no tiene transacciones históricas (consulta agregada), no hay documento institucional; ISO 8583 no fija un código para cargos internos | Pendiente de decisión institucional |
| `CAJ_SERIES_DENOMINACIONES` | Catálogo de denominaciones en Azure (0,01 a 100,00) y tabla `BilleteSerie`; sin norma ni documento que diga qué billetes exigen serie | Pendiente de decisión institucional |
| `FUNCION_CAJA_DEPOSITO` / `FUNCION_CAJA_RETIRO` | Banderas creadas apagadas | Encender es decisión institucional |

## 7. E1-11 (#368) y E6

- La migración mixta `202611301630_parametros_e111` se retiró de E7 (y de la rama E1-11): sus
  cambios de feriados no aplican tras #619. Los límites llegan por la rama E1-11 con
  `202612030900_e111_limites_operacion` y `202612030900_e111_limite_evento` (ver
  `E7-inventario-migraciones.md` §6). E7 solo lee `Parametros.LimiteOperacion`. La precedencia institucional ahora la aplica el SP con la misma
  regla que `cuentas.repository.limite_institucional` (E1-11), verificada por SQL. Recomendación
  para E1-11: exponer esa selección como función SQL propia para que haya una sola fuente.
- E6-01: se consume `cuentas.service.listar_autorizados`; se eliminó la consulta propia
  `cliente_puede_retirar`. E6-07: sin cambios (§5). `activar_si_corresponde` se usa sin modificar
  (en la prevalidación, dentro de un punto de guardado que se revierte).
- E4-06: el motor de asientos ya consulta `repository.dia_cerrado`.

## 8. Migraciones pendientes en Azure (no ejecutadas)

Inventario definitivo, con dependencias, estado en Azure, reversión, autorizaciones y procedimiento:
**`docs/E7-inventario-migraciones.md`**. Resumen del orden:

- CooperativaDB: `202612030900_e111_limites_operacion` (rama E1-11; opcional para E7) → `202612011200` → `011300` →
  `011400` → `011450` → `011500` (SP) → `011600` → `021000` → `021100` → `021200` → `021300` →
  `021400` (SP). `010900` y `011000` ya están en Azure.
- SeguridadDB: `202612011100` → `202612021005` → `202612021010`.

Todas exigen confirmar la base destino y son idempotentes; las reversiones se niegan si hay datos
de operación. Ensayado sobre una copia desechable del laboratorio (reversión y reaplicación ×2).
Configuración: `scripts/sql/e7/configurar_azure_e7.sql`. Verificación:
`scripts/sql/verificacion/e7_esquema_ventanilla.sql` (solo lectura).

## 9. Fallo intermitente de integración SQL (resuelto)

**Síntoma.** `test_caj09_contabiliza_deposito_sql[Activa]`, retiros simultáneos de 200 desde las
jornadas de los cajeros 7 y 8: a veces el resultado era `(201, EFECTIVO_INSUFICIENTE_EN_CAJA)` en
lugar de `(201, FONDOS_INSUFICIENTES)`.

**Causa raíz** (historial de la jornada 6 en el laboratorio). La jornada del cajero 8 era
**persistente** entre corridas: cada corrida le sumaba 100 (depósito), le restaba 20 (retiro con
comisión) y le restaba 200 solo si su retiro ganaba la carrera. Su efectivo derivaba como una
caminata aleatoria. Con menos de 200 y ganando la carrera, ese retiro veía los fondos completos
(pasa `usp_AutorizarOperacion`), se rechazaba por efectivo y el de la otra caja se completaba.
El código hace lo correcto; la prueba dependía de datos acumulados. Es la misma familia que el
caso anterior de `DineroInicial = 0` con dotación inicial de 500: el efectivo de partida de
`calcular_totales` es `DineroInicial`, no la dotación `INICIAL`.

**Revisión de cada punto:**

| Punto | Resultado |
| --- | --- |
| `DineroInicial` vs. dotación inicial | Hoy coinciden en todas las jornadas del laboratorio (0 inconsistencias). La prueba lo verifica antes de usar cada jornada (`dinero_inicial_consistente`) |
| Aislamiento de fijaciones | Jornadas de los cajeros 8, 10, 11, 12 y 13 nuevas en cada corrida (`tests/e7_jornadas.jornada_nueva`): cierra la anterior y abre otra con efectivo conocido |
| Contaminación unitaria → integración | No hay: las pruebas unitarias usan conexiones simuladas y las de ATM prohíben `pyodbc.connect` |
| Orden de bloqueos | Jornada → cliente → cuenta en ambos retiros; el segundo espera el commit del primero y ve el saldo nuevo (prueba de retiros simultáneos y de depósito + retiro) |
| Concurrencia de retiros | Correcta: uno se completa; el otro se rechaza por fondos, o por efectivo si su caja no alcanza |
| Orden fondos → efectivo | Fondos (SP) antes que efectivo (custodio). Prueba determinista nueva `test_efectivo_caja_sql_local.py`: caja sin efectivo → 409 sin consumir saldo; misma cuenta en caja con efectivo → 201; siguiente → 422 por fondos |
| Repetibilidad | 5 corridas completas seguidas en verde tras la corrección. No se cambió ninguna expectativa: se añadió la precondición "ambas cajas pueden pagar 200" |

Pendiente menor: la prueba de jornadas tempranas crea por diseño una jornada abierta y otra
cancelada por corrida con un usuario aleatorio; no afectan a otras pruebas, pero se acumulan en el
laboratorio.

## 10. Cómo probar

```powershell
$tmp = Join-Path $env:LOCALAPPDATA ("pytest-e7-" + [guid]::NewGuid().ToString("N"))
foreach ($v in "E7_CAJ09_EXPORTACION_SQL","E7_CAJ11_EXPORTACION_SQL","E7_LIMITES_EXPORTACION_SQL",
               "E7_COMISIONES_EXPORTACION_SQL","E7_APROBACIONES_EXPORTACION_SQL","E7_NUMERACION_SQL") {
    Set-Item "env:$v" "1" }
python -m pytest tests/integration/test_caj09_exportacion_sql_local.py `
  tests/integration/test_numeracion_ventanilla_sql_local.py `
  tests/integration/test_persona_ventanilla_sql_local.py `
  tests/integration/test_sistema_sql_local.py `
  tests/integration/test_autorizador_sql_local.py `
  tests/integration/test_efectivo_caja_sql_local.py --basetemp="$tmp" -p no:cacheprovider
```

`test_autorizador_sql_local.py` baja y vuelve a subir 202612021400 en el laboratorio para la
regresión; al terminar deja la versión nueva aplicada.

## 11. Estado al cerrar esta etapa

- Cumplido: E7-01 (núcleo, idempotencia, tres capas, SIS en laboratorio), E7-03 (backend) y E7-04
  (backend) salvo lo indicado.
- **Bloqueado:** retiro final de cierre (E6-07, §5). No se implementó nada de E6.
- **Requiere autorización para Azure:** migraciones 7 y 13 del inventario (SP compartido).
- **Decisiones institucionales:** umbral de origen de fondos, código de procesamiento del cobro
  SIS, billetes con serie y encendido de banderas (§6).
- Frontend fuera de alcance.
