"""GOB-I01 (#1020) · Comités por la API, en SQL Server real y desechable.

Dos cooperativas con el aislamiento activo. Cooperativa y SeguridadDB van en una sola
base de laboratorio. Corre igual que test_gobierno_sql.py.
"""

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy.exc import DBAPIError, OperationalError

from app.core.database import entidad
from app.main import app
from app.modules.organizacion import comites, expediente, gobierno
from scripts import generar_aislamiento as rls
from tests.integration import test_gobierno_sql as base_gobierno
from tests.integration.test_notificaciones_sql import (
    _EN_CI,
    _admin,
    _motor,
    pytestmark,
)

__all__ = ["_EN_CI", "pytestmark"]

_COMITES = "cooperativa/202612311400_gob_i01_comites"
_EVENTOS = "seguridad/202612311410_gob_i01_comites_eventos"
_TABLAS = ("ComiteGobierno", "ComiteIncompatible", "IntegranteComite")
HOY = base_gobierno.HOY
APLICACION = base_gobierno.APLICACION
# El 1 es empleado y cliente 1; el 2 es cajero; 3 sin cédula; 4 de baja; 5 del sistema;
# el 6 está invitado y es el cliente 8; el 7 está inactivo pero sin baja
_SIEMBRA_PERSONAL = """
    INSERT Organizacion.Usuarios (UsuarioID, Nombres, Apellidos, Cedula, Estado,
        RolesWorkOS, KeyUsuario) VALUES
    ({e}01, 'Empleada', 'Entidad{e}', '1000000001', 'Activo', 'ADMIN', 'u1'),
    ({e}02, 'Cajera', 'Entidad{e}', '2000000002', 'Activo', 'CAJERO', 'u2'),
    ({e}03, 'Sin', 'Cedula{e}', NULL, 'Activo', NULL, 'u3'),
    ({e}04, 'Inactiva', 'Entidad{e}', '4000000004', 'Inactivo', NULL, 'u4'),
    ({e}05, 'Sistema', 'Entidad{e}', '5000000005', 'Activo', NULL, 'sys'),
    ({e}06, 'Invitada', 'Entidad{e}', '6000000006', 'Invitado', NULL, NULL),
    ({e}07, 'Suspendida', 'Entidad{e}', '7000000007', 'Inactivo', NULL, NULL);
    UPDATE Organizacion.Usuarios SET BajaPersonalUTC = SYSUTCDATETIME()
    WHERE UsuarioID = {e}04;
    UPDATE Clientes.Cliente SET Identificacion = CASE IdCliente
        WHEN 1 THEN '1000000001001' WHEN 3 THEN NULL WHEN 8 THEN '6000000006'
        ELSE CONCAT('09', RIGHT(CONCAT('00000000', IdCliente), 8)) END;
"""


def _existentes(motor) -> set[str]:
    filas = base_gobierno._filas(
        motor,
        "SELECT name FROM sys.tables WHERE schema_id = SCHEMA_ID('Organizacion') "
        "AND name IN ('ComiteGobierno', 'ComiteIncompatible', 'IntegranteComite')",
    )
    return {f[0] for f in filas}


@pytest.fixture(scope="module")
def motor():
    base = "LabCOM_" + uuid4().hex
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
                conn.exec_driver_sql(base_gobierno._ROL)
                conn.exec_driver_sql(base_gobierno._ESQUEMA)
                conn.exec_driver_sql(base_gobierno._DEL_EXPEDIENTE)
                conn.exec_driver_sql(base_gobierno._PERSONAL)
                conn.exec_driver_sql(base_gobierno._PERMISOS_AJENOS)
                conn.exec_driver_sql(
                    "CREATE VIEW Auditoria.vw_Bitacora AS "
                    "SELECT CodigoEvento, NombreAccion FROM Auditoria.Bitacora"
                )
                conn.exec_driver_sql(
                    "DECLARE @db sysname = DB_NAME(); "
                    "EXEC sys.sp_set_session_context N'migration_database', @db;"
                )
                conn.exec_driver_sql(rls._base()["00_base.up.sql"])
                propias = base_gobierno._PROPIAS
                archivos = rls.politicas(
                    {"esquema": e, "tabla": t, "grupo": "Propia", "tipo": "smallint"}
                    for e, tablas in propias.items()
                    for t in tablas
                )
                for esquema in propias:
                    conn.exec_driver_sql(archivos[f"10_politica_{esquema}.up.sql"])
                    conn.exec_driver_sql(archivos[f"activar_{esquema}.sql"])
            for numero in (1, 2):
                base_gobierno._sql(
                    motor,
                    base_gobierno._SIEMBRA.format(e=numero, n=base_gobierno._CLIENTES),
                    numero,
                )
                base_gobierno._sql(motor, _SIEMBRA_PERSONAL.format(e=numero), numero)
            for ruta in (base_gobierno._ORGANOS, base_gobierno._EVENTOS):
                base_gobierno._migrar(motor, ruta, "up")
            # Repetible, y la reversa deja la base como estaba
            for paso in ("up", "up", "down", "down", "up"):
                for ruta in (_COMITES, _EVENTOS):
                    base_gobierno._migrar(motor, ruta, paso)
                assert _existentes(motor) == (set(_TABLAS) if paso == "up" else set())
            for ruta in base_gobierno._POSTERIORES[2:]:
                base_gobierno._migrar(motor, ruta, "up")
            yield motor
        finally:
            admin.exec_driver_sql(
                f"ALTER DATABASE [{base}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; "
                f"DROP DATABASE [{base}]"
            )


