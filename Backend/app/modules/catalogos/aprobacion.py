"""E1-09 AC 3: canales y denominaciones cambian solo tras la aprobación de otra persona
(cola E0-08). Los tipos de documento ya pasan por la cola (CAT-EDITAR-DOCUMENTO)."""

import hashlib
import json
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.core.api.errors import problema
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.catalogos import administracion

CREAR, EDITAR, ELIMINAR = "crear", "editar", "eliminar"

# clave del catálogo -> (código de la operación, tipo de objetivo)
OPERACIONES = {
    "canales": ("CAT-CANAL", "Canal"),
    "denominaciones": ("CAT-DENOMINACION", "Denominacion"),
}

_EXISTE = {
    "canales": "SELECT 1 FROM Canal.Canal WITH (UPDLOCK, HOLDLOCK) WHERE CodigoCanal = :codigo",
    "denominaciones": (
        "SELECT 1 FROM Catalogo.Denominacion WITH (UPDLOCK, HOLDLOCK) "
        "WHERE TipoPieza = :tipoPieza AND Valor = :valor"
    ),
}
_BLOQUEAR = {
    "canales": "SELECT 1 FROM Canal.Canal WITH (UPDLOCK, HOLDLOCK) WHERE IdCanal = TRY_CAST(:id AS int)",
    "denominaciones": "SELECT 1 FROM Catalogo.Denominacion WITH (UPDLOCK, HOLDLOCK) "
    "WHERE IdDenominacion = TRY_CAST(:id AS int)",
}


def _plano(datos: dict[str, Any]) -> dict[str, Any]:
    """Valores listos para JSON: los montos van como texto para no perder centavos."""
    return {
        k: str(v) if isinstance(v, (Decimal, date)) else v for k, v in datos.items()
    }


def id_alta(clave: str, valores: dict[str, Any]) -> str:
    """Objetivo de un alta: el mismo ítem no puede tener dos solicitudes en curso."""
    if clave == "canales":
        return f"nuevo-{valores['codigo']}"
    return f"nuevo-{valores['tipoPieza']}-{valores['valor']:.2f}"


class CatalogoConAprobacion:
    def __init__(self, clave: str) -> None:
        self.clave = clave

    def _actual(self, conn: Connection, objetivo: Objetivo) -> dict[str, Any]:
        catalogo = administracion._catalogo(self.clave, conn)
        conn.execute(text(_BLOQUEAR[self.clave]), {"id": objetivo.id}).first()
        fila = administracion._fila(conn, catalogo, objetivo.id)
        if fila is None:
            raise problema(404, "REGISTRO_NO_ENCONTRADO", "El registro no existe.")
        return fila

    @staticmethod
    def _huella(fila: dict[str, Any]) -> str:
        # Las solicitudes anteriores a la migración no tenían fechas en su huella.
        anteriores = {"vigenciaDesde", "vigenciaHasta"}
        datos = {k: v for k, v in fila.items() if k not in anteriores or v is not None}
        texto = json.dumps(datos, sort_keys=True, default=str)
        return hashlib.sha256(texto.encode()).hexdigest()

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        if objetivo.id.startswith("nuevo-"):
            return "nuevo"
        return self._huella(self._actual(conn, objetivo))

    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        accion = contenido.get("accion")
        cuerpo = contenido.get("cuerpo") or {}
        if accion == CREAR:
            catalogo = administracion._catalogo(self.clave, conn)
            _, valores = administracion.validar_alta_completa(
                self.clave, cuerpo, catalogo=catalogo
            )
            if objetivo.id != id_alta(self.clave, valores):
                raise problema(422, "OBJETIVO_INVALIDO", "El objetivo no corresponde.")
            if conn.execute(text(_EXISTE[self.clave]), valores).first():
                raise problema(
                    409,
                    "CODIGO_DUPLICADO",
                    "Ya existe un registro con ese código o nombre.",
                )
            limpio = _plano(valores)
            return Plan({"accion": accion, "cuerpo": limpio}, {}, limpio, "nuevo")
        actual = self._actual(conn, objetivo)
        antes = _plano(actual)
        if accion == EDITAR:
            catalogo = administracion._catalogo(self.clave, conn)
            cambios = administracion._cambios(catalogo, cuerpo)
            despues = {**actual, **cambios}
            if catalogo.bloquear_vigencia is not None:
                administracion._validar_vigencia(despues)
            return Plan(
                {"accion": accion, "cuerpo": _plano(cambios)},
                antes,
                _plano(despues),
                self._huella(actual),
            )
        if accion == ELIMINAR:
            administracion.exigir_sin_uso(conn, self.clave, objetivo.id)
            return Plan(
                {"accion": accion, "cuerpo": {}}, antes, {}, self._huella(actual)
            )
        raise problema(422, "CONTENIDO_INVALIDO", "La solicitud no es válida.")

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        # preparar() vuelve a validar: duplicados y uso pueden haber cambiado
        plan = self.preparar(conn, objetivo, contenido, date.min)
        cuerpo = plan.contenido["cuerpo"]
        catalogo = administracion._catalogo(self.clave, conn)
        accion = plan.contenido["accion"]
        try:
            if accion == CREAR:
                alta, valores = administracion.validar_alta_completa(
                    self.clave, cuerpo, catalogo=catalogo
                )
                administracion.insertar(conn, alta, valores)
            elif accion == EDITAR:
                cambios = administracion._cambios(catalogo, cuerpo)
                administracion.aplicar_cambios(conn, catalogo, objetivo.id, cambios)
            else:
                administracion.borrar(conn, self.clave, objetivo.id)
        except DBAPIError as exc:
            raise administracion._error_bd(exc, borrando=accion == ELIMINAR) from None


def _operacion(clave: str) -> Operacion:
    codigo, tipo = OPERACIONES[clave]
    return Operacion(
        codigo,
        tipo,
        "cooperativa",
        frozenset({"ADMIN"}),
        "parametros:aprobar",
        CatalogoConAprobacion(clave),
        tabla_auditada=administracion.CATALOGOS[clave].tabla,
        solicitud_directa=False,
        solo_plataforma=True,
    )


def operaciones() -> tuple[Operacion, ...]:
    return tuple(_operacion(clave) for clave in OPERACIONES)
