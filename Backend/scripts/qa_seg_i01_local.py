"""Prueba SQL local de la bit?cora encadenada (SEG-I01)."""

import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from scripts.lab_seguridad_db import crear_base, entidad, migrar, motor

BACKEND = Path(__file__).resolve().parents[1]


def probar_bitacora():
    from app.core.security import audit
    from app.modules.auditoria import integridad
    from scripts.multientidad_fase3 import Catalogo, parchear

    nombre = crear_base("BankSegQaAudit")
    db = motor(nombre)
    carpeta_sql = BACKEND / "migrations/seguridad"
    migracion = carpeta_sql / "202612281130_seg_i01_bitacora_solo_anexar.up.sql"
    fuente = (carpeta_sql / "202611271100_auditoria_integridad.up.sql").read_text(
        encoding="utf-8"
    )
    definiciones = {}
    for texto in re.findall(r"EXEC\(N'((?:''|[^'])*)'\);", fuente):
        cabecera = re.match(
            r"CREATE OR ALTER (?:FUNCTION|VIEW|PROCEDURE|TRIGGER) ([\w.]+)", texto
        )
        if cabecera:
            definiciones[cabecera[1]] = texto.replace("''", "'")
    cambios = parchear(Catalogo("seguridad", {}, modulos=definiciones))
    try:
        with db.begin() as conn:
            for esquema in ("Auditoria", "Organizacion", "Aislamiento"):
                conn.exec_driver_sql(f"CREATE SCHEMA [{esquema}] AUTHORIZATION dbo")
            conn.exec_driver_sql("""
                CREATE TABLE Organizacion.Usuarios (
                    IdEntidad smallint NOT NULL, UsuarioID int NOT NULL, RolesWorkOS varchar(200)
                );
            """)
            columnas = """
                IdEntidad smallint NOT NULL, AuditoriaID int NOT NULL PRIMARY KEY,
                UsuarioID int NULL, NombreAccion nvarchar(50), TablaAfectada nvarchar(100),
                IDRegistro nvarchar(100), FechaHora datetime2, DireccionIP nvarchar(50),
                Descripcion nvarchar(500), Resultado nvarchar(30), RolesWorkOS nvarchar(500),
                IdEvento uniqueidentifier, CodigoEvento nvarchar(50), FechaHoraUTC datetime2,
                IdAgencia char(3), IdSesion nvarchar(64), Canal varchar(10), IdCorrelacion nvarchar(64),
                TipoObjetivo nvarchar(100), IdObjetivo nvarchar(100), Cambios nvarchar(max),
                FormatoAnterior bit, Secuencia bigint, HashAnterior binary(32), Hash binary(32)
            """
            detalle = """
                IdEntidad smallint NOT NULL, IdEvento uniqueidentifier NOT NULL PRIMARY KEY,
                AuditoriaID int NOT NULL, CodigoEvento nvarchar(50),
                Contenido nvarchar(max), FechaHoraUTC datetime2
            """
            for tabla, definicion in (
                (
                    "Auditoria",
                    columnas.replace(
                        "AuditoriaID int NOT NULL", "AuditoriaID int IDENTITY NOT NULL"
                    ),
                ),
                ("AuditoriaArchivo", columnas),
                ("EventoDetalle", detalle),
                ("EventoDetalleArchivo", detalle),
                (
                    "VerificacionIntegridad",
                    (
                        "IdVerificacion int PRIMARY KEY, IdEntidad smallint, "
                        "SecuenciaHasta bigint, Resultado varchar(10), HashHasta binary(32)"
                    ),
                ),
            ):
                conn.exec_driver_sql(f"CREATE TABLE Auditoria.{tabla} ({definicion})")
            conn.exec_driver_sql("""
                CREATE FUNCTION Aislamiento.fn_Filtro(@IdEntidad smallint)
                    RETURNS TABLE WITH SCHEMABINDING AS RETURN
                    SELECT 1 AS Visible
                    WHERE CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad')) = @IdEntidad;
            """)
            conn.exec_driver_sql("""
                CREATE UNIQUE INDEX UX_QaAuditoria_Secuencia
                    ON Auditoria.Auditoria(IdEntidad, Secuencia) WHERE Secuencia IS NOT NULL;
                CREATE UNIQUE INDEX UX_QaArchivo_Secuencia
                    ON Auditoria.AuditoriaArchivo(IdEntidad, Secuencia) WHERE Secuencia IS NOT NULL;
                INSERT Auditoria.Auditoria (IdEntidad, FechaHoraUTC, Descripcion)
                VALUES (1, DATEADD(year, -3, SYSUTCDATETIME()), N'evento sintético 1'),
                       (2, DATEADD(year, -3, SYSUTCDATETIME()), N'evento sintético 2');
                CREATE SECURITY POLICY Aislamiento.Laboratorio
                    ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Auditoria.Auditoria,
                    ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Auditoria.AuditoriaArchivo,
                    ADD BLOCK PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Auditoria.Auditoria,
                    ADD BLOCK PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Auditoria.AuditoriaArchivo
                    WITH (STATE = ON);
            """)
            for objeto in [
                "Auditoria.fn_HashRegistro",
                "Auditoria.vw_Bitacora",
                "Auditoria.usp_RegistrarEvento",
                "Auditoria.trg_Auditoria_SoloInsercion",
                "Auditoria.trg_ED_E008_Inmutable",
                "Auditoria.trg_AuditoriaArchivo_Inmutable",
                "Auditoria.trg_EventoDetalleArchivo_Inmutable",
            ]:
                conn.exec_driver_sql(
                    cambios[objeto][0] if objeto in cambios else definiciones[objeto]
                )
            conn.exec_driver_sql("""
                CREATE ROLE multientidad_aplicacion AUTHORIZATION dbo;
                CREATE USER BankSegQaActor WITHOUT LOGIN;
                ALTER ROLE multientidad_aplicacion ADD MEMBER BankSegQaActor;
                GRANT SELECT, INSERT, UPDATE, DELETE ON Auditoria.Auditoria TO multientidad_aplicacion;
                GRANT EXECUTE ON Auditoria.usp_RegistrarEvento TO multientidad_aplicacion;
            """)
            migrar(conn, nombre, migracion)

        with patch.object(audit, "get_engine", return_value=db):
            audit.exigir_escritor_disponible()
        destino_inaccesible = motor(f"{nombre}_simula_caida")
        try:
            with patch.object(audit, "get_engine", return_value=destino_inaccesible):
                try:
                    audit.exigir_escritor_disponible()
                except SQLAlchemyError:
                    pass
                else:
                    raise AssertionError("El escritor caído se declaró disponible.")
        finally:
            destino_inaccesible.dispose()

        # La prueba usa únicamente el principal sin login y las dos filas de este laboratorio.
        with db.connect() as conn:
            for sentencia in (
                "UPDATE Auditoria.Auditoria SET Descripcion=N'cambio QA' WHERE AuditoriaID=1",
                "DELETE FROM Auditoria.Auditoria WHERE AuditoriaID=1",
            ):
                entidad(conn, 1)
                conn.exec_driver_sql("EXECUTE AS USER = N'BankSegQaActor'")
                try:
                    try:
                        conn.exec_driver_sql(sentencia)
                    except DBAPIError as error:
                        if "(229)" not in str(error.orig):
                            raise
                    else:
                        raise AssertionError(
                            "La cuenta de aplicación pudo modificar la bitácora."
                        )
                finally:
                    conn.exec_driver_sql("REVERT")
                    conn.rollback()

        with db.begin() as conn:
            entidad(conn, 1)
            conn.exec_driver_sql("EXECUTE AS USER = N'BankSegQaActor'")
            try:
                movidos = conn.exec_driver_sql("""
                    DECLARE @corte datetime2 = DATEADD(year, -1, SYSUTCDATETIME());
                    EXEC Auditoria.usp_ArchivarLote @Lote=10, @Corte=@corte;
                """).scalar_one()
                if movidos != 1:
                    raise AssertionError(
                        f"Se archivaron {movidos} eventos en vez de uno."
                    )
            finally:
                conn.exec_driver_sql("REVERT")
            archivada = conn.exec_driver_sql(
                "SELECT IdEntidad FROM Auditoria.AuditoriaArchivo"
            ).scalar_one()
            if archivada != 1:
                raise AssertionError(
                    f"Se archivó un evento de la cooperativa {archivada}."
                )
            entidad(conn, 2)
            restantes = conn.exec_driver_sql(
                "SELECT COUNT(*) FROM Auditoria.Auditoria"
            ).scalar_one()
            if restantes != 1:
                raise AssertionError("El archivo afectó a la segunda cooperativa.")

        def registrar(indice):
            with db.begin() as conn:
                entidad(conn, 1 + indice % 2)
                audit.registrar_en_transaccion(
                    conn,
                    audit.EventoAuditoria(
                        "SEG_QA",
                        None,
                        str(indice),
                        "Exitoso",
                        None,
                        None,
                        "evento concurrente de QA",
                    ),
                )

        with ThreadPoolExecutor(max_workers=8) as hilos:
            list(hilos.map(registrar, range(100)))
        with db.begin() as conn:
            for numero in (1, 2):
                entidad(conn, numero)
                secuencias = (
                    conn.exec_driver_sql("""
                    SELECT Secuencia FROM Auditoria.vw_Bitacora
                    WHERE CodigoEvento = 'SEG_QA' ORDER BY Secuencia
                """)
                    .scalars()
                    .all()
                )
                if secuencias != list(range(1, 51)):
                    raise AssertionError(
                        f"Secuencias inesperadas para la cooperativa {numero}."
                    )
                if integridad.primera_rota(conn, 1, 50) is not None:
                    raise AssertionError(
                        f"Se rompió la cadena de la cooperativa {numero}."
                    )
        print(
            f"SQL {nombre}: permisos, escritor inaccesible, archivo y 100 eventos "
            "concurrentes con cadena íntegra en dos entidades verificados."
        )
    finally:
        db.dispose()


if __name__ == "__main__":
    probar_bitacora()
