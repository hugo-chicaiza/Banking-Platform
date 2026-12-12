"""Conciliación de solo lectura del corte E9-08 en una copia SQL Server aislada.

Desde Backend: python -m scripts.auditar_corte_e908 < manifiesto.json
CooperativaDB se configura mediante Settings. Usar un principal de solo lectura.
Usar una instantánea del corte con el esquema E9, sus vínculos y asientos aplicados.
El manifiesto restringido identifica fuente, corte y mapa autorizado. Cada entrada
requiere la solicitud, la transacción y los asientos de origen y reclasificación.
El reporte identifica créditos y debe conservarse fuera del repositorio público.
"""

import json
import sys
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveInt
from sqlalchemy import Connection, text

from app.core.config.settings import get_settings
from app.core.database.db import get_engine
from app.modules.contabilidad.cuentas_producto import cuenta_contable
from app.modules.contabilidad.repository import movimientos_asiento
from app.modules.creditos.cartera_devengo import _cartera_destino, _cartera_origen
from app.modules.creditos.devengo import BaseDevengo

REFERENCIA = {"1402": Decimal("8013.00"), "1404": Decimal("1494.06")}
Cartera = Literal["POR_VENCER", "VENCIDA", "NO_DEVENGA"]


class Banda(BaseModel):
    model_config = ConfigDict(extra="forbid")

    situacion: Cartera
    banda: Annotated[int, Field(ge=1, le=5)]
    auxiliar: Annotated[str, Field(pattern=r"^14\d{2,6}$")]
    capital: Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=2)]


class Referencia(BaseModel):
    model_config = ConfigDict(extra="forbid")

    solicitud: PositiveInt
    transaccion: PositiveInt
    asiento: PositiveInt
    reclasificacion: PositiveInt
    grupo: Literal["1402", "1404"]
    bandas: Annotated[list[Banda], Field(min_length=1)]


class Manifiesto(BaseModel):
    model_config = ConfigDict(extra="forbid")

    corte: date
    fuente: Annotated[str, Field(min_length=1)]
    mapa_autorizado: Annotated[str, Field(min_length=1)]
    creditos: Annotated[list[Referencia], Field(min_length=4, max_length=4)]


def comprobar(condicion: bool, detalle: str) -> None:
    if not condicion:
        raise ValueError(detalle)


def asiento(
    conn: Connection, identificador: int, corte: date
) -> dict[tuple[str, str], Decimal]:
    cabecera = conn.execute(
        text("""SELECT a.Estado,a.TotalDebito,a.TotalCredito,f.Fecha
          FROM Contabilidad.AsientoContable a JOIN Contabilidad.FechaContable f
          ON f.IdFechaContable=a.IdFechaContable WHERE a.IdAsientoContable=:id"""),
        {"id": identificador},
    ).one()
    totales: defaultdict[tuple[str, str], Decimal] = defaultdict(Decimal)
    for fila in movimientos_asiento(conn, identificador):
        totales[fila["tipo_movimiento"], fila["codigo_cuenta"]] += fila["monto"]
    debe = sum(v for (lado, _), v in totales.items() if lado == "DEBITO")
    haber = sum(v for (lado, _), v in totales.items() if lado == "CREDITO")
    comprobar(
        cabecera.Estado == "CONTABILIZADO"
        and cabecera.Fecha <= corte
        and debe == haber == cabecera.TotalDebito == cabecera.TotalCredito
        and debe > 0,
        f"Asiento fuera del corte o descuadrado: {identificador}",
    )
    return totales


