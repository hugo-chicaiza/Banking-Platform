"""GOB-I01 (#1020) · Órganos de gobierno por la API, en SQL Server real y desechable.

Dos cooperativas con el aislamiento activo y las lecturas por versión de fila, como en
Azure. Corre igual que test_notificaciones_sql.py: workflow "SQL aislado E6" o
NOT_SQL_LOCAL=1.
"""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier
from uuid import uuid4

import pyodbc
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import DBAPIError

from app.core.database import entidad
from app.core.database.db import cooperativa
from app.core.security.auth import usuario_actual
from app.main import app
from app.modules.organizacion import comites, expediente, gobierno
from app.modules.organizacion import expediente_reglas as reglas
from scripts import generar_aislamiento as rls
from scripts import multientidad_fase3, verificar_multientidad
from tests.integration.test_notificaciones_sql import (
    _EN_CI,
    _MIGRACIONES,
    _admin,
    _motor,
    pytestmark,
)
from tests.sesion import usuario_con_roles

__all__ = ["_EN_CI", "pytestmark"]

_ORGANOS = "cooperativa/202612310900_gob_i01_organos"
_EVENTOS = "seguridad/202612310910_gob_i01_eventos"
_TABLAS = ("DignidadGobierno", "MiembroGobierno", "OrganoGobierno")
# Comités y expediente: la consulta de gobierno ya los lee
_POSTERIORES = (
    "cooperativa/202612311400_gob_i01_comites",
    "seguridad/202612311410_gob_i01_comites_eventos",
    "cooperativa/202612311500_gob_i01_expediente",
    "seguridad/202612311510_gob_i01_expediente_eventos",
)
HOY = date(2026, 12, 30)
API = "/api/v1/organizacion/gobierno"
# Usuario sin más permisos que los del rol de la aplicación
APLICACION = "aplicacion_prueba"
_ROL = f"""
    CREATE ROLE multientidad_aplicacion;
    CREATE USER {APLICACION} WITHOUT LOGIN;
    ALTER ROLE multientidad_aplicacion ADD MEMBER {APLICACION};
"""
# Lo que ese rol ya tiene en las tablas ajenas que usan las rutas. Los permisos de las
# tablas de gobierno los concede solo su migración
_PERMISOS_AJENOS = """
    GRANT SELECT ON SCHEMA::Clientes TO multientidad_aplicacion;
    GRANT SELECT ON SCHEMA::Cuentas TO multientidad_aplicacion;
    GRANT SELECT ON SCHEMA::ProductosFinancieros TO multientidad_aplicacion;
    GRANT SELECT ON SCHEMA::Credito TO multientidad_aplicacion;
    GRANT INSERT ON Auditoria.EventoPendiente TO multientidad_aplicacion;
"""
_ENT = (
    "IdEntidad smallint NOT NULL "
    "DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad')))"
)
# Lo que la comprobación del expediente lee de otros módulos
_DEL_EXPEDIENTE = f"""
    CREATE TABLE Clientes.ClienteRelacion({_ENT}, IdCliente int,
        IdClienteRelacionado int, TipoRelacion varchar(20),
        GradoParentesco tinyint NULL, FechaInicio date,
        FechaFin date NULL, FinalizadoEn datetime2 NULL);
    CREATE TABLE Credito.Credito({_ENT}, IdCredito int, IdCliente int,
        IdSubProducto int, Estado varchar(15));
    CREATE TABLE Credito.CreditoCuota({_ENT}, IdCredito int, Vencimiento date,
        Estado varchar(10), ReemplazadaDesde date NULL);
"""
_PERSONAL = f"""
    CREATE TABLE Organizacion.Usuarios({_ENT}, UsuarioID int NOT NULL,
        Nombres nvarchar(100), Apellidos nvarchar(100), Cedula varchar(20),
        Estado varchar(10), RolesWorkOS varchar(200), KeyUsuario varchar(100),
        BajaPersonalUTC datetime2 NULL);
    CREATE TABLE Organizacion.Cargo({_ENT}, IdCargo int, Nombre nvarchar(120));
"""
_PROPIAS = {
    "Clientes": ("Cliente", "ClienteRelacion"),
    "Cuentas": ("Cuenta", "RedencionAportes"),
    "Credito": ("Credito", "CreditoCuota"),
    "Organizacion": ("Agencia", "Usuarios", "Cargo"),
}
# Antes de vaciar miembros e integrantes
_VACIAR_EXPEDIENTE = (
    "DELETE Organizacion.ImpedimentoGobierno; DELETE Organizacion.DeclaracionGobierno; "
    "DELETE Organizacion.DocumentoGobierno; DELETE Organizacion.ParentescoGobierno"
)
_PAPEL = """
    INSERT Organizacion.DocumentoGobierno (IdMiembro, Clase, ClaveAlmacenamiento,
        NombreOriginal, TipoContenido, TamanoBytes, HashSha256, Fecha, Horas, Nivel,
        Afin, RegistradoPor)
    VALUES ({miembro}, 'Capacitacion', 'sin-archivo', 'curso.pdf', 'application/pdf',
        1, 0x00, '{fecha}', 100, NULL, NULL, 1);
    INSERT Organizacion.DeclaracionGobierno (IdMiembro, Fecha, Motivo, RegistradoPor)
    VALUES ({miembro}, '2026-12-01', 'Alta', 1);
"""


def sin_impedimentos(cargo: str | None = None, tipo: str | None = None) -> dict:
    return {
        "impedimentos": [
            {"codigo": c, "declarado": False} for c in reglas.codigos(cargo, tipo)
        ]
    }


# Del 1 al 40 en cada cooperativa; el 40 es cliente sin cuenta de aportaciones
_CLIENTES = 40
_ESQUEMA = f"""
    CREATE TABLE Clientes.Cliente({_ENT}, IdCliente int NOT NULL, Nombres varchar(250),
        Apellidos varchar(250), RazonSocial varchar(250), Identificacion varchar(20),
        PRIMARY KEY (IdCliente, IdEntidad));
    CREATE TABLE Cuentas.Cuenta({_ENT}, IdCuenta int IDENTITY PRIMARY KEY, IdCliente int,
        IdSubProducto int, Estado varchar(18), FechaActivacion datetime2 NULL);
    CREATE TABLE Cuentas.RedencionAportes({_ENT}, IdCuenta int, MontoNeto decimal(18,2),
        MontoPagado decimal(18,2));
    CREATE TABLE ProductosFinancieros.SubProducto(IdSubProducto int, IdProducto int,
        CodigoSubProducto varchar(20));
    CREATE TABLE ProductosFinancieros.Producto(IdProducto int, IdTipoProducto int);
    CREATE TABLE ProductosFinancieros.TipoProducto(IdTipoProducto int, Codigo varchar(40));
    INSERT ProductosFinancieros.SubProducto VALUES (1, 1, 'APO001-STD');
    INSERT ProductosFinancieros.Producto VALUES (1, 1);
    INSERT ProductosFinancieros.TipoProducto VALUES (1, 'CERTIFICADO_APORTACION');
    CREATE TABLE Organizacion.Agencia({_ENT}, IdAgencia char(3) NOT NULL);
    CREATE TABLE Auditoria.EventoPendiente(IdEvento uniqueidentifier PRIMARY KEY,
        CodigoEvento varchar(50), Contenido nvarchar(max));
    CREATE TABLE Auditoria.Bitacora(CodigoEvento varchar(50), NombreAccion varchar(50));
    CREATE TABLE Auditoria.TipoEvento(CodigoEvento varchar(50) PRIMARY KEY,
        Modulo varchar(30), Severidad varchar(15), EnTransaccion bit,
        Estado char(1) NOT NULL DEFAULT 'A');
"""
_SIEMBRA = """
    INSERT Clientes.Cliente (IdCliente, Nombres, Apellidos, Identificacion)
    SELECT value, CONCAT('Persona', value), CONCAT('Entidad', {e}),
        -- Cada cliente con su cédula: la comparten solo sus propias fichas
        CASE value WHEN 1 THEN '0100000009' WHEN 9 THEN '0100000001'
        ELSE CONCAT('01', RIGHT(CONCAT('00000000', value), 8)) END
    FROM GENERATE_SERIES(1, {n});
    INSERT Cuentas.Cuenta (IdCliente, IdSubProducto, Estado, FechaActivacion)
    SELECT value, 1, 'Activa', '2010-01-01' FROM GENERATE_SERIES(1, {n} - 1);
"""


def _sql(motor, sentencia: str, numero: int = 1) -> None:
    with entidad.en_entidad(entidad.Entidad(numero)), motor.begin() as conn:
        _ejecutar(conn, sentencia)


def _ejecutar(conn, sentencia: str) -> None:
    """Recorre todos los resultados: si no, el fallo de la segunda sentencia de un lote
    en adelante se pierde."""
    cursor = conn.connection.cursor()
    try:
        cursor.execute(sentencia)
        while cursor.nextset():
            pass
    except pyodbc.Error as error:
        raise DBAPIError(sentencia, None, error) from error
    finally:
        cursor.close()


def _migrar(motor, ruta: str, paso: str) -> None:
    """La de test_notificaciones_sql.py, recorriendo todos los resultados."""
    sql = (_MIGRACIONES / f"{ruta}.{paso}.sql").read_text(encoding="utf-8")
    with motor.connect() as conn:
        conn.exec_driver_sql(
            "DECLARE @db sysname = DB_NAME(); "
            "EXEC sys.sp_set_session_context N'migration_database', @db;"
        )
        try:
            _ejecutar(conn, sql)
            conn.commit()
        finally:
            # ODBC reutiliza la conexión: se devuelven las opciones de la sesión
            conn.rollback()
            conn.exec_driver_sql("SET NOCOUNT OFF; SET XACT_ABORT OFF;")


def _filas(motor, consulta: str, numero: int = 1) -> list[tuple]:
    with entidad.en_entidad(entidad.Entidad(numero)), motor.connect() as conn:
        return [tuple(f) for f in conn.exec_driver_sql(consulta)]


def _existentes(motor) -> set[str]:
    filas = _filas(motor, "SELECT name FROM sys.tables WHERE name LIKE '%Gobierno'")
    return {f[0] for f in filas}


@pytest.fixture(scope="module")
def motor():
    base = "LabGOB_" + uuid4().hex
    with entidad.en_entidad(entidad.Entidad(1)), _admin() as admin:
        admin.exec_driver_sql(f"CREATE DATABASE [{base}]")
        admin.exec_driver_sql(f"ALTER DATABASE [{base}] SET READ_COMMITTED_SNAPSHOT ON")
        try:
            motor = _motor(base)
            entidad.instalar_contexto(motor)
            with motor.begin() as conn:
                for esquema in (
                    "Clientes",
                    "Cuentas",
                    "ProductosFinancieros",
                    "Organizacion",
                    "Auditoria",
                    "Credito",
                ):
                    conn.exec_driver_sql(f"CREATE SCHEMA {esquema}")
                conn.exec_driver_sql(_ROL)
                conn.exec_driver_sql(_ESQUEMA)
                conn.exec_driver_sql(_DEL_EXPEDIENTE)
                conn.exec_driver_sql(_PERSONAL)
                conn.exec_driver_sql(_PERMISOS_AJENOS)
                conn.exec_driver_sql(
                    "CREATE VIEW Auditoria.vw_Bitacora AS "
                    "SELECT CodigoEvento, NombreAccion FROM Auditoria.Bitacora"
                )
                conn.exec_driver_sql(
                    "DECLARE @db sysname = DB_NAME(); "
                    "EXEC sys.sp_set_session_context N'migration_database', @db;"
                )
                conn.exec_driver_sql(rls._base()["00_base.up.sql"])
                archivos = rls.politicas(
                    {"esquema": e, "tabla": t, "grupo": "Propia", "tipo": "smallint"}
                    for e, tablas in _PROPIAS.items()
                    for t in tablas
                )
                for esquema in _PROPIAS:
                    conn.exec_driver_sql(archivos[f"10_politica_{esquema}.up.sql"])
                    conn.exec_driver_sql(archivos[f"activar_{esquema}.sql"])
            for numero in (1, 2):
                _sql(motor, _SIEMBRA.format(e=numero, n=_CLIENTES), numero)
            # Repetible, y la reversa deja la base como estaba
            for paso in ("up", "up", "down", "down", "up"):
                for ruta in (_ORGANOS, _EVENTOS):
                    _migrar(motor, ruta, paso)
                assert _existentes(motor) == (set(_TABLAS) if paso == "up" else set())
            for ruta in _POSTERIORES:
                _migrar(motor, ruta, "up")
            yield motor
        finally:
            admin.exec_driver_sql(
                f"ALTER DATABASE [{base}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; "
                f"DROP DATABASE [{base}]"
            )