class _Motor:
    """Como `get_engine`: la misma base de laboratorio hace de SeguridadDB."""

    def __init__(self, motor) -> None:
        self.motor = motor
        self.caido = False

    def __call__(self, _base: str):
        if self.caido:
            raise OperationalError("x", {}, Exception("sin conexión"))
        return self.motor


@pytest.fixture
def directorio(motor, monkeypatch) -> _Motor:
    falso = _Motor(motor)
    monkeypatch.setattr(comites, "get_engine", falso)
    return falso


@pytest.fixture(autouse=True)
def _limpio(motor, directorio, monkeypatch):
    for modulo in (gobierno, comites, expediente):
        monkeypatch.setattr(modulo, "hoy", lambda: HOY)
    monkeypatch.setattr(expediente, "_cerrada", lambda conn: False)
    monkeypatch.setattr(comites, "_segmento", lambda conn, fecha: 4)
    for numero in (1, 2):
        base_gobierno._sql(motor, base_gobierno._VACIAR_EXPEDIENTE, numero)
        base_gobierno._sql(
            motor,
            "UPDATE Organizacion.IntegranteComite SET Calidad = 'Titular', "
            "IdTitular = NULL; DELETE Organizacion.IntegranteComite; "
            "DELETE Organizacion.ComiteIncompatible; "
            "DELETE Organizacion.ComiteGobierno; "
            "DELETE Organizacion.DignidadGobierno; DELETE Organizacion.MiembroGobierno; "
            "DELETE Organizacion.OrganoGobierno; DELETE Auditoria.EventoPendiente",
            numero,
        )
        base_gobierno._sql(
            motor,
            "UPDATE Organizacion.Usuarios SET RolesWorkOS = NULL "
            f"WHERE UsuarioID = {numero}03",
            numero,
        )
    yield
    app.dependency_overrides.clear()


class Api(base_gobierno.Cooperativa):
    def comite(self, tipo: str = "Educacion", estado: int = 201, **otros):
        cuerpo = {"tipo": tipo, "nombre": tipo, "incompatibles": []} | otros
        r = self.post("/comites", estado, **cuerpo)
        return r["idComite"] if estado == 201 else r

    def integra(self, comite: int, estado: int = 201, **otros):
        cuerpo = {
            "funcion": "Legal",
            "calidad": "Titular",
            "desde": "2026-03-10",
            "referenciaResolucion": "RES-1",
        } | otros
        if estado == 201:
            [(tipo,)] = base_gobierno._filas(
                self.motor,
                "SELECT Tipo FROM Organizacion.ComiteGobierno "
                f"WHERE IdComite = {int(comite)}",
                self.numero,
            )
            cuerpo.setdefault("declaracion", base_gobierno.sin_impedimentos(tipo=tipo))
        return self.post(f"/comites/{comite}/integrantes", estado, **cuerpo)

    def comites(self, fecha: str | None = None):
        r = self.pedir("GET", "/comites", params={"fecha": fecha} if fecha else None)
        assert r.status_code == 200, r.text
        return r.json()

    def vocal(self, cliente: int, tipo: str = "ConsejoAdministracion") -> int:
        organo = self.organo(tipo)
        return self.miembro(organo, cliente, "2026-01-10")["miembro"]["idMiembro"]


@pytest.fixture
def una(motor) -> Api:
    return Api(motor)


def _codigos(datos) -> set[str]:
    return {a["codigo"] for a in datos["avisos"]}


def test_alta_consulta_cese_y_anulacion(una):
    una.vocal(6)
    comite = una.comite()
    alta = una.integra(comite, idCliente=6, funcion="Vocal")
    i = alta["integrante"]
    assert i == {
        "idIntegrante": i["idIntegrante"],
        "idComite": comite,
        "nombre": "Persona6 Entidad1",
        "esPersonal": False,
        "funcion": "Vocal",
        "calidad": "Titular",
        "idTitular": None,
        "puesto": None,
        "conVoto": True,
        "desde": "2026-03-10",
        "hasta": "2027-03-10",
        "fechaCese": None,
        "estado": "Vigente",
        "version": 1,
        "expedienteCompleto": None,
    }
    assert "COMPOSICION_INCOMPLETA" in _codigos(alta)
    datos = una.comites()
    assert datos["fecha"] == HOY.isoformat()
    assert datos["comites"] == [
        {
            "idComite": comite,
            "tipo": "Educacion",
            "nombre": "Educacion",
            "aniosPeriodo": 1,
            "incompatibles": [],
            "version": 1,
        }
    ]
    assert [x["idIntegrante"] for x in datos["integrantes"]] == [i["idIntegrante"]]
    assert una.comites("2026-03-09")["integrantes"] == []

    ruta = f"/integrantes/{i['idIntegrante']}"
    motivo = {"motivo": "Renuncia presentada"}
    cese = una.post(f"{ruta}/cese", 200, fechaCese="2026-06-01", version=1, **motivo)
    assert cese["integrante"]["fechaCese"] == "2026-06-01"
    assert cese["integrante"]["version"] == 2
    una.post(f"{ruta}/cese", 409, fechaCese="2026-06-02", version=2, **motivo)
    una.post(f"{ruta}/anulacion", 409, version=1, **motivo)
    assert una.post(f"{ruta}/anulacion", 200, version=2, **motivo) == {
        "idIntegrante": i["idIntegrante"]
    }
    assert una.comites("2026-04-01")["integrantes"] == []


