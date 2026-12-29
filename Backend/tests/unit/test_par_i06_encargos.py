"""PAR-I06: el reemplazo aprueba solo dentro del encargo, y las rutas del organigrama.

SQLite en memoria ejecuta las consultas reales de encargos; los disparadores de solape
y ciclos (migración 202612291000) exigen SQL Server y no se prueban aquí.
"""

import json
import re
import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.pool import StaticPool

from app.core.api.errors import problema
from app.core.database.db import seguridad
from app.core.security.auth import Usuario, require_auth, usuario_actual
from app.main import app
from app.modules.aprobaciones import encargos, lecturas, servicio
from app.modules.aprobaciones import router as cola_api
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.congelacion import congelar
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.registro import Operacion, Registro
from app.modules.organizacion import organigrama, tareas
from app.modules.parametros.service import hoy

HOY = hoy()
DESDE = HOY + timedelta(days=10)
HASTA = HOY + timedelta(days=12)
JEFE, REEMPLAZO, CAJERO, ADMINISTRADOR = 1, 2, 3, 4

# SQLite guarda fechas como texto; SQLAlchemy convierte las columnas tipadas
for _tipo in ("DATE", "TIMESTAMP"):
    sqlite3.register_converter(_tipo, lambda v: v.decode())
sqlite3.register_converter(
    "DATETIME2", lambda v: datetime.fromisoformat(v.decode()).replace(tzinfo=None)
)

_ESQUEMA = (
    """CREATE TABLE Organizacion.Usuarios (UsuarioID INTEGER PRIMARY KEY, KeyUsuario TEXT,
    Nombres TEXT, Apellidos TEXT, Estado TEXT, RolesWorkOS TEXT)""",
    """CREATE TABLE Organizacion.Encargo (IdEncargo INTEGER PRIMARY KEY, IdDelegante INT,
    IdSustituto INT, Desde DATE, Hasta DATE, Motivo TEXT, CreadoPor INT, RevocadoPor INT,
    FechaRevocacionUTC TIMESTAMP, FechaAvisoFinUTC TIMESTAMP)""",
    """CREATE TABLE Organizacion.Unidad (IdUnidad INTEGER PRIMARY KEY, Codigo TEXT UNIQUE,
    Nombre TEXT, IdUnidadSuperior INT, Estado TEXT)""",
    """CREATE TABLE Organizacion.Cargo (IdCargo INTEGER PRIMARY KEY, IdUnidad INT,
    Codigo TEXT UNIQUE, Nombre TEXT, Funciones TEXT, Responsabilidades TEXT,
    PerfilRequerido TEXT, EsCritico INT, IdCargoSubrogante INT, VigenciaDesde DATE,
    VigenciaHasta DATE)""",
    """CREATE TABLE Organizacion.Ocupacion (IdOcupacion INTEGER PRIMARY KEY, IdCargo INT,
    UsuarioID INT, Desde DATE, Hasta DATE)""",
    """CREATE TABLE Seguridad.SolicitudAprobacion (IdSolicitud INTEGER PRIMARY KEY,
    IdOrganizacion TEXT, CodigoTransaccion TEXT, TipoObjetivo TEXT, IdObjetivo TEXT,
    IdAgencia TEXT, Estado TEXT, EnCurso INT, Contenido TEXT, HashContenido BLOB,
    SolicitadoPor TEXT, NombreSolicitante TEXT, IdInternoSolicitante INT,
    FechaSolicitud DATETIME2, ResueltoPor TEXT, NombreResolutor TEXT,
    IdInternoResolutor INT, FechaResolucion DATETIME2, Comentario TEXT,
    CodigoError TEXT, IdEncargo INT)""",
    """CREATE TABLE Seguridad.SolicitudAprobacionEvento (IdEvento INTEGER PRIMARY KEY,
    IdSolicitud INT, EstadoAnterior TEXT, EstadoNuevo TEXT, Sujeto TEXT, Nombre TEXT,
    IdInterno INT, Comentario TEXT, FechaEvento DATETIME2)""",
    """CREATE TABLE Auditoria.EventoPendiente (IdEvento TEXT, CodigoEvento TEXT,
    Contenido TEXT)""",
)


