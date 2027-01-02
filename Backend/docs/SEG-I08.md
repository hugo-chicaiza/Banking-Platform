# SEG-I08 · Acceso de clientes en laboratorio

Avance de [#1086](https://github.com/hugo-chicaiza/Banking-Platform/issues/1086). Revisar en conjunto con la rama `feat/frontend-seg-i08-socio` del frontend. La aplicación es independiente del acceso del personal. No se monta en el servicio principal ni activa recursos en Azure.

## Recorrido reproducible

1. Desde `Backend`, con el entorno del proyecto activo, ejecutar `python -m scripts.seg_i08_local` en una terminal privada interactiva. Cada arranque genera una base SQLite en memoria, llaves nuevas y una invitación para `socioqa`. Se pierde el estado al salir. Usar solo valores ficticios. No redirigir la consola a un registro.
2. En el frontend de la rama indicada ejecutar `npm ci` y `npm run dev -- --host 127.0.0.1 --port 5173 --strictPort`. Entrar en [Acceso de clientes](http://127.0.0.1:5173/acceso-cliente.html). El proxy local conecta con el puerto 8472. No requiere SSMS ni variables de Azure.
3. Elegir **Activar mi acceso**, escribir el alias y la invitación. Copiar el código del generador desde la terminal y definir una clave de prueba. La invitación se consume en el alta y vence en 24 horas.
4. Ingresar con alias y clave. Confirmar con el código del generador y, en un navegador nuevo, la aprobación de equipo. En un navegador registrado basta el generador además de la clave. El plazo del reto es de cinco minutos. Si se interrumpe, esperar diez segundos antes de volver a pedirlo.
5. Abrir otra ventana privada e ingresar de nuevo. La sesión anterior debe quedar inválida en el servidor. Revocar un equipo desde el panel requiere clave y generador. La misma credencial revocada no debe volver a autenticar.
6. Probar **Cambiar celular** con un valor ficticio en formato internacional. Confirmar generador y código del nuevo contacto. Revisar en la terminal los avisos a los dos destinos anteriores y comprobar que al volver a entrar se bloquean ambos cambios de contacto durante 24 horas.
7. Equivocarse tres veces en la clave y comprobar el aviso y el bloqueo. **Olvidé mi clave** exige generador, código independiente de recuperación por correo simulado y clave nueva. Si el bloqueo fue por tres errores de código hay una espera de diez minutos antes de la recuperación. Para probar desde cero, reiniciar el laboratorio y volver al alta.

## Superficie de la API

Todas las rutas están bajo `/api/v1/acceso-cliente`. La entidad se inyecta en el servidor. La transacción abre la conexión dentro de `en_entidad`. El motor de SQL Server necesita `instalar_contexto`. No se acepta elegir la cooperativa desde el navegador.

| Ruta | Controles y efecto |
|---|---|
| POST /iniciar | Acciones alta, ingreso, recuperar, clave, celular, correo y revocar. Origen exacto, límite por IP, código por solicitud y referencia opaca incluso al denegar credenciales. Las operaciones privadas requieren sesión y clave actual. |
| POST /confirmar | Verificación de navegador, referencia, vigencia, contador y códigos. El reto se consume de forma atómica. Cambiar factores invalida la sesión. El ingreso rota el token y avisa si desplaza otra sesión. |
| GET /estado | Requiere ambas cookies y sesión activa. Devuelve alias, equipos y vencimiento de la restricción. La actividad vence a los 120 segundos o 300 con política de empresa. |
| POST /salir | Invalida el token en servidor y retira la cookie. |

Las cookies son HttpOnly y SameSite Strict. La única excepción HTTP admitida es el laboratorio en la dirección de loopback indicada. Los secretos y códigos no se devuelven en el JSON. Las entregas de prueba aparecen en una sola terminal para que una persona pueda recorrer el flujo. Eso no acredita independencia de canales.

## Datos y evidencias

- **#1087**. Migración `migrations/cooperativa/202701021130_seg_i08_acceso_socio.{up,down}.sql`. Requiere la política de Clientes y la confirmación explícita del nombre de la base por sesión. No ejecutar en bases compartidas durante esta revisión. El descenso se niega si detecta datos. Las columnas de tiempo almacenan segundos Unix UTC.
- **#1088**. [Argon2id mediante cryptography](https://cryptography.io/en/latest/hazmat/primitives/key-derivation-functions/) con sal independiente de 16 bytes y parámetros en PHC. Se usa la [configuración de referencia de OWASP](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html). La comparación incluye la clave completa y las cinco anteriores. Mínimo de 12 caracteres, máximo de 128. Se documentan como excepciones propuestas a ASVS 6.2.5 y 6.2.10 la composición con letras y números y la renovación anual que pide el ticket. El compromiso también obliga a renovar.
- **#1089**. El navegador presenta un identificador aleatorio. El alta requiere una aprobación simulada adicional. Los contactos del canal están cifrados y la restricción de 24 horas cubre nuevos cambios de correo y celular. No se ha supuesto qué operaciones financieras se deben restringir.
- **#1090**. Pantalla separada en el repositorio frontend. Recorrido manual descrito arriba.

Ejecutar `python -m pytest -q tests/unit/test_seg_i08.py` y, en Windows con SQL Server LocalDB y ODBC 18, `python -m tests.integration.seg_i08_sql_lab`. La segunda prueba crea una instancia temporal exclusiva, usa un esquema mínimo de Clientes y verifica aplicación, repetición, reversión sin datos, nueva aplicación, unicidad, alta y aislamiento por filas. No usa la cadena de conexión del proyecto.

## Pendiente antes de habilitar un entorno compartido

- Resolver entidad activa, verificación previa de identidad, custodia y rotación de llaves, canales de entrega independientes, notificaciones fiables con reintentos y auditoría institucional. Probar la migración sobre una copia representativa.
- Integrar la ficha de Clientes y ventanilla con el mismo control multifactor. Acordar el alcance transaccional de la restricción. Validar la separación de claves entre canales.
- El simulador no acredita posesión física, resistencia al phishing ni vinculación segura de dispositivo. Para QA se exige clave, generador, aprobación adicional en equipo nuevo, avisos y revocación. Se necesita hardware o una excepción formal con controles aceptados, evaluación del entorno y señales de reinstalación, SIM o alteración cuando existan.
- El filtro de claves de la demo es una muestra. Falta la lista institucional de al menos 3.000 claves comunes y filtradas, comprobar tiempos de respuesta bajo carga, límites distribuidos y procedimientos de reposición. El código de recuperación tiene plazo de 24 horas y su uso está limitado además por el reto de cinco minutos. Falta desacoplar su reemisión del generador.
- Confirmar atención real de fraude 24/7, despliegue HTTPS y pruebas con canales reales. Ninguna casilla normativa pendiente se considera certificada.
