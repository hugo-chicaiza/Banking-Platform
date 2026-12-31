"""E6-09: topes, aprobación y reserva de redenciones de certificados."""

import logging
import re
from calendar import monthrange
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_DOWN, Decimal
from typing import Annotated, Any, Literal, cast

from fastapi import HTTPException
from pydantic import ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import Connection

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.core.security import audit
from app.core.security.auth import Usuario
from app.core.trazabilidad import log_evento
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.clientes import repository as clientes_repo
from app.modules.clientes import service as clientes_service
from app.modules.contabilidad import libros
from app.modules.contabilidad.service import obtener_fecha_contable_actual
from app.modules.cuentas import aportes_repository as repo
from app.modules.cuentas import certificados_libro as libro
from app.modules.cuentas.certificados import SolicitudRedencion, asignar_tope_anual
from app.modules.parametros import general

logger = logging.getLogger(__name__)

CODIGO = "CTA-LIQUIDAR-APORTES"
TIPO = "Cuenta"
ROLES = frozenset({"ASESOR", "ADMIN"})
CENTAVO = Decimal("0.01")
CERO = Decimal("0.00")
# K-CTB-108: el tope individual configurado nunca vale más que esto
TOPE_INDIVIDUAL_MAXIMO = Decimal(5)
MotivoAporte = Literal["NS", "CA"]
Causa = Literal["RetiroVoluntario", "Exclusion", "Fallecimiento", "PerdidaPersonalidad"]


class SolicitarLiquidacion(CamelModel):
    model_config = ConfigDict(extra="forbid")
    causa: Causa


class RegistrarAsamblea(CamelModel):
    model_config = ConfigDict(extra="forbid")
    anio_ejercicio: Annotated[int, Field(strict=True, ge=2000, le=2100)]
    fecha_aprobacion: date

    @field_validator("fecha_aprobacion", mode="before")
    @classmethod
    def _fecha_iso(cls, valor: object) -> str:
        if not isinstance(valor, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}", valor
        ):
            raise ValueError("Indique la fecha de la asamblea en formato AAAA-MM-DD.")
        return valor


class AsignacionAnual(CamelModel):
    anio: int
    solicitudes: int
    asignado: Decimal


class Liquidacion(CamelModel):
    causa: Causa
    monto_aportes: Decimal
    monto_deudas: Decimal
    monto_neto: Decimal
    monto_pagado: Decimal
    monto_autorizado: Decimal
    monto_en_cola: Decimal
    fecha_aprobacion: date
    requiere_compensacion: bool


class BloqueoRedencion(CamelModel):
    codigo: str
    detalle: str


class DistribucionAgencia(CamelModel):
    id_agencia: str
    solicitudes: int
    asignado: Decimal
    pagado: Decimal


class CapitalSocial(CamelModel):
    """K-SOC-03 y K-SOC-04: capital a la fecha contable frente al mínimo."""

    capital: Decimal | None
    minimo: Decimal
    estado: Literal["SUFICIENTE", "BAJO_MINIMO", "EXENTO", "SIN_DATOS"]


class ControlAnualRedenciones(CamelModel):
    anio: int
    fecha_contable: date
    cierre_ejercicio_anterior: date | None
    fecha_aprobacion_estados: date | None
    estados_aprobados: bool
    aplica_tope: bool | None
    capital_referencia: Decimal | None
    porcentaje: Decimal | None
    tope_anual: Decimal | None
    monto_asignado: Decimal
    monto_utilizado: Decimal
    saldo_restante: Decimal | None
    saldo_por_asignar: Decimal | None
    distribucion_por_agencia: list[DistribucionAgencia]
    bloqueos: list[BloqueoRedencion]
    capital_social: CapitalSocial | None = Field(
        default=None,
        description="Nulo si la entidad aún no tiene configurado el capital mínimo.",
    )


class ResumenCertificados(CamelModel):
    estado: str
    saldo_aportes: Decimal
    total_aportes_cliente: Decimal = Field(
        description="Aportes del cliente en todas sus cuentas; el tope se mide sobre este total."
    )
    minimo_primer_aporte: Decimal
    tope_individual: Decimal | None
    monto_adicional_permitido: Decimal | None
    tope_anual_consumido: Decimal
    liquidacion: Liquidacion | None
    bloqueos_redencion: list[BloqueoRedencion]