def test_el_cese_en_el_consejo_se_refleja_al_leer_sin_tocar_la_fila(motor, una):
    miembro = una.vocal(6)
    comite = una.comite()
    una.integra(comite, idCliente=6, funcion="Vocal")
    una.post(
        f"/miembros/{miembro}/cese",
        200,
        fechaCese="2026-06-01",
        causa="Renuncia",
        version=1,
    )
    datos = una.comites()
    assert datos["integrantes"][0]["estado"] == "SinCargo"
    assert "SIN_CARGO" in _codigos(datos)
    assert una.comites("2026-05-01")["integrantes"][0]["estado"] == "Vigente"
    assert base_gobierno._filas(
        motor, "SELECT FechaCese, Version FROM Organizacion.IntegranteComite"
    ) == [(None, 1)]
    otro = una.comite("Especial")
    error = una.integra(otro, 409, idCliente=6, funcion="Vocal", desde="2026-07-01")
    assert error["code"] == "REQUIERE_CARGO"


def test_exactamente_cliente_o_usuario(motor, una):
    comite = una.comite("Cumplimiento")
    for cuerpo in ({}, {"idCliente": 6, "idUsuario": 101}):
        assert una.integra(comite, 422, **cuerpo)["code"] == "DATOS_INCOHERENTES"
    assert una.integra(comite, 404, idCliente=999)["code"] == "CLIENTE_NO_ENCONTRADO"
    for usuario in (104, 105, 201):  # de baja, del sistema y de la otra cooperativa
        error = una.integra(comite, 422, idUsuario=usuario)
        assert error["code"] == "USUARIO_NO_DISPONIBLE"
    for cliente, usuario in (("NULL", "NULL"), (6, 101)):
        with pytest.raises(DBAPIError, match="CK_IntegranteComite_Persona"):
            base_gobierno._sql(
                motor,
                "INSERT Organizacion.IntegranteComite (IdComite, IdCliente, IdUsuario, "
                "Funcion, Calidad, Desde, ReferenciaResolucion, RegistradoPor) VALUES "
                f"({comite}, {cliente}, {usuario}, 'Legal', 'Titular', '20260101', "
                "'x', 1)",
            )


def test_personal_enlazado_por_cedula(una):
    elecciones = una.comite("Elecciones", aniosPeriodo=2)
    # El cliente 1 es, por su RUC, la empleada 101
    error = una.integra(elecciones, 409, idCliente=1, funcion="Socio")
    assert error["code"] == "INCOMPATIBLE"
    # Sin cédula no se afirma nada: se admite y se avisa
    alta = una.integra(elecciones, idCliente=3, funcion="Socio")
    assert "EMPLEO_NO_COMPROBADO" in _codigos(alta)
    cumplimiento = una.comite("Cumplimiento")
    una.integra(cumplimiento, idUsuario=101)
    error = una.integra(cumplimiento, 409, idCliente=1, funcion="Comercial")
    assert error["code"] == "PERSONA_YA_INTEGRA"
    control = una.comite("Control")
    error = una.integra(control, 409, idUsuario=102, funcion="AdministradorRiesgos")
    assert error["code"] == "ROL_INCOMPATIBLE"
    una.integra(control, idUsuario=103, funcion="AdministradorRiesgos")
    nombres = {i["nombre"] for i in una.comites()["integrantes"] if i["esPersonal"]}
    assert nombres == {"Empleada Entidad1", "Sin Cedula1"}


def test_la_salida_se_guarda_aunque_seguridad_deje_de_responder(una, directorio):
    comite = una.comite("Cumplimiento")
    i = una.integra(comite, idUsuario=101)["integrante"]
    directorio.caido = True
    cese = una.post(
        f"/integrantes/{i['idIntegrante']}/cese",
        200,
        fechaCese="2026-06-01",
        motivo="Renuncia presentada",
        version=1,
    )
    assert cese["integrante"]["nombre"] is None
    assert cese["integrante"]["fechaCese"] == "2026-06-01"


def test_incompatibles_configurados_y_comite_duplicado(una):
    comite = una.comite("Cumplimiento", incompatibles=["Empleado", "Empleado"])
    assert una.comites()["comites"][0]["incompatibles"] == ["Empleado"]
    assert una.integra(comite, 409, idUsuario=101)["code"] == "INCOMPATIBLE"
    assert una.comite("Cumplimiento", 409)["code"] == "COMITE_DUPLICADO"
    primera, segunda = una.comite("Especial"), una.comite("Especial")
    assert primera != segunda


