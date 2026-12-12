"""E7-08 con E7-05 y E7-12: reverso aprobado de un retiro cuya comisión pagó impuesto.

Usa copias locales desechables del laboratorio E7 con las migraciones de E7-05 y E7-08:
`E708_IMPUESTO_COOPERATIVA_LOCAL` y `E708_IMPUESTO_SEGURIDAD_LOCAL`. Porcentaje, cuenta
y tratamiento son ficticios; la función de impuesto queda apagada al terminar.
"""

import os
import re
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from typing import Any

import pyodbc
import pytest
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.pool import NullPool

from app.modules.aprobaciones import identidad
from app.modules.aprobaciones import router as aprobaciones_router
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.registro import Objetivo, Registro
from app.modules.aprobaciones.servicio import Servicio
from app.modules.caja import fin_de_dia, inventario
from app.modules.caja import repository as caja
from app.modules.caja.schemas import Desglose
from app.modules.caja.service import saldo_esperado
from app.modules.contabilidad import service as contabilidad
from app.modules.transacciones import cobro_ventanilla, detalle, nucleo, reversos
from app.modules.transacciones import repository as repo
from app.modules.transacciones.contabilidad_ventanilla import contabilizar_por_plantilla
from app.modules.transacciones.dependencias import DatosAsiento
from app.modules.transacciones.impuesto_comision import FUNCION, PORCENTAJE
from tests.e7_jornadas import jornada_nueva
from tests.integration.test_e705_impuesto_sql_local import (
    CUENTA_IMPUESTO,
    PLANTILLA_CON_IMPUESTO,
    Laboratorio,
    _migrar,
    _poner,
    asiento,
    cobrar,
)

COOPERATIVA = os.getenv("E708_IMPUESTO_COOPERATIVA_LOCAL", "")
SEGURIDAD = os.getenv("E708_IMPUESTO_SEGURIDAD_LOCAL", "")
pytestmark = pytest.mark.skipif(
    os.getenv("E708_IMPUESTO_SQL_LOCAL") != "1"
    or not re.fullmatch(r"CooperativaDB_\w*Limpio\w*_Lab\w*", COOPERATIVA)
    or not re.fullmatch(r"SeguridadDB_\w*Limpio\w*_Lab\w*", SEGURIDAD),
    reason="Requiere copias locales limpias del laboratorio E7.",
)
REVERSO = "FUNCION_TRANSACCION_REVERSO"
MONTO = Decimal(40)
PIEZAS = 4  # billetes de 10 que salen con el retiro y vuelven con el reverso
CAJERO = Actor(
    "qa-e708-imp",
    "org-e708-imp",
    None,
    7,
    ("CAJERO",),
    frozenset({"trx-reversar"}),
    ("001",),
)
SUPERVISOR = Actor(
    "qa-e708-imp-sup",
    CAJERO.organizacion,
    None,
    9,
    ("SUPERVISOR",),
    frozenset({"trx-aprobar-reverso"}),
    ("001",),
)


def _motor(base: str) -> Engine:
    return create_engine(
        "mssql+pyodbc://",
        creator=lambda: pyodbc.connect(
            "DRIVER={ODBC Driver 18 for SQL Server};SERVER=lpc:.;"
            f"DATABASE={base};Trusted_Connection=yes;Encrypt=no;"
        ),
        poolclass=NullPool,
    )


@pytest.fixture(scope="module")
def motores() -> Iterator[tuple[Engine, Engine]]:
    cooperativa, seguridad = _motor(COOPERATIVA), _motor(SEGURIDAD)
    _migrar(cooperativa, "up", COOPERATIVA)
    with cooperativa.begin() as conn:
        conn.exec_driver_sql(PLANTILLA_CON_IMPUESTO)
        _poner(conn, FUNCION, "true")
        _poner(conn, PORCENTAJE, "10")
        # D10: el reverso diferido comprueba su bandera al aplicarse.
        _poner(conn, REVERSO, "true")
    yield cooperativa, seguridad
    with cooperativa.begin() as conn:
        _poner(conn, FUNCION, "false")
        _poner(conn, REVERSO, "false")
    cooperativa.dispose()
    seguridad.dispose()


