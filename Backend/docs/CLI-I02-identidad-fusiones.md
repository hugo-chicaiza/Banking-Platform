# CLI-I02 · Una persona, una ficha

Base para registrar a cada persona una sola vez en cada cooperativa y unir las fichas repetidas
(#930). Este documento cubre la parte de datos (#931); la detección (#932), la unión (#933) y las
pantallas (#935) la usan.

## Identificación única

La unicidad vive en `Clientes.ClienteDocumento`, no en `Clientes.Cliente`: una persona puede tener
varios documentos y cada cliente tiene uno principal.

| Índice | Único por |
|---|---|
| `UX_ClienteDocumento_Numero` | entidad, tipo y número (cédula y RUC) |
| `UX_ClienteDocumento_Pasaporte` | entidad, tipo, país que lo emite y número |
| `UX_ClienteDocumento_Principal` | entidad y cliente (un solo documento principal) |

La misma identificación cabe en dos cooperativas y se rechaza repetida dentro de una. El
identificador de la persona es `IdCliente`, que no sale de ningún dato personal.

## Garantes con ficha

`Credito.Garante.IdCliente` apunta a una ficha de la misma entidad (`FK_Garante_Cliente`; si una base
no la tiene, la migración agrega `FK_Garante_FichaCliente`). `CK_Garante_Origen` admite dos casos:

- `EsExterno = 1` sin `IdCliente`: no es cliente.
- `EsExterno = 0` con `IdCliente`: es cliente.

El garante externo que se hace cliente pasa del primero al segundo en su mismo registro. Conserva sus
créditos y la fecha del consentimiento que dio como garante (`FechaConsentimiento`), que quien se
registró desde su ficha no tiene. Desde entonces se le aplican las reglas de un garante cliente: su
nacimiento y su consentimiento se leen de la ficha, y para respaldar otro crédito debe estar activo.

`202612301301` enlaza a los que ya coinciden por cédula o RUC; la cédula y su RUC (cédula + 001)
cuentan como la misma persona. Deja sin enlazar, para que lo
resuelva una persona: pasaportes (el garante no guarda el país), fechas de nacimiento distintas,
clientes eliminados y empresas.

De ahí en adelante lo hace la aplicación (`clientes/ficha_unica.py`):

- Cuando una persona recibe un documento (alta, documento nuevo, corrección aprobada o
  reincorporación), se enlaza con el garante externo que ya tenga ese documento. Queda una fila en
  el historial del cliente con el número de garante, sin datos personales.
- El pasaporte solo se enlaza si las dos fechas de nacimiento constan y son iguales.
- Un cliente no se registra aparte como garante externo (`GARANTE_CLIENTE_EXISTENTE`) y una
  persona no se registra dos veces como garante (`GARANTE_DUPLICADO`), tampoco con la cédula una
  vez y el RUC otra. El alta y el registro del garante se turnan por documento, así que hacerlos a
  la vez no deja dos registros.

## Aviso de fichas parecidas

`POST /clientes/validaciones/parecidos` devuelve hasta diez personas de la misma cooperativa con un
nombre y un apellido que suenan igual y, además, la misma fecha de nacimiento, celular o correo.
Dice qué coincide y muestra la identificación enmascarada. El celular o el correo solos no avisan,
porque una familia los comparte.

Solo avisa. Lo que impide registrar es el documento repetido.

## Fichas unidas

`Clientes.PersonaFusion` guarda una fila por cada ficha repetida que se unió a otra: la principal,
la repetida, la solicitud, quién la pidió, quién la aprobó, el motivo y qué se movió.

- Quien pide y quien aprueba son personas distintas, y quien registró una de las dos fichas no
  puede aprobar.
- Una ficha se une una sola vez. La principal puede recibir varias y unirse después a otra, así
  que para llegar a la ficha vigente se sigue la cadena.
- Las filas no se modifican ni se borran. `Resumen` lleva tablas e identificadores, sin datos
  personales.
- No se deshace: la ficha repetida queda `Eliminado` y no se reincorpora (`FICHA_UNIDA`).

### Cómo se pide

| Ruta | Para qué |
|---|---|
| `GET /clientes/{idCliente}/fusion/{idPrincipal}` | Compara las dos fichas: datos, cantidad de productos, estado que quedaría, si hay que volver a evaluar el riesgo e impedimentos |
| `POST /clientes/{idCliente}/fusion` | Pide la unión con `idClientePrincipal` y `motivo`. Responde 202 y queda en la cola de aprobaciones (`CLI-FUSION`) |

`idCliente` es siempre la ficha repetida, la que se cierra. Al aprobar se vuelven a revisar las
reglas con las dos fichas bloqueadas. Si alguna cambió desde el pedido, responde
`SOLICITUD_DESACTUALIZADA` y hay que pedirla otra vez.

### Qué la impide

- Una es persona y la otra empresa.
- La repetida está eliminada, la principal está eliminada o cerrada, o la principal está menos
  activa que la repetida.
- Una garantiza un crédito de la otra, en cualquier estado del crédito.
- Hay una solicitud de crédito en trámite, una operación inusual por revisar u otra aprobación en
  curso sobre cualquiera de las dos.
- Tienen una relación vigente entre sí, tutores o representantes legales distintos, o representan
  a la misma empresa.
- Las dos ocupan la misma plaza en un consejo, o son vocales de dos consejos. Un vocal que además
  es representante sí se une.
- Una viene de una absorción sin confirmar.

### Qué se mueve y qué se queda

Todo pasa en una sola transacción. Si algo falla, no cambia nada.

| Pasa a la principal | Se queda en la ficha cerrada |
|---|---|
| Cuentas, tarjetas y sus envíos | Historial del cliente |
| Solicitudes, desembolsos, créditos y declaraciones financieras | Reportes de buró, atados al consentimiento de esa ficha |
| Registros de garante y de autorizado en cuentas | Evaluaciones de riesgo y sus turnos |
| Documentos, archivos, direcciones y correos | Avisos enviados y orden de canales |
| Relaciones, representación de empresas y contacto del tutor | Trámite con el que se abrió |
| Cargos en consejos y representaciones | Consentimientos y consultas externas hechas con ellos |
| Números que tenía en una entidad absorbida | Certificados de aportación ya emitidos, cuya huella incluye al cliente; se consultan por la cuenta |
| Atenciones, tareas, límites propios y operaciones registradas a su nombre | |

Cuando las dos tienen lo mismo:

- Manda el documento, la dirección, la declaración financiera y el correo principal de la ficha
  principal. Los de la repetida se conservan sin esa marca.
- Un autorizado o una relación que quedaría repetida termina ese día.
- De dos límites para la misma operación queda el menor.
- La preferencia de aviso de la principal manda en cada canal; pasa la del canal que no tenía.
- Una baja o una oposición a los envíos vale para la persona si fue lo último que pidió. Una
  autorización para recibirlos no se copia.
- Un bloqueo o una suspensión de la repetida pasa a la principal. Si su riesgo era mayor, se pide
  evaluar de nuevo a la principal.

Un crédito que ya tenía a las dos fichas como garantes conserva ambos registros, que ahora son de
la misma persona. En los créditos nuevos esa persona cuenta una sola vez.

`202701011900` cambia seis enlaces entre tablas: tarjetas, desembolsos, solicitudes y números
anteriores a una absorción acompañan a su cuenta o a su declaración cuando cambian de ficha.

### Después de unir

- Buscar por un documento de la ficha cerrada lleva a la vigente.
- `GET /clientes/{idCliente}` agrega `idClientePrincipal` (la ficha vigente, en una cerrada por
  unión) y `fichasUnidas` (las que recibió).
- Dar de baja a la principal anonimiza también las fichas que se le unieron.

Una tabla nueva ligada al cliente debe moverse en `clientes/fusion_movimiento.py` o anotarse en
`tests/unit/test_cli_i02_fusion_tablas.py` con la razón por la que se queda. Si no, esa prueba falla.

## Aplicar y revertir

1. `202612301300_cli_i02_identidad_fusiones` se aplica una vez.
2. `202612301301_cli_i02_garantes_ficha` se aplica en cada entidad.
3. `202701011900_cli_i02_union_enlaces` se aplica una vez.
4. `202701011901_cli_i02_fusion_aprobacion` se aplica una vez, en SeguridadDB.
5. `scripts/sql/multientidad/verificar_cli_i02.sql` revisa el resultado, solo lectura.

Se detienen sin cambiar nada si hay documentos repetidos en una entidad (58442), un garante que
apunta a una ficha inexistente o un enlace distinto del esperado (58454). `202612301300` se revierte
solo mientras no haya fichas unidas (58444) y `202701011900`, mientras ninguna unión haya movido
créditos (58458). `202612301301` no deshace los enlaces, porque siguen siendo correctos sin el resto del cambio. `202701011901`
retira la operación; si ya se usó, la deja inactiva.

Las fichas cerradas por una unión aparecen en `ClientesSinDocumento` del verificador: su documento
pasó a la principal y no hay que corregir nada.

## Pendiente

El proveedor se enlazará cuando exista su registro (#1455).
