"""E7-05 (D-18): impuesto de comisiones sobre una copia local del laboratorio E7.

Porcentaje, cuenta y tratamientos son ficticios. La copia se indica en
`E705_IMPUESTO_BASE_LOCAL`; la función queda apagada al terminar.
"""

import os
import re
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from secrets import randbelow
from threading import Barrier
from typing import Any
from uuid import uuid4

import pyodbc
import pytest
from fastapi import HTTPException
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

from app.modules.contabilidad.asientos import reversar_asientos_transaccion
from app.modules.parametros import impuesto_comision as tratamientos
from app.modules.parametros.schemas import CobroComision
from app.modules.transacciones import cobro_ventanilla, nucleo, repository
from app.modules.transacciones.impuesto_comision import FUNCION, PORCENTAJE
from app.modules.transacciones.numeracion import (
    bloquear_numeracion,
    numerar_transaccion,
    reservar_comprobante_ventanilla,
)
from tests.e7_jornadas import jornada_nueva

BASE = os.getenv("E705_IMPUESTO_BASE_LOCAL", "")
pytestmark = pytest.mark.skipif(
    os.getenv("E705_IMPUESTO_SQL_LOCAL") != "1"
    or not re.fullmatch(r"CooperativaDB_\w*Limpio\w*_Lab\w*", BASE),
    reason="Requiere una copia local limpia del laboratorio E7.",
)
MIGRACION = (
    Path(__file__).resolve().parents[2]
    / "migrations/cooperativa/202612081800_e705_impuesto_comision"
)
INICIO = date(2026, 12, 1)
CUENTA_IMPUESTO = "25909098"
PLANTILLA_CON_IMPUESTO = f"""
SET NOCOUNT ON;
IF NOT EXISTS (SELECT 1 FROM Contabilidad.CuentasContables WHERE CodigoCuenta='{CUENTA_IMPUESTO}')
    INSERT Contabilidad.CuentasContables (CodigoCuenta,NombreCuenta,Naturaleza)
    VALUES ('{CUENTA_IMPUESTO}','Impuesto de prueba','ACREEDORA');
IF NOT EXISTS (SELECT 1 FROM Contabilidad.PlantillaAsiento
               WHERE CodigoPlantilla='CUENTAS_COMISION' AND Version=2)
BEGIN
    INSERT Contabilidad.PlantillaAsiento
        (CodigoPlantilla,IdConceptoContable,Origen,IdTipoAsiento,Nombre,Estado,Version,VigenciaDesde)
    SELECT CodigoPlantilla,IdConceptoContable,Origen,IdTipoAsiento,'Con impuesto de prueba',1,2,'20261201'
    FROM Contabilidad.PlantillaAsiento WHERE CodigoPlantilla='CUENTAS_COMISION' AND Version=1;
    DECLARE @id int=SCOPE_IDENTITY();
    INSERT Contabilidad.PlantillaAsientoDetalle
        (IdPlantillaAsiento,Orden,IdCuentaContable,TipoMovimiento,ComponenteImporte,OrigenCuenta,CodigoRol)
    SELECT @id,v.Orden,CASE WHEN v.Origen='FIJA' THEN c.IdCuentaContable END,v.Lado,v.Importe,v.Origen,v.Rol
    FROM (VALUES (1,'DEBITO','COMISION','PRODUCTO','CAPITAL'),(2,'CREDITO','COMISION','COMISION',NULL),
                 (3,'DEBITO','IMPUESTO','PRODUCTO','CAPITAL'),(4,'CREDITO','IMPUESTO','FIJA',NULL)
         ) v(Orden,Lado,Importe,Origen,Rol)
    JOIN Contabilidad.CuentasContables c ON c.CodigoCuenta='{CUENTA_IMPUESTO}';
END;
"""


def _migrar(motor: Engine, sentido: str, base: str = BASE) -> None:
    db: Any = motor.raw_connection()
    try:
        cursor = db.cursor()
        cursor.execute("EXEC sys.sp_set_session_context N'migration_database', ?", base)
        sql = MIGRACION.with_suffix(f".{sentido}.sql").read_text(encoding="utf-8")
        cursor.execute("SET NOCOUNT ON;" + sql)
        while cursor.nextset():
            pass
        db.commit()
    finally:
        db.close()