@pytest.fixture(autouse=True)
def _limpio(motor, monkeypatch):
    for modulo in (gobierno, comites, expediente):
        monkeypatch.setattr(modulo, "hoy", lambda: HOY)
    monkeypatch.setattr(expediente, "_cerrada", lambda conn: False)
    # Segmento 5: ni títulos ni papeles de calificación; eso va en test_expediente_sql
    monkeypatch.setattr(comites, "_segmento", lambda conn, fecha: 5)
    monkeypatch.setattr(comites, "get_engine", lambda _base: motor)
    for numero in (1, 2):
        _sql(motor, _VACIAR_EXPEDIENTE, numero)
        _sql(motor, "DELETE Organizacion.DignidadGobierno", numero)
        _sql(
            motor,
            "UPDATE Organizacion.MiembroGobierno SET IdPrincipal = NULL, EsHistorico = 1, "
            "IdMiembroOrigen = NULL, IdMiembroCierre = NULL, CompletaPeriodo = 1, "
            "FechaRegistro = '20200101', FechaEleccion = NULL, VigenteDesde = '20200101', FechaFin = '20200101', "
            "FechaCese = '20200101'; DELETE Organizacion.MiembroGobierno; "
            "DELETE Organizacion.OrganoGobierno; DELETE Auditoria.EventoPendiente",
            numero,
        )
    yield
    app.dependency_overrides.clear()


class Cooperativa:
    """La API con la sesión de una cooperativa y un rol."""

    def __init__(
        self, motor, numero: int = 1, rol: str = "ADMIN", como: str | None = None
    ) -> None:
        self.motor, self.numero, self.rol, self.como = motor, numero, rol, como
        self.cliente = TestClient(app, raise_server_exceptions=False)

    def pedir(self, metodo: str, ruta: str = "", **otros):
        def sesion():
            entidad.fijar(entidad.Entidad(self.numero))
            return usuario_con_roles(self.rol)

        def conexion():
            with self.motor.connect() as conn:
                if self.como:
                    conn.exec_driver_sql(f"EXECUTE AS USER = '{self.como}'")
                    conn.commit()
                yield conn
                if self.como:
                    conn.rollback()
                    conn.exec_driver_sql("REVERT")
                    conn.commit()

        app.dependency_overrides[usuario_actual] = sesion
        app.dependency_overrides[cooperativa] = conexion
        return self.cliente.request(metodo, API + ruta, **otros)

    def post(self, ruta: str, estado: int, **cuerpo):
        r = self.pedir("POST", ruta, json=cuerpo)
        assert r.status_code == estado, r.text
        if estado >= 400:
            assert r.json()["traceId"] == r.headers["X-Request-Id"]
        return r.json()

    def ver(self, fecha: str | None = None):
        r = self.pedir("GET", params={"fecha": fecha} if fecha else None)
        assert r.status_code == 200, r.text
        return r.json()

    def organo(self, tipo: str = "ConsejoAdministracion", **otros) -> int:
        cuerpo = {
            "tipo": tipo,
            "nombre": tipo,
            "atribuciones": "Las del estatuto",
            "principalesEstatuto": 5,
            "aniosPeriodo": 4,
        } | otros
        return self.post("/organos", 201, **cuerpo)["idOrgano"]

    def miembro(
        self, organo: int, cliente: int, registro: str, estado: int = 201, **otros
    ):
        cuerpo = {
            "idOrgano": organo,
            "idCliente": cliente,
            "cargo": "Vocal",
            "calidad": "Principal",
            "fechaEleccion": registro,
            "fechaRegistro": registro,
        } | otros
        if (
            estado != 201
            or not cuerpo["fechaRegistro"]
            or cuerpo.get("esHistorico")
            or cuerpo["cargo"] == "Secretario"
        ):
            return self.post("/miembros", estado, **cuerpo)
        cuerpo.setdefault("declaracion", sin_impedimentos(cuerpo["cargo"]))
        # Todavía no tiene id al que adjuntar: su papel se da por presente en el alta
        # y se guarda enseguida
        dia = date.fromisoformat(cuerpo["fechaRegistro"])
        with pytest.MonkeyPatch.context() as parche:
            parche.setattr(
                expediente,
                "_papeles",
                lambda datos, s: [reglas.Papel("Capacitacion", dia, 100)],
            )
            alta = self.post("/miembros", estado, **cuerpo)
        _sql(
            self.motor,
            "DELETE Organizacion.ImpedimentoGobierno WHERE IdDeclaracion IN "
            "(SELECT IdDeclaracion FROM Organizacion.DeclaracionGobierno "
            "WHERE IdMiembro = {0}); DELETE Organizacion.DeclaracionGobierno "
            "WHERE IdMiembro = {0}".format(alta["miembro"]["idMiembro"]),
            self.numero,
        )
        self.completar(alta["miembro"]["idMiembro"], cuerpo["fechaRegistro"])
        return alta

    def completar(self, miembro: int, curso: str = "2026-01-01") -> None:
        """Expediente completo de un miembro ya guardado: curso y declaración."""
        papel = _PAPEL.format(miembro=int(miembro), fecha=curso)
        _sql(self.motor, papel, self.numero)

    def anterior(self, organo: int, cliente: int, inicio: int, **otros):
        return self.miembro(
            organo,
            cliente,
            f"{inicio}-03-10",
            esHistorico=True,
            fechaFin=f"{inicio + 4}-03-10",
            **otros,
        )


@pytest.fixture
def una(motor) -> Cooperativa:
    return Cooperativa(motor)


def _vigentes(datos) -> set[tuple[int, str]]:
    return {(m["idCliente"], m["estado"]) for m in datos["miembros"]}


def _codigos(datos) -> list[str]:
    return [a["codigo"] for a in datos["avisos"]]


# --- Aceptación ------------------------------------------------------------------------


def test_el_tercer_periodo_seguido_se_rechaza_aunque_sea_en_el_otro_consejo(una):
    adm, vig = una.organo(), una.organo("ConsejoVigilancia")
    una.anterior(adm, 1, 2018)
    una.anterior(vig, 1, 2022)
    for organo in (adm, vig):
        error = una.miembro(organo, 1, "2026-03-10", 409)
        assert error["code"] == "REELECCION_NO_PERMITIDA"
    # Ni como suplente; una sola reelección sí
    otro = una.miembro(adm, 2, "2026-03-10")["miembro"]["idMiembro"]
    error = una.miembro(adm, 1, "2026-03-10", 409, calidad="Suplente", idPrincipal=otro)
    assert error["code"] == "REELECCION_NO_PERMITIDA"
    una.anterior(adm, 3, 2022)
    una.miembro(adm, 3, "2026-03-10")


def test_la_consulta_a_una_fecha_devuelve_los_vigentes_de_esa_entidad(motor, una):
    adm = una.organo()
    una.anterior(adm, 1, 2018)
    una.miembro(adm, 2, "2022-04-01")
    una.miembro(adm, 3, "2026-05-01")
    otra = Cooperativa(motor, 2)
    otra.miembro(otra.organo(), 2, "2022-04-01")

    assert _vigentes(una.ver("2020-01-01")) == {(1, "Vigente")}
    assert _vigentes(una.ver("2022-03-31")) == set()
    assert _vigentes(una.ver("2026-04-01")) == {(2, "Vigente")}
    assert _vigentes(una.ver()) == {
        (2, "EnFuncionesHastaReemplazo"),
        (3, "Vigente"),
    }
    [ajeno] = otra.ver()["miembros"]
    assert ajeno["nombre"] == "Persona2 Entidad2"


# --- Aislamiento, permisos y auditoría -------------------------------------------------


def test_una_entidad_no_toca_los_organos_ni_miembros_de_otra(motor, una):
    adm = una.organo()
    m = una.miembro(adm, 1, "2026-03-10")["miembro"]
    otra = Cooperativa(motor, 2)
    assert otra.miembro(adm, 1, "2026-03-10", 404)["code"] == "ORGANO_NO_ENCONTRADO"
    cese = {"fechaCese": "2026-05-01", "causa": "Renuncia", "version": 1}
    ruta = f"/miembros/{m['idMiembro']}"
    assert otra.post(f"{ruta}/cese", 404, **cese)["code"] == "MIEMBRO_NO_ENCONTRADO"
    assert otra.ver()["organos"] == [] and otra.ver()["miembros"] == []
    # Y la base lo impide aunque el código fallara
    with pytest.raises(DBAPIError):
        _sql(
            motor,
            "INSERT Organizacion.OrganoGobierno (IdEntidad, Tipo, Nombre, Atribuciones, "
            "PrincipalesEstatuto, AniosPeriodo, RegistradoPor) "
            "VALUES (1, 'Gerencia', 'x', 'x', 1, 4, 1)",
            2,
        )


@pytest.mark.parametrize("rol", ["SUPERVISOR", "AUDITOR", "ASESOR", "CAJERO"])
def test_solo_admin_escribe_y_supervisor_y_auditor_consultan(motor, rol):
    api = Cooperativa(motor, rol=rol)
    lee = rol in ("SUPERVISOR", "AUDITOR")
    assert api.pedir("GET").status_code == (200 if lee else 403)
    api.post(
        "/organos",
        403,
        tipo="Gerencia",
        nombre="Gerencia",
        atribuciones="x",
        principalesEstatuto=1,
        aniosPeriodo=4,
    )
    assert _filas(motor, "SELECT 1 FROM Organizacion.OrganoGobierno") == []


def test_la_auditoria_va_en_la_transaccion_y_sin_datos_personales(motor, una):
    m = una.miembro(una.organo(), 1, "2026-03-10")["miembro"]
    r = una.pedir(
        "POST",
        f"/miembros/{m['idMiembro']}/cese",
        json={
            "fechaCese": "2026-05-01",
            "causa": "Fallecimiento",
            "detalle": "Dato reservado",
            "version": m["version"],
        },
    )
    assert r.status_code == 200, r.text
    eventos = {
        codigo: contenido
        for codigo, contenido in _filas(
            motor, "SELECT CodigoEvento, Contenido FROM Auditoria.EventoPendiente"
        )
    }
    assert set(eventos) == {
        "ORG_ORGANO_CREADO",
        "ORG_MIEMBRO_CREADO",
        "ORG_MIEMBRO_CESADO",
    }
    todo = "".join(eventos.values())
    for privado in ("Persona1", "0100000009", "Dato reservado", "Fallecimiento"):
        assert privado not in todo
    cese = json.loads(eventos["ORG_MIEMBRO_CESADO"])
    assert cese["correlacion"] == r.headers["X-Request-Id"]
    assert cese["cambios"]["despues"]["fechaCese"] == "2026-05-01"
    assert cese["idObjetivo"] == str(m["idMiembro"])