def fecha_contable(conn: Connection) -> date:
    return cast(date, obtener_fecha_contable_actual(conn)["fecha"])


def _porcentaje(conn: Connection, clave: str, fecha: date) -> Decimal:
    valor = general.valor(conn, clave, fecha)
    if not isinstance(valor, Decimal) or not CERO <= valor <= Decimal(100):
        raise problema(
            503, "PARAMETRO_INVALIDO", "El porcentaje de aportes no es válido."
        )
    return valor


def _capital_referencia(
    conn: Connection, fecha: date, cierre: tuple[int, int] | None
) -> Decimal | None:
    if cierre is None:
        inicio = fecha.replace(day=1)
        fin = fecha
    else:
        anio, mes = cierre
        inicio = date(anio, mes, 1)
        fin = date(anio, mes, monthrange(anio, mes)[1])
    vigente = repo.grupo_capital(conn, fecha, validar_imputacion=True)
    if vigente is None:
        return None
    grupo = (
        repo.grupo_capital(conn, fin, validar_imputacion=False) if cierre else vigente
    )
    if grupo is None:
        return None
    balance = libros.balance_comprobacion(conn, inicio, fin, None, 4)
    capital = next(
        (
            f["saldo_final"]
            for f in balance["cuentas"]
            if f["id_cuenta_contable"] == grupo
        ),
        CERO if cierre is None else None,
    )
    return capital if capital is not None and capital >= CERO else None


def _calcular_tope(capital: Decimal, porcentaje: Decimal) -> Decimal:
    return (capital * porcentaje / 100).quantize(CENTAVO, rounding=ROUND_DOWN)


def _tope(conn: Connection, fecha: date, *, anual: bool) -> Decimal | None:
    cierre = repo.cierre_anterior(conn, fecha, anual=anual)
    if anual and cierre is None:
        return None
    capital = _capital_referencia(conn, fecha, cierre)
    if capital is None:
        return None
    clave = (
        "CTA_REDENCION_TOPE_ANUAL_PORCENTAJE" if anual else "CTA_APORTE_TOPE_PORCENTAJE"
    )
    porcentaje = _porcentaje(conn, clave, fecha)
    if not anual:
        porcentaje = min(porcentaje, TOPE_INDIVIDUAL_MAXIMO)
    return _calcular_tope(capital, porcentaje)


def capital_social(conn: Connection, fecha: date) -> CapitalSocial | None:
    try:
        minimo = general.valor(conn, "CTA_CAPITAL_SOCIAL_MINIMO", fecha)
        exento = general.valor(conn, "CTA_CAPITAL_MINIMO_EXENTO", fecha)
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        return None
    if not isinstance(minimo, Decimal) or type(exento) is not bool:
        raise problema(
            503, "PARAMETRO_INVALIDO", "La configuración del capital no es válida."
        )
    capital = _capital_referencia(conn, fecha, None)
    if capital is None:
        return CapitalSocial(capital=None, minimo=minimo, estado="SIN_DATOS")
    if capital >= minimo:
        return CapitalSocial(capital=capital, minimo=minimo, estado="SUFICIENTE")
    if exento:
        return CapitalSocial(capital=capital, minimo=minimo, estado="EXENTO")
    log_evento(logger, "CTA_CAPITAL_BAJO_MINIMO", nivel=logging.WARNING)
    return CapitalSocial(capital=capital, minimo=minimo, estado="BAJO_MINIMO")


def motivo_aporte(total_cliente: Decimal) -> MotivoAporte:
    """Tabla 33 de la SEPS: NS si el cliente aún no tiene aportes, CA si los aumenta."""
    return "NS" if total_cliente <= CERO else "CA"


def _deudas(conn: Connection, cliente: int) -> Decimal:
    desembolsos = clientes_repo.desembolsos_para_cambio_estado(conn, cliente)
    ids = sorted(
        {d["id_solicitud"] for d in desembolsos if d["estado"] == "DESEMBOLSADO"}
    )
    return sum((clientes_service.deuda_credito(conn, id_) for id_ in ids), CERO)


