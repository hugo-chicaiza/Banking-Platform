# INT-I02 · Conectores con sistemas externos

Código: `app/integrations/conectores/`. Hoy existen identidad y SRI, ambos simulados. No hay ningún proveedor real
conectado.

`sri_contribuyente.contribuyente_simulado()` consulta el estado de inscripción por RUC para CLI-I06.
Su respuesta de prueba contiene el RUC para correlación y el estado. El flujo de Clientes debe comprobar
el consentimiento vigente antes de llamarlo. Usa una operación distinta de la autorización de comprobantes.

## Uso

```python
from app.integrations.conectores.contrato import ErrorConector, Rechazada
from app.integrations.conectores.identidad import ConsultaIdentidad
from app.integrations.conectores.simulador import identidad_simulada

respuesta = identidad_simulada().ejecutar(ConsultaIdentidad(cedula=cedula))
```

El módulo que consulta recibe un `Conector` y depende solo de `contrato.py`:

| Resultado | Significa | Qué hace quien lo usa |
|---|---|---|
| `Aceptada` | El tercero respondió y los datos son válidos | Usar `datos`. Si `simulado` es verdadero, no guardarlos como oficiales |
| `Rechazada` | El tercero respondió que no | Guardar `codigo` y `motivo`. No reintentar sin corregir |
| `TiempoAgotado` | No se sabe si el tercero lo procesó | Dejar pendiente. Nunca darlo por aceptado ni por rechazado |
| `RespuestaMalFormada` | La respuesta no es confiable | Dejar pendiente y revisar |
| `ConectorNoDisponible` | No atiende o no hay proveedor | Dejar pendiente |
| `DestinoNoPermitido` | El destino no está autorizado | Corregir la configuración |

Los fallos heredan de `ErrorConector` y traen un `codigo` estable.

## Rastreo

Cada llamada deja una línea `evento=INT_CONECTOR_LLAMADA` con el conector, la entidad, el resultado y la duración, también
cuando falla. Lleva el `traceId` de la petición, el mismo de `X-Request-Id` y de los errores; en una tarea sin petición, la
llamada abre uno. Un destino fuera de la lista deja `evento=INT_DESTINO_RECHAZADO`. Ninguna incluye datos de la solicitud
ni de la respuesta.

## Agregar un conector

1. Definir la solicitud, la respuesta y su `Operacion`, como en `identidad.py`.
2. Agregar su simulador en `simulador.py`.
3. Agregarlo a `EJEMPLOS` en `tests/unit/test_conectores.py`: la prueba de contrato corre sola sus 4 casos.

## Límites de la comunicación

| Límite | Valor |
|---|---|
| Destino | HTTPS, con dominio, puerto y ruta exactos de la lista; sin parámetros en la URL |
| Red | Solo IPv4 pública; se conecta a la dirección revisada y valida el certificado contra el dominio |
| Redirecciones, proxy del ambiente y cookies | Desactivados |
| Conexión / espera de un cupo | 3 s / 1 s |
| Plazo | 10 s; se comprueba al recibir cada parte de la respuesta |
| Conexiones simultáneas | 10 por conector |
| Tamaño de la respuesta | 1 MiB, sin comprimir |
| Reintentos | Ninguno; los decide la cola de INT-I01 |

Los valores se ajustan con la ficha técnica de cada proveedor. Un tercero que atienda por red privada necesitará una
autorización explícita, que todavía no existe.

## Pendiente

- BCE/SPI, buró, mensajería y SEPS sobre esta misma interfaz.
- Elegir el caso por cooperativa y en pantalla (INT-I02.2). Hoy los simuladores responden siempre con éxito, salvo que
  se les indique otro caso en el código.
- Lista de destinos por ambiente y cooperativa, cuando exista el primer proveedor real.
- Verificación del arranque en producción (INT-I02.3). Mientras tanto, con `APP_ENV=production` los simuladores
  responden `ConectorNoDisponible`.
- El formato de los mensajes es del simulador. El del Registro Civil y el del SRI se definen con sus fichas técnicas.
