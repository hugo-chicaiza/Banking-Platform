# NOT-L3 · Notificaciones frente a OWASP ASVS 5.0.0

Alcance: el backend de Notificaciones (avisos, plantillas, preferencias y alertas de gestión) y la
revisión de alertas de seguridad. Solo aparecen los requisitos evaluados; no es una certificación
ni una evaluación del despliegue.

- **cumple**: la prueba citada lo comprueba dentro de este alcance. Las rutas son relativas a
  `Backend/tests/`; las de `integration/` necesitan SQL Server.
- **no aplica**: con el motivo.
- **pendiente**: sin evidencia completa todavía.

Los capítulos V3, V6 (salvo 6.3.5 y 6.3.7), V7 y V9 a V13 son comunes a la plataforma y se siguen en
#2168. De los demás, un requisito que no aparece no se ha evaluado aquí.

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

## Requisitos

| ASVS | Estado | Evidencia o motivo |
|---|---|---|
| 1.2.4 | cumple | `unit/test_notificaciones.py::test_un_filtro_viaja_como_parametro_de_la_consulta`<br>`unit/test_notificaciones.py::test_el_sql_del_modulo_es_fijo`<br>`integration/test_alertas_negocio_sql.py::test_buscar_responsables_y_comodines` |
| 1.3.7 | cumple | `unit/test_notificaciones_plantillas.py::test_un_valor_con_llaves_no_se_vuelve_a_interpretar`<br>`unit/test_notificaciones_plantillas.py::test_no_se_guarda_un_texto_que_incumple` |
| 1.3.11 | cumple | `unit/test_notificaciones.py::test_un_aviso_mal_formado_no_se_crea`<br>`unit/test_notificaciones.py::test_el_remitente_queda_en_una_linea` |
| 1.3.12 | cumple | `unit/test_notificaciones_plantillas.py::test_revisar_no_se_atasca_con_una_entrada_hostil` |
| 2.1.3 | cumple | Límites del módulo, en este documento |
| 2.2.1 | cumple | `unit/test_notificaciones_plantillas.py::test_un_borrador_invalido_no_se_guarda`<br>`unit/test_notificaciones_plantillas.py::test_unas_preferencias_invalidas_no_se_guardan`<br>`unit/test_notificaciones.py::test_el_historial_rechaza_filtros_invalidos`<br>`unit/test_notificaciones.py::test_el_historial_admite_fechas_extremas` |
| 2.2.3 | cumple | `unit/test_notificaciones_plantillas.py::test_un_borrador_invalido_no_se_guarda`<br>`unit/test_notificaciones_plantillas.py::test_autoriza_quien_puede_hacerlo` |
| 2.3.1 | cumple | `unit/test_notificaciones_plantillas.py::test_alta_confirmacion_y_baja_dejan_constancia`<br>`unit/test_notificaciones_plantillas.py::test_descartada_en_aprobacion_ya_no_se_puede_aplicar` |
| 2.3.2 | cumple | `unit/test_notificaciones_plantillas.py::test_las_altas_tienen_un_maximo_diario_y_la_baja_nunca_se_frena`<br>`unit/test_notificaciones_plantillas.py::test_las_altas_se_cuentan_con_el_cliente_ya_bloqueado`<br>`unit/test_notificaciones_plantillas.py::test_los_adjuntos_tienen_limites` |
| 2.3.3 | cumple | `integration/test_notificaciones_sql.py::test_si_la_operacion_se_revierte_no_hay_aviso`<br>`integration/test_alertas_negocio_sql.py::test_si_el_aviso_falla_la_reasignacion_se_revierte` |
| 2.3.4 | cumple | `integration/test_notificaciones_sql.py::test_dos_procesos_no_toman_el_mismo_envio` |
| 2.3.5 | cumple | `unit/test_notificaciones_plantillas.py::test_quien_la_escribio_no_la_aprueba`<br>`integration/test_notificaciones_plantillas_sql.py::test_la_base_protege_lo_aprobado_y_lo_enviado` |
| 2.4.1 | cumple | `unit/test_notificaciones_plantillas.py::test_las_altas_tienen_un_maximo_diario_y_la_baja_nunca_se_frena`<br>`unit/test_notificaciones_plantillas.py::test_el_ritmo_se_cuenta_por_persona`<br>`unit/test_notificaciones_plantillas.py::test_subir_archivos_tiene_un_maximo_menor`<br>`unit/test_notificaciones_plantillas.py::test_toda_escritura_y_consulta_de_clientes_cuenta_por_persona`<br>`unit/test_notificaciones_plantillas.py::test_recorrer_las_preferencias_de_muchos_clientes_tiene_un_maximo`<br>`integration/test_notificaciones_plantillas_sql.py::test_las_altas_del_dia_se_cuentan_por_cliente_tipo_y_entidad`<br>El máximo por minuto se cuenta en cada instancia; compartirlo es #1809 |
| 2.4.2 | no aplica | El módulo no registra transacciones; el ritmo de las operaciones de negocio es #2191 |
| 4.3.1, 4.3.2 | no aplica | El módulo no usa GraphQL |
| 4.4.1 a 4.4.4 | no aplica | El módulo no usa WebSocket |
| 5.2.1 | cumple | `unit/test_notificaciones_plantillas.py::test_los_adjuntos_tienen_limites` |
| 5.2.2 | cumple | `unit/test_notificaciones_plantillas.py::test_un_adjunto_exige_la_extension_pdf`<br>`unit/test_documentos.py::test_tipo_por_contenido_y_tamano` |
| 5.2.3, 5.2.5 | no aplica | Solo se admite PDF; no se reciben archivos comprimidos |
| 5.2.4 | cumple | `unit/test_notificaciones_plantillas.py::test_cada_persona_tiene_una_cuota_de_archivos`<br>`unit/test_notificaciones_plantillas.py::test_dos_cargas_a_la_vez_no_pasan_de_la_cuota`<br>`integration/test_notificaciones_plantillas_sql.py::test_la_cuota_cuenta_lo_que_subio_cada_persona`<br>`integration/test_notificaciones_plantillas_sql.py::test_las_cargas_de_una_persona_pasan_de_una_en_una` |
| 5.2.6 | no aplica | No se reciben imágenes |
| 5.3.2 | cumple | `unit/test_notificaciones_plantillas.py::test_el_nombre_del_adjunto_no_lleva_ruta_y_conserva_la_extension`<br>`unit/test_documentos.py::test_nunca_sobrescribe_y_cada_guardado_es_otra_clave` |
| 5.4.1 | cumple | `unit/test_notificaciones_plantillas.py::test_el_nombre_del_adjunto_no_lleva_ruta_y_conserva_la_extension` |
| 5.4.2 | cumple | `unit/test_pdf.py::test_nombre_de_archivo_seguro`<br>`unit/test_documentos.py::test_enlace_de_descarga` |
| 5.4.3 | cumple | `unit/test_notificaciones_plantillas.py::test_un_adjunto_pasa_por_el_antivirus` |
| 6.3.5 | pendiente | `unit/test_eventos_proveedor.py`, `integration/test_eventos_avisos_sql.py`. Falta la prueba en QA con WorkOS (#2185) |
| 6.3.7 | pendiente | `unit/test_eventos_proveedor.py`, `integration/test_eventos_avisos_sql.py`. Falta la prueba en QA con WorkOS (#2185) |
| 8.2.1 | cumple | `unit/test_autorizacion.py::test_tabla_de_roles_cubre_todas_las_rutas_protegidas`<br>`unit/test_autorizacion.py::test_rol_fuera_de_la_tarea_recibe_403` |
| 8.2.2 | cumple | `unit/test_alertas_negocio.py::test_una_alerta_ajena_responde_igual_que_una_que_no_existe`<br>`unit/test_alertas_atencion.py::test_solo_su_responsable_la_atiende`<br>`unit/test_notificaciones.py::test_otra_agencia_no_ve_el_historial`<br>`unit/test_notificaciones_plantillas.py::test_otra_agencia_no_administra_plantillas`<br>`unit/test_notificaciones_plantillas.py::test_un_cliente_de_otra_entidad_no_existe` |
| 8.2.3 | cumple | `unit/test_notificaciones.py::test_el_detalle_muestra_intentos_y_deja_constancia`<br>`unit/test_notificaciones.py::test_ninguna_escritura_del_modulo_admite_campos_de_mas` |
| 8.3.1 | cumple | `unit/test_autorizacion.py::test_toda_ruta_de_la_api_exige_sesion`<br>`unit/test_autorizacion.py::test_rol_fuera_de_la_tarea_recibe_403` |
| 8.4.1 | cumple | `integration/test_notificaciones_sql.py::test_una_entidad_no_ve_ni_despacha_los_avisos_de_otra`<br>`integration/test_notificaciones_plantillas_sql.py::test_cada_entidad_tiene_su_propia_plantilla`<br>`integration/test_alertas_negocio_sql.py::test_otra_entidad_no_ve_ni_toca_la_alerta_ni_su_historial` |
| 14.1.1, 14.1.2 | cumple | [Inventario de activos sensibles](seguridad/01-activos-sensibles.md) |
| 14.2.6 | cumple | `unit/test_notificaciones.py::test_el_destino_solo_se_guarda_enmascarado`<br>`unit/test_notificaciones_plantillas.py::test_ningun_aviso_lleva_un_numero_de_tarjeta_completo` |
| 14.3.2 | cumple | `unit/test_notificaciones.py::test_ninguna_respuesta_del_modulo_queda_en_cache`<br>`unit/test_notificaciones_plantillas.py::test_subir_descargar_y_quitar_un_adjunto`<br>`unit/test_alertas.py::test_alerta_revisada_conserva_eventos_revisor_nota_y_no_se_elimina` |
| 15.1.3 | cumple | Límites del módulo, en este documento |
| 15.2.2 | cumple | `unit/test_notificaciones_plantillas.py::test_las_versiones_se_leen_por_partes_y_la_vigente_siempre_esta`<br>`integration/test_notificaciones_plantillas_sql.py::test_las_versiones_se_leen_por_partes`<br>`unit/test_clientes_archivos.py::test_limpieza_conserva_los_pdf_de_plantillas_en_uso`<br>`integration/test_notificaciones_plantillas_sql.py::test_la_limpieza_reconoce_los_pdf_de_plantillas_en_uso` |
| 15.3.1 | cumple | `unit/test_notificaciones.py::test_el_detalle_muestra_intentos_y_deja_constancia` |
| 15.3.2 | no aplica | El módulo no hace solicitudes HTTP salientes; los conectores son simulados |
| 15.3.3 | cumple | `unit/test_notificaciones.py::test_ninguna_escritura_del_modulo_admite_campos_de_mas`<br>`unit/test_notificaciones_plantillas.py::test_un_campo_de_mas_no_se_acepta` |
| 15.3.5 | cumple | `unit/test_alertas_atencion.py::test_la_version_es_un_entero`<br>`unit/test_alertas_atencion.py::test_el_responsable_es_un_entero`<br>`unit/test_alertas_negocio.py::test_el_cambio_queda_como_solicitud` |
| 15.3.7 | cumple | `unit/test_notificaciones.py::test_el_historial_rechaza_parametros_repetidos_o_desconocidos`<br>`unit/test_alertas_negocio.py::test_un_parametro_repetido_o_desconocido_se_rechaza`<br>`unit/test_notificaciones_plantillas.py::test_las_listas_de_plantillas_no_admiten_parametros` |
| 15.4.2 | cumple | `integration/test_alertas_negocio_sql.py::test_dos_personas_atienden_a_la_vez_y_gana_una`<br>`unit/test_notificaciones_plantillas.py::test_la_version_se_compara_con_el_cliente_ya_bloqueado` |
| 16.2.5 | cumple | `unit/test_notificaciones.py::test_los_logs_del_despacho_no_llevan_destino_ni_contenido`<br>`unit/test_alertas_atencion.py::test_queda_auditada_sin_el_comentario`<br>`unit/test_alertas.py::test_alerta_revisada_conserva_eventos_revisor_nota_y_no_se_elimina` |
| 16.3.2 | cumple | `unit/test_autorizacion.py::test_toda_ruta_de_la_api_exige_sesion`<br>`unit/test_autorizacion.py::test_403_auditado_con_el_usuario_vinculado`<br>`unit/test_alertas_atencion.py::test_un_rechazo_queda_auditado` |
| 16.4.1 | cumple | `unit/test_logs.py::test_salto_de_linea_no_crea_entradas_falsas` |
| 16.5.1 | cumple | `unit/test_errors.py::test_error_500_es_generico_y_el_log_no_tiene_detalles`<br>`unit/test_errors.py::test_throw_de_bd_se_traduce_sin_exponer_sql` |
| 16.5.2 | cumple | `unit/test_notificaciones.py::test_un_conector_que_lanza_es_un_intento_fallido_sin_transaccion_abierta`<br>`unit/test_notificaciones_plantillas.py::test_un_adjunto_pasa_por_el_antivirus` |
| 16.5.3 | cumple | `unit/test_notificaciones_plantillas.py::test_sin_su_evento_no_se_guardan_las_preferencias`<br>`unit/test_notificaciones_plantillas.py::test_sin_su_evento_no_se_edita_la_plantilla`<br>`unit/test_alertas.py::test_sin_su_evento_la_revision_no_se_guarda` |
| 16.5.4 | cumple | `unit/test_errors.py::test_error_500_es_generico_y_el_log_no_tiene_detalles` |
| V17 | no aplica | El módulo no usa WebRTC |
