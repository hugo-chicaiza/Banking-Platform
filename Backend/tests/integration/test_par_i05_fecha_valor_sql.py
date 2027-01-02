"""PAR-I05 (#874–#878): reverso con fecha valor sobre la ventanilla real.

Las operaciones se hacen hoy, se devengan cinco días de interés y el reverso llega al
sexto. Los importes están calculados a mano: con 3,6 % anual y base 360, cada 100 USD
ganan 0,01 al día. Solo SQL Server local; lo activan las variables del laboratorio.
"""

from collections.abc import Iterator
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pyodbc
import pytest
from fastapi import HTTPException
from sqlalchemy import Connection, text

from app.core.database import entidad
from app.modules.aprobaciones import identidad
from app.modules.aprobaciones.registro import Objetivo
from app.modules.caja import aprobacion_monetaria
from app.modules.caja import repository as repositorio_caja
from app.modules.contabilidad import service as contabilidad
from app.modules.contabilidad.cierre_diario import ContextoCierre, Dia
from app.modules.contabilidad.service import ahora_ecuador
from app.modules.cuentas import intereses, intereses_ajuste
from app.modules.cuentas import intereses_repository as repo
from app.modules.transacciones import detalle, nucleo, reversos
from app.modules.transacciones.reversos import Reverso
from tests.integration.ventanilla_sql_lab import (
    CAJERO,
    Ventanilla,
    abrir,
    base_desechable,
    cliente,
    migrar,
    motor,
    operar,
    requiere_sql,
    sembrar,
)
from tests.sesion import USUARIO

pytestmark = requiere_sql
MIGRACION = "202701021000_par_i05_fecha_valor"
HOY = ahora_ecuador().date()
SEXTO = HOY + timedelta(days=5)

# La ventanilla de PAR-I04 más lo que necesita el devengo: tasa, cuentas y plantilla.
_INTERESES = """
SET NOCOUNT ON;
DECLARE @hoy date=:hoy, @sub int=:sub;
DECLARE @ayer date=DATEADD(day,-1,@hoy);
INSERT Contabilidad.FechaContable (Fecha,NumeroDiaSemana,NombreDiaSemana)
SELECT d.Fecha, d.Dia, CHOOSE(d.Dia,N'Lunes',N'Martes',N'Miércoles',N'Jueves',N'Viernes',N'Sábado',N'Domingo')
FROM (SELECT f.Fecha,(DATEDIFF(day,CONVERT(date,'19000101'),f.Fecha)%7)+1 AS Dia
      FROM (VALUES (DATEADD(day,5,@hoy)),(DATEADD(day,6,@hoy))) f(Fecha)) d;
INSERT Contabilidad.PeriodoContable (Anio,Mes)
SELECT DISTINCT f.Anio,f.Mes FROM Contabilidad.FechaContable f
WHERE NOT EXISTS (SELECT 1 FROM Contabilidad.PeriodoContable p WHERE p.Anio=f.Anio AND p.Mes=f.Mes);
IF NOT EXISTS (SELECT 1 FROM Canal.Canal WHERE CodigoCanal='SIS')
    INSERT Canal.Canal (CodigoCanal,NombreCanal,Descripcion) VALUES ('SIS','Sistema','Procesos');
INSERT ProductosFinancieros.SubProductoCondicion
 (IdSubProducto,MontoAperturaMinimo,SaldoMinimo,TasaInteresAnual,PeriodicidadInteres,CostoMantenimiento,
  AplicaACuentasExistentes,VigenciaDesde,Estado)
VALUES (@sub,0,0,3.6,'Mensual',0,1,@ayer,'Vigente');
INSERT Contabilidad.ElementoCUC (CodigoElemento,Nombre,TipoCuenta,NaturalezaHabitual)
VALUES ('4','Gasto','GASTO','DEUDORA');
INSERT Contabilidad.CuentasContables (CodigoCuenta,NombreCuenta,Naturaleza)
VALUES ('25010505','Intereses por pagar de prueba','ACREEDORA'),('41010505','Gasto de intereses de prueba','DEUDORA');
INSERT Contabilidad.RolCuentaProducto (CodigoRol,Nombre)
VALUES ('INTERES_POR_PAGAR','Intereses por pagar'),('INTERES_GASTO','Gasto de intereses');
INSERT Contabilidad.ClaseCuentaProducto (IdTipoProducto,CodigoRol,CuentaBase,Nivel,Obligatorio,Orden)
VALUES (1,'INTERES_POR_PAGAR','250105','TIPO',1,2),(1,'INTERES_GASTO','410105','TIPO',1,3);
INSERT Contabilidad.CuentaProducto (IdClase,IdCuentaContable,VigenciaDesde)
SELECT k.IdClase,c.IdCuentaContable,@ayer FROM Contabilidad.ClaseCuentaProducto k
JOIN Contabilidad.CuentasContables c ON c.CodigoCuenta=k.CuentaBase+'05'
WHERE k.CodigoRol LIKE 'INTERES%';
INSERT Contabilidad.ConceptoContable (CodigoConcepto,ConceptoDetalle) VALUES ('INT_DEVENGO','Devengo de prueba');
INSERT Contabilidad.TiposAsiento (Codigo,Nombre,Descripcion,Modulo)
VALUES ('CUENTAS_INTERES_DEVENGO','Devengo de prueba','Fixture PAR-I05','Cuentas');
INSERT Contabilidad.PlantillaAsiento (CodigoPlantilla,IdConceptoContable,Origen,IdTipoAsiento,Nombre,Estado,VigenciaDesde)
SELECT t.Codigo,c.IdConceptoContable,'CUENTAS',t.IdTipoAsiento,t.Nombre,1,@ayer
FROM Contabilidad.TiposAsiento t JOIN Contabilidad.ConceptoContable c ON c.CodigoConcepto='INT_DEVENGO'
WHERE t.Codigo='CUENTAS_INTERES_DEVENGO';
INSERT Contabilidad.PlantillaAsientoDetalle
 (IdPlantillaAsiento,Orden,TipoMovimiento,ComponenteImporte,OrigenCuenta,CodigoRol)
SELECT p.IdPlantillaAsiento,v.Orden,v.Lado,'INTERES','PRODUCTO',v.Rol
FROM Contabilidad.PlantillaAsiento p
CROSS JOIN (VALUES (1,'DEBITO','INTERES_GASTO'),(2,'CREDITO','INTERES_POR_PAGAR')) v(Orden,Lado,Rol)
WHERE p.CodigoPlantilla='CUENTAS_INTERES_DEVENGO';
"""


