# E6-07 · Cierre de cuenta con intereses

La lista lee el devengo de E6-13. Con el cálculo al día y un importe por
capitalizar de cero centavos, el punto de intereses cumple. Si la fuente falta
o arrastra días pendientes, queda por verificar. El historial conserva las
fracciones de centavo del devengo que no generan un crédito monetario.

Si los intereses son el único impedimento, el asesor o administrador puede
solicitar su liquidación antes del cierre. La orden muestra al aprobador
el bruto, la retención y el neto calculados en el servidor. La cola reusa
`cuentas:aprobar` y exige un segundo usuario. Ejecuta bajo el bloqueo de
contabilización, relee los requisitos y rechaza una orden si cambiaron los
importes. El cliente retira o transfiere el saldo resultante antes de pedir
el cierre definitivo.

Aplicar la migración de E6-13 en CooperativaDB y
`202612141610_e607_liquidacion_intereses.up.sql` en SeguridadDB. La
migración agrega una operación de aprobación al catálogo existente con el
mismo permiso. El certificado se descarga después de ejecutar el cierre.

En QA, verificar el flujo completo con dos usuarios, rechazo de autoaprobación
y de acceso desde otra agencia, cambio de importe antes de aprobar, liquidación
duplicada y aparición de un saldo o interés antes de ejecutar el cierre.
