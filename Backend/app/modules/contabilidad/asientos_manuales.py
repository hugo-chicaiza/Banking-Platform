"""E4-04 (#383): aprobación de asientos manuales en E0-08.

El envío deja el borrador en PENDIENTE_APROBACION y crea la solicitud
CON-ASIENTO-MANUAL; otra persona con con-plantilla-aprobar la resuelve en /aprobaciones
(APROBADOR_ES_SOLICITANTE impide aprobar lo propio). La versión de la solicitud es la
huella de la cabecera y de las líneas del borrador: si algo cambia antes de aplicar,
E0-08 responde SOLICITUD_DESACTUALIZADA.

Un asiento PENDIENTE sin solicitud en curso (la aplicación falló, el rechazo no se pudo
aplicar o el envío no llegó a crearla) vuelve a BORRADOR la próxima vez que se edita,
se anula o se envía: no queda bloqueado para siempre.
"""

import hashlib
import json
import re
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import HTTPException
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from app.core.api.errors import problema, traducir_error_bd
from app.core.database.db import get_engine
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.contabilidad import repository

CODIGO_ASIENTO = "CON-ASIENTO-MANUAL"
TIPO_OBJETIVO = "AsientoContable"
# Igual que Seguridad.TransaccionesInterfaz (migración seguridad 202611302010)
ROLES = frozenset({"CONTADOR", "ADMIN", "SUPERVISOR"})
# Permiso de aprobación contable ya existente (CON-PLANTILLA y CON-MAPEO)
PERMISO_APROBACION = "con-plantilla-aprobar"
TABLA = "Contabilidad.AsientoContable"


def objetivo_asiento(id_asiento: int, agencia: str) -> Objetivo:
    return Objetivo(TIPO_OBJETIVO, str(id_asiento), agencia)


def id_objetivo(objetivo: Objetivo) -> int:
    if (
        objetivo.tipo == TIPO_OBJETIVO
        and objetivo.id.isascii()
        and objetivo.id.isdecimal()
        and 0 < int(objetivo.id) <= 2147483647
    ):
        return int(objetivo.id)
    raise problema(422, "OBJETIVO_INVALIDO", "El asiento no es válido.")


def solicitud_en_curso(id_asiento: int, codigo: str = CODIGO_ASIENTO) -> bool:
    """¿Hay una solicitud Pendiente o Aprobada (EnCurso = 1) para el asiento?

    Si SeguridadDB no responde se asume que sí: el asiento no se libera a ciegas.
    """
    try:
        with get_engine("seguridad").connect() as seg:
            fila = seg.execute(
                text(
                    """
                    SELECT TOP (1) 1 FROM Seguridad.SolicitudAprobacion
                    WHERE CodigoTransaccion = :codigo AND TipoObjetivo = :tipo
                      AND IdObjetivo = :id AND EnCurso = 1
                    """
                ),
                {"codigo": codigo, "tipo": TIPO_OBJETIVO, "id": str(id_asiento)},
            ).scalar()
    except SQLAlchemyError:
        return True
    return fila is not None


def _desactualizada() -> Exception:
    return problema(
        409, "SOLICITUD_DESACTUALIZADA", "El objetivo cambio desde la solicitud."
    )


def _huella(cabecera: dict[str, Any], lineas: list[dict[str, Any]]) -> str:
    # Sin glosa, la huella es la de antes de #456: las solicitudes que estaban en curso
    # al publicar el cambio no quedan desactualizadas.
    lineas = [
        {k: v for k, v in linea.items() if k != "glosa" or v is not None}
        for linea in lineas
    ]
    return hashlib.sha256(
        json.dumps(
            {"cabecera": cabecera, "lineas": lineas}, default=str, sort_keys=True
        ).encode()
    ).hexdigest()