def _retiro_gravado(
    conn: Connection, monkeypatch: pytest.MonkeyPatch, lab: Laboratorio
) -> dict[str, Any]:
    """Retiro de ventanilla en una jornada trazada; la comisión paga impuesto."""
    denominacion = conn.execute(
        text("""SELECT TOP (1) IdDenominacion FROM Catalogo.Denominacion
            WHERE Valor=10 AND Estado='A' ORDER BY IdDenominacion""")
    ).scalar_one()
    jornada = jornada_nueva(conn, CAJERO.id_interno, Decimal(500))
    conn.execute(
        text(
            "UPDATE Caja.JornadasCaja SET FechaHoraApertura=:ahora WHERE IdJornadaCaja=:id"
        ),
        {"ahora": lab.ahora, "id": jornada},
    )
    dotacion = conn.execute(
        text("SELECT IdDotacionCaja FROM Caja.DotacionesCaja WHERE IdJornadaCaja=:id"),
        {"id": jornada},
    ).scalar_one()
    conn.execute(
        text("""INSERT Caja.DotacionCajaDenominacion(IdDotacionCaja,IdDenominacion,Cantidad)
            VALUES (:dotacion,:denominacion,50)"""),
        {"dotacion": dotacion, "denominacion": denominacion},
    )
    inventario.iniciar(conn, jornada, dotacion)

    lab.tratar(conn)
    cobrar(monkeypatch, lab)
    autorizacion, cobros = nucleo.autorizar(
        conn,
        "Retiro",
        lab.canal,
        lab.cuenta,
        MONTO,
        lab.ahora,
        capas=repo.CapasAutorizacion(lab.fecha, False),
    )
    assert autorizacion["CodigoRespuesta"] == "00"
    assert cobros and cobros[0].impuesto is not None
    principal = lab.insertar(conn, id_jornada=jornada, monto=MONTO)
    repo.aplicar_movimiento_cuenta(
        conn, principal, lab.cuenta, "D", None, MONTO, lab.fecha
    )
    id_asiento = contabilizar_por_plantilla(
        conn,
        DatosAsiento(principal, "Retiro", "Normal", MONTO, "001", lab.fecha),
        "CAJA_RETIRO",
    )
    tipo = repo.id_tipo_movimiento_caja(conn, "RETIRO", "E")
    assert tipo is not None
    repo.insertar_movimiento_caja(
        conn,
        principal,
        jornada,
        "001",
        tipo,
        MONTO,
        None,
        id_asiento,
        lab.fecha,
        f'[{{"IdDenominacion":{denominacion},"Cantidad":{PIEZAS}}}]',
    )
    cobro_ventanilla.registrar(conn, principal, cobros)
    return {"principal": principal, "jornada": jornada, "denominacion": denominacion}


