"""PAR-I04 (#872): un tipo propio mueve dinero y contabiliza igual que su tipo base.

Crea una base desechable desde la línea base y ejecuta la ventanilla completa: reglas,
autorizador, movimiento, efectivo, asiento, comprobante y reverso son los reales. Solo
SQL Server local; datos ficticios. PAR_I04_SQL_LOCAL=1 y PAR_I04_SQL_PASSWORD la activan.
"""

import json
from collections.abc import Iterator
from contextlib import closing
from datetime import datetime
from decimal import Decimal
from typing import Any

import pyodbc
import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.database import entidad
from app.modules.aprobaciones import identidad
from app.modules.aprobaciones.registro import Objetivo
from app.modules.caja import aprobacion_monetaria
from app.modules.caja import repository as repositorio_caja
from app.modules.contabilidad.service import ahora_ecuador
from app.modules.transacciones import comprobantes, nucleo, reversos, tipos_propios
from app.modules.transacciones.reversos import Reverso
from tests.integration.ventanilla_sql_lab import (
    CAJERO,
    Ventanilla,
    abrir,
    base_desechable,
    cliente,
    cuerpo_operacion,
    migrar,
    motor,
    operar,
    requiere_sql,
    sembrar,
)

pytestmark = requiere_sql
MIGRACION = "202701020900_par_i04_tipos_propios"


@pytest.fixture(scope="module")
def base() -> Iterator[str]:
    with base_desechable() as nombre:
        with closing(abrir(nombre, autocommit=True)) as conn:
            migrar(conn, "202701021000_par_i05_fecha_valor", "up")
        yield nombre


@pytest.fixture(scope="module")
def ventanilla(base: str) -> Ventanilla:
    return sembrar(base)


def test_migracion_repetible_y_reversible(base: str) -> None:
    with closing(abrir(base, autocommit=True)) as conn:
        for sentido in ("up", "up", "down", "down", "up"):
            migrar(conn, MIGRACION, sentido)


def _a_las(hora: int) -> datetime:
    return ahora_ecuador().replace(hour=hora, minute=0, second=0, microsecond=0)


@pytest.fixture(autouse=True)
def _entorno(monkeypatch: pytest.MonkeyPatch) -> None:
    """Son las 10:00 de hoy, a cualquier hora que corra, y no hay SeguridadDB:
    ni solicitudes de aprobación de estas operaciones ni nombre del cajero."""
    monkeypatch.setattr(
        aprobacion_monetaria, "recuperar_pendiente", lambda *_a, **_k: None
    )
    monkeypatch.setattr(nucleo, "reloj", lambda _conn: _a_las(10))
    monkeypatch.setattr(reversos, "ahora_ecuador", lambda: _a_las(11))
    monkeypatch.setattr(comprobantes, "_nombre_cajero", lambda *_: "Cajero")
    fecha_contable = repositorio_caja.id_fecha_contable
    monkeypatch.setattr(
        repositorio_caja,
        "id_fecha_contable",
        lambda conn, ahora=None: fecha_contable(conn, ahora or _a_las(10)),
    )


def _tipo(codigo: str, nombre: str, base: str, v: Ventanilla) -> dict[str, Any]:
    return {
        "codigo": codigo,
        "nombre": nombre,
        "tipoBase": base,
        "idCanales": [v.canal],
        "idSubProductos": [],
    }


