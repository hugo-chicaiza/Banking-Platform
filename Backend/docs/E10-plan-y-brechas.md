# E10 Canal ATM: estado, brechas y planificación complementaria

Fecha de análisis: 2026-12-06. Base: `origin/develop` (680d374). Épica #3 con las
historias E10-01 (#5), E10-02 (#105), E10-03 (#102) y E10-04 (#507).

Este documento complementa los issues sin modificarlos en GitHub: las brechas que
siguen son propuestas para que el equipo las apruebe y las convierta en sub-issues.
Toda cita normativa marcada **(a verificar)** proviene de conocimiento general y debe
confirmarla cumplimiento/jurídico antes de usarse como criterio de aceptación.

## 1. Qué existe hoy (verificado en el código)

| Pieza | Estado en develop |
|---|---|
| ATM-01 ingreso del terminal (credencial `X-ATM-Credential`, PAN por SHA-256, PIN block ISO-4/HSM, JWT RS256 de 300 s, revocación, `pinVersion`) | Completo |
| ATM-02 consulta de saldo (transacción `Consulta`, gratuita, idempotente) | Completo |
| Cambio de PIN (T-06) con worker y recuperación | Completo |
| Logout con revocación | Completo |
| ATM-03 retiro | Prevalidación y selección de billetes; la ruta responde `501` |
| ATM-05 transferencia | Prevalidación; ruta `501` |
| ATM-08 reverso | Prevalidación; ruta `501` |
| Núcleo `transacciones/nucleo.py` (`ejecutar_operacion`, `AdaptadorCanal`) | Existe (ventanilla y SIS lo usan) |
| `TipoTransaccionCanal`: fila `Retiro`/`ATM` con asiento `ATM_RETIRO` y procesamiento `010000` | Sembrada (E7-01) |
| Familias contables `RET_EFECTIVO_ATM`, `DOT_ATM`, `DEV_ATM`, `ATM_FALTANTE`, `ATM_SOBRANTE` | Definidas en E4-03; la plantilla vigente es un dato de cada ambiente |
| Plantilla `ATM_FALTANTE` y cuenta `19902515` | Aprobada en Dev (E4-01) |
| Bóveda: movimientos `AbastecimientoATM` / `RemanenteATM`, inventario por denominación, solicitudes con segunda persona (BOV-04) | Existe |
| Terminales (ATM-10/11/12/13), abastecimiento, descarga, cuadre (ATM-14..17) | **No existían** |
| Reverso de ventanilla (E7-08 / `reversar_operacion`), comisiones E7-05 | Reverso TRX-03 existe sin ATM; comisiones por `parametros.service.comision` |
| E10-04 redes de pago | No existe |

## 2. ¿Los issues cubren el funcionamiento real de un ATM con la plataforma?

Cubren bien el camino feliz (retiro, transferencia, reverso, terminales, abastecimiento,
cuadre). **No cubren** lo que un cajero real y su autorizador hacen a diario. Las brechas,
por prioridad:

### 2.1 Críticas (sin ellas el canal pierde dinero o genera disputas)

1. **Identidad del reverso.** ATM-08 exige idempotencia por `registroUnico` del reverso,
   pero su request no lo trae. Un reverso real (ISO 8583 MTI 0400/0420) se identifica por
   los elementos de datos de la transacción original (STAN, RRN, fecha). Propuesta
   implementada: la clave del reverso es **la transacción original** (ya hay un índice
   único "un reverso por original"); repetirlo devuelve el mismo comprobante.
2. **Resultado ambiguo y tiempo de espera.** Si la respuesta del host se pierde, el terminal
   no sabe si hubo débito. Hace falta (a) reintentar el mismo `registroUnico` y recibir el
   comprobante original (implementado), y (b) un **reverso por tiempo de espera** y una
   **consulta de estado** de la operación. Propuesta: `GET /atm/retiros/{registroUnico}`
   (solo el terminal/sesión que la originó).
3. **Confirmación de dispensación.** El commit SQL no prueba que el efectivo salió.
   Un ATM real distingue: dispensado total, parcial, no dispensado y **billetes
   retenidos (retract)**. Propuesta: el reverso lleva `montoDispensado`; se devuelve a la
   cuenta solo lo no entregado y los billetes retenidos se registran en una cola de
   conciliación, **no** vuelven a las gavetas a ciegas (decisión pendiente, ver dudas).
4. **Doble custodia en abastecimiento con `autorizadoPor` en el cuerpo.** ATM-14 lo recibe
   del cliente. Una segunda persona debe autenticarse por sí misma (flujo de solicitudes
   con aprobación independiente de BOV-04/E0-08), no ser un id declarado. *(ASVS 2.3.1;
   PCI DSS 4.0 req. 7 y 8)*.
5. **Saldo inicial del cuadre enviado por el cliente (ATM-15).** El teórico debe salir del
   efectivo registrado en las gavetas y del libro (`11010515`), no de un número que teclea
   el supervisor. Se implementa calculado; `saldoInicial` solo se acepta como verificación.
6. **Estado del terminal en cada operación.** E10-02 criterio 2 ("fuera de servicio rechaza
   operaciones") exige leer `ATM.ATM.Estado` en cada operación, no solo al abrir sesión.
   Además, al pasar un terminal a no-activo se **revocan sus sesiones vigentes**.
7. **Cuadre con reversos y efectivo retenido.** La fórmula
   `inicial + abastecimientos − retiros` ignora reversos y billetes retenidos.

### 2.2 Altas

8. **Código `65` (frecuencia) sin error HTTP** (ATM-03 lo menciona sin mapeo). Se propone
   `422 LIMITE_FRECUENCIA_EXCEDIDO`.
9. **Intentos de PIN y retención de tarjeta.** ATM-01 ya cuenta intentos fallidos y bloquea
   la tarjeta; falta definir **retención física de tarjeta** y el evento `ATM_TARJETA_RETENIDA`.
10. **Notificación al cliente** de cada operación del canal (SMS/correo) y alerta de operaciones
    inusuales. El repo ya tiene un WebJob de alertas **sin activar** (cuida el crédito de
    Azure); la notificación queda como historia nueva y depende de esa decisión.
11. **Mínimo de efectivo por gaveta y alerta de reabastecimiento** (cassette bajo).
12. **Vocabulario de estados.** E10-02 dice activo/fuera de servicio/retirado; ATM-10/12 usan
    A/I/M. Implementado: `A` activo, `I` fuera de servicio, `M` mantenimiento, `R` retirado.
13. **Conciliación del diario electrónico del terminal** (journal) contra el host al cierre del
    día: base de las disputas de clientes.
14. **Reportes**: operaciones por terminal, rechazos por código de respuesta, disponibilidad.
15. **Eventos de auditoría** del terminal y gavetas (`ATM_TERMINAL_EDITADO`, `ATM_ABASTECIMIENTO`,
    `ATM_DESCARGA`, `ATM_CUADRE`, `ATM_OPERACION`, `ATM_RECHAZADA`): deben existir en
    `Auditoria.TipoEvento` (migración de SeguridadDB).

### 2.3 Decisiones de alcance a registrar

16. **Interfaz con el terminal.** Hoy es HTTP/JSON con credencial por terminal (simulador). Un
    terminal real habla ISO 8583 contra un switch. Se declara fuera de alcance de E10 y se
    propone una historia de "pasarela ISO 8583" cuando exista un proveedor de terminales.
17. **Depósito en cajero** (`ATM_DEPOSITO` existe como evento de auditoría) fuera de E10.
18. **Mutual (segmento 3):** la tarjeta de crédito queda como demostración (E3-05, D-13).

## 3. Estándares aplicados en la implementación

### PCI DSS 4.0 / PCI PIN
- **3.3 / 3.4**: no se guarda PAN completo ni datos sensibles de autenticación en las
  transacciones del ATM; solo número enmascarado e ID interno de tarjeta (E10-01 CA3).
- **PCI PIN**: el PIN solo viaja como PIN block cifrado y nunca se registra ni se devuelve.
- **7 y 8**: segregación de funciones (registra ≠ autoriza), identificación individual del
  personal, credencial individual por terminal.
- **10**: bitácora inmutable de eventos (usa la bandeja de auditoría, dentro de la misma
  transacción del dinero).
- **6.2/6.4**: validación de entrada estricta, sin SQL dinámico con datos del usuario.

### OWASP ASVS (numeración 5.0 usada por el repo)
- 2.3.1 / 2.3.4: flujo de negocio con segunda persona y control de concurrencia (bloqueos en
  orden fijo, idempotencia).
- 5.1.1: validación de esquema de archivos (E10-04).
- 16.2.5: no registrar datos sensibles.
- Respuestas de error uniformes (ProblemDetails) sin detalle interno.

### Ecuador **(a verificar por cumplimiento/jurídico)**
- Código Orgánico Monetario y Financiero y normativa de la **JPRF** sobre tarifas de servicios
  financieros (cargo máximo por servicio; el repo ya referencia la Res. 165-2015-F art. 12).
- Normativa de la **SEPS** para entidades del segmento 3 (la cooperativa) sobre seguridad de
  canales electrónicos, límites y notificaciones.
- **Ley Orgánica de Protección de Datos Personales (2021)**: minimización del PAN/titular en
  logs y comprobantes.
- Comprobantes y plazos de conservación de registros de transacciones.
- Calendario/hora de Ecuador continental (ya usado por el núcleo: `SA Pacific Standard Time`).

No se citan números de resolución de memoria: el equipo normativo debe completarlos.

## 4. Plan complementario (historias propuestas)

| ID propuesto | Título | Depende de | Estado en esta entrega |
|---|---|---|---|
| E10-01a | Retiro ATM por el núcleo (adaptador `AdaptadorATM`) | E7-01, E4-03 | Implementado |
| E10-01b | Transferencia ATM por el núcleo | E10-01a, caja/transferencias | Pendiente: ver dudas (comisión y destino) |
| E10-01c | Reverso ATM con dispensación parcial y efectivo retenido | E10-01a | Parcial |
| E10-01d | Consulta de estado de operación y reverso por tiempo de espera | E10-01a | Propuesto |
| E10-02 | Terminales y gavetas (GET/POST/PATCH/estado, GET gavetas) | — | Implementado (back) |
| E10-02b | Mínimo por gaveta (alerta de reposición) | E10-02 | Pendiente. La revocación de sesiones no hace falta: cada operación lee `ATM.ATM.Estado`. |
| E10-03a | Cuadre y arqueo con asiento de faltante/sobrante | E10-02 | Implementado |
| E10-03b | Abastecimiento y descarga con segunda persona | E7-13, E10-02 | Parcial: ver dudas |
| E10-04 | Redes de pago | E10-01 | Solo diseño |
| E10-05 | Notificación al cliente y alertas | WebJob de alertas | Propuesto |
| E10-06 | Conciliación del diario electrónico del terminal | E10-01 | Propuesto |
| E10-07 | Pasarela ISO 8583 | proveedor | Propuesto |

## 5. Diseño de E10-04 (sin código en esta entrega)

Cuenta de control única por concepto (`16909005`, `25909010`) y detalle por `IdRed` en
`ATM.PartidaRed`; liquidación por archivo CSV con validación de esquema (columnas y tipos,
422 sin aplicar nada), emparejamiento por referencia (RRN/STAN/autorización), huella SHA-256
del archivo para rechazar la segunda importación, aplicación asíncrona con aprobación
(`CON-RED-LIQUIDAR`), y verificación diaria que bloquea el cierre (E4-06) si el saldo de
control difiere de la suma de partidas abiertas. Prerrequisito: el retiro ATM por el núcleo
con la partida por red cuando la tarjeta o el cajero son de otra entidad.

## 6. Decisiones de implementación tomadas por defecto

Todas están listadas en `E10-dudas.md` con su alternativa para que puedan revertirse.


## Estado al cierre de esta sesión

Hecho (commits locales, sin push): terminales y gavetas (ATM-10..13), retiro por el núcleo (ATM-03),
reverso por el motor contable (ATM-08), abastecimiento/descarga con doble custodia (ATM-14, rutas
`/atm/terminales/{id}/abastecimientos|descargas`, `/atm/solicitudes-efectivo/...`), migración.
Pendiente: transferencia ATM-05 (cerrada, ver D-12), movimientos ATM-07, cuadre y arqueo del cajero
(E10-03 completo), mínimo por gaveta, frontend, y ejecutar todo contra SQL Server de pruebas (D-03).
