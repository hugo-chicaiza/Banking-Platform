"""E2-04 (#373) · Tipos de asiento y conceptos contables.

Los tipos los entrega el software (no se crean ni se borran): el contador los activa o
desactiva, cambia su nombre y descripción y, en los manuales, guarda si requieren
aprobación. Los conceptos son un catálogo libre: se crean y se editan, y no se borran
(se desactivan).

Reglas:
- 404 TIPO_ASIENTO_NO_ENCONTRADO / CONCEPTO_NO_ENCONTRADO.
- 422 APROBACION_SOLO_MANUAL: requiereAprobacion=true en un tipo automático.
  false se acepta siempre.
- 409 TIPO_ASIENTO_PROTEGIDO: desactivar un tipo que el sistema usa por código
  (ASIENTO_MANUAL para E4-04, MANUAL_APERTURA para E4-08, MANUAL_RECLASIFICACION para
  reclasificaciones manuales).
- 409 TIPO_ASIENTO_CON_PLANTILLA_VIGENTE: desactivar un tipo automático con plantilla
  vigente (PlantillaAsiento aprobada y no vencida, o PlantillaBoveda).
- 409 CONCEPTO_DUPLICADO: alta con un código que ya existe.
- Un PATCH con los mismos valores responde 200 sin escribir y sin evento.

RequiereAprobacion por ahora solo se guarda: los asientos manuales de E4-04 siguen
pasando siempre por aprobación. El flujo sin aprobación va en otro issue.

Desactivar un concepto no tiene regla: impide crear plantillas nuevas con él
(plantillas.py exige Estado='Activo'), pero no afecta las plantillas existentes ni los
asientos automáticos que salen de ellas.

Auditoría (E0-05 B): el evento de éxito se escribe con confirmar() dentro de la
transacción del cambio, con los valores de antes y de después. Los fallos (404, 409,
422) quedan como Fallido.
"""

import re
from datetime import date
from typing import Any

from fastapi import HTTPException
from sqlalchemy import Connection
from sqlalchemy.exc import DBAPIError

from app.core.api.errors import problema, traducir_error_bd
from app.core.security.auth import Usuario
from app.core.security.operador import auditar
from app.modules.contabilidad import tipos_conceptos_repository as repo
from app.modules.contabilidad.repository import (
    TIPO_ASIENTO_APERTURA,
    TIPO_ASIENTO_MANUAL,
)
from app.modules.contabilidad.schemas import (
    ConceptoContableCrear,
    ConceptoContableEditar,
    TipoAsientoEditar,
)
from app.modules.contabilidad.service import ahora_ecuador

_TABLA_TIPOS = "Contabilidad.TiposAsiento"
_TABLA_CONCEPTOS = "Contabilidad.ConceptoContable"

# Tipos que el sistema busca por código y exige activos: no se desactivan.
TIPO_RECLASIFICACION = "MANUAL_RECLASIFICACION"
TIPOS_PROTEGIDOS = frozenset(
    {TIPO_ASIENTO_MANUAL, TIPO_ASIENTO_APERTURA, TIPO_RECLASIFICACION}
)

_DUPLICADO_RE = re.compile(r"\((2627|2601)\)")
_UQ_CONCEPTO = "UQ_ConceptoContable_Codigo"

_ESTADO_TIPO = {"A": "Activo", "I": "Inactivo"}
_ESTADO_TIPO_BD = {"Activo": "A", "Inactivo": "I"}


def _hoy() -> date:
    # La vigencia de las plantillas se mira con la fecha de hoy en Ecuador y no con la
    # fecha contable: así el listado no depende del calendario contable (sin fechas
    # cargadas, resolver_id_fecha_contable respondería 500 CALENDARIO_SIN_FECHA).
    return ahora_ecuador().date()


# ---------------------------------------------------------------------------
# Tipos de asiento
# ---------------------------------------------------------------------------


def _tipo_respuesta(fila: dict[str, Any]) -> dict[str, Any]:
    """Fila de la BD -> TipoAsiento."""
    return {
        "id_tipo_asiento": fila["IdTipoAsiento"],
        "codigo": fila["Codigo"],
        "nombre": fila["Nombre"],
        "descripcion": fila["Descripcion"],
        "es_manual": bool(fila["EsManual"]),
        "origen": "MANUAL" if fila["EsManual"] else "AUTOMATICO",
        "modulo": fila["Modulo"],
        "requiere_aprobacion": bool(fila["RequiereAprobacion"]),
        "tiene_plantilla_vigente": bool(fila["TienePlantillaVigente"]),
        "estado": _ESTADO_TIPO[str(fila["Estado"]).strip()],
    }


