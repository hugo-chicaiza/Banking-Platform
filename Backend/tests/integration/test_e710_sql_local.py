"""E7-10 · Aporte a certificados en ventanilla sobre una copia desechable del laboratorio.

La copia se restaura desde `CooperativaDB_E7_Actual_Lab` y se elimina al final: la
migración altera el disparador del cuadre y no debe quedar en el laboratorio compartido.

Datos ficticios propios de la prueba: subproducto APO001-STD, cuenta contable 3103 (hoja pendiente de confirmar) y la
plantilla APORTE_CERTIFICADO con las líneas del paquete E4-03 AMPLIACION
(Debe 11010510 / Haber CAPITAL del subproducto). No son configuración institucional.

El tope individual de E6-09 se fija en la prueba: su cálculo desde el balance al cierre
mensual tiene su propia prueba (`test_e609_aportes.test_tope_usa_cierre_mensual_institucional`).
El bloqueo del titular, la activación y el resto del flujo son SQL real.
"""

import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from threading import Barrier, Event
from typing import cast
from uuid import uuid4

import pyodbc
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.pool import NullPool

from app.core.config.settings import get_settings
from app.core.database.db import cooperativa
from app.core.security import audit
from app.core.security.operador import resolver_id_interno
from app.modules.aprobaciones import identidad
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.registro import Objetivo, Registro
from app.modules.aprobaciones.servicio import Servicio
from app.modules.caja import inventario, service
from app.modules.caja.router import router
from app.modules.caja.schemas import Desglose
from app.modules.caja.transferencias import consultar_destino
from app.modules.contabilidad import libros, seguro_depositos_repository
from app.modules.contabilidad import service as contabilidad
from app.modules.contabilidad.asientos import OperacionContable, generar_asiento
from app.modules.cuentas import aportes as certificados
from app.modules.cuentas import aportes_repository as repo_certificados
from app.modules.cuentas import repository as repo_cuentas
from app.modules.cuentas import service as cuentas_service
from app.modules.productos import service as productos
from app.modules.productos.schemas import ProductoCreate
from app.modules.transacciones import comprobantes, nucleo, reversos
from app.modules.transacciones import repository as repo_transacciones
from tests.caja_contexto import usuario
from tests.documentos_lab import documento_vigente
from tests.e7_jornadas import jornada_nueva
from tests.sesion import simular_sesion, usuario_con_roles

pytestmark = pytest.mark.skipif(
    os.getenv("E710_SQL_LOCAL") != "1",
    reason="Requiere el laboratorio local CooperativaDB_E7_Actual_Lab",
)

ORIGEN = "CooperativaDB_E7_Actual_Lab"
ODBC = (
    "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
    "Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;"
)
RAIZ = Path(__file__).resolve().parents[2]
MIGRACION = RAIZ / "migrations/cooperativa/202612111000_e710_aporte_ventanilla"
MIGRACION_D9 = RAIZ / "migrations/cooperativa/202612171300_d9_tipo_cuenta_aportacion"
CONFIGURACION = RAIZ / "scripts/sql/e7/configurar_e710_aportes.sql"
GRUPO_APORTACIONES = RAIZ / "scripts/sql/configurar_grupo_aportaciones.sql"
CAJERO = 7
TOPE = Decimal("100.00")
DOCUMENTO_LAB, IDENTIFICACION_LAB = "PAS", "E7FICTICIO"
CONTEO = text("""
    SELECT (SELECT COUNT(*) FROM Transacciones.Transaccion WHERE Estado='Completada'),
           (SELECT COUNT(*) FROM Cuentas.MovimientoTransaccion),
           (SELECT COUNT(*) FROM Caja.MovimientosCaja),
           (SELECT COUNT(*) FROM Contabilidad.AsientoContable)
""")


def _ejecutar(conn: pyodbc.Connection, sql: str) -> None:
    cursor = conn.execute(sql)
    while cursor.nextset():
        pass


@pytest.fixture(scope="module")
def copia() -> Iterator[str]:
    yield from _copia_desechable(ORIGEN, "CooperativaDB_E710_Lab")


@pytest.fixture(scope="module")
def seguridad_copia() -> Iterator[str]:
    """La cola E0-08 del reverso no deja solicitudes en el laboratorio compartido."""
    yield from _copia_desechable("SeguridadDB_E7_Actual_Lab", "SeguridadDB_E710_Lab")