def _poner(conn: Connection, clave: str, valor: str | None) -> None:
    """Deja `valor` como único valor vigente; None lo retira de la vigencia."""
    conn.execute(
        text("""UPDATE v SET Estado='C' FROM Parametros.ParametroValor v
            JOIN Parametros.Parametro p ON p.IdParametro=v.IdParametro
            WHERE p.Clave=:clave AND v.Estado='A'"""),
        {"clave": clave},
    )
    if valor is not None:
        conn.execute(
            text("""INSERT Parametros.ParametroValor (IdParametro,Valor,VigenciaDesde)
                SELECT IdParametro,:valor,:desde FROM Parametros.Parametro WHERE Clave=:clave"""),
            {"clave": clave, "valor": valor, "desde": INICIO},
        )


@pytest.fixture(scope="module")
def motor() -> Iterator[Engine]:
    engine = create_engine(
        "mssql+pyodbc://",
        creator=lambda: pyodbc.connect(
            "DRIVER={ODBC Driver 18 for SQL Server};SERVER=lpc:.;"
            f"DATABASE={BASE};Trusted_Connection=yes;Encrypt=no;"
        ),
        poolclass=NullPool,
    )
    _migrar(engine, "up")
    with engine.begin() as conn:
        conn.exec_driver_sql(PLANTILLA_CON_IMPUESTO)
        _poner(conn, FUNCION, "true")
        _poner(conn, PORCENTAJE, "10")
    yield engine
    with engine.begin() as conn:
        _poner(conn, FUNCION, "false")
    engine.dispose()


