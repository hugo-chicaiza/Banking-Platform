"""Cooperativa A contra datos de B por la API publicada (AIS-I09.1 y I09.2).

Reales: la aplicación (`app.main`), la sesión, la resolución de la entidad, los eventos
del pool que la fijan en cada conexión y el servicio de documentos. Dobles: WorkOS (sesión e
identidad), el controlador SQL y MongoDB. El controlador doble entrega a cada conexión solo las filas
de la entidad que el pool le fijó.

Alcance: prueban que cada petición trabaja en la entidad de su sesión, también con ids
de la otra. No prueban las políticas de fila de SQL Server: eso es `scripts/probar_fuga`.
"""

import re
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Self
from uuid import UUID

import httpx
import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy.pool import QueuePool

from app.core.api.rate_limit import contador
from app.core.csv import exportacion as csv
from app.core.database import db, entidad, mongo
from app.core.documentos import ServicioDocumentos
from app.core.documentos.almacen import AlmacenMemoria
from app.core.security import auth
from app.core.security.auth import usuario_actual
from app.core.security.permisos import PERMISOS
from app.main import app
from app.modules.aprobaciones import identidad
from app.modules.auditoria import repository as auditoria_repo
from app.modules.auditoria import service as auditoria_service
from app.modules.auth import agencias, agencias_repository
from app.modules.clientes import archivos
from app.modules.contabilidad import exportacion_libros, exportacion_libros_api
from app.modules.reportes import definicion
from app.modules.reportes import repository as reportes_repo
from app.modules.reportes import service as reportes_service
from app.modules.transacciones import comprobantes
from scripts.peticiones_openapi import peticion
from tests.unit.test_inventario_rutas import _inventario, _rutas

A, B = 1, 2
ORGANIZACIONES = {A: "org_prueba_a", B: "org_prueba_b"}
# Todo coincide entre A y B salvo la entidad; los ids propios permiten pedir lo ajeno
IDS = {A: 11, B: 22}
NOMBRE = {A: "SOCIOALFA", B: "SOCIOBETA"}
IDENTIFICACION = "1710034065"
AGENCIA = "001"
USUARIO_INTERNO = 1
PDF = {e: b"%PDF-1.4\n% documento de " + NOMBRE[e].encode() + b"\n%%EOF\n" for e in IDS}
CLAVE_DOCUMENTOS = b"\x07" * 32
AHORA = datetime(2026, 12, 1, 12)
HOY = AHORA.date()


# --- Controlador SQL doble -------------------------------------------------------------


@dataclass
class Sentencia:
    entidad: int | None
    sql: str
    params: dict[str, Any]


class _Cursor:
    def __init__(self, conexion: "_Dbapi") -> None:
        self.conexion = conexion

    def execute(self, sql: str, params: tuple = ()) -> None:
        # Solo lo que emiten los eventos reales del pool
        assert "sp_set_session_context" in sql, sql
        self.conexion.entidad = params[0] if params else None

    def close(self) -> None:
        pass


class _Dbapi:
    def __init__(self) -> None:
        self.entidad: int | None = None
        self.timeout = 0

    def cursor(self) -> _Cursor:
        return _Cursor(self)

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        pass

    def close(self) -> None:
        pass


# Consulta de acceso_personal que comprueba cada sesión
_VIGENCIA = "SELECT RolesWorkOS,CASE WHEN BloqueoPersonalHasta>SYSUTCDATETIME()"


class _Resultado:
    def __init__(self, filas: list[dict[str, Any]]) -> None:
        self.filas = filas
        self.rowcount = len(filas)

    def mappings(self) -> "_Resultado":
        return self

    def __iter__(self) -> Iterator[dict[str, Any]]:
        return iter(self.filas)

    def all(self) -> list[dict[str, Any]]:
        return self.filas

    fetchall = all

    def first(self) -> dict[str, Any] | None:
        return self.filas[0] if self.filas else None

    one_or_none = fetchone = first

    def one(self) -> dict[str, Any]:
        return self.filas[0]

    def scalar(self) -> Any:
        return next(iter(self.filas[0].values())) if self.filas else None

    scalar_one_or_none = scalar

    def scalar_one(self) -> Any:
        return next(iter(self.filas[0].values()))

    def scalars(self) -> "_Resultado":
        return _Resultado([next(iter(f.values())) for f in self.filas])


class _Conexion:
    def __init__(self, motor: "_Motor") -> None:
        self.motor = motor
        self.connection = motor.pool.connect()
        self.dialect = SimpleNamespace(name="mssql")
        self._transacciones = 0

    def execute(self, sentencia: Any, params: Any = None) -> _Resultado:
        actual = self.connection.dbapi_connection.entidad  # type: ignore[union-attr]
        datos = dict(params) if isinstance(params, dict) else {}
        self.motor.sentencias.append(Sentencia(actual, str(sentencia), datos))
        # Sin entidad no se ve ni se escribe nada, como con las políticas de fila
        if actual is None:
            return _Resultado([])
        return _Resultado(filas_de(actual, str(sentencia), sentencia, datos))

    def scalar(self, sentencia: Any, params: Any = None) -> Any:
        return self.execute(sentencia, params).scalar()

    def scalars(self, sentencia: Any, params: Any = None) -> _Resultado:
        return self.execute(sentencia, params).scalars()

    @contextmanager
    def begin(self) -> Iterator["_Conexion"]:
        self._transacciones += 1
        try:
            yield self
        finally:
            self._transacciones -= 1

    begin_nested = begin

    def commit(self) -> None:
        pass

    rollback = commit

    def in_transaction(self) -> bool:
        return self._transacciones > 0

    def execution_options(self, **_: Any) -> "_Conexion":
        return self

    @property
    def info(self) -> Any:
        return self.connection.info

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


class _Motor:
    def __init__(self) -> None:
        self.pool = QueuePool(_Dbapi, reset_on_return=None)  # type: ignore[arg-type]
        self.sentencias: list[Sentencia] = []

    def connect(self) -> _Conexion:
        return _Conexion(self)

    def execution_options(self, **_: Any) -> "_Motor":
        return self

    @contextmanager
    def begin(self) -> Iterator[_Conexion]:
        with self.connect() as conn:
            yield conn


# --- Filas de cada entidad -------------------------------------------------------------


def _clave_documento(e: int) -> str:
    return f"{e:032x}"


def _cliente(e: int) -> dict[str, Any]:
    return {
        "id_cliente": IDS[e],
        "identificacion": IDENTIFICACION,
        "tipo_documento": "C",
        "tipo_cliente": "Natural",
        "nombres": NOMBRE[e],
        "apellidos": "PRUEBA",
        "razon_social": None,
        "nombre_comercial": None,
        "id_actividad_economica": None,
        "fecha_nacimiento": date(1990, 1, 1),
        "fecha_constitucion": None,
        "genero": None,
        "estado_civil": None,
        "codigo_pais_nacionalidad": "EC",
        "telefono_convencional": None,
        "telefono_celular": "0999999999",
        "email": None,
        "consentimiento_datos": True,
        "fecha_consentimiento": AHORA,
        "estado": "Activo",
        "motivo_estado": None,
        "fecha_registro": AHORA,
        "creado_por": USUARIO_INTERNO,
        "email_verificado": False,
        "fecha_email_verificado": None,
        "id_agencia_registro": AGENCIA,
        "total": 1,
    }