def _copia_desechable(origen: str, prefijo: str) -> Iterator[str]:
    base = f"{prefijo}_{uuid4().hex[:10]}"
    with closing(pyodbc.connect(ODBC + "DATABASE=master", autocommit=True)) as admin:
        assert admin.execute(
            "SELECT CONVERT(int,SERVERPROPERTY('EngineEdition'))"
        ).fetchval() not in (5, 8), "Solo SQL Server local"
        ruta = admin.execute(
            "SELECT CONVERT(nvarchar(4000),SERVERPROPERTY('InstanceDefaultBackupPath'))"
        ).fetchval()
        datos = admin.execute(
            "SELECT CONVERT(nvarchar(4000),SERVERPROPERTY('InstanceDefaultDataPath'))"
        ).fetchval()
        respaldo = f"{ruta.rstrip(chr(92))}\\{base}.bak"
        _ejecutar(
            admin,
            f"BACKUP DATABASE [{origen}] TO DISK=N'{respaldo}' WITH COPY_ONLY, INIT",
        )
        archivos = admin.execute(
            f"RESTORE FILELISTONLY FROM DISK=N'{respaldo}'"
        ).fetchall()
        mover = ", ".join(
            f"MOVE N'{f.LogicalName}' TO N'{datos.rstrip(chr(92))}\\{base}_{n}"
            f"{'.ldf' if f.Type == 'L' else '.mdf'}'"
            for n, f in enumerate(archivos)
        )
        _ejecutar(
            admin, f"RESTORE DATABASE [{base}] FROM DISK=N'{respaldo}' WITH {mover}"
        )
        try:
            yield base
        finally:
            admin.execute(
                f"ALTER DATABASE [{base}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            admin.execute(f"DROP DATABASE [{base}]")
            admin.execute("EXEC master.dbo.xp_delete_file 0, ?", respaldo)


def _motor(base: str) -> Engine:
    return create_engine(
        "mssql+pyodbc://",
        creator=lambda: pyodbc.connect(ODBC + f"DATABASE={base}", timeout=5),
        poolclass=NullPool,
    )


def _script(conn: pyodbc.Connection, ruta: Path) -> None:
    _ejecutar(conn, ruta.read_text(encoding="utf-8"))


def _pyodbc(base: str) -> pyodbc.Connection:
    conn = pyodbc.connect(ODBC + f"DATABASE={base}", autocommit=True)
    conn.execute("EXEC sys.sp_set_session_context N'migration_database', ?", base)
    return conn


def _disparador(conn: pyodbc.Connection) -> str:
    return conn.execute(
        "SELECT OBJECT_DEFINITION(OBJECT_ID(N'Caja.trg_CuadreCaja_Totales'))"
    ).fetchval()


def _bandera(conn: pyodbc.Connection) -> list[str]:
    return [
        fila.Valor
        for fila in conn.execute("""
            SELECT v.Valor FROM Parametros.Parametro p
            JOIN Parametros.ParametroValor v ON v.IdParametro=p.IdParametro
            WHERE p.Clave='FUNCION_CAJA_APORTE'
        """)
    ]


def test_migracion_idempotente_reversible_y_bandera_apagada(copia: str) -> None:
    up = Path(f"{MIGRACION}.up.sql")
    down = Path(f"{MIGRACION}.down.sql")
    with closing(_pyodbc(copia)) as conn:
        original = _disparador(conn)
        assert "t.TipoTransaccion = 'Deposito'" in original
        for _ in range(2):
            _script(conn, up)
        migrado = _disparador(conn)
        assert "IN ('Deposito', 'Aporte_Certificado')" in migrado
        assert "IN ('Retiro', 'Redencion_Certificado')" in migrado
        assert "'Pago_Credito'" in migrado
        assert _bandera(conn) == ["false"]
        for _ in range(2):
            _script(conn, down)
        assert _disparador(conn) == original
        assert _bandera(conn) == []
        _script(conn, up)
        assert conn.execute("SELECT @@TRANCOUNT").fetchval() == 0


def test_tipo_cuenta_aportacion_preserva_catalogo_y_protege_reversion(
    monkeypatch,
) -> None:
    from contextlib import contextmanager

    with (
        contextmanager(_copia_desechable)(
            ORIGEN, "CooperativaDB_D9Catalogo_Lab"
        ) as base,
        closing(_pyodbc(base)) as conn,
    ):
        diagnostico = (
            RAIZ / "scripts/sql/verificacion/d9_clasificacion_aportacion_lectura.sql"
        )
        _ejecutar(
            conn,
            diagnostico.read_text(encoding="utf-8").replace(
                "N'CooperativaDB'", f"N'{base}'", 1
            ),
        )
        ancho = conn.execute(
            "SELECT COL_LENGTH('ProductosFinancieros.Producto','TipoCuenta')"
        ).fetchval()
        anterior = conn.execute(
            "SELECT COUNT(*) FROM ProductosFinancieros.Producto WHERE TipoCuenta IN ('Ahorro','Corriente')"
        ).fetchval()
        up, down = (Path(f"{MIGRACION_D9}.{paso}.sql") for paso in ("up", "down"))
        _script(conn, up)
        _script(conn, up)
        # La semilla E7 ya protege el par con una FK compuesta, y se conserva al revertir.
        fila_fk = conn.execute(
            "SELECT OBJECT_ID('Cuentas.FK_D9_Cuenta_SubProducto_Producto','F')"
        ).fetchone()
        assert fila_fk is not None
        assert fila_fk[0] is None
        _script(conn, down)
        assert (
            conn.execute(
                "SELECT COL_LENGTH('ProductosFinancieros.Producto','TipoCuenta')"
            ).fetchval()
            == ancho
        )
        # Probar también un esquema con la relación compuesta ausente, solo en la copia.
        conn.execute("ALTER TABLE Cuentas.Cuenta DROP CONSTRAINT FK_Cuenta_SubProducto")
        _script(conn, up)
        assert (
            conn.execute(
                "SELECT OBJECT_ID('Cuentas.FK_D9_Cuenta_SubProducto_Producto','F')"
            ).fetchval()
            is not None
        )
        conn.execute("""
            INSERT ProductosFinancieros.TipoProducto (IdTipoProducto,Codigo,Nombre,GeneraNumeroCuenta)
            SELECT MAX(IdTipoProducto)+1,'CERTIFICADO_APORTACION','Certificado de prueba',1
            FROM ProductosFinancieros.TipoProducto
            HAVING NOT EXISTS (SELECT 1 FROM ProductosFinancieros.TipoProducto WHERE Codigo='CERTIFICADO_APORTACION');
            IF NOT EXISTS (SELECT 1 FROM ProductosFinancieros.GrupoProducto WHERE Codigo='CTA')
                INSERT ProductosFinancieros.GrupoProducto (Codigo,Nombre,Naturaleza)
                VALUES ('CTA','Cuentas de prueba','Cuenta');
        """)
        tipo = conn.execute(
            "SELECT IdTipoProducto FROM ProductosFinancieros.TipoProducto WHERE Codigo='CERTIFICADO_APORTACION'"
        ).fetchval()
        original = GRUPO_APORTACIONES.read_text(encoding="utf-8")
        configuracion_grupo = original.replace("N'CooperativaDB'", f"N'{base}'")
        contexto = "EXEC sys.sp_set_session_context N'migration_database', ?"
        # El original debe rechazar incluso un contexto igual al nombre del laboratorio.
        for valor in (base, "CooperativaDB"):
            conn.execute(contexto, valor)
            with pytest.raises(pyodbc.Error, match="Confirme CooperativaDB"):
                _ejecutar(conn, original)
        # Solo la copia en memoria admite la base temporal.
        for valor_invalido in (None, "OtraBase"):
            conn.execute(contexto, valor_invalido)
            with pytest.raises(pyodbc.Error, match="Confirme CooperativaDB"):
                _ejecutar(conn, configuracion_grupo)
        conn.execute(contexto, base)
        _ejecutar(conn, configuracion_grupo)
        grupo = conn.execute(
            "SELECT IdGrupoProducto FROM ProductosFinancieros.GrupoProducto WHERE Codigo='APO'"
        ).fetchval()
        monkeypatch.setattr(audit, "registrar", lambda _evento: None)
        engine = _motor(base)
        try:
            with engine.connect() as c:
                creado = productos.crear_producto(
                    c,
                    ProductoCreate.model_validate(
                        {
                            "codigoProducto": "D9LAB",
                            "nombreProducto": "Certificado de prueba",
                            "idGrupoProducto": grupo,
                            "tipoProducto": "Cuenta",
                            "idTipoProducto": tipo,
                        }
                    ),
                    usuario_con_roles("ADMIN"),
                    "127.0.0.1",
                )
        finally:
            engine.dispose()
        assert creado.id_tipo_producto == tipo
        assert (
            creado.codigo_tipo_producto
            == creado.tipo_cuenta
            == "CERTIFICADO_APORTACION"
        )
        fila_producto = conn.execute(
            "SELECT TipoCuenta FROM ProductosFinancieros.Producto WHERE IdProducto=?",
            creado.id_producto,
        ).fetchone()
        assert fila_producto is not None
        assert fila_producto[0] is None
        conn.execute(
            """
            INSERT ProductosFinancieros.SubProducto (IdProducto,CodigoSubProducto,NombreSubProducto)
            VALUES (?,'D9LAB-STD','Modelo de ensayo');
        """,
            creado.id_producto,
        )
        id_sub = conn.execute(
            "SELECT IdSubProducto FROM ProductosFinancieros.SubProducto WHERE CodigoSubProducto='D9LAB-STD'"
        ).fetchval()
        with pytest.raises(
            pyodbc.Error,
            match="FK_D9_Cuenta_SubProducto_Producto",
        ):
            conn.execute(
                """UPDATE Cuentas.Cuenta SET IdSubProducto=? WHERE NumeroCuenta='E7LAB-CUENTA'""",
                id_sub,
            )
        conn.execute(
            """
            INSERT Cuentas.Cuenta (NumeroCuenta,IdCliente,IdAgencia,IdProducto,IdSubProducto,Estado,CreadoPor,Saldo)
            SELECT 'D9LAB-CUENTA',IdCliente,IdAgencia,?,?,'Activa',7,50
            FROM Cuentas.Cuenta WHERE NumeroCuenta='E7LAB-CUENTA';
        """,
            creado.id_producto,
            id_sub,
        )
        id_cuenta = conn.execute(
            "SELECT IdCuenta FROM Cuentas.Cuenta WHERE NumeroCuenta='D9LAB-CUENTA'"
        ).fetchval()
        conn.execute(
            """UPDATE ProductosFinancieros.Producto SET IdGrupoProducto=
               (SELECT IdGrupoProducto FROM ProductosFinancieros.GrupoProducto WHERE Codigo='CTA')
               WHERE IdProducto=?""",
            creado.id_producto,
        )
        _ejecutar(conn, configuracion_grupo)
        _ejecutar(conn, configuracion_grupo)
        fila_reagrupada = conn.execute(
            """SELECT p.IdGrupoProducto, p.IdTipoProducto, p.TipoCuenta, c.Saldo
               FROM Cuentas.Cuenta c JOIN ProductosFinancieros.Producto p ON p.IdProducto=c.IdProducto
               WHERE c.IdCuenta=? AND c.IdProducto=? AND c.IdSubProducto=?""",
            id_cuenta,
            creado.id_producto,
            id_sub,
        ).fetchone()
        assert fila_reagrupada is not None
        assert tuple(fila_reagrupada) == (grupo, tipo, None, Decimal(50))
        with pytest.raises(pyodbc.Error, match="Una cuenta emitida no puede cambiar"):
            conn.execute(
                """
                DECLARE @producto int, @sub int;
                SELECT @producto=IdProducto,@sub=IdSubProducto FROM Cuentas.Cuenta WHERE NumeroCuenta='E7LAB-CUENTA';
                UPDATE Cuentas.Cuenta SET IdProducto=@producto,IdSubProducto=@sub WHERE IdCuenta=?;
            """,
                id_cuenta,
            )
        # Aunque se parametrice por error este rol, el patrimonio no entra al seguro.
        conn.execute(
            """
            IF NOT EXISTS (SELECT 1 FROM Contabilidad.RolCuentaProducto WHERE CodigoRol='DEPOSITO_NO_CUBIERTO')
                INSERT Contabilidad.RolCuentaProducto (CodigoRol,Nombre)
                VALUES ('DEPOSITO_NO_CUBIERTO','Rol de ensayo');
            INSERT Contabilidad.ClaseCuentaProducto (IdTipoProducto,CodigoRol,CuentaBase,Nivel,Obligatorio,Orden)
            VALUES (?,'DEPOSITO_NO_CUBIERTO','3103','TIPO',0,1);
        """,
            tipo,
        )
        engine = _motor(base)
        try:
            with engine.connect() as c:
                fila = repo_cuentas.obtener_cuenta_por_id(c, id_cuenta)
                assert (
                    fila
                    and fila["tipo_cuenta"]
                    == fila["codigo_tipo_producto"]
                    == "CERTIFICADO_APORTACION"
                )
                for lado in ("C", "D"):
                    habilitada, motivos = cuentas_service.cuenta_operable(
                        c, id_cuenta, lado, "VENT"
                    )
                    assert (
                        not habilitada
                        and "CERTIFICADO_REQUIERE_APORTE_ESPECIALIZADO" in motivos
                    )
                with pytest.raises(HTTPException) as destino:
                    consultar_destino(c, "D9LAB-CUENTA")
                detalle_destino = cast(object, destino.value.detail)
                assert isinstance(detalle_destino, dict)
                assert detalle_destino["code"] == "CUENTA_DESTINO_INVALIDA"
                assert id_sub not in seguro_depositos_repository.subproductos_sujetos(c)
                assert all(
                    fila["id_cuenta"] != id_cuenta
                    for fila in seguro_depositos_repository.depositos_por_cuenta(
                        c, date(2026, 12, 14)
                    )
                )
        finally:
            engine.dispose()
        with pytest.raises(pyodbc.Error, match="incompatibles"):
            conn.execute(
                "UPDATE ProductosFinancieros.Producto SET TipoCuenta='Ahorro' WHERE IdProducto=?",
                creado.id_producto,
            )
        with pytest.raises(pyodbc.Error, match="cuentas emitidas"):
            conn.execute(
                """
                UPDATE ProductosFinancieros.Producto SET IdTipoProducto=(
                    SELECT IdTipoProducto FROM ProductosFinancieros.TipoProducto WHERE Codigo='AHORRO'
                ), TipoCuenta='Ahorro' WHERE IdProducto=?;
            """,
                creado.id_producto,
            )
        with pytest.raises(pyodbc.Error, match="tipo utilizado"):
            conn.execute(
                "UPDATE ProductosFinancieros.TipoProducto SET Codigo='D9OTRO' WHERE IdTipoProducto=?",
                tipo,
            )
        with pytest.raises(pyodbc.Error, match="incompatibles"):
            conn.execute("""UPDATE ProductosFinancieros.Producto SET TipoCuenta=NULL
                            WHERE IdProducto=(SELECT IdProducto FROM Cuentas.Cuenta WHERE NumeroCuenta='E7LAB-CUENTA')""")
        with pytest.raises(pyodbc.Error, match="Existen productos de aportación"):
            _script(conn, down)
        with pytest.raises(pyodbc.Error, match="CK_Producto_TipoCuenta"):
            conn.execute(
                "UPDATE ProductosFinancieros.Producto SET TipoCuenta='INVALIDO' WHERE CodigoProducto='D9LAB'"
            )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM ProductosFinancieros.Producto WHERE TipoCuenta IN ('Ahorro','Corriente')"
            ).fetchval()
            == anterior
        )