def test_suplentes_y_anulacion_con_dependientes(una):
    comite = una.comite("Elecciones", aniosPeriodo=2)
    titular = una.integra(comite, idCliente=6, funcion="Socio")["integrante"]
    suplente = {
        "funcion": "Socio",
        "calidad": "Suplente",
        "idTitular": titular["idIntegrante"],
    }
    una.integra(comite, idCliente=7, **suplente)
    una.integra(comite, idCliente=10, **suplente)
    assert una.integra(comite, 409, idCliente=11, **suplente)["code"] == "CUPO_LLENO"
    error = una.post(
        f"/integrantes/{titular['idIntegrante']}/anulacion",
        409,
        motivo="Registrado por error",
        version=1,
    )
    assert error["code"] == "ANULACION_NO_PERMITIDA"


def test_una_cooperativa_no_ve_ni_toca_lo_de_otra(motor, una):
    comite = una.comite("Cumplimiento")
    i = una.integra(comite, idCliente=6)["integrante"]
    otra = Api(motor, 2)
    assert otra.comites()["comites"] == [] and otra.comites()["integrantes"] == []
    assert otra.integra(comite, 404, idCliente=6)["code"] == "COMITE_NO_ENCONTRADO"
    motivo = {"motivo": "Intento desde otra cooperativa", "version": 1}
    ruta = f"/integrantes/{i['idIntegrante']}"
    error = otra.post(f"{ruta}/cese", 404, fechaCese="2026-06-01", **motivo)
    assert error["code"] == "INTEGRANTE_NO_ENCONTRADO"
    otra.post(f"{ruta}/anulacion", 404, **motivo)
    r = otra.pedir("GET", "/personal", params={"q": "Entidad"})
    assert {p["idUsuario"] for p in r.json()} == {201, 202, 206, 207}
    # Y la base lo impide aunque el código fallara
    with pytest.raises(DBAPIError):
        base_gobierno._sql(
            motor,
            "INSERT Organizacion.ComiteGobierno (IdEntidad, Tipo, Nombre, "
            "RegistradoPor) VALUES (1, 'Especial', 'x', 1)",
            2,
        )


@pytest.mark.parametrize("rol", ["SUPERVISOR", "AUDITOR", "ASESOR", "CAJERO"])
def test_solo_admin_escribe_y_busca_personal(motor, rol):
    api = Api(motor, rol=rol)
    lee = rol in ("SUPERVISOR", "AUDITOR")
    assert api.pedir("GET", "/comites").status_code == (200 if lee else 403)
    assert api.pedir("GET", "/personal", params={"q": "Emp"}).status_code == 403
    api.comite("Especial", 403)
    api.integra(1, 403, idCliente=6)
    assert (
        base_gobierno._filas(motor, "SELECT 1 FROM Organizacion.ComiteGobierno") == []
    )


def test_busqueda_de_personal_sin_cedula_ni_cuentas_inactivas(una):
    r = una.pedir("GET", "/personal", params={"q": "Entidad1"})
    # La de baja no aparece; la invitada sí
    assert r.json() == [
        {"idUsuario": 102, "nombre": "Cajera Entidad1"},
        {"idUsuario": 101, "nombre": "Empleada Entidad1"},
        {"idUsuario": 106, "nombre": "Invitada Entidad1"},
        {"idUsuario": 107, "nombre": "Suspendida Entidad1"},
    ]
    assert una.pedir("GET", "/personal", params={"q": "%%"}).json() == []
    for corta in ("a", "  a "):
        assert una.pedir("GET", "/personal", params={"q": corta}).status_code in (
            400,
            422,
        )


def test_sin_seguridad_se_lee_sin_nombre_y_no_se_escribe(una, directorio):
    comite = una.comite("Cumplimiento")
    una.integra(comite, idUsuario=101)
    directorio.caido = True
    [i] = una.comites()["integrantes"]
    assert i["nombre"] is None and i["estado"] == "Vigente"
    for cuerpo in ({"idUsuario": 103}, {"idCliente": 6}):
        error = una.integra(comite, 503, funcion="Comercial", **cuerpo)
        assert error["code"] == "DIRECTORIO_NO_DISPONIBLE"
    r = una.pedir("GET", "/personal", params={"q": "Emp"})
    assert r.status_code == 503
    assert r.json()["traceId"] == r.headers["X-Request-Id"]


def test_la_auditoria_lleva_ids_y_la_traza_sin_datos_personales(motor, una):
    comite = una.comite("Cumplimiento")
    i = una.integra(comite, idCliente=6)["integrante"]
    r = una.pedir(
        "POST",
        f"/integrantes/{i['idIntegrante']}/cese",
        json={"fechaCese": "2026-06-01", "motivo": "Dato reservado", "version": 1},
    )
    assert r.status_code == 200, r.text
    eventos = dict(
        base_gobierno._filas(
            motor, "SELECT CodigoEvento, Contenido FROM Auditoria.EventoPendiente"
        )
    )
    assert set(eventos) == {
        "ORG_COMITE_CREADO",
        "ORG_COMITE_INTEGRANTE_CREADO",
        "ORG_COMITE_INTEGRANTE_CESADO",
    }
    todo = "".join(eventos.values())
    for privado in ("Persona6", "0900000006", "Dato reservado"):
        assert privado not in todo
    cese = json.loads(eventos["ORG_COMITE_INTEGRANTE_CESADO"])
    assert cese["correlacion"] == r.headers["X-Request-Id"]
    assert "0900000006" not in r.text and "Dato reservado" not in r.text


