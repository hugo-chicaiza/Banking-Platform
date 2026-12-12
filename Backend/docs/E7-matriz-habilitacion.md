# E7 · Matriz de habilitación en enquohub1

Estado al 12-12-2026, contra `origin/develop` `f02df858`.

Las columnas sobre el ambiente se llenan con `scripts/sql/verificacion/e7_habilitacion_cooperativa.sql`. Es un script de solo lectura que se ejecuta en SSMS sobre CooperativaDB de enquohub1. Para los eventos de auditoría se usan los verificadores de SeguridadDB de cada historia.

Mientras ese resultado no esté adjunto, toda celda del ambiente dice **Sin verificar**. Nada de esta matriz se dedujo del ambiente. El script se probó en el laboratorio local `CooperativaDB_E7_Actual_Lab`.

Significado de las columnas:
- **Implementada:** el código del backend cumple los criterios del issue.
- **En develop:** el código está integrado en `origin/develop`.
- **Migración pendiente:** la migración SQL todavía no se aplicó en enquohub1. Se marca *Sin verificar* hasta ejecutar el resultado 1 del script.
- **Config. institucional pendiente:** faltan banderas, catálogo VENT (`Permitido`), horarios, permisos o datos de negocio.
- **Aprobación contable pendiente:** faltan plantillas, cuentas o decisiones de Contabilidad. Ver [decisiones contables](E7-decisiones-contables-pendientes.md).
- **Habilitada y validada:** la bandera y el catálogo están encendidos y hay evidencia de QA en el ambiente.

| Historia | Implementada | En develop | Migración pendiente | Config. institucional pendiente | Aprobación contable pendiente | Habilitada y validada |
| --- | --- | --- | --- | --- | --- | --- |
| E7-01 #401 Núcleo | Sí | Sí | Sin verificar (`e7401_*`) | Catálogo VENT por tipo | No | Sin verificar |
| E7-02 #51 Jornada y dotación | Sí | Sí | Sin verificar (`e702_horario_caja`, `caja_solicitudes_dotacion`) | Horarios por agencia; `FUNCION_CAJA_HORARIO` | No | Sin verificar |
| E7-03 #60 Depósito | Sí | Sí | Sin verificar (`e703_transaccion_persona`) | `FUNCION_CAJA_DEPOSITO`; QA del aviso de activación | No | Sin verificar |
| E7-04 #61 Retiro | Sí | Sí | — | `FUNCION_CAJA_RETIRO`; el frontend debe enviar el desglose en jornadas trazadas | No | Sin verificar |
| E7-05 #402 Comisiones | Sí | Sí | Sin verificar (`e705_*`) | Asociaciones de comisión (E1-12) | **Sí, solo el impuesto: D-18** | No (impuesto apagado) |
| E7-06 #403 Autorización por monto | Sí | Sí | Sin verificar (`e706_transaccion_solicitud`) | Montos máximos por agencia | No | No: falta la pantalla de espera en el frontend |
| E7-07 #404 Comprobante | Sí | Sí | Sin verificar (`comprobante_impresion`) | Permiso `trx-comprobante` | No | Sin verificar |
| E7-08 #405 Reverso | Sí; el aporte y el comprobante de reverso, solo en local | Parcial: el aporte y el comprobante están en `feat/e7-10-aporte-ventanilla`, sin integrar | Sin verificar (cuatro `e708_*`, antes del código) | `FUNCION_TRANSACCION_REVERSO`; permisos `trx-reversar` y `trx-aprobar-reverso` | No | No (bandera apagada) |
| E7-09 #53 Cuadre y cierre | Sí | Sí | Sin verificar (`e709_devolucion_parcial`) | — | Texto de #53 con `299005` | Sin verificar |
| E7-10 #406 Aporte y redención | Sí, solo en local | **No**: `feat/e7-10-aporte-ventanilla`, sin commit | **Sí**: `202612111000_e710_aporte_ventanilla` y `202612111001_e710_evento_aporte` (SeguridadDB) | Script `configurar_e710_aportes.sql` (códigos de procesamiento); `Permitido=1`; las dos banderas | **Sí**: `APORTE_CERTIFICADO`, `APORTE_REDENCION_CAJA` y hoja `3103` | No |
| E7-11 #407 Transferencia interna | Sí | Sí | Sin verificar (`e711_cupo_recepcion`) | Fila VENT `Transferencia_Enviada` con `Permitido=1`; asociaciones de comisión | No | No: no hay pantalla en el frontend |
| E7-12 #408 Consulta y fin de día | Sí, salvo el punto interbancario | Sí | Índices `IX_Transaccion_Cuenta` e `IX_Transaccion_Jornada`, fuera del repo; verificar | — | No | Sin verificar |
| E7-13 #63 Bóveda | Sí; la corrección del código está en `fix/e7-13-boveda-sin-efectivo`, solo en local | Sí, salvo la corrección del código | Sin verificar (`bovedas_ciclo_vida`) | Límites por bóveda | Contrapartidas de provisión y excedente | Sin verificar |
| E7-14 #409 Interbancaria enviada | No | No | — (no existe) | Catálogo de instituciones | **Sí**: I01 a I03, `23020505`, `11030505` | No |
| E7-15 #410 Interbancarias recibidas | No | No | — (no existe) | Depende de E7-14 | **Sí**: I04 a I06, tránsito `11050505` | No |
| E7-16 #411 Retención judicial | No | No | — (no existe) | — | **Sí**: familia `CUENTAS_RETENCION_PAGO` | No |
| E7-17 #64 Arqueo | Sí | Sí | Sin verificar | Agencias y ventana acordadas con Bóveda | **Sí**: paquete ARQUEO (`19902505`, `299005`) | No |

## Cómo completar la matriz

1. Ejecutar el script en SSMS sobre CooperativaDB de enquohub1. Guardar los cuatro resultados.
2. Ejecutar los verificadores de SeguridadDB de cada historia, por ejemplo `scripts/sql/verificacion/e710_seguridad.sql`.
3. Reemplazar cada *Sin verificar* así:
   - Resultado 1 → **Migración pendiente**.
   - Resultados 2 y 3 → **Config. institucional pendiente**: bandera en `'true'` y `Permitido=1`.
   - Resultado 4 → **Aprobación contable pendiente**.
4. Marcar **Habilitada y validada** solo con evidencia de QA en el ambiente. Una bandera encendida, por sí sola, no basta.

Las migraciones se aplican antes de desplegar el código que las consulta. En E7-08, las cuatro migraciones de inventario van antes, aunque la bandera siga apagada.