def _evento(e: int) -> dict[str, Any]:
    return {
        "AuditoriaID": IDS[e],
        "IdEvento": None,
        "CodigoEvento": "CLI_PRUEBA",
        "Modulo": "Clientes",
        "Severidad": "Info",
        "FechaHoraUTC": AHORA,
        "FechaHora": None,
        "UsuarioID": USUARIO_INTERNO,
        "NombreUsuario": "Operador",
        "IdAgencia": AGENCIA,
        "Canal": "Web",
        "DireccionIP": "127.0.0.1",
        "Resultado": "Exitoso",
        "TipoObjetivo": None,
        "IdObjetivo": str(IDS[e]),
        "IdCorrelacion": None,
        "Descripcion": f"evento de {NOMBRE[e]}",
        "FormatoAnterior": 0,
        "Cambios": None,
    }


def filas_de(
    e: int, sql: str, sentencia: Any, p: dict[str, Any]
) -> list[dict[str, Any]]:
    """Lo que la entidad `e` puede ver. Lo que no reconoce no devuelve filas."""
    propio = IDS[e]
    # Calendario: sin él, las rutas que fechan su operación se quedan en un 500
    if sql.lstrip().startswith("SELECT Contabilidad.fn_IdFechaContable("):
        return [{"id_fecha_contable": 1}]
    if "WHERE IdFechaContable = :id_fecha_contable" in sql:
        return [
            {
                "id_fecha_contable": 1,
                "fecha": HOY,
                "es_dia_contable": True,
                "es_feriado": False,
                "es_fin_de_semana": False,
                "hora_corte": None,
            }
        ]
    if "FROM Seguridad.TransaccionesInterfaz" in sql and p.get("codigo") in {
        "SEG-DIRECTORIO",
        "SEG-MFA-EXCEPCION",
    }:
        return [
            {
                "BaseObjetivo": "seguridad",
                "PermisoAprobacion": "seg:directorio:aprobar"
                if p["codigo"] == "SEG-DIRECTORIO"
                else "seg:mfa:aprobar",
                "RolesEjecucion": '["ADMIN"]',
            }
        ]
    if "SELECT * FROM Parametros.Parametro WHERE Clave" in sql and p.get("clave") in {
        "SEG_DESUSO_DIAS",
        "SEG_INTENTOS_MAX",
        "SEG_BLOQUEO_MIN",
        "SES_INACTIVIDAD_MIN",
    }:
        return [
            {
                "IdParametro": 88001,
                "Estado": "A",
                "TipoDato": "Entero",
                "Clave": p["clave"],
            }
        ]
    if (
        "SELECT TOP(1) IdParametroValor,Valor FROM Parametros.ParametroValor" in sql
        and p.get("id") == 88001
    ):
        return []
    if _VIGENCIA in sql:
        if p.get("e") == e and p.get("k") == "user_prueba":
            return [{"RolesWorkOS": ",".join(_ROLES_PRUEBA), "BloqueadoHasta": None}]
        return []
    if "UsuarioID,Estado,Nombres,Apellidos,RolesWorkOS" in sql:
        return [
            {
                "UsuarioID": USUARIO_INTERNO,
                "Estado": "Activo",
                "Nombres": "Operador",
                "Apellidos": "Prueba",
                "RolesWorkOS": ",".join(_ROLES_PRUEBA),
            }
        ]
    if sentencia is agencias_repository._ASIGNACIONES:
        return [{"IdAgencia": AGENCIA}]
    if sql in {
        "SELECT OBJECT_ID(N'Parametros.CampoAdicional',N'U')",
        "SELECT OBJECT_ID(N'Parametros.Etiqueta',N'U')",
        "SELECT OBJECT_ID(N'Parametros.Ayuda',N'U')",
    }:
        return [{"objeto": 1}]
    if "SELECT TOP (1) Texto FROM Parametros.Etiqueta" in sql:
        return [{"texto": f"Socio {NOMBRE[e]}"}] if p["entidad"] == e else []
    if sentencia is comprobantes.comprobante_verificacion._DISPONIBLE:
        return [{"disponible": 1}]
    if sentencia is comprobantes.comprobante_verificacion._HUELLA:
        return (
            [{"huella": bytes.fromhex("42" * 32)}]
            if p["codigo"] == f"{propio:032X}"
            else []
        )
    if sentencia is comprobantes.comprobante_verificacion._COPIA_EMITIDA:
        return [{"idImpresion": propio}] if p["id"] == propio else []
    if sentencia is comprobantes.diseno_comprobante._EXISTE:
        return [{"objeto": 1}]
    if sentencia is comprobantes.diseno_comprobante._LEER:
        return []
    if "INSERT Parametros.CampoAdicional" in sql and p["entidad"] == e:
        return [{"IdCampo": propio}]
    if "INSERT Catalogo.DefinicionEntidad" in sql and p["entidad"] == e:
        return [{"IdCatalogo": propio}]
    if sql == "SELECT 1 FROM Canal.Canal WHERE IdCanal=:canal AND Estado='A'":
        return [{"existe": 1}]
    if "WITH Filtrados AS" in sql and "FROM Clientes.Cliente" in sql:
        coincide = p["id_cliente"] in (None, propio) and (
            p["nombre_inicio"] is None
            or NOMBRE[e].startswith(p["nombre_inicio"].rstrip("%"))
        )
        return [_cliente(e)] if coincide else []
    if "igual.nacimiento" in sql:
        return [_cliente(e) | {"nacimiento": 1, "telefono": 0, "correo": 0}]
    if "SELECT Estado AS estado FROM Clientes.Cliente" in sql:
        return [{"estado": "Activo"}] if p["cliente"] == propio else []
    if "FROM Clientes.ClienteArchivo" in sql and "IdArchivo=:archivo" in sql:
        if (p["cliente"], p["archivo"]) != (propio, propio * 10):
            return []
        return [
            {
                "idArchivo": propio * 10,
                "nombreOriginal": "respaldo.pdf",
                "tipoContenido": "application/pdf",
                "estadoAnalisis": "Limpio",
                "clave": _clave_documento(e),
                "hash": sha256(PDF[e]).digest(),
            }
        ]
    if sentencia is auditoria_repo._CONTAR_BUSQUEDA:
        return [{"total": 1}]
    if sentencia is auditoria_repo._PAGINA_BUSQUEDA:
        return [_evento(e)]
    if sentencia is auditoria_repo._EVENTO and p["id"] == propio:
        return [_evento(e)]
    if "FROM Transacciones.Transaccion AS t" in sql:
        if (p["id"], p["agencia"], p["actor"]) != (propio, AGENCIA, USUARIO_INTERNO):
            return []
        return [
            {
                "NumeroComprobante": f"COMP-{NOMBRE[e]}",
                "TipoOperacion": "Normal",
                "CreadoPor": USUARIO_INTERNO,
                "Reimpresion": 0,
                "Estado": "Completada",
                "Persona": NOMBRE[e],
                "RolPersona": "Titular",
            }
        ]
    if "lin.IdMovimientoContable" in sql:
        return [
            {
                "fecha_asiento": HOY,
                "numero_asiento": f"AS-{NOMBRE[e]}",
                "origen": "MANUAL",
                "estado": "CONTABILIZADO",
                "concepto": "Prueba",
                "codigo_cuenta": "1101",
                "nombre_cuenta": "Caja",
                "id_agencia": AGENCIA,
                "tipo_movimiento": "DEBITO",
                "monto": Decimal("10.00"),
            }
        ]
    if "FROM Reportes.Definicion" in sql and p.get("codigo") == "PRUEBAAB":
        return [
            {
                "Codigo": "PRUEBAAB",
                "Nombre": "Reporte de prueba",
                "Modulo": "Clientes",
                "Roles": "ADMIN",
                "RangoMaximoDias": 30,
                "FilasMaximas": 100,
                "Formatos": "CSV",
                "Estado": "A",
            }
        ]
    if "FROM Clientes.TablaPrueba" in sql:
        return [{"Nombre": NOMBRE[e]}]
    if "Sistema.Tarea" in sql and "PermiteManual" in sql and "codigo" in p:
        return [
            {
                "Codigo": p["codigo"],
                "Descripcion": "Prueba",
                "Modulo": "Sistema",
                "Programacion": "Diaria",
                "Estado": "A",
                "PermiteManual": True,
                "VentanaEsperadaMin": 60,
                "HorarioHora": None,
                "HorarioIntervaloSeg": None,
            }
        ]
    if "FROM Sistema.TareaEjecucion" in sql and "COUNT(*)" in sql:
        return [{"total": 1}]
    if "FROM Sistema.TareaEjecucion" in sql:
        return [
            {
                "IdEjecucion": propio,
                "Codigo": p.get("codigo", "X"),
                "InicioUTC": AHORA,
                "FinUTC": AHORA,
                "Resultado": "Exitoso",
                "Procesados": 1,
                "Modificados": 0,
                "EjecutadaPor": NOMBRE[e],
                "Motivo": None,
                "CodigoError": None,
            }
        ]
    if "sp_getapplock" in sql:
        return [{"resultado": 0}]
    if "OUTPUT inserted.IdEjecucion" in sql:
        return [{"IdEjecucion": propio}]
    if "OBJECT_ID(N'Parametros.Serie" in sql:
        return [{"objeto": 1}]
    if "FROM Parametros.SerieIndice WHERE Codigo = :codigo" in sql:
        suya = p["codigo"] == NOMBRE[e]
        return [{"id_serie": propio, "unidad": "PORCENTAJE"}] if suya else []
    if "COUNT(DISTINCT Fecha)" in sql and "FROM Parametros.SerieIndiceValor" in sql:
        return [{"total": int(p["serie"] == propio)}]
    # Listados sin filas propias en este doble: el total es cero
    if sql.lstrip().upper().startswith(("SELECT COUNT(*)", "SELECT COUNT_BIG(*)")):
        return [{"total": 0}]
    return []