def test_si_la_auditoria_falla_no_queda_el_cambio(motor, una):
    comite = una.comite("Cumplimiento")
    base_gobierno._sql(
        motor, "EXEC sp_rename 'Auditoria.EventoPendiente', 'EventoFuera'"
    )
    try:
        r = una.pedir(
            "POST",
            f"/comites/{comite}/integrantes",
            json={
                "idCliente": 6,
                "funcion": "Legal",
                "calidad": "Titular",
                "desde": "2026-03-10",
                "referenciaResolucion": "RES-1",
            },
        )
        assert r.status_code >= 500
    finally:
        base_gobierno._sql(
            motor, "EXEC sp_rename 'Auditoria.EventoFuera', 'EventoPendiente'"
        )
    assert (
        base_gobierno._filas(motor, "SELECT 1 FROM Organizacion.IntegranteComite") == []
    )


def test_dos_altas_a_la_vez_no_superan_el_cupo(motor, una):
    comite = una.comite("Cumplimiento")
    barrera = Barrier(2)

    def alta(cliente: int) -> int:
        barrera.wait()
        return (
            Api(motor)
            .pedir(
                "POST",
                f"/comites/{comite}/integrantes",
                json={
                    "idCliente": cliente,
                    "funcion": "Legal",
                    "calidad": "Titular",
                    "desde": "2026-03-10",
                    "referenciaResolucion": "RES-1",
                },
            )
            .status_code
        )

    for _ in range(3):
        with ThreadPoolExecutor(2) as hilos:
            assert sorted(hilos.map(alta, (6, 7))) == [201, 409]
        base_gobierno._sql(motor, "DELETE Organizacion.IntegranteComite")


def test_con_el_rol_de_la_aplicacion_funciona_y_no_se_borra(motor):
    api = Api(motor, como=APLICACION)
    comite = api.comite("Cumplimiento", incompatibles=["Gerente"])
    i = api.integra(comite, idCliente=6)["integrante"]
    motivo = {"motivo": "Registrado por error"}
    ruta = f"/integrantes/{i['idIntegrante']}"
    api.post(f"{ruta}/cese", 200, fechaCese="2026-06-01", version=1, **motivo)
    api.post(f"{ruta}/anulacion", 200, version=2, **motivo)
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
    with pytest.raises(DBAPIError, match="58293"):
        base_gobierno._migrar(motor, _COMITES, "down")


# --- Cada rechazo, por la API ----------------------------------------------------------


def _salida(api: Api, i: dict, fecha: str = "2026-06-01") -> None:
    api.post(
        f"/integrantes/{i['idIntegrante']}/cese",
        200,
        fechaCese=fecha,
        motivo="Renuncia presentada",
        version=i["version"],
    )


def _gerente(api: Api, cliente: int, desde: str) -> None:
    api.miembro(api.organo("Gerencia"), cliente, desde, cargo="Gerente")


def test_funcion_titular_cliente_y_periodo_del_comite(una):
    educacion = una.comite()
    error = una.integra(educacion, 422, idCliente=6, funcion="Socio")
    assert error["code"] == "FUNCION_NO_ADMITIDA"
    elecciones = una.comite("Elecciones", aniosPeriodo=2)
    error = una.integra(
        elecciones,
        422,
        idCliente=6,
        funcion="Socio",
        calidad="Suplente",
        idTitular=999,
    )
    assert error["code"] == "TITULAR_REQUERIDO"
    conflictos = una.comite("ResolucionConflictos")
    error = una.integra(conflictos, 422, idUsuario=103, funcion="Socio")
    assert error["code"] == "REQUIERE_CLIENTE"
    error = una.comite("BuenGobierno", 422, aniosPeriodo=3)
    assert error["code"] == "PERIODO_NO_ADMITIDO"


def test_preside_y_secretaria(una):
    control = una.comite("Control")
    una.integra(control, idCliente=6, funcion="OficialCumplimiento")
    cumplimiento = una.comite("Cumplimiento")
    error = una.integra(cumplimiento, 409, idCliente=6, funcion="Secretaria")
    assert error["code"] == "SECRETARIO_INCOMPATIBLE"
    error = una.integra(cumplimiento, 422, idCliente=7, puesto="Presidente")
    assert error["code"] == "PRESIDE_EL_VOCAL"
    una.integra(cumplimiento, idCliente=7, puesto="Secretario")
    error = una.integra(
        cumplimiento, 409, idCliente=9, funcion="Comercial", puesto="Secretario"
    )
    assert error["code"] == "PUESTO_OCUPADO"
    conflictos = una.comite("ResolucionConflictos")
    error = una.integra(conflictos, 422, idCliente=9, puesto="Presidente")
    assert error["detail"] == "Solo puede presidir quien tiene voto."
    una.vocal(10)
    riesgos = una.comite("Riesgos")
    error = una.integra(
        riesgos, 422, idCliente=10, funcion="VocalAdministracion", puesto="Secretario"
    )
    assert error["code"] == "DATOS_INCOHERENTES"