class Laboratorio:
    """Una cuenta y una comisión nuevas, operadas con los servicios reales."""

    def __init__(self, conn: Connection, saldo: int) -> None:
        self.canal = conn.scalar(
            text("SELECT IdCanal FROM Canal.Canal WHERE CodigoCanal='VENT'")
        )
        dia = conn.scalar(
            text("""SELECT MAX(f.Fecha) FROM Contabilidad.FechaContable f
                JOIN Contabilidad.PeriodoContable p ON p.Anio=YEAR(f.Fecha) AND p.Mes=MONTH(f.Fecha)
                WHERE f.EsDiaContable=1 AND p.Estado='ABIERTO' AND NOT EXISTS (
                    SELECT 1 FROM Contabilidad.CierreDiario c
                    WHERE c.IdFechaContable=f.IdFechaContable)""")
        )
        self.ahora = datetime.combine(dia, time(10))
        self.fecha = nucleo.fecha_contable(conn, self.ahora)
        # Cada hilo usa su jornada: la contención que se prueba es la de la cuenta.
        self.cuenta = conn.scalar(
            text("""SET NOCOUNT ON; DECLARE @i TABLE (Id int);
                INSERT Cuentas.Cuenta (NumeroCuenta,IdCliente,IdAgencia,IdProducto,IdSubProducto,
                    Estado,CreadoPor,Saldo)
                OUTPUT INSERTED.IdCuenta INTO @i
                SELECT :numero,IdCliente,IdAgencia,IdProducto,IdSubProducto,'Activa',CreadoPor,:saldo
                FROM Cuentas.Cuenta WHERE NumeroCuenta='E7LAB-CUENTA'; SELECT Id FROM @i"""),
            {"numero": uuid4().hex[:12].upper(), "saldo": saldo},
        )
        self.comision = conn.scalar(
            text("""SET NOCOUNT ON; DECLARE @i TABLE (Id int);
                INSERT Transacciones.Comisiones (CodigoComision,TipoComision,TipoCalculo,Valor,IdCanal,
                    Descripcion,VigenciaDesde,Estado,IdCuentaContableIngreso,Categoria)
                OUTPUT INSERTED.IdComision INTO @i
                SELECT TOP (1) :codigo,'Retiro','Fijo',2,:canal,'Fixture D-18',:desde,'A',
                    IdCuentaContableIngreso,Categoria
                FROM Transacciones.Comisiones WHERE Categoria='E7LAB'; SELECT Id FROM @i"""),
            {"codigo": "D" + uuid4().hex[:9], "canal": self.canal, "desde": INICIO},
        )

        conn.execute(
            text("""IF NOT EXISTS (SELECT 1 FROM Transacciones.ComisionValor WHERE IdComision=:c)
                INSERT Transacciones.ComisionValor (IdComision,Valor,VigenciaDesde) VALUES (:c,2,:d)"""),
            {"c": self.comision, "d": INICIO},
        )

    def tratar(
        self,
        conn: Connection,
        tratamiento: str = "GRAVADA",
        desde: date = INICIO,
        *,
        incluye: bool = False,
    ) -> None:
        conn.execute(
            text("""INSERT Transacciones.ComisionImpuesto
                (IdComision,Tratamiento,TarifaIncluyeImpuesto,VigenciaDesde,IdSolicitud)
                VALUES (:c,:t,:i,:d,:s)"""),
            {
                "c": self.comision,
                "t": tratamiento,
                "i": incluye if tratamiento == "GRAVADA" else None,
                "d": desde,
                "s": randbelow(2**60) + 1,
            },
        )

    def insertar(self, conn: Connection, **cambios: Any) -> int:
        assert bloquear_numeracion(conn)
        numero = numerar_transaccion(
            conn,
            self.ahora,
            "VEN",
            "010000",
            reservar_comprobante_ventanilla(conn, "001", self.canal, "VEN"),
        )
        clave = uuid4().hex[:12].upper()
        datos = {
            "numero_comprobante": numero.numero_comprobante,
            "secuencial": numero.secuencial,
            "registro_unico": clave,
            "numero_autorizacion": None,
            "codigo_procesamiento": numero.codigo_procesamiento,
            "stan": numero.stan,
            "rrn": numero.rrn,
            "mti": "0200",
            "tipo_operacion": "Normal",
            "tipo_transaccion": "Retiro",
            "id_cuenta": self.cuenta,
            "id_cuenta_destino": None,
            "id_canal": self.canal,
            "id_agencia": "001",
            "id_jornada": jornada_nueva(
                conn, 300_000_000 + randbelow(10**9), Decimal(500)
            ),
            "id_relacionada": None,
            "monto": Decimal(50),
            "codigo_pais": "ECU",
            "codigo_respuesta": "00",
            "ip": "127.0.0.1",
            "estado": "Completada",
            "creado_por": 7,
            "id_fecha_contable": self.fecha,
            "fecha_hora": self.ahora,
        }
        return repository.insertar_transaccion(conn, datos | cambios)

    def retirar(self, conn: Connection) -> tuple[str, int]:
        repository.obtener_cuenta(conn, self.cuenta)
        autorizacion, cobros = nucleo.autorizar(
            conn,
            "Retiro",
            self.canal,
            self.cuenta,
            Decimal(50),
            self.ahora,
            capas=repository.CapasAutorizacion(self.fecha, False),
        )
        if autorizacion["CodigoRespuesta"] != "00":
            return autorizacion["CodigoRespuesta"], 0
        principal = self.insertar(conn)
        repository.aplicar_movimiento_cuenta(
            conn, principal, self.cuenta, "D", None, Decimal(50), self.fecha
        )
        cobro_ventanilla.registrar(conn, principal, cobros or [])
        return "00", principal

    def saldo(self, conn: Connection) -> Decimal:
        return Decimal(
            conn.execute(
                text("SELECT Saldo FROM Cuentas.Cuenta WHERE IdCuenta=:id"),
                {"id": self.cuenta},
            ).scalar_one()
        )

    def registro(self, conn: Connection, principal: int) -> dict[str, Any]:
        return dict(
            conn.execute(
                text(
                    "SELECT * FROM Transacciones.TransaccionComision WHERE IdTransaccion=:id"
                ),
                {"id": principal},
            )
            .mappings()
            .one()
        )


def asiento(conn: Connection, transaccion: int) -> list[tuple[Any, ...]]:
    return sorted(
        tuple(f)
        for f in conn.execute(
            text("""SELECT c.CodigoCuenta,
                    CASE WHEN m.TipoMovimiento='DEBITO' THEN m.Monto ELSE 0 END,
                    CASE WHEN m.TipoMovimiento='CREDITO' THEN m.Monto ELSE 0 END
                FROM Contabilidad.MovimientosContables m
                JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
                JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=m.IdCuentaContable
                WHERE a.IdTransaccion=:id"""),
            {"id": transaccion},
        )
    )


@pytest.fixture
def conn(motor: Engine) -> Iterator[Connection]:
    with motor.connect() as conexion:
        yield conexion
        conexion.rollback()