def conciliar(conn: Connection, ref: Referencia, corte: date) -> dict:
    fila = conn.execute(
        text("""SELECT c.IdCredito,c.IdAgencia,c.IdSubProducto,c.Condicion,c.EstadoCartera,
          c.CapitalPendiente,c.TasaNominalAnual,c.MontoOriginal,d.IdDesembolso,d.MontoDesembolsado,
          d.IdTransaccionDesembolso, t.Monto AS MontoTransaccion, t.Estado AS EstadoTransaccion
          FROM Credito.CreditoSolicitud s JOIN Credito.Credito c ON c.IdSolicitud=s.IdSolicitud
          JOIN Credito.CreditoDesembolso d ON d.IdSolicitud=s.IdSolicitud AND d.IdCredito=c.IdCredito
          JOIN Transacciones.Transaccion t ON t.IdTransaccion=d.IdTransaccionDesembolso
          WHERE s.IdSolicitud=:id AND s.Estado='DESEMBOLSADA' AND d.Estado='DESEMBOLSADO'
            AND t.TipoTransaccion='Desembolso_Credito' AND t.IdCuenta=d.IdCuentaDesembolso
            AND c.IdCuentaDesembolso=d.IdCuentaDesembolso AND d.FechaDesembolso<DATEADD(day,1,:corte)
            AND (SELECT COUNT(*) FROM Credito.CreditoDesembolso x
                 WHERE x.IdSolicitud=s.IdSolicitud AND x.Estado='DESEMBOLSADO')=1
            AND (SELECT COUNT(*) FROM Credito.CreditoDesembolso x
                 WHERE x.IdTransaccionDesembolso=t.IdTransaccion)=1"""),
        {"id": ref.solicitud, "corte": corte},
    ).one()
    comprobar(
        fila.IdTransaccionDesembolso == ref.transaccion
        and fila.EstadoTransaccion == "Completada"
        and 0 < fila.MontoTransaccion <= fila.MontoDesembolsado == fila.MontoOriginal,
        f"Desembolso o transacción incompatibles en solicitud {ref.solicitud}",
    )
    cuotas = conn.execute(
        text("""SELECT COUNT(*),COUNT(CASE WHEN IdCredito=:credito THEN 1 END),
          SUM(CapitalOriginal-CapitalAbonado)
          FROM Credito.CreditoCuota WHERE IdSolicitud=:solicitud
          AND (VigenteDesde IS NULL OR VigenteDesde<=:corte)
          AND (ReemplazadaDesde IS NULL OR ReemplazadaDesde>:corte)"""),
        {"solicitud": ref.solicitud, "credito": fila.IdCredito, "corte": corte},
    ).one()
    comprobar(
        cuotas[0] == cuotas[1] and cuotas[0] > 0 and cuotas[2] == fila.CapitalPendiente,
        f"Cuotas o capital no conciliados en solicitud {ref.solicitud}",
    )
    vinculo = conn.execute(
        text("""SELECT COUNT(*) FROM Contabilidad.AsientoContable
          WHERE IdTransaccion=:tx AND IdAsientoContable=:asiento"""),
        {"tx": ref.transaccion, "asiento": ref.asiento},
    ).scalar_one()
    comprobar(
        vinculo == 1, f"Asiento original sin vínculo a la transacción {ref.transaccion}"
    )
    origen = asiento(conn, ref.asiento, corte)
    principal = sum(
        v if lado == "DEBITO" else -v
        for (lado, cuenta), v in origen.items()
        if cuenta.startswith(ref.grupo)
    )
    comprobar(
        principal == fila.MontoOriginal
        and all(c.startswith(ref.grupo) for _, c in origen if c.startswith("14")),
        f"Mayor de origen incompatible en solicitud {ref.solicitud}",
    )
    aprobadas = {}
    for banda in ref.bandas:
        id_cuenta = cuenta_contable(
            conn,
            fila.IdSubProducto,
            "CARTERA",
            corte,
            banda.situacion,
            fila.Condicion.upper(),
            banda.banda,
        )
        codigo = conn.execute(
            text(
                "SELECT CodigoCuenta FROM Contabilidad.CuentasContables WHERE IdCuentaContable=:id"
            ),
            {"id": id_cuenta},
        ).scalar_one()
        comprobar(
            codigo == banda.auxiliar and id_cuenta not in aprobadas,
            f"Mapa no vigente o auxiliar repetido en solicitud {ref.solicitud}",
        )
        aprobadas[id_cuenta] = banda.capital
    base = BaseDevengo(
        fila.IdCredito,
        fila.IdAgencia,
        fila.IdSubProducto,
        fila.Condicion.upper(),
        fila.CapitalPendiente,
        fila.TasaNominalAnual,
    )
    calculadas = _cartera_destino(
        conn, base, corte, fila.EstadoCartera in ("Vencida", "NoDevenga")
    )
    comprobar(
        aprobadas == calculadas and sum(aprobadas.values()) == fila.CapitalPendiente,
        f"Mapa o distribución por cuotas no concilian en solicitud {ref.solicitud}",
    )
    referencia_cartera = (
        conn.execute(
            text("""SELECT IdCredito FROM Credito.CreditoCarteraEvento
          WHERE IdAsientoCartera=:reclas"""),
            {"reclas": ref.reclasificacion},
        )
        .scalars()
        .all()
    )
    comprobar(
        referencia_cartera == [fila.IdCredito],
        f"Reclasificación sin atribución inequívoca al crédito {fila.IdCredito}",
    )
    reclas = asiento(conn, ref.reclasificacion, corte)
    comprobar(
        {cuenta: v for (lado, cuenta), v in reclas.items() if lado == "DEBITO"}
        == {b.auxiliar: b.capital for b in ref.bandas}
        and all(
            cuenta.startswith(ref.grupo) for lado, cuenta in reclas if lado == "CREDITO"
        )
        and _cartera_origen(conn, fila.IdCredito, corte) == aprobadas,
        f"El asiento de reclasificación o el mayor neto no reflejan el mapa de {ref.solicitud}",
    )
    return {
        "solicitud": ref.solicitud,
        "credito": fila.IdCredito,
        "desembolso": fila.IdDesembolso,
        "transaccion": ref.transaccion,
        "asiento": ref.asiento,
        "reclasificacion": ref.reclasificacion,
        "grupo": ref.grupo,
        "original": principal,
        "pendiente": fila.CapitalPendiente,
        "bandas": [b.model_dump(mode="json") for b in ref.bandas],
    }


