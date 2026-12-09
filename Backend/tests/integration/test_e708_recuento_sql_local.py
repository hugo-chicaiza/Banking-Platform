"""Recuento e invalidación del cuadre sobre una copia local del laboratorio E7.

La copia conserva las restricciones institucionales de `Caja.CuadreCaja`. Se indica en
`E708_RECUENTO_BASE_LOCAL` y la prueba le aplica la migración y las plantillas ficticias.
"""

import os
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from random import randrange
from threading import Barrier
from typing import Any, cast
from uuid import uuid4

import pyodbc
import pytest
from fastapi import HTTPException
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.pool import NullPool

from app.core.security import audit
from app.modules.caja import dotaciones, inventario, recuento, service
from app.modules.caja.schemas import (
    AutorizacionCuadre,
    BorradorConteo,
    ConteoFisico,
    CuadreCajaCreate,
    DevolucionRequest,
    SolicitarDotacion,
)
from tests.caja_contexto import usuario
from tests.e7_jornadas import jornada_nueva

BASE = os.getenv("E708_RECUENTO_BASE_LOCAL", "")
pytestmark = pytest.mark.skipif(
    os.getenv("E708_RECUENTO_SQL_LOCAL") != "1"
    or not re.fullmatch(r"CooperativaDB_\w*Limpio\w*_Lab\w*", BASE),
    reason="Requiere una copia local limpia del laboratorio E7.",
)
MIGRACION = (
    Path(__file__).resolve().parents[2]
    / "migrations/cooperativa/202612081600_e708_diferencia_sin_autorizar"
)
SUPERVISOR = 9
IP = "127.0.0.1"
SEMILLA = """
SET NOCOUNT ON;
IF NOT EXISTS (SELECT 1 FROM Contabilidad.CuentasContables WHERE CodigoCuenta='11010505')
    INSERT Contabilidad.CuentasContables (CodigoCuenta,NombreCuenta,Naturaleza)
    VALUES ('11010505','Boveda de prueba','DEUDORA'),('16909099','Faltante de prueba','DEUDORA'),
           ('25909099','Sobrante de prueba','ACREEDORA');
DECLARE @nuevas TABLE (Codigo varchar(30),Debe varchar(10),Haber varchar(10),Importe varchar(20));
INSERT @nuevas
SELECT v.Codigo,v.Debe,v.Haber,v.Importe FROM (VALUES
    ('DOT_CAJA','11010510','11010505','PRINCIPAL'),('DEV_CAJA','11010505','11010510','PRINCIPAL'),
    ('CAJA_FALTANTE','16909099','11010510','DIFERENCIA'),
    ('CAJA_SOBRANTE','11010510','25909099','DIFERENCIA')) v(Codigo,Debe,Haber,Importe)
WHERE NOT EXISTS (SELECT 1 FROM Contabilidad.PlantillaAsiento p WHERE p.CodigoPlantilla=v.Codigo);
INSERT Contabilidad.TiposAsiento (Codigo,Nombre,Descripcion)
SELECT Codigo,Codigo,'Fixture E7-08' FROM @nuevas;
INSERT Contabilidad.PlantillaAsiento
    (CodigoPlantilla,IdConceptoContable,Origen,IdTipoAsiento,Nombre,Estado,VigenciaDesde)
SELECT n.Codigo,2,'CAJA',t.IdTipoAsiento,n.Codigo,1,'20261130'
FROM @nuevas n JOIN Contabilidad.TiposAsiento t ON t.Codigo=n.Codigo;
INSERT Contabilidad.PlantillaAsientoDetalle
    (IdPlantillaAsiento,Orden,IdCuentaContable,TipoMovimiento,ComponenteImporte,OrigenCuenta)
SELECT p.IdPlantillaAsiento,x.Orden,c.IdCuentaContable,x.Lado,n.Importe,'FIJA'
FROM @nuevas n
JOIN Contabilidad.PlantillaAsiento p ON p.CodigoPlantilla=n.Codigo
CROSS APPLY (VALUES (1,'DEBITO',n.Debe),(2,'CREDITO',n.Haber)) x(Orden,Lado,Cuenta)
JOIN Contabilidad.CuentasContables c ON c.CodigoCuenta=x.Cuenta;
UPDATE Boveda.Boveda SET SaldoActual=100000,LimiteMaximo=10000000 WHERE CodigoBoveda='E7LAB';
IF NOT EXISTS (SELECT 1 FROM Boveda.BovedaDenominacion)
    INSERT Boveda.BovedaDenominacion (IdBoveda,IdDenominacion,CantidadActual,FechaActualizacion)
    SELECT b.IdBoveda,d.IdDenominacion,10000,SYSDATETIME()
    FROM Boveda.Boveda b CROSS JOIN Catalogo.Denominacion d
    WHERE b.CodigoBoveda='E7LAB' AND d.Valor=10;
"""