def cobrar(
    monkeypatch: pytest.MonkeyPatch,
    lab: Laboratorio,
    monto: str = "2.00",
    regla: int | None = None,
) -> None:
    """E1-12 tiene sus propias pruebas; aquí se fija su resultado."""
    cobro = CobroComision(
        id_comision=lab.comision,
        monto_base=Decimal(2),
        monto_cobrar=Decimal(monto),
        id_exoneracion=regla,
    )
    monkeypatch.setattr(nucleo, "calcular_comisiones", lambda *_, **__: [cobro])


@pytest.mark.parametrize(
    ("monto", "incluye", "base", "impuesto"),
    [
        ("2.00", False, "2.00", "0.20"),
        ("0.45", False, "0.45", "0.05"),
        ("1.00", False, "1.00", "0.10"),  # exoneración parcial del 50 %
        ("2.20", True, "2.00", "0.20"),
    ],
)
def test_gravada_debita_y_contabiliza_el_impuesto(
    conn: Connection,
    monkeypatch: pytest.MonkeyPatch,
    monto: str,
    incluye: bool,
    base: str,
    impuesto: str,
) -> None:
    lab = Laboratorio(conn, 100)
    lab.tratar(conn, incluye=incluye)
    cobrar(monkeypatch, lab, monto)
    codigo, principal = lab.retirar(conn)
    total = Decimal(base) + Decimal(impuesto)
    assert codigo == "00"
    assert lab.saldo(conn) == 50 - total
    fila = lab.registro(conn, principal)
    assert fila["MontoAplicado"] == total
    assert fila["BaseImponible"] == Decimal(base)
    assert fila["MontoImpuesto"] == Decimal(impuesto)
    assert fila["PorcentajeImpuesto"] == 10
    assert fila["IdParametroImpuesto"] is not None
    lineas = asiento(conn, fila["IdTransaccionCobro"])
    assert len(lineas) == 4
    assert (CUENTA_IMPUESTO, Decimal(0), Decimal(impuesto)) in lineas
    assert sum(x[1] for x in lineas) == sum(x[2] for x in lineas) == total


@pytest.mark.parametrize("tratamiento", ["EXENTA", "NO_SUJETA"])
def test_sin_impuesto_pero_con_constancia(
    conn: Connection, monkeypatch: pytest.MonkeyPatch, tratamiento: str
) -> None:
    lab = Laboratorio(conn, 100)
    lab.tratar(conn, tratamiento)
    cobrar(monkeypatch, lab)
    _, principal = lab.retirar(conn)
    fila = lab.registro(conn, principal)
    assert (fila["MontoAplicado"], fila["MontoImpuesto"]) == (2, 0)
    assert fila["IdComisionImpuesto"] and fila["PorcentajeImpuesto"] is None
    # La plantilla con impuesto sirve igual: la línea en cero se omite.
    assert len(asiento(conn, fila["IdTransaccionCobro"])) == 2