# --- Aplicación con las dos cooperativas -----------------------------------------------


_ROLES_PRUEBA = auth.ROLES


class _Sesion:
    """WorkOS: la cookie es la organización; roles y permisos, todos."""

    def __init__(self, organizacion: str) -> None:
        self.organizacion = organizacion

    def authenticate(self) -> SimpleNamespace:
        return SimpleNamespace(
            user=SimpleNamespace(
                id="user_prueba",
                first_name="Operador",
                last_name="Prueba",
                email="prueba@example.com",
            ),
            session_id=f"sesion_{self.organizacion}",
            organization_id=self.organizacion,
            roles=list(_ROLES_PRUEBA),
            role=None,
            permissions=[
                *PERMISOS,
                csv.PERMISO_EXPORTAR,
                "cuentas-ver-numero",
                "trx-reversar",
                "seg:directorio:solicitar",
                "seg:directorio:sincronizar",
                "seg:mfa:solicitar",
            ],
        )


class _Identidad:
    """WorkOS para la revalidación de la identidad: membresía activa con todos los
    roles, solo en una organización de las dos cooperativas."""

    def __init__(self) -> None:
        self.user_management = self.authorization = self

    def list_organization_memberships(
        self, *, organization_id: str, **_: Any
    ) -> list[SimpleNamespace]:
        assert organization_id == ORGANIZACIONES[entidad.id_actual()]
        roles = [{"slug": rol} for rol in _ROLES_PRUEBA]
        return [SimpleNamespace(roles=roles, role=None)]

    def get_organization_role(self, *_: Any) -> SimpleNamespace:
        return SimpleNamespace(
            permissions=[
                *PERMISOS,
                csv.PERMISO_EXPORTAR,
                "cuentas-ver-numero",
                "trx-reversar",
                "seg:directorio:solicitar",
                "seg:directorio:sincronizar",
                "seg:mfa:solicitar",
            ]
        )


def _cookie_de_prueba(request: Request) -> str | None:
    return request.headers.get("X-Organizacion-Prueba")


def _sin_red(*_: Any, **__: Any) -> Any:
    raise httpx.ConnectError("sin red en pruebas")


@pytest.fixture
def motor(monkeypatch) -> Iterator[_Motor]:
    doble = _Motor()
    registro = [entidad.Entidad(e, ORGANIZACIONES[e]) for e in (A, B)]
    monkeypatch.setattr(entidad, "_leer_registro", lambda: registro)
    entidad.reiniciar_registro()
    monkeypatch.setattr(
        db, "get_settings", lambda: SimpleNamespace(odbc_connection_string=str)
    )
    monkeypatch.setattr(db, "create_engine", lambda *_, **__: doble)
    # Ninguna ruta del barrido sale a la red: ni WorkOS ni MongoDB reales
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", _sin_red)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", _sin_red)
    monkeypatch.setattr(mongo, "_cliente", _sin_red)
    instalar = db.instalar_contexto
    monkeypatch.setattr(db, "instalar_contexto", lambda m: instalar(m.pool))
    despacho = db.tras_confirmar.instalar
    monkeypatch.setattr(db.tras_confirmar, "instalar", lambda m: despacho(m.pool))
    db.get_engine.cache_clear()

    cargar = SimpleNamespace(
        load_sealed_session=lambda sealed_session, cookie_password: _Sesion(
            sealed_session
        )
    )
    monkeypatch.setattr(
        auth, "get_workos", lambda: SimpleNamespace(user_management=cargar)
    )
    from time import time

    from app.modules.auth import personal

    # El doble de WorkOS entrega los mismos datos de la cookie ya validada.
    monkeypatch.setattr(
        personal,
        "_token",
        lambda org: {
            "sid": f"sesion_{org}",
            "org_id": org,
            "sub": "user_prueba",
            "auth_time": int(time()),
            "client_id": personal.get_settings().workos_client_id,
        },
    )
    monkeypatch.setattr(identidad, "get_workos", _Identidad)
    monkeypatch.setattr(auth, "get_cookie_password", lambda: "x")
    monkeypatch.setattr(auth, "_no_revocada", lambda valida: valida)
    monkeypatch.setattr(auth, "verificar_origen", lambda _: None)
    monkeypatch.setattr(auth, "_id_interno_db", lambda *_, **__: USUARIO_INTERNO)
    monkeypatch.setattr(auth, "_agencia_operativa_db", lambda *_: AGENCIA)
    monkeypatch.setattr(auth, "_agencias_permitidas_db", lambda *_: (AGENCIA,))
    monkeypatch.setitem(app.dependency_overrides, auth._cookie, _cookie_de_prueba)
    yield doble
    db.get_engine.cache_clear()
    entidad.reiniciar_registro()


