"""Contabilización automática dentro de la transacción del módulo de origen."""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.core.api.errors import problema
from app.core.security import audit
from app.core.security.operador import encolar_evento
from app.modules.contabilidad import repository
from app.modules.contabilidad.apertura import exigir_apertura

DistribucionContable = Mapping[tuple[str, str | None, str], Mapping[int, Decimal]]


@dataclass(frozen=True)
class OperacionContable:
    codigo_plantilla: str
    clave_evento: str
    id_agencia: str
    id_fecha_contable: int
    id_usuario: int
    fecha_hora: datetime
    importes: Mapping[str, Decimal]
    id_transaccion: int | None = None
    cuentas_por_rol: Mapping[tuple[str, str | None], int] = field(default_factory=dict)
    distribuciones: DistribucionContable = field(default_factory=dict)
    # PAR-I05: la misma plantilla con los lados contrarios, para corregir lo ya registrado.
    invertida: bool = False


class ErrorContable(ValueError):
    """La operación no puede generar un asiento válido."""


class ControlDescuadre(ErrorContable):
    """El asiento incumple el requisito de partida doble."""


def _auditar_descuadre(actor: int, agencia: str, id_transaccion: int | None) -> None:
    # SeguridadDB tiene su propia transacción. El intento queda trazado aunque
    # el llamador revierta los movimientos de negocio en CooperativaDB.
    audit.registrar(
        audit.EventoAuditoria(
            accion="CON_CONTROL_DESCUADRE",
            tabla="Contabilidad.AsientoContable",
            id_registro=None,
            resultado="Fallido",
            usuario=actor,
            ip=None,
            descripcion="El control de partida doble rechazó el asiento.",
            agencia=agencia,
            cambios={"idUsuarioInterno": actor, "idTransaccion": id_transaccion},
        )
    )


def _contabilizar_y_auditar(
    conn: Connection,
    asiento: int,
    actor: int,
    agencia: str,
    transaccion: int | None,
    *,
    plantilla: int | None = None,
    original: int | None = None,
) -> None:
    try:
        repository.contabilizar_asiento(conn, asiento)
    except DBAPIError as exc:
        if "(51403)" in str(exc.orig):
            _auditar_descuadre(actor, agencia, transaccion)
        raise
    encolar_evento(
        conn,
        codigo="CON_ASIENTO_AUTOMATICO",
        sujeto="motor-contable",
        organizacion=None,
        roles=[],
        agencia=agencia,
        sesion="",
        origen="",
        canal="API",
        tabla="Contabilidad.AsientoContable",
        id_objetivo=str(asiento),
        descripcion="Asiento automático contabilizado.",
        cambios={
            "idUsuarioInterno": actor,
            "idTransaccion": transaccion,
            "idPlantillaAsiento": plantilla,
            "idAsientoOriginal": original,
        },
    )


def error_dia_cerrado() -> Exception:
    """E4-06 (#384): el día contable está CERRADO o EN_CIERRE. Mismo código que el
    THROW 56110 del trigger (errors._DB_ERRORES); el contrato define uno solo."""
    return problema(409, "DIA_CERRADO", "El día contable está cerrado o en cierre.")


def cuenta_imputable_ordinaria(cuenta: dict[str, Any] | None) -> bool:
    # El cierre del ejercicio tendrá su propia ruta autorizada para la cuenta 59.
    return bool(
        cuenta
        and cuenta["Estado"]
        and cuenta["EsImputable"]
        and not cuenta.get("TieneHijas")
        and len(cuenta.get("CodigoCuenta") or "") in (4, 6, 8, 10)
    )


def _importe_valido(monto: Decimal) -> bool:
    return (
        monto.is_finite()
        and 0 <= monto < Decimal(10000000000000000)
        and monto * 100 == (monto * 100).to_integral_value()
    )