def _asiento(v: Ventanilla, id_transaccion: int) -> dict[str, Any]:
    """Lo que queda en contabilidad, caja y cuenta por una transacción."""
    with v.motor.connect() as conn:
        lineas = conn.execute(
            text("""
                SELECT c.CodigoCuenta, m.TipoMovimiento, m.Monto
                FROM Contabilidad.AsientoContable a
                JOIN Contabilidad.MovimientosContables m
                  ON m.IdAsientoContable=a.IdAsientoContable
                JOIN Contabilidad.CuentasContables c
                  ON c.IdCuentaContable=m.IdCuentaContable
                WHERE a.IdTransaccion=:id ORDER BY c.CodigoCuenta
            """),
            {"id": id_transaccion},
        ).all()
        operacion = conn.execute(
            text("""
                SELECT t.TipoTransaccion, t.Estado, a.Estado, a.Origen,
                       p.CodigoPlantilla, mc.Monto, tm.Codigo, mt.TipoMovimiento, mt.Monto
                FROM Transacciones.Transaccion t
                JOIN Contabilidad.AsientoContable a ON a.IdTransaccion=t.IdTransaccion
                LEFT JOIN Contabilidad.PlantillaAsiento p
                  ON p.IdPlantillaAsiento=a.IdPlantillaAsiento
                JOIN Caja.MovimientosCaja mc ON mc.IdTransaccion=t.IdTransaccion
                JOIN Caja.TipoMovimientoCaja tm
                  ON tm.IdTipoMovimientoCaja=mc.IdTipoMovimiento
                JOIN Cuentas.MovimientoTransaccion mt ON mt.IdTransaccion=t.IdTransaccion
                WHERE t.IdTransaccion=:id
            """),
            {"id": id_transaccion},
        ).one()
    return {"lineas": [tuple(f) for f in lineas], "operacion": tuple(operacion)}


