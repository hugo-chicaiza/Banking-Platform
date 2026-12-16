# E6-05 · Retenciones judiciales

El criterio 3 de la HU 394 mantiene la liberación automática para las retenciones manuales no judiciales. La fecha fin de una orden judicial marca el último día contable admisible para pagar. La tarea diaria nunca levanta esa orden. El artículo 130 del [COGEP](https://www.rmpplayas.gob.ec/wp-content/uploads/2026/01/COGEP-05-01-2026.pdf#page=44) exige orden judicial para la entrega. La caducidad del artículo 133 depende de hechos procesales que la fecha registrada no demuestra. Cumplimiento debe verificar el expediente y la disposición aplicable.

Aplicar E5-08 y después 202612171000_e605_remanente en CooperativaDB. La clase LEVANTAMIENTO_JUDICIAL se crea inactiva. Preparar su habilitación institucional antes de poner en servicio la liberación manual. Revisar las solicitudes anteriores pendientes de aprobación.

El POST de liberación conserva motivo y exige evidenciaSha256 para una orden judicial. Son 64 caracteres hexadecimales en minúsculas del documento E5-08 del titular. La solicitud y la aplicación comprueban clase, titular, análisis limpio y vigencia del archivo. El aprobador independiente coteja expediente, autenticidad y alcance del levantamiento. La huella queda en E0-08. La cuenta se desbloquea mediante su propia aprobación tras resolver la orden.

La consulta devuelve montoSolicitado (orden), monto (retención original), montoPagado, remanente (todavía inmovilizado) y pendienteOrden (parte de la orden activa sin pagar). La conciliación y el asiento de liberación solo consideran el remanente. Una orden superior al disponible conserva el bloqueo aunque se haya consumido todo el saldo inmovilizado. El sistema no infiere la causa de bloqueos anteriores a la migración.