def _tipo_no_encontrado() -> HTTPException:
    return problema(404, "TIPO_ASIENTO_NO_ENCONTRADO", "El tipo de asiento no existe.")


def listar_tipos(conn: Connection) -> list[dict[str, Any]]:
    """GET /tipos-asiento: todos los tipos, activos e inactivos."""
    return [_tipo_respuesta(f) for f in repo.listar_tipos(conn, _hoy())]


def _cambios(
    actual: dict[str, Any], pedido: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """(antes, después) solo de los campos enviados que cambian."""
    antes = {
        k: actual[k] for k, v in pedido.items() if v is not None and v != actual[k]
    }
    return antes, {k: pedido[k] for k in antes}


def editar_tipo(
    conn: Connection,
    id_tipo: int,
    datos: TipoAsientoEditar,
    usuario: Usuario,
    ip: str,
) -> dict[str, Any]:
    """PATCH /tipos-asiento/{id}: cambia nombre, descripción, estado o, si es manual,
    requiereAprobacion. 200 con el tipo.

    Raises:
        HTTPException 404 TIPO_ASIENTO_NO_ENCONTRADO
        HTTPException 409 TIPO_ASIENTO_PROTEGIDO, TIPO_ASIENTO_CON_PLANTILLA_VIGENTE
        HTTPException 422 APROBACION_SOLO_MANUAL
    """
    # solo_fallos: un PATCH sin cambios no deja evento; el éxito lo escribe confirmar()
    with auditar(
        "CON_TIPO_ASIENTO_EDITADO",
        _TABLA_TIPOS,
        usuario,
        ip,
        f"tipo={id_tipo}",
        str(id_tipo),
        solo_fallos=True,
    ) as auditado:
        try:
            with conn.begin():
                hoy = _hoy()
                fila = repo.bloquear_tipo(conn, id_tipo, hoy)
                if fila is None:
                    raise _tipo_no_encontrado()
                actual = _tipo_respuesta(fila)
                if datos.requiere_aprobacion is True and not actual["es_manual"]:
                    raise problema(
                        422,
                        "APROBACION_SOLO_MANUAL",
                        "requiereAprobacion solo se acepta en tipos manuales.",
                    )
                antes, despues = _cambios(
                    actual,
                    {
                        "nombre": datos.nombre,
                        "descripcion": datos.descripcion,
                        "estado": datos.estado,
                        "requiere_aprobacion": datos.requiere_aprobacion,
                    },
                )
                if not despues:
                    return actual
                if despues.get("estado") == "Inactivo":
                    _validar_desactivacion(actual)
                nuevo = {**actual, **despues}
                repo.actualizar_tipo(
                    conn,
                    id_tipo,
                    nombre=nuevo["nombre"],
                    descripcion=nuevo["descripcion"],
                    estado=_ESTADO_TIPO_BD[nuevo["estado"]],
                    requiere_aprobacion=nuevo["requiere_aprobacion"],
                )
                escrita = repo.obtener_tipo(conn, id_tipo, hoy)
                if escrita is None:
                    raise problema(500, "ERROR_INTERNO", "Error interno del servidor.")
                auditado.detalle = "campos=" + ",".join(sorted(despues))
                auditado.confirmar(conn, cambios={"antes": antes, "despues": despues})
        except DBAPIError as exc:
            raise traducir_error_bd(exc) from None
        return _tipo_respuesta(escrita)


def _validar_desactivacion(tipo: dict[str, Any]) -> None:
    if tipo["codigo"] in TIPOS_PROTEGIDOS:
        raise problema(
            409,
            "TIPO_ASIENTO_PROTEGIDO",
            "El sistema usa este tipo de asiento y no se puede desactivar.",
        )
    if not tipo["es_manual"] and tipo["tiene_plantilla_vigente"]:
        raise problema(
            409,
            "TIPO_ASIENTO_CON_PLANTILLA_VIGENTE",
            "Un tipo automático con plantilla vigente no se desactiva.",
        )


# ---------------------------------------------------------------------------
# Conceptos contables
# ---------------------------------------------------------------------------


def _concepto_respuesta(fila: dict[str, Any]) -> dict[str, Any]:
    """Fila de la BD -> ConceptoContable."""
    return {
        "id_concepto_contable": fila["IdConceptoContable"],
        "codigo": fila["CodigoConcepto"],
        "detalle": fila["ConceptoDetalle"],
        "estado": str(fila["Estado"]).strip(),
        "tiene_asientos": bool(fila["TieneAsientos"]),
    }


def _concepto_duplicado() -> HTTPException:
    return problema(
        409, "CONCEPTO_DUPLICADO", "Ya existe un concepto contable con ese código."
    )


def _concepto_no_encontrado() -> HTTPException:
    return problema(404, "CONCEPTO_NO_ENCONTRADO", "El concepto contable no existe.")


def _error_bd_concepto(exc: DBAPIError) -> HTTPException:
    """2627/2601 de UQ_ConceptoContable_Codigo -> 409 CONCEPTO_DUPLICADO. Solo se lee
    exc.orig: str(exc) trae el SQL y sus parámetros."""
    original = str(exc.orig)
    if _DUPLICADO_RE.search(original) and _UQ_CONCEPTO in original:
        return _concepto_duplicado()
    return traducir_error_bd(exc)


def listar_conceptos(conn: Connection) -> list[dict[str, Any]]:
    """GET /conceptos: todos los conceptos, activos e inactivos."""
    return [_concepto_respuesta(f) for f in repo.listar_conceptos(conn)]


def crear_concepto(
    conn: Connection, datos: ConceptoContableCrear, usuario: Usuario, ip: str
) -> dict[str, Any]:
    """POST /conceptos: alta de un concepto Activo; 201 con el concepto.

    Raises:
        HTTPException 409 CONCEPTO_DUPLICADO
    """
    with auditar(
        "CON_CONCEPTO_CREADO",
        _TABLA_CONCEPTOS,
        usuario,
        ip,
        f"codigo={datos.codigo}",
    ) as auditado:
        try:
            with conn.begin():
                if repo.existe_codigo_concepto(conn, datos.codigo):
                    raise _concepto_duplicado()
                id_concepto = repo.insertar_concepto(conn, datos.codigo, datos.detalle)
                fila = repo.obtener_concepto(conn, id_concepto)
                if fila is None:
                    raise problema(500, "ERROR_INTERNO", "Error interno del servidor.")
                auditado.id_registro = str(id_concepto)
                auditado.confirmar(
                    conn,
                    cambios={
                        "despues": {
                            "codigo": datos.codigo,
                            "detalle": datos.detalle,
                            "estado": "Activo",
                        }
                    },
                )
        except DBAPIError as exc:
            raise _error_bd_concepto(exc) from None
        return _concepto_respuesta(fila)


def editar_concepto(
    conn: Connection,
    id_concepto: int,
    datos: ConceptoContableEditar,
    usuario: Usuario,
    ip: str,
) -> dict[str, Any]:
    """PATCH /conceptos/{id}: cambia el detalle o el estado; 200 con el concepto.
    Se desactiva aunque tenga asientos (criterio 3: no se borra, se desactiva).

    Raises:
        HTTPException 404 CONCEPTO_NO_ENCONTRADO
    """
    with auditar(
        "CON_CONCEPTO_EDITADO",
        _TABLA_CONCEPTOS,
        usuario,
        ip,
        f"concepto={id_concepto}",
        str(id_concepto),
        solo_fallos=True,
    ) as auditado:
        try:
            with conn.begin():
                fila = repo.bloquear_concepto(conn, id_concepto)
                if fila is None:
                    raise _concepto_no_encontrado()
                actual = _concepto_respuesta(fila)
                antes, despues = _cambios(
                    actual, {"detalle": datos.detalle, "estado": datos.estado}
                )
                if not despues:
                    return actual
                nuevo = {**actual, **despues}
                repo.actualizar_concepto(
                    conn, id_concepto, detalle=nuevo["detalle"], estado=nuevo["estado"]
                )
                escrita = repo.obtener_concepto(conn, id_concepto)
                if escrita is None:
                    raise problema(500, "ERROR_INTERNO", "Error interno del servidor.")
                auditado.detalle = "campos=" + ",".join(sorted(despues))
                auditado.confirmar(conn, cambios={"antes": antes, "despues": despues})
        except DBAPIError as exc:
            raise traducir_error_bd(exc) from None
        return _concepto_respuesta(escrita)
