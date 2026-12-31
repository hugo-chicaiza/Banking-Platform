"""Prueba SQL local de l?mites compartidos (SEG-I02)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from pathlib import Path
from threading import Barrier

from sqlalchemy import text

from scripts.lab_seguridad_db import crear_base, entidad, migrar, motor

BACKEND = Path(__file__).resolve().parents[1]
FECHA = date(2026, 12, 28)
MONTO = Decimal("150.00")


def preparar_cooperativa(nombre, db, migracion):
    with db.begin() as conn:
        for esquema in (
            "Parametros",
            "Clientes",
            "Cuentas",
            "Contabilidad",
            "Transacciones",
            "Aislamiento",
        ):
            conn.exec_driver_sql(f"CREATE SCHEMA [{esquema}] AUTHORIZATION dbo")
        conn.exec_driver_sql("""
            CREATE TABLE Clientes.Cliente (
                IdCliente int NOT NULL, IdEntidad smallint NOT NULL,
                PRIMARY KEY (IdCliente, IdEntidad)
            );
            CREATE TABLE Cuentas.Cuenta (
                IdCuenta int NOT NULL, IdEntidad smallint NOT NULL, IdCliente int NOT NULL,
                PRIMARY KEY (IdCuenta, IdEntidad)
            );
            CREATE TABLE Contabilidad.FechaContable (
                IdFechaContable int NOT NULL, IdEntidad smallint NOT NULL, Fecha date NOT NULL,
                PRIMARY KEY (IdFechaContable, IdEntidad)
            );
            CREATE TABLE Transacciones.Transaccion (
                IdTransaccion bigint IDENTITY PRIMARY KEY, IdEntidad smallint NOT NULL,
                IdCuenta int NOT NULL, IdFechaContable int NOT NULL, IdCanal int NOT NULL,
                TipoTransaccion varchar(30) NOT NULL, TipoOperacion varchar(20) NOT NULL,
                Estado varchar(20) NOT NULL, Monto decimal(18,2) NOT NULL
            );
            CREATE TABLE Transacciones.TransaccionPersona (
                IdTransaccion bigint PRIMARY KEY, IdEntidad smallint NOT NULL, IdCliente int NOT NULL
            );
            CREATE TABLE Parametros.LimiteOperacion (
                IdLimiteOperacion int IDENTITY PRIMARY KEY, IdEntidad smallint NOT NULL,
                CodigoTipoTransaccion varchar(30) NOT NULL, IdCanal int NOT NULL,
                GrupoID int NULL, IdAgencia char(3) NULL, MontoRequiereAprobacion decimal(18,2) NULL,
                MontoMaximoOperacion decimal(18,2) NULL, MontoMaximoDiario decimal(18,2) NULL,
                VigenciaDesde date NOT NULL, VigenciaHasta date NULL, Estado char(1) NOT NULL
            );
            CREATE UNIQUE INDEX UX_LimiteOperacion_Alcance ON Parametros.LimiteOperacion
                (IdEntidad, CodigoTipoTransaccion, IdCanal, GrupoID, IdAgencia, VigenciaDesde)
                WHERE Estado = 'A';
            CREATE INDEX IX_LimiteOperacion_Vigente ON Parametros.LimiteOperacion
                (CodigoTipoTransaccion, IdCanal, VigenciaDesde)
                WHERE Estado = 'A';
            INSERT Clientes.Cliente VALUES (31, 1), (31, 2);
            INSERT Cuentas.Cuenta VALUES (5, 1, 31), (5, 2, 31), (6, 1, 31), (6, 2, 31);
            INSERT Contabilidad.FechaContable VALUES (7, 1, '20261228'), (7, 2, '20261228');
        """)
        conn.exec_driver_sql("""
            CREATE FUNCTION Aislamiento.fn_Filtro(@IdEntidad smallint)
                RETURNS TABLE WITH SCHEMABINDING AS RETURN
                SELECT 1 AS Visible
                WHERE CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad')) = @IdEntidad;
        """)
        conn.exec_driver_sql("""
            CREATE SECURITY POLICY Aislamiento.Laboratorio
                ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Parametros.LimiteOperacion,
                ADD BLOCK PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Parametros.LimiteOperacion
                WITH (STATE = ON);
        """)
        entidad(conn, 1)
        conn.exec_driver_sql("""
            INSERT Parametros.LimiteOperacion
                (IdEntidad, CodigoTipoTransaccion, IdCanal, MontoMaximoDiario, VigenciaDesde, Estado)
            VALUES (1, 'Retiro', 1, 500, '20261228', 'A');
        """)
        migrar(conn, nombre, migracion)
        heredado = conn.exec_driver_sql("""
            SELECT MontoMaximoDiario FROM Parametros.LimiteOperacion WHERE IdCanal = 1
        """).scalar_one()
        if heredado != 500:
            raise AssertionError(f"El límite anterior cambió a {heredado}.")

        # Comprueba las dos direcciones con datos heredados, antes de sembrar límites nuevos.
        migrar(
            conn, nombre, migracion.with_name(migracion.name.replace(".up.", ".down."))
        )
        migrar(conn, nombre, migracion)

        for numero in (1, 2):
            entidad(conn, numero)
            conn.execute(
                text("""
                    INSERT Parametros.LimiteOperacion
                        (IdEntidad, CodigoTipoTransaccion, IdCanal, IdClienteLimite,
                         MontoMaximoDiario, VigenciaDesde, Estado)
                    VALUES (:entidad, 'Retiro', NULL, NULL, 200, :fecha, 'A'),
                           (:entidad, 'Retiro', NULL, 31, 200, :fecha, 'A')
                """),
                {"entidad": numero, "fecha": FECHA},
            )


def probar_limites():
    from app.modules.parametros import limites_retiro

    nombre = crear_base("BankSegQaCoop")
    db = motor(nombre)
    migracion = (
        BACKEND / "migrations/cooperativa/202612281100_seg_i02_limites_retiro.up.sql"
    )
    try:
        preparar_cooperativa(nombre, db, migracion)

        def retiro(numero, canal, cuenta, *, sincronizar=None):
            with db.begin() as conn:
                entidad(conn, numero)
                if sincronizar is not None:
                    sincronizar.wait(timeout=10)
                conn.execute(
                    text("""
                        SELECT IdCuenta FROM Cuentas.Cuenta WITH (UPDLOCK, HOLDLOCK)
                        WHERE IdEntidad = :entidad AND IdCuenta = :cuenta
                    """),
                    {"entidad": numero, "cuenta": cuenta},
                ).scalar_one()
                if limites_retiro.supera_limite(conn, cuenta, 31, 7, MONTO):
                    return False
                conn.execute(
                    text("""
                        INSERT Transacciones.Transaccion
                            (IdEntidad, IdCuenta, IdFechaContable, IdCanal,
                             TipoTransaccion, TipoOperacion, Estado, Monto)
                        VALUES (:entidad, :cuenta, 7, :canal, 'Retiro', 'Normal', 'Completada', :monto)
                    """),
                    {
                        "entidad": numero,
                        "cuenta": cuenta,
                        "canal": canal,
                        "monto": MONTO,
                    },
                )
                return True

        if not retiro(1, 1, 5):
            raise AssertionError("Se rechazó el primer retiro en Caja.")
        if retiro(1, 2, 5):
            raise AssertionError(
                "ATM aceptó un retiro que excede el límite compartido."
            )
        with db.begin() as conn:
            entidad(conn, 2)
            acumulado = limites_retiro.acumulado(conn, 5, 31, 7)
            if acumulado != (Decimal(0), Decimal(0)):
                raise AssertionError(
                    f"La segunda cooperativa heredó el acumulado {acumulado}."
                )

        # Dos canales y cuentas distintas para la misma persona en la segunda cooperativa.
        barrera = Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as hilos:
            caja = hilos.submit(retiro, 2, 1, 5, sincronizar=barrera)
            cajero = hilos.submit(retiro, 2, 2, 6, sincronizar=barrera)
            resultados = sorted((caja.result(timeout=15), cajero.result(timeout=15)))
            if resultados != [False, True]:
                raise AssertionError(
                    f"Se esperaba un solo retiro aceptado: {resultados}."
                )
        # Repetir con la misma cuenta, reiniciando solo las filas del laboratorio.
        with db.begin() as conn:
            entidad(conn, 2)
            conn.execute(
                text("DELETE FROM Transacciones.Transaccion WHERE IdEntidad=2")
            )
        barrera = Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as hilos:
            caja = hilos.submit(retiro, 2, 1, 5, sincronizar=barrera)
            cajero = hilos.submit(retiro, 2, 2, 5, sincronizar=barrera)
            resultados = sorted((caja.result(timeout=15), cajero.result(timeout=15)))
            if resultados != [False, True]:
                raise AssertionError(
                    f"Se esperaba un solo retiro aceptado: {resultados}."
                )
        with db.begin() as conn:
            entidad(conn, 2)
            if limites_retiro.acumulado(conn, 5, 31, 7) != (MONTO, MONTO):
                raise AssertionError("Se esperaba un único d?bito en la misma cuenta.")
        print(
            f"SQL {nombre}: migración arriba/abajo, límite entre canales y dos entidades verificados."
        )
    finally:
        db.dispose()


if __name__ == "__main__":
    probar_limites()