def test_ninguna_respuesta_trae_la_cedula(una):
    # Los clientes del laboratorio la tienen sembrada
    adm = una.organo()
    alta = una.miembro(adm, 1, "2024-03-10", fechaRegistro=None)
    id_ = alta["miembro"]["idMiembro"]
    una.completar(id_, "2024-01-01")
    registro = {"fechaRegistro": "2024-03-10", "version": 1}
    respuestas = [
        alta,
        una.post(f"/miembros/{id_}/registro", 200, **registro),
        _designar(una, {"idMiembro": id_, "version": 2}),
        una.ver(),
        una.post(
            f"/miembros/{id_}/cese",
            200,
            fechaCese="2026-06-01",
            causa="Otra",
            detalle="Dato reservado",
            version=3,
        ),
    ]
    texto = json.dumps(respuestas)
    assert "0100000009" not in texto and "Dato reservado" not in texto
    assert set(alta["miembro"]) == {
        "idMiembro", "idDignidad", "idOrgano", "idCliente", "nombre", "cargo",
        "calidad", "idPrincipal", "fechaEleccion", "fechaRegistro", "vigenteDesde", "asumio",
        "fechaFin", "fechaCese", "causaCese", "estado", "dignidad", "completaPeriodo",
        "version", "expedienteCompleto",
    }  # fmt: skip


def test_con_el_rol_de_la_aplicacion_funcionan_las_rutas_y_no_se_borra(motor):
    api = Cooperativa(motor, como=APLICACION)
    adm = api.organo()
    m = api.miembro(adm, 1, "2024-03-10", fechaRegistro=None)["miembro"]
    ruta = f"/miembros/{m['idMiembro']}"
    api.completar(m["idMiembro"], "2024-01-01")
    api.post(f"{ruta}/registro", 200, fechaRegistro="2024-03-10", version=1)
    api.miembro(adm, 2, "2024-03-10", calidad="Suplente", idPrincipal=m["idMiembro"])
    _designar(api, m | {"version": 2})
    cese = {"fechaCese": "2026-05-01", "causa": "Renuncia", "version": 3}
    assert api.post(f"{ruta}/cese", 200, **cese)["asume"]["idCliente"] == 2
    s = api.miembro(
        adm,
        40,
        "2026-04-01",
        cargo="Secretario",
        calidad=None,
        fechaRegistro=None,
        referenciaResolucion="RES-9",
    )["miembro"]
    api.post(f"/dignidades/{s['idDignidad']}/cese", 200, hasta="2026-06-01", version=1)
    _anular(api, api.miembro(adm, 3, "2026-03-10")["miembro"])
    assert _vigentes(api.ver()) == {(2, "Vigente")}
    with entidad.en_entidad(entidad.Entidad(1)), motor.connect() as conn:
        conn.exec_driver_sql(f"EXECUTE AS USER = '{APLICACION}'")
        conn.commit()
        try:
            for tabla in _TABLAS:
                with pytest.raises(DBAPIError, match=r"DELETE permission.*\(229\)"):
                    conn.exec_driver_sql(f"DELETE Organizacion.{tabla}")
                conn.rollback()
        finally:
            conn.exec_driver_sql("REVERT")
            conn.commit()
    assert len(_filas(motor, "SELECT 1 FROM Organizacion.DignidadGobierno")) == 2


def test_si_la_auditoria_falla_no_queda_el_cambio(motor, una):
    adm = una.organo()
    _sql(motor, "EXEC sp_rename 'Auditoria.EventoPendiente', 'EventoFuera'")
    try:
        r = una.pedir(
            "POST",
            "/miembros",
            json={
                "idOrgano": adm,
                "idCliente": 1,
                "cargo": "Vocal",
                "calidad": "Principal",
                "fechaEleccion": "2026-03-10",
            },
        )
        assert r.status_code >= 500
        assert r.json()["traceId"] == r.headers["X-Request-Id"]
    finally:
        _sql(motor, "EXEC sp_rename 'Auditoria.EventoFuera', 'EventoPendiente'")
    assert una.ver()["miembros"] == []


# --- Órganos ---------------------------------------------------------------------------


def test_un_solo_organo_activo_por_tipo(motor, una):
    una.organo()
    cuerpo = {"nombre": "Otro", "atribuciones": "x", "principalesEstatuto": 5}
    cuerpo |= {"tipo": "ConsejoAdministracion", "aniosPeriodo": 4}
    assert una.post("/organos", 409, **cuerpo)["code"] == "ORGANO_DUPLICADO"
    # Más de cuatro años ni siquiera es un valor admitido
    una.post("/organos", 400, **cuerpo | {"tipo": "Gerencia", "aniosPeriodo": 5})
    una.post("/organos", 422, **cuerpo | {"tipo": "AsambleaGeneral"})
    # La otra cooperativa tiene el suyo
    Cooperativa(motor, 2).organo()


def test_el_catalogo_guarda_los_cuatro_organos_con_sus_atribuciones(una):
    una.organo("AsambleaGeneral", modalidadAsamblea="Representantes")
    for tipo in ("ConsejoAdministracion", "ConsejoVigilancia", "Gerencia"):
        una.organo(tipo)
    organos = una.ver()["organos"]
    assert [o["tipo"] for o in organos] == [
        "AsambleaGeneral",
        "ConsejoAdministracion",
        "ConsejoVigilancia",
        "Gerencia",
    ]
    assert all(o["atribuciones"] and o["estado"] == "A" for o in organos)
    gerencia = organos[3]["idOrgano"]
    g = una.miembro(gerencia, 5, "2026-03-10", cargo="Gerente", calidad=None)
    assert (g["miembro"]["cargo"], g["miembro"]["estado"]) == ("Gerente", "Vigente")
    assert una.miembro(gerencia, 6, "2026-03-10", 422)["code"] == "DATOS_INCOHERENTES"


# --- Registro y períodos ---------------------------------------------------------------


def test_sin_registro_queda_pendiente_y_la_vigencia_corre_desde_el_registro(una):
    adm = una.organo()
    alta = una.miembro(adm, 1, "2026-03-10", fechaRegistro=None)["miembro"]
    assert (alta["estado"], alta["fechaFin"]) == ("PendienteRegistro", None)
    ruta = f"/miembros/{alta['idMiembro']}/registro"
    una.post(ruta, 422, fechaRegistro="2026-03-09", version=1)
    una.post(ruta, 422, fechaRegistro="2026-12-31", version=1)
    una.completar(alta["idMiembro"])
    anotado = una.post(ruta, 200, fechaRegistro="2026-04-20", version=1)["miembro"]
    assert (anotado["estado"], anotado["fechaFin"]) == ("Vigente", "2030-04-20")
    assert alta["vigenteDesde"] is None
    assert anotado["vigenteDesde"] == anotado["fechaRegistro"] == "2026-04-20"
    vieja = una.post(ruta, 409, fechaRegistro="2026-04-20", version=1)
    assert vieja["code"] == "REGISTRO_CAMBIADO"
    assert _vigentes(una.ver("2026-04-19")) == {(1, "PendienteRegistro")}


def test_al_anotar_el_registro_se_vuelve_a_comprobar_la_reeleccion(una):
    adm = una.organo()
    alta = una.miembro(adm, 1, "2026-03-10", fechaRegistro=None)["miembro"]
    # Los períodos anteriores se cargan después del alta
    una.anterior(adm, 1, 2018)
    una.anterior(adm, 1, 2022)
    ruta = f"/miembros/{alta['idMiembro']}/registro"
    error = una.post(ruta, 409, fechaRegistro="2026-04-20", version=1)
    assert error["code"] == "REELECCION_NO_PERMITIDA"


def test_un_historico_cargado_despues_avisa_la_reeleccion_de_mas(una):
    adm = una.organo()
    una.miembro(adm, 1, "2026-03-10")
    una.anterior(adm, 1, 2018)
    assert "REELECCION_EXCEDIDA" not in _codigos(una.ver())
    una.anterior(adm, 1, 2022)
    assert "REELECCION_EXCEDIDA" in _codigos(una.ver())


def test_reelegirse_cierra_el_periodo_propio_vencido(una):
    adm = una.organo()
    una.miembro(adm, 1, "2022-04-01")
    error = una.miembro(adm, 1, "2026-03-31", 409)
    assert error["code"] == "MIEMBRO_YA_VIGENTE"
    una.miembro(adm, 1, "2026-04-20")
    assert _vigentes(una.ver("2026-04-19")) == {(1, "EnFuncionesHastaReemplazo")}
    assert _vigentes(una.ver("2026-04-20")) == {(1, "Vigente")}


def test_un_alta_cesada_el_mismo_dia_no_cuenta_para_la_reeleccion(una):
    adm = una.organo()
    una.anterior(adm, 1, 2022)
    error = una.miembro(adm, 1, "2026-04-01")["miembro"]["idMiembro"]
    cese = {"fechaCese": "2026-04-01", "causa": "Otra", "version": 1}
    una.post(f"/miembros/{error}/cese", 200, **cese)
    assert una.miembro(adm, 1, "2026-04-20")["avisos"] == []


def test_el_descanso_con_consejos_de_distinta_duracion(una):
    adm, vig = una.organo(), una.organo("ConsejoVigilancia", aniosPeriodo=1)
    una.anterior(adm, 1, 2018, fechaCese="2018-06-01")
    una.miembro(vig, 1, "2018-07-01", esHistorico=True, fechaFin="2019-07-01")
    error = una.miembro(adm, 1, "2026-03-09", 409)
    assert error["code"] == "REELECCION_NO_PERMITIDA"
    una.miembro(adm, 1, "2026-03-10")


def test_quien_esta_en_funciones_sigue_hasta_registrar_su_reemplazo(una):
    adm = una.organo()
    viejo = una.miembro(adm, 1, "2022-04-01")["miembro"]
    nuevo = una.miembro(
        adm,
        2,
        "2026-04-10",
        fechaRegistro=None,
        idMiembroOrigen=viejo["idMiembro"],
    )["miembro"]
    assert _vigentes(una.ver()) == {
        (1, "EnFuncionesHastaReemplazo"),
        (2, "PendienteRegistro"),
    }
    una.completar(nuevo["idMiembro"])
    una.post(
        f"/miembros/{nuevo['idMiembro']}/registro",
        200,
        fechaRegistro="2026-05-01",
        version=1,
    )
    assert _vigentes(una.ver()) == {(2, "Vigente")}


def test_dos_altas_simultaneas_de_la_misma_persona_dejan_una(motor):
    api = Cooperativa(motor)
    adm, vig = api.organo(), api.organo("ConsejoVigilancia")
    api.ver()  # deja instalada la sesión antes de los hilos
    salida = Barrier(2)

    def alta(organo: int):
        cuerpo = {
            "idOrgano": organo,
            "idCliente": 1,
            "cargo": "Vocal",
            "calidad": "Principal",
            "fechaEleccion": "2026-03-10",
        }
        salida.wait(10)
        return api.cliente.post(f"{API}/miembros", json=cuerpo)

    with ThreadPoolExecutor(2) as hilos:
        respuestas = list(hilos.map(alta, (adm, vig)))
    assert sorted(r.status_code for r in respuestas) == [201, 409]
    [rechazo] = [r.json() for r in respuestas if r.status_code == 409]
    assert rechazo["code"] in ("MIEMBRO_YA_VIGENTE", "REGISTRO_CAMBIADO")
    assert len(api.ver()["miembros"]) == 1