@pytest.fixture
def almacen(monkeypatch) -> AlmacenMemoria:
    """El servicio de documentos real sobre un almacén en memoria con los dos."""
    memoria = AlmacenMemoria()

    def servicio(id_entidad: int | None = None) -> ServicioDocumentos:
        return ServicioDocumentos(
            memoria, CLAVE_DOCUMENTOS, 10_000, id_entidad or entidad.id_actual()
        )

    for e in (A, B):
        servicio(e).guardar(
            PDF[e],
            origen="clientes",
            generado_por_sistema=True,
            clave_reservada=UUID(_clave_documento(e)),
        )
    monkeypatch.setattr(archivos, "obtener_servicio", servicio)
    return memoria


def pedir(
    e: int, metodo: str, ruta: str, headers: dict[str, str] | None = None, **kwargs: Any
) -> Any:
    cliente = TestClient(
        app, base_url="https://testserver", raise_server_exceptions=False
    )
    return cliente.request(
        metodo,
        f"/api/v1{ruta}",
        headers={**(headers or {}), "X-Organizacion-Prueba": ORGANIZACIONES[e]},
        **kwargs,
    )


def solo_en(motor: _Motor, e: int) -> None:
    """Toda sentencia de la petición corrió en la entidad de su sesión."""
    assert motor.sentencias, "la petición no llegó a SQL"
    ajenas = [s.sql[:80] for s in motor.sentencias if s.entidad != e]
    assert not ajenas, f"fuera de la entidad {e}: {ajenas}"


def sin_rastro_de_b(respuesta: Any) -> None:
    assert NOMBRE[B].encode() not in respuesta.content


# --- Documentos ------------------------------------------------------------------------


def _ruta_documento(e: int) -> str:
    return f"/clientes/{IDS[e]}/archivos/{IDS[e] * 10}/contenido"


def test_documento_de_b_no_se_descarga_desde_a(motor, almacen):
    respuesta = pedir(A, "GET", _ruta_documento(B))
    assert respuesta.status_code == 404
    sin_rastro_de_b(respuesta)
    solo_en(motor, A)
    # Control: su dueña sí lo descarga
    propio = pedir(B, "GET", _ruta_documento(B))
    assert propio.status_code == 200
    assert propio.content == PDF[B]


def test_el_almacen_no_entrega_el_documento_de_b_aunque_sql_diera_su_clave(
    motor, almacen, monkeypatch
):
    """Segunda barrera, propia de la aplicación: el almacén filtra por entidad."""
    fila = filas_de(
        B,
        "FROM Clientes.ClienteArchivo WHERE IdArchivo=:archivo",
        None,
        {"cliente": IDS[B], "archivo": IDS[B] * 10},
    )[0]
    monkeypatch.setattr(archivos, "_archivo", lambda *_: fila)
    respuesta = pedir(A, "GET", _ruta_documento(A))
    assert respuesta.status_code == 404
    sin_rastro_de_b(respuesta)


def test_a_no_sube_un_archivo_a_un_socio_de_b(motor, almacen):
    antes = dict(almacen.documentos)
    respuesta = pedir(
        A,
        "POST",
        f"/clientes/{IDS[B]}/archivos",
        data={"claseDocumento": "OTRO"},
        files={"archivo": ("nuevo.pdf", PDF[A], "application/pdf")},
    )
    assert respuesta.status_code == 404
    assert almacen.documentos == antes
    assert not [s for s in motor.sentencias if "INSERT" in s.sql.upper()]
    solo_en(motor, A)


# --- Socios y bitácora (consulta desde una cooperativa) --------------------------------


def test_la_busqueda_de_socios_de_b_no_trae_los_de_a(motor):
    consulta = {"identificacion": IDENTIFICACION}
    desde_b = pedir(B, "POST", "/clientes/busqueda", json=consulta)
    assert desde_b.status_code == 200, desde_b.text
    assert [c["idCliente"] for c in desde_b.json()["items"]] == [IDS[B]]
    assert NOMBRE[A] not in desde_b.text
    solo_en(motor, B)
    por_nombre = pedir(B, "POST", "/clientes/busqueda", json={"nombre": NOMBRE[A]})
    assert por_nombre.status_code == 200, por_nombre.text
    assert por_nombre.json()["items"] == []


def _parecidos(e: int) -> dict[str, str]:
    return {
        "nombres": NOMBRE[e],
        "apellidos": "PRUEBA",
        "fechaNacimiento": "1990-01-01",
    }


def test_el_aviso_de_parecidos_solo_mira_las_fichas_propias(motor):
    ruta = "/clientes/validaciones/parecidos"
    propia = pedir(B, "POST", ruta, json=_parecidos(B))
    assert [f["idCliente"] for f in propia.json()["fichas"]] == [IDS[B]]
    assert IDENTIFICACION not in propia.text
    ajena = pedir(A, "POST", ruta, json=_parecidos(B))
    assert (ajena.status_code, ajena.json()) == (200, {"fichas": []})


def test_a_no_abre_la_ficha_de_un_socio_de_b(motor):
    respuesta = pedir(A, "GET", f"/clientes/{IDS[B]}")
    assert respuesta.status_code == 404
    sin_rastro_de_b(respuesta)
    solo_en(motor, A)
    assert pedir(B, "GET", f"/clientes/{IDS[B]}").status_code == 200


def test_exportar_socios_solo_trae_los_propios(motor):
    respuesta = pedir(
        A, "POST", "/clientes/busqueda/exportacion", json={"estado": "Activo"}
    )
    assert respuesta.status_code == 200, respuesta.text
    assert NOMBRE[A] in respuesta.text
    sin_rastro_de_b(respuesta)
    solo_en(motor, A)


@pytest.fixture
def bitacora(monkeypatch) -> None:
    monkeypatch.setattr(auditoria_service.general, "valor", lambda *_: 31)


