# E9-14 ? Corte mensual de cartera

Con `E914_CIERRE_MENSUAL` habilitada, el cierre del ?ltimo d?a contable calcula bandas y calificaci?n en una sola transacci?n. El cierre mensual exige el registro del corte. El interruptor nace desactivado. La activaci?n requiere calendario completo y revisi?n de auxiliares, saldos de apertura y categor?as vigentes.

- Se usan cinco bandas contiguas de cartera por vencer. El ejemplo de QA usa 1?30, 31?90, 91?180, 181?360 y desde 361 d?as. Los tramos se leen del cat?logo. El asiento se resume por agencia y subproducto y conserva las diferencias por cr?dito.
- La calificaci?n usa la tabla confirmada del tipo de cr?dito a la fecha de corte. Los porcentajes sint?ticos de QA no forman parte de la migraci?n. La provisi?n aplica el porcentaje ?nicamente al capital pendiente y registra la diferencia contra el mayor conciliado.
- El CUC identifica 1499 para provisi?n y 4402 para constituci?n o reversi?n del mismo ejercicio. La recuperaci?n de una provisi?n de otro ejercicio usa 560410. El demo libera primero el saldo constituido en el ejercicio actual. El saldo de apertura sin atribuci?n por cr?dito exige conciliaci?n antes de activar.
- En seguimiento se muestra el ?ltimo corte con categor?a y provisi?n a los perfiles de consulta ya autorizados.

[CUC de la SEPS, cuenta 1499](https://www.seps.gob.ec/wp-content/uploads/CUC-codificado-2023_reforma-octubre-2023.pdf#page=116)