def test_con_asamblea_de_representantes_reelegirse_exige_esa_eleccion(una):
    asamblea = una.organo("AsambleaGeneral", modalidadAsamblea="Representantes")
    adm = una.organo()
    una.anterior(adm, 1, 2022)
    error = una.miembro(adm, 1, "2026-04-20", 409)
    assert error["code"] == "REQUIERE_REPRESENTANTE"
    una.miembro(asamblea, 1, "2026-04-01", cargo="Representante")
    una.miembro(adm, 1, "2026-04-20")
    # Quien entra por primera vez no lo necesita
    una.miembro(adm, 2, "2026-04-20")


@pytest.mark.parametrize(
    "cambios",
    [
        {"fechaFin": "2030-03-10"},
        {"fechaRegistro": "2026-03-09"},
        {"fechaRegistro": "2027-01-01"},
        {"fechaEleccion": None},
        {"calidad": None},
        {"calidad": "Suplente"},
        {"completaPeriodo": True},
        {"cargo": "Representante"},
        {"esHistorico": True},
        {"esHistorico": True, "fechaFin": "2031-03-10"},
    ],
)
def test_fechas_y_datos_incoherentes(una, cambios):
    una.miembro(una.organo(), 1, "2026-03-10", 422, **cambios)
    assert una.ver()["miembros"] == []


# --- Ceses, suplentes y vacantes -------------------------------------------------------


def test_por_inasistencia_asume_el_suplente_lo_que_falta(una):
    adm = una.organo()
    titular = una.miembro(adm, 1, "2024-03-10")["miembro"]
    una.miembro(
        adm, 2, "2024-03-10", calidad="Suplente", idPrincipal=titular["idMiembro"]
    )
    cuerpo = {"fechaCese": "2026-05-01", "causa": "InasistenciaInjustificada"}
    r = una.post(f"/miembros/{titular['idMiembro']}/cese", 200, version=1, **cuerpo)
    assert r["avisos"] == [] and r["cesado"]["fechaCese"] == "2026-05-01"
    asume = r["asume"]
    assert (asume["idCliente"], asume["calidad"]) == (2, "Principal")
    assert (asume["fechaFin"], asume["completaPeriodo"]) == ("2028-03-10", True)
    assert (asume["estado"], asume["vigenteDesde"]) == ("Vigente", "2026-05-01")
    assert asume["fechaRegistro"] is None
    # Una sola fila por persona, el día del cese y el anterior
    assert _vigentes(una.ver("2026-04-30")) == {(1, "Vigente"), (2, "Vigente")}
    assert _vigentes(una.ver("2026-05-01")) == {(2, "Vigente")}
    codigos = _codigos(una.ver())
    assert "PRINCIPAL_SIN_SUPLENTE" in codigos and "VACANTE" not in codigos
    # El segundo intento sobre la misma versión no repite el cese
    otra = una.post(f"/miembros/{titular['idMiembro']}/cese", 409, version=1, **cuerpo)
    assert otra["code"] == "REGISTRO_CAMBIADO"


def _asume(api, organo: int) -> dict:
    """El cliente 2 asume el 01/05/2026 por el 1, que tenía hasta el 10/03/2028."""
    titular = api.miembro(organo, 1, "2024-03-10")["miembro"]["idMiembro"]
    api.miembro(organo, 2, "2024-03-10", calidad="Suplente", idPrincipal=titular)
    cese = {"fechaCese": "2026-05-01", "causa": "Renuncia", "version": 1}
    return api.post(f"/miembros/{titular}/cese", 200, **cese)["asume"]


def test_quien_asume_anota_despues_su_registro_sin_cambiar_su_vigencia(motor, una):
    asume = _asume(una, una.organo())
    ruta = f"/miembros/{asume['idMiembro']}/registro"
    una.post(ruta, 422, fechaRegistro="2026-04-30", version=1)
    una.completar(asume["idMiembro"])
    r = una.post(ruta, 200, fechaRegistro="2026-05-20", version=1)
    esperado = asume | {"fechaRegistro": "2026-05-20", "version": 2}
    assert (r["miembro"], r["avisos"]) == (esperado, [])
    una.post(ruta, 409, fechaRegistro="2026-05-21", version=2)
    # Ejercía desde el cese, también antes de registrarse
    assert _vigentes(una.ver("2026-05-10")) == {(2, "Vigente")}
    [(contenido,)] = _filas(
        motor,
        "SELECT Contenido FROM Auditoria.EventoPendiente "
        "WHERE CodigoEvento = 'ORG_MIEMBRO_HABILITADO'",
    )
    despues = json.loads(contenido)["cambios"]["despues"]
    assert despues["vigenteDesde"] == "2026-05-01"
    assert despues["fechaRegistro"] == "2026-05-20"


def test_quien_asumio_sin_registro_puede_cesar_y_ser_reemplazado(una):
    adm = una.organo()
    asume = _asume(una, adm)
    cese = {"fechaCese": "2026-07-01", "causa": "Renuncia", "version": 1}
    r = una.post(f"/miembros/{asume['idMiembro']}/cese", 200, **cese)
    assert _codigos(r) == ["VACANTE"] and _codigos(una.ver()).count("VACANTE") == 1
    r = una.miembro(
        adm,
        3,
        "2026-07-10",
        idMiembroOrigen=asume["idMiembro"],
        completaPeriodo=True,
    )
    assert r["miembro"]["fechaFin"] == "2028-03-10"
    assert "VACANTE" not in _codigos(una.ver())


@pytest.mark.parametrize(
    "cambio",
    [
        # Pendiente con vigencia, y vigencia sin registro de quien no asumió por nadie
        "VigenteDesde = NULL",
        "FechaRegistro = NULL",
        "VigenteDesde = '20260311'",
    ],
)
def test_la_base_no_admite_una_vigencia_incoherente(motor, una, cambio):
    una.miembro(una.organo(), 1, "2026-03-10")
    with pytest.raises(DBAPIError, match="CK_MiembroGobierno_Periodo"):
        _sql(motor, f"UPDATE Organizacion.MiembroGobierno SET {cambio}")


def test_haber_completado_un_periodo_avisa_y_no_bloquea(una):
    adm = una.organo()
    una.anterior(adm, 1, 2018)
    una.anterior(adm, 1, 2022, completaPeriodo=True)
    r = una.miembro(adm, 1, "2026-04-20")
    assert _codigos(r) == ["PERIODO_PREVIO_NO_CUENTA"]
    assert r["avisos"][0]["idMiembro"] == r["miembro"]["idMiembro"]


def test_sin_suplente_queda_vacante_y_el_reemplazo_dura_30_dias(una):
    adm = una.organo()
    titular = una.miembro(adm, 1, "2024-03-10")["miembro"]["idMiembro"]
    r = una.post(
        f"/miembros/{titular}/cese",
        200,
        fechaCese="2026-05-01",
        causa="Renuncia",
        version=1,
    )
    assert r["asume"] is None
    assert r["avisos"] == [
        {
            "codigo": "VACANTE",
            "idOrgano": adm,
            "idMiembro": titular,
            "parametros": {"fechaCese": "2026-05-01"},
        }
    ]
    assert "VACANTE" in _codigos(una.ver())
    temporal = una.miembro(adm, 2, "2026-05-10", idMiembroOrigen=titular)
    assert temporal["miembro"]["fechaFin"] == "2026-06-09"
    assert _codigos(temporal) == ["REEMPLAZO_TEMPORAL"]
    assert "VACANTE" not in _codigos(una.ver("2026-06-09"))
    assert "VACANTE" in _codigos(una.ver("2026-06-10"))
    # Nadie más ocupa la misma vacante
    una.miembro(adm, 3, "2026-05-10", 409, idMiembroOrigen=titular)


def _con_temporal(api, organo: int) -> tuple[int, int]:
    """El 1 renuncia con período hasta el 10/03/2028; el 2 lo cubre hasta el 09/06/2026."""
    titular = api.miembro(organo, 1, "2024-03-10")["miembro"]["idMiembro"]
    cese = {"fechaCese": "2026-05-01", "causa": "Renuncia", "version": 1}
    api.post(f"/miembros/{titular}/cese", 200, **cese)
    temporal = api.miembro(organo, 2, "2026-05-10", idMiembroOrigen=titular)["miembro"]
    assert temporal["fechaFin"] == "2026-06-09"
    return titular, temporal["idMiembro"]


@pytest.mark.parametrize("elegido", [0, 1])
@pytest.mark.parametrize("cesa", [None, "Renuncia", "FinPeriodo"])
def test_completar_tras_un_temporal_hereda_el_fin_del_titular(una, elegido, cesa):
    adm = una.organo()
    plaza = _con_temporal(una, adm)
    if cesa:
        cese = {"fechaCese": "2026-06-09", "causa": cesa, "version": 1}
        r = una.post(f"/miembros/{plaza[1]}/cese", 200, **cese)
        assert _codigos(r) == ["VACANTE"]
    else:
        assert "VACANTE" not in _codigos(una.ver("2026-06-09"))
        assert (2, "EnFuncionesHastaReemplazo") in _vigentes(una.ver())
    assert _codigos(una.ver()).count("VACANTE") == 1
    datos = {"idMiembroOrigen": plaza[elegido], "completaPeriodo": True}
    r = una.miembro(adm, 3, "2026-07-01", **datos)
    assert (r["miembro"]["fechaFin"], r["avisos"]) == ("2028-03-10", [])
    assert _vigentes(una.ver()) == {(3, "Vigente")}
    assert "VACANTE" not in _codigos(una.ver())
    # La plaza ya está ocupada, se elija a quien se elija
    for origen in plaza:
        error = una.miembro(adm, 4, "2026-08-01", 409, idMiembroOrigen=origen)
        assert error["code"] == "MIEMBRO_YA_VIGENTE"


@pytest.mark.parametrize("elegido", [0, 1])
def test_un_temporal_vencido_se_reemplaza_por_otros_30_dias(una, elegido):
    adm = una.organo()
    plaza = _con_temporal(una, adm)
    r = una.miembro(adm, 3, "2026-07-01", idMiembroOrigen=plaza[elegido])
    assert r["miembro"]["fechaFin"] == "2026-07-31"
    assert _codigos(r) == ["REEMPLAZO_TEMPORAL"]


@pytest.mark.parametrize("elegido", [0, 1])
def test_un_temporal_dentro_de_sus_30_dias_ocupa_la_plaza(una, elegido):
    adm = una.organo()
    plaza = _con_temporal(una, adm)
    datos = {"idMiembroOrigen": plaza[elegido], "completaPeriodo": True}
    error = una.miembro(adm, 3, "2026-05-20", 409, **datos)
    assert error["code"] == "MIEMBRO_YA_VIGENTE"
    # Elegido y pendiente: se comprueba y se cierra al temporal al anotar el registro
    id_ = una.miembro(adm, 3, "2026-05-20", fechaRegistro=None, **datos)["miembro"][
        "idMiembro"
    ]
    ruta = f"/miembros/{id_}/registro"
    una.post(ruta, 409, fechaRegistro="2026-06-08", version=1)
    una.completar(id_)
    r = una.post(ruta, 200, fechaRegistro="2026-06-20", version=1)["miembro"]
    assert r["fechaFin"] == "2028-03-10"
    assert _vigentes(una.ver()) == {(3, "Vigente")}


def test_el_suplente_registrado_tras_el_cese_asume_desde_su_registro(una):
    adm = una.organo()
    titular = una.miembro(adm, 1, "2024-03-10")["miembro"]["idMiembro"]
    una.miembro(adm, 2, "2026-03-10", calidad="Suplente", idPrincipal=titular)
    cese = {"fechaCese": "2026-03-01", "causa": "Renuncia", "version": 1}
    r = una.post(f"/miembros/{titular}/cese", 200, **cese)
    assert (r["asume"]["idCliente"], r["avisos"]) == (2, [])
    assert r["asume"]["vigenteDesde"] == "2026-03-10"
    assert r["asume"]["fechaFin"] == "2028-03-10"
    assert "VACANTE" in _codigos(una.ver("2026-03-09"))
    assert _vigentes(una.ver("2026-03-10")) == {(2, "Vigente")}
    assert "VACANTE" not in _codigos(una.ver("2026-03-10"))


