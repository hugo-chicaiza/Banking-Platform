# E9-02 · Situación financiera del cliente

Rutas de E9-02 (#68) y sus tareas CRE03 (#77) y CRE04 (#78).

- `POST /api/v1/creditos/clientes/{idCliente}/situacion-financiera` exige agencia operativa, rol ASESOR o ADMIN, permiso WorkOS efectivo `cre-evaluacion` y un encabezado `Idempotency-Key` UUID. Se guarda una declaración por petición. El mismo actor puede repetirla mientras su declaración siga vigente; una clave con otro cuerpo u otra identidad no se reutiliza.
- `GET /api/v1/creditos/clientes/{idCliente}/situacion-financiera/vigente` admite ASESOR, APROBADOR_CREDITO y ADMIN. La agencia se filtra antes de leer la situación. ADMIN global conserva su alcance de consulta. Sin `cre-ver-financiero` los campos financieros y laborales se proyectan nulos en SQL. Ambas rutas devuelven `no-store` y decimales como cadenas.
- El alta serializa declaraciones por cliente. La transacción cierra la fila anterior, toma la vigencia de `CRE_SITUACION_VIGENCIA_MESES`, guarda la nueva y escribe `CRE_SITUACION` en el outbox. La capacidad de pago es una columna calculada por SQL a partir de ingreso menos gasto menos cuotas externas. El cuerpo estricto rechaza ese campo. Cada consulta exitosa encola `CRE_DATO_FINANCIERO_LEIDO` antes de entregar datos y comparte el relevo E0-05 de auditoría. Los registros de ambas operaciones se limitan a identificadores y estado de enmascaramiento/reintento.
- Las migraciones CooperativaDB y SeguridadDB `202611301100` se aplican antes de habilitar el flujo. Para filas históricas, el cálculo de vigencia usa la fecha civil almacenada más los seis meses iniciales. El alta respeta el CHECK histórico que exige ingreso mensual mayor que cero. Se conservan el índice único filtrado legado y las filas precedentes. La reversión protege declaraciones y evidencias generadas después de adoptar el cambio.
- La ficha permite registrar la declaración y consultar la vigencia y el indicador. El manejo de respaldos depende del almacenamiento documental disponible para esta clase de activo.

## Preparación de PR

- Backend · E9-02: registrar, proteger y auditar la situación financiera del cliente.
- Frontend · E9-02: mostrar vigencia y capacidad de pago en la ficha del cliente.
- AC1 · Se envía 1000,00 menos 400,00 menos 100,00 y se verifica 500,00. El esquema impide que el consumidor suministre capacidad de pago. El caso SQL aislado contrasta cálculo, reemplazo, reintento, rollback y outbox.
- AC2 · Una sesión habilitada para consultar pero sin `cre-ver-financiero` recibe campos nulos. La ficha muestra el estado enmascarado sin intentar reconstruir el valor.
- PCI Secure Software §3.5–3.7 de la guía del proyecto y OWASP ASVS 5.0 L2. Control de acceso a objeto en servidor y SQL parametrizado por cliente y agencia (API1:2023), protección de propiedades financieras (API3:2023), validación de cuerpo y permiso de escritura (API5:2023). La configuración de roles reales se realiza en WorkOS. No se adjudican permisos institucionales desde la aplicación.
- Validación pendiente en entorno autorizado · aplicar las dos migraciones, habilitar una identidad QA con `cre-evaluacion` y una con `cre-ver-financiero`, y comprobar también el caso de lectura sin ese último permiso. Ejecutar las pruebas SQL con una base de escritura aislada y confirmar la entrega de ambos eventos en SeguridadDB.
