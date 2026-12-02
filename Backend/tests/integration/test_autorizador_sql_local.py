"""E7-01: usp_AutorizarOperacion (202612021400) contra SQL Server local.

1. Regresión de consumidores: ATM (consulta de saldo, transferencias, prevalidación de retiro)
   y cualquier llamador sin las capas nuevas obtienen exactamente la misma respuesta que con
   la versión anterior (202612011500), que se restaura con el `.down.sql` y se vuelve a subir.
2. Capas nuevas: institución con la misma precedencia que E1-11, fecha contable, cliente
   presente y exención de cupos solo para SIS con el tipo permitido en el catálogo.
"""

import os
from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import Connection, bindparam, text

from app.modules.cuentas import repository as cuentas_repo
from app.modules.transacciones import repository as trx_repo
from tests.integration.test_persona_ventanilla_sql_local import motor, nueva_cuenta

pytestmark = pytest.mark.skipif(
    os.getenv("E7_CAJ09_EXPORTACION_SQL") != "1",
    reason="Requiere la exportación institucional restaurada y la semilla CAJ-09.",
)

MIGRACION = (
    Path(__file__).resolve().parents[2]
    / "migrations/cooperativa/202612021400_e7401_autorizador_capas.up.sql"
)
MARCA = "E7401_AUTORIZADOR_CAPAS"
AHORA = datetime(2026, 12, 1, 10, 0)


def aplicar(conn: Connection, ruta: Path) -> None:
    conn.exec_driver_sql(
        "EXEC sys.sp_set_session_context N'migration_database', ?",
        (conn.scalar(text("SELECT DB_NAME()")),),
    )
    conn.exec_driver_sql(ruta.read_text(encoding="utf-8"))


def version_actual(conn: Connection) -> bool:
    return bool(
        conn.scalar(
            text("""
            SELECT CHARINDEX(:marca,
                OBJECT_DEFINITION(OBJECT_ID('Transacciones.usp_AutorizarOperacion')))
            """),
            {"marca": MARCA},
        )
    )


def autorizar(conn: Connection, cuenta: int, canal: int, tipo: str, monto: str, **kw):
    fila = trx_repo.autorizar_operacion(
        conn,
        cuenta,
        canal,
        tipo,
        Decimal(monto),
        fecha_hora=kw.pop("fecha", AHORA),
        **kw,
    )
    return (
        str(fila["CodigoRespuesta"]).strip(),
        fila["Mensaje"],
        Decimal(str(fila["Comision"] or 0)),
        fila.get("RequiereAprobacion"),
        fila.get("CapaLimite"),
    )


@pytest.fixture
def lab() -> Iterator[dict]:
    engine = motor()
    with engine.begin() as conn:
        assert conn.scalar(
            text("SELECT CONVERT(int,SERVERPROPERTY('EngineEdition'))")
        ) not in (5, 8), "Solo SQL Server local"
        if not version_actual(conn):
            pytest.skip("Falta 202612021400 en el laboratorio.")
        activa = nueva_cuenta(conn, "Activa")
        inactiva = nueva_cuenta(conn, "Inactiva")
        conn.execute(
            text("UPDATE Cuentas.Cuenta SET Saldo=1000 WHERE IdCuenta IN (:a,:b)"),
            {"a": activa, "b": inactiva},
        )
        datos = {
            "engine": engine,
            "activa": activa,
            "inactiva": inactiva,
            "titular": conn.scalar(
                text("SELECT IdCliente FROM Cuentas.Cuenta WHERE IdCuenta=:id"),
                {"id": activa},
            ),
            "vent": conn.scalar(
                text("SELECT IdCanal FROM Canal.Canal WHERE CodigoCanal='VENT'")
            ),
            "sis": conn.scalar(
                text("SELECT IdCanal FROM Canal.Canal WHERE CodigoCanal='SIS'")
            ),
            "fecha": conn.scalar(
                text(
                    "SELECT IdFechaContable FROM Contabilidad.FechaContable WHERE Fecha='20261201'"
                )
            ),
        }
    try:
        yield datos
    finally:
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE Cuentas.Cuenta SET Saldo=0 WHERE IdCuenta IN (:a,:b)"),
                {"a": activa, "b": inactiva},
            )
            if not version_actual(conn):
                aplicar(conn, MIGRACION)
        engine.dispose()