def _exigir_cliente_sin_productos(conn: Connection, cliente: int, fecha: date) -> None:
    codigos = general.valor(conn, "CTA_SUBPRODUCTOS_REQUIEREN_CERTIFICADOS", fecha)
    if (
        not isinstance(codigos, list)
        or len(codigos) > 100
        or any(
            not isinstance(codigo, str)
            or not re.fullmatch(r"[A-Z0-9_-]{1,40}", codigo)
            or codigo == "APO001-STD"
            for codigo in codigos
        )
    ):
        raise problema(
            503,
            "PARAMETRO_INVALIDO",
            "La configuración de productos vinculados no es válida.",
        )
    if repo.producto_vinculado(conn, cliente, codigos):
        raise problema(
            409,
            "CLIENTE_CON_PRODUCTOS",
            "El cliente tiene un producto que exige certificados.",
        )


def resumen(conn: Connection, id_cuenta: int, agencia: str) -> ResumenCertificados:
    cuenta = repo.cuenta(conn, id_cuenta, agencia)
    fecha = fecha_contable(conn)
    tope = _tope(conn, fecha, anual=False)
    total = repo.total_aportes_cliente(conn, cuenta["IdCliente"])
    fila = repo.redencion(conn, id_cuenta)
    liquidacion = None
    bloqueos: list[BloqueoRedencion] = []
    if fila is None:
        bloqueos.append(
            BloqueoRedencion(
                codigo="REDENCION_NO_APROBADA",
                detalle="La cuenta no tiene una redención aprobada.",
            )
        )
    else:
        pendiente = fila["MontoNeto"] - fila["MontoPagado"]
        try:
            autorizado = _validar_pago(conn, cuenta, fila, fecha)[0]
        except HTTPException as exc:
            if exc.status_code not in (409, 503):
                raise
            bloqueos.append(_bloqueo(exc))
            autorizado = CERO
        liquidacion = Liquidacion(
            causa=fila["Causa"],
            monto_aportes=fila["MontoAportes"],
            monto_deudas=fila["MontoDeudas"],
            monto_neto=fila["MontoNeto"],
            monto_pagado=fila["MontoPagado"],
            monto_autorizado=autorizado,
            monto_en_cola=pendiente - autorizado,
            fecha_aprobacion=fila["FechaAprobacion"],
            requiere_compensacion=fila["MontoDeudas"] > CERO,
        )
    return ResumenCertificados(
        estado=cuenta["Estado"],
        saldo_aportes=cuenta["Saldo"],
        total_aportes_cliente=total,
        minimo_primer_aporte=cuenta["MontoAperturaAplicado"] or CERO,
        tope_individual=tope,
        monto_adicional_permitido=(
            None
            if tope is None
            else max(CERO, tope - total)
            if fila is None and cuenta["Estado"] in {"Activa", "PendienteDeposito"}
            else CERO
        ),
        tope_anual_consumido=repo.total_anual(conn, fecha.year, pagado=True),
        liquidacion=liquidacion,
        bloqueos_redencion=bloqueos,
    )


@dataclass(frozen=True)
class AporteValidado:
    cliente: int
    motivo: MotivoAporte