def test_las_fechas_fuera_de_rango_se_rechazan_sin_error_del_servidor(motor, una):
    comite = una.comite("Cumplimiento")
    delegado = {"calidad": "Delegado", "idTitular": 1}
    for cuerpo in (
        {"desde": "0002-01-01"},
        {"desde": "1999-12-31"},
        {"desde": "2026-12-31"},  # futura
        {"desde": "9999-12-31"},
        {"desde": "2026-03-10", "hasta": "2026-03-10"},
        {"desde": "2026-03-10", "hasta": "2030-03-11"} | delegado,
        {"desde": "2026-03-10", "hasta": "9999-12-31"} | delegado,
    ):
        error = una.integra(comite, 422, idCliente=6, **cuerpo)
        assert error["code"] == "FECHAS_INCOHERENTES", cuerpo
    una.integra(comite, idCliente=6, hasta="9999-12-31")
    for fecha in ("0001-01-01", "9999-12-31"):
        una.comites(fecha)
    with pytest.raises(DBAPIError, match="CK_IntegranteComite_Rango"):
        base_gobierno._sql(
            motor,
            "UPDATE Organizacion.IntegranteComite SET Hasta = Desde",
        )


def test_renovar_cierra_la_fila_vencida_y_no_hay_tercer_periodo(motor, una):
    comite = una.comite("ResolucionConflictos")
    primero = una.integra(comite, idCliente=6, desde="2023-01-10")["integrante"]
    assert primero["estado"] == "PeriodoVencido"
    # Vencido, pero sigue ocupando su puesto
    error = una.integra(comite, 409, idCliente=7, desde="2024-01-10")
    assert error["code"] == "SALIDA_PENDIENTE"
    assert error["detail"] == "Registre antes la salida de quien ocupa ese puesto."
    segundo = una.integra(comite, idCliente=6, desde="2024-01-10")["integrante"]
    assert base_gobierno._filas(
        motor,
        "SELECT CONVERT(char(10), FechaCese, 23), MotivoCese, Version "
        "FROM Organizacion.IntegranteComite WHERE IdIntegrante = "
        f"{primero['idIntegrante']}",
    ) == [("2024-01-10", "Renovación del período", 2)]
    eventos = [
        json.loads(c)["cambios"]["despues"]["periodosCerrados"]
        for (c,) in base_gobierno._filas(
            motor,
            "SELECT Contenido FROM Auditoria.EventoPendiente "
            "WHERE CodigoEvento = 'ORG_COMITE_INTEGRANTE_CREADO'",
        )
    ]
    assert sorted(eventos) == [[], [primero["idIntegrante"]]]
    error = una.integra(comite, 409, idCliente=6, desde="2025-01-10")
    assert error["code"] == "REELECCION_NO_PERMITIDA"
    # El rechazo no dejó cerrada la segunda fila
    [vigente] = una.comites()["integrantes"]
    assert vigente["idIntegrante"] == segundo["idIntegrante"]
    assert vigente["fechaCese"] is None


def test_con_la_salida_ya_registrada_no_se_pide_otra(una):
    comite = una.comite("ResolucionConflictos")
    primero = una.integra(comite, idCliente=6, desde="2023-01-10")["integrante"]
    _salida(una, primero)
    error = una.integra(comite, 409, idCliente=7, desde="2024-01-10")
    assert error["code"] == "CUPO_LLENO"


def test_quien_perdio_el_cargo_deja_salida_pendiente(una):
    miembro = una.vocal(6)
    organo = una.ver()["organos"][0]["idOrgano"]
    una.miembro(organo, 7, "2026-01-10")
    comite = una.comite("Cumplimiento")
    funcion = {"funcion": "VocalAdministracion"}
    una.integra(comite, idCliente=6, **funcion)
    assert una.integra(comite, 409, idCliente=7, **funcion)["code"] == "CUPO_LLENO"
    una.post(
        f"/miembros/{miembro}/cese",
        200,
        fechaCese="2026-06-01",
        causa="Renuncia",
        version=1,
    )
    error = una.integra(comite, 409, idCliente=7, **funcion)
    assert error["code"] == "SALIDA_PENDIENTE"


def test_la_invitada_es_personal(una):
    elecciones = una.comite("Elecciones", aniosPeriodo=2)
    error = una.integra(elecciones, 409, idCliente=8, funcion="Socio")
    assert error["code"] == "INCOMPATIBLE"
    alta = una.integra(una.comite("Cumplimiento"), idUsuario=106)
    assert alta["integrante"]["nombre"] == "Invitada Entidad1"


def test_una_fecha_pasada_no_esquiva_los_cargos_de_despues(una):
    _gerente(una, 6, "2026-06-01")
    comite = una.comite("Cumplimiento", incompatibles=["Gerente"])
    assert una.integra(comite, 409, idCliente=6)["code"] == "INCOMPATIBLE"
    # Y antes de serlo no podía integrar como gerente
    buen = una.comite("BuenGobierno")
    error = una.integra(buen, 409, idCliente=6, funcion="Gerente")
    assert error["code"] == "REQUIERE_CARGO"
    una.vocal(7)
    elecciones = una.comite("Elecciones", aniosPeriodo=2)
    error = una.integra(
        elecciones, 409, idCliente=7, funcion="Socio", desde="2025-03-10"
    )
    assert error["code"] == "INCOMPATIBLE"


