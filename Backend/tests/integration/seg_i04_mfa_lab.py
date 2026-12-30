"""#1068. Ejecutar desde Backend sobre SQL Server local con ODBC 18."""

from pathlib import Path
from uuid import uuid4

import pyodbc


def ejecutar():
    nombre = "Lab1068_" + uuid4().hex
    carpeta = Path("migrations/seguridad")
    up, down = [
        (carpeta / f"202612301904_seg_i04_mfa.{tipo}.sql").read_text(encoding="utf8")
        for tipo in ("up", "down")
    ]
    conn = pyodbc.connect(
        "DRIVER={ODBC Driver 18 for SQL Server};SERVER=.;DATABASE=master;"
        "Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes",
        autocommit=True,
    )

    def sql(texto, *args):
        cursor = conn.execute(texto, *args)
        while cursor.description is None:
            if not cursor.nextset():
                break
        return cursor

    def falla(consulta, codigo):
        try:
            sql(consulta)
        except pyodbc.Error as exc:
            assert f"({codigo})" in str(exc), exc
        else:
            raise AssertionError(f"Faltaba el error {codigo}")

    sql(f"CREATE DATABASE [{nombre}]")
    try:
        sql(f"USE [{nombre}]")
        for lote in (
            Path(__file__)
            .with_suffix(".tsql")
            .read_text(encoding="utf8")
            .split("\nGO\n")
        ):
            sql(lote)
        falla(up, 57951)
        sql("EXEC sys.sp_set_session_context N'migration_database', ?", nombre)
        sql("ALTER SECURITY POLICY dbo.Entidades WITH (STATE=OFF)")
        falla(up, 57953)
        sql("ALTER SECURITY POLICY dbo.Entidades WITH (STATE=ON)")
        sql("ALTER TABLE Organizacion.Usuarios ADD SolicitudMfa int NULL")
        falla(up, 57954)
        sql("ALTER TABLE Organizacion.Usuarios DROP COLUMN SolicitudMfa")
        sql("""ALTER TABLE Seguridad.TransaccionesInterfaz ADD CONSTRAINT CK_SoloPar
            CHECK (CodigoTransaccion='PAR-EDITAR')""")
        falla(up, 547)
        assert (
            sql("SELECT COL_LENGTH('Organizacion.Usuarios','SolicitudMfa')").fetchval()
            is None
        )
        sql("ALTER TABLE Seguridad.TransaccionesInterfaz DROP CONSTRAINT CK_SoloPar")
        sql(up)
        sql(up)
        validar = """
        IF (SELECT COUNT(*) FROM Seguridad.TransaccionesInterfaz)<>2 OR NOT EXISTS
          (SELECT 1 FROM Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion='SEG-MFA-EXCEPCION'
           AND RolesEjecucion='["ADMIN"]' AND PermisoAprobacion='seg:mfa:aprobar'
           AND BaseObjetivo='seguridad' AND EsSensible=1 AND Estado='A')
          THROW 51001,'Registro MFA incorrecto.',1;
        IF (SELECT COUNT(*) FROM Organizacion.Usuarios)<>1 OR
           (SELECT COUNT(*) FROM Seguridad.SesionPersonal)<>1
          THROW 51002,'RLS incorrecto.',1;
        """
        sql(validar)
        sql(down)
        sql(down)
        sql("""
        IF COL_LENGTH('Organizacion.Usuarios','SolicitudMfa') IS NOT NULL
           OR COL_LENGTH('Seguridad.SesionPersonal','SolicitudMfa') IS NOT NULL
           OR (SELECT COUNT(*) FROM Seguridad.TransaccionesInterfaz)<>1
           OR NOT EXISTS(SELECT 1 FROM Seguridad.TransaccionesInterfaz WHERE NombreTransaccion='Original')
           OR NOT EXISTS(SELECT 1 FROM sys.database_permissions WHERE grantee_principal_id=USER_ID('Lector')
               AND major_id=OBJECT_ID('Seguridad.TransaccionesInterfaz') AND permission_name='SELECT')
          THROW 51003,'Reversion incompleta.',1;
        """)
        sql(up)
        # Simular el esquema historico completo sin instalar la migracion anterior.
        sql(
            "ALTER TABLE Organizacion.Usuarios DROP CONSTRAINT CK_SEG_I04_Mfa, FK_Usuarios_Mfa"
        )
        sql(
            "ALTER TABLE Seguridad.SesionPersonal DROP CONSTRAINT FK_SesionPersonal_Mfa"
        )
        sql(
            "UPDATE Seguridad.TransaccionesInterfaz SET Estado='I' WHERE CodigoTransaccion='SEG-MFA-EXCEPCION'"
        )
        falla(up, 57952)
        sql(
            "UPDATE Seguridad.TransaccionesInterfaz SET Estado='A', NombreTransaccion='Anterior' WHERE CodigoTransaccion='SEG-MFA-EXCEPCION'"
        )
        sql(up)
        sql(down)
        sql(validar)
        assert (
            sql("SELECT COL_LENGTH('Organizacion.Usuarios','ControlesMfa')").fetchval()
            == 1000
        )
        assert (
            sql(
                "SELECT COUNT(*) FROM Seguridad.TransaccionesInterfaz WHERE NombreTransaccion='Anterior'"
            ).fetchval()
            == 1
        )
        # Volver al escenario nuevo para probar la reversion con datos ocultos.
        sql(
            "ALTER TABLE Organizacion.Usuarios DROP COLUMN SolicitudMfa,ControlesMfa,ExcepcionMfaDesdeUTC,ExcepcionMfaHasta"
        )
        sql("ALTER TABLE Seguridad.SesionPersonal DROP COLUMN SolicitudMfa")
        sql(
            "DELETE Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion='SEG-MFA-EXCEPCION'"
        )
        sql(up)
        sql("EXEC sys.sp_set_session_context N'IdEntidad',2")
        sql("INSERT Seguridad.SolicitudAprobacion VALUES (2,22,'SEG-MFA-EXCEPCION')")
        sql("EXEC sys.sp_set_session_context N'IdEntidad',1")
        assert sql("SELECT COUNT(*) FROM Seguridad.SolicitudAprobacion").fetchval() == 0
        falla(down, 547)
        sql(validar)
        falla("UPDATE Seguridad.SesionPersonal SET SolicitudMfa=22", 547)
        sql("INSERT Seguridad.SolicitudAprobacion VALUES (1,11,'SEG-MFA-EXCEPCION')")
        falla("UPDATE Organizacion.Usuarios SET SolicitudMfa=11", 547)
        cambio = """UPDATE Organizacion.Usuarios SET SolicitudMfa=11,
            ControlesMfa=REPLICATE('x',20), ExcepcionMfaDesdeUTC='20261230',
            ExcepcionMfaHasta=DATEADD(hour,?,CONVERT(datetime2,'20261230'))"""
        for horas in (0, 25):
            falla(cambio.replace("?", str(horas)), 547)
        sql(cambio, 24)
        sql("UPDATE Seguridad.SesionPersonal SET SolicitudMfa=11")
        sql(up)
        assert sql("SELECT SolicitudMfa FROM Organizacion.Usuarios").fetchval() == 11
        print("OK #1068")
    finally:
        sql("USE master")
        sql(f"DROP DATABASE [{nombre}]")
        conn.close()


if __name__ == "__main__":
    ejecutar()