@pytest.fixture(scope="module")
def base() -> Iterator[str]:
    with base_desechable() as nombre:
        with closing(abrir(nombre, autocommit=True)) as conn:
            migrar(conn, "202701020900_par_i04_tipos_propios", "up")
        yield nombre


@pytest.fixture(autouse=True)
def _entorno(monkeypatch: pytest.MonkeyPatch) -> None:
    """Sin SeguridadDB, y con el devengo encendido desde hoy sin pagar al socio."""
    entidad.fijar(entidad.Entidad(1))
    monkeypatch.setattr(
        aprobacion_monetaria, "recuperar_pendiente", lambda *_a, **_k: None
    )
    monkeypatch.setattr(
        intereses, "get_settings", lambda: SimpleNamespace(e613_inicio_devengo=HOY)
    )
    monkeypatch.setattr(intereses, "corresponde_pago", lambda *_: False)
    monkeypatch.setattr(detalle, "_aprobacion", lambda *_: None)
    actor = identidad.Actor(
        "user_lab", "org_lab", "Cajero", CAJERO, ("CAJERO",), frozenset(), ("001",)
    )
    monkeypatch.setattr(identidad, "vigente", lambda *_: actor)


def _situar(monkeypatch: pytest.MonkeyPatch, dia: date) -> None:
    """Son las 10:00 de ese día para la ventanilla, el reverso y la contabilidad."""
    ahora = datetime(dia.year, dia.month, dia.day, 10)
    id_fecha = repositorio_caja.id_fecha_contable
    for modulo in (contabilidad, reversos, intereses):
        monkeypatch.setattr(modulo, "ahora_ecuador", lambda: ahora)
    monkeypatch.setattr(nucleo, "reloj", lambda _conn: ahora)
    monkeypatch.setattr(
        repositorio_caja,
        "id_fecha_contable",
        lambda conn, instante=None: id_fecha(conn, instante or ahora),
    )


def _devengar(v: Ventanilla, dia: date) -> None:
    with v.motor.begin() as conn:
        id_fecha = conn.scalar(
            text(
                "SELECT IdFechaContable FROM Contabilidad.FechaContable WHERE Fecha=:f"
            ),
            {"f": dia},
        )
        intereses.aplicar(conn, Dia(id_fecha, dia), ContextoCierre(USUARIO, 14, ""))


def _pendiente(conn: Connection, v: Ventanilla, hasta: date) -> tuple[Decimal, Decimal]:
    (fila,) = repo.pendientes(conn, hasta, v.cuenta)
    return fila.Exacto, fila.Contabilizado


def _contable(conn: Connection) -> dict[str, Decimal]:
    filas = conn.execute(
        text("SELECT CodigoCuenta,Saldo FROM Contabilidad.CuentasContables")
    )
    return {codigo: abs(saldo) for codigo, saldo in filas.tuples()}


