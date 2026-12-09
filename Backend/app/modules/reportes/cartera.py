"""CRE-01: cartera a un cierre diario, con totales conciliados por auxiliar."""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, bindparam, text

from app.core.api.errors import problema
from app.core.security.auth import Usuario
from app.modules.auth.agencias import es_matriz_activa
from app.modules.creditos.cartera_devengo import _cartera_origen
from app.modules.creditos.devengo_cierre import cartera_al_corte
from app.modules.reportes.definicion import Columna, Definicion, Filtro, registrar

_ESTADOS = {
    "POR_VENCER": "Por vencer",
    "VENCIDA": "Vencida",
    "NO_DEVENGA": "No devenga",
}


def _agencias(usuario: Usuario, pedida: str | None) -> tuple[str, ...] | None:
    activa = usuario.agencia()
    propias = usuario.agencias_permitidas()
    if "ASESOR" in usuario.roles:
        if activa is None or activa not in propias:
            raise problema(403, "AGENCIA_REQUERIDA", "Seleccione su agencia activa.")
        propias = (activa,)
    elif activa and es_matriz_activa(activa):
        return (pedida,) if pedida else None
    if not propias or (pedida and pedida not in propias):
        raise problema(
            403, "AGENCIA_NO_AUTORIZADA", "El reporte no admite esa agencia."
        )
    return (pedida,) if pedida else propias


def _conflicto():
    return problema(
        409,
        "CARTERA_NO_CONCILIADA",
        "Los saldos de cartera por auxiliar requieren conciliación para este corte.",
    )


def _mayor(
    conn: Connection, fecha: date, agencias: tuple[str, ...] | None
) -> tuple[dict[int, str], dict[tuple[str, int], Decimal]]:
    claves = conn.execute(
        text("""
        SELECT DISTINCT cp.IdCuentaContable,cl.Situacion
        FROM Contabilidad.CuentaProducto cp
        JOIN Contabilidad.ClaseCuentaProducto cl ON cl.IdClase=cp.IdClase
        WHERE cl.CodigoRol='CARTERA' AND cp.VigenciaDesde<=:fecha
    """),
        {"fecha": fecha},
    )
    estados: dict[int, str] = {}
    for id_cuenta, situacion in claves:
        if (
            situacion not in _ESTADOS
            or estados.setdefault(id_cuenta, situacion) != situacion
        ):
            raise _conflicto()
    filas = conn.execute(
        text("""
        SELECT RTRIM(m.IdAgencia),m.IdCuentaContable,
               SUM(CASE WHEN m.TipoMovimiento='DEBITO' THEN m.Monto ELSE -m.Monto END)
        FROM Contabilidad.MovimientosContables m
        JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
        JOIN Contabilidad.FechaContable f ON f.IdFechaContable=a.IdFechaContable
        WHERE f.Fecha<=:fecha AND a.Estado IN ('CONTABILIZADO','REVERSADO')
          AND m.IdCuentaContable IN :cuentas
          AND (:todas=1 OR m.IdAgencia IN :agencias)
        GROUP BY RTRIM(m.IdAgencia),m.IdCuentaContable
    """).bindparams(
            bindparam("cuentas", expanding=True), bindparam("agencias", expanding=True)
        ),
        {
            "fecha": fecha,
            "cuentas": tuple(estados),
            "todas": int(agencias is None),
            "agencias": agencias or (),
        },
    )
    return estados, {
        (agencia, cuenta): saldo for agencia, cuenta, saldo in filas if saldo
    }