def validar_aporte(
    conn: Connection,
    id_cuenta: int,
    agencia: str,
    monto: Decimal,
    fecha: date,
) -> AporteValidado:
    """Bloquea al cliente y la cuenta hasta que el consumidor confirme aporte, asiento y
    auditoría. El tope suma todas las cuentas de certificados del cliente."""
    cuenta = repo.cuenta(conn, id_cuenta, agencia, bloquear_titular=True)
    if (
        not isinstance(monto, Decimal)
        or not monto.is_finite()
        or not CERO < monto <= Decimal("9999999999999999.99")
        or monto != monto.quantize(CENTAVO)
    ):
        raise problema(
            422,
            "MONTO_INVALIDO",
            "Indique un importe positivo con hasta dos decimales.",
        )
    if (
        cuenta["Estado"] not in {"Activa", "PendienteDeposito"}
        or cuenta["EstadoCliente"] != "Activo"
        or not cuenta["ProductoActivo"]
        or repo.redencion(conn, id_cuenta)
    ):
        raise problema(409, "CUENTA_SIN_APORTES", "La cuenta no admite aportes.")
    tope = _tope(conn, fecha, anual=False)
    if tope is None:
        raise problema(
            409,
            "CAPITAL_SOCIAL_NO_DISPONIBLE",
            "No se puede verificar el capital social al cierre.",
        )
    total = repo.total_aportes_cliente(conn, cuenta["IdCliente"])
    disponible = max(CERO, tope - total)
    if monto > disponible:
        raise problema(
            422,
            "TOPE_APORTES_EXCEDIDO",
            "El aporte supera el tope individual.",
            bloqueos=[f"Monto permitido: USD {disponible:.2f}"],
        )
    if (
        cuenta["Estado"] == "PendienteDeposito"
        and monto < cuenta["MontoAperturaAplicado"]
    ):
        raise problema(
            422, "MONTO_BAJO_APERTURA", "El primer aporte no alcanza el mínimo."
        )
    return AporteValidado(cuenta["IdCliente"], motivo_aporte(total))


def preparar_aporte(
    conn: Connection,
    id_cuenta: int,
    agencia: str,
    monto: Decimal,
    fecha: date,
    *,
    usuario: Usuario,
    actor: int,
    ip: str,
) -> AporteValidado:
    """Contrato de Cuentas para E7-10. El productor confirma el movimiento y el asiento."""
    if not conn.in_transaction():
        raise RuntimeError("El aporte requiere la transacción monetaria activa.")
    from app.modules.cuentas.service import activar_si_corresponde

    try:
        validado = validar_aporte(conn, id_cuenta, agencia, monto, fecha)
    except HTTPException as error:
        if (
            isinstance(error.detail, dict)
            and error.detail.get("code") == "TOPE_APORTES_EXCEDIDO"
        ):
            audit.registrar(
                audit.EventoAuditoria(
                    accion="APO_APORTE_RECHAZADO_TOPE",
                    tabla="Cuentas.Cuenta",
                    id_registro=str(id_cuenta),
                    resultado="Fallido",
                    usuario=actor,
                    ip=ip,
                    agencia=agencia,
                    sujeto=usuario.id_usuario,
                    sesion=usuario.id_sesion,
                    descripcion="Aporte rechazado por exceder el tope individual.",
                )
            )
        raise
    activar_si_corresponde(conn, id_cuenta, monto, actor)
    return validado


def _validar_redencion(
    conn: Connection,
    objetivo: Objetivo,
    fecha: date,
    causa: Causa | None = None,
) -> tuple[dict[str, Any], Decimal]:
    cuenta = repo.cuenta(
        conn, int(objetivo.id), objetivo.agencia or "", bloquear_titular=True
    )
    _exigir_cliente_sin_productos(conn, cuenta["IdCliente"], fecha)
    if (
        cuenta["Estado"] not in {"Activa", "Inactiva", "Bloqueada"}
        or cuenta["Saldo"] <= CERO
    ):
        raise problema(
            409, "CUENTA_SIN_APORTES", "La cuenta no tiene aportes liquidables."
        )
    if cuenta["SaldoRetenido"] != CERO or repo.retenciones_activas(
        conn, cuenta["IdCuenta"]
    ):
        raise problema(
            409, "CUENTA_CON_RETENCIONES_ACTIVAS", "La cuenta tiene saldo retenido."
        )
    if repo.redencion(conn, cuenta["IdCuenta"]):
        raise problema(
            409, "REDENCION_YA_APROBADA", "La cuenta ya tiene una liquidación aprobada."
        )
    if causa == "Fallecimiento" and cuenta["TipoCliente"] != "Natural":
        raise problema(
            422, "CAUSA_INCOMPATIBLE", "El fallecimiento aplica a personas naturales."
        )
    if causa == "PerdidaPersonalidad" and cuenta["TipoCliente"] != "Juridico":
        raise problema(
            422,
            "CAUSA_INCOMPATIBLE",
            "La pérdida de personalidad aplica a personas jurídicas.",
        )
    return cuenta, _deudas(conn, cuenta["IdCliente"])