def test_el_incompatible_sobrevenido_se_avisa(motor, una):
    comite = una.comite("Cumplimiento", incompatibles=["Gerente"])
    cliente = una.integra(comite, idCliente=6)["integrante"]
    control = una.comite("Control")
    riesgos = una.integra(control, idUsuario=103, funcion="AdministradorRiesgos")[
        "integrante"
    ]
    assert "INCOMPATIBLE_SOBREVENIDO" not in _codigos(una.comites())
    _gerente(una, 6, "2026-06-01")
    base_gobierno._sql(
        motor,
        "UPDATE Organizacion.Usuarios SET RolesWorkOS = 'SUPERVISOR' "
        "WHERE UsuarioID = 103",
    )
    avisos = [
        a for a in una.comites()["avisos"] if a["codigo"] == "INCOMPATIBLE_SOBREVENIDO"
    ]
    assert [(a["idIntegrante"], a["parametros"]) for a in avisos] == [
        (cliente["idIntegrante"], {}),
        (riesgos["idIntegrante"], {}),
    ]


def test_el_delegado_sin_titular_queda_sin_cargo(una):
    comite = una.comite("Cumplimiento")
    titular = una.integra(comite, idCliente=6)["integrante"]
    una.integra(
        comite,
        idCliente=7,
        calidad="Delegado",
        idTitular=titular["idIntegrante"],
        hasta="2027-03-10",
    )
    _salida(una, titular)
    [delegado] = una.comites()["integrantes"]
    assert delegado["estado"] == "SinCargo"


@pytest.mark.parametrize("ruta", ["alta", "salida"])
def test_un_cambio_posterior_no_rompe_la_respuesta(motor, una, monkeypatch, ruta):
    comite = una.comite("Cumplimiento")
    i = una.integra(comite, idCliente=6)["integrante"] if ruta == "salida" else None
    original = gobierno._operacion

    @contextmanager
    def con_anulacion(*args):
        with original(*args) as registro:
            yield registro
        # Otro la anula en cuanto se confirma, antes de armar la respuesta
        base_gobierno._sql(
            motor,
            "UPDATE Organizacion.IntegranteComite SET MotivoAnulacion = 'x', "
            "AnuladoPor = 1, FechaAnulacionUTC = SYSUTCDATETIME()",
        )

    monkeypatch.setattr(gobierno, "_operacion", con_anulacion)
    if i is None:
        assert una.integra(comite, idCliente=6)["integrante"]["version"] == 1
    else:
        _salida(una, i)


# --- Segunda ronda ---------------------------------------------------------------------


def _anula(api: Api, i: dict, estado: int = 200, version: int | None = None) -> dict:
    return api.post(
        f"/integrantes/{i['idIntegrante']}/anulacion",
        estado,
        motivo="Registrado por error",
        version=version or i["version"],
    )


def _eventos(motor, codigo: str) -> list[dict]:
    filas = base_gobierno._filas(
        motor,
        "SELECT Contenido FROM Auditoria.EventoPendiente "
        f"WHERE CodigoEvento = '{codigo}'",
    )
    return [json.loads(c) for (c,) in filas]


def test_anular_una_renovacion_reabre_la_fila_y_sus_delegados(motor, una):
    comite = una.comite("Cumplimiento")
    titular = una.integra(comite, idCliente=6, desde="2024-01-10", hasta="2025-01-10")[
        "integrante"
    ]
    una.integra(
        comite,
        idCliente=7,
        calidad="Delegado",
        idTitular=titular["idIntegrante"],
        desde="2024-02-01",
        hasta="2027-02-01",
    )
    renovado = una.integra(comite, idCliente=6, desde="2025-01-10")["integrante"]
    # La fila cerrada deja su propio evento de salida, con antes y después
    [evento] = _eventos(motor, "ORG_COMITE_INTEGRANTE_CESADO")
    assert evento["idObjetivo"] == str(titular["idIntegrante"])
    assert evento["cambios"]["antes"]["fechaCese"] is None
    assert evento["cambios"]["despues"]["fechaCese"] == "2025-01-10"

    _anula(una, renovado)
    filas = {i["idIntegrante"]: i for i in una.comites()["integrantes"]}
    assert renovado["idIntegrante"] not in filas
    assert filas[titular["idIntegrante"]]["fechaCese"] is None
    delegado = next(i for i in filas.values() if i["calidad"] == "Delegado")
    assert delegado["estado"] == "Vigente"
    [anulacion] = _eventos(motor, "ORG_COMITE_INTEGRANTE_ANULADO")
    assert anulacion["cambios"]["despues"]["periodosReabiertos"] == [
        titular["idIntegrante"]
    ]


def test_no_se_anula_la_renovacion_si_la_fila_anterior_ya_no_cabe(motor, una):
    comite = una.comite("Cumplimiento")
    una.integra(comite, idCliente=6, desde="2024-01-10", hasta="2025-01-10")
    renovado = una.integra(comite, idCliente=6, desde="2025-01-10")["integrante"]
    _salida(una, renovado)
    una.integra(comite, idCliente=7, desde="2026-07-01")
    error = _anula(una, renovado, 409, version=2)
    assert error["code"] == "ANULACION_NO_PERMITIDA"
    assert error["detail"] == (
        "El período anterior ya no cabe: anule antes el registro que ocupa su lugar."
    )
    assert _eventos(motor, "ORG_COMITE_INTEGRANTE_ANULADO") == []
    assert len(una.comites("2025-06-01")["integrantes"]) == 1