RANGO = {"desde": HOY.isoformat(), "hasta": HOY.isoformat()}


@pytest.mark.parametrize(
    ("ruta", "cuerpo"),
    [
        ("/auditoria/eventos/busqueda", RANGO),
        ("/auditoria/eventos/exportacion", {**RANGO, "formato": "csv"}),
    ],
)
def test_la_bitacora_consultada_desde_b_no_trae_la_de_a(motor, bitacora, ruta, cuerpo):
    respuesta = pedir(B, "POST", ruta, json=cuerpo)
    assert respuesta.status_code == 200, respuesta.text
    assert f"evento de {NOMBRE[B]}" in respuesta.text
    assert NOMBRE[A] not in respuesta.text
    solo_en(motor, B)


def test_b_no_abre_un_evento_de_a(motor, bitacora):
    respuesta = pedir(B, "GET", f"/auditoria/eventos/{IDS[A]}")
    assert respuesta.status_code == 404
    assert NOMBRE[A] not in respuesta.text
    solo_en(motor, B)
    assert pedir(B, "GET", f"/auditoria/eventos/{IDS[B]}").status_code == 200


# --- Series de tasas e índices ----------------------------------------------------------


def test_la_serie_de_b_no_se_consulta_desde_a(motor):
    camino = f"/parametros/series-indices/{NOMBRE[B]}/valores"
    respuesta = pedir(A, "GET", camino)
    assert respuesta.status_code == 404, respuesta.text
    assert respuesta.json()["code"] == "SERIE_NO_ENCONTRADA"
    solo_en(motor, A)
    # Control: su dueña sí la consulta
    propia = pedir(B, "GET", camino)
    assert propia.status_code == 200, propia.text
    assert propia.json()["total"] == 1


# --- Comprobantes, reportes y exportaciones --------------------------------------------


@pytest.fixture
def recibo(monkeypatch) -> None:
    """Sin auditoría ni consultas del detalle: queda la búsqueda de la transacción."""

    @contextmanager
    def auditar(*_: Any):
        yield SimpleNamespace(confirmar=lambda _: None, id_registro=None)

    monkeypatch.setattr(comprobantes, "auditar", auditar)
    monkeypatch.setattr(comprobantes, "institucion_actual", lambda _: None)
    monkeypatch.setattr(comprobantes, "_nombre_cajero", lambda *_: "Operador")
    monkeypatch.setattr(
        comprobantes, "_lineas", lambda _c, fila, *_: [("Socio", fila["Persona"])]
    )
    monkeypatch.setattr(
        comprobantes,
        "generar_recibo",
        lambda _i, lineas, *_, rotulo_persona, diseno: (
            b"%PDF " + repr((lineas, rotulo_persona)).encode()
        ),
    )


def test_el_comprobante_de_b_no_se_imprime_desde_a(motor, recibo):
    def impresiones() -> list[Sentencia]:
        return [
            s
            for s in motor.sentencias
            if s.sql.lstrip().startswith("INSERT Transacciones.ComprobanteImpresion")
        ]

    respuesta = pedir(A, "GET", f"/transacciones/{IDS[B]}/comprobante")
    assert respuesta.status_code == 404, respuesta.text
    sin_rastro_de_b(respuesta)
    assert impresiones() == []
    solo_en(motor, A)
    propio = pedir(B, "GET", f"/transacciones/{IDS[B]}/comprobante")
    assert propio.status_code == 200, propio.text
    assert f"Socio {NOMBRE[B]}".encode() in propio.content
    assert NOMBRE[A].encode() not in propio.content
    assert [s.entidad for s in impresiones()] == [B]


def test_un_reporte_exportado_por_a_solo_trae_lo_suyo(motor, monkeypatch):
    reporte = definicion.Definicion(
        codigo="PRUEBAAB",
        base="cooperativa",
        sql="SELECT Nombre FROM Clientes.TablaPrueba",
        columnas=(definicion.Columna("Nombre", "Nombre", "texto"),),
        filtros=(),
        orden=("Nombre",),
    )
    monkeypatch.setitem(definicion._REGISTRO, reporte.codigo, reporte)
    monkeypatch.setattr(reportes_service.general, "valor", lambda *_: 100)
    monkeypatch.setattr(reportes_repo, "sesion_sql_acotada", nullcontext)
    respuesta = pedir(
        A,
        "POST",
        "/reportes/PRUEBAAB/exportacion",
        params={"formato": "CSV"},
        json={"filtros": {}},
    )
    assert respuesta.status_code == 200, respuesta.text
    assert NOMBRE[A] in respuesta.text
    sin_rastro_de_b(respuesta)
    solo_en(motor, A)


def test_el_libro_diario_exportado_por_a_solo_trae_lo_suyo(motor, monkeypatch):
    monkeypatch.setattr(exportacion_libros.general, "valor", lambda *_: 100)
    # El alcance por agencia del usuario no es lo que se prueba aquí
    monkeypatch.setattr(
        exportacion_libros_api, "agencia_consulta_asientos", lambda *_: AGENCIA
    )
    respuesta = pedir(
        A,
        "GET",
        "/contabilidad/asientos/export",
        params={"formato": "csv", "fecha": HOY.isoformat()},
    )
    assert respuesta.status_code == 200, respuesta.text
    assert f"AS-{NOMBRE[A]}" in respuesta.text
    sin_rastro_de_b(respuesta)
    solo_en(motor, A)


# --- Tareas ----------------------------------------------------------------------------


def test_el_historial_de_tareas_de_a_no_trae_ejecuciones_de_b(motor):
    respuesta = pedir(A, "GET", "/sistema/tareas/SES_CIERRE_VENCIDAS/ejecuciones")
    assert respuesta.status_code == 200, respuesta.text
    assert [i["ejecutadaPor"] for i in respuesta.json()["items"]] == [NOMBRE[A]]
    sin_rastro_de_b(respuesta)
    solo_en(motor, A)


@pytest.mark.parametrize("e", [A, B])
def test_una_tarea_manual_corre_en_la_entidad_de_quien_la_pide(motor, monkeypatch, e):
    from app.core.tareas import registro
    from app.core.tareas.ejecutor import Conteo, Tarea

    vistas: list[int | None] = []

    def tarea() -> Conteo:
        with db.get_engine("cooperativa").connect() as conn:
            vistas.append(conn.connection.dbapi_connection.entidad)  # type: ignore[union-attr]
        return Conteo(procesados=1)

    codigo = "SES_CIERRE_VENCIDAS"
    monkeypatch.setitem(registro.TAREAS, codigo, Tarea(codigo, tarea))
    respuesta = pedir(
        e, "POST", f"/sistema/tareas/{codigo}/ejecuciones", json={"motivo": "Prueba"}
    )
    assert respuesta.status_code == 200, respuesta.text
    assert vistas == [e]
    solo_en(motor, e)


# --- Barrido de todas las rutas --------------------------------------------------------

