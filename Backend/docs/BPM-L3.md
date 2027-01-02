# BPM-L3 · Doble control de operaciones de alto valor

Primera entrega de [#2190](https://github.com/hugo-chicaiza/Banking-Platform/issues/2190) dentro de [#2177](https://github.com/hugo-chicaiza/Banking-Platform/issues/2177). Se cubre una parte de la matriz. El cierre requiere además revisar el resto de requisitos de nivel 3 y los de niveles anteriores que carezcan de evidencia.

## Hallazgo y corrección

En un cambio de límite, la cola comparaba al decisor con la cuenta y el identificador interno originales del solicitante. Al volver a verificar el acceso del solicitante, la cola admitía que esa cuenta representara ahora a otra persona. En una prueba que reasignó el vínculo al propio decisor se autorizó la propuesta. La prueba de regresión falló antes de la corrección.

La operación `PAR-EDITAR / LimiteOperacion` exige ahora conservar el identificador interno original. Si cambió, la respuesta es 409 con código `VINCULO_CAMBIO`. La decisión no se registra y el importe anterior sigue vigente. Se debe revisar el vínculo y cancelar o volver a proponer el cambio cuando corresponda. Se conserva el control existente de acceso del personal. Ningún otro tipo de operación se activa por defecto.

## Matriz inicial

La incompatibilidad se evalúa por operación y persona, incluso si acumula roles o es ADMIN. La columna de pruebas identifica cobertura inicial y trabajo pendiente. Una prueba de módulo no acredita todo el flujo.

| Flujo | Funciones incompatibles | Evidencia y próximo paso |
|---|---|---|
| Cambio de límites | Proponer y aprobar el mismo alcance | `test_bpm_l3_limites.py` ejecuta el servicio, registro y manejador reales con conexiones simuladas. Falta contrastar en SQL y con cuentas reales de dos entidades de QA. |
| Caja | Solicitar y autorizar el movimiento | `test_aprobacion_monetaria.py`. Comprobar saldo intacto tras el rechazo y débito único con otro aprobador. |
| Bóveda | Solicitar y autorizar. Revisar por separado despacho, custodia y recepción | `test_boveda_solicitudes.py`. Probar agencias, titular, suplente y autorización en destino, según tipo de movimiento. |
| Interbancarias | Preparar y autorizar la transferencia | `test_e714_interbancarias.py`. Cubrir cada etapa de envío y umbral por entidad sin débito o envío prematuro. |
| Asientos manuales | Registrar o enviar y aprobar el asiento | `test_asientos_manuales_aprobacion.py`. Verificar tres personas cuando quien registra y quien envía son distintos. |
| Desembolsos | Crear o aprobar el crédito y realizar el desembolso | `test_creditos_desembolso.py`. Comprobar todos los firmantes y el abono único por agencia y entidad. |

Para las propuestas automáticas, identificar la intervención humana inicial y la firma final independiente. Si el flujo carece de esa modalidad, demostrarlo con las rutas y los servicios que originan solicitudes. La evidencia de ese análisis está pendiente. Los casos de organización simulada no sustituyen el aislamiento SQL de [AIS-I04](https://github.com/hugo-chicaiza/Banking-Platform/issues/991).

## Reproducción

Ejecutar desde `Backend` el comando `python -m pytest -q tests/unit/test_bpm_l3_limites.py`. Los nueve casos prueban rechazo por identidad o rol acumulado, evento de intento propio, organización y agencia ajenas, encargo del autor, cambio del vínculo a dos personas distintas y ejecución única. Se usa un límite ficticio de 500 con sustitución a 750 al día siguiente. Esos valores no cambian la configuración del producto.

En QA usar cuentas independientes. Registrar el valor vigente, el alcance, el ID de la propuesta y las personas. El autor debe recibir un rechazo incluso como ADMIN. La solicitud debe seguir pendiente. Una persona con alcance y permiso efectivo puede decidir. Comprobar el cierre de la vigencia anterior, el inicio del nuevo valor, la evidencia de ambas personas y la ausencia de cambios adicionales si se repite la decisión. Repetir con otra entidad sin acceso a la solicitud original y con sus propios umbrales. Probar la reasignación de identidades solo con datos simulados.

No se requieren migraciones, altas de permisos ni cambios de configuración para esta entrega.
