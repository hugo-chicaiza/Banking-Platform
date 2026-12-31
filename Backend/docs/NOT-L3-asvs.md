# NOT-L3 · Notificaciones frente a OWASP ASVS 5.0.0

Alcance: el backend de Notificaciones (avisos, plantillas, preferencias y alertas de gestión) y la
revisión de alertas de seguridad. Solo aparecen los requisitos evaluados; no es una certificación
ni una evaluación del despliegue.

- **cumple**: la prueba citada lo comprueba dentro de este alcance. Las rutas son relativas a
  `Backend/tests/`; las de `integration/` necesitan SQL Server.
- **no aplica**: con el motivo.
- **pendiente**: sin evidencia completa todavía.
- **plataforma**: lo cubre una parte común a todo el sistema, no este módulo.

Los capítulos V3, V6 (salvo 6.3.5 y 6.3.7), V7 y V9 a V13 son comunes a la plataforma y se siguen en
#2168. Los requisitos de V1, V2, V4, V5, V8, V14, V15 y V16 están todos en la tabla.

## Límites del módulo

| Qué | Máximo | Dónde se cuenta |
|---|---|---|
| Altas de avisos | 5 por cliente y tipo en 24 horas. Una baja u oposición no se frena | Base de datos |
| Guardar, simular, previsualizar, atender | 30 por persona y minuto | Memoria de cada instancia (#1809) |
| Consultar avisos, preferencias y alertas | 60 por persona y minuto | Memoria de cada instancia (#1809) |
| Subir archivos | 10 por persona y minuto. Solo PDF, de 2 MB, y 3 por versión | Memoria de cada instancia; tamaño y cantidad, en cada carga |
| Archivos guardados | 50 por persona cada 30 días, hasta 100 MB | Base de datos |
| Versiones de una plantilla | 20 por consulta, más la vigente | Consulta |
| Historial de altas y bajas | 100 registros por consulta | Consulta |

Lo más costoso es analizar y cifrar un archivo, buscar en el historial de avisos y la limpieza diaria
de archivos sin uso, que trabaja por lotes de 200. El despacho de avisos corre aparte, como tarea.

## Reglas de entrada

Las comprueba el servidor, se use o no la pantalla. Un campo no previsto en el cuerpo se rechaza.
En las plantillas, las preferencias y los comentarios, un emoji cuenta como dos caracteres; en el máximo
de un SMS, como uno.

| Dato | Formato y máximo |
|---|---|
| Asunto de plantilla | 1 a 150; una sola línea, sin caracteres de control |
| Cuerpo de plantilla | 1 a 2000; sin caracteres de control salvo saltos de línea. En SMS, 450 |
| Texto de plantilla | Solo las variables del evento; sin enlaces, invisibles, tarjetas completas ni pedir claves |
| Código de evento | `A-Z`, `0-9` y `_`, hasta 40; en plantillas y simulación, uno del catálogo |
| Importe (monto mínimo y simulación) | Mayor que 0; hasta 18 dígitos, 2 decimales |
| Fechas de vigencia | Fechas; la final no es pasada ni el 31/12/9999 |
| Horario preferido | Hora y minutos, sin zona |
| Canales | De 1 a 4 entre app, SMS, correo y WhatsApp, sin repetir |
| Versión de las preferencias | Opaca, de 1 a 64 |
| Tipo, acción, medio y quién autoriza | Valores de una lista cerrada |
| Referencia de la autorización | Hasta 100, en una línea |
| Versión del texto aceptado | Hasta 80, en una línea |
| Comentario de una alerta de gestión | 1 a 500, con algo visible; sin caracteres de control salvo saltos de línea |
| Versión de la alerta y responsable | Enteros (no texto ni decimales) entre 1 y 2147483647 |
| Umbral de una regla de gestión | 2 decimales, dentro del rango de cada regla (tabla siguiente) |
| Frecuencia de una regla de gestión | Entero de 5 a 10080 minutos |
| Regla de alerta de seguridad | Cantidad de 1 a 100000; ventana de 1 a 43200 minutos; agrupación y estado de lista |
| Nota de revisión | 1 a 500 caracteres; sin tabulaciones ni saltos de línea |
| Filtros del historial | Fechas obligatorias, como máximo un año; evento, canal y estado con formato o lista |
| Aviso que pide otro módulo | Clave de 1 a 100 sin espacios; asunto de una línea hasta 150; texto hasta 2000 |

| Regla de gestión | Rango del umbral |
|---|---|
| Cuenta con saldo negativo | -1000000 a 0 dólares |
| Bóveda bajo su límite mínimo; bóveda o caja sobre su máximo | 1 a 200 por ciento |
| Diferencia de cajero vencida; póliza por caducar | 0 a 365 días, sin decimales |

Reglas que combinan datos:

- La vigencia final no es anterior a la inicial.
- Se indican las dos horas del horario o ninguna, y no pueden ser iguales. Puede cruzar la medianoche.
- La versión del texto aceptado va solo al autorizar lo comercial. Al confirmar rige la ya aceptada.
- Quién autoriza va solo en una autorización comercial. Desde los 15 años autoriza el propio cliente; por
  una empresa o un menor de 15, su representante.
- La autorización comercial exige referencia, versión del texto y quién autoriza.
- Cada evento exige sus datos en el texto: dónde reportar, los del movimiento, la protección de claves o
  cómo darse de baja.
- Una reasignación nombra una persona o un cargo, solo uno, activo y con alguien que lo ocupe.
- Una regla de gestión activa exige responsable, como máximo uno, y una fuente de datos.
- Un aviso va a un cliente o a un usuario, solo a uno. La cobranza va a un cliente e indica su relación.

## Archivos adjuntos

Solo las plantillas de correo admiten archivos, y solo quien creó el borrador los agrega o quita.

| Qué | Regla |
|---|---|
| Tipo y extensión | PDF por su contenido y con extensión `.pdf` |
| Tamaño y cantidad | 2 MB por archivo, uno por solicitud y 3 por versión; 50 por persona cada 30 días |
| Comprimidos | No se admiten. Lo que el PDF trae comprimido por dentro solo se abre en memoria, al analizarlo |
| Análisis | Reglas locales y antivirus, antes de cifrar y guardar |
| Si el análisis lo rechaza | Responde 422 y no se guarda |
| Si el análisis no está disponible | Responde 503 y no se guarda |
| Descarga | Siempre como adjunto, con la extensión del tipo detectado; nunca se muestra ni se ejecuta |

El nombre recibido solo sirve para mostrarlo: se le quita la ruta y se recorta.

## Quién puede hacer qué

| Función | Roles |
|---|---|
| Consultar el historial de avisos | ADMIN, SUPERVISOR, AUDITOR (matriz) |
| Consultar plantillas y descargar adjuntos | ADMIN, SUPERVISOR, AUDITOR (matriz) |
| Previsualizar, crear, editar, descartar y enviar a aprobar plantillas; adjuntos | ADMIN, SUPERVISOR (matriz) |
| Aprobar una plantilla | ADMIN o SUPERVISOR, o quien tenga su encargo vigente; nunca quien la escribió |
| Consultar, guardar y simular preferencias; altas y bajas | ASESOR, SUPERVISOR, ADMIN (cualquier agencia) |
| Ver reglas de gestión y buscar responsables | ADMIN, SUPERVISOR |
| Pedir el cambio de una regla de gestión | ADMIN |
| Ver alertas de gestión | Cualquier persona con sesión, según el dato (abajo) |
| Tomar y atender una alerta de gestión | Solo su responsable |
| Reasignar una alerta de gestión | ADMIN, SUPERVISOR |
| Ver y revisar alertas de seguridad; ver y pedir el cambio de sus reglas | ADMIN (matriz) |
| Aprobar el cambio de una regla de gestión o de seguridad | Otra persona: ADMIN, con `parametros:aprobar` o con un encargo vigente de alguien que pueda aprobar |

Según el dato:

- Todo se limita a la cooperativa de la sesión.
- Las rutas del historial, las plantillas y las alertas de seguridad exigen además sesión en la matriz.
  Aprobar sigue las reglas de la cola común de aprobaciones.
- ADMIN y SUPERVISOR ven todas las alertas de gestión. Los demás, las suyas y las de los cargos que ocupan
  hoy; una ajena responde igual que una que no existe.
- Un borrador lo edita y lo envía a aprobar solo quien lo creó.

Según el campo y el estado:

| Dato | Lectura | Escritura |
|---|---|---|
| Aviso enviado | Destino enmascarado; no salen la clave ni la huella | Lo crean los módulos que avisan y lo avanza el despacho; ninguna ruta lo edita |
| Adjunto | Nombre y tamaño; no la clave del almacén | Solo en un borrador de correo propio |
| Versión de plantilla | Texto, estado, vigencia, autor y aprobador | Solo en borrador; estado y autor los pone el servidor |
| Preferencias | Canales, horario, mínimo e historial | Solo filtran avisos informativos y comerciales |
| Altas y bajas | Las acciones posibles según el estado actual | Solo la acción que corresponde a ese estado |
| Alerta de gestión | Sin el cliente ni el número completo de cuenta | Atendida ya no cambia; el historial no se modifica |
| Alerta de seguridad | Con sus eventos, revisor y nota | Solo la nota, una vez, al revisarla |

## Qué queda registrado

| Qué | Dónde |
|---|---|
| Crear, editar, descartar y aprobar plantillas; preferencias, altas y bajas; reglas y alertas | Bitácora |
| Consultar el detalle de un aviso, las preferencias de un cliente o las alertas de seguridad | Bitácora |
| Acceso denegado (401 y 403) | Bitácora |
| Datos no válidos, reglas incumplidas, exceso de ritmo y análisis no disponible | Registro de la aplicación |
| Intento de envío fallido | Registro de la aplicación e historial del aviso |

## Requisitos

| ASVS | Estado | Evidencia o motivo |
|---|---|---|
| 1.1.1 | cumple | `unit/test_notificaciones_plantillas.py::test_un_texto_con_caracteres_especiales_vuelve_igual_como_json` |
| 1.1.2, 1.2.3 | cumple | `unit/test_notificaciones_plantillas.py::test_un_texto_con_caracteres_especiales_vuelve_igual_como_json` |
| 1.2.1 | cumple | `unit/test_notificaciones_plantillas.py::test_un_texto_con_caracteres_especiales_vuelve_igual_como_json`<br>`unit/test_notificaciones_plantillas.py::test_el_nombre_del_adjunto_no_lleva_ruta_y_conserva_la_extension`<br>`unit/test_documentos.py::test_enlace_de_descarga` |
| 1.2.2 | no aplica | El módulo no arma enlaces ni direcciones con datos recibidos; las plantillas no admiten enlaces |
| 1.2.4 | cumple | `unit/test_notificaciones.py::test_un_filtro_viaja_como_parametro_de_la_consulta`<br>`unit/test_notificaciones.py::test_el_sql_del_modulo_es_fijo`<br>`integration/test_alertas_negocio_sql.py::test_buscar_responsables_y_comodines` |
| 1.2.5 | no aplica | El módulo no ejecuta comandos del sistema |
| 1.2.6 | no aplica | El módulo no usa LDAP |
| 1.2.7 | no aplica | El módulo no procesa XML |
| 1.2.8 | no aplica | El módulo no usa LaTeX |
| 1.2.9 | no aplica | Ninguna expresión regular se arma con datos recibidos |
| 1.2.10 | no aplica | El módulo no exporta CSV ni hojas de cálculo |
| 1.3.1 | no aplica | Solo texto plano; el módulo no recibe ni genera HTML |
| 1.3.2 | no aplica | El módulo no ejecuta código dinámico |
| 1.3.3 | cumple | `unit/test_notificaciones.py::test_el_remitente_queda_en_una_linea`<br>`unit/test_notificaciones.py::test_un_aviso_mal_formado_no_se_crea`<br>`unit/test_notificaciones_plantillas.py::test_un_borrador_invalido_no_se_guarda` |
| 1.3.4 | no aplica | El módulo no recibe SVG, solo PDF |
| 1.3.5 | cumple | `unit/test_notificaciones_plantillas.py::test_un_valor_con_llaves_no_se_vuelve_a_interpretar`<br>`unit/test_notificaciones_plantillas.py::test_no_se_guarda_un_texto_que_incumple` |
| 1.3.6 | no aplica | El módulo no llama a otros servicios con direcciones recibidas; los conectores son simulados |
| 1.3.7 | cumple | `unit/test_notificaciones_plantillas.py::test_un_valor_con_llaves_no_se_vuelve_a_interpretar`<br>`unit/test_notificaciones_plantillas.py::test_no_se_guarda_un_texto_que_incumple` |
| 1.3.8 | no aplica | El módulo no usa JNDI |
| 1.3.9 | no aplica | El módulo no usa memcache |
| 1.3.10 | no aplica | Ninguna cadena de formato se arma con datos recibidos |
| 1.3.11 | cumple | `unit/test_notificaciones.py::test_un_aviso_mal_formado_no_se_crea`<br>`unit/test_notificaciones.py::test_el_remitente_queda_en_una_linea` |
| 1.3.12 | cumple | `unit/test_notificaciones_plantillas.py::test_revisar_no_se_atasca_con_una_entrada_hostil` |
| 1.4.1, 1.4.3 | no aplica | Python gestiona la memoria; el módulo no tiene código nativo |
| 1.4.2 | pendiente | En revisión |
| 1.5.1 | no aplica | El módulo no procesa XML |
| 1.5.2 | cumple | `unit/test_notificaciones.py::test_todas_las_rutas_leen_el_json_con_el_mismo_lector`<br>`unit/test_notificaciones.py::test_ninguna_escritura_del_modulo_admite_campos_de_mas` |
| 1.5.3 | cumple | `unit/test_notificaciones.py::test_todas_las_rutas_leen_el_json_con_el_mismo_lector`<br>Un solo lector para el cuerpo JSON de las peticiones |
| 2.1.1, 2.1.2 | cumple | Reglas de entrada, en este documento<br>`unit/test_notificaciones_plantillas.py::test_un_borrador_invalido_no_se_guarda`<br>`unit/test_notificaciones_plantillas.py::test_unas_preferencias_invalidas_no_se_guardan`<br>`unit/test_notificaciones_plantillas.py::test_no_se_guarda_un_texto_que_incumple`<br>`unit/test_notificaciones_plantillas.py::test_un_horario_puede_cruzar_la_medianoche` |
| 2.1.3 | cumple | Límites del módulo, en este documento |
| 2.2.1 | pendiente | En revisión |
| 2.2.2 | cumple | `unit/test_notificaciones_plantillas.py::test_un_borrador_invalido_no_se_guarda`<br>`unit/test_notificaciones_plantillas.py::test_un_campo_de_mas_no_se_acepta`<br>Llaman a la API sin pasar por la pantalla |
| 2.2.3 | cumple | `unit/test_notificaciones_plantillas.py::test_un_borrador_invalido_no_se_guarda`<br>`unit/test_notificaciones_plantillas.py::test_autoriza_quien_puede_hacerlo` |
| 2.3.1 | cumple | `unit/test_notificaciones_plantillas.py::test_alta_confirmacion_y_baja_dejan_constancia`<br>`unit/test_notificaciones_plantillas.py::test_descartada_en_aprobacion_ya_no_se_puede_aplicar` |
| 2.3.2 | cumple | `unit/test_notificaciones_plantillas.py::test_las_altas_tienen_un_maximo_diario_y_la_baja_nunca_se_frena`<br>`unit/test_notificaciones_plantillas.py::test_las_altas_se_cuentan_con_el_cliente_ya_bloqueado`<br>`unit/test_notificaciones_plantillas.py::test_los_adjuntos_tienen_limites` |
| 2.3.3 | cumple | `integration/test_notificaciones_sql.py::test_si_la_operacion_se_revierte_no_hay_aviso`<br>`integration/test_alertas_negocio_sql.py::test_si_el_aviso_falla_la_reasignacion_se_revierte` |
| 2.3.4 | cumple | `integration/test_notificaciones_sql.py::test_dos_procesos_no_toman_el_mismo_envio` |
| 2.3.5 | cumple | `unit/test_notificaciones_plantillas.py::test_quien_la_escribio_no_la_aprueba`<br>`integration/test_notificaciones_plantillas_sql.py::test_la_base_protege_lo_aprobado_y_lo_enviado` |
| 2.4.1 | cumple | `unit/test_notificaciones_plantillas.py::test_las_altas_tienen_un_maximo_diario_y_la_baja_nunca_se_frena`<br>`unit/test_notificaciones_plantillas.py::test_el_ritmo_se_cuenta_por_persona`<br>`unit/test_notificaciones_plantillas.py::test_subir_archivos_tiene_un_maximo_menor`<br>`unit/test_notificaciones_plantillas.py::test_toda_escritura_y_consulta_de_clientes_cuenta_por_persona`<br>`unit/test_notificaciones_plantillas.py::test_recorrer_las_preferencias_de_muchos_clientes_tiene_un_maximo`<br>`integration/test_notificaciones_plantillas_sql.py::test_las_altas_del_dia_se_cuentan_por_cliente_tipo_y_entidad`<br>El máximo por minuto se cuenta en cada instancia; compartirlo es #1809 |
| 2.4.2 | no aplica | El módulo no registra transacciones; el ritmo de las operaciones de negocio es #2191 |
| 4.1.1 | cumple | `unit/test_notificaciones_plantillas.py::test_un_texto_con_caracteres_especiales_vuelve_igual_como_json`<br>`unit/test_documentos.py::test_enlace_de_descarga` |
| 4.1.2, 4.1.3 | plataforma | Servidor web, proxy y cabeceras: #2168 |
| 4.1.4 | cumple | `unit/test_notificaciones.py::test_un_metodo_no_declarado_se_rechaza` |
| 4.1.5 | no aplica | Los conectores son simulados y ningún mensaje del módulo cruza a otro sistema; se evalúa de nuevo al conectar un proveedor |
| 4.2.1 a 4.2.5 | plataforma | Servidor web, proxy y cabeceras: #2168 |
| 4.3.1, 4.3.2 | no aplica | El módulo no usa GraphQL |
| 4.4.1 a 4.4.4 | no aplica | El módulo no usa WebSocket |
| 5.1.1 | cumple | Archivos adjuntos, en este documento<br>`unit/test_notificaciones_plantillas.py::test_el_contrato_declara_los_limites_del_adjunto`<br>`unit/test_notificaciones_plantillas.py::test_un_adjunto_pasa_por_el_antivirus` |
| 5.2.1 | pendiente | En revisión |
| 5.2.2 | cumple | `unit/test_notificaciones_plantillas.py::test_un_adjunto_exige_la_extension_pdf`<br>`unit/test_documentos.py::test_tipo_por_contenido_y_tamano` |
| 5.2.3, 5.2.5 | no aplica | Solo se admite PDF; no se reciben archivos comprimidos |
| 5.2.4 | cumple | `unit/test_notificaciones_plantillas.py::test_cada_persona_tiene_una_cuota_de_archivos`<br>`unit/test_notificaciones_plantillas.py::test_dos_cargas_a_la_vez_no_pasan_de_la_cuota`<br>`integration/test_notificaciones_plantillas_sql.py::test_la_cuota_cuenta_lo_que_subio_cada_persona`<br>`integration/test_notificaciones_plantillas_sql.py::test_las_cargas_de_una_persona_pasan_de_una_en_una` |
| 5.2.6 | no aplica | No se reciben imágenes |
| 5.3.1 | cumple | `unit/test_notificaciones_plantillas.py::test_subir_descargar_y_quitar_un_adjunto`<br>`unit/test_documentos.py::test_lo_que_sube_un_usuario_se_analiza_antes_de_guardar`<br>Se guarda cifrado, fuera de toda carpeta pública |
| 5.3.2 | cumple | `unit/test_notificaciones_plantillas.py::test_el_nombre_del_adjunto_no_lleva_ruta_y_conserva_la_extension`<br>`unit/test_documentos.py::test_nunca_sobrescribe_y_cada_guardado_es_otra_clave` |
| 5.3.3 | no aplica | No se admiten archivos comprimidos y el análisis del PDF no escribe en disco ni usa rutas recibidas |
| 5.4.1 | cumple | `unit/test_notificaciones_plantillas.py::test_el_nombre_del_adjunto_no_lleva_ruta_y_conserva_la_extension` |
| 5.4.2 | cumple | `unit/test_pdf.py::test_nombre_de_archivo_seguro`<br>`unit/test_documentos.py::test_enlace_de_descarga` |
| 5.4.3 | cumple | `unit/test_notificaciones_plantillas.py::test_un_adjunto_pasa_por_el_antivirus` |
| 6.3.5 | pendiente | `unit/test_eventos_proveedor.py`, `integration/test_eventos_avisos_sql.py`. Falta la prueba en QA con WorkOS (#2185) |
| 6.3.7 | pendiente | `unit/test_eventos_proveedor.py`, `integration/test_eventos_avisos_sql.py`. Falta la prueba en QA con WorkOS (#2185) |
| 8.1.1, 8.1.2 | cumple | Quién puede hacer qué, en este documento<br>`unit/test_autorizacion.py::test_tabla_de_roles_cubre_todas_las_rutas_protegidas` |
| 8.1.3, 8.1.4, 8.2.4, 8.3.2, 8.4.2 | plataforma | Sesión, autenticación y acceso de administración: #2168 |
| 8.2.1 | cumple | `unit/test_autorizacion.py::test_tabla_de_roles_cubre_todas_las_rutas_protegidas`<br>`unit/test_autorizacion.py::test_rol_fuera_de_la_tarea_recibe_403` |
| 8.2.2 | cumple | `unit/test_alertas_negocio.py::test_una_alerta_ajena_responde_igual_que_una_que_no_existe`<br>`unit/test_alertas_atencion.py::test_solo_su_responsable_la_atiende`<br>`unit/test_notificaciones.py::test_otra_agencia_no_ve_el_historial`<br>`unit/test_notificaciones_plantillas.py::test_otra_agencia_no_administra_plantillas`<br>`unit/test_notificaciones_plantillas.py::test_un_cliente_de_otra_entidad_no_existe` |
| 8.2.3 | cumple | `unit/test_notificaciones.py::test_el_detalle_muestra_intentos_y_deja_constancia`<br>`unit/test_notificaciones.py::test_ninguna_escritura_del_modulo_admite_campos_de_mas` |
| 8.3.1 | cumple | `unit/test_autorizacion.py::test_toda_ruta_de_la_api_exige_sesion`<br>`unit/test_autorizacion.py::test_rol_fuera_de_la_tarea_recibe_403` |
| 8.3.3 | cumple | `unit/test_alertas_atencion.py::test_solo_su_responsable_la_atiende`<br>`unit/test_alertas_negocio.py::test_una_alerta_ajena_responde_igual_que_una_que_no_existe`<br>Se decide con la persona de la sesión; el despacho no decide permisos |
| 8.4.1 | cumple | `integration/test_notificaciones_sql.py::test_una_entidad_no_ve_ni_despacha_los_avisos_de_otra`<br>`integration/test_notificaciones_plantillas_sql.py::test_cada_entidad_tiene_su_propia_plantilla`<br>`integration/test_alertas_negocio_sql.py::test_otra_entidad_no_ve_ni_toca_la_alerta_ni_su_historial` |
| 14.1.1, 14.1.2 | cumple | [Inventario de activos sensibles](seguridad/01-activos-sensibles.md) |
| 14.2.1 | pendiente | En revisión |
| 14.2.2 | cumple | `unit/test_notificaciones.py::test_ninguna_respuesta_del_modulo_queda_en_cache`<br>`unit/test_alertas.py::test_alerta_revisada_conserva_eventos_revisor_nota_y_no_se_elimina`<br>El módulo no guarda respuestas ni datos de clientes en memoria |
| 14.2.3 | cumple | `unit/test_notificaciones_plantillas.py::test_subir_un_adjunto_no_consulta_servicios_externos`<br>Los conectores son simulados: ningún dato sale a terceros |
| 14.2.4 | plataforma | Cifrado en reposo y protección por nivel de dato: #2168 |
| 14.2.5 | plataforma | Caché de la web: #2168 |
| 14.2.6 | cumple | `unit/test_notificaciones.py::test_el_destino_solo_se_guarda_enmascarado`<br>`unit/test_notificaciones_plantillas.py::test_ningun_aviso_lleva_un_numero_de_tarjeta_completo` |
| 14.2.7 | pendiente | En revisión |
| 14.2.8 | pendiente | En revisión |
| 14.3.1, 14.3.3 | plataforma | Navegador (frontend): #2168 |
| 14.3.2 | cumple | `unit/test_notificaciones.py::test_ninguna_respuesta_del_modulo_queda_en_cache`<br>`unit/test_notificaciones_plantillas.py::test_subir_descargar_y_quitar_un_adjunto`<br>`unit/test_alertas.py::test_alerta_revisada_conserva_eventos_revisor_nota_y_no_se_elimina` |
| 15.1.1, 15.1.2, 15.1.4, 15.1.5 | plataforma | Dependencias, componentes y entrega: #2168 |
| 15.1.3 | cumple | Límites del módulo, en este documento |
| 15.2.1, 15.2.3 a 15.2.5 | plataforma | Dependencias, componentes y entrega: #2168 |
| 15.2.2 | cumple | `unit/test_notificaciones_plantillas.py::test_las_versiones_se_leen_por_partes_y_la_vigente_siempre_esta`<br>`integration/test_notificaciones_plantillas_sql.py::test_las_versiones_se_leen_por_partes`<br>`unit/test_clientes_archivos.py::test_limpieza_conserva_los_pdf_de_plantillas_en_uso`<br>`integration/test_notificaciones_plantillas_sql.py::test_la_limpieza_reconoce_los_pdf_de_plantillas_en_uso` |
| 15.3.1 | cumple | `unit/test_notificaciones.py::test_el_detalle_muestra_intentos_y_deja_constancia` |
| 15.3.2 | no aplica | El módulo no hace solicitudes HTTP salientes; los conectores son simulados |
| 15.3.3 | cumple | `unit/test_notificaciones.py::test_ninguna_escritura_del_modulo_admite_campos_de_mas`<br>`unit/test_notificaciones_plantillas.py::test_un_campo_de_mas_no_se_acepta` |
| 15.3.4 | plataforma | Servidor web, proxy y cabeceras: #2168 |
| 15.3.5 | cumple | `unit/test_alertas_atencion.py::test_la_version_es_un_entero`<br>`unit/test_alertas_atencion.py::test_el_responsable_es_un_entero`<br>`unit/test_alertas_negocio.py::test_el_cambio_queda_como_solicitud` |
| 15.3.6 | plataforma | Navegador (frontend): #2168 |
| 15.3.7 | cumple | `unit/test_notificaciones.py::test_el_historial_rechaza_parametros_repetidos_o_desconocidos`<br>`unit/test_alertas_negocio.py::test_un_parametro_repetido_o_desconocido_se_rechaza`<br>`unit/test_notificaciones_plantillas.py::test_las_listas_de_plantillas_no_admiten_parametros` |
| 15.4.1 | pendiente | En revisión |
| 15.4.2 | cumple | `integration/test_alertas_negocio_sql.py::test_dos_personas_atienden_a_la_vez_y_gana_una`<br>`unit/test_notificaciones_plantillas.py::test_la_version_se_compara_con_el_cliente_ya_bloqueado` |
| 15.4.3 | cumple | `integration/test_notificaciones_plantillas_sql.py::test_las_cargas_de_una_persona_pasan_de_una_en_una`<br>El turno de carga es por persona, tiene espera máxima y se libera al terminar la transacción |
| 15.4.4 | cumple | `unit/test_notificaciones.py::test_el_despacho_suelta_el_hilo_al_agotar_su_tiempo`<br>`unit/test_eventos_avisos.py::test_lo_que_espera_turno_no_se_repite_y_lo_empezado_si` |
| 16.1.1 | plataforma | Inventario de los registros: #2168 |
| 16.2.1 | cumple | `unit/test_alertas_atencion.py::test_queda_auditada_sin_el_comentario`<br>`unit/test_logs.py::test_formato_lleva_hora_nivel_modulo_y_trace_id`<br>`unit/test_logs.py::test_cada_peticion_deja_una_linea_sin_query_string` |
| 16.2.2 | cumple | `unit/test_logs.py::test_la_hora_sale_en_utc_aunque_el_equipo_use_otra_zona`<br>`unit/test_auditoria_integridad.py::test_la_hora_de_la_bitacora_la_pone_la_base_en_utc`<br>La sincronización de relojes es de la plataforma (#2168) |
| 16.2.3 | plataforma | Destino de los registros: #2168 |
| 16.2.4 | plataforma | Formato de los registros y su procesador: #2168 |
| 16.2.5 | cumple | `unit/test_notificaciones.py::test_los_logs_del_despacho_no_llevan_destino_ni_contenido`<br>`unit/test_alertas_atencion.py::test_queda_auditada_sin_el_comentario`<br>`unit/test_alertas.py::test_alerta_revisada_conserva_eventos_revisor_nota_y_no_se_elimina` |
| 16.3.1 | plataforma | Sesión, autenticación y acceso de administración: #2168 |
| 16.3.2 | cumple | `unit/test_autorizacion.py::test_toda_ruta_de_la_api_exige_sesion`<br>`unit/test_autorizacion.py::test_403_auditado_con_el_usuario_vinculado`<br>`unit/test_alertas_atencion.py::test_un_rechazo_queda_auditado` |
| 16.3.3 | cumple | Qué queda registrado, en este documento<br>`unit/test_notificaciones_plantillas.py::test_lo_rechazado_queda_en_el_log_sin_el_dato`<br>`unit/test_alertas_atencion.py::test_un_rechazo_queda_auditado` |
| 16.3.4 | cumple | `unit/test_notificaciones.py::test_los_logs_del_despacho_no_llevan_destino_ni_contenido`<br>`unit/test_errors.py::test_error_500_es_generico_y_el_log_no_tiene_detalles`<br>`unit/test_notificaciones_plantillas.py::test_lo_rechazado_queda_en_el_log_sin_el_dato` |
| 16.4.1 | cumple | `unit/test_logs.py::test_salto_de_linea_no_crea_entradas_falsas` |
| 16.4.2, 16.4.3 | plataforma | Protección y envío de los registros: #2168 |
| 16.5.1 | cumple | `unit/test_errors.py::test_error_500_es_generico_y_el_log_no_tiene_detalles`<br>`unit/test_errors.py::test_throw_de_bd_se_traduce_sin_exponer_sql` |
| 16.5.2 | cumple | `unit/test_notificaciones.py::test_un_conector_que_lanza_es_un_intento_fallido_sin_transaccion_abierta`<br>`unit/test_notificaciones_plantillas.py::test_un_adjunto_pasa_por_el_antivirus` |
| 16.5.3 | cumple | `unit/test_notificaciones_plantillas.py::test_sin_su_evento_no_se_guardan_las_preferencias`<br>`unit/test_notificaciones_plantillas.py::test_sin_su_evento_no_se_edita_la_plantilla`<br>`unit/test_alertas.py::test_sin_su_evento_la_revision_no_se_guarda` |
| 16.5.4 | cumple | `unit/test_errors.py::test_error_500_es_generico_y_el_log_no_tiene_detalles` |
| V17 | no aplica | El módulo no usa WebRTC |
