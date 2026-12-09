# C08 de E9-13 en el demo

El orden de imputaci?n de la cuota queda a cargo del servicio de pagos. Una vez determinado el importe de inter?s ordinario, el demo aplica primero el inter?s al saldo registrado en cuentas de orden durante la suspensi?n vigente. El resto del inter?s ordinario cobrado durante la suspensi?n se reconoce bajo el mismo criterio de efectivo. La descarga nunca supera el saldo de orden. Los rubros de mora, seguros, impuestos y capital conservan sus reglas.

| Hecho | D?bito | Cr?dito |
| --- | --- | --- |
| Devengo vigente | 1603 | 5104 |
| Suspensi?n del inter?s de este ejercicio | 5104 y 7109 | 1603 y 7209 |
| Cobro durante la suspensi?n | Contrapartida del canal | 5104 por inter?s ordinario |
| Descarga por cobro | 7209 | 7109 por la porci?n registrada en orden |
| Reactivaci?n | 1603 y 7209 | 5104 y 7109 por el saldo remanente conciliado |

La reversi?n dentro del mismo ciclo usa el espejo del asiento original. Despu?s de la reactivaci?n, los ajustes vinculados a la transacci?n de reverso llevan el capital restaurado de los auxiliares de suspensi?n a los auxiliares vigentes, y el inter?s restaurado desde las cuentas de orden a la cuenta por cobrar. El saldo de orden se reconstruye con referencias a transacciones, cuotas y asientos espejo.

El CUC utiliza 4703 al suspender el componente de un ejercicio anterior y 5104 para el ejercicio corriente. El demo asigna los cobros primero al ejercicio m?s antiguo, y al reactivar dentro del ejercicio de la suspensi?n restituye solo el remanente a los auxiliares que us? el asiento original. La imputaci?n por antig?edad y esta pol?tica de reactivaci?n son decisiones del demo. Un saldo de orden que cruce un ejercicio posterior requiere conciliaci?n antes de reactivar.

La fecha inicial y la tolerancia por segmento se configuran mediante `CRE_INICIO_DEVENGO` y `CRE_DIAS_NO_DEVENGA_<SEGMENTO>`. Mantener la tarea `CRE_DEVENGO` inactiva y `E913_DEVENGO_CIERRE` deshabilitada en el ambiente compartido hasta certificar la activaci?n. Las pruebas aisladas pueden cargar valores sint?ticos. Las bandas, auxiliares y contrapartidas se resuelven mediante los cat?logos vigentes.

[Cat?logo ?nico de Cuentas de la SEPS](https://www.seps.gob.ec/catalogo-unico-de-cuentas-esfps/)  
[Ejemplo de la SEPS sobre recuperaci?n bajo el m?todo de efectivo](https://www.seps.gob.ec/wp-content/uploads/Aplicacion-de-la-norma-para-la-reprogramacion-de-cuotas-por-obligaciones-credito.pdf#page=14)