def test_configuracion_vent_exige_plantilla_y_rechaza_deriva(copia: str) -> None:
    with closing(_pyodbc(copia)) as conn:
        _script(conn, Path(f"{MIGRACION}.up.sql"))
        # El laboratorio ficticio tiene VENT sin jornada; en las bases institucionales la exige.
        conn.execute(
            "UPDATE Canal.Canal SET RequiereJornadaCaja=1 WHERE CodigoCanal='VENT'"
        )
        with pytest.raises(pyodbc.Error, match="57911"):
            _script(conn, CONFIGURACION)
        conn.execute(
            "EXEC sys.sp_set_session_context N'e710_procesamiento_aporte', '220000'"
        )
        with pytest.raises(pyodbc.Error, match="APORTE_CERTIFICADO"):
            _script(conn, CONFIGURACION)
        _semilla_contable(conn)
        for _ in range(2):
            _script(conn, CONFIGURACION)
        # La redención se configura después, con su propio código aprobado.
        conn.execute(
            "EXEC sys.sp_set_session_context N'e710_procesamiento_redencion', '230000'"
        )
        for _ in range(2):
            _script(conn, CONFIGURACION)
        filas = conn.execute("""
            SELECT t.CodigoTipo,t.Permitido,t.CodigoProcesamiento,t.CodigoTipoAsiento,
                   t.CodigoMovimientoCaja,t.PrefijoComprobante
            FROM Transacciones.TipoTransaccionCanal t
            JOIN Canal.Canal c ON c.IdCanal=t.IdCanal
            WHERE c.CodigoCanal='VENT'
              AND t.CodigoTipo IN ('Aporte_Certificado','Redencion_Certificado')
            ORDER BY t.CodigoTipo
        """).fetchall()
        prefijo = conn.execute("""
            SELECT t.PrefijoComprobante FROM Transacciones.TipoTransaccionCanal t
            JOIN Canal.Canal c ON c.IdCanal=t.IdCanal
            WHERE c.CodigoCanal='VENT' AND t.CodigoTipo='Deposito'
        """).fetchval()
        assert [tuple(f) for f in filas] == [
            (
                "Aporte_Certificado",
                False,
                "220000",
                "APORTE_CERTIFICADO",
                "DEPOSITO",
                prefijo,
            ),
            (
                "Redencion_Certificado",
                False,
                "230000",
                "APORTE_REDENCION_CAJA",
                "RETIRO",
                prefijo,
            ),
        ]
        conn.execute(
            "EXEC sys.sp_set_session_context N'e710_procesamiento_aporte', '220001'"
        )
        with pytest.raises(pyodbc.Error, match="difiere"):
            _script(conn, CONFIGURACION)
        assert conn.execute("SELECT @@TRANCOUNT").fetchval() == 0


def _semilla_contable(conn: pyodbc.Connection) -> None:
    """Plantillas ficticias con las líneas del paquete E4-03 y 3103 como cuenta CAPITAL."""
    if conn.execute(
        "SELECT 1 FROM Contabilidad.PlantillaAsiento WHERE CodigoPlantilla='APORTE_CERTIFICADO'"
    ).fetchone():
        return
    _script(conn, Path(f"{MIGRACION_D9}.up.sql"))
    _ejecutar(
        conn,
        """
        SET NOCOUNT ON; SET XACT_ABORT ON;
        BEGIN TRANSACTION;
        DECLARE @tipo int = (SELECT ISNULL(MAX(IdTipoProducto),0)+1 FROM ProductosFinancieros.TipoProducto);
        INSERT ProductosFinancieros.TipoProducto (IdTipoProducto,Codigo,Nombre,GeneraNumeroCuenta)
            VALUES (@tipo,'CERTIFICADO_APORTACION','Certificados de prueba',1);
        INSERT ProductosFinancieros.Producto
            (CodigoProducto,NombreProducto,TipoProducto,IdTipoProducto,TipoCuenta,
             PermiteOperacionesPresenciales,Estado,EstadoProducto)
            VALUES ('APO001','Certificados de prueba','Cuenta',@tipo,NULL,1,'A','Activo');
        INSERT ProductosFinancieros.SubProducto
            (IdProducto,CodigoSubProducto,NombreSubProducto,Estado,EstadoSubProducto)
            VALUES (SCOPE_IDENTITY(),'APO001-STD','Certificados de prueba','A','Activo');
        DECLARE @sub int = SCOPE_IDENTITY();
        INSERT ProductosFinancieros.ProductoCanalCupo
            (IdCanal,IdSubProducto,CupoDiarioMaximo,CupoMensualMaximo,MontoMaxTransaccion,
             MaxTransaccionesDia,VigenciaDesde)
        SELECT IdCanal,@sub,1000,10000,500,10,'20200101' FROM Canal.Canal WHERE CodigoCanal='VENT';
        IF NOT EXISTS (SELECT 1 FROM Contabilidad.ElementoCUC WHERE CodigoElemento='3')
            INSERT Contabilidad.ElementoCUC (CodigoElemento,Nombre,TipoCuenta,NaturalezaHabitual)
            VALUES ('3','Patrimonio','PATRIMONIO','ACREEDORA');
        INSERT Contabilidad.CuentasContables (CodigoCuenta,NombreCuenta,Naturaleza)
            VALUES ('3103','Certificados de aportación de prueba','ACREEDORA');
        -- Como 202611201000_cuentas_producto: CAPITAL de certificados con base 3103 por tipo.
        INSERT Contabilidad.ClaseCuentaProducto (IdTipoProducto,CodigoRol,CuentaBase,Nivel,Obligatorio,Orden)
            VALUES (@tipo,'CAPITAL','3103','TIPO',1,1);
        INSERT Contabilidad.CuentaProducto (IdClase,IdCuentaContable,VigenciaDesde)
        SELECT SCOPE_IDENTITY(),IdCuentaContable,'20200101'
        FROM Contabilidad.CuentasContables WHERE CodigoCuenta='3103';
        INSERT Contabilidad.ConceptoContable (CodigoConcepto,ConceptoDetalle)
            VALUES ('APORTE_CERTIFICADO','Aporte de prueba');
        DECLARE @concepto int = SCOPE_IDENTITY();
        INSERT Contabilidad.TiposAsiento (Codigo,Nombre,Descripcion)
            VALUES ('APORTE_CERTIFICADO','Aporte de prueba','Fixture E7-10');
        INSERT Contabilidad.PlantillaAsiento
            (CodigoPlantilla,IdConceptoContable,Origen,IdTipoAsiento,Nombre,Estado,VigenciaDesde)
            VALUES ('APORTE_CERTIFICADO',@concepto,'CAJA',SCOPE_IDENTITY(),'Aporte de prueba',1,'20200101');
        DECLARE @plantilla int = SCOPE_IDENTITY();
        INSERT Contabilidad.PlantillaAsientoDetalle
            (IdPlantillaAsiento,Orden,IdCuentaContable,TipoMovimiento,ComponenteImporte,OrigenCuenta,CodigoRol)
        SELECT @plantilla,1,IdCuentaContable,'DEBITO','PRINCIPAL','FIJA',NULL
        FROM Contabilidad.CuentasContables WHERE CodigoCuenta='11010510'
        UNION ALL SELECT @plantilla,2,NULL,'CREDITO','PRINCIPAL','PRODUCTO','CAPITAL';
        INSERT Contabilidad.ConceptoContable (CodigoConcepto,ConceptoDetalle)
            VALUES ('APORTE_REDENCION','Redención de prueba');
        SET @concepto = SCOPE_IDENTITY();
        INSERT Contabilidad.TiposAsiento (Codigo,Nombre,Descripcion)
            VALUES ('APORTE_REDENCION','Redención de prueba','Fixture E7-10');
        INSERT Contabilidad.PlantillaAsiento
            (CodigoPlantilla,IdConceptoContable,Origen,IdTipoAsiento,Nombre,Estado,VigenciaDesde)
            VALUES ('APORTE_REDENCION_CAJA',@concepto,'CAJA',SCOPE_IDENTITY(),'Redención de prueba',1,'20200101');
        SET @plantilla = SCOPE_IDENTITY();
        INSERT Contabilidad.PlantillaAsientoDetalle
            (IdPlantillaAsiento,Orden,IdCuentaContable,TipoMovimiento,ComponenteImporte,OrigenCuenta,CodigoRol)
        SELECT @plantilla,1,NULL,'DEBITO','PRINCIPAL','PRODUCTO','CAPITAL'
        UNION ALL SELECT @plantilla,2,IdCuentaContable,'CREDITO','PRINCIPAL','FIJA',NULL
        FROM Contabilidad.CuentasContables WHERE CodigoCuenta='11010510';
        COMMIT;
        """,
    )


