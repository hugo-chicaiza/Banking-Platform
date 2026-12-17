"""CAJ · Límite máximo de efectivo por caja y mínimo de la dotación INICIAL.

El máximo es ``Caja.CajaFisica.LimiteEfectivoCaja``: lo cambia un ADMIN mediante la cola
E1-10 (``PAR-EDITAR`` sobre ``CajaFisica``) y rige en cuanto otra persona lo aprueba. El
mínimo es el parámetro E0-09 ``CAJ_MONTO_MINIMO_APERTURA``, institucional o por agencia.
Los dos cambios bloquean primero la definición del parámetro, así una aprobación del
mínimo y otra del máximo no pueden validarse a la vez contra un estado que la otra cambia.
"""

import hashlib
import json
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any

from fastapi import HTTPException
from pydantic import ConfigDict, Field, ValidationError
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel, ValidarDecimal
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.caja import repository as repo
from app.modules.parametros import general, minimo_apertura

TIPO_OBJETIVO = "CajaFisica"
_SIN_MINIMO = frozenset(
    {"PARAMETRO_NO_ENCONTRADO", "PARAMETRO_NO_DISPONIBLE", "VALOR_NO_DISPONIBLE"}
)


class PropuestaLimiteEfectivo(CamelModel):
    model_config = ConfigDict(extra="forbid")

    limite_efectivo_caja: Annotated[
        Decimal, Field(gt=0, max_digits=18, decimal_places=2), ValidarDecimal
    ]


def minimo_vigente(conn: Connection, fecha: date, agencia: str) -> Decimal | None:
    """None si no hay mínimo vigente: entonces no se exige. Un valor ilegible no se ignora."""
    # La matriz (000) no admite valores propios: rige el institucional.
    alcance = None if agencia == "000" else agencia
    try:
        bruto = general.valor(conn, minimo_apertura.CLAVE, fecha, alcance)
    except HTTPException as error:
        detalle: Any = error.detail
        if isinstance(detalle, dict) and detalle.get("code") in _SIN_MINIMO:
            return None
        raise
    try:
        monto = Decimal(str(bruto))
    except InvalidOperation:
        monto = Decimal(0)
    if not monto.is_finite() or monto <= 0:
        raise problema(
            503,
            "CONFIGURACION_INCOMPLETA",
            "El monto mínimo de apertura de caja es inválido.",
        )
    return monto


def exigir_minimo_inicial(
    conn: Connection,
    agencia: str,
    id_caja: int,
    monto: Decimal,
    fecha: date,
) -> None:
    """La dotación INICIAL habilita la jornada: debe alcanzar el mínimo vigente."""
    minimo = minimo_vigente(conn, fecha, agencia)
    if minimo is None:
        return
    limite = repo.limite_efectivo_caja(conn, id_caja)
    if limite is not None and minimo > limite:
        # La administración lo impide; si aun así ocurre, no se abre con límites incoherentes.
        raise problema(
            503,
            "CONFIGURACION_INCOMPLETA",
            "El monto mínimo de apertura supera el límite de efectivo de la caja.",
        )
    if monto < minimo:
        raise problema(
            409,
            "DOTACION_INICIAL_INSUFICIENTE",
            "La dotación inicial no alcanza el monto mínimo de apertura.",
            monto_requerido=format(minimo, ".2f"),
        )


def _bloquear_minimo(conn: Connection) -> None:
    """Toma el mismo bloqueo que ``general.validar`` al programar el mínimo."""
    try:
        general.definicion(conn, minimo_apertura.CLAVE, bloquear=True)
    except HTTPException as error:
        if error.status_code != 404:
            raise