def _agrupar(filas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    totales: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    for fila in filas:
        totales[fila["agencia"], fila["estado"]] += fila["capital"]
    return filas + [
        {
            "agencia": agencia,
            "estado": estado,
            "tipo_fila": "Subtotal",
            "credito": None,
            "asesor": None,
            "dias_mora": None,
            "capital": None,
            "subtotal": subtotal,
        }
        for (agencia, estado), subtotal in sorted(totales.items())
    ]


def listar(
    conn: Connection, filtros: dict[str, Any], usuario: Usuario
) -> list[dict[str, Any]]:
    fecha = filtros["corte"]
    agencias = _agencias(usuario, filtros.get("agencia"))
    if (
        conn.execute(
            text("""
        SELECT 1 FROM Contabilidad.FechaContable f
        JOIN Contabilidad.CierreDiario c ON f.IdFechaContable=c.IdFechaContable
        WHERE f.Fecha=:fecha AND c.Estado='CERRADO'
    """),
            {"fecha": fecha},
        ).scalar_one_or_none()
        is None
    ):
        raise problema(409, "CORTE_NO_CERRADO", "Elija un día contable cerrado.")
    desde, hasta = filtros.get("mora_desde") or 0, filtros.get("mora_hasta")
    if desde < 0 or (hasta is not None and hasta < desde):
        raise problema(422, "RANGO_MORA_INVALIDO", "Revise el rango de días de mora.")

    estados, mayor = _mayor(conn, fecha, agencias)
    atribuidos: dict[tuple[str, int], Decimal] = defaultdict(Decimal)
    detalle = []
    for credito in cartera_al_corte(conn, fecha, agencias=agencias):
        saldos = _cartera_origen(conn, credito.IdCredito, fecha)
        if credito.Capital != sum(saldos.values(), Decimal(0)) or any(
            k not in estados for k in saldos
        ):
            raise _conflicto()
        dias = (fecha - credito.VencidaDesde).days if credito.VencidaDesde else 0
        por_estado: dict[str, Decimal] = defaultdict(Decimal)
        for cuenta, saldo in saldos.items():
            atribuidos[credito.Agencia, cuenta] += saldo
            por_estado[_ESTADOS[estados[cuenta]]] += saldo
        if dias < desde or (hasta is not None and dias > hasta):
            continue
        if filtros.get("asesor") is not None and filtros["asesor"] != credito.IdAsesor:
            continue
        for estado, capital in sorted(por_estado.items()):
            if filtros.get("estado") and filtros["estado"] != estado:
                continue
            detalle.append(
                {
                    "agencia": credito.Agencia,
                    "estado": estado,
                    "tipo_fila": "Crédito",
                    "credito": str(credito.NumeroCredito),
                    "asesor": credito.IdAsesor,
                    "dias_mora": dias,
                    "capital": capital,
                    "subtotal": None,
                }
            )
    if mayor != dict(atribuidos):
        raise _conflicto()
    return _agrupar(detalle)


registrar(
    Definicion(
        codigo="CRE-01",
        base="cooperativa",
        sql="",
        fuente=listar,
        permiso_exportacion="cre-exportar",
        columna_agencia="agencia",
        orden=("agencia", "estado", "tipo_fila", "credito"),
        columnas=(
            Columna("agencia", "Agencia", "texto"),
            Columna("estado", "Estado contable", "texto"),
            Columna("tipo_fila", "Detalle", "texto"),
            Columna("credito", "Crédito", "texto"),
            Columna("asesor", "Asesor", "numero"),
            Columna("dias_mora", "Días de mora", "numero"),
            Columna("capital", "Capital pendiente", "numero", total=True),
            Columna("subtotal", "Subtotal por agencia y estado", "numero"),
        ),
        filtros=(
            Filtro("corte", "Fecha contable cerrada", "fecha", obligatorio=True),
            Filtro("agencia", "Agencia", "texto"),
            Filtro(
                "estado", "Estado contable", "opcion", opciones=tuple(_ESTADOS.values())
            ),
            Filtro("asesor", "Identificador del asesor", "entero", identificador=True),
            Filtro("mora_desde", "Días de mora desde", "entero"),
            Filtro("mora_hasta", "Días de mora hasta", "entero"),
        ),
    )
)