def _preparar_operacion(copia: str) -> tuple[int, int, int, int, datetime]:
    """Habilita el aporte solo en la copia y crea una cuenta pendiente con mínimo 50."""
    with closing(_pyodbc(copia)) as conn:
        _script(conn, Path(f"{MIGRACION}.up.sql"))
        conn.execute(
            "UPDATE Canal.Canal SET RequiereJornadaCaja=1 WHERE CodigoCanal='VENT'"
        )
        _semilla_contable(conn)
        conn.execute(
            "EXEC sys.sp_set_session_context N'e710_procesamiento_aporte', '220000'"
        )
        conn.execute(
            "EXEC sys.sp_set_session_context N'e710_procesamiento_redencion', '230000'"
        )
        _script(conn, CONFIGURACION)
        # La bandera del pago de redención sigue apagada: la prueba la enciende después.
        _ejecutar(
            conn,
            """
            UPDATE t SET Permitido=1 FROM Transacciones.TipoTransaccionCanal t
            JOIN Canal.Canal c ON c.IdCanal=t.IdCanal
            WHERE c.CodigoCanal='VENT'
              AND t.CodigoTipo IN ('Aporte_Certificado','Redencion_Certificado');
            -- D10: el reverso diferido comprueba su bandera al aplicarse.
            UPDATE v SET Valor='true' FROM Parametros.ParametroValor v
            JOIN Parametros.Parametro p ON p.IdParametro=v.IdParametro
            WHERE p.Clave IN ('FUNCION_CAJA_APORTE','FUNCION_TRANSACCION_REVERSO');
            """,
        )
    motor = _motor(copia)
    try:
        with motor.begin() as conn:
            cuenta = conn.scalar(
                text("""
                INSERT Cuentas.Cuenta (NumeroCuenta,IdCliente,IdAgencia,IdProducto,IdSubProducto,
                                       Estado,CreadoPor,MontoAperturaAplicado)
                OUTPUT inserted.IdCuenta
                SELECT :numero,c.IdCliente,c.IdAgencia,s.IdProducto,s.IdSubProducto,
                       'PendienteDeposito',7,50
                FROM Cuentas.Cuenta c
                CROSS JOIN ProductosFinancieros.SubProducto s
                WHERE c.NumeroCuenta='E7LAB-CUENTA' AND s.CodigoSubProducto='APO001-STD'
            """),
                {"numero": f"E710-{uuid4().hex[:10]}"},
            )
            ahorro, titular = conn.execute(
                text(
                    "SELECT IdCuenta,IdCliente FROM Cuentas.Cuenta WHERE NumeroCuenta='E7LAB-CUENTA'"
                )
            ).one()
            # El pago de la redención exige un documento vigente, como en Clientes.
            assert documento_vigente(conn, titular) == ("PAS", IDENTIFICACION_LAB)
            jornada = jornada_nueva(conn, CAJERO, Decimal(500))
            dia = conn.scalar(
                text("""
                SELECT MAX(f.Fecha) FROM Contabilidad.FechaContable AS f
                JOIN Contabilidad.PeriodoContable AS p
                  ON p.Anio=YEAR(f.Fecha) AND p.Mes=MONTH(f.Fecha)
                WHERE f.EsDiaContable=1 AND p.Estado='ABIERTO'
                  AND NOT EXISTS (SELECT 1 FROM Contabilidad.CierreDiario AS c
                                  WHERE c.IdFechaContable=f.IdFechaContable)
            """)
            )
            assert dia is not None, "El laboratorio necesita un día contable abierto"
            instante = datetime.combine(dia, time(10))
            conn.execute(
                text(
                    "UPDATE Caja.JornadasCaja SET FechaHoraApertura=:inicio WHERE IdJornadaCaja=:id"
                ),
                {"inicio": instante, "id": jornada},
            )
            return int(cuenta), int(ahorro), int(titular), jornada, instante
    finally:
        motor.dispose()


def _app(monkeypatch: pytest.MonkeyPatch, motor: Engine) -> FastAPI:
    monkeypatch.setenv("APP_ENV", "development")
    get_settings.cache_clear()

    def conexion() -> Iterator[Connection]:
        with motor.connect() as conn:
            yield conn

    app = FastAPI()
    app.include_router(router)
    simular_sesion(app, usuario("CAJERO"))
    app.dependency_overrides[cooperativa] = conexion
    app.dependency_overrides[resolver_id_interno] = lambda: CAJERO
    return app


