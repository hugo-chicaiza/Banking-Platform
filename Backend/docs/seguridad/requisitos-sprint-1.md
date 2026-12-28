# Requisitos verificables de los módulos de arranque

Inventario inicial de [STD-I01](https://github.com/hugo-chicaiza/Banking-Platform/issues/899), con el formato de [#900](https://github.com/hugo-chicaiza/Banking-Platform/issues/900) y los seis módulos de [#901](https://github.com/hugo-chicaiza/Banking-Platform/issues/901) y [#902](https://github.com/hugo-chicaiza/Banking-Platform/issues/902).

Cada ID identifica una comprobación del proyecto. La referencia normativa identifica el requisito que la origina. Las filas describen la evidencia que debe producir el equipo antes de declarar cumplimiento. La cobertura parcial se registra en la issue correspondiente. Las etiquetas REQ se reservan para pruebas que demuestren el requisito completo.

## Parametrización

| ID | Referencia | Alcance | Comprobación y evidencia | Responsable |
| --- | --- | --- | --- | --- |
| PAR-REQ-01 | OWASP ASVS 5.0.0 V8.1.1 | Matriz de lectura, edición, importación y aprobación por rol y alcance. Distinguir catálogos oficiales comunes y catálogos propios. | Comparar el inventario de rutas con la matriz. Cada operación debe indicar el permiso y los atributos de recurso que limitan su acceso. Guardar la matriz versionada y la revisión de cobertura. | Responsable de Parametrización y Seguridad |
| PAR-REQ-02 | OWASP ASVS 5.0.0 V8.3.1 | Aplicar permisos y alcance en backend desde la entidad de la sesión. | Un operador autorizado de A edita un valor propio desde la pantalla. Un lector de A y un operador de B reciben una denegación al enviar la misma operación. Confirmar en SQL que solo cambió el valor autorizado y registrar las respuestas correlacionadas. | Backend y QA |
| PAR-REQ-03 | OWASP ASVS 5.0.0 V2.2.2 | Validar catálogos, fechas de vigencia y equivalencias en la capa de servicio. | Cargar un valor vigente y uno futuro. Comprobar que el selector solo muestra valores efectivos y que el servidor rechaza usar el futuro, incluso con una petición directa. Guardar fecha de corte, respuesta y comprobación del registro. | Backend y QA |

## Usuarios y seguridad

| ID | Referencia | Alcance | Comprobación y evidencia | Responsable |
| --- | --- | --- | --- | --- |
| SEG-REQ-01 | OWASP ASVS 5.0.0 V6.3.1 | Ejemplo de bloqueo o limitación de intentos de autenticación fallidos. Cubre los flujos de acceso bajo el control de la aplicación y de WorkOS según sus responsabilidades. | En WorkOS QA, usar una cuenta sintética y el máximo de intentos que autorice el procedimiento de prueba. Confirmar que el control documentado limita o bloquea los siguientes ingresos fallidos y permite volver a intentar según la política de recuperación. Comparar con una cuenta QA de control. Conservar política efectiva, configuración sin secretos, tiempos, resultado y evento de auditoría. Registrar qué caminos dependen del proveedor. | Seguridad, responsable de WorkOS y QA |
| SEG-REQ-02 | OWASP ASVS 5.0.0 V6.3.3, alcance L3 | Autenticación multifactor y resistencia al phishing para usuarios en alcance. | Verificar la política efectiva y realizar un ingreso WorkOS QA con el factor resistente que exige L3. Confirmar que el acceso queda condicionado a completar ambos factores. Una excepción exige justificación documentada y sus medidas compensatorias. Conservar la política y evidencia de la sesión sin tokens. | Seguridad y responsable de WorkOS |
| SEG-REQ-03 | OWASP ASVS 5.0.0 V8.3.2 | Efectividad de cambios de permisos con sesiones abiertas. | Revocar un permiso de una cuenta de A y repetir, desde la misma sesión, la operación antes permitida. Verificar denegación y ausencia de lectura o escritura posterior. Conservar hora de revocación, permisos efectivos y evento. | Seguridad y QA |
| SEG-REQ-04 | PCI DSS v4.0.1 8.3.4, condicionado al alcance PCI | Control de intentos de autenticación para componentes sujetos al requisito. | El responsable PCI confirma el alcance y coteja la configuración y evidencia de SEG-REQ-01 con el requisito de la edición aplicable. Registrar la decisión de alcance y los resultados de esa comprobación. | Seguridad y responsable PCI |

## Avisos

| ID | Referencia | Alcance | Comprobación y evidencia | Responsable |
| --- | --- | --- | --- | --- |
| NOT-REQ-01 | LOPDP arts. 10 letra e y 39 | Datos personales mínimos en avisos, vistas previas y trazas. | Revisar inventario, plantillas y campos por finalidad. Generar avisos sintéticos y verificar que cada canal y su registro incluyen únicamente los datos autorizados para su propósito. Guardar inventario y muestras enmascaradas. | Notificaciones y responsable de privacidad |
| NOT-REQ-02 | OWASP ASVS 5.0.0 V8.2.2 | Lectura individual de preferencias, avisos e historial. | Generar avisos para un destinatario de A y otro de B. Validar la recepción y consulta propias y comprobar que la sesión A no puede consultar el aviso de B por identificador. Guardar respuestas y eventos correlacionados. | Backend y QA |
| NOT-REQ-03 | OWASP ASVS 5.0.0 V16.2.1 | Metadatos de eventos de encolado, envío y fallo. | Ejecutar un envío sintético y un fallo controlado. Verificar actor o proceso, entidad, acción, origen, fecha y correlación que permitan reconstruir el recorrido. Conservar extractos sin contenido sensible. | Notificaciones y Operación |

## Aislamiento

| ID | Referencia | Alcance | Comprobación y evidencia | Responsable |
| --- | --- | --- | --- | --- |
| AIS-REQ-01 | OWASP ASVS 5.0.0 V8.2.2 | Acceso por objeto en SQL, documentos en MongoDB, búsquedas, exportaciones y comprobantes. | Crear datos sintéticos distintos en A y B con usuarios de permisos equivalentes. Cada sesión consulta su dato propio. A intenta leer el identificador de B con los recorridos de detalle, búsqueda, exportación y descarga. La respuesta de A excluye toda información de B. Repetir B hacia A. Conservar matriz de casos, respuestas y consultas de persistencia por entidad. | Plataforma, responsables de módulo y QA |
| AIS-REQ-02 | OWASP ASVS 5.0.0 V8.3.1 y LOPDP art. 39 | Entidad derivada de la sesión, filtros y bloqueos SQL por fila, y contexto en tareas. | Probar lectura y escritura autorizadas y rechazar una escritura hacia otra entidad. Comprobar que los datos enviados por el cliente no cambian el ámbito. Ejecutar ambos verificadores oficiales en la copia aislada y registrar claves, políticas y resultados. Verificar que cada tarea abre sus conexiones dentro de su contexto. | Plataforma y QA |
| AIS-REQ-03 | OWASP ASVS 5.0.0 V14.2.2 y V14.3.2 | Caché de API, proxy y navegador para datos sensibles. | Abrir un recurso de A, cerrar sesión y entrar a B. Consultar la misma ruta y revisar respuestas del proxy, cabeceras y caché. Conservar evidencia de que B no recibe datos previos de A. | Frontend, Operación y QA |
| AIS-REQ-04 | COMF libro I, art. 352 | Acceso a información personal de usuarios del sistema financiero. | Comprobar el acceso del titular o representante autorizado según el flujo y la denegación al tercero sin autorización, aunque tenga un rol nominal equivalente. Conservar la evidencia de la habilitación específica y del resultado. | Seguridad y responsable de privacidad |

## Aportaciones

| ID | Referencia | Alcance | Comprobación y evidencia | Responsable |
| --- | --- | --- | --- | --- |
| GOB-REQ-01 | LOEPS art. 49 | Certificado nominativo, aporte pagado, transferencias permitidas y tope aplicable al tipo de cooperativa. | Registrar un aporte sintético desde la pantalla y cotejar socio, importe pagado y certificado en SQL y mayor. En una cooperativa de ahorro y crédito, certificar aceptación al límite legal aplicable y rechazo al excederlo con el capital social de referencia conciliado. Verificar que solo se permitan los destinatarios de transferencia contemplados. | Gobierno cooperativo, Contabilidad y QA |
| GOB-REQ-02 | OWASP ASVS 5.0.0 V2.3.3 | Persistencia del certificado, movimientos y asiento de aportación. | Verificar emisión y asiento balanceado. Provocar una falla controlada posterior a la primera escritura y comprobar que no quedan certificado, asiento ni saldo parciales. Conservar los conteos y el resultado de un reintento. | Backend contable y QA |
| GOB-REQ-03 | OWASP ASVS 5.0.0 V8.2.2 | Datos de aportes, certificados e informes de la entidad. | Con usuarios de A y B, confirmar acceso propio y denegación al consultar o descargar el certificado ajeno. Verificar que los totales exportados solo incluyan la entidad activa. | Gobierno cooperativo y QA |

## Aprobaciones

| ID | Referencia | Alcance | Comprobación y evidencia | Responsable |
| --- | --- | --- | --- | --- |
| BPM-REQ-01 | OWASP ASVS 5.0.0 V8.1.1 | Matriz de solicitud, aprobación, rechazo y ejecución por operación. | Revisar la configuración aprobada de cada operación, con permisos, entidad, atributos del recurso y reglas de separación de funciones. Guardar referencia a la matriz vigente. | Flujos y Seguridad |
| BPM-REQ-02 | OWASP ASVS 5.0.0 V8.3.1 | Controles de decisión aplicados en backend, incluidos los de segregación del flujo. | En una operación de doble control, A solicita y no puede resolver su propia solicitud. Un segundo actor autorizado de A sí puede. B y un lector de A son rechazados. Verificar SQL y auditoría de decisiones y efectos. | Flujos y QA |
| BPM-REQ-03 | OWASP ASVS 5.0.0 V16.3.2, alcance L3 | Registro de decisiones de autorización y acceso sensible del flujo. | Ejecutar una combinación de consultas y decisiones permitidas y denegadas. Verificar los eventos con actor, entidad, recurso, resultado y correlación sin valores sensibles. Guardar extractos filtrados y el inventario de rutas cubiertas. | Flujos, Seguridad y QA |

## Fuentes y correspondencias pendientes

- OWASP ASVS [versión oficial 5.0.0](https://github.com/OWASP/ASVS/releases/tag/v5.0.0). El objetivo L3 incluye los requisitos aplicables de niveles inferiores. Cada prueba se evalúa contra la redacción de la versión fijada.
- [LOPDP publicada por la SPDP](https://www.spdp.gob.ec/docs/normativa/lopdp/lopdp/), [LOEPS publicada por la SEPS](https://www.seps.gob.ec/wp-content/uploads/LEY-ORGANICA-DE-ECONOMIA-POPULAR-Y-SOLIDARIA-1.pdf#page=9) y [COMF libro I publicado por el BCE](https://www.bce.fin.ec/storage/BCE/normativa/Codigo-Organico-Monetario-Financiero-Libro-1.pdf).
- PCI SSC publica [PCI DSS v4.0.1](https://www.pcisecuritystandards.org/document_library/?document=pci-dss-v4-0) y [Secure SLC](https://www.pcisecuritystandards.org/standards/secure-software-lifecycle-secure-slc/). **Pendiente de Seguridad y responsable PCI:** reconciliar la etiqueta interna `[SSLC] 4-1` y su edición con la biblioteca autorizada de planificación. Antes del mapeo definitivo, guardar como evidencia de gestión esta matriz, su revisión y el PR aprobado. Confirmar el límite del alcance de pagos por separado.
- La referencia de [SEPS 2026-0159](https://www.seps.gob.ec/resoluciones-de-entidades-del-sector-financiero-popular-y-solidario/) se incorporará por artículo en el índice de [STD-I04](https://github.com/hugo-chicaiza/Banking-Platform/issues/910) una vez conciliada la versión de control de riesgo operativo y su fe de erratas. Responsable: Estándares y Riesgos.