def test_un_suplente_pendiente_no_asume_ni_queda_sin_principal(una):
    adm = una.organo()
    titular = una.miembro(adm, 1, "2024-03-10")["miembro"]["idMiembro"]
    suplente = una.miembro(
        adm,
        2,
        "2024-03-10",
        fechaRegistro=None,
        calidad="Suplente",
        idPrincipal=titular,
    )["miembro"]["idMiembro"]
    cese = {"fechaCese": "2026-05-01", "causa": "Renuncia", "version": 1}
    r = una.post(f"/miembros/{titular}/cese", 200, **cese)
    assert r["asume"] is None and _codigos(r) == ["VACANTE"]
    error = una.post(
        f"/miembros/{suplente}/registro", 422, fechaRegistro="2026-05-10", version=1
    )
    assert error["code"] == "DATOS_INCOHERENTES"
    assert "principal que completa el período" in error["detail"]
    # Lo que indica el mensaje funciona
    cese = {"fechaCese": "2026-05-10", "causa": "Otra", "version": 1}
    una.post(f"/miembros/{suplente}/cese", 200, **cese)
    datos = {"idMiembroOrigen": titular, "completaPeriodo": True}
    r = una.miembro(adm, 2, "2026-05-10", **datos)
    assert r["miembro"]["fechaFin"] == "2028-03-10"


def test_los_demas_suplentes_pasan_a_quien_asume(una):
    adm = una.organo()
    titular = una.miembro(adm, 1, "2024-03-10")["miembro"]["idMiembro"]
    for cliente in (2, 3):
        una.miembro(adm, cliente, "2024-03-10", calidad="Suplente", idPrincipal=titular)
    cese = {"fechaCese": "2026-05-01", "causa": "Renuncia", "version": 1}
    asume = una.post(f"/miembros/{titular}/cese", 200, **cese)["asume"]
    datos = una.ver()
    [otro] = [m for m in datos["miembros"] if m["idCliente"] == 3]
    assert otro["idPrincipal"] == asume["idMiembro"]
    assert "PRINCIPAL_SIN_SUPLENTE" not in _codigos(datos)


def test_el_elegido_para_completar_hereda_el_fin_del_titular(una):
    adm = una.organo()
    titular = una.miembro(adm, 1, "2024-03-10")["miembro"]["idMiembro"]
    cese = {"fechaCese": "2026-05-01", "causa": "Renuncia", "version": 1}
    una.post(f"/miembros/{titular}/cese", 200, **cese)
    r = una.miembro(adm, 2, "2026-05-10", idMiembroOrigen=titular, completaPeriodo=True)
    assert r["miembro"]["fechaFin"] == "2028-03-10" and r["avisos"] == []


def test_el_cese_por_fin_de_periodo_no_se_adelanta(una):
    m = una.miembro(una.organo(), 1, "2024-03-10")["miembro"]["idMiembro"]
    cuerpo = {"fechaCese": "2026-05-01", "causa": "FinPeriodo", "version": 1}
    error = una.post(f"/miembros/{m}/cese", 422, **cuerpo)
    assert error["code"] == "FECHAS_INCOHERENTES"


# --- Dignidades ------------------------------------------------------------------------


def _designar(api, m, estado=200, **otros):
    cuerpo = {
        "dignidad": "Presidente",
        "desde": "2026-04-01",
        "referenciaResolucion": "RES-001",
        "fechaCapacitacion": "2024-03-20",
        "version": m["version"],
    } | otros
    return api.post(f"/miembros/{m['idMiembro']}/dignidades", estado, **cuerpo)


def _activacion(motor, cliente: int, valor: str) -> None:
    _sql(
        motor,
        f"UPDATE Cuentas.Cuenta SET FechaActivacion = {valor} WHERE IdCliente = {cliente}",
    )


def test_presidente_exige_vocal_principal_antiguedad_y_capacitacion(motor, una):
    adm = una.organo()
    m = una.miembro(adm, 1, "2026-03-10")["miembro"]
    try:
        for valor in ("NULL", "'2024-04-03'"):
            _activacion(motor, 1, valor)
            assert _designar(una, m, 409)["code"] == "REQUISITO_DIGNIDAD"
        # Dos años exactos el día de su elección
        _activacion(motor, 1, "'2024-04-01T12:00:00'")
        for capacitacion in (None, "2026-04-01"):
            error = _designar(una, m, 409, fechaCapacitacion=capacitacion)
            assert error["code"] == "REQUISITO_DIGNIDAD"
        _designar(una, m, 400, referenciaResolucion=" ")
        r = _designar(una, m)["miembro"]
        assert (r["dignidad"], r["version"]) == ("Presidente", 2)
    finally:
        _activacion(motor, 1, "'2010-01-01'")
    s = una.miembro(
        adm, 2, "2026-03-10", calidad="Suplente", idPrincipal=m["idMiembro"]
    )["miembro"]
    assert _designar(una, s, 409)["code"] == "REQUISITO_DIGNIDAD"


def test_designar_a_otra_persona_cierra_la_designacion_anterior(una):
    adm = una.organo()
    a, b = (una.miembro(adm, c, "2026-03-10")["miembro"] for c in (1, 2))
    _designar(una, a)
    _designar(una, b, desde="2026-06-01")
    dignidades = {
        f: {m["idCliente"]: m["dignidad"] for m in una.ver(f)["miembros"]}
        for f in ("2026-05-31", "2026-06-01")
    }
    assert dignidades["2026-05-31"] == {1: "Presidente", 2: None}
    assert dignidades["2026-06-01"] == {1: None, 2: "Presidente"}


def test_la_presidencia_admite_una_sola_reeleccion(una):
    adm = una.organo(aniosPeriodo=1)
    # Tres designaciones seguidas dentro de sus dos períodos de vocal
    previo = una.miembro(adm, 1, "2024-04-01", esHistorico=True, fechaFin="2025-04-01")[
        "miembro"
    ]
    _designar(una, previo, desde="2024-04-01")
    m = una.miembro(adm, 1, "2025-04-01")["miembro"]
    m = _designar(una, m, desde="2025-04-01")["miembro"]
    otro = una.miembro(adm, 2, "2025-04-01")["miembro"]
    _designar(una, otro, desde="2025-08-01")
    m["version"] = next(
        x["version"] for x in una.ver()["miembros"] if x["idCliente"] == 1
    )
    error = _designar(una, m, 409, desde="2025-10-01")
    assert error["code"] == "REELECCION_NO_PERMITIDA"


def _tres_designaciones(api, cambios: list[tuple[int, str]]) -> dict:
    """El 1 preside desde el 01/04/2024; `cambios` dice quién sigue y desde cuándo."""
    adm = api.organo()
    for c in (1, 2):
        api.miembro(adm, c, "2024-03-10")
    _designar(api, _fila(api, 1), desde="2024-04-01")
    for cliente, desde in cambios[:-1]:
        _designar(api, _fila(api, cliente), desde=desde)
    cliente, desde = cambios[-1]
    cuerpo = {"dignidad": "Presidente", "referenciaResolucion": "RES-9"}
    cuerpo |= {"fechaCapacitacion": "2024-03-20", "desde": desde}
    m = _fila(api, cliente)
    ruta = f"/miembros/{m['idMiembro']}/dignidades"
    r = api.pedir("POST", ruta, json=cuerpo | {"version": m["version"]})
    return {"estado": r.status_code} | r.json()


def test_volver_al_puesto_el_mismo_dia_continua_la_designacion(una):
    # El 2 fue designado por error dos veces y se corrigió el mismo día
    cambios = [(2, "2025-01-10"), (1, "2025-01-10")]
    cambios += [(2, "2025-06-10"), (1, "2025-06-10")]
    assert _tres_designaciones(una, cambios)["estado"] == 200
    assert "REELECCION_EXCEDIDA" not in _codigos(una.ver())


def test_volver_al_puesto_con_dias_de_por_medio_cuenta(una):
    cambios = [(2, "2025-01-10"), (1, "2025-01-20")]
    cambios += [(2, "2025-06-10"), (1, "2025-06-20")]
    r = _tres_designaciones(una, cambios)
    assert (r["estado"], r["code"]) == (409, "REELECCION_NO_PERMITIDA")


@pytest.mark.parametrize("cruza", [True, False])
def test_una_persona_no_tiene_dos_puestos_a_la_vez(motor, una, cruza):
    adm = una.organo()
    m = una.anterior(adm, 1, 2018, **PUESTO)["miembro"]
    datos = {"dignidad": "Vicepresidente", "desde": "2019-01-01", "version": 1}
    antes = _estado_tablas(motor)
    if cruza:
        assert _designar(una, m, 422, **datos)["code"] == "FECHAS_INCOHERENTES"
        assert _estado_tablas(motor) == antes
        # Tampoco como secretario que no era vocal
        secretario = {"cargo": "Secretario", "calidad": None, "fechaEleccion": None}
        secretario |= {"referenciaResolucion": "RES-7", "esHistorico": True}
        secretario |= {"fechaRegistro": "2021-01-01", "fechaFin": "2023-01-01"}
        r = una.miembro(adm, 1, "2021-01-01", 422, **secretario)
        assert r["code"] == "FECHAS_INCOHERENTES"
    else:
        # Uno a continuación del otro sí
        secretario = {"cargo": "Secretario", "calidad": None, "fechaEleccion": None}
        secretario |= {"referenciaResolucion": "RES-7", "esHistorico": True}
        secretario |= {"fechaRegistro": "2022-03-10", "fechaFin": "2023-01-01"}
        una.miembro(adm, 1, "2022-03-10", **secretario)


PUESTO = {"dignidad": "Presidente", "referenciaResolucion": "RES-ANTERIOR"}


def test_los_puestos_de_periodos_anteriores_cuentan_para_la_reeleccion(motor, una):
    adm = una.organo()
    r = una.anterior(adm, 1, 2018, **PUESTO)["miembro"]
    assert (r["dignidad"], r["fechaCese"]) == ("Presidente", "2022-03-10")
    [presidente] = una.ver("2020-01-01")["miembros"]
    assert (presidente["idCliente"], presidente["dignidad"]) == (1, "Presidente")
    assert _filas(
        motor, "SELECT Desde, Hasta, IdMiembro FROM Organizacion.DignidadGobierno"
    ) == [(date(2018, 3, 10), date(2022, 3, 10), r["idMiembro"])]
    # Volvió como completador: puede ser vocal, pero ya presidió dos veces seguidas
    una.anterior(adm, 1, 2022, completaPeriodo=True, **PUESTO)
    m = una.miembro(adm, 1, "2026-03-10")["miembro"]
    assert _designar(una, m, 409)["code"] == "REELECCION_NO_PERMITIDA"
    _designar(una, m, dignidad="Vicepresidente")


def test_un_puesto_anterior_cargado_despues_revela_el_exceso(una):
    adm = una.organo()
    m = una.miembro(adm, 1, "2026-03-10")["miembro"]
    _designar(una, m)
    una.anterior(adm, 1, 2022, **PUESTO)
    assert "REELECCION_EXCEDIDA" not in _codigos(una.ver())
    una.anterior(adm, 1, 2018, completaPeriodo=True, **PUESTO)
    avisos = [a for a in una.ver()["avisos"] if a["codigo"] == "REELECCION_EXCEDIDA"]
    assert avisos == [
        {
            "codigo": "REELECCION_EXCEDIDA",
            "idOrgano": adm,
            "idMiembro": m["idMiembro"],
            "parametros": {"periodos": 3, "dignidad": "Presidente"},
        }
    ]