def test_exoneracion_total_no_necesita_tratamiento(
    conn: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    lab = Laboratorio(conn, 100)
    regla = conn.scalar(
        text("""SET NOCOUNT ON; DECLARE @i TABLE (Id int);
            INSERT Transacciones.ExoneracionComision
                (IdComision,PorcentajeExonerado,VigenciaDesde,Estado,CreadoPor)
            OUTPUT INSERTED.IdExoneracion INTO @i VALUES (:c,100,:d,'A',7); SELECT Id FROM @i"""),
        {"c": lab.comision, "d": INICIO},
    )
    cobrar(monkeypatch, lab, "0.00", regla)
    _, principal = lab.retirar(conn)
    fila = lab.registro(conn, principal)
    assert fila["Exonerada"] and fila["IdComisionImpuesto"] is None
    assert lab.saldo(conn) == 50


@pytest.mark.parametrize("falta", ["tratamiento", "porcentaje", "plantilla"])
def test_configuracion_incompleta_no_cobra_sin_impuesto(
    conn: Connection, monkeypatch: pytest.MonkeyPatch, falta: str
) -> None:
    lab = Laboratorio(conn, 100)
    cobrar(monkeypatch, lab)
    if falta != "tratamiento":
        lab.tratar(conn)
    if falta == "porcentaje":
        _poner(conn, PORCENTAJE, None)
    if falta == "plantilla":
        conn.execute(
            text(
                "UPDATE Contabilidad.PlantillaAsiento SET Estado=0"
                " WHERE CodigoPlantilla='CUENTAS_COMISION' AND Version=2"
            )
        )
    with pytest.raises(HTTPException, match="IMPUESTO_COMISION_NO_CONFIGURADO"):
        lab.retirar(conn)


def test_apagada_conserva_el_cobro_anterior(
    conn: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    lab = Laboratorio(conn, 100)
    lab.tratar(conn)
    _poner(conn, FUNCION, "false")
    cobrar(monkeypatch, lab)
    _, principal = lab.retirar(conn)
    fila = lab.registro(conn, principal)
    assert fila["MontoAplicado"] == 2 and fila["IdComisionImpuesto"] is None
    assert len(asiento(conn, fila["IdTransaccionCobro"])) == 2


def test_fondos_que_alcanzan_sin_impuesto_se_rechazan(
    conn: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    lab = Laboratorio(conn, 52)
    lab.tratar(conn)
    cobrar(monkeypatch, lab)
    assert lab.retirar(conn)[0] == "51"


def test_otro_canal_hereda_el_impuesto(
    conn: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """El retiro ATM (E10-01) autoriza con este núcleo: no necesita lógica propia."""
    lab = Laboratorio(conn, 100)
    lab.tratar(conn)
    cobrar(monkeypatch, lab)
    enviado: dict[str, Any] = {}
    monkeypatch.setattr(
        repository,
        "autorizar_operacion",
        lambda *_, **datos: enviado.update(datos) or {"CodigoRespuesta": "00"},
    )
    _, cobros = nucleo.autorizar(
        conn, "Retiro", lab.canal + 1000, lab.cuenta, Decimal(50), lab.ahora
    )
    assert cobros and cobros[0].impuesto
    assert cobros[0].impuesto.monto == Decimal("0.20")
    assert enviado["comision_aplicada"] == Decimal("2.20")


def test_transferencia_grava_a_cada_lado(
    conn: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    origen, destino = Laboratorio(conn, 100), Laboratorio(conn, 100)
    for lab in (origen, destino):
        lab.tratar(conn)
    conn.exec_driver_sql("""IF NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccion
            WHERE CodigoTipo='Transferencia_Enviada')
        INSERT Transacciones.TipoTransaccion (CodigoTipo,Nombre,Naturaleza,AfectaSaldo,Estado)
        VALUES ('Transferencia_Enviada','Transferencia ficticia','D',1,'A')""")
    principal = origen.insertar(
        conn,
        tipo_transaccion="Transferencia_Enviada",
        id_cuenta_destino=destino.cuenta,
    )
    for lab in (origen, destino):
        cobrar(monkeypatch, lab)
        _, cobros = nucleo.autorizar(
            conn, "Retiro", lab.canal, lab.cuenta, Decimal(1), lab.ahora
        )
        cobro_ventanilla.registrar(
            conn, principal, cobros or [], destino=lab is destino
        )
    assert origen.saldo(conn) == destino.saldo(conn) == Decimal("97.80")
    filas = conn.execute(
        text("""SELECT t.IdCuenta,c.MontoImpuesto FROM Transacciones.TransaccionComision c
            JOIN Transacciones.Transaccion t ON t.IdTransaccion=c.IdTransaccionCobro
            WHERE c.IdTransaccion=:id ORDER BY t.IdCuenta"""),
        {"id": principal},
    ).all()
    assert [tuple(f) for f in filas] == [
        (origen.cuenta, Decimal("0.20")),
        (destino.cuenta, Decimal("0.20")),
    ]


def test_el_reverso_usa_el_impuesto_original(
    conn: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    lab = Laboratorio(conn, 100)
    lab.tratar(conn)
    cobrar(monkeypatch, lab)
    _, principal = lab.retirar(conn)
    antes = lab.registro(conn, principal)
    id_cobro = antes["IdTransaccionCobro"]
    original = asiento(conn, id_cobro)
    _poner(conn, PORCENTAJE, "50")
    sis = conn.scalar(text("SELECT IdCanal FROM Canal.Canal WHERE CodigoCanal='SIS'"))
    reverso = lab.insertar(
        conn,
        tipo_operacion="Reverso",
        tipo_transaccion="Cobro_Comision",
        id_relacionada=id_cobro,
        id_jornada=None,
        id_canal=sis,
        monto=antes["MontoAplicado"],
        mti="0400",
    )
    (espejo,) = reversar_asientos_transaccion(
        conn, id_cobro, reverso, "Prueba", actor=9
    )
    lineas = conn.execute(
        text("""SELECT c.CodigoCuenta,
                CASE WHEN m.TipoMovimiento='CREDITO' THEN m.Monto ELSE 0 END,
                CASE WHEN m.TipoMovimiento='DEBITO' THEN m.Monto ELSE 0 END
            FROM Contabilidad.MovimientosContables m
            JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=m.IdCuentaContable
            WHERE m.IdAsientoContable=:id"""),
        {"id": espejo},
    )
    assert sorted(tuple(f) for f in lineas) == original
    assert lab.registro(conn, principal) == antes


def test_dos_retiros_simultaneos_no_sobregiran_por_el_impuesto(
    motor: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    with motor.begin() as conn:
        lab = Laboratorio(conn, 104)  # alcanza para dos retiros solo sin impuesto
        lab.tratar(conn)
    cobrar(monkeypatch, lab)
    barrera = Barrier(2)

    def retirar(_: int) -> str:
        with motor.begin() as conexion:
            barrera.wait(timeout=10)
            return lab.retirar(conexion)[0]

    with ThreadPoolExecutor(2) as hilos:
        assert sorted(hilos.map(retirar, range(2))) == ["00", "51"]
    with motor.connect() as conn:
        assert lab.saldo(conn) == Decimal("51.80")


def test_un_fallo_contable_revierte_comision_impuesto_y_saldo(
    motor: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    with motor.begin() as conn:
        lab = Laboratorio(conn, 100)
        lab.tratar(conn)
    cobrar(monkeypatch, lab)

    def fallar(*_: Any) -> int:
        raise cobro_ventanilla.ErrorContable("Fallo controlado")

    monkeypatch.setattr(cobro_ventanilla, "generar_asiento", fallar)
    with (
        pytest.raises(HTTPException, match="CONTABILIZACION_COMISION_RECHAZADA"),
        motor.begin() as conn,
    ):
        lab.retirar(conn)
    with motor.connect() as conn:
        assert lab.saldo(conn) == 100


def test_cambio_de_tratamiento_aprobado_y_vigencias(
    conn: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    lab = Laboratorio(conn, 100)
    lab.tratar(conn, "EXENTA")
    monkeypatch.setattr("app.modules.parametros.service.hoy", lambda: INICIO)
    manejador = tratamientos.ImpuestoDeComision()
    objetivo = tratamientos.Objetivo("ComisionImpuesto", str(lab.comision), None)
    plan = manejador.preparar(
        conn,
        objetivo,
        {
            "tratamiento": "GRAVADA",
            "tarifaIncluyeImpuesto": False,
            "vigenciaDesde": lab.ahora.date().isoformat(),
        },
        INICIO,
    )
    manejador.aplicar(conn, objetivo, plan.contenido, "user_x", randbelow(2**60) + 1)
    primera, segunda = tratamientos.listar(conn, lab.comision)
    assert primera.vigencia_hasta == segunda.vigencia_desde == lab.ahora.date()
    cobrar(monkeypatch, lab)
    _, principal = lab.retirar(conn)
    fila = lab.registro(conn, principal)
    assert fila["IdComisionImpuesto"] == segunda.id_comision_impuesto


@pytest.mark.parametrize(
    "cambio",
    [
        "UPDATE Transacciones.ComisionImpuesto SET Tratamiento='NO_SUJETA' WHERE IdComision=:c",
        "DELETE Transacciones.ComisionImpuesto WHERE IdComision=:c",
        """INSERT Transacciones.ComisionImpuesto (IdComision,Tratamiento,VigenciaDesde,IdSolicitud)
           VALUES (:c,'EXENTA','20270101',987654321987)""",
    ],
)
def test_el_tratamiento_es_inmutable_y_sin_solapes(
    conn: Connection, cambio: str
) -> None:
    lab = Laboratorio(conn, 100)
    lab.tratar(conn, "EXENTA")
    with pytest.raises(DBAPIError, match="57966"):
        conn.execute(text(cambio), {"c": lab.comision})


def test_migracion_repetible_y_con_guardas(motor: Engine) -> None:
    _migrar(motor, "up")
    with pytest.raises(pyodbc.Error, match="57965"):
        _migrar(motor, "up", "otra")
    with pytest.raises(pyodbc.Error, match="57965"):
        _migrar(motor, "down")
    with motor.connect() as conn:
        assert conn.scalar(
            text("SELECT OBJECT_ID('Transacciones.ComisionImpuesto','U')")
        )
