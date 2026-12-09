/* E7-01 / E7-03 / E7-04 / E7-05 · Configuración institucional de la ventanilla.

   Este script se dividió para que cada decisión se tome por separado. En particular,
   habilitar el depósito ya no exige el código de procesamiento de Cobro_Comision por SIS
   ni cambia el retiro:

   - configurar_azure_e703_deposito.sql   CAJ_MONTO_ORIGEN_FONDOS, FUNCION_CAJA_DEPOSITO y,
                                          opcionalmente, CAJ_SERIES_DENOMINACIONES.
   - configurar_azure_e704_retiro.sql     FUNCION_CAJA_RETIRO.
   - configurar_azure_e705_cobro_sis.sql  Cobro_Comision por SIS (solo si hay comisiones
                                          vigentes que se cobran por ese canal).

   Antes de ejecutarlos, revisar verificacion/e703_bloqueos_ventanilla.sql (solo lectura).
   Se conserva este archivo porque lo citan migraciones ya aplicadas. No cambia nada. */
THROW 57788, 'Use configurar_azure_e703_deposito.sql, configurar_azure_e704_retiro.sql o configurar_azure_e705_cobro_sis.sql.', 1;