def _version(cuenta: dict[str, Any], deuda: Decimal) -> str:
    return f"{cuenta['Estado']}:{cuenta['Saldo']}:{deuda}"


def _contenido(contenido: dict[str, Any]) -> SolicitarLiquidacion:
    try:
        return SolicitarLiquidacion.model_validate(contenido)
    except ValidationError:
        raise problema(
            422, "CONTENIDO_INVALIDO", "Seleccione una causa de liquidación válida."
        ) from None


class AprobarLiquidacion:
    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        return _version(*_validar_redencion(conn, objetivo, fecha_contable(conn)))

    def preparar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        hoy: date,
    ) -> Plan:
        datos = _contenido(contenido)
        cuenta, deuda = _validar_redencion(
            conn, objetivo, fecha_contable(conn), datos.causa
        )
        return Plan(
            datos.model_dump(mode="json"),
            {"saldoAportes": str(cuenta["Saldo"])},
            {
                "causa": datos.causa,
                "montoDeudas": str(deuda),
                "montoNeto": str(max(CERO, cuenta["Saldo"] - deuda)),
            },
            _version(cuenta, deuda),
        )

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        datos = _contenido(contenido)
        fecha = fecha_contable(conn)
        cuenta, deuda = _validar_redencion(conn, objetivo, fecha, datos.causa)
        repo.guardar_redencion(
            conn,
            cuenta["IdCuenta"],
            id_solicitud,
            datos.causa,
            cuenta["Saldo"],
            deuda,
            fecha,
        )


def registrar_asamblea(
    conn: Connection,
    datos: RegistrarAsamblea,
    actor: int,
    fecha: date,
) -> bool:
    if (
        not datos.anio_ejercicio < datos.fecha_aprobacion.year
        or datos.fecha_aprobacion > fecha
    ):
        raise problema(
            422,
            "FECHA_ASAMBLEA_INVALIDA",
            "La fecha debe ser posterior al ejercicio y no futura.",
        )
    repo.bloquear_anio(conn, datos.anio_ejercicio + 1)
    anterior = repo.fecha_asamblea(conn, datos.anio_ejercicio)
    if anterior == datos.fecha_aprobacion:
        return False
    if anterior is not None:
        raise problema(
            409, "ESTADOS_YA_APROBADOS", "El ejercicio ya tiene una fecha registrada."
        )
    repo.guardar_asamblea(conn, datos.anio_ejercicio, datos.fecha_aprobacion, actor)
    return True


def _exigir_asamblea(conn: Connection, fecha: date) -> None:
    asamblea = repo.fecha_asamblea(conn, fecha.year - 1)
    if asamblea is None or asamblea > fecha:
        raise problema(
            409,
            "BALANCES_NO_APROBADOS",
            "Registre la aprobación de estados por la asamblea.",
        )


def _aplica_tope_anual(conn: Connection, fecha: date) -> bool:
    activo = general.valor(conn, "CTA_REDENCION_TOPE_ACTIVO", fecha)
    if type(activo) is not bool:
        raise problema(
            503, "PARAMETRO_INVALIDO", "La configuración del tope anual no es válida."
        )
    return activo


def _tope_anual_vigente(conn: Connection, fecha: date) -> Decimal | None:
    if not _aplica_tope_anual(conn, fecha):
        return None
    tope = _tope(conn, fecha, anual=True)
    if tope is None:
        raise problema(
            409,
            "CAPITAL_SOCIAL_NO_DISPONIBLE",
            "No se puede verificar el cierre del año anterior.",
        )
    return tope


def _bloqueo(exc: HTTPException) -> BloqueoRedencion:
    match exc.detail:
        case {"code": str(codigo), "message": str(mensaje)}:
            return BloqueoRedencion(codigo=codigo, detalle=mensaje)
        case detalle:
            return BloqueoRedencion(
                codigo=f"HTTP_{exc.status_code}", detalle=str(detalle)
            )


