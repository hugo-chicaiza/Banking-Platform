# Índice de normas de canales, riesgo operativo y continuidad

Alcance de [STD-I04](https://github.com/hugo-chicaiza/Banking-Platform/issues/910) y sus subissues [#911](https://github.com/hugo-chicaiza/Banking-Platform/issues/911) y [#912](https://github.com/hugo-chicaiza/Banking-Platform/issues/912). El índice vincula fuentes y evidencias esperadas. La aplicación institucional depende del segmento, los servicios prestados y las decisiones de alcance registradas por Riesgos y Cumplimiento.

| Norma y edición | Estado | Módulos | Responsable de la revisión |
| --- | --- | --- | --- |
| SEPS 2026-0157, firmada el 28 de septiembre de 2026 | Incorporada. [Texto SEPS](https://www.seps.gob.ec/wp-content/uploads/RESOLUCION-No.-SEPS-IGT-IGS-IGJ-INSESF-INR-INGINT-INSEPS-2026-0157-C.pdf), [Registro Oficial 395](https://www.registroficial.gob.ec/registro-oficial-no-395-24/) y [fe de erratas 2026-0171](https://www.seps.gob.ec/wp-content/uploads/RESOLUCION-Nro-SEPS-IGT-IGS-IGJ-INR-INSESF-INSEPS-INGINT-2026-0171-signed.pdf). | Canales, Seguridad, Fraude, Riesgos y Operación | Cumplimiento y responsable de Canales |
| SEPS 2026-0159, firmada el 30 de septiembre de 2026 | Incorporada. [Texto SEPS](https://www.seps.gob.ec/wp-content/uploads/RESOLUCION-Nro.-SEPS-IGT-IGS-IGJ-INR-INSESF-INGINT-INSEPS-0159.pdf), [Segundo Suplemento 395](https://www.registroficial.gob.ec/segundo-suplemento-no-395/) y [fe de erratas 2026-0172](https://www.seps.gob.ec/wp-content/uploads/RESOLUCION-Nro-SEPS-IGT-IGS-IGJ-INR-INSESF-INSEPS-INGINT-2026-0172-signed.pdf). | Riesgos, Operación y Seguridad | Cumplimiento y Riesgos |
| ISO/IEC 27001:2022, edición 3 y Amd 1:2024 | Ficha incorporada. Pendiente de cotejo de cláusulas con copia licenciada. [ISO](https://www.iso.org/standard/27001) y [enmienda](https://www.iso.org/standard/88435.html). | Seguridad y Riesgos | Seguridad de la Información |
| ISO 22301:2019, edición 2 y Amd 1:2024 | Ficha de continuidad incorporada. Pendiente de cotejo de cláusulas con copia licenciada. [ISO](https://www.iso.org/standard/22301) y [enmienda](https://www.iso.org/standard/88412.html). | Operación y Riesgos | Operación y responsable de continuidad |

## Requisitos localizables

| Referencia | Aplicación a Banking Platform | Módulos | Evidencia esperada |
| --- | --- | --- | --- |
| SEPS 2026-0157 art. 8, nums. 2 y 3 | Límites de transacciones en canales electrónicos y control de saldo disponible. | Canales, Fraude y Seguridad | Desde un canal QA, probar importe dentro del límite, importe que supera el límite e importe que supera el disponible. Conservar configuración, resultados, saldo y auditoría. |
| SEPS 2026-0157 art. 8, nums. 7 y 8 | Señales de riesgo, bloqueo y aviso al usuario en canales electrónicos conforme al supuesto regulado. | Canales, Fraude y Seguridad | Ejercitar en el entorno sintético el flujo de alertas y bloqueo aplicable y recoger evento, estado y prueba de aviso. Distinguir las cuentas de canal de las sesiones administrativas. |
| SEPS 2026-0157 arts. 9 y 11 | Continuidad de transferencias electrónicas y notificación de incidentes materiales en canales. | Canales, Operación, Riesgos y Seguridad | Ejecutar un ejercicio de contingencia y uno de reporte simulado. Guardar disponibilidad, recuperación, criterio de materialidad y tiempos de la notificación. |
| SEPS 2026-0159 arts. 5 y 17 | Gestión del riesgo operativo y continuidad del negocio proporcional a la entidad. | Riesgos y Operación | Revisar inventario de procesos críticos y responsables. Validar que el ejercicio de continuidad conserva evidencia de recuperación, decisiones y acciones de mejora. |
| SEPS 2026-0159 art. 18 | Gobernanza de ciberseguridad. | Seguridad y Riesgos | Registrar modelo aprobado, responsables, evidencia de supervisión y seguimiento de las excepciones. |

## Transición de canales electrónicos

La disposición final de **SEPS 2026-0157** establece vigencia desde la suscripción, el **28 de septiembre de 2026**. El Registro Oficial se publicó el **22 de octubre de 2026**. La primera transitoria cuenta la adecuación desde la vigencia. Las fe de erratas citadas corrigen la identificación de las resoluciones.

| Referencia 0157 | Regla a registrar en el plan de adecuación | Evidencia esperada |
| --- | --- | --- |
| Transitoria Primera | El máximo es de 12 meses para cooperativas de segmentos 1 a 3, cajas centrales y mutualistas de vivienda, y de 24 meses para cooperativas de segmentos 4 y 5. | Registrar segmento vigente y cronograma derivado. |
| Transitoria Tercera | Durante el plazo sigue aplicando la resolución anterior 009 y sus reformas en lo necesario para mantener controles de seguridad de transferencias electrónicas que sean compatibles con la resolución nueva. Ante contradicción prevalece la 0157. | Versionar por entidad la comparación de controles y la fecha de retiro de los que corresponda sustituir. |
| Transitoria Cuarta | La entidad debe aprobar el plan de adecuación. Incluir brechas, responsables, calendario, canales críticos, prioridades, necesidades de proveedores, seguimiento y pruebas. | Guardar aprobación, cronograma auditable y evidencia disponible para supervisión. |
| Transitoria Quinta | Los canales existentes pueden continuar durante el plazo si conservan los controles mínimos. Los canales, aplicaciones y actualizaciones significativas posteriores a la vigencia cumplen desde su implementación. | Clasificar cada canal y cambio por fecha y alcance. Registrar los controles de publicación y la evidencia de su aprobación. |
| Transitoria Octava | Las compañías de servicios auxiliares quedan sujetas a las disposiciones aplicables a su servicio mientras no exista una norma específica. | Identificar por contrato el alcance del servicio, la normativa aplicable y la evidencia que entrega el proveedor. |

La fila cruzada K-CAN-70 queda documentada por estas cinco transitorias. La comprobación institucional depende del plan de cada entidad, la revisión de Cumplimiento y los controles técnicos del canal. La ficha no reproduce texto ISO ni asigna numerales ISO sin contrastarlos con una copia licenciada.

## Consulta por módulo

| Módulo | Punto de entrada en el índice | Evidencia que conserva el módulo |
| --- | --- | --- |
| Canales | SEPS 2026-0157 arts. 8, 9 y 11 y transición K-CAN-70 | Inventario de canales y cambios, pruebas de límites y disponible, gestión de incidentes y resolución que aprueba el plan. |
| Fraude | SEPS 2026-0157 art. 8, nums. 7 y 8 | Resultado del control, decisión de bloqueo, aviso y registro de seguimiento. |
| Seguridad | SEPS 2026-0157 arts. 8 y 11 y SEPS 2026-0159 art. 18. ISO/IEC 27001 queda como referencia de gestión. | Responsable y revisión de los controles, bitácora correlacionada y excepciones aprobadas. |
| Riesgos | SEPS 2026-0159 arts. 5, 17 y 18 y criterios de adecuación de SEPS 2026-0157 | Inventario de riesgos y procesos críticos, dependencias, prioridades del plan y evaluación de resultados. |
| Operación y continuidad | SEPS 2026-0157 arts. 9 y 11, SEPS 2026-0159 art. 17 e ISO 22301 | Informe de simulacro, tiempos y alcance de la recuperación y acciones de mejora. Operación y Continuidad deben cotejar los controles ISO con la edición licenciada. |

## Evidencia de aceptación del índice

- Buscar `canales` permite localizar los artículos 8, 9 y 11 de SEPS 2026-0157, los módulos responsables y la evidencia exigida. La disposición transitoria aplicable queda vinculada a K-CAN-70.
- Buscar `continuidad` devuelve SEPS 2026-0159 art. 17 e ISO 22301 vinculadas con Operación. Las dos fichas ISO identifican edición, enmienda y responsable. El texto completo es de acceso licenciado y el cotejo de controles queda registrado como pendiente.
- [STD-I02 #903](https://github.com/hugo-chicaiza/Banking-Platform/issues/903) conserva la evidencia del pipeline. Este índice describe las fuentes, su alcance y las comprobaciones que deberá aportar cada módulo.