def _caja(conn: Connection, objetivo: Objetivo) -> dict[str, Any]:
    _bloquear_minimo(conn)
    fila = (
        conn.execute(
            text("""
            SELECT IdCajaFisica, CodigoCaja, IdAgencia, Estado, LimiteEfectivoCaja
            FROM Caja.CajaFisica WITH (UPDLOCK, HOLDLOCK)
            WHERE IdCajaFisica = :id
        """),
            {"id": int(objetivo.id)},
        )
        .mappings()
        .first()
    )
    if fila is None:
        raise problema(404, "CAJA_FISICA_NO_ENCONTRADA", "La caja no existe.")
    if fila["IdAgencia"].strip() != objetivo.agencia:
        raise problema(
            422, "OBJETIVO_INVALIDO", "La caja no pertenece a la agencia indicada."
        )
    return dict(fila)


def _version(fila: dict[str, Any]) -> str:
    estado = {
        "agencia": fila["IdAgencia"].strip(),
        "estado": bool(fila["Estado"]),
        "limite": None
        if fila["LimiteEfectivoCaja"] is None
        else format(fila["LimiteEfectivoCaja"], ".2f"),
    }
    return hashlib.sha256(json.dumps(estado, sort_keys=True).encode()).hexdigest()


def _validar(
    conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
) -> tuple[dict[str, Any], PropuestaLimiteEfectivo]:
    try:
        propuesta = PropuestaLimiteEfectivo.model_validate(contenido)
    except ValidationError:
        raise problema(
            422, "CONTENIDO_INVALIDO", "El límite de efectivo no es válido."
        ) from None
    fila = _caja(conn, objetivo)
    nuevo = propuesta.limite_efectivo_caja
    if fila["LimiteEfectivoCaja"] == nuevo:
        raise problema(422, "CAMBIO_INVALIDO", "El límite indicado ya está vigente.")
    # También una caja inactiva: al reactivarla, su máximo ya respeta el mínimo.
    caja = minimo_apertura.Maximo(
        int(fila["IdCajaFisica"]), fila["CodigoCaja"], fila["IdAgencia"].strip(), nuevo
    )
    minimo_apertura.validar_maximo(conn, caja, hoy)
    return fila, propuesta


def _limite(valor: Decimal | None) -> str | None:
    return None if valor is None else format(valor, ".2f")


class ManejadorLimiteEfectivo:
    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        fila, propuesta = _validar(conn, objetivo, contenido, hoy)
        return Plan(
            propuesta.model_dump(mode="json", by_alias=True),
            {
                "codigoCaja": fila["CodigoCaja"],
                "limiteEfectivoCaja": _limite(fila["LimiteEfectivoCaja"]),
            },
            {
                "codigoCaja": fila["CodigoCaja"],
                "limiteEfectivoCaja": _limite(propuesta.limite_efectivo_caja),
            },
            _version(fila),
        )

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        return _version(_caja(conn, objetivo))

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        from app.modules.parametros.service import hoy

        del solicitante, id_solicitud
        _, propuesta = _validar(conn, objetivo, contenido, hoy())
        conn.execute(
            text(
                "UPDATE Caja.CajaFisica SET LimiteEfectivoCaja = :limite WHERE IdCajaFisica = :id"
            ),
            {"limite": propuesta.limite_efectivo_caja, "id": int(objetivo.id)},
        )


OPERACION = Operacion(
    "PAR-EDITAR",
    TIPO_OBJETIVO,
    "cooperativa",
    frozenset({"ADMIN"}),
    "parametros:aprobar",
    ManejadorLimiteEfectivo(),
    tabla_auditada="Caja.CajaFisica",
    evento_ejecucion="CAJ_LIMITE_EFECTIVO_ACTUALIZADO",
    solicitud_directa=False,
)


def objetivo(conn: Connection, id_caja: int) -> Objetivo:
    agencia = conn.scalar(
        text("SELECT IdAgencia FROM Caja.CajaFisica WHERE IdCajaFisica = :id"),
        {"id": id_caja},
    )
    if agencia is None:
        raise problema(404, "CAJA_FISICA_NO_ENCONTRADA", "La caja no existe.")
    return Objetivo(TIPO_OBJETIVO, str(id_caja), agencia.strip())