def test_un_puesto_anterior_no_se_cruza_con_otro_y_no_deja_medio_registro(una):
    adm = una.organo()
    una.anterior(adm, 1, 2018, **PUESTO)
    r = una.miembro(
        adm, 2, "2020-03-10", 422, esHistorico=True, fechaFin="2024-03-10", **PUESTO
    )
    assert r["code"] == "FECHAS_INCOHERENTES"
    assert _vigentes(una.ver("2020-06-01")) == {(1, "Vigente")}
    una.anterior(adm, 2, 2022, **PUESTO)


@pytest.mark.parametrize(
    ("cambios", "estado"),
    [
        ({"dignidad": "Presidente"}, 422),
        ({"referenciaResolucion": "RES-1"}, 422),
        (PUESTO | {"calidad": "Suplente"}, 422),
        (PUESTO | {"esHistorico": False, "fechaFin": None}, 422),
        (PUESTO | {"dignidad": "Vicepresidente"}, 409),
    ],
)
def test_puesto_anterior_incoherente(una, cambios, estado):
    vig = una.organo("ConsejoVigilancia")
    datos = {"esHistorico": True, "fechaFin": "2024-03-10"} | cambios
    una.miembro(vig, 1, "2020-03-10", estado, **datos)
    assert una.ver("2021-01-01")["miembros"] == []


def test_vigilancia_nombra_de_su_seno_y_no_tiene_vicepresidente(una):
    vig = una.organo("ConsejoVigilancia")
    m = una.miembro(vig, 1, "2026-03-10")["miembro"]
    error = _designar(una, m, 409, dignidad="Vicepresidente")
    assert error["code"] == "REQUISITO_DIGNIDAD"
    error = una.miembro(
        vig, 2, "2026-04-01", 409, cargo="Secretario", calidad=None,
        referenciaResolucion="RES-002",
    )  # fmt: skip
    assert error["code"] == "REQUISITO_DIGNIDAD"
    _designar(una, m, dignidad="Secretario", fechaCapacitacion=None)


def test_el_secretario_de_administracion_puede_no_ser_vocal(una):
    adm = una.organo()
    datos = {"cargo": "Secretario", "calidad": None, "fechaRegistro": None}
    una.miembro(adm, 40, "2026-04-01", 422, **datos)
    s = una.miembro(adm, 40, "2026-04-01", **datos, referenciaResolucion="RES-003")
    s = s["miembro"]
    assert s["idMiembro"] is None and s["dignidad"] == "Secretario"
    assert _vigentes(una.ver()) == {(40, "Vigente")}
    ruta = f"/dignidades/{s['idDignidad']}/cese"
    una.post(ruta, 422, hasta="2026-03-31", version=1)
    una.post(ruta, 200, hasta="2026-06-01", version=1)
    assert una.post(ruta, 409, hasta="2026-06-01", version=1)["code"] == (
        "REGISTRO_CAMBIADO"
    )
    assert una.ver()["miembros"] == []


@pytest.mark.parametrize("pendiente", [False, True])
def test_el_secretario_que_no_es_vocal_cesa_antes_de_ser_vocal(motor, una, pendiente):
    adm = una.organo()
    datos = {"cargo": "Secretario", "calidad": None, "fechaRegistro": None}
    datos |= {"referenciaResolucion": "RES-6"}
    s = una.miembro(adm, 1, "2026-04-01", **datos)["miembro"]
    antes = _estado_tablas(motor)
    otros = {"fechaRegistro": None} if pendiente else {}
    r = una.miembro(adm, 1, "2026-05-01", 409, **otros)
    assert r["code"] == "MIEMBRO_YA_VIGENTE"
    assert r["detail"] == "Ya es el secretario del consejo."
    assert _estado_tablas(motor) == antes
    # Ni otra persona ni un período anterior se ven afectados
    una.miembro(adm, 2, "2026-05-01")
    una.anterior(adm, 1, 2018)
    una.post(f"/dignidades/{s['idDignidad']}/cese", 200, hasta="2026-05-01", version=1)
    una.miembro(adm, 1, "2026-05-01", **otros)
    assert len([m for m in una.ver()["miembros"] if m["idCliente"] == 1]) == 1


def test_el_secretario_que_no_es_vocal_cesa_antes_de_ser_suplente(motor, una):
    adm = una.organo()
    titular = una.miembro(adm, 2, "2026-04-01")["miembro"]
    datos = {"cargo": "Secretario", "calidad": None, "fechaRegistro": None}
    datos |= {"referenciaResolucion": "RES-6"}
    s = una.miembro(adm, 1, "2026-04-01", **datos)["miembro"]
    antes = _estado_tablas(motor)
    suplente = {"calidad": "Suplente", "idPrincipal": titular["idMiembro"]}
    r = una.miembro(adm, 1, "2026-05-01", 409, **suplente)
    assert r["code"] == "MIEMBRO_YA_VIGENTE"
    assert r["detail"] == "Ya es el secretario del consejo."
    assert _estado_tablas(motor) == antes
    una.post(f"/dignidades/{s['idDignidad']}/cese", 200, hasta="2026-05-01", version=1)
    una.miembro(adm, 1, "2026-05-01", **suplente)


def test_el_vocal_pendiente_designado_secretario_no_se_registra_dos_veces(motor, una):
    adm = una.organo()
    m = una.miembro(adm, 1, "2026-04-01", fechaRegistro=None)["miembro"]
    datos = {"cargo": "Secretario", "calidad": None, "fechaRegistro": None}
    una.miembro(adm, 1, "2026-04-10", **datos, referenciaResolucion="RES-6")
    antes = _estado_tablas(motor)
    ruta = f"/miembros/{m['idMiembro']}/registro"
    r = una.post(ruta, 409, fechaRegistro="2026-05-01", version=1)
    assert r["detail"] == "Ya es el secretario del consejo."
    assert _estado_tablas(motor) == antes


@pytest.mark.parametrize(
    "cambio",
    [
        {"calidad": "Principal"},
        {"fechaRegistro": "2026-04-10"},
        {"idMiembroOrigen": 1},
        {"idMiembroOrigen": 1, "completaPeriodo": True},
        {"referenciaActa": "ACTA-1"},
    ],
)
def test_el_secretario_rechaza_los_datos_que_no_usa(motor, una, cambio):
    datos = {"cargo": "Secretario", "calidad": None, "fechaRegistro": None}
    datos |= {"referenciaResolucion": "RES-004"} | cambio
    error = una.miembro(una.organo(), 40, "2026-04-01", 422, **datos)
    assert error["code"] == "DATOS_INCOHERENTES"
    assert _filas(motor, "SELECT 1 FROM Organizacion.DignidadGobierno") == []


def test_al_cesar_un_vocal_termina_su_dignidad(motor, una):
    m = una.miembro(una.organo(), 1, "2026-03-10")["miembro"]
    m = _designar(una, m)["miembro"]
    una.post(
        f"/miembros/{m['idMiembro']}/cese",
        200,
        fechaCese="2026-07-01",
        causa="Remocion",
        version=m["version"],
    )
    [(hasta,)] = _filas(motor, "SELECT Hasta FROM Organizacion.DignidadGobierno")
    assert hasta == date(2026, 7, 1)


# --- Anulación -------------------------------------------------------------------------

MOTIVO = "Se registró por error reservado"


def _anular(api, m, estado: int = 200, **otros):
    cuerpo = {"motivo": MOTIVO, "version": m["version"]} | otros
    return api.post(f"/miembros/{m['idMiembro']}/anulacion", estado, **cuerpo)


def _estado_tablas(motor) -> list[list[tuple]]:
    """Todo lo guardado: un rechazo no puede cambiar nada."""
    return [
        _filas(motor, f"SELECT * FROM Organizacion.{t} ORDER BY 2") for t in _TABLAS
    ]


def _rechaza_anular(motor, api, m, texto: str) -> None:
    eventos = "SELECT COUNT(*) FROM Auditoria.EventoPendiente"
    antes = [*_estado_tablas(motor), _filas(motor, eventos)]
    error = _anular(api, m, 409)
    assert error["code"] == "ANULACION_NO_PERMITIDA" and texto in error["detail"]
    assert [*_estado_tablas(motor), _filas(motor, eventos)] == antes


def _fila(api, cliente: int, fecha: str | None = None) -> dict:
    [m] = [m for m in api.ver(fecha)["miembros"] if m["idCliente"] == cliente]
    return m


def test_anular_un_historico_equivocado_permite_la_reeleccion(una):
    adm = una.organo()
    una.anterior(adm, 1, 2018)
    equivocado = una.anterior(adm, 1, 2022, **PUESTO)["miembro"]
    error = una.miembro(adm, 1, "2026-03-10", 409)
    assert error["code"] == "REELECCION_NO_PERMITIDA"
    r = _anular(una, equivocado)
    assert r == {"idMiembro": equivocado["idMiembro"], "avisos": []}
    una.miembro(adm, 1, "2026-03-10")
    assert una.ver("2024-01-01")["miembros"] == []
    # Su puesto tampoco cuenta: otra persona pudo tenerlo en esas fechas
    una.anterior(adm, 2, 2022, **PUESTO)


def test_anular_una_renovacion_reabre_el_periodo_anterior_y_su_puesto(motor, una):
    adm = una.organo()
    viejo = una.miembro(adm, 1, "2022-04-01")["miembro"]
    viejo = _designar(una, viejo, desde="2024-04-01")["miembro"]
    renovado = una.miembro(adm, 1, "2026-04-20")["miembro"]
    assert _fila(una, 1)["dignidad"] is None
    assert _anular(una, renovado)["avisos"] == []
    abierto = _fila(una, 1)
    assert abierto["idMiembro"] == viejo["idMiembro"]
    assert abierto["estado"] == "EnFuncionesHastaReemplazo"
    assert (abierto["fechaCese"], abierto["causaCese"]) == (None, None)
    assert abierto["dignidad"] == "Presidente"
    # Una por el cierre y otra por la reapertura
    assert abierto["version"] == viejo["version"] + 2
    [(contenido,)] = _filas(
        motor,
        "SELECT Contenido FROM Auditoria.EventoPendiente "
        "WHERE CodigoEvento = 'ORG_MIEMBRO_ANULADO'",
    )
    despues = json.loads(contenido)["cambios"]["despues"]
    assert despues["periodosReabiertos"] == [viejo["idMiembro"]]
    assert despues["designacionesReabiertas"] == [viejo["idDignidad"]]
    # La fecha correcta, anterior a la equivocada
    una.miembro(adm, 1, "2026-04-10")
    assert _vigentes(una.ver("2026-04-10")) == {(1, "Vigente")}


def test_anular_un_reemplazo_reabre_a_quien_estaba_en_funciones(una):
    adm = una.organo()
    viejo = una.miembro(adm, 1, "2022-04-01")["miembro"]
    datos = {"fechaRegistro": None, "idMiembroOrigen": viejo["idMiembro"]}
    nuevo = una.miembro(adm, 2, "2026-04-10", **datos)["miembro"]
    ruta = f"/miembros/{nuevo['idMiembro']}/registro"
    una.completar(nuevo["idMiembro"])
    nuevo = una.post(ruta, 200, fechaRegistro="2026-05-01", version=1)["miembro"]
    cese = {"fechaCese": "2026-06-01", "causa": "Renuncia", "version": 2}
    # También si ya había cesado
    una.post(f"/miembros/{nuevo['idMiembro']}/cese", 200, **cese)
    _anular(una, nuevo | {"version": 3})
    assert _vigentes(una.ver()) == {(1, "EnFuncionesHastaReemplazo")}
    assert "VACANTE" not in _codigos(una.ver())
    una.miembro(adm, 3, "2026-05-10", idMiembroOrigen=viejo["idMiembro"])