# Rutas `entidad` que el barrido no ejerce, anotadas a mano
_SIN_EJERCER = Path(__file__).with_name("rutas_sin_ejercer.txt")
_ACUMULADO_RETIROS = "GET /api/v1/parametros/limites-operacion/acumulado"


def _sin_ejercer() -> set[str]:
    lineas = _SIN_EJERCER.read_text(encoding="utf-8").splitlines()
    return {linea for linea in lineas if linea and not linea.startswith("#")}


def _cuenta_como_ejercida(motor: _Motor, respuesta: Any) -> bool:
    """Llegó a SQL y no terminó en un rechazo de validación ni en un error 5xx."""
    # La consulta de vigencia es común a toda sesión. La ruta debe llegar a su propio SQL.
    if (
        not any(
            _VIGENCIA not in s.sql
            and not (
                "Parametros.Parametro" in s.sql
                and (
                    s.params.get("id") == 88001
                    or s.params.get("clave") == "SEG_DESUSO_DIAS"
                )
            )
            for s in motor.sentencias
        )
        or respuesta.status_code >= 500
    ):
        return False
    return respuesta.status_code != 422 and not (
        respuesta.status_code == 400 and b'"DATOS_INVALIDOS"' in respuesta.content
    )


_RANGO = {"fechaDesde": HOY.isoformat(), "fechaHasta": HOY.isoformat()}
_PERIODO = {"anio": 2026, "mes": 11}
_SOCIO = {"nombres": "Socio", "apellidos": "Prueba"}
_DESGLOSE = {"desglose": [{"idDenominacion": 1, "cantidad": 1}]}
# Lo que la petición genérica no sabe formar: valores por nombre, y cuerpo o consulta
_ENTRADAS: dict[str, dict[str, Any]] = {
    "POST /api/v1/auditoria/eventos/busqueda": {"json": RANGO},
    "POST /api/v1/auditoria/eventos/opciones": {"json": RANGO},
    "POST /api/v1/auditoria/eventos/exportacion": {"json": {**RANGO, "formato": "csv"}},
    "POST /api/v1/auditoria/verificaciones": {"json": RANGO},
    "GET /api/v1/contabilidad/balance-comprobacion": {"params": _RANGO},
    "GET /api/v1/contabilidad/cuentas-contables/{idCuentaContable}/mayor": {
        "params": _RANGO
    },
    "GET /api/v1/contabilidad/cuentas-contables/{idCuentaContable}/mayor/export": {
        "params": {**_RANGO, "formato": "csv"}
    },
    "GET /api/v1/contabilidad/periodos/{anio}/{mes}/cierre": {"valores": _PERIODO},
    "POST /api/v1/contabilidad/periodos/{anio}/{mes}/cierre": {"valores": _PERIODO},
    "GET /api/v1/contabilidad/periodos/{anio}/{mes}/seguro-depositos": {
        "valores": _PERIODO
    },
    "GET /api/v1/contabilidad/fechas-contables/{fecha}": {
        "valores": {"fecha": HOY.isoformat()}
    },
    "GET /api/v1/catalogos/paises/{codigo_pais}/ciudades": {
        "valores": {"codigopais": "ECU"}
    },
    "PATCH /api/v1/agencias/{id_agencia}/estado": {"valores": {"idagencia": AGENCIA}},
    "PATCH /api/v1/organizacion/agencias/{id_agencia}/estado": {
        "valores": {"idagencia": AGENCIA}
    },
    "POST /api/v1/clientes/busqueda": {"json": {"nombre": NOMBRE[B]}},
    "POST /api/v1/clientes/busqueda/exportacion": {"json": {"nombre": NOMBRE[B]}},
    "POST /api/v1/clientes": {"valores": _SOCIO},
    "POST /api/v1/clientes/reincorporaciones": {"valores": _SOCIO},
    "POST /api/v1/clientes/alta-temporal/{tramite}/confirmacion": {"valores": _SOCIO},
    "PATCH /api/v1/clientes/{idCliente}/documentos/{idDocumento}": {
        "valores": {"version": "0" * 16}
    },
    "PUT /api/v1/clientes/{idCliente}/documentos/{idDocumento}/principal": {
        "valores": {"version": "0" * 16}
    },
    "POST /api/v1/creditos/simulaciones": {"valores": {"plazomeses": 12}},
    "POST /api/v1/creditos/solicitudes": {"valores": {"plazomeses": 12}},
    "POST /api/v1/creditos/{idCredito}/pagos/cancelacion/efectivo": {
        "valores": {"cantidad": 1}
    },
    "PUT /api/v1/cuentas/{idCuenta}/cupos/{idCanal}": {
        "valores": {"maxtransaccionesdia": 1}
    },
    "POST /api/v1/caja/jornadas/{idJornada}/solicitudes-dotacion": {"json": _DESGLOSE},
    "POST /api/v1/caja/jornadas/{idJornada}/solicitudes-devolucion": {
        "valores": {"cantidad": 1}
    },
    "POST /api/v1/caja/jornadas/{idJornada}/devoluciones": {"valores": {"cantidad": 1}},
    "PUT /api/v1/caja/jornadas/{idJornada}/cuadre/conteo/borrador": {
        "valores": {"cantidad": 1}
    },
    "POST /api/v1/caja/jornadas/{idJornada}/pagos-credito": {
        "valores": {"cantidad": 1}
    },
    "PUT /api/v1/notificaciones/reglas-negocio/{codigo}": {
        "valores": {"frecuenciaminutos": 60}
    },
    "POST /api/v1/notificaciones/alertas-negocio/{idAlerta}/reasignar": {
        "valores": {"version": 1}
    },
}


def _generada(ruta: str) -> dict[str, Any]:
    entrada = _ENTRADAS.get(ruta, {})
    datos = peticion(app.openapi(), ruta, IDS[B], entrada.get("valores"))
    if "json" in entrada:
        datos["json"] = entrada["json"]
    datos["params"] |= entrada.get("params", {})
    return datos