def resolver_lineas(
    plantilla: list[dict[str, Any]],
    importes: Mapping[str, Decimal],
    *,
    conn: Connection | None = None,
    cuentas_por_rol: Mapping[tuple[str, str | None], int] | None = None,
    distribuciones: DistribucionContable | None = None,
) -> list[dict[str, Any]]:
    pendientes = dict(distribuciones or {})
    lineas = []
    debe = haber = Decimal(0)
    for detalle in plantilla:
        componente = detalle["ComponenteImporte"]
        monto = importes.get(componente)
        if monto is None or not _importe_valido(monto):
            raise ErrorContable(f"Importe ausente o inválido para {componente}.")
        if monto == 0:
            continue
        origen = detalle.get("OrigenCuenta", "FIJA")
        rol = detalle.get("CodigoRol")
        reparto = pendientes.pop((origen, rol, componente), None)
        if reparto is not None:
            if (
                origen == "FIJA"
                or not reparto
                or any(
                    not _importe_valido(valor) or not valor
                    for valor in reparto.values()
                )
                or sum(reparto.values()) != monto
            ):
                raise ErrorContable(
                    "La distribución contable no coincide con la plantilla."
                )
            destinos = sorted(reparto.items())
        else:
            destino = (
                detalle["IdCuentaContable"]
                if origen == "FIJA"
                else (cuentas_por_rol or {}).get((origen, rol))
            )
            destinos = [(destino, monto)]
        lado = detalle["TipoMovimiento"]
        if lado == "DEBITO":
            debe += monto
        elif lado == "CREDITO":
            haber += monto
        else:
            raise ErrorContable("El tipo de movimiento contable no es válido.")
        for id_cuenta, valor in destinos:
            cuenta = detalle if origen == "FIJA" else None
            if origen != "FIJA" and conn is not None and id_cuenta is not None:
                cuenta = repository.cuenta_para_plantilla(conn, id_cuenta)
            if not cuenta_imputable_ordinaria(cuenta):
                raise ErrorContable(
                    "La cuenta debe ser un auxiliar activo e imputable."
                )
            lineas.append({"cuenta": id_cuenta, "lado": lado, "monto": valor})
    if pendientes:
        raise ErrorContable("Hay distribuciones sin una línea de plantilla aplicable.")
    if debe != haber or debe <= 0 or len(lineas) < 2:
        raise ControlDescuadre("El asiento requiere líneas positivas y debe cuadrar.")
    return lineas


def generar_asiento(conn: Connection, operacion: OperacionContable) -> int:
    """Registra el asiento usando la conexión del llamador. Los errores se propagan."""
    if not conn.in_transaction():
        raise ErrorContable("La operación debe abrir una transacción de base de datos.")
    if (
        not operacion.clave_evento
        or operacion.clave_evento != operacion.clave_evento.strip()
        or len(operacion.clave_evento) > 100
        or len(operacion.id_agencia) != 3
    ):
        raise ErrorContable("La clave del evento o la agencia no es válida.")

    datos_huella: list[Any] = [
        operacion.codigo_plantilla,
        operacion.id_agencia,
        operacion.id_fecha_contable,
        operacion.id_transaccion,
        sorted(
            (clave, str(valor.normalize()) if valor else "0")
            for clave, valor in operacion.importes.items()
        ),
    ]
    if operacion.cuentas_por_rol:
        datos_huella.append(
            sorted(
                (origen, rol or "", cuenta)
                for (origen, rol), cuenta in operacion.cuentas_por_rol.items()
            )
        )
    if operacion.distribuciones:
        datos_huella.append(
            sorted(
                (
                    origen,
                    rol or "",
                    componente,
                    sorted(
                        (cuenta, str(valor.normalize()))
                        for cuenta, valor in reparto.items()
                    ),
                )
                for (
                    origen,
                    rol,
                    componente,
                ), reparto in operacion.distribuciones.items()
            )
        )
    if operacion.invertida:
        datos_huella.append("invertida")
    huella = hashlib.sha256(
        json.dumps(datos_huella, separators=(",", ":")).encode()
    ).hexdigest()
    repository.bloquear_contabilizacion(conn)
    existente = repository.buscar_asiento_evento(conn, operacion.clave_evento)
    if existente is not None:
        if existente["HuellaEventoContable"] != huella or existente["Estado"] not in (
            "CONTABILIZADO",
            "REVERSADO",
        ):
            raise ErrorContable("La clave del evento ya corresponde a otro asiento.")
        return int(existente["IdAsientoContable"])

    exigir_apertura(conn)
    calendario = repository.obtener_por_id(conn, operacion.id_fecha_contable)
    if (
        calendario is None
        or not calendario["es_dia_contable"]
        or not repository.periodo_abierto(conn, calendario["fecha"])
    ):
        raise ErrorContable("La fecha contable debe pertenecer a un período abierto.")
    if repository.dia_cerrado(conn, operacion.id_fecha_contable):
        raise error_dia_cerrado()

    plantilla = repository.obtener_plantilla(
        conn, operacion.codigo_plantilla, calendario["fecha"]
    )
    if plantilla is None or not plantilla["Estado"]:
        raise problema(
            409,
            "PLANTILLA_NO_DEFINIDA",
            "No existe plantilla vigente para la operación.",
        )
    id_plantilla = plantilla["IdPlantillaAsiento"]

    try:
        lineas = resolver_lineas(
            repository.obtener_lineas_plantilla(
                conn, id_plantilla, para_imputacion=True
            ),
            operacion.importes,
            conn=conn,
            cuentas_por_rol=operacion.cuentas_por_rol,
            distribuciones=operacion.distribuciones,
        )
    except ControlDescuadre:
        _auditar_descuadre(
            operacion.id_usuario, operacion.id_agencia, operacion.id_transaccion
        )
        raise
    if operacion.invertida:
        contrario = {"DEBITO": "CREDITO", "CREDITO": "DEBITO"}
        lineas = [{**linea, "lado": contrario[linea["lado"]]} for linea in lineas]
    id_asiento = repository.insertar_asiento_automatico(
        conn,
        {
            "fecha": calendario["fecha"],
            "fecha_hora": operacion.fecha_hora,
            "agencia": operacion.id_agencia,
            "tipo": plantilla["IdTipoAsiento"],
            "origen": plantilla["Origen"],
            "nombre": plantilla["Nombre"],
            "usuario": operacion.id_usuario,
            "concepto": plantilla["IdConceptoContable"],
            "id_fecha": operacion.id_fecha_contable,
            "plantilla": id_plantilla,
            "evento": operacion.clave_evento,
            "huella": huella,
            "transaccion": operacion.id_transaccion,
            "original": None,
        },
    )
    repository.insertar_lineas_asiento(
        conn,
        [
            {
                **linea,
                "transaccion": operacion.id_transaccion,
                "agencia": operacion.id_agencia,
                "fecha_hora": operacion.fecha_hora,
                "asiento": id_asiento,
            }
            for linea in lineas
        ],
    )
    _contabilizar_y_auditar(
        conn,
        id_asiento,
        operacion.id_usuario,
        operacion.id_agencia,
        operacion.id_transaccion,
        plantilla=id_plantilla,
    )
    return id_asiento