@pytest.fixture
def motor():
    engine = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={
            "check_same_thread": False,
            "detect_types": sqlite3.PARSE_DECLTYPES,
        },
    )

    @event.listens_for(engine, "connect")
    def preparar(dbapi, _):
        for esquema in ("Organizacion", "Seguridad", "Auditoria"):
            dbapi.execute(f"ATTACH DATABASE ':memory:' AS {esquema}")
        dbapi.create_function(
            "SYSUTCDATETIME", 0, lambda: datetime.now().isoformat(" ")
        )

    @event.listens_for(engine, "before_cursor_execute", retval=True)
    def sin_bloqueos(conn, cursor, sql, params, context, executemany):
        sql = sql.replace("INSERT Auditoria.", "INSERT INTO Auditoria.")
        return re.sub(r"WITH ?\((?:UPD|HOLD|ROW)[A-Z, ]*\)", "", sql), params

    with engine.begin() as conn:
        for sentencia in _ESQUEMA:
            conn.execute(text(sentencia))
        for id_, sujeto, roles in (
            (JEFE, "user_jefe", "SUPERVISOR"),
            (REEMPLAZO, "user_reemplazo", "ASESOR"),
            (CAJERO, "user_cajero", "AUDITOR"),
            (ADMINISTRADOR, "user_admin", "ADMIN"),
        ):
            conn.execute(
                text(
                    "INSERT INTO Organizacion.Usuarios VALUES(:id,:s,:s,'Prueba','Activo',:r)"
                ),
                {"id": id_, "s": sujeto, "r": roles},
            )
    yield engine
    engine.dispose()


def encargar(motor, delegante=JEFE, sustituto=REEMPLAZO, desde=DESDE, hasta=HASTA):
    with motor.begin() as conn:
        conn.execute(
            organigrama.ENCARGO.insert().values(
                IdDelegante=delegante,
                IdSustituto=sustituto,
                Desde=desde,
                Hasta=hasta,
                Motivo="Vacaciones",
                CreadoPor=ADMINISTRADOR,
            )
        )


def actor(sujeto, id_, roles, permisos=(), agencias=("001",)):
    return Actor(
        sujeto, "org_1", sujeto, id_, tuple(roles), frozenset(permisos), agencias
    )


ACTORES = {
    "user_jefe": actor(
        "user_jefe", JEFE, ["SUPERVISOR"], ["agencias:aprobar"], ("001", "002")
    ),
    "user_reemplazo": actor("user_reemplazo", REEMPLAZO, ["ASESOR"]),
    "user_cajero": actor("user_cajero", CAJERO, ["AUDITOR"]),
    "user_asesor": actor("user_asesor", 9, ["ASESOR"]),
}


def solicitud(motor, id_=1, solicitante="user_asesor", agencia="001"):
    congelado = congelar({"cambio": {}, "antes": {}, "despues": {}, "version": "v1"})
    with motor.begin() as conn:
        conn.execute(
            text(
                """INSERT INTO Seguridad.SolicitudAprobacion
                (IdSolicitud,IdOrganizacion,CodigoTransaccion,TipoObjetivo,IdObjetivo,IdAgencia,
                 Estado,EnCurso,Contenido,HashContenido,SolicitadoPor,IdInternoSolicitante,FechaSolicitud)
                VALUES(:id,'org_1','PRUEBA','Cosa','1',:agencia,'Pendiente',1,:c,:h,:s,:interno,:f)"""
            ),
            {
                "id": id_,
                "agencia": agencia,
                "c": congelado.texto,
                "h": congelado.huella,
                "s": solicitante,
                "interno": ACTORES[solicitante].id_interno,
                "f": datetime.now().isoformat(" "),
            },
        )


@pytest.fixture
def cola(motor, monkeypatch):
    registro = Registro()
    registro.agregar(
        Operacion(
            "PRUEBA",
            "Cosa",
            "cooperativa",
            frozenset({"ASESOR"}),
            "agencias:aprobar",
            manejador=None,  # type: ignore[arg-type]
        )
    )
    reloj = {"hoy": DESDE}
    c = servicio.Servicio(
        motor,
        motor,
        registro,
        lambda sujeto, _: ACTORES[sujeto],
        reloj=lambda: reloj["hoy"],
    )
    c.reloj_de_prueba = reloj  # type: ignore[attr-defined]
    c.eventos = []  # type: ignore[attr-defined]
    monkeypatch.setattr(c, "_catalogo", lambda *a: None)
    monkeypatch.setattr(
        c, "ejecutar", lambda id_, *a: {"idSolicitud": id_, "estado": "Ejecutada"}
    )
    monkeypatch.setattr(
        servicio,
        "encolar",
        lambda conn, codigo, actor, id_, agencia, ctx, cambios=None, *a, **k: (
            c.eventos.append((codigo, actor.sujeto, cambios))  # type: ignore[attr-defined]
        ),
    )
    monkeypatch.setattr(servicio.repo, "evento", lambda *a: None)
    return c


