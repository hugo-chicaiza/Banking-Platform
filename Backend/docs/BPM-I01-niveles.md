# BPM-I01.1 y BPM-I01.2 · Quién aprueba un crédito

El servidor calcula, al decidir, el nivel, las firmas y el órgano que exige la operación
(`app/modules/creditos/niveles.py`). Cada criterio solo puede subir la exigencia: gana lo más alto.
Contrato para el frontend: [BPM-I01-niveles.openapi.json](BPM-I01-niveles.openapi.json).

## Configuración

`PUT /api/v1/creditos/configuracion/{clase}?alcance=` con la aprobación de otra persona, vigencia e historial de
siempre. `alcance` es el tipo de crédito; 0 es el general y rige para los tipos sin versión propia.

| Clase | Filas | Alcance |
|---|---|---|
| `niveles` | `montoDesde`, `montoHasta`, `nivelJerarquiaMinimo`, `aprobacionesRequeridas`, `ponderacionRequerida` opcional. Desde 0 y sin huecos | Tipo o general |
| `escalamientos` | `criterio`, `nivelJerarquiaMinimo`, `aprobacionesRequeridas`, `ponderacionRequerida` y `montoDesde` opcionales; `idAgencia` solo en `OFICINA` | Tipo o general |
| `aprobadores` | `idUsuario`, `nivelJerarquia`, `ponderacion` (1 por defecto), `organo`, `montoMaximo` y `sustento` | Solo general |

- Una versión del tipo **sustituye** a la general; no se suman.
- Con `aprobadores` vigente, quien no figura no aprueba. Sin ella rige el nivel del rol `APROBADOR_CREDITO` y nadie
  integra un órgano.
- **Ponderación:** una operación se aprueba con las dos condiciones a la vez: `aprobacionesRequeridas` personas
  distintas y una suma de ponderaciones de al menos `ponderacionRequerida`. Una ponderación alta nunca reemplaza a otra
  persona. Sin `ponderacionRequerida` bastan las firmas. No puede ser menor que `aprobacionesRequeridas`.
  Ejemplo: con 2 firmas y ponderación 3, una sola persona de ponderación 3 no aprueba; dos que suman 3, sí.
  *Interpretación del equipo: la HU pide ponderar, pero no define la fórmula. Queda sujeta a la validación funcional de
  la persona responsable de la HU.*
- `organo` es `ConsejoAdministracion` o `Gerencia`. La Gerencia exige tope y sustento. Se declara en esta lista; aún no
  se contrasta con el registro de órganos de gobierno (GOB-I01).

## Reglas

| Situación | Exigencia | Motivo |
|---|---|---|
| Monto dentro de una banda | Nivel y firmas de la banda | `MONTO` |
| Monto sobre la última banda acotada | Consejo, con `CRE_APROBACIONES_SOBRE_MAXIMO` firmas | `SOBRE_LIMITE_ADMINISTRACION` |
| Riesgo, PEP, sin garante u oficina | La fila de `escalamientos`, si existe | El del criterio |
| Sin evaluación de riesgo vigente | La de `RIESGO_ALTO`, si existe | `RIESGO_SIN_EVALUAR` |
| Sujeto a cupo o vinculado | Consejo, siempre | `SUJETO_CUPO`, `VINCULADO` |
| Refinanciamiento o reestructuración | Consejo o Gerencia; solo Consejo si aprobó el original | `REFINANCIAMIENTO`, `REESTRUCTURACION`, `ORIGINAL_CONSEJO` |
| Novación | Al menos el nivel que aprobó el original; Consejo si fue el Consejo | `NOVACION`, `ORIGINAL_CONSEJO` |
| Contingente | Las mismas reglas que un otorgamiento | |

- Está sujeto a cupo quien tiene un vínculo `SujetoCupo` en su ficha, en cualquier sentido y vigente desde que pidió el
  crédito, y también quien figura en `aprobadores` o es su cónyuge. Terminar un vínculo `SujetoCupo` o `Vinculado`
  requiere `ADMIN`.
- Cada firma es de una persona distinta. Ni quien creó la solicitud, ni el deudor, ni un garante pueden firmar.
- Si la exigencia sube después de una firma, esa firma queda registrada, pero solo cuenta si aún alcanza.
- En un encargo cuentan el nivel, el tope y la ponderación del delegante. El puesto en un órgano no se delega.
- El voto guarda `Organo`, `Ponderacion` y `Motivos` (la exigencia aplicada); la auditoría los lleva, con el Trace ID de siempre.

`GET /creditos/niveles-aprobacion` simula la exigencia sin leer ninguna solicitud.

**Alcance actual:** novación y contingentes tienen la regla y el simulador; el sistema todavía no tiene un flujo que las
registre. Quien lo cree debe llamar a `niveles.exigir` con su `operacion`.

## Migraciones (CooperativaDB, antes que el código)

| Orden | Migración | Clasificación |
|---|---|---|
| 1 | `202612311000_bpm_i01_niveles_configuracion` | una-vez: amplía las clases y añade dos tipos de vínculo comunes |
| 2 | `202612311010_bpm_i01_voto_motivos` | una-vez: columnas `Organo`, `Ponderacion` y `Motivos` en los votos, admiten NULL |

Repetibles; no crean tablas ni modifican filas de ninguna entidad. `IdEntidad`, RLS y permisos quedan como están. Cada
`.down.sql` se niega si alguna entidad ya usa lo que quitaría. Antes de aplicarlas, ejecutar
[verificar_catalogo.sql](../scripts/sql/bpm_i01/verificar_catalogo.sql) (solo lectura) y repetirlo después.

Puesta en marcha, sin detener las operaciones en curso: [BPM-I01-despliegue.md](BPM-I01-despliegue.md).

Pruebas con SQL Server: `tests/integration/bpm_i01_sql_lab.py`.