def reversar_asientos_transaccion(
    conn: Connection,
    id_original: int,
    id_reverso: int,
    motivo: str,
    *,
    actor: int,
) -> tuple[int, ...]:
    """Paso contable interno del ejecutor aprobado de la operación de origen."""
    if not conn.in_transaction():
        raise ErrorContable("El reverso requiere la transacción del módulo de origen.")
    if not conn.scalar(
        text("""
            SELECT 1
            FROM Transacciones.Transaccion r WITH (HOLDLOCK)
            JOIN Transacciones.Transaccion o WITH (HOLDLOCK)
              ON o.IdTransaccion=r.IdTransaccionRelacionada
            WHERE r.IdTransaccion=:reverso AND o.IdTransaccion=:original
              AND r.TipoOperacion='Reverso' AND o.TipoOperacion='Normal'
        """),
        {"reverso": id_reverso, "original": id_original},
    ):
        raise problema(
            409,
            "REVERSO_DE_OPERACION_REQUERIDO",
            "Falta la transacción espejo de origen.",
        )

    from app.modules.organizacion import traspaso

    repository.bloquear_contabilizacion(conn)
    traspaso.exigir_reverso_sin_traspaso(conn, id_original)
    asientos = conn.scalars(
        text("""
            SELECT IdAsientoContable FROM Contabilidad.AsientoContable
            WHERE IdTransaccion=:original
            UNION
            SELECT IdAsientoContable FROM Contabilidad.MovimientosContables
            WHERE IdTransaccion=:original
            ORDER BY IdAsientoContable
        """),
        {"original": id_original},
    ).all()
    if not asientos:
        raise problema(
            409, "ASIENTO_NO_ENCONTRADO", "La transacción no tiene asiento asociado."
        )
    return tuple(
        reversar(
            conn,
            id_asiento,
            motivo,
            actor=actor,
            id_transaccion_reverso=id_reverso,
            id_transaccion_original=id_original,
        )
        for id_asiento in asientos
    )