def test_anular_un_pendiente_y_un_temporal(una):
    adm = una.organo()
    pendiente = una.miembro(adm, 5, "2026-03-10", fechaRegistro=None)["miembro"]
    assert _anular(una, pendiente)["avisos"] == []
    assert una.ver()["miembros"] == []
    # Sin su reemplazo, la plaza vuelve a estar vacante
    titular, temporal = _con_temporal(una, adm)
    cese = {"fechaCese": "2026-05-20", "causa": "Renuncia", "version": 1}
    una.post(f"/miembros/{temporal}/cese", 200, **cese)
    [aviso] = _anular(una, {"idMiembro": temporal, "version": 2})["avisos"]
    assert (aviso["codigo"], aviso["idMiembro"]) == ("VACANTE", titular)


def test_no_se_anula_a_quien_otro_registro_necesita(motor, una):
    adm = una.organo()
    titular = una.miembro(adm, 1, "2024-03-10")["miembro"]
    datos = {"calidad": "Suplente", "idPrincipal": titular["idMiembro"]}
    suplente = una.miembro(adm, 2, "2024-03-10", **datos)["miembro"]
    _rechaza_anular(motor, una, titular, "como principal o como reemplazado")
    _anular(una, suplente)
    cese = {"fechaCese": "2026-05-01", "causa": "Renuncia", "version": 1}
    una.post(f"/miembros/{titular['idMiembro']}/cese", 200, **cese)
    otro = una.miembro(adm, 3, "2026-05-10", idMiembroOrigen=titular["idMiembro"])
    titular["version"] = 2
    _rechaza_anular(motor, una, titular, "como principal o como reemplazado")
    # Anulado el que dependía de él, ya se puede
    _anular(una, otro["miembro"])
    _anular(una, titular)


def test_no_se_anula_a_quien_ocupa_un_puesto(motor, una):
    adm = una.organo()
    a, b = (una.miembro(adm, c, "2026-03-10")["miembro"] for c in (1, 2))
    a = _designar(una, a)["miembro"]
    _rechaza_anular(motor, una, a, "designe antes a otra persona")
    _designar(una, b, desde="2026-06-01")
    _anular(una, a)
    assert _fila(una, 2)["dignidad"] == "Presidente"
    # El puesto anulado no se ve ni antes de pasar a la otra persona
    assert _fila(una, 2, "2026-05-01")["dignidad"] is None


def _cese_con_suplentes(api) -> tuple[int, list[dict], dict]:
    """El 1 preside y cesa el 01/05/2026: asume el 2, y el 3 pasa a ser su suplente."""
    adm = api.organo()
    titular = api.miembro(adm, 1, "2024-03-10")["miembro"]
    titular = _designar(api, titular)["miembro"]
    datos = {"calidad": "Suplente", "idPrincipal": titular["idMiembro"]}
    suplentes = [api.miembro(adm, c, "2024-03-10", **datos)["miembro"] for c in (2, 3)]
    _designar(api, suplentes[0], dignidad="Secretario", fechaCapacitacion=None)
    antes = sorted(api.ver()["miembros"], key=lambda m: m["idCliente"])
    cese = {"fechaCese": "2026-05-01", "causa": "Otra", "detalle": "Dato reservado"}
    ruta = f"/miembros/{titular['idMiembro']}/cese"
    r = api.post(ruta, 200, version=titular["version"], **cese)
    assert r["asume"]["asumio"] and not r["cesado"]["asumio"]
    return adm, antes, r["asume"]


def _sin_version(miembros) -> list[dict]:
    filas = sorted(miembros, key=lambda m: m["idCliente"])
    return [{k: v for k, v in m.items() if k != "version"} for m in filas]


@pytest.mark.parametrize("registrado", [False, True])
def test_anular_a_quien_asumio_deshace_el_cese(motor, una, registrado):
    _, antes, asume = _cese_con_suplentes(una)
    if registrado:
        ruta = f"/miembros/{asume['idMiembro']}/registro"
        asume = una.post(ruta, 200, fechaRegistro="2026-05-20", version=1)["miembro"]
        assert asume["asumio"]
    assert _anular(una, asume)["avisos"] == []
    despues = una.ver()["miembros"]
    assert _sin_version(despues) == _sin_version(antes)
    assert [m["dignidad"] for m in _sin_version(despues)] == [
        "Presidente",
        "Secretario",
        None,
    ]
    versiones = {m["idCliente"]: m["version"] for m in antes}
    assert all(m["version"] > versiones[m["idCliente"]] for m in despues)
    titular, suplencia, otro = (m["idMiembro"] for m in antes)
    guardado = "SELECT DetalleCese, IdMiembroCierre FROM Organizacion.MiembroGobierno"
    assert (
        _filas(motor, f"{guardado} WHERE FechaAnulacionUTC IS NULL")
        == [(None, None)] * 3
    )
    [(contenido,)] = _filas(
        motor,
        "SELECT Contenido FROM Auditoria.EventoPendiente "
        "WHERE CodigoEvento = 'ORG_MIEMBRO_ANULADO'",
    )
    assert "reservado" not in contenido
    cambios = json.loads(contenido)["cambios"]["despues"]
    assert sorted(cambios["periodosReabiertos"]) == [titular, suplencia]
    assert cambios["suplentesDevueltos"] == [otro]
    assert sorted(cambios["designacionesReabiertas"]) == sorted(
        m["idDignidad"] for m in antes[:2]
    )
    # El cese correcto se puede registrar después
    r = una.post(
        f"/miembros/{titular}/cese",
        200,
        fechaCese="2026-06-01",
        causa="Renuncia",
        version=next(m["version"] for m in despues if m["idCliente"] == 1),
    )
    assert r["asume"]["vigenteDesde"] == "2026-06-01"


def test_al_deshacer_un_cese_no_se_quita_el_puesto_a_quien_ya_lo_tiene(una):
    adm, _, asume = _cese_con_suplentes(una)
    otra = una.miembro(adm, 4, "2026-05-05")["miembro"]
    _designar(una, otra, desde="2026-05-10")
    _anular(una, asume)
    puestos = {m["idCliente"]: m["dignidad"] for m in una.ver()["miembros"]}
    assert puestos == {1: None, 2: "Secretario", 3: None, 4: "Presidente"}


def _designaciones_abiertas(motor) -> list[tuple]:
    return _filas(
        motor,
        "SELECT IdCliente, Dignidad, Desde FROM Organizacion.DignidadGobierno "
        "WHERE Hasta IS NULL AND FechaAnulacionUTC IS NULL",
    )


@pytest.mark.parametrize("cierre", ["cese", "renovacion"])
def test_al_reabrir_solo_vuelve_el_ultimo_puesto_si_cambio_ese_dia(motor, una, cierre):
    adm = una.organo()
    inicio = "2024-03-10" if cierre == "cese" else "2022-04-01"
    ana = una.miembro(adm, 1, inicio)["miembro"]
    ana = _designar(una, ana, desde="2024-04-01")["miembro"]
    ana = _designar(una, ana, dignidad="Vicepresidente", desde="2026-06-01")["miembro"]
    if cierre == "cese":
        datos = {"calidad": "Suplente", "idPrincipal": ana["idMiembro"]}
        una.miembro(adm, 2, "2024-03-10", **datos)
        cese = {"fechaCese": "2026-06-01", "causa": "Otra", "version": ana["version"]}
        r = una.post(f"/miembros/{ana['idMiembro']}/cese", 200, **cese)
        nacido = r["asume"]
    else:
        nacido = una.miembro(adm, 1, "2026-06-01")["miembro"]
    _anular(una, nacido)
    assert _designaciones_abiertas(motor) == [(1, "Vicepresidente", date(2026, 6, 1))]
    assert _fila(una, 1)["dignidad"] == "Vicepresidente"


def test_al_reabrir_tras_corregir_una_designacion_el_mismo_dia(motor, una):
    adm = una.organo()
    ana, beto = (una.miembro(adm, c, "2024-03-10")["miembro"] for c in (1, 2))
    datos = {"calidad": "Suplente", "idPrincipal": ana["idMiembro"]}
    una.miembro(adm, 3, "2024-03-10", **datos)
    ana = _designar(una, ana, desde="2024-04-01")["miembro"]
    _designar(una, beto, desde="2026-06-01")
    ana = _designar(una, ana, desde="2026-06-01")["miembro"]
    cese = {"fechaCese": "2026-06-01", "causa": "Otra", "version": ana["version"]}
    r = una.post(f"/miembros/{ana['idMiembro']}/cese", 200, **cese)
    _anular(una, r["asume"])
    assert _designaciones_abiertas(motor) == [(1, "Presidente", date(2026, 6, 1))]
    assert _fila(una, 1)["dignidad"] == "Presidente"


def test_no_se_deshace_un_cese_si_quien_asumio_ocupa_un_puesto(motor, una):
    _, _, asume = _cese_con_suplentes(una)
    asume = _designar(una, asume, desde="2026-05-10")["miembro"]
    _rechaza_anular(motor, una, asume, "designe antes a otra persona")


@pytest.mark.parametrize("caso", ["origen", "titular", "suplente", "plaza"])
def test_no_se_deshace_un_cese_si_algo_choca(motor, una, caso):
    adm, _, asume = _cese_con_suplentes(una)
    if caso == "titular":
        una.miembro(una.organo("ConsejoVigilancia"), 1, "2026-06-01")
    else:
        # Al cesar también quien asumió, asume el 3 en su lugar
        cese = {"fechaCese": "2026-06-01", "causa": "Otra", "version": 1}
        r = una.post(f"/miembros/{asume['idMiembro']}/cese", 200, **cese)
        asume["version"] = 2
        if caso != "origen":
            _anular(una, r["asume"])
            asume = _fila(una, 2)
            cese["version"] = asume["version"]
            tercero = _fila(una, 3)
            _anular(una, tercero)
            una.post(f"/miembros/{asume['idMiembro']}/cese", 200, **cese)
            asume["version"] += 1
        if caso == "suplente":
            una.miembro(una.organo("ConsejoVigilancia"), 2, "2026-07-01")
        if caso == "plaza":
            una.miembro(adm, 5, "2026-07-01", idMiembroOrigen=_origen(motor, asume))
    texto = "como reemplazado" if caso == "origen" else "se cruzaría con otro registro"
    _rechaza_anular(motor, una, asume, texto)


def test_no_se_reabre_a_un_titular_que_quedaria_como_suplente_de_si_mismo(motor, una):
    adm, _, asume = _cese_con_suplentes(una)
    datos = {"calidad": "Suplente", "idPrincipal": asume["idMiembro"]}
    una.miembro(adm, 1, "2026-06-01", fechaRegistro=None, **datos)
    _rechaza_anular(motor, una, asume, "se cruzaría con otro registro")


def _origen(motor, m) -> int:
    [(origen,)] = _filas(
        motor,
        "SELECT IdMiembroOrigen FROM Organizacion.MiembroGobierno "
        f"WHERE IdMiembro = {m['idMiembro']}",
    )
    return origen


def test_deshacer_un_cese_es_solo_de_admin_y_de_su_entidad(motor, una):
    _, _, asume = _cese_con_suplentes(una)
    antes = _estado_tablas(motor)
    _anular(Cooperativa(motor, 2), asume, 404)
    _anular(Cooperativa(motor, rol="SUPERVISOR"), asume, 403)
    assert _anular(una, asume, 409, version=9)["code"] == "REGISTRO_CAMBIADO"
    assert _estado_tablas(motor) == antes
    _anular(Cooperativa(motor, como=APLICACION), asume)