def aprobar(cola, sujeto="user_reemplazo", id_=1):
    return cola.aprobar(ACTORES[sujeto], id_, None, ContextoAuditoria())


def guardada(motor, id_=1):
    with motor.connect() as conn:
        return (
            conn.execute(
                text(
                    "SELECT Estado,ResueltoPor,IdEncargo FROM Seguridad.SolicitudAprobacion WHERE IdSolicitud=:id"
                ),
                {"id": id_},
            )
            .mappings()
            .one()
        )


@pytest.mark.parametrize(
    "dia,puede",
    [
        (DESDE - timedelta(days=1), False),
        (DESDE, True),
        (HASTA, True),
        (HASTA + timedelta(days=1), False),
    ],
)
def test_el_reemplazo_aprueba_solo_dentro_del_rango(motor, cola, dia, puede):
    encargar(motor)
    solicitud(motor)
    cola.reloj_de_prueba["hoy"] = dia
    if not puede:
        with pytest.raises(HTTPException, match="SIN_PERMISO"):
            aprobar(cola)
        assert guardada(motor)["Estado"] == "Pendiente"
        return
    aprobar(cola)
    # Actúa con su identidad y queda constancia del delegante
    assert dict(guardada(motor)) == {
        "Estado": "Aprobada",
        "ResueltoPor": "user_reemplazo",
        "IdEncargo": 1,
    }
    codigo, quien, cambios = cola.eventos[-1]
    assert (codigo, quien) == ("APR_SOLICITUD_RESUELTA", "user_reemplazo")
    assert cambios["enNombreDe"] == "user_jefe" and cambios["idEncargo"] == 1


def test_revocar_retira_el_acceso_de_inmediato(motor, cola):
    encargar(motor)
    solicitud(motor)
    with motor.begin() as conn:
        conn.execute(
            organigrama.ENCARGO.update().values(
                RevocadoPor=ADMINISTRADOR, FechaRevocacionUTC=datetime.now()
            )
        )
    with pytest.raises(HTTPException, match="SIN_PERMISO"):
        aprobar(cola)


@pytest.mark.parametrize(
    "solicitante,motivo",
    [("user_reemplazo", "APROBADOR_ES_SOLICITANTE"), ("user_jefe", "SIN_PERMISO")],
)
def test_no_aprueba_lo_propio_ni_lo_del_delegante(motor, cola, solicitante, motivo):
    encargar(motor)
    solicitud(motor, solicitante=solicitante)
    with pytest.raises(HTTPException, match=motivo):
        aprobar(cola)


def test_la_agencia_debe_estar_en_el_alcance_de_ambos(motor, cola):
    encargar(motor)
    solicitud(motor, agencia="002")
    with pytest.raises(HTTPException, match="SOLICITUD_NO_ENCONTRADA"):
        aprobar(cola)


def test_un_encargo_no_se_encadena_ni_sirve_a_un_auditor(motor, cola):
    encargar(motor)
    encargar(motor, delegante=REEMPLAZO, sustituto=9)
    encargar(motor, sustituto=CAJERO)
    solicitud(motor, solicitante="user_reemplazo")
    with pytest.raises(HTTPException, match="SIN_PERMISO"):
        aprobar(cola, "user_asesor")
    with pytest.raises(HTTPException, match="SIN_PERMISO"):
        aprobar(cola, "user_cajero")


def test_termina_de_aplicar_una_decision_tomada_dentro_del_rango(motor, cola):
    encargar(motor)
    fila = {
        "IdEncargo": 1,
        "IdOrganizacion": "org_1",
        "IdAgencia": "001",
        "SolicitadoPor": "user_asesor",
        "IdInternoSolicitante": 9,
    }
    cola.reloj_de_prueba["hoy"] = HASTA + timedelta(days=1)
    operacion = cola.registro.obtener("PRUEBA", "Cosa")
    assert cola._resolutor_delegado(ACTORES["user_reemplazo"], operacion, fila)
    assert not cola._resolutor_delegado(ACTORES["user_asesor"], operacion, fila)


def test_la_bandeja_del_reemplazo_excluye_lo_del_delegante(motor, cola):
    encargar(motor)
    solicitud(motor, 1)
    solicitud(motor, 2, solicitante="user_jefe")
    quien = ACTORES["user_reemplazo"]
    ids = lecturas._delegadas(cola, quien, cola.delegaciones(quien))
    assert json.loads(ids) == [1]