def control_anual(conn: Connection, fecha: date) -> ControlAnualRedenciones:
    cierre = repo.cierre_anterior(conn, fecha, anual=True)
    asamblea = repo.fecha_asamblea(conn, fecha.year - 1)
    aprobado = asamblea is not None and asamblea <= fecha
    bloqueos = []
    if not aprobado:
        bloqueos.append(
            BloqueoRedencion(
                codigo="BALANCES_NO_APROBADOS",
                detalle="Registre la aprobación de estados por la asamblea.",
            )
        )
    aplica = porcentaje = None
    try:
        aplica = _aplica_tope_anual(conn, fecha)
        porcentaje = _porcentaje(conn, "CTA_REDENCION_TOPE_ANUAL_PORCENTAJE", fecha)
    except HTTPException as exc:
        if exc.status_code != 503:
            raise
        if aplica is not False:
            bloqueos.append(_bloqueo(exc))
    capital = _capital_referencia(conn, fecha, cierre) if cierre else None
    if aplica and capital is None:
        bloqueos.append(
            BloqueoRedencion(
                codigo="CAPITAL_SOCIAL_NO_DISPONIBLE",
                detalle="No se puede verificar el capital al cierre del ejercicio anterior.",
            )
        )
    tope = (
        _calcular_tope(capital, porcentaje)
        if aplica and capital is not None and porcentaje is not None
        else None
    )
    distribucion = [
        DistribucionAgencia(**fila)
        for fila in repo.distribucion_anual(conn, fecha.year)
    ]
    asignado = sum((fila.asignado for fila in distribucion), CERO)
    pagado = sum((fila.pagado for fila in distribucion), CERO)
    if tope is not None and pagado >= tope:
        bloqueos.append(
            BloqueoRedencion(
                codigo="TOPE_ANUAL_AGOTADO",
                detalle="Se agot? el tope anual de redenciones.",
            )
        )
    return ControlAnualRedenciones(
        anio=fecha.year,
        fecha_contable=fecha,
        cierre_ejercicio_anterior=date(cierre[0], 12, 31) if cierre else None,
        fecha_aprobacion_estados=asamblea,
        estados_aprobados=aprobado,
        aplica_tope=aplica,
        capital_referencia=capital,
        porcentaje=porcentaje,
        tope_anual=tope,
        monto_asignado=asignado,
        monto_utilizado=pagado,
        saldo_restante=max(CERO, tope - pagado) if tope is not None else None,
        saldo_por_asignar=max(CERO, tope - asignado) if tope is not None else None,
        distribucion_por_agencia=distribucion,
        bloqueos=bloqueos,
        capital_social=capital_social(conn, fecha),
    )


def asignar_redenciones(conn: Connection, fecha: date) -> AsignacionAnual:
    repo.bloquear_anio(conn, fecha.year)
    _exigir_asamblea(conn, fecha)
    filas = repo.asignaciones_pendientes(conn, fecha.year, fecha)
    if len(filas) > 10000:
        raise problema(
            409, "LOTE_REDENCIONES_EXCEDIDO", "El lote supera el máximo de solicitudes."
        )
    if not filas:
        return AsignacionAnual(anio=fecha.year, solicitudes=0, asignado=CERO)
    tope = _tope_anual_vigente(conn, fecha)
    propuestas = [
        SolicitudRedencion(f["IdRedencion"], "RetiroVoluntario", f["Pendiente"])
        for f in filas
    ]
    if tope is not None:
        resultado = asignar_tope_anual(
            propuestas, max(CERO, tope - repo.total_anual(conn, fecha.year))
        )
        montos = [(a.id_solicitud, a.monto_pagado) for a in resultado]
    else:
        montos = [(p.id_solicitud, p.monto_neto) for p in propuestas]
    repo.guardar_asignaciones(
        conn,
        [
            {"redencion": id_, "anio": fecha.year, "monto": monto}
            for id_, monto in montos
        ],
    )
    return AsignacionAnual(
        anio=fecha.year,
        solicitudes=len(montos),
        asignado=sum((m for _, m in montos), CERO),
    )