def test_crear_usar_contabilizar_y_reversar(
    ventanilla: Ventanilla,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    v = ventanilla
    entidad.fijar(entidad.Entidad(1))
    admin, cajero = cliente(v.motor, "ADMIN"), cliente(v.motor, "CAJERO")
    rutas = "/catalogos/tipos-transaccion-propios"
    for cuerpo in (
        _tipo("DEP_REMESA", "Depósito de remesas", "Deposito", v),
        _tipo("RET_AYUDA", "Retiro de ayuda social", "Retiro", v),
    ):
        creado = admin.post(rutas, json=cuerpo)
        assert creado.status_code == 201, creado.text
    assert admin.post(rutas, json=cuerpo).status_code == 409
    ofrecidos = cajero.get(f"/caja/cuentas/{v.cuenta}/tipos-propios").json()
    assert [t["codigo"] for t in ofrecidos] == ["DEP_REMESA", "RET_AYUDA"]

    # Las cuentas correctas: 11010510 es el efectivo y 21013505 el capital del producto.
    operar(v, "Deposito", 200)  # activa la cuenta ficticia
    cien, treinta = Decimal(100), Decimal(30)
    esperadas = {
        "Deposito": [("11010510", "DEBITO", cien), ("21013505", "CREDITO", cien)],
        "Retiro": [("11010510", "CREDITO", treinta), ("21013505", "DEBITO", treinta)],
    }
    propias: dict[str, dict[str, Any]] = {}
    for tipo_base, monto, codigo in (
        ("Deposito", 100, "DEP_REMESA"),
        ("Retiro", 30, "RET_AYUDA"),
    ):
        normal = operar(v, tipo_base, monto)
        propia = operar(v, tipo_base, monto, codigo)
        propias[tipo_base] = propia
        asiento = _asiento(v, propia["idTransaccion"])
        assert asiento["lineas"] == esperadas[tipo_base]
        assert asiento == _asiento(v, normal["idTransaccion"])
        assert asiento["operacion"][:3] == (tipo_base, "Completada", "CONTABILIZADO")
        assert propia["tipoTransaccion"] == tipo_base

    deposito = propias["Deposito"]
    assert deposito["nombreTipoPropio"] == "Depósito de remesas"

    # Un reintento devuelve la misma operación, sin otro asiento.
    repetida = cuerpo_operacion(v, "Retiro", 10, "RET_AYUDA")
    ruta = f"/caja/jornadas/{v.jornada}/retiros"
    primera, segunda = (cajero.post(ruta, json=repetida) for _ in range(2))
    assert (primera.status_code, segunda.status_code) == (201, 200), segunda.text
    assert primera.json()["idTransaccion"] == segunda.json()["idTransaccion"]
    sin_tipo = {k: val for k, val in repetida.items() if k != "codigoTipoPropio"}
    assert cajero.post(ruta, json=sin_tipo).status_code == 409

    # Renombrar el tipo no cambia lo ya hecho; cada cambio queda con antes y después.
    editado = admin.put(
        f"{rutas}/DEP_REMESA",
        json={
            "nombre": "Remesas",
            "activo": True,
            "version": 1,
            "idCanales": [v.canal],
            "idSubProductos": [],
        },
    )
    assert editado.status_code == 200, editado.text
    with v.motor.connect() as conn:
        contenido = conn.scalar(
            text("""
                SELECT TOP (1) Contenido FROM Auditoria.EventoPendiente
                WHERE JSON_VALUE(Contenido,'$.idObjetivo')='DEP_REMESA'
                ORDER BY FechaCreacionUTC DESC, JSON_VALUE(Contenido,'$.codigo')
            """)
        )
    evento = json.loads(contenido)
    assert (evento["sujeto"], evento["resultado"]) == ("user_01PRUEBA", "Exitoso")
    assert evento["cambios"]["antes"]["nombre"] == "Depósito de remesas"
    assert evento["cambios"]["despues"]["nombre"] == "Remesas"
    with v.motor.connect() as conn:
        anotado = tipos_propios.de_transaccion(conn, deposito["idTransaccion"])
    assert anotado == tipos_propios.TipoPropio("DEP_REMESA", "Depósito de remesas")
    supervisor = cliente(v.motor, "SUPERVISOR")
    id_deposito = deposito["idTransaccion"]
    detalle = supervisor.get(f"/transacciones/{id_deposito}")
    assert detalle.status_code == 200, detalle.text
    assert detalle.json()["nombreTipoPropio"] == "Depósito de remesas"
    hoy = ahora_ecuador().date().isoformat()
    listado = supervisor.get(
        "/transacciones", params={"desde": hoy, "hasta": hoy, "pageSize": 50}
    )
    assert listado.status_code == 200, listado.text
    nombres = {
        t["idTransaccion"]: t.get("nombreTipoPropio") for t in listado.json()["items"]
    }
    assert nombres[id_deposito] == "Depósito de remesas"
    assert sum(nombre is not None for nombre in nombres.values()) == 3
    impreso = cajero.get(f"/transacciones/{id_deposito}/comprobante")
    assert impreso.status_code == 200, impreso.text

    # El reverso invierte las mismas cuentas.
    actor = identidad.Actor(
        "user_lab", "org_lab", "Cajero", CAJERO, ("CAJERO",), frozenset(), ("001",)
    )
    monkeypatch.setattr(identidad, "vigente", lambda *_: actor)
    objetivo = Objetivo(reversos.OBJETIVO, str(deposito["idTransaccion"]), "001")
    propuesta = {
        "motivo": "Prueba de reverso",
        "desglose": [{"idDenominacion": v.denominacion, "cantidad": 10}],
        "idSolicitante": CAJERO,
        "organizacion": "org_lab",
        "ip": "127.0.0.1",
    }
    with v.motor.begin() as conn:
        plan = Reverso().preparar(conn, objetivo, propuesta, ahora_ecuador().date())
        Reverso().aplicar(conn, objetivo, plan.contenido, "user_lab", 1)
        espejo = conn.scalar(
            text("""
                SELECT IdTransaccion FROM Transacciones.Transaccion
                WHERE IdTransaccionRelacionada=:id
            """),
            {"id": deposito["idTransaccion"]},
        )
    assert _asiento(v, espejo)["lineas"] == [
        ("11010510", "CREDITO", cien),
        ("21013505", "DEBITO", cien),
    ]

    # Contabilidad, caja y saldo del socio cuentan lo mismo.
    with v.motor.connect() as conn:
        saldos = conn.execute(
            text("SELECT CodigoCuenta, Saldo FROM Contabilidad.CuentasContables")
        )
        contables = {codigo: abs(saldo) for codigo, saldo in saldos.tuples()}
        saldo = conn.scalar(text("SELECT Saldo FROM Cuentas.Cuenta"))
    # 200 + 100 + 100 - 30 - 30 - 10 - 100 del reverso
    assert contables == {"11010510": 230, "21013505": 230}
    assert saldo == 230


def test_fuera_de_horario_y_reglas_del_tipo(
    ventanilla: Ventanilla, monkeypatch: pytest.MonkeyPatch
) -> None:
    v = ventanilla
    entidad.fijar(entidad.Entidad(1))
    admin, cajero = cliente(v.motor, "ADMIN"), cliente(v.motor, "CAJERO")
    rutas = "/catalogos/tipos-transaccion-propios"
    datos = _tipo("DEP_FERIA", "Depósito de feria", "Deposito", v)
    assert admin.post(rutas, json=datos).status_code == 201
    with v.motor.begin() as conn:
        conn.execute(
            text("""
                INSERT Canal.HorarioAtencion (IdCanal,DiaISO,AbreMinuto,CierraMinuto)
                VALUES (:canal,:dia,480,1020)
            """),
            {"canal": v.canal, "dia": _a_las(10).isoweekday()},
        )
    ruta = f"/caja/jornadas/{v.jornada}/operaciones/prevalidacion"
    cuerpo = cuerpo_operacion(v, "Deposito", 20, "DEP_FERIA") | {"tipo": "Deposito"}
    cuerpo.pop("registroUnico")

    def prevalidar(hora: int) -> tuple[int, str]:
        monkeypatch.setattr(nucleo, "reloj", lambda _conn: _a_las(hora))
        r = cajero.post(ruta, json=cuerpo)
        return r.status_code, r.text

    estado, texto = prevalidar(10)
    assert estado == 200, texto
    estado, texto = prevalidar(18)
    assert estado == 409 and "CANAL_FUERA_DE_HORARIO" in texto

    edicion = {k: val for k, val in datos.items() if k not in ("codigo", "tipoBase")}
    baja = admin.put(
        f"{rutas}/DEP_FERIA", json={**edicion, "activo": False, "version": 1}
    )
    assert baja.status_code == 200, baja.text
    estado, texto = prevalidar(10)
    assert estado == 422 and "TIPO_PROPIO_NO_DISPONIBLE" in texto


def test_cada_cooperativa_ve_solo_lo_suyo(base: str, ventanilla: Ventanilla) -> None:
    otra = motor(base, 2)
    with otra.begin() as conn:
        for tabla in (
            "TipoTransaccionEntidad",
            "TipoTransaccionEntidadCanal",
            "TransaccionTipoEntidad",
        ):
            assert conn.scalar(text(f"SELECT COUNT(*) FROM Transacciones.{tabla}")) == 0
        # El mismo código y nombre no chocan con los de la otra cooperativa.
        conn.execute(
            text("""
                INSERT Transacciones.TipoTransaccionEntidad (Codigo,Nombre,CodigoTipoBase)
                VALUES ('DEP_REMESA',N'Remesas','Deposito')
            """)
        )
        with pytest.raises(HTTPException) as error:
            tipos_propios.exigir_utilizable(
                conn, "DEP_REMESA", "Deposito", ventanilla.canal, ventanilla.cuenta
            )
        detalle: Any = error.value.detail
        assert detalle["code"] == "TIPO_PROPIO_NO_PERMITIDO_EN_CANAL"
    with pytest.raises(DBAPIError, match="block predicate"), otra.begin() as conn:
        conn.execute(
            text("""
                INSERT Transacciones.TipoTransaccionEntidad
                    (IdEntidad,Codigo,Nombre,CodigoTipoBase)
                VALUES (1,'AJENO',N'Ajeno','Deposito')
            """)
        )


def test_reversion_se_niega_con_tipos_registrados(
    base: str, ventanilla: Ventanilla
) -> None:
    with (
        closing(abrir(base, autocommit=True)) as conn,
        pytest.raises(pyodbc.Error, match="5872"),
    ):
        migrar(conn, MIGRACION, "down")