def _migrar(motor: Engine, sentido: str) -> None:
    sql = MIGRACION.with_suffix(f".{sentido}.sql").read_text(encoding="utf-8")
    db = cast(pyodbc.Connection, motor.raw_connection())
    try:
        cursor = db.cursor()
        cursor.execute("EXEC sys.sp_set_session_context N'migration_database', ?", BASE)
        cursor.execute("SET NOCOUNT ON;" + sql)
        while cursor.nextset():
            pass
        db.commit()
    finally:
        db.close()


@pytest.fixture(scope="module")
def motor():
    engine = create_engine(
        "mssql+pyodbc://",
        creator=lambda: pyodbc.connect(
            "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
            f"DATABASE={BASE};Trusted_Connection=yes;TrustServerCertificate=yes;"
        ),
        poolclass=NullPool,
    )
    with engine.begin() as conn:
        conn.exec_driver_sql(SEMILLA)
    _migrar(engine, "up")
    yield engine
    engine.dispose()


@pytest.fixture(autouse=True)
def identidad(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(audit, "registrar", lambda evento: None)
    monkeypatch.setattr(
        service.repo,
        "autorizadores_dotacion",
        lambda agencia, solicitante, actor=None: [{"UsuarioID": SUPERVISOR}],
    )


class Caja:
    """Jornada nueva de $500 con su cuadre, operada por los servicios reales."""

    def __init__(self, motor: Engine, trazada: bool) -> None:
        self.motor = motor
        self.cajero = randrange(300_000_000, 2_000_000_000)
        with motor.begin() as conn:
            self.id = jornada_nueva(conn, self.cajero, Decimal(500))
            self.diez = conn.scalar(
                text("SELECT IdDenominacion FROM Catalogo.Denominacion WHERE Valor=10")
            )
            self.boveda = conn.scalar(
                text("SELECT IdBoveda FROM Boveda.Boveda WHERE CodigoBoveda='E7LAB'")
            )
            dotacion = conn.scalar(
                text(
                    "SELECT IdDotacionCaja FROM Caja.DotacionesCaja WHERE IdJornadaCaja=:j"
                ),
                {"j": self.id},
            )
            if trazada:
                conn.execute(
                    text("""INSERT Caja.DotacionCajaDenominacion
                        (IdDotacionCaja,IdDenominacion,Cantidad) VALUES (:d,:p,50)"""),
                    {"d": dotacion, "p": self.diez},
                )
                inventario.iniciar(conn, self.id, dotacion)
        with motor.connect() as conn:
            self.id_cuadre = service.generar_cuadre(
                conn,
                usuario("CAJERO"),
                self.cajero,
                self.id,
                CuadreCajaCreate.model_validate({}),
                IP,
            ).id_cuadre_caja

    def piezas(self, n: int) -> list[dict[str, Any]]:
        return [{"idDenominacion": self.diez, "cantidad": n}]

    def borrador(self, n: int) -> None:
        datos = BorradorConteo.model_validate({"desglose": self.piezas(n)})
        with self.motor.connect() as conn:
            service.borrador_conteo(
                conn, usuario("CAJERO"), self.cajero, self.id, datos
            )

    def contar(self, monto: int):
        datos = ConteoFisico.model_validate({"saldoFinalFisico": str(monto)})
        with self.motor.connect() as conn:
            return service.registrar_conteo(
                conn, usuario("CAJERO"), self.cajero, self.id, datos, IP
            )

    def autorizar(self):
        datos = AutorizacionCuadre.model_validate({"observaciones": "Verificado"})
        with self.motor.connect() as conn:
            return service.autorizar_cuadre(
                conn, usuario("SUPERVISOR"), SUPERVISOR, self.id, datos, IP
            )

    def pedir_dotacion(self, n: int = 2) -> int:
        datos = SolicitarDotacion.model_validate(
            {
                "idBoveda": self.boveda,
                "autorizadoPor": SUPERVISOR,
                "tipoDotacion": "ADICIONAL",
                "desglose": self.piezas(n),
            }
        )
        with self.motor.connect() as conn:
            return dotaciones.solicitar(
                conn, usuario("CAJERO"), self.cajero, self.id, datos, uuid4().hex, IP
            ).id_solicitud

    def dotar(self, solicitud: int):
        with self.motor.connect() as conn:
            return dotaciones.confirmar(
                conn, usuario("SUPERVISOR"), SUPERVISOR, solicitud, IP
            )

    def devolucion(self, n: int) -> DevolucionRequest:
        return DevolucionRequest.model_validate(
            {
                "idCuadreCaja": self.id_cuadre,
                "idBovedaDestino": self.boveda,
                "autorizadoPor": SUPERVISOR,
                "desglose": self.piezas(n),
            }
        )

    def cerrar(self):
        with self.motor.connect() as conn:
            return service.cerrar_jornada(
                conn, usuario("CAJERO"), self.cajero, self.id, IP
            )

    def cuadre(self) -> dict[str, Any]:
        with self.motor.connect() as conn:
            fila = service.repo.obtener_cuadre_de_jornada(conn, self.id)
            assert fila is not None
            return dict(fila)

    def asientos(self) -> list[tuple[str, str, Decimal]]:
        """Originales de diferencia: clave, estado y monto."""
        with self.motor.connect() as conn:
            return [
                tuple(f)
                for f in conn.execute(
                    text("""SELECT ClaveEventoContable,Estado,TotalDebito
                        FROM Contabilidad.AsientoContable
                        WHERE ClaveEventoContable=:k OR ClaveEventoContable LIKE :k+':%'
                        ORDER BY IdAsientoContable"""),
                    {"k": f"DIFERENCIA_CUADRE_CAJA:{self.id_cuadre}"},
                )
            ]


def codigo(accion: Callable[[], Any]) -> str:
    with pytest.raises(HTTPException) as error:
        accion()
    return cast(dict[str, str], error.value.detail)["code"]


def test_migracion_permite_contar_diferencias(motor: Engine) -> None:
    caja = Caja(motor, trazada=False)
    _migrar(motor, "down")
    try:
        with pytest.raises(IntegrityError, match="CK_CuadreCaja_AutorizadorDiferencia"):
            caja.contar(490)
    finally:
        _migrar(motor, "up")
    _migrar(motor, "up")
    assert caja.contar(490).estado_cuadre == "FALTANTE"
    with pytest.raises(DBAPIError, match="57963"), motor.begin() as conn:
        conn.execute(
            text(
                "UPDATE Caja.JornadasCaja SET Estado='CERRADA' WHERE IdJornadaCaja=:j"
            ),
            {"j": caja.id},
        )
    with pytest.raises(pyodbc.Error, match="57963"):
        _migrar(motor, "down")
    assert caja.autorizar().id_autorizado_por == SUPERVISOR


@pytest.mark.parametrize("trazada", [True, False], ids=["inventario", "historica"])
@pytest.mark.parametrize("piezas", [49, 51], ids=["faltante", "sobrante"])
def test_recuento_completo(motor: Engine, trazada: bool, piezas: int) -> None:
    caja = Caja(motor, trazada)
    # Un borrador que quedó sin confirmar no bloquea el conteo siguiente.
    caja.borrador(40)
    esperado = "DESGLOSE_REQUERIDO" if trazada else "CONTEO_NO_COINCIDE_CON_BORRADOR"
    assert codigo(lambda: caja.contar(500)) == esperado
    caja.borrador(50)
    assert caja.contar(500).estado_cuadre == "CUADRADO"

    # Recuento antes de autorizar, con la secuencia del cliente.
    if trazada:
        assert codigo(lambda: caja.contar(piezas * 10)) == "DESGLOSE_REQUERIDO"
    caja.borrador(piezas)
    assert caja.contar(piezas * 10).diferencia_dinero == (piezas - 50) * 10
    caja.autorizar()
    assert codigo(lambda: caja.borrador(50)) == "BORRADOR_CONTEO_NO_EDITABLE"
    assert codigo(lambda: caja.contar(500)) == "CUADRE_YA_CERRADO"
    assert codigo(caja.autorizar) == "CUADRE_YA_AUTORIZADO"

    # La dotación posterior invalida el conteo, la autorización y su asiento.
    clave = f"DIFERENCIA_CUADRE_CAJA:{caja.id_cuadre}"
    assert caja.asientos() == [(clave, "CONTABILIZADO", 10)]
    solicitud = caja.pedir_dotacion()
    caja.dotar(solicitud)
    assert caja.dotar(solicitud)[1] is True
    pendiente = caja.cuadre()
    assert pendiente["EstadoCuadre"] == "PENDIENTE"
    assert pendiente["SaldoFinalFisico"] is pendiente["IdAutorizadoPor"] is None
    assert caja.asientos() == [(clave, "REVERSADO", 10)]
    assert codigo(caja.autorizar) == "CUADRE_PENDIENTE_DE_CONTEO"
    assert codigo(caja.cerrar) == "CUADRE_PENDIENTE_DE_CONTEO"
    if trazada:
        with motor.connect() as conn:
            assert inventario.conteo_confirmado(conn, caja.id) is None

    # La misma diferencia otra vez genera un asiento nuevo, no reutiliza el reversado.
    final = piezas + 2
    caja.borrador(final)
    caja.contar(final * 10)
    caja.autorizar()
    assert caja.asientos() == [
        (clave, "REVERSADO", 10),
        (f"{clave}:2", "CONTABILIZADO", 10),
    ]

    datos, idempotencia = caja.devolucion(final), uuid4().hex
    with motor.connect() as conn:
        service.solicitar_devolucion(
            conn, usuario("CAJERO"), caja.cajero, caja.id, datos, idempotencia, IP
        )
    tardia = caja.pedir_dotacion()
    with motor.connect() as conn:
        service.registrar_devolucion(
            conn, usuario("SUPERVISOR"), SUPERVISOR, caja.id, datos, IP, idempotencia
        )
    assert codigo(lambda: caja.dotar(tardia)) == "CUADRE_YA_DEVUELTO"
    caja.cerrar()
    cerrado, asientos = caja.cuadre(), caja.asientos()
    assert codigo(lambda: caja.borrador(50)) == "BORRADOR_CONTEO_NO_EDITABLE"
    assert codigo(lambda: caja.contar(500)) == "CUADRE_YA_CERRADO"
    assert (caja.cuadre(), caja.asientos()) == (cerrado, asientos)
    with motor.connect() as conn:
        eventos = conn.scalars(
            text("""SELECT Contenido FROM Auditoria.EventoPendiente
                WHERE Contenido LIKE :c AND CodigoEvento IN ('REGISTRAR_CONTEO','REGISTRAR_DOTACION')"""),
            {"c": f'%"idCuadreCaja"%{caja.id_cuadre}%'},
        ).all()
    assert any("idAsientoReversado" in e and "conteoInvalidado" in e for e in eventos)


def test_devolucion_final_compromete_el_conteo(motor: Engine) -> None:
    caja = Caja(motor, trazada=True)
    caja.borrador(50)
    caja.contar(500)
    clave = uuid4().hex
    with motor.connect() as conn:
        service.solicitar_devolucion(
            conn,
            usuario("CAJERO"),
            caja.cajero,
            caja.id,
            caja.devolucion(50),
            clave,
            IP,
        )
    assert codigo(lambda: caja.borrador(49)) == "DEVOLUCIONES_PENDIENTES"
    assert codigo(lambda: caja.contar(490)) == "DEVOLUCIONES_PENDIENTES"
    with motor.connect() as conn:
        service.cancelar_solicitud_devolucion(
            conn, usuario("CAJERO"), caja.cajero, caja.id, clave, IP
        )
    caja.borrador(49)
    assert caja.contar(490).estado_cuadre == "FALTANTE"
    # Un conteo en cero no tiene piezas que declarar: ignora el borrador anterior.
    caja.borrador(49)
    assert caja.contar(0).saldo_final_fisico == 0


@pytest.mark.parametrize("trazada", [True, False], ids=["inventario", "historica"])
@pytest.mark.parametrize("ronda", range(6))
def test_concurrencia(motor: Engine, trazada: bool, ronda: int) -> None:
    caja = Caja(motor, trazada)
    caja.borrador(49)
    caja.contar(490)
    if ronda % 2:
        caja.autorizar()
    solicitud = caja.pedir_dotacion()

    def recontar() -> None:
        caja.borrador(51)
        caja.contar(510)

    acciones = [
        caja.autorizar,
        caja.autorizar,
        recontar,
        lambda: caja.borrador(48),
        lambda: caja.dotar(solicitud),
        lambda: caja.dotar(solicitud),
    ]
    barrera = Barrier(len(acciones))

    def ejecutar(accion: Callable[[], Any]) -> None:
        barrera.wait(timeout=15)
        try:
            accion()
        except HTTPException:
            pass  # Un conflicto de negocio es válido; un error de SQL no.

    with ThreadPoolExecutor(len(acciones)) as pool:
        for tarea in [pool.submit(ejecutar, a) for a in acciones]:
            tarea.result(timeout=60)

    cuadre = caja.cuadre()
    activos = [a for a in caja.asientos() if a[1] == "CONTABILIZADO"]
    with motor.connect() as conn:
        totales = service.totales_cuadre_jornada(conn, caja.id)
    if cuadre["SaldoFinalFisico"] is not None:
        assert recuento.vigente(totales, cuadre)
    if cuadre["IdAutorizadoPor"] is not None and cuadre["DiferenciaDinero"]:
        assert [a[2] for a in activos] == [abs(cuadre["DiferenciaDinero"])]
    else:
        assert activos == []
    assert totales["TotalDotaciones"] == 20