def test_al_renovar_un_titular_de_elecciones_conserva_sus_dos_suplentes(una):
    comite = una.comite("Elecciones", aniosPeriodo=2)
    comun = {"funcion": "Socio", "desde": "2022-01-10"}
    titular = una.integra(comite, idCliente=6, **comun)["integrante"]
    suplente = comun | {"calidad": "Suplente"}
    for cliente in (7, 9):
        una.integra(
            comite, idCliente=cliente, idTitular=titular["idIntegrante"], **suplente
        )
    alta = una.integra(comite, idCliente=6, funcion="Socio", desde="2024-01-10")
    assert "SUPLENTES_INCOMPLETOS" not in _codigos(alta)
    nuevo = alta["integrante"]["idIntegrante"]
    error = una.integra(
        comite,
        409,
        idCliente=10,
        funcion="Socio",
        calidad="Suplente",
        idTitular=nuevo,
        desde="2024-01-10",
    )
    assert error["code"] == "SALIDA_PENDIENTE"


def test_el_delegado_sigue_si_el_titular_se_renueva_como_usuario(una):
    comite = una.comite("Cumplimiento")
    # El cliente 1 es el usuario 101
    titular = una.integra(comite, idCliente=1, desde="2024-01-10", hasta="2025-01-10")[
        "integrante"
    ]
    una.integra(
        comite,
        idCliente=7,
        calidad="Delegado",
        idTitular=titular["idIntegrante"],
        desde="2024-02-01",
        hasta="2027-02-01",
    )
    una.integra(comite, idUsuario=101, desde="2025-01-10")
    estados = {i["calidad"]: i["estado"] for i in una.comites()["integrantes"]}
    assert estados == {"Titular": "Vigente", "Delegado": "Vigente"}


def test_un_subrogante_que_ya_termino_no_avisa(una):
    comite = una.comite("Cumplimiento", incompatibles=["Gerente"])
    una.integra(comite, idCliente=6)
    subrogante = una.miembro(
        una.organo("Gerencia"), 6, "2026-04-01", cargo="GerenteSubrogante"
    )["miembro"]
    una.post(
        f"/miembros/{subrogante['idMiembro']}/cese",
        200,
        fechaCese="2026-05-01",
        causa="Renuncia",
        version=subrogante["version"],
    )
    assert "INCOMPATIBLE_SOBREVENIDO" in _codigos(una.comites("2026-04-15"))
    assert "INCOMPATIBLE_SOBREVENIDO" not in _codigos(una.comites())


def test_el_dia_del_fin_ya_esta_vencido(una):
    comite = una.comite("Cumplimiento")
    una.integra(comite, idCliente=6, hasta="2026-06-01")
    una.integra(
        comite, idCliente=7, funcion="Comercial", hasta=base_gobierno.HOY.isoformat()
    )
    antes = {i["desde"]: i["estado"] for i in una.comites("2026-05-31")["integrantes"]}
    assert set(antes.values()) == {"Vigente"}
    datos = una.comites("2026-06-01")
    estados = sorted(i["estado"] for i in datos["integrantes"])
    assert estados == ["PeriodoVencido", "Vigente"]
    assert "PERIODO_VENCIDO" in _codigos(datos)
    assert {i["estado"] for i in una.comites()["integrantes"]} == {"PeriodoVencido"}


def test_el_periodo_vencido_sigue_contando_en_la_composicion(una):
    comite = una.comite("Cumplimiento")
    alta = una.integra(comite, idCliente=6, desde="2024-01-10", hasta="2025-01-10")
    faltan = {
        a["parametros"]["funcion"]
        for a in alta["avisos"]
        if a["codigo"] == "COMPOSICION_INCOMPLETA"
    }
    assert "Legal" not in faltan and "Comercial" in faltan


def test_el_personal_inactivo_sin_baja_sigue_siendo_personal(motor, una):
    alta = una.integra(una.comite("Cumplimiento"), idUsuario=107)
    assert alta["integrante"]["nombre"] == "Suspendida Entidad1"
    # Como cliente, por su cédula, es empleada
    base_gobierno._sql(
        motor,
        "UPDATE Clientes.Cliente SET Identificacion = '7000000007' "
        "WHERE IdCliente = 12",
    )
    elecciones = una.comite("Elecciones", aniosPeriodo=2)
    error = una.integra(elecciones, 409, idCliente=12, funcion="Socio")
    assert error["code"] == "INCOMPATIBLE"


def test_la_salida_con_fecha_futura_se_rechaza(una):
    i = una.integra(una.comite("Cumplimiento"), idCliente=6)["integrante"]
    error = una.post(
        f"/integrantes/{i['idIntegrante']}/cese",
        422,
        fechaCese="2026-12-31",
        motivo="Renuncia presentada",
        version=1,
    )
    assert error["code"] == "FECHAS_INCOHERENTES"