def test_no_se_reabre_a_quien_hoy_es_secretario_sin_ser_vocal(motor, una):
    adm, _, asume = _cese_con_suplentes(una)
    datos = {"cargo": "Secretario", "calidad": None, "fechaRegistro": None}
    datos |= {"referenciaResolucion": "RES-5"}
    s = una.miembro(adm, 1, "2026-06-01", **datos)["miembro"]
    _rechaza_anular(motor, una, asume, "se cruzaría con otro registro")
    una.post(f"/dignidades/{s['idDignidad']}/cese", 200, hasta="2026-07-01", version=1)
    _anular(una, asume)


@pytest.mark.parametrize("cruce", ["persona", "plaza"])
def test_no_se_anula_si_el_periodo_reabierto_se_cruza(motor, una, cruce):
    adm = una.organo()
    viejo = una.miembro(adm, 1, "2022-04-01")["miembro"]["idMiembro"]
    nuevo = una.miembro(adm, 2, "2026-04-10", idMiembroOrigen=viejo)["miembro"]
    if cruce == "persona":
        una.miembro(una.organo("ConsejoVigilancia"), 1, "2026-05-01")
    else:
        cese = {"fechaCese": "2026-05-01", "causa": "Otra", "version": 1}
        una.post(f"/miembros/{nuevo['idMiembro']}/cese", 200, **cese)
        una.miembro(adm, 3, "2026-05-01", idMiembroOrigen=viejo)
        nuevo["version"] = 2
    _rechaza_anular(motor, una, nuevo, "se cruzaría con otro registro")


def test_un_puesto_ya_dado_a_otra_persona_no_se_reabre(una):
    adm = una.organo()
    viejo = una.miembro(adm, 1, "2022-04-01")["miembro"]
    _designar(una, viejo, desde="2024-04-01")
    renovado = una.miembro(adm, 1, "2026-04-20")["miembro"]
    otra = una.miembro(adm, 2, "2026-04-20")["miembro"]
    _designar(una, otra, desde="2026-05-01")
    _anular(una, renovado)
    assert _fila(una, 1)["idMiembro"] == viejo["idMiembro"]
    assert _fila(una, 1)["dignidad"] is None
    assert _fila(una, 2)["dignidad"] == "Presidente"


def test_anular_dos_veces_o_con_una_version_vieja(una):
    m = una.miembro(una.organo(), 1, "2026-03-10")["miembro"]
    assert _anular(una, m, 409, version=2)["code"] == "REGISTRO_CAMBIADO"
    _anular(una, m)
    for version in (1, 2):
        assert _anular(una, m, 409, version=version)["code"] == "REGISTRO_CAMBIADO"
    # Para lo demás ya no existe
    cese = {"fechaCese": "2026-05-01", "causa": "Renuncia", "version": 2}
    error = una.post(f"/miembros/{m['idMiembro']}/cese", 404, **cese)
    assert error["code"] == "MIEMBRO_NO_ENCONTRADO"
    una.miembro(una.ver()["organos"][0]["idOrgano"], 1, "2026-03-10")


@pytest.mark.parametrize("motivo", [None, "", " corto   ", "x" * 301])
def test_anular_exige_un_motivo(una, motivo):
    m = una.miembro(una.organo(), 1, "2026-03-10")["miembro"]
    _anular(una, m, 400, motivo=motivo)
    assert _vigentes(una.ver()) == {(1, "Vigente")}


def test_dos_anulaciones_simultaneas_dejan_una(motor, una):
    m = una.miembro(una.organo(), 1, "2026-03-10")["miembro"]
    salida = Barrier(2)

    def anular(_):
        salida.wait(10)
        ruta = f"{API}/miembros/{m['idMiembro']}/anulacion"
        return una.cliente.post(ruta, json={"motivo": MOTIVO, "version": 1})

    with ThreadPoolExecutor(2) as hilos:
        respuestas = list(hilos.map(anular, range(2)))
    assert sorted(r.status_code for r in respuestas) == [200, 409]
    [rechazo] = [r.json() for r in respuestas if r.status_code == 409]
    assert rechazo["code"] == "REGISTRO_CAMBIADO"
    eventos = "SELECT 1 FROM Auditoria.EventoPendiente WHERE CodigoEvento = "
    assert len(_filas(motor, eventos + "'ORG_MIEMBRO_ANULADO'")) == 1


def test_anular_es_solo_de_admin_y_de_su_entidad(motor, una):
    m = una.miembro(una.organo(), 1, "2026-03-10")["miembro"]
    antes = _estado_tablas(motor)
    error = _anular(Cooperativa(motor, 2), m, 404)
    assert error["code"] == "MIEMBRO_NO_ENCONTRADO"
    for rol in ("SUPERVISOR", "AUDITOR", "ASESOR", "CAJERO"):
        _anular(Cooperativa(motor, rol=rol), m, 403)
    assert _estado_tablas(motor) == antes
    _anular(una, m | {"idMiembro": 2147483647}, 404)


def test_la_anulacion_se_audita_sin_motivo_ni_nombres(motor, una):
    m = una.miembro(una.organo(), 1, "2026-03-10")["miembro"]
    antes = _estado_tablas(motor)
    _sql(motor, "EXEC sp_rename 'Auditoria.EventoPendiente', 'EventoFuera'")
    try:
        cuerpo = {"motivo": MOTIVO, "version": 1}
        ruta = f"/miembros/{m['idMiembro']}/anulacion"
        r = una.pedir("POST", ruta, json=cuerpo)
        assert r.status_code >= 500
        assert r.json()["traceId"] == r.headers["X-Request-Id"]
    finally:
        _sql(motor, "EXEC sp_rename 'Auditoria.EventoFuera', 'EventoPendiente'")
    assert _estado_tablas(motor) == antes
    r = una.pedir("POST", ruta, json=cuerpo)
    assert r.status_code == 200 and MOTIVO not in r.text
    [(contenido,)] = _filas(
        motor,
        "SELECT Contenido FROM Auditoria.EventoPendiente "
        "WHERE CodigoEvento = 'ORG_MIEMBRO_ANULADO'",
    )
    for privado in ("reservado", "Persona1", "0100000009"):
        assert privado not in contenido
    evento = json.loads(contenido)
    assert evento["correlacion"] == r.headers["X-Request-Id"]
    assert evento["idObjetivo"] == str(m["idMiembro"])
    # El motivo y quién anuló quedan en la tabla
    [(motivo, quien, cuando)] = _filas(
        motor,
        "SELECT MotivoAnulacion, AnuladoPor, FechaAnulacionUTC "
        "FROM Organizacion.MiembroGobierno",
    )
    assert motivo == MOTIVO and quien and cuando


@pytest.mark.parametrize(
    ("cambio", "regla"),
    [
        ("FechaAnulacionUTC = SYSUTCDATETIME()", "CK_MiembroGobierno_Anulacion"),
        ("MotivoAnulacion = N'x', AnuladoPor = 1", "CK_MiembroGobierno_Anulacion"),
        ("IdMiembroCierre = IdMiembro", "CK_MiembroGobierno_Cierre"),
    ],
)
def test_la_base_no_admite_una_anulacion_a_medias(motor, una, cambio, regla):
    una.miembro(una.organo(), 1, "2026-03-10")
    with pytest.raises(DBAPIError, match=regla):
        _sql(motor, f"UPDATE Organizacion.MiembroGobierno SET {cambio}")


# --- Composición y migración -----------------------------------------------------------


def test_los_avisos_cuentan_socios_distintos_y_solo_principales_vigentes(motor, una):
    adm = una.organo()
    for cliente in (1, 2):
        una.miembro(adm, cliente, "2026-03-10")
    una.miembro(adm, 3, "2026-03-10", fechaRegistro=None)
    # 39 socios, uno de ellos con dos cuentas
    _sql(
        motor,
        "INSERT Cuentas.Cuenta (IdCliente, IdSubProducto, Estado) VALUES (1, 1, 'Activa')",
    )
    with entidad.en_entidad(entidad.Entidad(1)), motor.connect() as conn:
        assert gobierno.socios.total(conn) == _CLIENTES - 1
    _sql(motor, "DELETE Cuentas.Cuenta WHERE FechaActivacion IS NULL")
    avisos = una.ver()["avisos"]
    assert [a["codigo"] for a in avisos] == [
        "VOCALES_FUERA_DE_RANGO",
        "VOCALES_NUMERO_PAR",
        "PRINCIPAL_SIN_SUPLENTE",
        "PRINCIPAL_SIN_SUPLENTE",
    ]
    assert avisos[0]["parametros"] == {"actual": 2, "minimo": 3, "maximo": 7}


_ALTA_AJENA = """
    DECLARE @o int, @m int;
    INSERT Organizacion.OrganoGobierno (Tipo, Nombre, Atribuciones, PrincipalesEstatuto,
        AniosPeriodo, RegistradoPor) VALUES ('ConsejoAdministracion', 'x', 'x', 5, 4, 1);
    SET @o = SCOPE_IDENTITY();
    INSERT Organizacion.MiembroGobierno (IdOrgano, IdCliente, Cargo, Calidad, FechaRegistro,
        VigenteDesde, FechaFin, RegistradoPor)
    VALUES (@o, 1, 'Vocal', 'Principal', '20260310', '20260310', '20300310', 1);
    SET @m = SCOPE_IDENTITY();
    INSERT Organizacion.DignidadGobierno (IdOrgano, IdCliente, IdMiembro, Dignidad, Desde,
        ReferenciaResolucion, RegistradoPor)
    VALUES (@o, 1, @m, 'Presidente', '20260401', 'RES-1', 1);
"""


@pytest.mark.parametrize("lectura", [1, 2, 3])
def test_la_consulta_tolera_un_alta_confirmada_entre_sus_lecturas(
    motor, una, monkeypatch, lectura
):
    hechas = []

    def intercalar(nombre):
        original = getattr(gobierno, nombre)

        def leer(conn):
            datos = original(conn)
            hechas.append(nombre)
            if len(hechas) == lectura:
                _sql(motor, _ALTA_AJENA)
            return datos

        monkeypatch.setattr(gobierno, nombre, leer)

    for nombre in ("_filas_organos", "_miembros", "_dignidades"):
        intercalar(nombre)
    una.ver()
    assert len(hechas) == 3
    assert _vigentes(una.ver()) == {(1, "Vigente")}


def test_la_reversion_se_niega_con_datos_de_cualquier_entidad(motor):
    Cooperativa(motor, 2).organo()
    with pytest.raises(DBAPIError, match="58283"):
        _migrar(motor, _ORGANOS, "down")
    assert set(_TABLAS) <= _existentes(motor)
    [(activa,)] = _filas(
        motor,
        "SELECT is_enabled FROM sys.security_policies WHERE name = 'Entidad_Organizacion'",
    )
    assert activa
    assert len(Cooperativa(motor, 2).ver()["organos"]) == 1


def test_las_tablas_pasan_la_comprobacion_de_multientidad(motor):
    with entidad.en_entidad(entidad.Entidad(1)), motor.connect() as conn:
        filas = conn.execute(verificar_multientidad._TABLAS).mappings().all()
        catalogo = multientidad_fase3.leer(conn, "cooperativa")
    propias = [f for f in filas if f["tabla"] in _TABLAS]
    assert len(propias) == 3 and verificar_multientidad.revisar(propias) == []
    assert {f["grupo"] for f in propias} == {"Propia"}
    fallos, _ = multientidad_fase3.revisar_claves(catalogo)
    assert [f for f in fallos if "Gobierno" in f] == []
