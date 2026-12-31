# SEG · Estado técnico y preparación de QA

La rama `feat/seg-cierre-02-03-05-06` se integra contra `develop` en los repositorios de backend y frontend. La guía de QA se distribuye por separado. La aceptación manual en navegador y las verificaciones de infraestructura siguen pendientes.

## Instalación en un entorno aislado

1. Confirmar los esquemas anteriores de I02, I03 e I05, las vistas de Bitácora con aislamiento de filas y el catálogo de reportes. Ejecutar con el procedimiento de migración del equipo y su confirmación de base por sesión. Mantener apagado el ejecutor automático mientras se adapta a multientidad.
2. Aplicar `migrations/seguridad/202612301600_seg_control.up.sql` en SeguridadDB. Añade las revisiones y la cola SIEM con filtro y bloqueo por entidad. La reversión protege las filas existentes. Los códigos de evento se conservan para el historial.
3. Aplicar `migrations/cooperativa/202612301610_seg_reportes.up.sql` en CooperativaDB. Registra SEG-01 a SEG-07 para ADMIN y AUDITOR. Para revertir, detener los emisores, revisar las referencias del historial y usar las migraciones down en orden inverso.
4. En QA comprobar `EDITOR_FUNCIONES_ACTIVO` y `SEGREGACION_FUNCIONES_ACTIVA` tras revisar y migrar los ajustes heredados de PestanaRol. Se mantienen los valores de despliegue existentes. La edición de funciones verifica los permisos al guardar. Las políticas horarias y de campos aplican a operaciones mapeadas en el catálogo de funciones con editor activo. El recurso corresponde a la función y el campo a la clave JSON, incluida la anidada. Verificar los contratos que no admiten nulos. Una franja usa hora continental, inicio incluido y fin excluido.
5. No habilitar servicios de pago como parte de esta preparación. Los comandos siguientes se ejecutan desde Backend. La integración de eventos WorkOS existente requiere la configuración del proveedor antes de alimentar el reporte de fallos. No registrar secretos.

## Ejecución diferida

- `python -m scripts.seg_certificar DIRECTORIO` recorre las entidades activas. Preparar un archivo privado por entidad con nombre igual al ID y extensión JSON. Por ejemplo `{"jefes":{"20":10},"terceros":[20],"tecnicas":[{"tipo":"Sistema","referencia":"qa-reportes","acceso":"leer","responsable":10}]}`. Sin excepciones usar `{}`. Usar identificadores internos de responsables vigentes. Se propone ejecutar diariamente y después de cambios de rol. Revisa el trimestre actual, altas de roles e inventario técnico. El plazo propuesto es de 14 días. Una jefatura ambigua requiere un responsable explícito. El trabajo comunica el número de vencidas y la interfaz alerta al revisor. La baja de cuentas de aplicación o sistema fuera de WorkOS requiere adaptador y comprobante del proveedor. Se mantiene pendiente si no se puede verificar.
- `python -m scripts.seg_siem --archivo RUTA_SQLITE --apagado` simula indisponibilidad. Quitar `--apagado` para drenar y añadir `--continuo` para repetir cada tres segundos. Usar un archivo privado fuera del repositorio. Las operaciones no esperan al receptor. La cola persiste intentos y fecha de entrega. El último ID enviado se obtiene con MAX(Evento) de entregas con EnviadoUTC en cada entidad. El receptor deduplica por entidad y evento y recibe únicamente esos IDs y resultado. El atraso deja una advertencia local. Falta la infraestructura independiente de producción, la identidad del emisor, el transporte autenticado y las alertas externas.

## Evidencia por ticket