def test_ninguna_ruta_sale_de_la_entidad_de_la_sesion(motor, almacen, monkeypatch):
    """Cada ruta `entidad` del inventario, pedida por A con un id de B. La lista de las
    no ejercidas es exacta: falla si falta una ruta y si sobra."""
    clases = _inventario()
    fuera: list[str] = []
    no_ejercidas: set[str] = set()
    for ruta, llamadas in _rutas(app):
        if clases.get(ruta) != "entidad":
            continue
        if usuario_actual not in llamadas:
            # Terminal ATM: otra credencial, fuera de esta batería
            no_ejercidas.add(ruta)
            continue
        metodo, camino = ruta.split(" ", 1)
        camino = re.sub(r"\{[^}]+\}", str(IDS[B]), camino.removeprefix("/api/v1"))
        carga = {} if metodo != "GET" else None
        if "/parametros/personalizacion/" in ruta:
            camino = ruta.split(" ", 1)[1].removeprefix("/api/v1")
            camino = camino.replace("{idioma}", "es").replace("{version}", "1.0")
            camino = camino.replace("{pantalla}", "productos").replace(
                "{clave}", "cliente"
            )
            if metodo == "PUT":
                carga = {"texto": "Contenido de prueba"}
        if ruta in {
            "PUT /api/v1/productos/{id_producto}/campos-adicionales",
            "PUT /api/v1/creditos/bienes-garantia/{idBien}/campos-adicionales",
            "PUT /api/v1/creditos/bienes-garantia/{idBien}/campos-adicionales/personales",
            "PUT /api/v1/clientes/{idCliente}/campos-adicionales",
            "PUT /api/v1/clientes/{idCliente}/campos-adicionales/personales",
            "PUT /api/v1/catalogos/canales/{id_canal}/campos-adicionales",
            "PUT /api/v1/organizacion/agencias/{id_agencia}/campos-adicionales",
        } or (metodo == "PUT" and ruta.endswith("/campos-adicionales/personales")):
            carga = {"valores": {}}
        if "/campos-adicionales/personales/revelacion" in ruta:
            carga = {"clave": "personal_qa"}
            if ruta.endswith("/revelacion"):
                carga.update(
                    idDesafio="challenge_qa",
                    comprobante="1700000000.aaaaaaaaaaaaaaaaaaaa",
                    codigo="123456",
                )
        if "/organizacion/agencias/{id_agencia}/campos-adicionales" in ruta:
            camino = (
                ruta.split(" ", 1)[1]
                .removeprefix("/api/v1")
                .replace("{id_agencia}", AGENCIA)
            )
        if ruta == "POST /api/v1/parametros/campos-adicionales/{ambito}":
            camino = "/parametros/campos-adicionales/PRODUCTO"
            carga = {
                "clave": "campo_qa",
                "etiqueta": "Campo QA",
                "tipo": "TEXTO",
                "esPersonal": False,
                "roles": [{"rol": "ADMIN"}],
            }
        # La geografía usa códigos de cuatro dígitos, no identificadores internos.
        if ruta == "GET /api/v1/catalogos/cantones/{canton}/parroquias":
            camino = "/catalogos/cantones/0101/parroquias"
        if ruta == "PUT /api/v1/catalogos/canales/{id_canal}/horario/{dia}":
            camino = f"/catalogos/canales/{IDS[B]}/horario/1"
            carga = {"abreMinuto": 480, "cierraMinuto": 1020}
        if ruta == "POST /api/v1/catalogos/ciiu/homologaciones/{actividad}":
            carga = {
                "sistema": "SEPS",
                "codigoExterno": "PRUEBA-01",
                "vigenciaDesde": HOY.isoformat(),
            }
        # La versión es un entero estricto y el ejemplo de OpenAPI sale con decimales
        if ruta.endswith("/alertas-negocio/{idAlerta}/tomar"):
            carga = {"version": 1}
        if ruta.endswith("/alertas-negocio/{idAlerta}/atender"):
            carga = {"version": 1, "comentario": "QA"}
        if ruta == "POST /api/v1/clientes/validaciones/parecidos":
            carga = _parecidos(B)
        if ruta == "POST /api/v1/catalogos/propios":
            carga = {"codigo": "sintetico", "nombre": "Catálogo QA"}
        if ruta == "PUT /api/v1/parametros/personalizacion/comprobantes/ventanilla":
            carga = {"titulo": "Comprobante QA", "formato": "ESTANDAR"}
        if ruta == "POST /api/v1/transacciones/comprobantes/verificar":
            carga = {"codigo": f"{IDS[B]:032X}", "sha256": "42" * 32}
        if ruta in {
            "GET /api/v1/catalogos/oficiales/{catalogo}/ediciones",
            "GET /api/v1/catalogos/oficiales/{catalogo}/valores",
        }:
            camino = (
                ruta.split(" ", 1)[1]
                .removeprefix("/api/v1")
                .replace("{catalogo}", "ciiu")
            )
        if ruta == "POST /api/v1/catalogos/propios/{id_catalogo}/versiones":
            carga = {
                "codigo": "SINT",
                "nombre": "Valor QA",
                "vigenciaDesde": "2030-01-01",
            }
        # PAR-I01: la oficina va como idAgencia de tres posiciones
        if "/organizacion/agencias/{id_agencia}/cierre" in ruta:
            camino = (
                ruta.split(" ", 1)[1]
                .removeprefix("/api/v1")
                .replace("{id_agencia}", f"0{IDS[B]}")
            )
            if ruta.endswith("/reasignacion"):
                carga = {"idAgenciaDestino": AGENCIA, "motivo": "QA"}
            elif metodo == "POST":
                carga = {
                    "fechaCierre": HOY.isoformat(),
                    "resolucionCierre": "CA-QA",
                    "motivo": "QA",
                    "cierreDispuestoPorControl": True,
                }
        if ruta == "PUT /api/v1/organizacion/actividades-oficina/{tipoAgencia}":
            camino = "/organizacion/actividades-oficina/Ventanilla"
            carga = {
                "actividades": [{"codigoTransaccion": "Deposito", "permitida": True}],
                "motivo": "QA",
            }
        if ruta == "POST /api/v1/organizacion/entidad/operacion-terceros":
            carga = {
                "tipoCooperativa": "Abierta",
                "referenciaAutorizacionTerceros": "QA-1",
                "motivo": "QA",
            }
        if ruta == "POST /api/v1/organizacion/entidad/segmentos":
            carga = {
                "anio": 2026,
                "fechaCorte": "2025-12-31",
                "activosCorte": "100.00",
            }
        motor.sentencias.clear()
        contador.reiniciar()
        if "/clientes/{idCliente}/consultas-externas" in ruta:
            from app.modules.clientes import consultas_externas

            if metodo == "POST":
                if camino.endswith("/consentimientos"):
                    carga = {
                        "finalidad": "CONSULTA_IDENTIDAD",
                        "versionAviso": 1,
                        "idArchivo": IDS[B],
                        "confirmaFirma": True,
                    }
                else:
                    carga = {
                        "finalidad": "CONSULTA_IDENTIDAD",
                        "motivo": "ACTUALIZACION_FICHA",
                    }
            with monkeypatch.context() as contexto:
                contexto.setattr(
                    consultas_externas,
                    "get_settings",
                    lambda: SimpleNamespace(app_env="development"),
                )
                respuesta = pedir(A, metodo, camino, json=carga)
            assert respuesta.status_code == 404, respuesta.text
            assert any(
                s.params.get("entidad") == A and s.params.get("cliente") == IDS[B]
                for s in motor.sentencias
            )
        elif (
            camino == "/usuarios/acceso/politica"
            or camino.endswith("/acceso")
            and camino.startswith("/usuarios/")
        ):
            from app.modules.parametros import personal

            with monkeypatch.context() as ctx:
                original = personal.vigente

                def con_sesion(conn, clave, original=original):
                    return (
                        15 if clave == personal.INACTIVIDAD else original(conn, clave)
                    )

                ctx.setattr(personal, "vigente", con_sesion)
                respuesta = pedir(A, metodo, camino)
            assert respuesta.status_code == (
                200 if camino.endswith("/politica") else 404
            ), respuesta.text
        elif camino.endswith("/excepcion-mfa") and metodo == "GET":
            respuesta = pedir(A, metodo, camino)
            assert respuesta.status_code == 403
            assert respuesta.json()["traceId"] == respuesta.headers["x-request-id"]
        elif camino.endswith("/excepcion-mfa"):
            cuerpo = {
                "horas": 1,
                "motivo": "Prueba de alcance",
                "controles": "Supervisión de la operación de prueba",
            }
            denegada = pedir(A, metodo, camino, json=cuerpo)
            assert denegada.status_code == 403
            assert denegada.json()["traceId"] == denegada.headers["x-request-id"]
            with monkeypatch.context() as ctx:
                ctx.setattr(f"{__name__}._ROLES_PRUEBA", ("ADMIN",))
                respuesta = pedir(A, metodo, camino, json=cuerpo)
            assert respuesta.status_code == 409, respuesta.text
            assert respuesta.json()["code"] == "PERSONAL_NO_ACTIVO"
            assert any(
                s.params.get("e") == A and s.params.get("u") == IDS[B]
                for s in motor.sentencias
            )
        elif camino.endswith("/acceso/desbloquear"):
            respuesta = pedir(A, metodo, camino, json={"referencia": "CASO-100"})
            assert respuesta.status_code in (403, 409), respuesta.text
        elif camino in (
            "/usuarios/directorio/movimientos",
            "/usuarios/directorio/sincronizar",
        ):
            movimiento = camino.endswith("/movimientos")
            cuerpo = {"accion": "Baja", "usuario": IDS[B]} if movimiento else None
            denegada = pedir(A, metodo, camino, json=cuerpo)
            assert denegada.status_code == 403
            assert denegada.json()["traceId"] == denegada.headers["x-request-id"]
            # Con el rol habilitado sí se alcanza la comprobación de aislamiento.
            with monkeypatch.context() as ctx:
                ctx.setattr(f"{__name__}._ROLES_PRUEBA", ("ADMIN",))
                respuesta = pedir(A, metodo, camino, json=cuerpo)
            assert respuesta.status_code == (404 if movimiento else 200), respuesta.text
        elif ruta.startswith("POST /api/v1/cuentas/{idCuenta}/revelacion"):
            from app.modules.seguridad import funciones

            with monkeypatch.context() as ctx:
                ctx.setattr(
                    funciones,
                    "efectivos",
                    lambda _: SimpleNamespace(
                        funciones={"cuentas.consultar", "cuentas.verNumero"}
                    ),
                )
                if camino.endswith("/revelacion"):
                    carga = {
                        "idDesafio": "reto",
                        "codigo": "123456",
                        "comprobante": "prueba",
                    }
                respuesta = pedir(A, metodo, camino, json=carga)
            assert respuesta.status_code == 404, respuesta.text
        elif "/auditoria/eventos/exportacion/{idSolicitud}" in ruta:
            from app.core.security import exportaciones

            with monkeypatch.context() as contexto:
                contexto.setattr(exportaciones, "get_engine", db.get_engine)
                respuesta = pedir(A, metodo, camino)
            assert respuesta.status_code == 404, respuesta.text
            assert any(
                s.params.get("entidad") == A and s.params.get("id") == IDS[B]
                for s in motor.sentencias
            )
        elif ruta.startswith(
            ("GET /api/v1/seguridad/revisiones", "POST /api/v1/seguridad/revisiones")
        ):
            from app.modules.seguridad import segregacion

            with monkeypatch.context() as contexto:
                contexto.setattr(segregacion, "activa", lambda: True)
                camino = "/seguridad/revisiones"
                if metodo == "POST":
                    camino += f"/{IDS[B]}/aprobar"
                respuesta = pedir(A, metodo, camino)
            assert respuesta.status_code == (403 if metodo == "POST" else 200), (
                respuesta.text
            )
        elif ruta == "POST /api/v1/seguridad/politicas":
            respuesta = pedir(
                A,
                metodo,
                camino,
                json={
                    "tipo": "Par",
                    "rol": "ASESOR",
                    "permiso": "tarjetas.emitir",
                    "otro": "tarjetas.aprobarSolicitud",
                    "motivo": "Separar las dos funciones",
                },
            )
            assert respuesta.status_code == 200, respuesta.text
        elif ruta == _ACUMULADO_RETIROS:
            with monkeypatch.context() as contexto:
                contexto.setattr(
                    agencias, "es_matriz_activa", lambda agencia: agencia == AGENCIA
                )
                respuesta = pedir(
                    A,
                    metodo,
                    camino,
                    params={"idCuenta": IDS[B], "fecha": HOY.isoformat()},
                )
            assert respuesta.status_code == 404, respuesta.text
            assert respuesta.json()["code"] == "REFERENCIA_NO_VALIDA"
        else:
            respuesta = pedir(A, metodo, camino, json=carga)
            if not _cuenta_como_ejercida(motor, respuesta):
                generada = _generada(ruta)
                motor.sentencias.clear()
                contador.reiniciar()
                respuesta = pedir(A, metodo, generada.pop("camino"), **generada)
            if ruta == "POST /api/v1/catalogos/propios":
                assert respuesta.status_code == 201, respuesta.text
        if NOMBRE[B].encode() in respuesta.content:
            fuera.append(f"{ruta}: datos de B")
        fuera += [
            f"{ruta}: entidad {s.entidad}" for s in motor.sentencias if s.entidad != A
        ]
        if not _cuenta_como_ejercida(motor, respuesta):
            no_ejercidas.add(ruta)
    assert fuera == []
    anotadas = _sin_ejercer()
    assert sorted(no_ejercidas - anotadas) == [], f"sin anotar: {_SIN_EJERCER.name}"
    assert sorted(anotadas - no_ejercidas) == [], f"sobran: {_SIN_EJERCER.name}"


# --- La batería detecta -----------------------------------------------------------------


def test_si_el_pool_no_fija_la_entidad_la_bateria_lo_detecta(motor, monkeypatch):
    monkeypatch.setattr(entidad, "_id_para_conexion", lambda: None)
    pedir(A, "GET", f"/clientes/{IDS[A]}")
    with pytest.raises(AssertionError):
        solo_en(motor, A)


def test_si_la_sesion_fija_otra_entidad_la_bateria_lo_detecta(motor, monkeypatch):
    monkeypatch.setattr(
        auth, "_fijar_entidad", lambda _: entidad.fijar(entidad.Entidad(B))
    )
    respuesta = pedir(A, "GET", f"/clientes/{IDS[B]}")
    with pytest.raises(AssertionError):
        sin_rastro_de_b(respuesta)
    with pytest.raises(AssertionError):
        solo_en(motor, A)
