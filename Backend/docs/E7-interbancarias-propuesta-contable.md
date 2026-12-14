# E7-14 y E7-15 · Propuesta contable para revisión

Base `origin/develop` `a6d744b3`. Documento de decisión para Contabilidad y Tesorería. [Diseño técnico](E7-interbancarias-diseno.md) · [Matriz I01–I06](../../MATRIZ_MAESTRA_CONTABLE.md).

## Evidencia

El CUC Segmento 1 versionado contiene `230205` (Giros y transferencias), `110305` (Banco Central del Ecuador) y `110505` (Del país, bajo remesas y transferencias en tránsito). Los auxiliares de ocho dígitos `23020505`, `11030505` y `11050505` de los issues no figuran en ese CSV. El verificador de E7 consulta si existen. Esa consulta versionada no acredita que existan o que sean imputables en una base institucional. Las seis filas siguen pendientes de definición o confirmación en la matriz. [CUC versionado](../scripts/sql/e201/cuc_segmento_1.csv) · [Catálogo SEPS](https://www.seps.gob.ec/catalogo-unico-de-cuentas-esfps/) · [Verificador E7](../scripts/sql/verificacion/e7_habilitacion_cooperativa.sql).

## Decisiones solicitadas

| Evento | Dinámica de referencia | Confirmación solicitada |
| --- | --- | --- |
| I01 · Creación saliente | Débito de CAPITAL de origen y crédito a salida por liquidar. | Auxiliar hoja, familia de plantilla y componentes de principal, comisión e impuesto. |
| I02 · Confirmación saliente | Consumo del saldo por liquidar y movimiento en la cuenta del convenio. | Banco, cuenta efectiva, naturaleza, tipo y concepto. |
| I03 · Rechazo o cancelación saliente | Consumo de salida por liquidar y reintegro a la cuenta origen. | Tratamiento de comisión e impuesto, cuenta que cerró después del débito, plantilla compensatoria y atribución temporal. |
| I04 · Recibida identificada | Contrapartida del convenio y crédito a CAPITAL de destino. | Contrapartida bancaria, concepto y productos elegibles. |
| I05 · Recibida no identificada | Registro en tránsito sujeto a validación contable. | Signo, auxiliar y contrapartida bancaria. Confirmar si el auxiliar es exclusivo o dispone de una dimensión conciliable. |
| I06 · Resolución del tránsito | Aplicación al cliente o devolución bancaria. | Plantillas separadas para asignación y devolución, contrapartidas y condiciones de aplicación. |

Acordar también la fecha contable de cada etapa, la unidad de conciliación y apertura, el tratamiento de lotes que cruzan el corte y la política de diferencias. Aprobación y agrupación de salientes registran trazabilidad. Los asientos corresponden a sus etapas financieras.

E7-06 puede exigir autorización por monto antes del efecto, mientras que E7-14 pide el débito al crear y la decisión antes del envío. Mantener los límites duros y validar ambos requisitos al habilitar el canal. Si la política exige autorización previa al débito, bloquear la configuración incompatible hasta acordar el circuito. Resolver también qué tratamiento admite un reintegro a una cuenta que dejó de ser elegible.

## Integración propuesta

Cada etapa financiera resuelve mediante configuración vigente el tipo, concepto, canal y familia de plantilla AC-01, en el ámbito aprobado. CAPITAL se resuelve por el mapeo de producto, y las demás contrapartidas por plantilla o configuración ratificada, con cuentas activas e imputables. E4-03 permite simular y someter las plantillas a aprobación independiente. La aplicación registra la plantilla y los vínculos al asiento histórico. Antes de permitir I01 verificar también que están configurados los caminos de liquidación y compensación. Si falta configuración, devolver un error operativo sin crear una exposición nueva. Los efectos ya iniciados se preservan para reconciliar cuando se resuelva el bloqueo.

Las migraciones incorporarán estructuras y parámetros conservadores. Las pruebas locales usarán exclusivamente cuentas y plantillas sintéticas. Para habilitar, Contabilidad debe confirmar existencia, naturaleza y uso de los auxiliares, y aprobar las plantillas por etapa. Tesorería debe confirmar el convenio, los cortes y los archivos. Operaciones debe certificar las conciliaciones de órdenes abiertas y de tránsito con los saldos de la misma fecha y alcance.
