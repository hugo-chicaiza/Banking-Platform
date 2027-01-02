# E2-01 · D-17 y capital de cuenta corriente

En Dev, `CTA-COR` tiene vigente `21011005` como cuenta de capital. Está activa, es imputable y carece de hijas. La migración original de E3-05 establece `SoloAutomatica=1`; Dev devolvió `0`. El parche `202612031620_e201_capital_corriente_solo_automatica` alinea ese indicador. El `down` actúa únicamente si el `up` cambió el valor en esa base. Ambas direcciones requieren confirmar el contexto de la base.

## Origen y prevención

La migración `202611201000_cuentas_producto.up.sql` daba de alta `21011005` con `SoloAutomatica=1` y lo asignaba al producto anterior `COR001`. El inventario del 28 de noviembre registró esa configuración. La fila de Dev con ID 1225 se creó el 29 de noviembre a las 02:07:04 (Ecuador), con `CreadoPor`, `ModificadoPor` y `FechaModificacion` nulos. El script `20261129_activacion_subproductos_dev.sql` busca la cuenta existente para asociarla a `CTA-COR`. El reinicio de productos de [#570](https://github.com/hugo-chicaiza/Banking-Platform/pull/570) podía borrar auxiliares de capital sin dependencias. La evidencia disponible no identifica el comando que recreó la fila.

E2-02 omitía `SoloAutomatica` en el alta genérica y SQL Server aplicaba el valor por defecto `0`. E3-05 permitía asignar el auxiliar sin comprobar el indicador. En la consulta de Dev del 3 de diciembre, los otros auxiliares activos e imputables de las ramas de capital de depósitos, `21013505` y `21013510`, tenían el indicador en `1`. `3103` corresponde al capital de certificados de aportación y queda fuera de esta regla.

Aplicar primero la corrección puntual `202612031620` y después `202612031660_e201_proteger_capital_depositos`. El prefijo `202612031630` queda para el movimiento de Caja de E7-08. La segunda migración usa las ramas configuradas para el rol `CAPITAL` de ahorro y corriente. Protege las altas imputables y las cuentas que pasan a ser imputables. Rechaza nuevas asignaciones o renovaciones que señalen a un auxiliar sin protección, y permite terminar una asignación previa. Su `down` retira los controles nuevos y conserva los indicadores ya fijados durante su vigencia. Los scripts no modifican saldos ni asientos.

## Líneas de cuentas agrupadoras en Dev

| Cuenta | Origen | Débitos | Créditos |
| --- | --- | ---: | ---: |
| `110105` | 6 líneas históricas contabilizadas | 170.010,00 | 50.060,00 |
| `110105` | Reclasificación ejecutada | 0,00 | 273.375,63 |
| `210135` | Reclasificación ejecutada | 162.646,76 | 0,00 |

El asiento `20261117-001-000001` debitó y acreditó USD 436.022,39 en total. En Azure Dev, las siete líneas de `E201.LineaReclasificacion` concilian por cuenta, sentido y monto con el asiento ejecutado. El efectivo se distribuyó en USD 262.955,63 de Bóveda, USD 560,00 de VENT y USD 9.860,00 de ATM. El ahorro se distribuyó en USD 86.646,76 y USD 76.000,00. El asiento de apertura existente, `20260601-001-000001`, debitó `110310` y acreditó `3103` por USD 500.000,00. Sus líneas no respaldan el residual de `110105` ni el de `210135`.

| Cuenta | Extracción previa, debe | Extracción previa, haber | Neto según naturaleza | Líneas previas presentes en Dev | Neto previo al corte en Dev | Diferencia |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `110105` | 402.635,63 | 129.260,00 | 273.375,63 deudor | 6 de 862 | 119.950,00 deudor | 153.425,63 |
| `210135` | 82.352,42 | 244.999,18 | 162.646,76 acreedor | 0 de 859 | 0,00 | 162.646,76 |

En la extracción anterior al corte `ac01-completar-readonly.json`, los saldos guardados de ambas cuentas coinciden con la suma de sus líneas y con el monto de origen del corte. Las seis líneas de efectivo sobrevivientes coinciden por identificador, cuenta, monto, sentido y asiento. Los otros 856 identificadores de efectivo y los 859 de ahorro están ausentes de Dev. Esto explica la diferencia entre conjuntos de datos. Los archivos locales de creación y carga revisados no permitieron identificar el comando que cargó los saldos de Dev ni reconstruir su trazabilidad exacta. En [#457](https://github.com/hugo-chicaiza/Banking-Platform/issues/457#issuecomment-7359198991), Julián documentó ambos importes como saldos sembrados sin asiento y dejó intactas estas dos cuentas. Su diagnóstico es consistente con el mayor actual de Dev. La extracción previa muestra de dónde pueden conciliarse los importes, sin demostrar por sí sola qué proceso de carga dejó ese subconjunto en Dev.

Los USD 153.425,63 de `110105` se obtienen al comparar el saldo fuente documentado del corte con el neto de las líneas previas disponibles en el mayor de Dev. El importe mide la diferencia de respaldo contable entre esos registros. La evidencia del corte físico concilia por separado con los importes asignados a Bóveda, VENT y ATM.

## Propuesta para #371

**Título propuesto**

E2-01 | Alinear el plan de cuentas con el CUC y separar el efectivo por custodio

**Historia**

Como contador, quiero imputar los asientos en cuentas activas y terminales del CUC según D-17, con auxiliares separados por custodio y producto donde corresponda, para conciliar el mayor con las existencias físicas y los saldos operativos.

**Descripción**

Completar el catálogo del segmento 1 y mantener la jerarquía del CUC. Admitir cuentas terminales imputables de 4, 6, 8 o 10 dígitos autorizadas por el catálogo y la política de registro. Conservar los auxiliares específicos para efectivo y capital de depósitos, la protección de uso automático y la ruta especial de cierre para la cuenta `59`. Transferir los saldos del corte con un asiento de reclasificación aprobado de forma independiente y conservar los asientos históricos.

**Criterios de aceptación propuestos**

1. Dada una dotación de USD 500,00 de bóveda a jornada, al completarla se debita `11010510` y se acredita `11010505` por USD 500,00. Los dos auxiliares concilian con las existencias físicas de sus custodios.
2. Dado un asiento ordinario, la línea se admite cuando la cuenta es activa, imputable, sin hijas y de un nivel habilitado según D-17. Una cuenta inactiva, agrupadora, no imputable o de nivel no admitido se rechaza sin registrar el asiento ni modificar saldos. La cuenta `59` conserva el circuito especial de cierre.
3. Dada una reclasificación aprobada, la comparación antes y después conserva el total por elemento del alcance del corte, comprueba el traslado desde un saldo fuente verificable a cada auxiliar y concilia con la evidencia operativa o física aplicable. Las líneas históricas se conservan íntegramente.
4. Los auxiliares de efectivo y las cuentas de capital de depósitos tienen `SoloAutomatica=1`. Un asiento manual ordinario contra ellas se rechaza. La reclasificación aprobada solo admite las líneas autorizadas. Cualquier excepción institucional adicional conserva su decisión y trazabilidad.
5. Si la persona que preparó la reclasificación intenta aprobarla, el sistema la rechaza. La aplicación exige una aprobación independiente vinculada con el corte y sus líneas.

**Tratamiento de la diferencia histórica**

**Texto propuesto para E4-08 #386.** Conciliar el respaldo histórico del mayor de Dev respecto de los saldos fuente del corte E2-01. La diferencia de respaldo en las líneas del mayor es de USD 153.425,63 para `110105` y de USD 162.646,76 para `210135`. La verificación física del corte de efectivo se documentó por custodio y concilia con la distribución autorizada. Validar el origen y la integridad de la extracción anterior, documentar el tratamiento que proceda y verificar que el mayor y los saldos persistidos concilien. Conservar las líneas existentes y el corte `20261117-001-000001`. Cualquier asiento posterior exige soporte contable, contrapartida identificada y aprobación independiente. Adjuntar las filas archivadas del corte (`Contabilidad.EvidenciaCorteE201`) y las líneas del asiento en el mayor.

E2-01 puede acreditar su criterio 3 sobre el corte con el saldo fuente de la extracción previa, la distribución y el asiento autorizado comprobados. El cierre funcional queda sujeto a que Contabilidad acepte esa extracción como evidencia de origen del corte y confirme en #386 el seguimiento del mayor de Dev. Ambas decisiones permanecen pendientes.

## Ejecución manual en SSMS

Solo en **CooperativaDB**, en la misma conexión y sin una transacción externa.

1. Ejecutar `Backend/scripts/sql/e201/009_verificar_capital_depositos.sql` y guardar el resultado previo.
2. Ejecutar `EXEC sys.sp_set_session_context @key=N'migration_database', @value=N'CooperativaDB';` y luego `202612031620_e201_capital_corriente_solo_automatica.up.sql`.
3. Ejecutar `202612031660_e201_proteger_capital_depositos.up.sql`.
4. Repetir `009_verificar_capital_depositos.sql`. Se espera la misma cuenta, saldo y cantidad de líneas, con `SoloAutomatica=1`, ninguna excepción de capital de depósitos y ambos disparadores habilitados.
5. Limpiar el contexto con `EXEC sys.sp_set_session_context @key=N'migration_database', @value=NULL;`.

En `SeguridadDB` E2-01 no requiere scripts nuevos.

El corte E2-01 se retiró (migración `202701011000_retirar_corte_e201`). Las filas de sus tablas quedan en `Contabilidad.EvidenciaCorteE201` (`Tabla`, `Filas`, `Sha256` y `Contenido` en JSON), de solo lectura, para adjuntarlas al traslado a E4-08.

## PR propuesto

**Título**

E2-01 (#371) · Proteger el capital de depósitos y alinear el criterio de imputación con D-17

**Descripción**

Corrige `SoloAutomatica` en `21011005` y protege altas, promociones a imputable y asignaciones de capital de depósitos en CooperativaDB. Usa el prefijo `202612031660` para la protección preventiva y deja `202612031630` disponible para E7-08.

La prueba local cubre la reclasificación autorizada, el rechazo de asientos manuales ordinarios, el mantenimiento del catálogo, la reversión y la conservación de las líneas históricas del laboratorio. La ejecución positiva del corte usa un comprobante local de prueba.

Documenta la conciliación entre la extracción previa y el corte autorizado. Los USD 153.425,63 de `110105` corresponden a la diferencia de respaldo entre el saldo fuente del corte y las líneas históricas disponibles en el mayor de Dev. La distribución por custodio concilia con el corte físico. Propone que Contabilidad valide y siga la conciliación histórica en E4-08. Referencias #371 y #386.

**Orden de aplicación**

`202612031620`, luego `202612031660`. Verificar con `009_verificar_capital_depositos.sql`. Las dos migraciones pertenecen a CooperativaDB. Si se requiere rollback del código, retirar primero los disparadores preventivos y revisar el efecto contable antes de ejecutar el `down` de la corrección puntual.

[E2-01 #371](https://github.com/hugo-chicaiza/Banking-Platform/issues/371) · [E2-02 #206](https://github.com/hugo-chicaiza/Banking-Platform/issues/206) · [E3-05 #378](https://github.com/hugo-chicaiza/Banking-Platform/issues/378) · [Decisión sobre 299005 en #457](https://github.com/hugo-chicaiza/Banking-Platform/issues/457#issuecomment-7359198991)