def reversar(
    conn: Connection,
    id_asiento: int,
    motivo: str,
    *,
    actor: int,
    id_transaccion_reverso: int | None = None,
    id_transaccion_original: int | None = None,
) -> int:
    """Asiento contrario del original, en la fecha contable de quien lo reversa.

    Con transacción espejo es la fecha que ella ya fijó; sin ella se fija aquí.
    """
    from app.modules.contabilidad.service import ahora_ecuador, fijar_fecha_contable

    if not conn.in_transaction():
        raise ErrorContable("El reverso requiere la transacción del módulo de origen.")
    motivo = motivo.strip()
    if not motivo or len(motivo) > 300:
        raise problema(
            422, "MOTIVO_INVALIDO", "Indique un motivo de hasta 300 caracteres."
        )
    repository.bloquear_contabilizacion(conn)
    original = (
        conn.execute(
            text("""
        SELECT IdTipoAsiento, IdAgencia, IdConceptoContable, Origen, Estado,
               IdAsientoReversion, IdTransaccion
        FROM Contabilidad.AsientoContable WITH (UPDLOCK,HOLDLOCK)
        WHERE IdAsientoContable=:id
    """),
            {"id": id_asiento},
        )
        .mappings()
        .one_or_none()
    )
    if original is None:
        raise problema(404, "ASIENTO_NO_ENCONTRADO", "El asiento no existe.")
    if original["Estado"] == "REVERSADO":
        raise problema(409, "ASIENTO_YA_REVERSADO", "El asiento ya está reversado.")
    if (
        original["Estado"] != "CONTABILIZADO"
        or original["IdAsientoReversion"] is not None
    ):
        raise problema(
            409,
            "ASIENTO_NO_REVERSABLE",
            "El asiento debe ser un original contabilizado.",
        )
    detalle = repository.movimientos_asiento(conn, id_asiento)
    transacciones = {
        m["id_transaccion"] for m in detalle if m["id_transaccion"] is not None
    }
    if original["IdTransaccion"] is not None:
        transacciones.add(original["IdTransaccion"])
    if transacciones and (
        id_transaccion_reverso is None or transacciones != {id_transaccion_original}
    ):
        raise problema(
            409, "REVERSO_DE_OPERACION_REQUERIDO", "Reverse la operación de origen."
        )

    ahora = ahora_ecuador()
    id_fecha = (
        fijar_fecha_contable(conn, ahora)
        if id_transaccion_reverso is None
        else repository.fecha_de_transaccion(conn, id_transaccion_reverso)
    )
    dia = repository.obtener_por_id(conn, id_fecha)
    if (
        dia is None
        or not dia["es_dia_contable"]
        or not repository.periodo_abierto(conn, dia["fecha"])
    ):
        raise problema(
            409, "PERIODO_CONTABLE_NO_ABIERTO", "El período contable no está abierto."
        )
    if repository.dia_cerrado(conn, id_fecha):
        raise error_dia_cerrado()
    for cuenta in sorted({m["id_cuenta_contable"] for m in detalle}):
        if not cuenta_imputable_ordinaria(
            repository.cuenta_para_plantilla(conn, cuenta)
        ):
            raise problema(
                409,
                "CUENTA_CONTABLE_NO_HABILITADA",
                "El reverso requiere auxiliares activos e imputables.",
            )
    espejo = repository.insertar_asiento_automatico(
        conn,
        {
            "fecha": dia["fecha"],
            "fecha_hora": ahora,
            "agencia": original["IdAgencia"],
            "tipo": original["IdTipoAsiento"],
            "origen": original["Origen"],
            "nombre": motivo,
            "usuario": actor,
            "concepto": original["IdConceptoContable"],
            "id_fecha": id_fecha,
            "plantilla": None,
            "evento": None,
            "huella": None,
            "transaccion": id_transaccion_reverso,
            "original": id_asiento,
        },
    )
    repository.insertar_lineas_asiento(
        conn,
        [
            {
                "cuenta": m["id_cuenta_contable"],
                "transaccion": id_transaccion_reverso,
                "agencia": m["id_agencia"],
                "lado": "CREDITO" if m["tipo_movimiento"] == "DEBITO" else "DEBITO",
                "monto": m["monto"],
                "fecha_hora": ahora,
                "asiento": espejo,
            }
            for m in detalle
        ],
    )
    _contabilizar_y_auditar(
        conn,
        espejo,
        actor,
        original["IdAgencia"],
        id_transaccion_reverso,
        original=id_asiento,
    )
    conn.execute(
        text("""
        UPDATE Contabilidad.AsientoContable SET Estado='REVERSADO' WHERE IdAsientoContable=:id
    """),
        {"id": id_asiento},
    )
    return espejo