def pendiente(
    conn: Connection, objetivo: Objetivo
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Cabecera y líneas del asiento PENDIENTE, bloqueados (applock y fila).

    El applock va primero, como en el motor: bóveda y el motor entran antes de
    bloquear numeración, asientos o cuentas.
    """
    id_asiento = id_objetivo(objetivo)
    repository.bloquear_contabilizacion(conn)
    actual = repository.bloquear_asiento(conn, id_asiento)
    if (
        actual is None
        or actual["origen"] != "MANUAL"
        or actual["estado"] != "PENDIENTE_APROBACION"
        or actual["id_agencia"] != objetivo.agencia
    ):
        raise _desactualizada()
    return actual, repository.lineas_borrador_manual(conn, id_asiento)


def _total(lineas: list[dict[str, Any]], lado: str) -> Decimal:
    return sum(
        (
            Decimal(linea["monto"])
            for linea in lineas
            if linea["tipo_movimiento"] == lado
        ),
        Decimal(0),
    )


class AprobacionAsientoManual:
    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        actual, lineas = pendiente(conn, objetivo)
        # Sin el concepto (texto libre): el detalle se consulta en CON-05
        return Plan(
            {"idAsientoContable": actual["id_asiento_contable"]},
            {
                "estado": "PENDIENTE_APROBACION",
                "numeroAsiento": actual["numero_asiento"],
            },
            {
                "estado": "CONTABILIZADO",
                "fechaAsiento": actual["fecha_asiento"].isoformat(),
                "idAgencia": actual["id_agencia"],
                "totalDebito": str(_total(lineas, "DEBITO")),
                "totalCredito": str(_total(lineas, "CREDITO")),
                "lineas": [
                    {
                        "codigoCuenta": linea["codigo_cuenta"],
                        "tipoMovimiento": linea["tipo_movimiento"],
                        "monto": str(linea["monto"]),
                    }
                    for linea in lineas
                ],
            },
            _huella(actual, lineas),
        )

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        return _huella(*pendiente(conn, objetivo))

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        raise RuntimeError("El asiento manual requiere un aprobador acreditado.")


# Errores de los triggers al contabilizar -> códigos del contrato (#554)
_DB_NUMERO_RE = re.compile(r"\((\d+)\) \(SQL\w+\)")
_CUENTA_BD = frozenset({56008, 56311, 56327, 56328})  # cuenta no imputable o reservada
_SOLO_AUTOMATICA_BD = 56312
_PERIODO_BD = frozenset({56006, 56007})  # día no contable, mes cerrado
_DIA_CERRADO_BD = 56110  # trg_AsientoContable_DiaCerrado (E4-06, #384)
_NO_CUADRA_BD = 51403  # usp_ContabilizarAsiento


def error_dia_cerrado() -> HTTPException:
    """Día con fila en CierreDiario (EN_CIERRE o CERRADO): mismo 409 que el E4-06."""
    return problema(409, "DIA_CERRADO", "El día contable está cerrado o en cierre.")


def error_bd(exc: DBAPIError) -> Exception:
    numeros = {int(n) for n in _DB_NUMERO_RE.findall(str(exc.orig))}
    if numeros & _CUENTA_BD:
        return problema(
            409,
            "CUENTA_CONTABLE_NO_HABILITADA",
            "Una cuenta no existe, está inactiva, no es imputable o tiene subcuentas.",
        )
    if _SOLO_AUTOMATICA_BD in numeros:
        return problema(
            422,
            "CUENTA_SOLO_AUTOMATICA",
            "Una cuenta solo admite asientos automáticos.",
        )
    if _DIA_CERRADO_BD in numeros:
        return error_dia_cerrado()
    if numeros & _PERIODO_BD:
        return problema(
            409, "PERIODO_CONTABLE_NO_ABIERTO", "El período contable no está abierto."
        )
    if _NO_CUADRA_BD in numeros:
        return problema(
            422,
            "ASIENTO_NO_CUADRA",
            "El asiento necesita al menos dos líneas y débitos iguales a créditos.",
        )
    return traducir_error_bd(exc)


def contabilizar(conn: Connection, objetivo: Objetivo, aprobador: int) -> None:
    """Aplica la aprobación en la transacción de E0-08: todo o nada.

    Con el applock tomado vuelve a validar (las cuentas pudieron deshabilitarse
    mientras esperaba), asigna el número real con usp_GenerarNumeroAsiento sin
    cambiar FechaAsiento ni IdFechaContable, pasa las líneas a MovimientosContables
    y contabiliza igual que el motor: usp_ContabilizarAsiento y usp_E401_AplicarSaldos
    (repository.contabilizar_asiento). Si algo falla, E0-08 revierte la transacción,
    la solicitud queda Fallida y el asiento, PENDIENTE sin solicitud en curso, vuelve
    a BORRADOR al siguiente intento. El aprobador queda en la solicitud.
    """
    from app.modules.contabilidad import service

    actual, _ = pendiente(conn, objetivo)
    lineas = service.validar_para_contabilizar(conn, actual)
    id_asiento = actual["id_asiento_contable"]
    ahora = service.ahora_ecuador()
    try:
        numero = repository.generar_numero_asiento(
            conn, actual["fecha_asiento"], actual["id_agencia"]
        )
        repository.asignar_numero_asiento_manual(conn, id_asiento, numero)
        repository.insertar_lineas_manuales(
            conn,
            [
                {
                    "cuenta": linea["id_cuenta_contable"],
                    "transaccion": None,
                    "agencia": actual["id_agencia"],
                    "lado": linea["tipo_movimiento"],
                    "monto": linea["monto"],
                    "fecha_hora": ahora,
                    "asiento": id_asiento,
                    "glosa": linea.get("glosa"),
                }
                for linea in lineas
            ],
        )
        repository.contabilizar_asiento(conn, id_asiento)
    except DBAPIError as exc:
        raise error_bd(exc) from None


def descartar(conn: Connection, fila: dict[str, Any]) -> None:
    """Rechazo o cancelación: el asiento vuelve a BORRADOR. El comentario queda en
    Seguridad.SolicitudAprobacion. Idempotente (E0-08 puede reintentarlo)."""
    objetivo = Objetivo(fila["TipoObjetivo"], fila["IdObjetivo"], fila["IdAgencia"])
    repository.volver_a_borrador_manual(conn, id_objetivo(objetivo))


def validar_aprobador(objetivo: Objetivo, id_aprobador: int) -> None:
    """Quien registró el asiento no lo aprueba, aunque lo haya enviado otra persona
    (#456, criterio 1). E0-08 solo impide que apruebe quien envió la solicitud."""
    with get_engine("cooperativa").connect() as conn:
        registro = repository.registro_asiento(conn, id_objetivo(objetivo))
    if registro is not None and registro["id_usuario"] == id_aprobador:
        raise problema(
            403,
            "APROBADOR_ES_SOLICITANTE",
            "Quien registró el asiento no puede aprobarlo.",
        )


OPERACION_ASIENTO_MANUAL = Operacion(
    CODIGO_ASIENTO,
    TIPO_OBJETIVO,
    "cooperativa",
    ROLES,
    PERMISO_APROBACION,
    AprobacionAsientoManual(),
    tabla_auditada=TABLA,
    evento_ejecucion="CON_ASIENTO_MANUAL_CONTABILIZADO",
    solicitud_directa=False,
    aplicar_con_aprobador=contabilizar,
    validar_aprobador=validar_aprobador,
    # Si quien envió pierde el acceso, la solicitud la resuelve otra persona con un
    # motivo; no se cancela sola (el asiento quedaría esperando sin explicación).
    cancelar_por_revocacion=False,
    aplicar_descarte=descartar,
)


# ---------------------------------------------------------------------------
# CON-06 · Reverso de un asiento manual contabilizado (CON-ASIENTO-REVERSO)
# ---------------------------------------------------------------------------
# Reutiliza el reverso del motor (asientos.reversar): toma el applock, crea el asiento
# espejo en el día contable vigente, lo contabiliza con saldos y recién entonces marca
# REVERSADO el original (el trigger 56003 no deja cambiar un CONTABILIZADO de otra
# forma). Quien solicitó el reverso queda como IdUsuarioCreacion del espejo; el
# aprobador, en la solicitud.

CODIGO_REVERSO = "CON-ASIENTO-REVERSO"


def validar_reversible(actual: dict[str, Any] | None) -> dict[str, Any]:
    """Solo un asiento MANUAL CONTABILIZADO que no sea a su vez un reverso."""
    if actual is None:
        raise problema(404, "ASIENTO_NO_ENCONTRADO", "El asiento contable no existe.")
    if actual["origen"] != "MANUAL":
        raise problema(
            409,
            "ASIENTO_DE_OPERACION",
            "El asiento lo generó una operación: se reversa desde la operación de origen.",
        )
    if actual["estado"] == "REVERSADO":
        raise problema(409, "ASIENTO_YA_REVERSADO", "El asiento ya está reversado.")
    if (
        actual["estado"] != "CONTABILIZADO"
        or actual["id_asiento_reversion"] is not None
    ):
        raise problema(
            409,
            "ASIENTO_NO_REVERSABLE",
            "El asiento debe ser un original contabilizado.",
        )
    return actual


def _original(conn: Connection, objetivo: Objetivo) -> dict[str, Any]:
    id_asiento = id_objetivo(objetivo)
    repository.bloquear_contabilizacion(conn)
    actual = validar_reversible(repository.bloquear_asiento(conn, id_asiento))
    if actual["id_agencia"] != objetivo.agencia:
        raise _desactualizada()
    return actual


def _datos_reverso(contenido: dict[str, Any]) -> tuple[str, int]:
    motivo = contenido.get("motivo")
    if not isinstance(motivo, str) or not 0 < len(motivo.strip()) <= 300:
        raise problema(
            422, "MOTIVO_INVALIDO", "Indique un motivo de hasta 300 caracteres."
        )
    usuario = contenido.get("idUsuario")
    if not isinstance(usuario, int) or isinstance(usuario, bool) or usuario <= 0:
        raise problema(422, "CONTENIDO_INVALIDO", "Falta quien solicita el reverso.")
    return motivo.strip(), usuario


class ReversoAsientoManual:
    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        motivo, usuario = _datos_reverso(contenido)
        actual = _original(conn, objetivo)
        return Plan(
            {
                "idAsientoContable": actual["id_asiento_contable"],
                "motivo": motivo,
                "idUsuario": usuario,
            },
            {"estado": "CONTABILIZADO", "numeroAsiento": actual["numero_asiento"]},
            {"estado": "REVERSADO", "numeroAsiento": actual["numero_asiento"]},
            _huella(actual, []),
        )

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        return _huella(_original(conn, objetivo), [])

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        from app.modules.contabilidad import asientos

        motivo, usuario = _datos_reverso(contenido)
        try:
            asientos.reversar(conn, id_objetivo(objetivo), motivo, actor=usuario)
        except DBAPIError as exc:
            raise error_bd(exc) from None


OPERACION_REVERSO = Operacion(
    CODIGO_REVERSO,
    TIPO_OBJETIVO,
    "cooperativa",
    ROLES,
    PERMISO_APROBACION,
    ReversoAsientoManual(),
    tabla_auditada=TABLA,
    evento_ejecucion="CON_ASIENTO_MANUAL_REVERSADO",
    solicitud_directa=False,
)
