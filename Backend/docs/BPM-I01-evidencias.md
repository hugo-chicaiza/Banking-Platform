# BPM-I01 · Evidencias y estado del cierre

Reglas: [BPM-I01-niveles.md](BPM-I01-niveles.md). Despliegue: [BPM-I01-despliegue.md](BPM-I01-despliegue.md).
Incluye #1098, #1099, #1100 y #1101. Fecha: 2026-12-31. Código probado: backend `682203cc`, frontend `c7e7982` y
`7646dec`.

**Estado:** las reglas están implementadas y probadas con datos sintéticos. Falta la configuración institucional y una
prueba con aprobadores reales e independientes. Este documento no declara conformidad con ninguna norma.

| Origen de la evidencia | Dónde | Qué demuestra |
|---|---|---|
| [Pruebas sintéticas](#pruebas-sintéticas-fuera-de-azure) | SQL Server local y navegador con respuestas simuladas | Que las reglas y las pantallas se comportan como se pide |
| [Pruebas en Azure](#pruebas-en-azure-backend-dev2) | `backend-dev2` desde la preview | Que el recorrido funciona desplegado, sin aprobadores independientes |

## Pruebas sintéticas, fuera de Azure

| Tema | Comprobación | Prueba (`tests/integration/bpm_i01_funcional_lab.py`) |
|---|---|---|
| Montos y niveles | 5.000 con nivel 1; 8.000 exige nivel 2; sin figurar o sin rol no se aprueba | `test_montos_y_niveles_por_la_api` |
| Segregación | Quien creó, debe o garantiza la operación no la aprueba ni la rechaza, y el intento se audita | `test_quien_participa_en_la_operacion_no_la_decide` |
| Firmas conjuntas | Dos personas distintas; sin voto repetido, tampoco con votos simultáneos; un rechazo cierra | `test_firma_conjunta_…`, `test_un_rechazo_…`, `test_votos_simultaneos_…` |
| Ponderación | Personas y suma a la vez; una persona que pondera 2 no vale por dos firmas | `test_una_ponderacion_de_dos_…`, `test_ponderacion_y_personas_…` |
| Órganos | Sujeto a cupo: solo el Consejo. Refinanciamiento: Consejo o Gerencia con su tope. Un Consejo incompleto no se suple | `test_sujeto_a_cupo_…`, `test_consejo_incompleto_…`, `test_tope_…`, `test_refinanciamiento_…` |
| Encargos | Valen el nivel y la ponderación de quien delega; el puesto en el Consejo no se encarga; vencido, futuro o revocado no sirve | `test_encargo_…`, `test_el_puesto_en_el_consejo_…` |
| Vigencias | Otra persona aprueba la configuración; una versión futura no rige antes; se rechazan solapes y huecos | `test_la_configuracion_la_aprueba_…`, `test_vigencia_futura_…`, `test_una_exigencia_que_sube_…` |
| Auditoría | Código de soporte, entidad, agencia, nivel, órgano, ponderación y motivos, sin datos personales; el voto no se modifica | `test_la_decision_llega_a_la_auditoria_…`, `test_un_voto_no_se_modifica_…` |
| Varias cooperativas | Con los mismos identificadores, cada una ve, decide y audita solo lo suyo; sin entidad no se ve nada | `test_cada_cooperativa_…`, `test_mismos_identificadores_…`, `test_la_configuracion_no_cruza_…`, `test_sin_cooperativa_…` |

Resultado: **28 pruebas correctas** en el laboratorio funcional, 22 en `bpm_i01_sql_lab.py` y 27 unitarias en
`test_creditos_niveles.py`. Se comprobó además que el laboratorio falla si se quita la exigencia de personas distintas o
si se permite delegar el puesto en un órgano.

### Cómo se probó

SQL Server local con bases temporales que se crean y se borran, las dos migraciones aplicadas y dos cooperativas
sintéticas. Son reales las rutas, los permisos, la doble aprobación, RLS y la auditoría. Se simulan el proveedor de
identidad y el almacén de documentos. Las solicitudes se insertan ya en revisión manual, y el crédito a refinanciar y su
revisión se insertan directamente: su registro previo no forma parte de esta prueba.

Para repetirlo: `pytest tests/integration/bpm_i01_funcional_lab.py` con SQL Server local. No usa Azure.

### Revisión visual

31 casos con respuestas simuladas, en claro, oscuro y 375 px; 29 de ellos también en inglés: bandeja, expediente, voto,
error, solicitud y decisión de refinanciamientos, ficha del cliente, Configuración de créditos y pantallas que comparten
componentes. Sin desbordes de página. Bóvedas, Usuarios, subproducto y numeración se ven idénticas a `develop`; en
Asientos solo cambia el «$», ahora centrado. Las demás pantallas con campos de monto no se capturaron.

La revisión completa se hizo sobre `c7e7982`. Los ajustes que salieron de ella (fecha propuesta al programar una versión,
texto del vínculo que alcanza a ambas personas, avisos y puntuación) se corrigieron en `7646dec` y se comprobaron de nuevo
en las pantallas afectadas, no en todas.

## Pruebas en Azure, `backend-dev2`

Informadas por la persona responsable del despliegue; el laboratorio sintético no las reproduce:

- Migraciones aplicadas y comparación del catálogo sin diferencias inesperadas.
- Despliegue del backend.
- Cuatro pruebas correctas desde la preview: otorgamientos de 5.000 y 15.000, sujeto a cupo y refinanciamiento.

Demuestran el recorrido técnico, no una aprobación independiente.

## Dependencias institucionales pendientes

Ningún cambio de código las sustituye.

| Pendiente | Quién lo resuelve | Evidencia esperada |
|---|---|---|
| Lista de aprobadores reales: persona, nivel, ponderación y órgano | Cada cooperativa | Acuerdo escrito y versión aprobada por otra persona |
| Consejo con al menos tantas personas como firmas se pidan | Cada cooperativa | `EnConsejo` cubre `FirmasSobreMaximo` en `diagnosticar_operaciones.sql` |
| Tope de la Gerencia y su sustento | Cada cooperativa | Referencia al estatuto, reglamento o acta |
| Validación funcional de la ponderación | Responsable de la HU | Confirmación en la issue |
| Prueba con personas independientes en `backend-dev2` | QA y aprobadores reales | Código de soporte, votos y auditoría de cada caso |

La prueba con personas reales cubre: firma conjunta de dos personas, sujeto a cupo decidido por el Consejo,
refinanciamiento decidido por Consejo o Gerencia, y rechazo del intento de quien creó la solicitud.

## Límites conocidos

- Novación y operaciones contingentes no tienen flujo propio en la aplicación, por lo que no se probaron de extremo a
  extremo.
- La pertenencia a un órgano se declara en la configuración; se contrasta a mano con GOB-I01.
- No se añaden etiquetas `REQ`: ningún requisito completo queda acreditado solo con estas pruebas.