def test_la_api_aprueba_dentro_del_rango_y_no_despues(motor, cola):
    encargar(motor)
    solicitud(motor, 1)
    solicitud(motor, 2)
    usuario = Usuario(
        "user_reemplazo",
        "sesion",
        "org_1",
        "Reemplazo",
        "",
        ("ASESOR",),
        (),
        id_agencia="001",
        id_interno=REEMPLAZO,
    )
    app.dependency_overrides |= {
        require_auth: lambda: usuario,
        usuario_actual: lambda: usuario,
        cola_api.actual: lambda: ACTORES["user_reemplazo"],
        cola_api.servicio: lambda: cola,
    }
    try:
        cliente = TestClient(app)
        respuesta = cliente.post("/api/v1/aprobaciones/1/aprobar", json={})
        assert respuesta.status_code == 200, respuesta.text
        ficha = cliente.get("/api/v1/aprobaciones/1").json()
        assert ficha["delegante"]["sujeto"] == "user_jefe"
        assert ficha["idEncargo"] == 1
        cola.reloj_de_prueba["hoy"] = HASTA + timedelta(days=1)
        respuesta = cliente.post("/api/v1/aprobaciones/2/aprobar", json={})
        # Ya no la puede ni ver
        assert respuesta.status_code == 404, respuesta.text
    finally:
        app.dependency_overrides.clear()


def test_sin_la_migracion_no_hay_encargos():
    engine = MagicMock()
    engine.connect.return_value.__enter__.return_value.execute.side_effect = (
        ProgrammingError("SELECT", {}, Exception("42S02 Invalid object name"))
    )
    assert encargos.vigentes(engine, REEMPLAZO, HOY) == []


@pytest.fixture
def api(motor):
    usuario = Usuario(
        "user_admin",
        "sesion",
        "org_1",
        "Admin",
        "",
        ("ADMIN",),
        (),
        id_agencia="001",
        id_interno=ADMINISTRADOR,
    )

    def conexion():
        with motor.connect() as conn:
            yield conn

    app.dependency_overrides |= {
        require_auth: lambda: usuario,
        usuario_actual: lambda: usuario,
        seguridad: conexion,
    }
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


BASE = "/api/v1/organizacion"


def _encargo(**cambios):
    return {
        "idDelegante": JEFE,
        "idSustituto": REEMPLAZO,
        "desde": DESDE.isoformat(),
        "hasta": HASTA.isoformat(),
        "motivo": "Vacaciones",
    } | cambios


@pytest.mark.parametrize(
    "cambios,codigo",
    [
        ({"idSustituto": ADMINISTRADOR}, "AUTOASIGNACION_NO_PERMITIDA"),
        ({"idSustituto": CAJERO}, "REEMPLAZO_INCOMPATIBLE"),
        ({"idSustituto": 99}, "USUARIO_NO_DISPONIBLE"),
        ({"desde": (HOY - timedelta(days=1)).isoformat()}, "RANGO_PASADO"),
        ({"idSustituto": JEFE}, "DATOS_INVALIDOS"),
    ],
)
def test_encargo_rechazado(api, cambios, codigo):
    respuesta = api.post(f"{BASE}/encargos", json=_encargo(**cambios))
    assert respuesta.json()["code"] == codigo, respuesta.text


def test_encargo_se_registra_se_consulta_se_revoca_y_avisa(api, motor, monkeypatch):
    creado = api.post(f"{BASE}/encargos", json=_encargo())
    assert creado.status_code == 201, creado.text
    assert creado.json()["estado"] == "Programado"
    assert api.get(f"{BASE}/encargos").json()[0]["sustituto"] == (
        "user_reemplazo Prueba"
    )
    revocado = api.post(f"{BASE}/encargos/1/revocar")
    assert revocado.json()["estado"] == "Revocado", revocado.text
    assert api.post(f"{BASE}/encargos/1/revocar").status_code == 409
    # Cada escritura deja su evento, con el antes, en la misma transacción
    with motor.connect() as conn:
        eventos = conn.execute(
            text("SELECT CodigoEvento, Contenido FROM Auditoria.EventoPendiente")
        ).all()
    assert [e[0] for e in eventos] == ["ORG_ENCARGO_CREADO", "ORG_ENCARGO_REVOCADO"]
    assert json.loads(eventos[1][1])["cambios"]["antes"]["estado"] == "Programado"
    monkeypatch.setattr(tareas, "get_engine", lambda _: motor)
    assert tareas.avisar_fin().modificados == 1
    assert tareas.avisar_fin().modificados == 0