| Historia | Ticket | Evidencia y límites |
| --- | --- | --- |
| I02 | #1058 | scripts/qa_seg_i02_local.py verifica subida, reversión y conservación de parámetros. Comprobar histórico con cambios aprobados en QA. |
| I02 | #1059 | tests/unit/test_seg_i02_limites_retiro.py ejercita núcleo de Caja y ATM. |
| I02 | #1060 | Laboratorio concurrente en una cuenta y en dos del mismo titular, dos entidades. test_seg_cierre verifica rechazo de firma propia en el servicio de aprobación. Falta una única prueba concurrente vía ambos endpoints HTTP con SQL real. |
| I03 | #1062 | Esquema anterior y nuevas migraciones en laboratorio SQL. |
| I03 | #1063 | test_funciones_rol, test_usuarios y test_seg_cierre cubren incompatibilidades, horario y protección JSON. Revisar rutas no mapeadas antes de extender al resto del sistema. |
| I03 | #1064 | Revisión transaccional de matriz. La jefatura firma antes de seguridad si hay beneficiarios de una concesión. Seguridad se representa provisionalmente con otro ADMIN. Los avisos aparecen en Aprobaciones. WorkOS directo bloqueado para roles críticos. Sin desclasificación automática ni envío externo. |
| I03 | #1065 | SEG-01 compara el catálogo inicial con permisos efectivos. ADMIN se señala por su privilegio. Falta definir el cupo institucional de administradores. |
| I03 | #1066 | Editor y bandeja en frontend. Confirmar manualmente según Word. |
| I05 | #1073 | tests/integration/seg_i05_sql_lab.py usa SQL real y proveedor simulado. Confirma retiro, 3/3, aislamiento, reejecución y certificación técnica. |
| I05 | #1074 | Pantalla por responsable, plazo, confirmación expresa y decisión. Probar sesión real de WorkOS. |
| I06 | #1076 | test_trazas identifica actor y subrecurso. La persistencia depende de SEG-I01. |
| I06 | #1077 | Resolución por cédula o número y objetivos vinculados. La vista existente reúne activos y archivo. La cobertura depende de que las operaciones tengan objetivos registrados. |
| I06 | #1078 | SEG-02 permisos, SEG-03 logins fuera de 08–18, SEG-04 fallos de contraseña de proveedor. El horario es provisional. SEG-05 bloqueos, SEG-06 ingresos, SEG-07 actividad ADMIN. Usar el historial de ejecuciones para la trazabilidad. La constancia institucional de la revisión periódica sigue pendiente. |
| I06 | #1079 | Diez eventos locales, caída, recuperación ordenada y deduplicación. Simulación local, sin activación externa. |
| I06 | #1080 | Bitácora y catálogo de reportes con exportación del motor existente. QA en Word. |

## SEG-I08 · #1086

- #1087 primero. Identidad del socio aislada por entidad, índice único compuesto, historial seguro, dispositivos y restricciones. Probar reversión y dos entidades. Separar desde el diseño la identidad del personal.
- #1088 después. API propia de registro, ingreso, recuperación y cambio, limitación de intentos y factor de un solo uso simulado. Acordar el factor resistente al phishing y documentar excepciones. Confirmar cómo se acredita identidad en el alta y en recuperación.
- #1089 reutiliza el contexto de sesión y la trazabilidad de I06. Validación reforzada en equipo nuevo, revocación, aviso al contacto anterior y restricción de 24 horas. Acordar qué operaciones quedan bloqueadas junto a I09.
- #1090 aporta el recorrido de socio separado del personal. Definir pruebas de recuperación sin intervención, código caducado o repetido, equipo nuevo y aviso al contacto anterior. No se ha implementado esta historia en esta rama.

## Reproducción

En Backend con dependencias instaladas y LocalDB BankSegQa privada, el laboratorio crea bases sintéticas con nombres aleatorios. No configurar conexiones de producción para los ensayos. Los dobles de proveedor no validan credenciales reales.

```sh
python -m scripts.qa_seg_i02_local
python -m pytest tests/integration/seg_i05_sql_lab.py tests/unit/test_seg_cierre.py tests/unit/test_seg_i02_limites_retiro.py tests/unit/test_funciones_rol.py tests/unit/test_usuarios.py tests/unit/test_trazas.py tests/unit/test_certificacion_jefaturas.py tests/unit/test_retiro_certificacion.py tests/unit/test_auditoria_consulta.py tests/unit/test_reportes.py tests/unit/test_inventario_rutas.py tests/unit/test_fuga_api_entre_entidades.py::test_ninguna_ruta_sale_de_la_entidad_de_la_sesion
```

La prueba SQL de firmas sustituye el cálculo de beneficiarios para aislar la decisión. Las pruebas de certificación ejercitan la resolución de jefaturas por separado. La prueba SQL de búsqueda construye una proyección sintética de la vista de auditoría. Probar además la vista real de SEG-I01, los permisos SQL del despliegue y el archivo histórico.