def _reversar(
    conn: Connection, v: Ventanilla, operacion: dict[str, Any], valor: date
) -> int:
    objetivo = Objetivo(reversos.OBJETIVO, str(operacion["idTransaccion"]), "001")
    propuesta = {
        "motivo": "Registrada por error",
        "desglose": [{"idDenominacion": v.denominacion, "cantidad": 10}],
        "idSolicitante": CAJERO,
        "organizacion": "org_lab",
        "ip": "127.0.0.1",
        "fechaValor": valor.isoformat(),
    }
    plan = Reverso().preparar(conn, objetivo, propuesta, SEXTO)
    Reverso().aplicar(
        conn, objetivo, plan.contenido, "user_lab", operacion["idTransaccion"]
    )
    return conn.execute(
        text("""
            SELECT IdTransaccion FROM Transacciones.Transaccion
            WHERE IdTransaccionRelacionada=:id AND TipoOperacion='Reverso'
        """),
        {"id": operacion["idTransaccion"]},
    ).scalar_one()


def _rechazo(conn: Connection, v: Ventanilla, operacion: dict, valor: date) -> str:
    with pytest.raises(HTTPException) as error, conn.begin_nested():
        _reversar(conn, v, operacion, valor)
    problema: Any = error.value.detail
    return problema["code"]


def test_migracion_repetible_y_reversible(base: str) -> None:
    with closing(abrir(base, autocommit=True)) as conn:
        for sentido in ("up", "up", "down", "down", "up"):
            migrar(conn, MIGRACION, sentido)