def test_la_tarea_avisa_al_terminar_el_rango(motor, monkeypatch):
    encargar(motor)
    monkeypatch.setattr(tareas, "get_engine", lambda _: motor)
    assert tareas.avisar_fin(HASTA).modificados == 0
    assert tareas.avisar_fin(HASTA + timedelta(days=1)).modificados == 1


def test_organigrama_con_puesto_critico_y_su_reemplazo(api):
    unidad = api.post(f"{BASE}/unidades", json={"codigo": "GER", "nombre": "Gerencia"})
    assert unidad.status_code == 201, unidad.text
    cargo = {
        "idUnidad": 1,
        "nombre": "Subgerente",
        "funciones": "Funciones",
        "responsabilidades": "Responsabilidades",
        "perfilRequerido": "Perfil",
        "esCritico": False,
        "vigenciaDesde": HOY.isoformat(),
    }
    assert api.post(f"{BASE}/cargos", json=cargo | {"codigo": "SUB"}).status_code == 201
    critico = cargo | {"codigo": "GTE", "nombre": "Gerente", "esCritico": True}
    assert api.post(f"{BASE}/cargos", json=critico).status_code == 400
    creado = api.post(f"{BASE}/cargos", json=critico | {"idCargoSubrogante": 1})
    assert creado.status_code == 201, creado.text
    ocupacion = {"idCargo": 2, "usuarioId": JEFE, "desde": HOY.isoformat()}
    assert api.post(f"{BASE}/ocupaciones", json=ocupacion).status_code == 201
    datos = api.get(f"{BASE}/organigrama").json()
    gerente = next(c for c in datos["cargos"] if c["codigo"] == "GTE")
    assert gerente["idCargoSubrogante"] == 1
    assert gerente["ocupantes"][0]["usuarioId"] == JEFE
    cierre = api.patch(f"{BASE}/ocupaciones/1", json={"hasta": HOY.isoformat()})
    assert cierre.status_code == 200, cierre.text
    manana = api.get(
        f"{BASE}/organigrama", params={"fecha": str(HOY + timedelta(days=1))}
    ).json()
    assert all(not c["ocupantes"] for c in manana["cargos"])


def test_una_operacion_no_delegable_no_llega_al_reemplazo(motor, cola):
    encargar(motor)
    solicitud(motor)
    original = cola.registro.obtener("PRUEBA", "Cosa")
    registro = Registro()
    registro.agregar(replace(original, solo_plataforma=True))
    cola.registro = registro
    quien = ACTORES["user_reemplazo"]
    assert lecturas._delegadas(cola, quien, cola.delegaciones(quien)) == "[]"
    with pytest.raises(HTTPException, match="SIN_PERMISO"):
        aprobar(cola)


def test_un_encargo_no_cruza_entidades(motor, cola):
    """El delegante se revalida en la organización del actor: si no es de ella, el
    proveedor de identidad lo niega y su encargo no vale."""
    encargar(motor)
    solicitud(motor)

    def resolver(sujeto, organizacion):
        if sujeto == "user_jefe":
            raise problema(403, "ACTOR_NO_ACTIVO", "De otra entidad.")
        return ACTORES[sujeto]

    cola.identidad_vigente = resolver
    assert cola.delegaciones(ACTORES["user_reemplazo"]) == []
    with pytest.raises(HTTPException, match="SIN_PERMISO"):
        aprobar(cola)


def test_un_delegante_sin_verificar_no_tumba_la_bandeja_propia(motor, cola):
    encargar(motor)

    def resolver(sujeto, organizacion):
        raise problema(503, "IDENTIDAD_NO_DISPONIBLE", "Sin proveedor.")

    cola.identidad_vigente = resolver
    quien = ACTORES["user_reemplazo"]
    assert cola.delegaciones(quien, tolerante=True) == []
    with pytest.raises(HTTPException, match="IDENTIDAD_NO_DISPONIBLE"):
        cola.delegaciones(quien)


def test_la_migracion_separa_entidades():
    sql = (
        Path(__file__).parents[2]
        / "migrations/seguridad/202612291000_par_i06_organigrama.up.sql"
    ).read_text(encoding="utf-8")
    for tabla in ("Unidad", "Cargo", "Ocupacion", "Encargo"):
        assert f"DF_{tabla}_IdEntidad" in sql
        for predicado in ("FILTER", "BLOCK"):
            assert re.search(
                rf"ADD {predicado} PREDICATE \S+ ON Organizacion\.{tabla}\b", sql
            )
    referencias = re.findall(r"FOREIGN KEY \(([^)]*)\)", sql)
    assert len(referencias) == 10
    assert all(r.startswith("IdEntidad,") for r in referencias)
