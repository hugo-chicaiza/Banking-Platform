"""Débito y compensación con primitivas de E7-01 y el motor AC-01."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from secrets import token_hex
from typing import Any

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.modules.aprobaciones.identidad import Actor
from app.modules.clientes.documentos_identidad import validar as validar_documento
from app.modules.contabilidad import repository as contabilidad
from app.modules.contabilidad.asientos import (
    ErrorContable,
    OperacionContable,
    generar_asiento,
    resolver_lineas,
)
from app.modules.contabilidad.cierre_diario_repository import bloquear_dia
from app.modules.contabilidad.cuentas_producto import cuenta_contable
from app.modules.cuentas.repository import limite_institucional
from app.modules.interbancarias import auxiliar
from app.modules.interbancarias.configuracion import (
    SALIDA,
    Configuracion,
    incompleta,
    verificar_alta,
)
from app.modules.interbancarias.contratos import AltaOrden
from app.modules.organizacion import actividades
from app.modules.transacciones import nucleo, repository
from app.modules.transacciones.catalogo_operacion import pais_agencia
from app.modules.transacciones.contabilidad_ventanilla import (
    ConfiguracionCanal,
    configuracion_canal,
)
from app.modules.transacciones.numeracion import (
    bloquear_numeracion,
    numerar_transaccion,
)


@dataclass(frozen=True)
class FechaOperacion:
    ahora: datetime
    id_dia: int
    fecha: date


@dataclass(frozen=True)
class Debito:
    fecha: FechaOperacion
    alta: Configuracion
    reintegro: Configuracion
    capital: int
    lineas_reintegro: list[list[str]]
    requiere_aprobacion: bool


@dataclass(frozen=True)
class ContextoRegistro:
    catalogo: ConfiguracionCanal
    pais: str


def contexto_registro(
    conn: Connection, cfg: Configuracion, agencia: str, *, reverso: bool = False
) -> ContextoRegistro:
    return ContextoRegistro(
        configuracion_canal(
            conn, cfg.tipo, cfg.id_canal, cfg.canal, sin_jornada=True, reverso=reverso
        ),
        pais_agencia(conn, agencia),
    )


def fecha_operacion(conn: Connection) -> FechaOperacion:
    ahora = nucleo.reloj(conn)
    id_dia = nucleo.fijar_fecha_contable(conn, ahora)
    dia = contabilidad.obtener_por_id(conn, id_dia)
    if dia is None or not contabilidad.periodo_abierto(conn, dia["fecha"]):
        raise problema(
            409, "PERIODO_CONTABLE_NO_ABIERTO", "El período contable no está abierto."
        )
    if bloquear_dia(conn, id_dia) is not None:
        raise problema(409, "DIA_CERRADO", "El día contable está cerrado o en cierre.")
    return FechaOperacion(ahora, id_dia, dia["fecha"])


def _lineas(
    conn: Connection,
    cfg: Configuracion,
    fecha: date,
    monto: Decimal,
    capital: int | None,
):
    plantilla = contabilidad.obtener_plantilla(conn, cfg.plantilla, fecha)
    if plantilla is None:
        raise incompleta()
    try:
        return resolver_lineas(
            contabilidad.obtener_lineas_plantilla(
                conn, plantilla["IdPlantillaAsiento"], para_imputacion=True
            ),
            {"PRINCIPAL": monto},
            conn=conn,
            cuentas_por_rol={}
            if capital is None
            else {("PRODUCTO", "CAPITAL"): capital},
        )
    except ErrorContable:
        raise incompleta() from None


def _firma(lineas, invertir=False) -> list[list[str]]:
    inverso = {"DEBITO": "CREDITO", "CREDITO": "DEBITO"}
    return sorted(
        [
            str(l["cuenta"]),
            inverso[l["lado"]] if invertir else l["lado"],
            f"{l['monto']:.2f}",
        ]
        for l in lineas
    )


def verificar_asiento(
    conn: Connection,
    asiento: int,
    tx: int,
    agencia: str,
    fecha: int,
    firma: list[list[str]],
    *,
    invertir: bool = False,
) -> None:
    lineas = conn.execute(
        text("""
        SELECT m.IdCuentaContable AS cuenta,m.TipoMovimiento AS lado,m.Monto AS monto
        FROM Contabilidad.MovimientosContables m
        JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
        WHERE m.IdAsientoContable=:asiento AND m.IdTransaccion=:tx AND m.IdAgencia=:agencia
          AND a.IdFechaContable=:fecha AND a.Estado='CONTABILIZADO'
        """),
        {"asiento": asiento, "tx": tx, "agencia": agencia, "fecha": fecha},
    ).mappings()
    if _firma(lineas, invertir=invertir) != firma:
        raise incompleta()


def preparar_debito(
    conn: Connection, actor: Actor, agencia: str, datos: AltaOrden
) -> Debito:
    fecha = fecha_operacion(conn)
    cfg = verificar_alta(
        conn,
        actor.organizacion,
        agencia,
        fecha.fecha,
        SALIDA,
        fecha_bandera=fecha.ahora.date(),
    )
    alta, reintegro = cfg["I01"], cfg["I03"]
    # El autorizador exime del umbral al canal SIS. Esta salida usa un canal operativo.
    if alta.canal == "SIS":
        raise incompleta()
    if not conn.scalar(
        text("""
        SELECT IdInstitucion FROM Catalogo.InstitucionFinanciera WITH (HOLDLOCK)
        WHERE IdInstitucion=:id AND Activa=1
    """),
        {"id": datos.id_institucion},
    ):
        raise problema(
            422, "INSTITUCION_NO_DISPONIBLE", "La institución no está disponible."
        )
    if not validar_documento(conn, datos.documento_beneficiario)["Activo"]:
        raise problema(422, "DOCUMENTO_INVALIDO", "El tipo de documento está inactivo.")
    cuenta = repository.obtener_cuenta(conn, datos.id_cuenta_origen)
    if cuenta is None or cuenta["IdAgencia"] != agencia:
        raise problema(
            404, "CUENTA_NO_ENCONTRADA", "La cuenta no pertenece a esta agencia."
        )
    nucleo.verificar_operable(conn, datos.id_cuenta_origen, "D", alta.canal)
    actividades.verificar(
        conn,
        agencia,
        alta.tipo,
        lambda: actividades.subproducto_de_cuenta(conn, datos.id_cuenta_origen),
    )
    tipo = nucleo.tipo_configurado(conn, alta.tipo)
    abono = nucleo.tipo_configurado(conn, reintegro.tipo)
    if (
        tipo["Naturaleza"] != "D"
        or not tipo["AfectaSaldo"]
        or abono["Naturaleza"] != "C"
        or not abono["AfectaSaldo"]
    ):
        raise incompleta()
    grupos = nucleo.grupos_limite(actor.roles)
    regla = limite_institucional(
        conn, alta.id_canal, fecha.fecha, tipo=alta.tipo, grupo=grupos, agencia=agencia
    )
    if regla is None or regla["MontoRequiereAprobacion"] is None:
        raise incompleta()
    autorizacion, _ = nucleo.autorizar(
        conn,
        alta.tipo,
        alta.id_canal,
        datos.id_cuenta_origen,
        datos.monto,
        fecha.ahora,
        capas=repository.CapasAutorizacion(fecha.id_dia, True, grupos, agencia),
    )
    codigo = str(autorizacion["CodigoRespuesta"]).strip()
    if codigo != "00":
        motivos = {
            "51": "FONDOS_INSUFICIENTES",
            "61": "LIMITE_EXCEDIDO",
            "05": "CUENTA_NO_ACTIVA",
        }
        raise problema(
            422,
            motivos.get(codigo, "OPERACION_RECHAZADA"),
            "El autorizador rechazó la operación interbancaria.",
        )
    # Pendiente decidir la política comercial y el reintegro de comisiones e impuesto.
    if Decimal(str(autorizacion["Comision"] or 0)) != 0:
        raise incompleta()
    if (
        datos.monto >= regla["MontoRequiereAprobacion"]
        and not autorizacion["RequiereAprobacion"]
    ):
        raise incompleta()
    sub = conn.scalar(
        text("SELECT IdSubProducto FROM Cuentas.Cuenta WHERE IdCuenta=:id"),
        {"id": datos.id_cuenta_origen},
    )
    capital = cuenta_contable(conn, sub, "CAPITAL", fecha.fecha)
    lineas_alta = _lineas(conn, alta, fecha.fecha, datos.monto, capital)
    if auxiliar.instalada(conn):
        from app.modules.interbancarias.lotes import cortes

        cortes(conn, fecha.ahora.date(), agencia)
        id_aux = auxiliar.cuenta(conn, actor.organizacion, agencia, fecha.fecha)
        if id_aux is None or (
            auxiliar.neto(lineas_alta, id_aux) != datos.monto
            or auxiliar.neto(
                _lineas(conn, cfg["I02"], fecha.fecha, datos.monto, None), id_aux
            )
            != -datos.monto
        ):
            raise incompleta()
    salida = _firma(lineas_alta, invertir=True)
    if salida != _firma(_lineas(conn, reintegro, fecha.fecha, datos.monto, capital)):
        raise incompleta()
    return Debito(
        fecha,
        alta,
        reintegro,
        capital,
        salida,
        bool(autorizacion["RequiereAprobacion"]),
    )


def registrar(
    conn: Connection,
    *,
    cfg: Configuracion,
    fecha: FechaOperacion,
    agencia: str,
    cuenta: int,
    monto: Decimal,
    id_actor: int,
    capital: int,
    evento: str,
    naturaleza: str,
    original: int | None = None,
    solicitud: int | None = None,
    contexto: ContextoRegistro | None = None,
) -> tuple[int, int]:
    if contexto is None:
        contexto = contexto_registro(conn, cfg, agencia, reverso=original is not None)
        if not bloquear_numeracion(conn):
            raise problema(
                503, "NUMERACION_NO_DISPONIBLE", "La numeración está ocupada."
            )
    catalogo, pais = contexto.catalogo, contexto.pais
    n = numerar_transaccion(conn, fecha.ahora, catalogo.prefijo, catalogo.procesamiento)
    resultados: dict[str, int] = {}

    def insertar() -> tuple[int, int]:
        id_tx = repository.insertar_transaccion(
            conn,
            {
                "numero_comprobante": n.numero_comprobante,
                "secuencial": n.secuencial,
                "registro_unico": token_hex(6).upper(),
                "numero_autorizacion": n.numero_autorizacion,
                "mti": "0200",
                "codigo_procesamiento": n.codigo_procesamiento,
                "stan": n.stan,
                "rrn": n.rrn,
                "tipo_operacion": "Normal",
                "tipo_transaccion": cfg.tipo,
                "id_cuenta": cuenta,
                "id_cuenta_destino": None,
                "id_canal": cfg.id_canal,
                "id_agencia": agencia,
                "id_jornada": None,
                "id_relacionada": original,
                "monto": monto,
                "codigo_pais": pais,
                "fecha_hora": fecha.ahora,
                "codigo_respuesta": "00",
                "ip": None,
                "estado": "Completada",
                "creado_por": id_actor,
                "id_fecha_contable": fecha.id_dia,
            },
        )
        if solicitud is not None:
            repository.vincular_solicitud(conn, id_tx, solicitud)
        return id_tx, fecha.id_dia

    def contabilizar(datos) -> int:
        try:
            asiento = generar_asiento(
                conn,
                OperacionContable(
                    cfg.plantilla,
                    evento,
                    agencia,
                    fecha.id_dia,
                    id_actor,
                    fecha.ahora,
                    {"PRINCIPAL": monto},
                    datos.id_transaccion,
                    {("PRODUCTO", "CAPITAL"): capital},
                ),
            )
        except ErrorContable:
            raise incompleta() from None
        resultados["asiento"] = asiento
        return asiento

    id_tx = nucleo.registrar_operacion(
        conn,
        cfg.tipo,
        cfg.id_canal,
        cuenta,
        monto,
        nucleo.ContextoRegistro(
            deps=None,
            agencia=agencia,
            naturaleza=naturaleza,
            cobros=[],
            comision=Decimal(0),
            registrar=insertar,
            registrar_efectivo=lambda *_: None,
            finalizar=int,
            contabilizar=contabilizar,
        ),
    )
    return id_tx, resultados["asiento"]


def verificar_compensacion(
    conn: Connection,
    cfg: Configuracion,
    fecha: FechaOperacion,
    cuenta: int,
    monto: Decimal,
    capital: int,
    firma: list[list[str]],
    agencia: str,
) -> None:
    fila = repository.obtener_cuenta(conn, cuenta)
    if fila is None or fila["IdAgencia"] != agencia:
        raise problema(
            409,
            "REINTEGRO_CUENTA_NO_OPERABLE",
            "La cuenta de origen requiere resolución controlada.",
        )
    nucleo.verificar_operable(conn, cuenta, "C", cfg.canal)
    tipo: dict[str, Any] = nucleo.tipo_configurado(conn, cfg.tipo)
    if (
        tipo["Naturaleza"] != "C"
        or not tipo["AfectaSaldo"]
        or _firma(_lineas(conn, cfg, fecha.fecha, monto, capital)) != firma
    ):
        raise incompleta()