def auditar(conn: Connection, manifiesto: Manifiesto, base_aislada: str) -> dict:
    identidad = conn.exec_driver_sql(
        "SELECT DB_NAME(),CONVERT(int,SERVERPROPERTY('EngineEdition'))"
    ).one()
    comprobar(
        base_aislada.startswith("CooperativaDB_E908_")
        and identidad == (base_aislada, 3),
        "Use una copia SQL Server aislada identificada como CooperativaDB_E908_…",
    )
    creditos = manifiesto.creditos
    comprobar(
        len({r.solicitud for r in creditos})
        == len({r.transaccion for r in creditos})
        == 4
        and len({a for r in creditos for a in (r.asiento, r.reclasificacion)}) == 8,
        "El manifiesto reutiliza una solicitud, transacción o asiento",
    )
    filas = [conciliar(conn, ref, manifiesto.corte) for ref in creditos]
    por_grupo = {
        grupo: sum(f["original"] for f in filas if f["grupo"] == grupo)
        for grupo in REFERENCIA
    }
    return {
        "fuente": manifiesto.fuente,
        "corte": manifiesto.corte,
        "mapa_autorizado": manifiesto.mapa_autorizado,
        "creditos": filas,
        "mayor_por_grupo": por_grupo,
        "referencia": REFERENCIA,
        "diferencias_por_grupo": {g: por_grupo[g] - REFERENCIA[g] for g in REFERENCIA},
        "resultado": "REVISION_CONTABLE_REQUERIDA",
    }


def ejecutar_auditoria() -> None:
    if len(sys.argv) != 1:
        raise SystemExit(
            "Configure la copia mediante Settings y envíe el manifiesto por stdin."
        )
    manifiesto = sys.stdin.buffer.read(65537)
    if len(manifiesto) > 65536:
        raise SystemExit("El manifiesto supera los 64 KiB.")
    plan = Manifiesto.model_validate_json(manifiesto)
    base_aislada = get_settings().cooperativa_db_name
    comprobar(
        base_aislada.startswith("CooperativaDB_E908_"),
        "Configure una copia SQL Server aislada.",
    )
    with get_engine("cooperativa").connect() as conn:
        print(json.dumps(auditar(conn, plan, base_aislada), default=str, indent=2))


if __name__ == "__main__":
    ejecutar_auditoria()