def test_regresion_de_consumidores_sin_capas(lab: dict) -> None:
    """Misma respuesta con la versión nueva y con la anterior para la llamada de ATM."""
    a, i, vent = lab["activa"], lab["inactiva"], lab["vent"]
    escenarios = [
        (a, vent, "Retiro", "0.00", {}),  # forma de la consulta de saldo ATM (monto 0)
        (a, vent, "Deposito", "10.00", {}),
        (a, vent, "Retiro", "10.00", {}),  # prevalidación de retiro / transferencia ATM
        (a, vent, "Retiro", "600.00", {}),  # 61: supera el monto por operación
        (a, vent, "Retiro", "1500.00", {}),  # 51: fondos
        (i, vent, "Retiro", "10.00", {}),  # 05: cuenta no activa
        (2147483646, vent, "Retiro", "10.00", {}),  # 14: no existe
        (a, vent, "Retiro", "10.00", {"comision_aplicada": Decimal("1.00")}),
        (a, vent, "Cobro_Comision", "5.00", {}),
        (a, lab["sis"], "Retiro", "10.00", {}),  # SIS sin el tipo en el catálogo
    ]

    def correr() -> list[tuple]:
        resultados = []
        with lab["engine"].connect() as conn:
            for cuenta, canal, tipo, monto, kw in escenarios:
                with conn.begin() as trx:
                    resultados.append(
                        autorizar(conn, cuenta, canal, tipo, monto, **kw)[:3]
                    )
                    trx.rollback()
        return resultados

    nueva = correr()
    with lab["engine"].begin() as conn:
        aplicar(conn, MIGRACION.with_name(MIGRACION.name.replace(".up.", ".down.")))
        assert not version_actual(conn)
    anterior = correr()
    with lab["engine"].begin() as conn:
        aplicar(conn, MIGRACION)
        assert version_actual(conn)
    assert nueva == anterior
    assert [r[0] for r in nueva] == [
        "00",
        "00",
        "00",
        "61",
        "51",
        "05",
        "14",
        "00",
        "00",
        "05",
    ]


def test_sis_sin_cupos_solo_con_el_tipo_permitido(lab: dict) -> None:
    with lab["engine"].begin() as conn:
        conn.execute(
            text("""
            IF NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccionCanal
                           WHERE CodigoTipo='Deposito' AND IdCanal=:sis)
                INSERT Transacciones.TipoTransaccionCanal
                    (CodigoTipo,IdCanal,Permitido,CodigoProcesamiento,CodigoTipoAsiento,
                     CodigoMovimientoCaja,PrefijoComprobante)
                VALUES ('Deposito',:sis,1,'210000','CAJA_DEPOSITO',NULL,'SIS');
            """),
            {"sis": lab["sis"]},
        )
    with lab["engine"].connect() as conn, conn.begin() as trx:
        # Deposito permitido en SIS: sin cupo de producto para SIS, igual se aprueba.
        assert (
            autorizar(conn, lab["activa"], lab["sis"], "Deposito", "10.00")[0] == "00"
        )
        # Retiro no permitido en SIS: exige cupo y no hay → 05.
        codigo, mensaje, *_ = autorizar(
            conn, lab["activa"], lab["sis"], "Retiro", "10.00"
        )
        assert (codigo, mensaje) == ("05", "Canal sin cupo vigente del producto.")
        # Fondos y estado siguen aplicando en SIS.
        conn.execute(
            text("""
            IF NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccionCanal
                           WHERE CodigoTipo='Retiro' AND IdCanal=:sis)
                INSERT Transacciones.TipoTransaccionCanal
                    (CodigoTipo,IdCanal,Permitido,CodigoProcesamiento,CodigoTipoAsiento,
                     CodigoMovimientoCaja,PrefijoComprobante)
                VALUES ('Retiro',:sis,1,'010000','CAJA_RETIRO',NULL,'SIS');
            """),
            {"sis": lab["sis"]},
        )
        assert (
            autorizar(conn, lab["activa"], lab["sis"], "Retiro", "1500.00")[0] == "51"
        )
        assert (
            autorizar(conn, lab["inactiva"], lab["sis"], "Retiro", "10.00")[0] == "05"
        )
        assert autorizar(conn, lab["activa"], lab["sis"], "Retiro", "600.00")[0] == "00"
        trx.rollback()


