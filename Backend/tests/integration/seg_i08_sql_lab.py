"""python -m tests.integration.seg_i08_sql_lab en Windows con LocalDB y ODBC 18."""

import secrets
import subprocess
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import pyodbc
from cryptography.fernet import Fernet
from sqlalchemy import URL, create_engine, select
from sqlalchemy.exc import IntegrityError

from app.core.database.entidad import Entidad, instalar_contexto
from app.modules.socios.canal import Canal, Entrega
from app.modules.socios.credenciales import Politica, Secretos, coincide
from app.modules.socios.tablas import acceso

RUTA = Path(__file__).resolve().parents[2] / "migrations" / "cooperativa"
PREFIJO = "202701021130_seg_i08_acceso_socio."


def ejecutar(c, sql):
    with closing(c.cursor()) as cur:
        cur.execute(sql)
        while cur.nextset():
            pass


def esquema(c):
    for nombre in ("Clientes", "Aislamiento"):
        ejecutar(c, "CREATE SCHEMA " + nombre)
    for f in ("fn_Filtro", "fn_Bloqueo"):
        ejecutar(
            c,
            f"""CREATE FUNCTION Aislamiento.{f}(@IdEntidad smallint)
            RETURNS TABLE WITH SCHEMABINDING AS RETURN SELECT 1 AS valido
            WHERE @IdEntidad=CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'));""",
        )
    ejecutar(
        c,
        """CREATE TABLE Clientes.Cliente(IdCliente int PRIMARY KEY, IdEntidad smallint NOT NULL);
        INSERT INTO Clientes.Cliente VALUES(1,1),(2,1),(3,2);""",
    )
    ejecutar(
        c,
        """CREATE SECURITY POLICY Aislamiento.Entidad_Clientes
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Clientes.Cliente,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Clientes.Cliente;
        EXEC sys.sp_set_session_context @key=N'migration_database',@value=N'CooperativaDB';""",
    )
    for paso in ("up", "up", "down", "up"):
        ejecutar(c, (RUTA / (PREFIJO + paso + ".sql")).read_text(encoding="utf-8-sig"))
    assert (
        c.execute("""SELECT COUNT(*) FROM sys.security_predicates
        WHERE object_id=OBJECT_ID('Aislamiento.Entidad_Clientes')""").fetchval()
        == 14
    )


def probar(motor):
    instalar_contexto(motor)
    buzon: list[Entrega] = []
    llaves = Secretos(Fernet(Fernet.generate_key()), secrets.token_bytes(32))
    a, b = (
        Canal(motor, Entidad(i), llaves, Politica(lambda _: False), buzon.append)
        for i in (1, 2)
    )

    def invitar(canal, cliente):
        return canal.invitar(
            cliente, "prueba", "0000000000", "+593900000000", "qa@example.invalid"
        )

    token = invitar(a, 1)
    invitar(b, 3)
    try:
        invitar(a, 2)
    except IntegrityError:
        pass
    else:
        raise AssertionError("Aceptó alias repetido en la misma entidad")
    ref = a.iniciar("alta", "pc", usuario="prueba", invitacion=token)
    clave = "Verde8" + secrets.token_hex(16)
    assert a.confirmar(ref, "pc", buzon[0].contenido, nueva=clave).ok
    for canal, cliente in ((a, 1), (b, 3)):
        with canal.transaccion() as (c, _):
            fila = c.execute(select(acceso)).mappings().one()
            assert fila["IdCliente"] == cliente
            if cliente == 1:
                assert coincide(clave, fila["Clave"])
            else:
                assert fila["Clave"] is None


def main():
    pyodbc.pooling = False
    nombre = "QA_SEG8_" + secrets.token_hex(6)

    def instancia(accion):
        subprocess.run(
            ["SqlLocalDB.exe", accion, nombre], check=True, capture_output=True
        )

    cadena = rf"DRIVER={{ODBC Driver 18 for SQL Server}};SERVER=(localdb)\{nombre};Trusted_Connection=yes;Encrypt=no;DATABASE="
    carpeta = TemporaryDirectory(prefix=nombre)
    destino = carpeta.name.replace("'", "''")
    instancia("create")
    try:
        instancia("start")
        with closing(pyodbc.connect(cadena + "master", autocommit=True)) as c:
            ejecutar(
                c,
                rf"""CREATE DATABASE CooperativaDB
                ON (NAME='datos', FILENAME=N'{destino}\datos.mdf')
                LOG ON (NAME='log_qa', FILENAME=N'{destino}\log_qa.ldf')""",
            )
        base = cadena + "CooperativaDB"
        with closing(pyodbc.connect(base, autocommit=True)) as c:
            esquema(c)
        motor = create_engine(
            URL.create("mssql+pyodbc", query={"odbc_connect": base}),
            hide_parameters=True,
        )
        try:
            probar(motor)
        finally:
            motor.dispose()
        print("OK migración, reversión, alta, unicidad y aislamiento por filas.")
    finally:
        instancia("stop")
        instancia("delete")
        carpeta.cleanup()


if __name__ == "__main__":
    main()