def test_reversos_con_fecha_valor(base: str, monkeypatch: pytest.MonkeyPatch) -> None:
    v = sembrar(base)
    with v.motor.begin() as conn:
        conn.execute(text(_INTERESES), {"hoy": HOY, "sub": v.subproducto})
    _situar(monkeypatch, HOY)
    operar(v, "Deposito", 300)  # activa la cuenta ficticia
    deposito = operar(v, "Deposito", 100)
    retiro = operar(v, "Retiro", 100)
    _devengar(v, HOY + timedelta(days=4))
    with v.motor.connect() as conn:
        # 300 USD durante cinco días.
        assert _pendiente(conn, v, SEXTO) == (Decimal("0.15"), Decimal("0.15"))

    _situar(monkeypatch, SEXTO)
    with v.motor.begin() as conn:
        conn.execute(
            text("UPDATE Caja.JornadasCaja SET FechaHoraApertura=:hora"),
            {"hora": datetime(SEXTO.year, SEXTO.month, SEXTO.day, 8)},
        )

    # La vista previa dice lo que pasará y no escribe nada.
    ruta = f"/transacciones/{deposito['idTransaccion']}/reverso/vista-previa"
    caja = cliente(v.motor, "CAJERO")
    r = caja.get(ruta, params={"fechaValor": HOY.isoformat()})
    assert r.status_code == 200, r.text
    previa = r.json()
    (cuenta,) = previa["cuentas"]
    assert (cuenta["saldoActual"], cuenta["saldoResultante"]) == (300, 200)
    assert cuenta["ajusteInteres"] == -0.05
    assert [d["saldo"] for d in cuenta["dias"]] == [200] * 5
    assert [
        (
            a["origen"],
            [(m["codigoCuenta"], m["tipoMovimiento"], m["monto"]) for m in a["lineas"]],
        )
        for a in previa["asientos"]
    ] == [
        ("Reverso", [("11010510", "CREDITO", 100), ("21013505", "DEBITO", 100)]),
        (
            "AjusteInteres",
            [("25010505", "DEBITO", 0.05), ("41010505", "CREDITO", 0.05)],
        ),
    ]
    sin_fecha = caja.get(ruta).json()
    assert sin_fecha["cuentas"][0]["ajusteInteres"] == 0
    assert sin_fecha["fechaValor"] == SEXTO.isoformat()
    for fuera in (HOY - timedelta(days=1), SEXTO + timedelta(days=1)):
        r = caja.get(ruta, params={"fechaValor": fuera.isoformat()})
        assert (r.status_code, r.json()["code"]) == (422, "FECHA_VALOR_INVALIDA")

    with v.motor.connect() as conn, conn.begin() as externa:
        # Mes cerrado, interés ya pagado, saldo que no alcanzaba y cálculo que cambió.
        with monkeypatch.context() as m:
            m.setattr(reversos.contabilidad, "periodo_abierto", lambda *_: False)
            assert _rechazo(conn, v, deposito, HOY) == "PERIODO_CONTABLE_NO_ABIERTO"
        with monkeypatch.context() as m:
            m.setattr(repo, "pagado_desde", lambda *_: True)
            assert _rechazo(conn, v, deposito, HOY) == "INTERES_YA_PAGADO"
        assert repo.pagado_desde(conn, v.cuenta, HOY) is False
        with pytest.raises(HTTPException) as error:
            intereses_ajuste.calcular(conn, {v.cuenta: Decimal(-301)}, HOY)
        problema: Any = error.value.detail
        assert problema["code"] == "SALDO_HISTORICO_INSUFICIENTE"
        with monkeypatch.context() as m:
            m.setattr(reversos, "_ajustes_solicitados", lambda *_: {})
            assert _rechazo(conn, v, deposito, HOY) == "SOLICITUD_DESACTUALIZADA"
        externa.rollback()

    # Si el asiento del ajuste falla, no queda nada del reverso.
    with v.motor.connect() as conn:
        antes = _contable(conn)
    with monkeypatch.context() as m:
        m.setattr(
            intereses_ajuste.pago,
            "asiento_verificado",
            lambda *_: (_ for _ in ()).throw(RuntimeError("falla")),
        )
        with pytest.raises(RuntimeError, match="falla"), v.motor.begin() as conn:
            _reversar(conn, v, deposito, HOY)
    with v.motor.connect() as conn:
        assert _contable(conn) == antes
        assert conn.scalar(text("SELECT Saldo FROM Cuentas.Cuenta")) == 300
        assert (
            conn.scalar(text("SELECT COUNT(*) FROM Transacciones.ReversoFechaValor"))
            == 0
        )

    # Como si el depósito no hubiera existido: 200 USD por cinco días.
    with v.motor.begin() as conn:
        espejo = _reversar(conn, v, deposito, HOY)
    with v.motor.connect() as conn:
        assert _pendiente(conn, v, SEXTO) == (Decimal("0.10"), Decimal("0.10"))
        assert conn.scalar(text("SELECT Saldo FROM Cuentas.Cuenta")) == 200
        ajuste = conn.execute(
            text("""
                SELECT a.IdTransaccion,a.Interes,a.Contabilizado,f.Fecha
                FROM Cuentas.InteresAjuste a
                JOIN Contabilidad.AsientoContable c ON c.IdAsientoContable=a.IdAsiento
                JOIN Contabilidad.FechaContable f ON f.IdFechaContable=c.IdFechaContable
            """)
        ).one()
        assert tuple(ajuste) == (espejo, Decimal("-0.05"), Decimal("-0.05"), SEXTO)
        # Lo devengado en su día sigue igual.
        assert conn.scalar(
            text("SELECT SUM(Interes) FROM Cuentas.InteresDevengado")
        ) == Decimal("0.15")
        assert _contable(conn) == {
            "11010510": 200,
            "21013505": 200,
            "25010505": Decimal("0.10"),
            "41010505": Decimal("0.10"),
        }
    assert caja.get(ruta).json()["code"] == "YA_REVERSADA"
    supervisor = cliente(v.motor, "SUPERVISOR")
    original = supervisor.get(f"/transacciones/{deposito['idTransaccion']}").json()
    assert original["reverso"]["fechaValor"] == HOY.isoformat()
    assert original["reverso"]["idTransaccion"] == espejo
    contrario = supervisor.get(f"/transacciones/{espejo}").json()
    assert contrario["fechaValor"] == HOY.isoformat()
    assert contrario["idTransaccionRelacionada"] == deposito["idTransaccion"]

    # Un segundo reverso parte de lo ya corregido: 300 USD desde el tercer día.
    with v.motor.begin() as conn:
        _reversar(conn, v, retiro, HOY + timedelta(days=2))
    with v.motor.connect() as conn:
        assert _pendiente(conn, v, SEXTO) == (Decimal("0.13"), Decimal("0.13"))
        assert [(f.Devengado, f.Bruto) for f in repo.periodos(conn, v.cuenta)][-1][
            1
        ] == 0
        assert sum(f.Devengado for f in repo.periodos(conn, v.cuenta)) == Decimal(
            "0.13"
        )

    # Y el devengo sigue desde ahí: 2 días de 200 USD y 4 de 300.
    _devengar(v, SEXTO)
    with v.motor.connect() as conn:
        assert _pendiente(conn, v, SEXTO) == (Decimal("0.16"), Decimal("0.16"))
        contable = _contable(conn)
        assert contable["25010505"] == contable["41010505"] == Decimal("0.16")


def test_cada_cooperativa_ve_solo_lo_suyo(base: str) -> None:
    with motor(base, 2).connect() as conn:
        for tabla in (
            "Transacciones.ReversoFechaValor",
            "Cuentas.InteresAjuste",
            "Cuentas.InteresAjusteDia",
        ):
            assert conn.scalar(text(f"SELECT COUNT(*) FROM {tabla}")) == 0


def test_reversion_se_niega_con_reversos_registrados(base: str) -> None:
    with (
        closing(abrir(base, autocommit=True)) as conn,
        pytest.raises(pyodbc.Error, match="58733"),
    ):
        migrar(conn, MIGRACION, "down")