def test_capa_institucional_misma_precedencia_que_e111(lab: dict) -> None:
    vent, cuenta = lab["vent"], lab["activa"]
    with lab["engine"].begin() as conn:
        ids = [
            conn.scalar(
                text("""
                INSERT Parametros.LimiteOperacion
                    (CodigoTipoTransaccion,IdCanal,GrupoID,IdAgencia,MontoRequiereAprobacion,
                     MontoMaximoOperacion,VigenciaDesde)
                OUTPUT inserted.IdLimiteOperacion
                VALUES ('Retiro',:canal,:grupo,:agencia,:aprobar,:maximo,:desde)
                """),
                {
                    "canal": vent,
                    "grupo": g,
                    "agencia": ag,
                    "aprobar": ap,
                    "maximo": mx,
                    "desde": desde,
                },
            )
            for g, ag, ap, mx, desde in (
                # Varios grupos: Id menor pero vigencia más reciente (gana por VigenciaDesde).
                (72, "001", 8, 58, "20210101"),
                (None, None, 40, 90, "20200101"),
                (71, None, 30, 80, "20200101"),
                (None, "001", 20, 70, "20200101"),
                (71, "001", 10, 60, "20200101"),
                # Mismo alcance y desde que el de 71: gana el IdLimiteOperacion mayor.
                (72, None, 25, 85, "20200101"),
            )
        ]
    # Cada caso: (grupos del usuario, agencia, máximo esperado). El SP y limite_institucional
    # deben elegir la misma fila, sin importar el orden de los grupos.
    try:
        casos = [
            ((), None, 90),
            ((71,), None, 80),
            ((71, 72), None, 85),
            ((72, 71), None, 85),
            ((), "001", 70),
            ((71,), "001", 60),
            ((72,), "001", 58),
            ((71, 72), "001", 58),
            ((72, 71), "001", 58),
            ((73,), "001", 70),
        ]
        with lab["engine"].connect() as conn:
            for grupos, agencia, esperado in casos:
                with conn.begin() as trx:
                    elegido = cuentas_repo.limite_institucional(
                        conn,
                        vent,
                        AHORA.date(),
                        tipo="Retiro",
                        grupo=grupos or None,
                        agencia=agencia or "",
                    )
                    assert elegido is not None
                    maximo = Decimal(elegido["MontoMaximoOperacion"])
                    assert maximo == esperado, (grupos, agencia, maximo)
                    umbral = Decimal(elegido["MontoRequiereAprobacion"])
                    capas = trx_repo.CapasAutorizacion(
                        id_fecha_contable=lab["fecha"],
                        aplicar_limite_institucional=True,
                        grupos_limite=grupos,
                        id_agencia_limite=agencia,
                    )
                    tope = autorizar(
                        conn, cuenta, vent, "Retiro", str(maximo), capas=capas
                    )
                    assert tope[0] == "00" and tope[3] is True, (grupos, agencia, tope)
                    bajo = autorizar(
                        conn, cuenta, vent, "Retiro", str(umbral - 1), capas=capas
                    )
                    assert bajo[3] is False
                    sobre = autorizar(
                        conn, cuenta, vent, "Retiro", str(maximo + 1), capas=capas
                    )
                    assert sobre[0] == "61" and sobre[4] == "INSTITUCION", sobre
                    trx.rollback()
    finally:
        with lab["engine"].begin() as conn:
            conn.execute(
                text(
                    "DELETE Parametros.LimiteOperacion WHERE IdLimiteOperacion IN :ids"
                ).bindparams(bindparam("ids", expanding=True)),
                {"ids": ids},
            )


def test_fecha_contable_y_cliente_presente(lab: dict) -> None:
    vent, cuenta = lab["vent"], lab["activa"]
    antes_de_vigencia = datetime(
        2026, 11, 29, 10
    )  # el cupo del producto rige desde el 30
    with lab["engine"].begin() as conn:
        inactivo = conn.scalar(
            text("""
            INSERT Clientes.Cliente
                (Identificacion,TipoDocumento,TipoCliente,Nombres,Apellidos,Genero,EstadoCivil,
                 FechaNacimiento,TelefonoCelular,ConsentimientoDatos,FechaConsentimiento,
                 CreadoPor,Estado)
            OUTPUT inserted.IdCliente
            VALUES (:doc,'P','Natural','Inactivo','Ficticio E7','F','Soltero','19900101',
                    '0000000000',1,SYSUTCDATETIME(),7,'Inactivo')
            """),
            {"doc": f"E7I{uuid4().hex[:7].upper()}"},
        )
    with lab["engine"].connect() as conn, conn.begin() as trx:
        # Sin fecha contable: la ventana es el día calendario (sin cupo vigente → 05).
        assert (
            autorizar(conn, cuenta, vent, "Retiro", "10", fecha=antes_de_vigencia)[0]
            == "05"
        )
        # Con fecha contable: los cupos se evalúan para ese día contable.
        capas = trx_repo.CapasAutorizacion(
            id_fecha_contable=lab["fecha"], aplicar_limite_institucional=False
        )
        assert (
            autorizar(
                conn,
                cuenta,
                vent,
                "Retiro",
                "10",
                fecha=antes_de_vigencia,
                capas=capas,
            )[0]
            == "00"
        )
        # Cliente presente: el titular Activo pasa; uno Inactivo o inexistente, no.
        for presentante, esperado in (
            (lab["titular"], "00"),
            (inactivo, "05"),
            (2147483646, "05"),
        ):
            capas = trx_repo.CapasAutorizacion(
                id_fecha_contable=lab["fecha"],
                aplicar_limite_institucional=False,
                id_cliente_presentante=presentante,
            )
            codigo, mensaje, *_ = autorizar(
                conn, cuenta, vent, "Retiro", "10", capas=capas
            )
            assert codigo == esperado, (presentante, mensaje)
        # En créditos el presentante no se exige (depósitos de terceros).
        capas = trx_repo.CapasAutorizacion(
            id_fecha_contable=lab["fecha"],
            aplicar_limite_institucional=False,
            id_cliente_presentante=inactivo,
        )
        assert autorizar(conn, cuenta, vent, "Deposito", "10", capas=capas)[0] == "00"
        trx.rollback()
