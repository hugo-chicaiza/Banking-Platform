"""Liberación y restitución de garantías vinculadas a una cancelación."""

from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.modules.contabilidad.asientos import reversar
from app.modules.cuentas import retenciones


def _inconsistente():
    return problema(
        409,
        "GARANTIA_CANCELACION_INCONSISTENTE",
        "Las garantías no coinciden con la liberación de la cancelación.",
    )


def _clave(transaccion: int) -> str:
    return f"CRE-GARANTIA-CANCELACION:{transaccion}"


def _retencion_del_credito(
    conn: Connection, datos: Any
) -> tuple[dict[str, Any], dict[str, Any]]:
    cuenta = retenciones.cuenta(conn, datos["IdCuentaDesembolso"])
    retencion = retenciones.retencion(
        conn, datos["IdRetencionGarantia"], cuenta["IdCuenta"]
    )
    if (
        retencion["Origen"] != "Modulo"
        or retencion["ModuloOrigen"] != "Credito"
        or retencion["TipoRetencion"] != "GarantiaCredito"
        or retencion["ClaveEvento"] != f"CRE-GARANTIA:{datos['IdSolicitud']}"
    ):
        raise _inconsistente()
    return cuenta, retencion


@dataclass(frozen=True)
class GarantiasLiberadas:
    solicitud: int
    garantes: tuple[int, ...]
    retencion: dict[str, Any] | None


def liberar(
    conn: Connection, credito: int, datos: Any, transaccion: int, actor: int
) -> None:
    deposito = (
        _retencion_del_credito(conn, datos)
        if datos["IdRetencionGarantia"] is not None
        else None
    )
    conn.execute(
        text("""
            DECLARE @liberados TABLE (IdCreditoGarante int NOT NULL);
            UPDATE Credito.CreditoGarante
            SET Estado='Liberado'
            OUTPUT inserted.IdCreditoGarante INTO @liberados
            WHERE IdSolicitud=:solicitud AND Estado='Activo';
            INSERT Credito.CreditoEvento(IdCredito,TipoEvento,Detalle,UsuarioID)
            SELECT :credito,'CancelacionLiberaGarante',CONCAT(:prefijo,IdCreditoGarante),:actor
            FROM @liberados;
        """),
        {
            "solicitud": datos["IdSolicitud"],
            "credito": credito,
            "prefijo": f"{transaccion}:",
            "actor": actor,
        },
    )
    if deposito is None:
        return
    cuenta, retencion = deposito
    asiento = retenciones.liberar_retencion(
        conn,
        cuenta,
        retencion,
        actor,
        "Cancelación anticipada del crédito",
        clave=_clave(transaccion),
        modulo="Credito",
    )
    conn.execute(
        text("""
            INSERT Credito.CreditoEvento(IdCredito,TipoEvento,Detalle,UsuarioID)
            VALUES(:credito,'CancelacionLiberaDeposito',:detalle,:actor)
        """),
        {
            "credito": credito,
            "detalle": f"{transaccion}:{retencion['IdRetencion']}:{asiento or 0}",
            "actor": actor,
        },
    )


def preparar_restitucion(
    conn: Connection, credito: int, datos: Any, transaccion: int
) -> GarantiasLiberadas:
    solicitud = datos["IdSolicitud"]
    prefijo = f"{transaccion}:"
    eventos = conn.execute(
        text("""
            SELECT TipoEvento,Detalle FROM Credito.CreditoEvento WITH (HOLDLOCK)
            WHERE IdCredito=:credito
              AND TipoEvento IN ('CancelacionLiberaGarante','CancelacionLiberaDeposito')
              AND Detalle LIKE :patron
        """),
        {"credito": credito, "patron": f"{prefijo}%"},
    ).all()
    garantes: list[int] = []
    depositos: list[str] = []
    for tipo, detalle in eventos:
        valor = detalle.removeprefix(prefijo)
        if tipo == "CancelacionLiberaGarante":
            if not valor.isdecimal() or int(valor) in garantes:
                raise _inconsistente()
            garantes.append(int(valor))
        else:
            depositos.append(valor)
    retencion = None
    if datos["IdRetencionGarantia"] is not None:
        _, retencion = _retencion_del_credito(conn, datos)
        asiento = retencion["IdAsientoLiberacion"]
        if (
            depositos != [f"{retencion['IdRetencion']}:{asiento or 0}"]
            or retencion["Estado"] != "Liberada"
            or retencion["ClaveLiberacion"] != _clave(transaccion)
            or (retencion["Monto"] and asiento is None)
        ):
            raise _inconsistente()
    elif depositos:
        raise _inconsistente()
    if datos["GarantesLiberados"] and not garantes:
        raise _inconsistente()
    return GarantiasLiberadas(solicitud, tuple(garantes), retencion)


def restituir(
    conn: Connection, liberadas: GarantiasLiberadas, reverso: int, actor: int
) -> None:
    for garante in liberadas.garantes:
        cambio = conn.execute(
            text("""
                UPDATE Credito.CreditoGarante SET Estado='Activo'
                WHERE IdSolicitud=:solicitud AND IdCreditoGarante=:garante AND Estado='Liberado'
            """),
            {"solicitud": liberadas.solicitud, "garante": garante},
        )
        if cambio.rowcount != 1:
            raise _inconsistente()
    r = liberadas.retencion
    if r is None:
        return
    cuenta = retenciones.cuenta(conn, r["IdCuenta"])
    if cuenta["Saldo"] - cuenta["SaldoRetenido"] < r["Monto"]:
        raise problema(
            409,
            "SALDO_INSUFICIENTE_RESTITUCION",
            "La cuenta de garantía no tiene saldo disponible para restituir la retención.",
        )
    if r["IdAsientoLiberacion"] is not None:
        reversar(
            conn,
            r["IdAsientoLiberacion"],
            "Restitución de garantía por reverso de cancelación",
            actor=actor,
            id_transaccion_reverso=reverso,
        )
    cambio = conn.execute(
        text("""
            UPDATE Cuentas.Retencion SET Estado='Activa',IdSolicitudLiberacion=NULL,
                ClaveLiberacion=NULL,IdAsientoLiberacion=NULL,MotivoLiberacion=NULL
            WHERE IdRetencion=:id AND IdCuenta=:cuenta AND Estado='Liberada'
              AND ClaveLiberacion=:clave
        """),
        {
            "id": r["IdRetencion"],
            "cuenta": r["IdCuenta"],
            "clave": r["ClaveLiberacion"],
        },
    )
    if cambio.rowcount != 1:
        raise _inconsistente()
    conn.execute(
        text(
            "UPDATE Cuentas.Cuenta SET SaldoRetenido=SaldoRetenido+:monto WHERE IdCuenta=:id"
        ),
        {"id": cuenta["IdCuenta"], "monto": r["Monto"]},
    )