def test_reverso_aprobado_devuelve_comision_e_impuesto_originales(
    motores: tuple[Engine, Engine], monkeypatch: pytest.MonkeyPatch
) -> None:
    cooperativa, seguridad = motores
    with cooperativa.begin() as conn:
        lab = Laboratorio(conn, 100)
        datos = _retiro_gravado(conn, monkeypatch, lab)
    principal, jornada = datos["principal"], datos["jornada"]
    monkeypatch.setattr(reversos, "ahora_ecuador", lambda: lab.ahora)
    monkeypatch.setattr(contabilidad, "ahora_ecuador", lambda: lab.ahora)

    with cooperativa.connect() as conn:
        antes = lab.registro(conn, principal)
        id_cobro = antes["IdTransaccionCobro"]
        asiento_cobro = asiento(conn, id_cobro)
        conn.rollback()
    assert (antes["MontoAplicado"], antes["MontoImpuesto"]) == (
        Decimal("2.20"),
        Decimal("0.20"),
    )
    assert (CUENTA_IMPUESTO, Decimal(0), Decimal("0.20")) in asiento_cobro
    # El reverso no recalcula: un porcentaje nuevo no cambia lo que se devuelve.
    with cooperativa.begin() as conn:
        _poner(conn, PORCENTAJE, "50")

    identidades = {a.sujeto: a for a in (CAJERO, SUPERVISOR)}
    monkeypatch.setattr(identidad, "vigente", lambda sujeto, _org: identidades[sujeto])
    operaciones = Registro()
    operaciones.agregar(reversos.OPERACION)
    cola = Servicio(seguridad, cooperativa, operaciones, identidad.vigente)
    monkeypatch.setattr(aprobaciones_router, "servicio", lambda: cola)
    contexto = ContextoAuditoria()
    contenido = reversos.PropuestaReverso(
        motivo="Reverso con impuesto",
        desglose=[
            Desglose.model_validate(
                {"idDenominacion": datos["denominacion"], "cantidad": PIEZAS}
            )
        ],
        id_solicitante=CAJERO.id_interno,
        organizacion=CAJERO.organizacion,
        ip="127.0.0.1",
    ).model_dump()
    id_solicitud = cola.solicitar(
        CAJERO,
        reversos.CODIGO,
        Objetivo("Transaccion", str(principal), "001"),
        contenido,
        lab.ahora.date(),
        contexto,
    )

    # E7-12: la solicitud en curso bloquea el fin de día hasta resolverse.
    def en_fin_de_dia() -> bool:
        pendientes = fin_de_dia.aprobaciones(CAJERO.organizacion, "001", date.today())
        return id_solicitud in {f["Id"] for f in pendientes}

    assert en_fin_de_dia()
    assert cola.aprobar(SUPERVISOR, id_solicitud, None, contexto)["estado"] == (
        "Ejecutada"
    )
    assert not en_fin_de_dia()

    with cooperativa.connect() as conn:
        assert lab.saldo(conn) == 100
        # La comisión vuelve con su impuesto original: 2.20, no 3.00.
        espejo_cobro = conn.execute(
            text("""SELECT t.IdTransaccion,m.TipoMovimiento,m.Monto
                FROM Transacciones.Transaccion t
                JOIN Cuentas.MovimientoTransaccion m ON m.IdTransaccion=t.IdTransaccion
                WHERE t.IdTransaccionRelacionada=:id AND t.TipoOperacion='Reverso'"""),
            {"id": id_cobro},
        ).one()
        assert tuple(espejo_cobro)[1:] == ("C", Decimal("2.20"))
        assert asiento(conn, espejo_cobro[0]) == sorted(
            (cuenta, credito, debito) for cuenta, debito, credito in asiento_cobro
        )
        assert lab.registro(conn, principal) == antes

        # E7-09: las piezas vuelven a la jornada y el saldo esperado las cuadra.
        assert inventario.existencias(conn, jornada) == {datos["denominacion"]: 50}
        totales = caja.calcular_totales(conn, jornada)
        assert totales is not None
        assert saldo_esperado(totales) == 500

        # E7-12: el detalle muestra el impuesto original y enlaza el reverso aprobado.
        original = detalle.consultar(conn, principal, CAJERO.organizacion)
        (comision,) = original["comisiones"]
        assert comision.monto_aplicado == Decimal("2.20")
        assert comision.impuesto is not None
        assert (comision.impuesto.monto, comision.impuesto.porcentaje) == (
            Decimal("0.20"),
            10,
        )
        assert original["reverso"] is not None
        espejo = detalle.consultar(
            conn, original["reverso"].id_transaccion, CAJERO.organizacion
        )
        assert espejo["motivo_reverso"] == "Reverso con impuesto"
        assert espejo["aprobacion"].id_solicitud == id_solicitud
        assert espejo["aprobacion"].estado == "Ejecutada"
        conn.rollback()