def test_aporte_redencion_tope_idempotencia_asiento_y_cuadre(
    copia: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    cuenta, ahorro, titular, jornada, instante = _preparar_operacion(copia)
    motor = _motor(copia)
    monkeypatch.setattr(nucleo, "reloj", lambda _: instante)
    monkeypatch.setattr(service, "ahora_ecuador", lambda: instante)
    fecha_contable = service.fecha_contable
    monkeypatch.setattr(
        service,
        "fecha_contable",
        lambda conn, fecha_hora=None: fecha_contable(conn, fecha_hora or instante),
    )
    eventos: list[audit.EventoAuditoria] = []
    monkeypatch.setattr(certificados, "_tope", lambda *_a, **_k: TOPE)
    monkeypatch.setattr(certificados.audit, "registrar", eventos.append)
    with motor.connect() as conn:
        denominacion = conn.scalar(
            text("SELECT MIN(IdDenominacion) FROM Catalogo.Denominacion WHERE Valor=10")
        )
    app = _app(monkeypatch, motor)
    ruta = f"/caja/jornadas/{jornada}/aportes"

    def aporte(monto: int, id_cuenta: int = cuenta) -> dict:
        return {
            "idCuenta": id_cuenta,
            "monto": f"{monto}.00",
            "registroUnico": uuid4().hex[:12].upper(),
            "desglose": [{"idDenominacion": denominacion, "cantidad": monto // 10}],
            "depositante": {"rol": "Titular", "idCliente": titular},
        }

    def cuenta_actual() -> tuple[str, Decimal]:
        with motor.connect() as conn:
            fila = conn.execute(
                text("SELECT Estado,Saldo FROM Cuentas.Cuenta WHERE IdCuenta=:id"),
                {"id": cuenta},
            ).one()
            return fila.Estado, fila.Saldo

    try:
        with TestClient(app) as cliente:
            with motor.connect() as conn:
                antes = tuple(conn.execute(CONTEO).one())
            disponible = f"/caja/cuentas/{cuenta}/certificados"
            assert cliente.get(disponible).json() == {
                "estado": "PendienteDeposito",
                "minimoPrimerAporte": 50.0,
                "montoAdicionalPermitido": 100.0,
                "redencionPorPagar": None,
            }
            # Una cuenta que no es de certificados no se consulta (contrato E6-09).
            assert (
                cliente.get(f"/caja/cuentas/{ahorro}/certificados").status_code == 404
            )

            # Primer aporte bajo el mínimo: rechazo registrado sin activar la cuenta.
            r = cliente.post(ruta, json=aporte(30))
            assert r.status_code == 422 and r.json()["code"] == "MONTO_BAJO_APERTURA"
            # Sobre el tope individual: 422 con el monto permitido y auditoría E6-09.
            r = cliente.post(ruta, json=aporte(120))
            assert r.status_code == 422, r.text
            assert r.json()["code"] == "TOPE_APORTES_EXCEDIDO"
            assert "Monto permitido: USD 100.00" in r.text
            # E6-09 audita el tope; el núcleo audita cada rechazo con el evento del aporte.
            assert [(e.accion, e.resultado) for e in eventos] == [
                ("CAJ_APORTE", "Fallido"),
                ("APO_APORTE_RECHAZADO_TOPE", "Fallido"),
                ("CAJ_APORTE", "Fallido"),
            ]
            # El aporte no se acepta en la cuenta de ahorro (contrato E6-09).
            r = cliente.post(ruta, json=aporte(20, ahorro))
            assert r.status_code == 404 and r.json()["code"] == "CUENTA_NO_ENCONTRADA"
            # El depósito común sigue rechazado en la cuenta de certificados.
            r = cliente.post(
                f"/caja/jornadas/{jornada}/depositos",
                json=aporte(60) | {"registroUnico": uuid4().hex[:12].upper()},
            )
            assert r.json()["code"] == "CERTIFICADO_REQUIERE_APORTE_ESPECIALIZADO"
            with motor.connect() as conn:
                assert tuple(conn.execute(CONTEO).one()) == antes
                assert (
                    conn.scalar(
                        text("""
                        SELECT COUNT(*) FROM Transacciones.Transaccion
                        WHERE IdCuenta=:id AND Estado='Rechazada'
                          AND TipoTransaccion='Aporte_Certificado'
                    """),
                        {"id": cuenta},
                    )
                    == 2
                )
            assert cuenta_actual() == ("PendienteDeposito", Decimal(0))

            # Dos envíos simultáneos del mismo aporte: una sola operación.
            cuerpo = aporte(60)
            barrera = Barrier(2)

            def enviar(datos: dict):
                barrera.wait(timeout=10)
                return TestClient(app).post(ruta, json=datos)

            with ThreadPoolExecutor(max_workers=2) as pool:
                respuestas = list(pool.map(enviar, (cuerpo, cuerpo)))
            assert sorted(r.status_code for r in respuestas) == [200, 201], [
                r.text for r in respuestas
            ]
            assert respuestas[0].json() == respuestas[1].json()
            comprobante = respuestas[0].json()
            assert comprobante.get("saldoDisponible") is None
            assert cuenta_actual() == ("Activa", Decimal(60))
            assert cliente.get(disponible).json()["montoAdicionalPermitido"] == 40.0
            otro = cliente.post(ruta, json=cuerpo | {"monto": "50.00"})
            assert otro.status_code == 409

            id_tx = comprobante["idTransaccion"]
            with motor.connect() as conn:
                assert conn.execute(
                    text("""
                    SELECT cc.CodigoCuenta,m.TipoMovimiento,m.Monto
                    FROM Contabilidad.MovimientosContables m
                    JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
                    JOIN Contabilidad.CuentasContables cc ON cc.IdCuentaContable=m.IdCuentaContable
                    WHERE a.IdTransaccion=:id ORDER BY cc.CodigoCuenta
                """),
                    {"id": id_tx},
                ).all() == [
                    ("11010510", "DEBITO", Decimal(60)),
                    ("3103", "CREDITO", Decimal(60)),
                ]
                assert conn.execute(
                    text("""
                    SELECT tm.Codigo,m.Monto FROM Caja.MovimientosCaja m
                    JOIN Caja.TipoMovimientoCaja tm ON tm.IdTipoMovimientoCaja=m.IdTipoMovimiento
                    WHERE m.IdTransaccion=:id
                """),
                    {"id": id_tx},
                ).all() == [("DEPOSITO", Decimal(60))]
                assert (
                    conn.scalar(
                        text("""
                        SELECT COUNT(*) FROM Auditoria.EventoPendiente
                        WHERE CodigoEvento='CAJ_APORTE'
                          AND JSON_VALUE(Contenido,'$.idObjetivo')=:id
                    """),
                        {"id": str(id_tx)},
                    )
                    == 1
                )

            # Tope bajo concurrencia: quedan 40; de dos aportes de 30 solo uno entra.
            with ThreadPoolExecutor(max_workers=2) as pool:
                barrera = Barrier(2)
                respuestas = list(pool.map(enviar, (aporte(30), aporte(30))))
            assert sorted(r.status_code for r in respuestas) == [201, 422], [
                r.text for r in respuestas
            ]
            assert cuenta_actual() == ("Activa", Decimal(90))

            # Sin plantilla vigente no queda nada del aporte.
            with motor.begin() as conn:
                conn.exec_driver_sql(
                    "UPDATE Contabilidad.PlantillaAsiento SET VigenciaHasta=VigenciaDesde "
                    "WHERE CodigoPlantilla='APORTE_CERTIFICADO'"
                )
                antes = tuple(conn.execute(CONTEO).one())
            r = cliente.post(ruta, json=aporte(10))
            assert r.status_code == 409, r.text
            with motor.begin() as conn:
                assert tuple(conn.execute(CONTEO).one()) == antes
                conn.exec_driver_sql(
                    "UPDATE Contabilidad.PlantillaAsiento SET VigenciaHasta=NULL "
                    "WHERE CodigoPlantilla='APORTE_CERTIFICADO'"
                )
            assert cuenta_actual() == ("Activa", Decimal(90))

            # --- Pago de la redención en efectivo (criterios 2 y 3) ---
            retiros = f"/caja/jornadas/{jornada}/retiros"

            def retiro(monto: int, **extra: object) -> dict:
                return {
                    "idCuenta": cuenta,
                    "monto": f"{monto}.00",
                    "registroUnico": uuid4().hex[:12].upper(),
                    "idClientePresentante": titular,
                    "tipoDocumentoVerificado": DOCUMENTO_LAB,
                    "numeroDocumentoVerificado": IDENTIFICACION_LAB,
                    **extra,
                }

            # Sin redención aprobada el retiro sigue rechazado (criterio 2).
            r = cliente.post(retiros, json=retiro(90))
            assert r.json()["code"] == "CERTIFICADO_REQUIERE_APORTE_ESPECIALIZADO"
            r = cliente.post(retiros, json=retiro(90, idRedencion=1))
            assert r.status_code == 404 and r.json()["code"] == "FUNCION_NO_DISPONIBLE"
            with motor.begin() as conn:
                conn.exec_driver_sql(
                    "UPDATE v SET Valor='true' FROM Parametros.ParametroValor v "
                    "JOIN Parametros.Parametro p ON p.IdParametro=v.IdParametro "
                    "WHERE p.Clave='FUNCION_CAJA_PAGO_REDENCION'"
                )
            r = cliente.post(retiros, json=retiro(90, idRedencion=1))
            assert r.status_code == 409 and r.json()["code"] == "REDENCION_NO_APROBADA"
            with motor.begin() as conn:
                redencion = conn.scalar(
                    text("""
                    INSERT Cuentas.RedencionAportes
                        (IdCuenta,IdSolicitud,Causa,MontoAportes,MontoDeudas,FechaAprobacion)
                    OUTPUT inserted.IdRedencion
                    VALUES (:cuenta,:solicitud,'Exclusion',90,0,CONVERT(date,SYSDATETIME()))
                """),
                    {"cuenta": cuenta, "solicitud": int(uuid4().int % 10**12)},
                )
            consulta = cliente.get(disponible).json()
            assert consulta["redencionPorPagar"] == {
                "idRedencion": redencion,
                "montoAutorizado": 90.0,
            }
            assert consulta["montoAdicionalPermitido"] == 0.0
            # Con la redención aprobada ya no se aceptan aportes (E6-09).
            r = cliente.post(ruta, json=aporte(10))
            assert r.status_code == 409 and r.json()["code"] == "CUENTA_SIN_APORTES"
            r = cliente.post(retiros, json=retiro(90, idRedencion=redencion + 1))
            assert r.status_code == 409 and r.json()["code"] == "REDENCION_NO_COINCIDE"
            r = cliente.post(retiros, json=retiro(50, idRedencion=redencion))
            assert r.status_code == 422, r.text
            assert r.json()["code"] == "MONTO_REDENCION_DISTINTO"
            assert "Monto autorizado: USD 90.00" in r.text
            # Otra persona no cobra la redención.
            r = cliente.post(
                retiros, json=retiro(90, idRedencion=redencion, idClientePresentante=9)
            )
            assert r.status_code == 422 and r.json()["code"] == "PERSONA_NO_AUTORIZADA"
            assert cuenta_actual() == ("Activa", Decimal(90))

            # Dos cobros simultáneos de la misma redención con claves distintas: uno solo.
            with ThreadPoolExecutor(max_workers=2) as pool:
                barrera = Barrier(2)
                respuestas = list(
                    pool.map(
                        lambda datos: (
                            barrera.wait(timeout=10),
                            TestClient(app).post(retiros, json=datos),
                        )[1],
                        (
                            retiro(90, idRedencion=redencion),
                            retiro(90, idRedencion=redencion),
                        ),
                    )
                )
            assert sorted(r.status_code for r in respuestas) == [201, 409], [
                r.text for r in respuestas
            ]
            pagado = next(r for r in respuestas if r.status_code == 201).json()
            rechazado = next(r for r in respuestas if r.status_code == 409).json()
            assert rechazado["code"] == "REDENCION_SIN_MONTO_AUTORIZADO"
            assert pagado["tipoTransaccion"] == "Redencion_Certificado"
            assert cuenta_actual() == ("Activa", Decimal(0))
            with motor.connect() as conn:
                id_pago = pagado["idTransaccion"]
                assert conn.execute(
                    text("""
                    SELECT r.MontoPagado,p.IdTransaccion,p.Monto
                    FROM Cuentas.RedencionAportes r
                    JOIN Cuentas.PagoRedencion p ON p.IdRedencion=r.IdRedencion
                    WHERE r.IdRedencion=:id
                """),
                    {"id": redencion},
                ).all() == [(Decimal(90), id_pago, Decimal(90))]
                assert conn.execute(
                    text("""
                    SELECT cc.CodigoCuenta,m.TipoMovimiento,m.Monto
                    FROM Contabilidad.MovimientosContables m
                    JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
                    JOIN Contabilidad.CuentasContables cc ON cc.IdCuentaContable=m.IdCuentaContable
                    WHERE a.IdTransaccion=:id ORDER BY cc.CodigoCuenta
                """),
                    {"id": id_pago},
                ).all() == [
                    ("11010510", "CREDITO", Decimal(90)),
                    ("3103", "DEBITO", Decimal(90)),
                ]
                assert conn.execute(
                    text("""
                    SELECT tm.Codigo,m.Monto FROM Caja.MovimientosCaja m
                    JOIN Caja.TipoMovimientoCaja tm ON tm.IdTipoMovimientoCaja=m.IdTipoMovimiento
                    WHERE m.IdTransaccion=:id
                """),
                    {"id": id_pago},
                ).all() == [("RETIRO", Decimal(90))]
                assert (
                    conn.scalar(
                        text("""
                        SELECT COUNT(*) FROM Auditoria.EventoPendiente
                        WHERE CodigoEvento='CAJ_PAGO_REDENCION'
                          AND JSON_VALUE(Contenido,'$.idObjetivo')=:id
                    """),
                        {"id": str(id_pago)},
                    )
                    == 1
                )

            # El cuadre suma el aporte en depósitos y la redención en retiros (Python y disparador).
            r = cliente.post(f"/caja/jornadas/{jornada}/cuadre", json={})
            assert r.status_code == 201, r.text
            assert Decimal(r.json()["totalDepositos"]) == Decimal(90)
            assert Decimal(r.json()["totalRetiros"]) == Decimal(90)
            r = cliente.put(
                f"/caja/jornadas/{jornada}/cuadre/conteo",
                json={"saldoFinalFisico": "500.00"},
            )
            assert r.status_code == 200, r.text
            assert r.json()["estadoCuadre"] == "CUADRADO"

        # Con efectivo de aportes en caja la reversión de la migración se niega.
        with (
            closing(_pyodbc(copia)) as conn,
            pytest.raises(pyodbc.Error, match="57910"),
        ):
            _script(conn, Path(f"{MIGRACION}.down.sql"))
    finally:
        motor.dispose()


@dataclass
class EntornoReverso:
    motor: Engine
    seguridad: Engine
    cola: Servicio
    cajero: Actor
    supervisor: Actor
    contexto: ContextoAuditoria
    cuenta: int
    titular: int
    jornada: int
    instante: datetime
    denominacion: int


def _entorno_reverso(
    copia: str, seguridad_copia: str, monkeypatch: pytest.MonkeyPatch
) -> EntornoReverso:
    """Cuenta de certificados pendiente y jornada con inventario por denominación."""
    cuenta, _, titular, jornada, instante = _preparar_operacion(copia)
    motor = _motor(copia)
    seguridad = _motor(seguridad_copia)
    for modulo in (service, reversos, contabilidad):
        monkeypatch.setattr(modulo, "ahora_ecuador", lambda: instante)
    monkeypatch.setattr(nucleo, "reloj", lambda _: instante)
    fecha_contable = service.fecha_contable
    monkeypatch.setattr(
        service,
        "fecha_contable",
        lambda conn, fecha_hora=None: fecha_contable(conn, fecha_hora or instante),
    )
    monkeypatch.setattr(certificados, "_tope", lambda *_a, **_k: TOPE)
    monkeypatch.setattr(certificados.audit, "registrar", lambda _e: None)
    cajero = Actor(
        "qa-e710",
        # Organización propia por entorno: la cola E0-08 deduplica por organización.
        f"org-e710-{uuid4().hex[:8]}",
        None,
        CAJERO,
        ("CAJERO",),
        frozenset({"trx-reversar"}),
        ("001",),
    )
    supervisor = Actor(
        "qa-e710-sup",
        cajero.organizacion,
        None,
        9,
        ("SUPERVISOR",),
        frozenset({"trx-aprobar-reverso"}),
        ("001",),
    )
    identidades = {a.sujeto: a for a in (cajero, supervisor)}
    monkeypatch.setattr(identidad, "vigente", lambda sujeto, _org: identidades[sujeto])
    operaciones = Registro()
    operaciones.agregar(reversos.OPERACION)
    cola = Servicio(seguridad, motor, operaciones, identidad.vigente)
    with motor.begin() as conn:
        denominacion = conn.scalar(
            text("SELECT MIN(IdDenominacion) FROM Catalogo.Denominacion WHERE Valor=10")
        )
        dotacion = conn.scalar(
            text(
                "SELECT IdDotacionCaja FROM Caja.DotacionesCaja WHERE IdJornadaCaja=:j"
            ),
            {"j": jornada},
        )
        conn.execute(
            text("""
                INSERT Caja.DotacionCajaDenominacion(IdDotacionCaja,IdDenominacion,Cantidad)
                VALUES (:dotacion,:denominacion,50)
            """),
            {"dotacion": dotacion, "denominacion": denominacion},
        )
        inventario.iniciar(conn, jornada, dotacion)
    return EntornoReverso(
        motor,
        seguridad,
        cola,
        cajero,
        supervisor,
        ContextoAuditoria(),
        cuenta,
        titular,
        jornada,
        instante,
        int(denominacion),
    )


def test_reverso_de_aporte_restaura_apertura_asiento_espejo_y_cuadre(
    copia: str, seguridad_copia: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """E7-08 (#405): el aporte se reversa como depósito; la redención pagada no."""
    e = _entorno_reverso(copia, seguridad_copia, monkeypatch)
    motor, seguridad, cola = e.motor, e.seguridad, e.cola
    cajero, supervisor, contexto = e.cajero, e.supervisor, e.contexto
    cuenta, titular, jornada, instante = e.cuenta, e.titular, e.jornada, e.instante
    denominacion = e.denominacion
    try:
        with TestClient(_app(monkeypatch, motor)) as cliente:
            r = cliente.post(
                f"/caja/jornadas/{jornada}/aportes",
                json={
                    "idCuenta": cuenta,
                    "monto": "60.00",
                    "registroUnico": uuid4().hex[:12].upper(),
                    "desglose": [{"idDenominacion": denominacion, "cantidad": 6}],
                    "depositante": {"rol": "Titular", "idCliente": titular},
                },
            )
            assert r.status_code == 201, r.text
            id_aporte = r.json()["idTransaccion"]

            def propuesta(piezas: int) -> dict:
                return reversos.PropuestaReverso(
                    motivo="Aporte registrado por error (prueba ficticia)",
                    desglose=[
                        Desglose.model_validate(
                            {"idDenominacion": denominacion, "cantidad": piezas}
                        )
                    ],
                    id_solicitante=CAJERO,
                    organizacion=cajero.organizacion,
                    ip="127.0.0.1",
                ).model_dump()

            def solicitar(id_tx: int, piezas: int = 6) -> int:
                return cola.solicitar(
                    cajero,
                    reversos.CODIGO,
                    Objetivo("Transaccion", str(id_tx), "001"),
                    propuesta(piezas),
                    instante.date(),
                    contexto,
                )

            with motor.connect() as conn:
                # Aporte y pago de la redención de la prueba anterior en esta copia.
                liquidado, pago = conn.execute(
                    text("""
                    SELECT MIN(CASE WHEN TipoTransaccion='Aporte_Certificado' THEN t.IdTransaccion END),
                           MIN(CASE WHEN TipoTransaccion='Redencion_Certificado' THEN t.IdTransaccion END)
                    FROM Transacciones.Transaccion t
                    WHERE t.Estado='Completada' AND t.TipoOperacion='Normal'
                      AND EXISTS (SELECT 1 FROM Cuentas.RedencionAportes r WHERE r.IdCuenta=t.IdCuenta)
                """)
                ).one()
            if pago is not None:
                # La redención pagada no es reversible (#405).
                with pytest.raises(HTTPException, match="REVERSO_NO_SOPORTADO"):
                    solicitar(pago, 9)
            if liquidado is not None:
                # La liquidación fijó MontoAportes: sus aportes ya no se reversan.
                with pytest.raises(HTTPException, match="REVERSO_NO_SOPORTADO"):
                    solicitar(liquidado)
            # Las piezas deben sumar el aporte.
            with pytest.raises(HTTPException, match="DESGLOSE_REVERSO_INVALIDO"):
                solicitar(id_aporte, 5)

            id_solicitud = solicitar(id_aporte)
            cola.aprobar(supervisor, id_solicitud, None, contexto)
            with pytest.raises(HTTPException, match="YA_REVERSADA"):
                solicitar(id_aporte)

            with motor.connect() as conn:
                # El primer aporte activó la cuenta: el reverso restaura la apertura.
                assert conn.execute(
                    text(
                        "SELECT Estado,Saldo,FechaActivacion FROM Cuentas.Cuenta WHERE IdCuenta=:id"
                    ),
                    {"id": cuenta},
                ).one() == ("PendienteDeposito", Decimal(0), None)
                assert (
                    conn.scalar(
                        text("""
                    SELECT COUNT(*) FROM Cuentas.CuentaEvento
                    WHERE IdCuenta=:id AND TipoEvento='ReversoActivacion'
                """),
                        {"id": cuenta},
                    )
                    == 1
                )
                espejo, estado = conn.execute(
                    text("""
                    SELECT r.IdTransaccion,o.Estado FROM Transacciones.Transaccion r
                    JOIN Transacciones.Transaccion o ON o.IdTransaccion=r.IdTransaccionRelacionada
                    WHERE r.IdTransaccionRelacionada=:id AND r.TipoOperacion='Reverso'
                      AND r.TipoTransaccion='Aporte_Certificado' AND r.Estado='Completada'
                """),
                    {"id": id_aporte},
                ).one()
                assert estado == "Reversada"
                # Asiento espejo del día: 3103 al debe y caja al haber.
                assert conn.execute(
                    text("""
                    SELECT cc.CodigoCuenta,m.TipoMovimiento,m.Monto
                    FROM Contabilidad.MovimientosContables m
                    JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
                    JOIN Contabilidad.CuentasContables cc ON cc.IdCuentaContable=m.IdCuentaContable
                    WHERE a.IdTransaccion=:id ORDER BY cc.CodigoCuenta
                """),
                    {"id": espejo},
                ).all() == [
                    ("11010510", "CREDITO", Decimal(60)),
                    ("3103", "DEBITO", Decimal(60)),
                ]
                assert conn.execute(
                    text("""
                    SELECT tm.Codigo,tm.Naturaleza,m.Monto FROM Caja.MovimientosCaja m
                    JOIN Caja.TipoMovimientoCaja tm ON tm.IdTipoMovimientoCaja=m.IdTipoMovimiento
                    WHERE m.IdTransaccion=:id
                """),
                    {"id": espejo},
                ).all() == [("REVERSO_DEPOSITO", "E", Decimal(60))]
                assert inventario.existencias(conn, jornada) == {denominacion: 50}
            # El cajero que pidió el reverso imprime su comprobante (#405). Sin crear
            # Organizacion.Usuarios en Cooperativa: vive en SeguridadDB (traceId deec20fc).
            monkeypatch.setattr(comprobantes, "get_engine", lambda _base: seguridad)
            with motor.connect() as conn:
                pdf = comprobantes.imprimir(
                    conn, replace(usuario("CAJERO"), id_interno=CAJERO), espejo, "::1"
                )
                assert pdf.startswith(b"%PDF")
                assert (
                    conn.scalar(
                        text(
                            "SELECT Tipo FROM Transacciones.ComprobanteImpresion WHERE IdTransaccion=:id"
                        ),
                        {"id": espejo},
                    )
                    == "Original"
                )

            respuesta = cliente.get(f"/caja/jornadas/{jornada}/movimientos")
            assert respuesta.status_code == 200, respuesta.text
            movimientos = {
                fila["idTransaccion"]: fila for fila in respuesta.json()["items"]
            }
            original = movimientos[id_aporte]
            reverso = movimientos[espejo]
            assert (
                original["tipoTransaccion"]
                == reverso["tipoTransaccion"]
                == "Aporte_Certificado"
            )
            assert original["tipoOperacion"] == "Normal"
            assert original["estadoTransaccion"] == "Reversada"
            assert reverso["tipoOperacion"] == "Reverso"
            assert reverso["idTransaccionRelacionada"] == id_aporte
            assert original["naturaleza"] == "I" and reverso["naturaleza"] == "E"

            # El cuadre descuenta el reverso de los depósitos (Python y disparador).
            r = cliente.post(f"/caja/jornadas/{jornada}/cuadre", json={})
            assert r.status_code == 201, r.text
            assert Decimal(r.json()["totalDepositos"]) == Decimal(0)
            assert Decimal(r.json()["saldoEsperado"]) == Decimal(500)
            with motor.connect() as conn:
                assert conn.scalar(
                    text(
                        "SELECT TotalDepositos FROM Caja.CuadreCaja WHERE IdJornadaCaja=:j"
                    ),
                    {"j": jornada},
                ) == Decimal(0)
    finally:
        motor.dispose()
        seguridad.dispose()


@pytest.mark.parametrize("primero", ["liquidacion", "reverso"])
def test_liquidacion_y_reverso_concurrentes_no_dejan_estados_incoherentes(
    copia: str, seguridad_copia: str, monkeypatch: pytest.MonkeyPatch, primero: str
) -> None:
    """Control interno: la liquidación E6-09 y el reverso del aporte se serializan.

    - Si la liquidación toma primero la cuenta, el reverso espera y luego se rechaza.
    - Si el reverso va primero, la liquidación espera y lee el saldo ya reversado: nunca
      fija MontoAportes con un aporte que se está deshaciendo.
    Se usan los bloqueos reales de E6-09 (`aportes_repository.cuenta`, `redencion` y
    `guardar_redencion`) y la aprobación E0-08 real del reverso.
    """
    e = _entorno_reverso(copia, seguridad_copia, monkeypatch)
    try:
        with TestClient(_app(monkeypatch, e.motor)) as cliente:
            r = cliente.post(
                f"/caja/jornadas/{e.jornada}/aportes",
                json={
                    "idCuenta": e.cuenta,
                    "monto": "60.00",
                    "registroUnico": uuid4().hex[:12].upper(),
                    "desglose": [{"idDenominacion": e.denominacion, "cantidad": 6}],
                    "depositante": {"rol": "Titular", "idCliente": e.titular},
                },
            )
            assert r.status_code == 201, r.text
        id_aporte = r.json()["idTransaccion"]
        id_solicitud = e.cola.solicitar(
            e.cajero,
            reversos.CODIGO,
            Objetivo("Transaccion", str(id_aporte), "001"),
            reversos.PropuestaReverso(
                motivo="Prueba de concurrencia (ficticia)",
                desglose=[
                    Desglose.model_validate(
                        {"idDenominacion": e.denominacion, "cantidad": 6}
                    )
                ],
                id_solicitante=CAJERO,
                organizacion=e.cajero.organizacion,
                ip="127.0.0.1",
            ).model_dump(),
            e.instante.date(),
            e.contexto,
        )
        tomado, seguir = Event(), Event()
        leido: list[tuple[str, Decimal]] = []

        def liquidar() -> None:
            with e.motor.connect() as conn, conn.begin():
                fila = repo_certificados.cuenta(
                    conn, e.cuenta, "001", bloquear_titular=True
                )
                leido.append((fila["Estado"], fila["Saldo"]))
                if (
                    fila["Saldo"] > 0
                    and repo_certificados.redencion(conn, e.cuenta) is None
                ):
                    repo_certificados.guardar_redencion(
                        conn,
                        e.cuenta,
                        int(uuid4().int % 10**12),
                        "Exclusion",
                        fila["Saldo"],
                        Decimal(0),
                        e.instante.date(),
                    )
                tomado.set()
                assert seguir.wait(timeout=30)

        def aprobar() -> str:
            try:
                e.cola.aprobar(e.supervisor, id_solicitud, None, e.contexto)
                return "aplicado"
            except HTTPException as error:
                return cast(dict[str, str], error.detail)["code"]

        if primero == "liquidacion":
            foto = text("""
                SELECT (SELECT COUNT(*) FROM Transacciones.Transaccion),
                       (SELECT COUNT(*) FROM Contabilidad.AsientoContable),
                       (SELECT COUNT(*) FROM Seguridad.AprobacionAplicada)
            """)
            with e.motor.connect() as conn:
                antes = conn.execute(foto).one()
            with ThreadPoolExecutor(max_workers=2) as pool:
                liquidacion = pool.submit(liquidar)
                assert tomado.wait(timeout=30)
                reverso = pool.submit(aprobar)
                # El reverso queda bloqueado mientras la liquidación no confirme.
                with pytest.raises(FuturesTimeout):
                    reverso.result(timeout=3)
                seguir.set()
                liquidacion.result(timeout=30)
                # Rechazo definitivo de negocio confirmado sin comprobante: E0-08 cierra
                # la solicitud como Fallida con el motivo real.
                assert reverso.result(timeout=60) == "REVERSO_NO_SOPORTADO"
            # La recuperación ya no la reintenta: dejó de estar aprobada.
            with pytest.raises(HTTPException, match="SOLICITUD_NO_PENDIENTE"):
                e.cola.ejecutar(
                    id_solicitud,
                    e.cajero.organizacion,
                    None,
                    ContextoAuditoria(canal="SISTEMA"),
                )
            with e.seguridad.connect() as seg:
                solicitud = (
                    seg.execute(
                        text(
                            "SELECT Estado,EnCurso,CodigoError,Intentos FROM Seguridad.SolicitudAprobacion WHERE IdSolicitud=:id"
                        ),
                        {"id": id_solicitud},
                    )
                    .mappings()
                    .one()
                )
                comentario = seg.scalar(
                    text(
                        "SELECT TOP(1) Comentario FROM Seguridad.SolicitudAprobacionEvento WHERE IdSolicitud=:id ORDER BY IdEvento DESC"
                    ),
                    {"id": id_solicitud},
                )
                auditada = seg.scalar(
                    text("""
                        SELECT COUNT(*) FROM Auditoria.EventoPendiente
                        WHERE CodigoEvento='APR_SOLICITUD_RESUELTA'
                          AND JSON_VALUE(Contenido,'$.idSolicitud')=:id
                          AND JSON_VALUE(Contenido,'$.cambios.codigo')='REVERSO_NO_SOPORTADO'
                    """),
                    {"id": str(id_solicitud)},
                )
            assert dict(solicitud) == {
                "Estado": "Fallida",
                "EnCurso": False,
                "CodigoError": "REVERSO_NO_SOPORTADO",
                "Intentos": 0,
            }
            assert (
                comentario == "La cuenta ya tiene una liquidación de aportes aprobada."
            )
            assert auditada == 1
            with e.motor.connect() as conn:
                # Ni transacciones, ni asientos, ni comprobantes nuevos.
                assert conn.execute(foto).one() == antes
        else:
            pausa, continuar = Event(), Event()
            confirmar = reversos._confirmar_estado_original

            def confirmar_con_pausa(conn: Connection, id_original: int) -> None:
                confirmar(conn, id_original)
                if id_original == id_aporte:
                    pausa.set()
                    assert continuar.wait(timeout=30)

            monkeypatch.setattr(
                reversos, "_confirmar_estado_original", confirmar_con_pausa
            )
            seguir.set()
            with ThreadPoolExecutor(max_workers=2) as pool:
                reverso = pool.submit(aprobar)
                assert pausa.wait(timeout=60)
                liquidacion = pool.submit(liquidar)
                # La liquidación espera el bloqueo de la cuenta que tiene el reverso.
                with pytest.raises(FuturesTimeout):
                    liquidacion.result(timeout=3)
                continuar.set()
                assert reverso.result(timeout=60) == "aplicado"
                liquidacion.result(timeout=60)
            # Leyó el saldo posterior al reverso y no fijó ninguna liquidación.
            assert leido == [("PendienteDeposito", Decimal(0))]

        with e.motor.connect() as conn:
            redencion = conn.execute(
                text(
                    "SELECT MontoAportes FROM Cuentas.RedencionAportes WHERE IdCuenta=:id"
                ),
                {"id": e.cuenta},
            ).scalar_one_or_none()
            estado, saldo = conn.execute(
                text("SELECT Estado,Saldo FROM Cuentas.Cuenta WHERE IdCuenta=:id"),
                {"id": e.cuenta},
            ).one()
            reversada = repo_transacciones.existe_reverso(conn, id_aporte)
        if primero == "liquidacion":
            # La liquidación quedó intacta con el aporte vigente; no hubo reverso.
            assert (redencion, estado, saldo, reversada) == (
                Decimal(60),
                "Activa",
                Decimal(60),
                False,
            )
        else:
            assert (redencion, estado, saldo, reversada) == (
                None,
                "PendienteDeposito",
                Decimal(0),
                True,
            )
    finally:
        e.motor.dispose()
        e.seguridad.dispose()


def test_d9_concilia_apertura_y_cambia_al_primer_cierre(copia, monkeypatch):
    with closing(_pyodbc(copia)) as sql:
        _semilla_contable(sql)
    engine = create_engine(
        "mssql+pyodbc://",
        creator=lambda: pyodbc.connect(ODBC + f"DATABASE={copia};"),
        poolclass=NullPool,
    )
    monkeypatch.setattr(certificados.general, "valor", lambda *_: Decimal(5))
    with engine.connect() as conn, conn.begin() as tx:
        conn.exec_driver_sql("""
            IF EXISTS (SELECT 1 FROM Organizacion.Entidad WHERE IdEntidad=1)
                UPDATE Organizacion.Entidad SET Segmento=3 WHERE IdEntidad=1;
            ELSE
                INSERT Organizacion.Entidad
                    (IdEntidad,RUC,RazonSocial,FechaConstitucion,RepresentanteLegal,
                     IdentificacionRepresentante,ModificadoPor,Segmento)
                VALUES (1,'1790000000001','Laboratorio D9','20200101','Fixture','1790000000',7,3);
            INSERT Contabilidad.CuentasContables (CodigoCuenta,NombreCuenta,Naturaleza)
                VALUES ('3198','Capital ficticio D9','ACREEDORA');
            UPDATE Contabilidad.ClaseCuentaProducto SET CuentaBase='3198'
            WHERE IdTipoProducto=2 AND CodigoRol='CAPITAL';
            INSERT Contabilidad.CuentasContables (CodigoCuenta,NombreCuenta,Naturaleza)
                VALUES ('11010599','Activo ficticio D9','DEUDORA');
            UPDATE d SET IdCuentaContable=c.IdCuentaContable
            FROM Contabilidad.PlantillaAsientoDetalle d
            JOIN Contabilidad.PlantillaAsiento p ON p.IdPlantillaAsiento=d.IdPlantillaAsiento
            CROSS JOIN Contabilidad.CuentasContables c
            WHERE p.CodigoPlantilla='APORTE_CERTIFICADO' AND d.Orden=1
              AND c.CodigoCuenta='11010599';
            UPDATE v SET IdCuentaContable=c.IdCuentaContable
            FROM Contabilidad.CuentaProducto v
            JOIN Contabilidad.ClaseCuentaProducto k ON k.IdClase=v.IdClase
            CROSS JOIN Contabilidad.CuentasContables c
            WHERE k.IdTipoProducto=2 AND k.CodigoRol='CAPITAL' AND c.CodigoCuenta='3198';
        """)
        apertura = date(2026, 12, 1)
        segundo = date(2026, 12, 2)
        assert certificados._tope(conn, apertura, anual=False) == Decimal(0)
        assert certificados._tope(conn, apertura, anual=True) is None
        cuenta = repo_certificados.grupo_capital(
            conn, apertura, validar_imputacion=True
        )
        assert cuenta is not None
        for fecha, monto in ((apertura, Decimal(1000)), (segundo, Decimal(500))):
            fecha_contable = conn.scalar(
                text(
                    "SELECT IdFechaContable FROM Contabilidad.FechaContable WHERE Fecha=:fecha"
                ),
                {"fecha": fecha},
            )
            generar_asiento(
                conn,
                OperacionContable(
                    "APORTE_CERTIFICADO",
                    f"D9-{fecha}",
                    "001",
                    fecha_contable,
                    7,
                    datetime.combine(fecha, time(10)),
                    {"PRINCIPAL": monto},
                    cuentas_por_rol={("PRODUCTO", "CAPITAL"): cuenta},
                ),
            )
        assert certificados._tope(conn, apertura, anual=False) == Decimal(50)
        assert certificados._tope(conn, segundo, anual=False) == Decimal(75)
        balance = libros.balance_comprobacion(conn, apertura, segundo, None, 4)
        assert next(f for f in balance["cuentas"] if f["id_cuenta_contable"] == cuenta)[
            "saldo_final"
        ] == Decimal(1500)
        assert libros.mayor(conn, cuenta, apertura, segundo, None, 1, 10)[
            "saldo_final"
        ] == Decimal(1500)
        conn.exec_driver_sql("""
            UPDATE Contabilidad.PeriodoContable SET Estado='CERRADO', FechaCierre=SYSUTCDATETIME(), CerradoPor=7
            WHERE Anio=2026 AND Mes=12;
        """)
        assert certificados._tope(conn, date(2027, 1, 1), anual=False) == Decimal(75)
        assert certificados._tope(conn, date(2027, 1, 1), anual=True) == Decimal(75)
        tx.rollback()
    engine.dispose()