@dataclass(frozen=True)
class PagoRedencion:
    redencion: int
    cuenta: int
    cliente: int
    subproducto: int
    anio: int
    sujeto_a_tope: bool
    monto: Decimal


def _validar_pago(
    conn: Connection, cuenta: dict[str, Any], fila: dict[str, Any], fecha: date
) -> tuple[Decimal, bool, Decimal | None]:
    if fila["Causa"] == "RetiroVoluntario":
        _exigir_asamblea(conn, fecha)
    _exigir_cliente_sin_productos(conn, cuenta["IdCliente"], fecha)
    if fila["MontoDeudas"] > CERO or _deudas(conn, cuenta["IdCliente"]) > CERO:
        raise problema(
            409,
            "COMPENSACION_NO_DISPONIBLE",
            "La redención requiere compensar una deuda.",
        )
    monto = fila["MontoNeto"] - fila["MontoPagado"]
    voluntario = fila["Causa"] == "RetiroVoluntario"
    tope = None
    if voluntario:
        tope = _tope_anual_vigente(conn, fecha)
        if tope is not None:
            monto = min(
                monto,
                repo.disponible_redencion(conn, fila["IdRedencion"], fecha.year),
                max(CERO, tope - repo.total_anual(conn, fecha.year, pagado=True)),
            )
    if monto <= CERO:
        raise problema(
            409,
            "REDENCION_SIN_MONTO_AUTORIZADO",
            "La redención no tiene un importe autorizado por pagar.",
        )
    if (
        cuenta["SaldoRetenido"] != CERO
        or repo.retenciones_activas(conn, cuenta["IdCuenta"])
        or cuenta["Saldo"] < monto
        or cuenta["Estado"] not in {"Activa", "Inactiva"}
        or cuenta["EstadoCliente"] == "Bloqueado"
    ):
        raise problema(
            409, "REDENCION_DESACTUALIZADA", "La cuenta cambió desde la aprobación."
        )
    return monto, voluntario, tope


def preparar_pago(
    conn: Connection, id_cuenta: int, agencia: str, fecha: date
) -> PagoRedencion:
    """Reserva los bloqueos de pago hasta que el movimiento y su asiento se confirmen."""
    if not conn.in_transaction():
        raise RuntimeError("La redención requiere la transacción monetaria activa.")
    repo.bloquear_anio(conn, fecha.year)
    cuenta = repo.cuenta(conn, id_cuenta, agencia, bloquear_titular=True)
    fila = repo.redencion(conn, id_cuenta)
    if fila is None:
        raise problema(
            409, "REDENCION_NO_APROBADA", "La cuenta no tiene una redención aprobada."
        )
    monto, voluntario, tope = _validar_pago(conn, cuenta, fila, fecha)
    if voluntario and tope is None:
        repo.ampliar_asignacion(conn, fila["IdRedencion"], fecha.year, monto)
    return PagoRedencion(
        fila["IdRedencion"],
        id_cuenta,
        cuenta["IdCliente"],
        cuenta["IdSubProducto"],
        fecha.year,
        voluntario,
        monto,
    )


def confirmar_pago(conn: Connection, pago: PagoRedencion, id_transaccion: int) -> None:
    """El consumidor llama después de registrar el movimiento y el asiento en la misma transacción."""
    if not conn.in_transaction():
        raise RuntimeError("La redención requiere la transacción monetaria activa.")
    repo.registrar_pago(
        conn,
        pago.redencion,
        id_transaccion,
        pago.monto,
        pago.anio,
        sujeto_a_tope=pago.sujeto_a_tope,
    )
    fila = repo.redencion(conn, pago.cuenta)
    if fila is not None and fila["MontoPagado"] >= fila["MontoNeto"]:
        libro.redimir(conn, pago.cuenta, fila["Causa"], id_transaccion)


OPERACION = Operacion(
    CODIGO,
    TIPO,
    "cooperativa",
    ROLES,
    "cuentas:aprobar",
    AprobarLiquidacion(),
    tabla_auditada="Cuentas.Cuenta",
    evento_ejecucion="APO_LIQUIDACION",
    solicitud_directa=False,
)
