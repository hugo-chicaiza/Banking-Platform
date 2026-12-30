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

- Quien pide y quien aprueba son personas distintas.
- Una ficha se une una sola vez. La principal puede recibir varias y unirse después a otra, así
  que para llegar a la ficha vigente se sigue la cadena.
- Las filas no se modifican ni se borran. `Resumen` lleva tablas e identificadores, sin datos
  personales.

## Aplicar y revertir

1. `202612301300_cli_i02_identidad_fusiones` se aplica una vez.
2. `202612301301_cli_i02_garantes_ficha` se aplica en cada entidad.
3. `scripts/sql/multientidad/verificar_cli_i02.sql` revisa el resultado, solo lectura.

Se detienen sin cambiar nada si hay documentos repetidos en una entidad (58442) o un garante que
apunta a una ficha inexistente. La primera se revierte solo mientras no haya fichas unidas (58444).
La segunda no deshace los enlaces, porque siguen siendo correctos sin el resto del cambio.

## Pendiente

El proveedor se enlazará cuando exista su registro (#1455).
