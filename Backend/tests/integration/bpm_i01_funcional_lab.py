"""BPM-I01 de extremo a extremo por la API, con personas y cooperativas sintéticas.

    python -m pytest tests/integration/bpm_i01_funcional_lab.py

Solo localhost: crea CooperativaDB_* y SeguridadDB_* desde la línea base y las borra al
terminar. Es real todo el código propio: rutas, permisos, doble aprobación, cálculo del
plan, RLS, bandeja de eventos y auditoría encadenada. Se simulan el proveedor de identidad
(sesión y membresías) y el almacén del PDF. Las solicitudes se insertan ya en revisión.
"""

import json
import re
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from typing import Any, cast
from uuid import uuid4

import httpx
import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, create_engine
from sqlalchemy.pool import NullPool

from app.core.config.settings import Settings, get_settings
from app.core.database import db, entidad
from app.core.migraciones.archivos import lotes
from app.core.security import audit, auth, identidad_auditoria
from app.core.security.permisos import permisos_de
from app.main import app
from app.modules.aprobaciones import identidad, reemplazo, relevo
from app.modules.creditos import registro_solicitud, service
from app.modules.creditos.schemas import SimulacionRequest
from app.modules.parametros.service import hoy

BACKEND = Path(__file__).resolve().parents[2]
BASE = (
    "mssql+pyodbc://@localhost/{}?driver=ODBC+Driver+18+for+SQL+Server"
    "&TrustServerCertificate=yes&Trusted_Connection=yes"
)
MIGRACIONES = {
    "cooperativa": (
        "202612311000_bpm_i01_niveles_configuracion",
        "202612311010_bpm_i01_voto_motivos",
    ),
    "seguridad": (),
}
API = "/api/v1/creditos"
# Las sustituye conftest en cada prueba; aquí se usan las reales
_PERSISTIR = audit._persistir
_ENCARGOS = reemplazo._encargos_de
_REGISTRO = entidad._leer_registro

A, B = 1, 2
ORGANIZACION = {A: "org_qa_a", B: "org_qa_b"}
# Las dos cooperativas usan los mismos identificadores internos a propósito
ADMIN, OTRO_ADMIN, ASESOR, UNO, DOS, OTRO_DOS, CONSEJERA, CONSEJERO, GERENTE = range(
    11, 20
)
PESADO, SUSTITUTO, AJENO = 20, 21, 22
ROLES = {ADMIN: "ADMIN", OTRO_ADMIN: "ADMIN", ASESOR: "ASESOR", SUSTITUTO: "ASESOR"}
PERSONAS = range(ADMIN, AJENO + 1)
CONSEJO = "ConsejoAdministracion"
NIVELES: list[dict[str, object]] = [
    {
        "montoDesde": "0",
        "montoHasta": "5000",
        "nivelJerarquiaMinimo": 1,
        "aprobacionesRequeridas": 1,
    },
    {
        "montoDesde": "5000.01",
        "montoHasta": None,
        "nivelJerarquiaMinimo": 2,
        "aprobacionesRequeridas": 1,
    },
]
APROBADORES: list[dict[str, object]] = [
    {"idUsuario": UNO, "nivelJerarquia": 1},
    {"idUsuario": DOS, "nivelJerarquia": 2},
    {"idUsuario": OTRO_DOS, "nivelJerarquia": 2},
    {"idUsuario": PESADO, "nivelJerarquia": 2, "ponderacion": 2},
    {"idUsuario": CONSEJERA, "nivelJerarquia": 5, "organo": CONSEJO},
    {"idUsuario": CONSEJERO, "nivelJerarquia": 5, "organo": CONSEJO},
    {
        "idUsuario": GERENTE,
        "nivelJerarquia": 4,
        "organo": "Gerencia",
        "montoMaximo": "20000",
        "sustento": "Reglamento QA",
    },
]


def exigiendo(**cambios: object) -> list[dict[str, object]]:
    return [{**fila, **cambios} for fila in NIVELES]


def llave(cooperativa: int, persona: int) -> str:
    return f"user_qa_{cooperativa}_{persona}"


def cedula(persona: int) -> str:
    return f"QA{persona:08d}"


def slugs_y_permisos(persona: int) -> tuple[str, list[str]]:
    rol = ROLES.get(persona, "APROBADOR_CREDITO")
    permisos = list(permisos_de((rol,)))
    if rol == "APROBADOR_CREDITO":
        # Este permiso no tiene asignación inicial: lo concede cada cooperativa
        permisos.append("cre-solicitar:aprobar")
    return auth.slug_rol(rol), permisos


class IdentidadFalsa:
    """Lo único que se simula de WorkOS: membresía activa, roles y permisos del rol."""

    def __init__(self) -> None:
        self.user_management = self
        self.authorization = self

    def list_organization_memberships(
        self, *, user_id: str, organization_id: str, statuses: list[str]
    ) -> list[SimpleNamespace]:
        cooperativa, persona = map(int, user_id.split("_")[-2:])
        if organization_id != ORGANIZACION[cooperativa] or statuses != ["active"]:
            return []
        slug = slugs_y_permisos(persona)[0]
        return [SimpleNamespace(roles=[{"slug": slug}], role=None)]

    def get_organization_role(self, _organizacion: str, slug: str) -> SimpleNamespace:
        return next(
            SimpleNamespace(permissions=permisos)
            for propio, permisos in map(slugs_y_permisos, PERSONAS)
            if propio == slug
        )


def usuario_sintetico(request: Request) -> auth.Usuario:
    """Sustituye la cookie. La entidad y el UsuarioID salen de la base, como siempre."""
    cooperativa, persona = map(int, request.headers["X-Persona-QA"].split(":"))
    slug, permisos = slugs_y_permisos(persona)
    datos = SimpleNamespace(
        id=llave(cooperativa, persona),
        first_name="Persona",
        last_name=str(persona),
        email=f"qa{cooperativa}{persona}@example.test",
    )
    sesion = SimpleNamespace(
        user=datos,
        organization_id=ORGANIZACION[cooperativa],
        session_id=f"session_{cooperativa}_{persona}",
        roles=[slug],
        role=None,
        permissions=permisos,
    )
    usuario = replace(
        auth._usuario(cast(Any, sesion)),
        cargar_agencia=None,
        cargar_agencias=None,
        id_agencia="001",
    )
    request.state.usuario = usuario
    return usuario


def fila(c: Connection, tabla: str, **v: Any) -> None:
    """Inserta y rellena con un valor neutro las columnas obligatorias que falten."""
    columnas = c.exec_driver_sql(
        "SELECT c.name,t.name,c.is_identity FROM sys.columns c "
        "JOIN sys.types t ON t.user_type_id=c.user_type_id "
        "WHERE c.object_id=OBJECT_ID(?) AND c.is_nullable=0 "
        "AND c.default_object_id=0 AND c.is_computed=0 AND t.name<>'timestamp'",
        (tabla,),
    ).all()
    for nombre, tipo, identidad_ in columnas:
        if nombre in v or identidad_:
            continue
        if "binary" in tipo:
            v[nombre] = b"\1" * 32
        elif "date" in tipo:
            v[nombre] = "2026-01-01"
        else:
            v[nombre] = "1" if "char" in tipo else 1
    sql = f"INSERT {tabla}({','.join(v)}) VALUES({','.join('?' * len(v))})"  # nosec B608
    if any(i for nombre, _, i in columnas if nombre in v):
        sql = f"SET IDENTITY_INSERT {tabla} ON;{sql};SET IDENTITY_INSERT {tabla} OFF"
    c.exec_driver_sql(sql, tuple(v.values()))


def sembrar_seguridad(c: Connection) -> None:
    for tabla in ("Usuarios", "Encargo", "UsuarioAgencia"):
        c.exec_driver_sql(f"ALTER TABLE Organizacion.{tabla} NOCHECK CONSTRAINT ALL")
    c.exec_driver_sql("DELETE Organizacion.Entidad")
    for cooperativa in (A, B):
        c.exec_driver_sql(
            "INSERT Organizacion.Entidad VALUES(?,?,'A',?,NULL,NEWID())",
            (cooperativa, ORGANIZACION[cooperativa], f"Cooperativa QA {cooperativa}"),
        )
        c.exec_driver_sql(
            "EXEC sys.sp_set_session_context N'IdEntidad',?", (cooperativa,)
        )
        for persona in PERSONAS:
            fila(
                c,
                "Organizacion.Usuarios",
                UsuarioID=persona,
                NombreUsuario=f"qa{persona}",
                Nombres="Persona",
                Apellidos=str(persona),
                Email=f"qa{cooperativa}{persona}@example.test",
                Estado="Activo",
                Cedula=cedula(persona),
                AgenciaID=1,
                KeyUsuario=llave(cooperativa, persona),
                IdEntidad=cooperativa,
            )
    c.exec_driver_sql(
        "INSERT Seguridad.TransaccionesInterfaz VALUES('CRE-CONFIGURACION',"
        "N'Programar configuración de crédito','Creditos','cooperativa',"
        "N'[\"ADMIN\"]','productos:aprobar',1,'A')"
    )


POLITICA_ROLES = {
    "activa": False,
    "recuperar_correo": False,
    "permiso": "",
    "politica": {
        # El nivel del rol es alto para comprobar que manda el de la persona
        "niveles": dict.fromkeys(auth.ROLES, 9),
        "privilegiados": [],
        "incompatibles": [],
    },
}


def sembrar_cooperativa(c: Connection) -> None:
    for tabla in (
        "Credito.CreditoSolicitud",
        "Credito.Credito",
        "Credito.CreditoRevisionSolicitud",
        "Credito.TipoCredito",
        "Credito.TasaInteres",
        "Credito.Garante",
        "Credito.CreditoGarante",
        "Clientes.Cliente",
        "Clientes.ClienteRelacion",
        "Clientes.RiesgoCliente",
        "ProductosFinancieros.Producto",
        "ProductosFinancieros.ProductoTasaInteres",
        "Organizacion.Agencia",
        "Contabilidad.FechaContable",
        "Parametros.Parametro",
        "Parametros.ParametroValor",
    ):
        c.exec_driver_sql(f"ALTER TABLE {tabla} NOCHECK CONSTRAINT ALL")
    parametros = {
        "CRE_CUOTA_INGRESO_MAX": ("Decimal", "40"),
        "SEG_POLITICA_ROLES": ("Texto", json.dumps(POLITICA_ROLES)),
    }
    for numero, (clave, (tipo, _)) in enumerate(parametros.items(), 9001):
        fila(
            c,
            "Parametros.Parametro",
            IdParametro=numero,
            Clave=clave,
            Modulo="Creditos" if clave.startswith("CRE") else "Seguridad",
            Descripcion="QA",
            TipoDato=tipo,
            EsSensible=0,
            Estado="A",
        )
    for cooperativa in (A, B):
        c.exec_driver_sql(
            "EXEC sys.sp_set_session_context N'IdEntidad',?", (cooperativa,)
        )
        fila(
            c,
            "Organizacion.Agencia",
            IdAgencia="001",
            Codigo="QA",
            TipoAgencia="Matriz",
            Estado="A",
        )
        for dia in range(-2, 60):
            fila(
                c,
                "Contabilidad.FechaContable",
                Fecha=hoy() + timedelta(dia),
                NumeroDiaSemana=1,  # todos contables: la prueba corre cualquier día
                NombreDiaSemana="Lunes",
                EsFeriado=0,
                HoraCorte="23:59:59",
            )
        for numero, (_, valor) in enumerate(parametros.values(), 9001):
            # La columna admite 500 caracteres: el JSON va compacto
            fila(
                c,
                "Parametros.ParametroValor",
                IdParametro=numero,
                Valor=valor.replace(" ", ""),
                VigenciaDesde="2026-01-01",
                Estado="A",
            )
        fila(
            c,
            "Credito.TipoCredito",
            IdTipoCredito=1,
            CodigoTipoCredito="CONSUMO",
            Nombre="Consumo QA",
            Estado="A",
            Segmento="CONSUMO",
        )
        fila(
            c,
            "ProductosFinancieros.Producto",
            IdProducto=1,
            IdTipoCredito=1,
        )
        fila(
            c,
            "Credito.TasaInteres",
            IdTasaInteres=1,
            IdTipoCredito=1,
            PlazoMaximoMeses=60,
            TasaNominalAnual="0.12",
            RecargoMoraSobreTasa=0,
            VigenciaDesde="2026-01-01",
            Estado="A",
            TipoTasa="CREDITO",
        )
        fila(
            c,
            "ProductosFinancieros.ProductoTasaInteres",
            IdTasaInteres=1,
            IdProducto=1,
            Estado="A",
        )


@pytest.fixture(scope="module")
def bases() -> Iterator[dict[str, str]]:
    sufijo = uuid4().hex[:10]
    nombres = {
        "cooperativa": f"CooperativaDB_BpmFun_{sufijo}",
        "seguridad": f"SeguridadDB_BpmFun_{sufijo}",
    }
    master = create_engine(
        BASE.format("master"), isolation_level="AUTOCOMMIT", poolclass=NullPool
    )
    with master.connect() as c:
        assert c.exec_driver_sql(
            "SELECT CONVERT(int,SERVERPROPERTY('EngineEdition'))"
        ).scalar_one() not in (5, 8)
        for nombre in nombres.values():
            c.exec_driver_sql(f"CREATE DATABASE {nombre}")
    try:
        for base, sembrar in (
            ("cooperativa", sembrar_cooperativa),
            ("seguridad", sembrar_seguridad),
        ):
            motor = create_engine(BASE.format(nombres[base]), poolclass=NullPool)
            linea_base = (BACKEND / f"linea_base/{base}.sql").read_text("utf-8-sig")
            with motor.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
                for lote in lotes(linea_base):
                    # Directivas de sqlcmd y cambio de base: la conexión ya está en ella
                    if not re.search(r"\AUSE |^:|\$\(__IsSqlCmd", lote, re.MULTILINE):
                        c.exec_driver_sql(lote)
            with motor.begin() as c:
                c.exec_driver_sql(
                    "DECLARE @b sysname=DB_NAME(); "
                    "EXEC sys.sp_set_session_context N'migration_database',@b"
                )
                for migracion in MIGRACIONES[base]:
                    ruta = BACKEND / f"migrations/{base}/{migracion}.up.sql"
                    c.exec_driver_sql(ruta.read_text(encoding="utf-8"))
                sembrar(c)
        yield nombres
    finally:
        db.get_engine.cache_clear()
        with master.connect() as c:
            for nombre in nombres.values():
                c.exec_driver_sql(
                    f"ALTER DATABASE {nombre} SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
                )
                c.exec_driver_sql(f"DROP DATABASE {nombre}")


@dataclass
class Lab:
    cliente: TestClient

    # --- API -----------------------------------------------------------------
    def pedir(
        self, metodo: str, ruta: str, quien: int, en: int = A, **extra: Any
    ) -> httpx.Response:
        return self.cliente.request(
            metodo, ruta, headers={"X-Persona-QA": f"{en}:{quien}"}, **extra
        )

    def votar(
        self, solicitud: int, quien: int, en: int = A, decision: str = "APROBAR"
    ) -> httpx.Response:
        return self.pedir(
            "POST",
            f"{API}/solicitudes/{solicitud}/resolucion",
            quien,
            en,
            json={"decision": decision, "observacion": "Prueba QA"},
        )

    def expediente(self, solicitud: int, quien: int, en: int = A) -> httpx.Response:
        return self.pedir(
            "GET", f"{API}/solicitudes/{solicitud}/expediente-aprobacion", quien, en
        )

    def proponer(
        self, clase: str, filas: object, desde: date, quien: int = ADMIN, en: int = A
    ) -> httpx.Response:
        return self.pedir(
            "PUT",
            f"{API}/configuracion/{clase}",
            quien,
            en,
            json={
                "vigenciaDesde": desde.isoformat(),
                "filas": filas,
                "motivo": "Prueba QA",
            },
        )

    def aprobar_cambio(self, id_: int, quien: int, en: int = A) -> httpx.Response:
        return self.pedir(
            "POST", f"/api/v1/aprobaciones/{id_}/aprobar", quien, en, json={}
        )

    # --- Datos ---------------------------------------------------------------
    def sql(
        self, sql: str, *valores: object, en: int = A, base: db.DbName = "cooperativa"
    ) -> list[Any]:
        with (
            entidad.en_entidad(entidad.Entidad(en, ORGANIZACION[en])),
            db.get_engine(base).begin() as c,
        ):
            r = c.exec_driver_sql(sql, valores)
            return list(r.all()) if r.returns_rows else []

    def insertar(
        self, tabla: str, en: int = A, base: db.DbName = "cooperativa", **v: Any
    ) -> None:
        with (
            entidad.en_entidad(entidad.Entidad(en, ORGANIZACION[en])),
            db.get_engine(base).begin() as c,
        ):
            fila(c, tabla, **v)

    def configurar(self, clase: str, filas: object, en: int = A) -> None:
        """Deja vigente una configuración sin pasar por su doble aprobación, que tiene
        sus propias pruebas."""
        self.sql(
            "DELETE Credito.Configuracion WHERE Clase=?; "
            "INSERT Credito.Configuracion(Clase,Alcance,VigenciaDesde,Filas,PorConfirmar) "
            "VALUES(?,0,'2026-01-01',?,0)",
            *(clase, clase, json.dumps(filas)),
            en=en,
        )

    def solicitud(
        self, monto: int, en: int = A, *, documento: str | None = None, **v: Any
    ) -> int:
        id_ = next(_NUMEROS)
        self.insertar(
            "Clientes.Cliente",
            en,
            IdCliente=id_,
            Identificacion=documento or f"QAC{id_}",
            TipoDocumento="CED",
            TipoCliente="Natural",
            Estado="Activo",
            EmailRevision=str(uuid4()),
        )
        with (
            entidad.en_entidad(entidad.Entidad(en, ORGANIZACION[en])),
            db.get_engine("cooperativa").connect() as c,
        ):
            plan = service.simular(
                c,
                SimulacionRequest.model_validate(
                    {
                        "idTipoCredito": 1,
                        "idProducto": 1,
                        "sistemaAmortizacion": "FRANCES",
                        "monto": monto,
                        "plazoMeses": 12,
                    }
                ),
                hoy(),
                agencia="001",
            )
        self.insertar(
            "Credito.CreditoSolicitud",
            en,
            **{
                "IdSolicitud": id_,
                "NumeroSolicitud": f"QA-{id_}",
                "IdCliente": id_,
                "IdTipoCredito": 1,
                "IdProducto": 1,
                "IdAgencia": "001",
                "Monto": monto,
                "PlazoMeses": 12,
                "SistemaAmortizacion": "FRANCES",
                "TasaNominalAnual": plan.tasa_nominal_anual,
                "CuotaReferencial": plan.cuota_referencial,
                "TotalIntereses": plan.total_intereses,
                "TotalSeguros": plan.total_seguros,
                "TotalImpuestos": plan.total_impuestos,
                "CapacidadPago": 90000,
                "Estado": "REVISION_MANUAL",
                "ConsienteConsultaBuro": 1,
                "DeclaraLicitudFondos": 1,
                "FechaSolicitud": hoy(),
                "CreadoPor": ASESOR,
                **v,
            },
        )
        return id_

    def sujeto_a_cupo(self, solicitud: int, en: int = A) -> int:
        self.insertar(
            "Clientes.ClienteRelacion",
            en,
            IdCliente=solicitud,
            IdClienteRelacionado=solicitud + 500000,
            TipoRelacion="SujetoCupo",
            FechaInicio="2026-01-01",
        )
        return solicitud

    def garante(self, solicitud: int, documento: str) -> int:
        self.insertar(
            "Credito.Garante",
            IdGarante=solicitud,
            Identificacion=documento,
            EsExterno=1,
        )
        self.sql(
            "UPDATE Credito.CreditoSolicitud SET IdGarante=? WHERE IdSolicitud=?",
            *(solicitud, solicitud),
        )
        return solicitud

    def encargo(self, delegante: int, **v: Any) -> None:
        self.sql("DELETE Organizacion.Encargo", base="seguridad")
        self.insertar(
            "Organizacion.Encargo",
            base="seguridad",
            **{
                "IdDelegante": delegante,
                "IdSustituto": SUSTITUTO,
                "Desde": hoy(),
                "Hasta": hoy(),
                "Motivo": "Vacaciones QA",
                "CreadoPor": ADMIN,
                "AprobadoPor": OTRO_ADMIN,
                **v,
            },
        )

    def estado(self, solicitud: int, en: int = A) -> str:
        return str(
            self.sql(
                "SELECT Estado FROM Credito.CreditoSolicitud WHERE IdSolicitud=?",
                solicitud,
                en=en,
            )[0][0]
        )

    def votos(self, solicitud: int, en: int = A) -> list[Any]:
        return self.sql(
            "SELECT UsuarioID,NivelJerarquia,Organo,Ponderacion,IdDelegante,Motivos "
            "FROM Credito.CreditoAprobacion WHERE IdSolicitud=? ORDER BY IdAprobacion",
            solicitud,
            en=en,
        )

    def auditoria(self, respuesta: httpx.Response, en: int = A) -> list[Any]:
        """Entrega la bandeja y lee lo auditado con el código de esa respuesta."""
        with entidad.en_entidad(entidad.Entidad(en, ORGANIZACION[en])):
            coop, seg = db.get_engine("cooperativa"), db.get_engine("seguridad")
            for origen in (coop, seg):
                while relevo.entregar(origen, seg):
                    pass
        return self.sql(
            "SELECT IdEntidad,CodigoEvento,Resultado,UsuarioID,RTRIM(IdAgencia) AS "
            "IdAgencia,IdObjetivo,Cambios,Descripcion FROM Auditoria.Auditoria "
            "WHERE IdCorrelacion=? ORDER BY Secuencia",
            respuesta.headers["X-Request-Id"],
            en=en,
            base="seguridad",
        )


_NUMEROS = iter(range(1000, 100000))


def codigo(respuesta: httpx.Response) -> str:
    cuerpo = respuesta.json()
    return str(cuerpo.get("code") or cuerpo.get("codigo"))


@pytest.fixture
def lab(bases: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> Iterator[Lab]:
    def cadena(_self: Settings, base: str) -> str:
        return (
            "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
            f"DATABASE={bases[base]};Trusted_Connection=yes;TrustServerCertificate=yes"
        )

    ajustes = get_settings()
    monkeypatch.setattr(Settings, "odbc_connection_string", cadena)
    for nombre, valor in {
        "cooperativa_db_server": "localhost",
        "creditos_omitir_mongo_plan_pdf": True,
        "editor_funciones_activo": False,
        "limite_peticiones_activo": False,
    }.items():
        monkeypatch.setattr(ajustes, nombre, valor)
    db.get_engine.cache_clear()
    monkeypatch.setattr(entidad, "_leer_registro", _REGISTRO)
    entidad.reiniciar_registro()
    identidad_auditoria._olvidar_matriz()
    monkeypatch.setattr(audit, "_persistir", _PERSISTIR)
    monkeypatch.setattr(reemplazo, "_encargos_de", _ENCARGOS)
    monkeypatch.setattr(identidad, "get_workos", IdentidadFalsa)
    monkeypatch.setitem(
        app.dependency_overrides, auth.usuario_actual, usuario_sintetico
    )
    entorno = Lab(TestClient(app, raise_server_exceptions=False))
    entorno.sql("DELETE Organizacion.Encargo", base="seguridad")
    for cooperativa in (A, B):
        entorno.sql("DELETE Credito.Configuracion", en=cooperativa)
        entorno.configurar("niveles", NIVELES, cooperativa)
        entorno.configurar("aprobadores", APROBADORES, cooperativa)
    yield entorno
    db.get_engine("cooperativa").dispose()
    db.get_engine("seguridad").dispose()


# --- Segregación ---------------------------------------------------------------


def test_montos_y_niveles_por_la_api(lab: Lab) -> None:
    cinco, ocho = lab.solicitud(5000), lab.solicitud(8000)
    insuficiente = lab.votar(ocho, UNO)
    assert (insuficiente.status_code, codigo(insuficiente)) == (
        403,
        "NIVEL_INSUFICIENTE",
    )
    # Con el rol y el permiso, pero sin figurar entre los aprobadores
    assert codigo(lab.votar(ocho, AJENO)) == "NIVEL_INSUFICIENTE"
    # Sin el rol, ni siquiera un administrador
    assert codigo(lab.votar(ocho, ADMIN)) == "SIN_PERMISO"
    assert lab.votos(ocho) == []
    for solicitud, quien in ((cinco, UNO), (ocho, DOS)):
        respuesta = lab.votar(solicitud, quien)
        assert respuesta.status_code == 200, respuesta.text
        assert respuesta.json()["estado"] == lab.estado(solicitud) == "APROBADA"


@pytest.mark.parametrize(
    ("caso", "esperado"),
    [
        ("creador", "APROBADOR_IGUAL_CREADOR"),
        ("deudor", "APROBADOR_ES_DEUDOR"),
        ("garante", "APROBADOR_ES_GARANTE"),
    ],
)
def test_quien_participa_en_la_operacion_no_la_decide(
    lab: Lab, caso: str, esperado: str
) -> None:
    solicitud = lab.solicitud(
        3000,
        documento=cedula(DOS) if caso == "deudor" else None,
        CreadoPor=DOS if caso == "creador" else ASESOR,
    )
    if caso == "garante":
        lab.garante(solicitud, cedula(DOS))
    for decision in ("APROBAR", "RECHAZAR"):
        respuesta = lab.votar(solicitud, DOS, decision=decision)
        assert (respuesta.status_code, codigo(respuesta)) == (403, esperado)
    # El rechazo también queda auditado, con su código de soporte
    motivos = [f.Descripcion for f in lab.auditoria(respuesta)]
    assert any(esperado in m for m in motivos), motivos
    assert (lab.estado(solicitud), lab.votos(solicitud)) == ("REVISION_MANUAL", [])


# --- Firmas conjuntas y ponderación ----------------------------------------------


def test_firma_conjunta_exige_dos_personas(lab: Lab) -> None:
    lab.configurar("niveles", exigiendo(aprobacionesRequeridas=2))
    solicitud = lab.solicitud(8000)
    primera = lab.votar(solicitud, DOS).json()
    assert (primera["estado"], primera["votos"], primera["requeridos"]) == (
        "REVISION_MANUAL",
        1,
        2,
    )
    assert lab.expediente(solicitud, DOS).json()["puedeDecidir"] is False
    assert lab.expediente(solicitud, OTRO_DOS).json()["puedeDecidir"] is True
    repetida = lab.votar(solicitud, DOS)
    assert (repetida.status_code, codigo(repetida)) == (409, "DECISION_DUPLICADA")
    assert lab.votar(solicitud, OTRO_DOS).json()["estado"] == "APROBADA"
    assert [v.UsuarioID for v in lab.votos(solicitud)] == [DOS, OTRO_DOS]


def test_un_rechazo_cierra_la_firma_conjunta(lab: Lab) -> None:
    lab.configurar("niveles", exigiendo(aprobacionesRequeridas=2))
    solicitud = lab.solicitud(8000)
    lab.votar(solicitud, DOS)
    rechazo = lab.votar(solicitud, OTRO_DOS, decision="RECHAZAR")
    assert rechazo.json()["estado"] == lab.estado(solicitud) == "RECHAZADA"
    assert codigo(lab.votar(solicitud, PESADO)) == "SOLICITUD_NO_EN_REVISION"


def test_una_ponderacion_de_dos_no_vale_por_dos_firmas(lab: Lab) -> None:
    # La suma pedida se alcanza con una sola persona: aún falta la segunda firma
    lab.configurar(
        "niveles", exigiendo(aprobacionesRequeridas=2, ponderacionRequerida=2)
    )
    solicitud = lab.solicitud(8000)
    primera = lab.votar(solicitud, PESADO).json()
    assert (primera["votos"], primera["ponderacion"]) == (1, 2)
    assert primera["ponderacionRequerida"] == 2
    assert primera["estado"] == lab.estado(solicitud) == "REVISION_MANUAL"
    assert lab.votar(solicitud, DOS).json()["estado"] == "APROBADA"


def test_ponderacion_y_personas_se_cumplen_a_la_vez(lab: Lab) -> None:
    lab.configurar(
        "niveles", exigiendo(aprobacionesRequeridas=2, ponderacionRequerida=3)
    )
    # Falta la segunda firma y también ponderación
    solicitud = lab.solicitud(8000)
    primera = lab.votar(solicitud, PESADO).json()
    assert (primera["estado"], primera["votos"], primera["ponderacion"]) == (
        "REVISION_MANUAL",
        1,
        2,
    )
    assert lab.votar(solicitud, DOS).json()["estado"] == "APROBADA"
    # Dos personas que suman 2 tampoco bastan: falta ponderación
    otra = lab.solicitud(8000)
    lab.votar(otra, DOS)
    segunda = lab.votar(otra, OTRO_DOS).json()
    assert (segunda["estado"], segunda["votos"], segunda["ponderacion"]) == (
        "REVISION_MANUAL",
        2,
        2,
    )
    assert lab.votar(otra, PESADO).json()["estado"] == "APROBADA"


def a_la_vez(*votos: Callable[[], httpx.Response]) -> list[httpx.Response]:
    salida = Barrier(len(votos))

    def correr(voto: Callable[[], httpx.Response]) -> httpx.Response:
        salida.wait()
        return voto()

    with ThreadPoolExecutor(len(votos)) as hilos:
        return list(hilos.map(correr, votos))


def test_votos_simultaneos_no_se_pierden_ni_se_duplican(lab: Lab) -> None:
    lab.configurar("niveles", exigiendo(aprobacionesRequeridas=2))
    for _ in range(5):
        solicitud = lab.solicitud(8000)
        respuestas = a_la_vez(
            lambda s=solicitud: lab.votar(s, DOS),
            lambda s=solicitud: lab.votar(s, OTRO_DOS),
        )
        assert [r.status_code for r in respuestas] == [200, 200], respuestas
        assert sorted(r.json()["estado"] for r in respuestas) == [
            "APROBADA",
            "REVISION_MANUAL",
        ]
        # Doble envío de la misma persona
        solicitud = lab.solicitud(8000)
        respuestas = a_la_vez(*[lambda s=solicitud: lab.votar(s, DOS)] * 2)
        assert sorted(r.status_code for r in respuestas) == [200, 409]
        assert (len(lab.votos(solicitud)), lab.estado(solicitud)) == (
            1,
            "REVISION_MANUAL",
        )


# --- Órganos ---------------------------------------------------------------------


def test_sujeto_a_cupo_solo_lo_decide_el_consejo(lab: Lab) -> None:
    solicitud = lab.sujeto_a_cupo(lab.solicitud(3000))
    datos = lab.expediente(solicitud, CONSEJERA).json()
    assert (datos["organosRequeridos"], datos["motivos"]) == (
        [CONSEJO],
        ["MONTO", "SUJETO_CUPO"],
    )
    for quien in (DOS, GERENTE):
        assert codigo(lab.votar(solicitud, quien)) == "APROBACION_ORGANO_REQUERIDA"
    assert lab.votar(solicitud, CONSEJERA).json()["estado"] == "APROBADA"
    voto = lab.votos(solicitud)[0]
    assert (voto.Organo, json.loads(voto.Motivos)["motivos"]) == (
        CONSEJO,
        ["MONTO", "SUJETO_CUPO"],
    )


def test_consejo_incompleto_no_se_completa_con_otros(lab: Lab) -> None:
    """Se piden dos firmas del Consejo y solo hay una persona en él."""
    lab.configurar("niveles", exigiendo(aprobacionesRequeridas=2))
    lab.configurar(
        "aprobadores", [f for f in APROBADORES if f["idUsuario"] != CONSEJERO]
    )
    solicitud = lab.sujeto_a_cupo(lab.solicitud(3000))
    assert lab.votar(solicitud, CONSEJERA).json()["estado"] == "REVISION_MANUAL"
    assert codigo(lab.votar(solicitud, CONSEJERA)) == "DECISION_DUPLICADA"
    for quien in (DOS, PESADO, GERENTE):
        assert codigo(lab.votar(solicitud, quien)) == "APROBACION_ORGANO_REQUERIDA"
    assert lab.estado(solicitud) == "REVISION_MANUAL"
    # Al completar el órgano, la misma votación termina
    lab.configurar("aprobadores", APROBADORES)
    assert lab.votar(solicitud, CONSEJERO).json()["estado"] == "APROBADA"


def test_tope_de_la_gerencia(lab: Lab) -> None:
    assert codigo(lab.votar(lab.solicitud(20001), GERENTE)) == "NIVEL_INSUFICIENTE"
    assert lab.votar(lab.solicitud(20000), GERENTE).json()["estado"] == "APROBADA"


def revision_de_condiciones(lab: Lab, solicitud: int) -> tuple[int, int]:
    """Crédito desembolsado de una solicitud ya aprobada, con una propuesta pendiente."""
    version, plan = lab.sql(
        "SELECT VersionPlan,PlanEstructurado FROM Credito.CreditoPlanDocumento "
        "WHERE IdSolicitud=?",
        solicitud,
    )[0]
    monto = lab.sql(
        "SELECT Monto FROM Credito.CreditoSolicitud WHERE IdSolicitud=?", solicitud
    )[0][0]
    lab.sql("ALTER TABLE Credito.CreditoPlanAmortizacion NOCHECK CONSTRAINT ALL")
    lab.insertar(
        "Credito.CreditoPlanAmortizacion",
        IdSolicitud=solicitud,
        Version=version,
        EsVigente=1,
    )
    lab.insertar(
        "Credito.Credito",
        IdCredito=solicitud,
        NumeroCredito=f"QA-{solicitud}",
        IdSolicitud=solicitud,
        IdCliente=solicitud,
        IdAgencia="001",
        MontoOriginal=monto,
        CapitalPendiente=monto,
        Estado="VIGENTE",
        FechaDesembolso=hoy(),
        CreadoPor=ASESOR,
    )
    lab.insertar(
        "Credito.CreditoRevisionSolicitud",
        IdRevision=solicitud,
        IdCredito=solicitud,
        IdSolicitud=solicitud,
        VersionPlanOrigen=version,
        Referencia=str(uuid4()),
        Tipo="Refinanciacion",
        PlazoMeses=24,
        CapitalizaInteres=0,
        Motivo="QA",
        Capital=monto,
        InteresCapitalizado=0,
        PlanPropuesto=plan,
        NivelRequerido=1,
        AprobacionesRequeridas=1,
        FechaContable=hoy(),
        CreadoPor=ASESOR,
        Estado="PENDIENTE",
    )
    return solicitud, solicitud


@pytest.mark.parametrize("original_del_consejo", [False, True])
def test_refinanciamiento_lo_decide_consejo_o_gerencia(
    lab: Lab, original_del_consejo: bool
) -> None:
    solicitud = lab.solicitud(3000)
    if original_del_consejo:
        lab.votar(lab.sujeto_a_cupo(solicitud), CONSEJERA)
        lab.sql("DELETE Clientes.ClienteRelacion WHERE IdCliente=?", solicitud)
    else:
        lab.votar(solicitud, UNO)
    credito, revision = revision_de_condiciones(lab, solicitud)

    def decidir(quien: int) -> httpx.Response:
        return lab.pedir(
            "POST",
            f"{API}/{credito}/refinanciaciones/{revision}/decision",
            quien,
            json={"decision": "APROBAR", "observacion": "Prueba QA"},
        )

    assert codigo(decidir(DOS)) == "APROBACION_ORGANO_REQUERIDA"
    if original_del_consejo:
        # Lo que aprobó el Consejo no lo modifica la Gerencia
        assert codigo(decidir(GERENTE)) == "APROBACION_ORGANO_REQUERIDA"
    respuesta = decidir(CONSEJERO if original_del_consejo else GERENTE)
    assert respuesta.status_code == 200, respuesta.text
    datos = respuesta.json()
    assert datos["estado"] == "PENDIENTE_APLICACION"
    assert ("ORIGINAL_CONSEJO" in datos["motivos"]) is original_del_consejo
    evento = next(
        f
        for f in lab.auditoria(respuesta)
        if f.CodigoEvento == "CRE_REFINANCIACION_DECISION"
    )
    assert json.loads(evento.Cambios)["organo"] == (
        CONSEJO if original_del_consejo else "Gerencia"
    )


# --- Encargos --------------------------------------------------------------------


def test_encargo_usa_el_nivel_del_delegante_y_no_vota_dos_veces(lab: Lab) -> None:
    lab.configurar("niveles", exigiendo(aprobacionesRequeridas=2))
    solicitud = lab.solicitud(8000)
    assert codigo(lab.votar(solicitud, SUSTITUTO)) == "SIN_PERMISO"
    lab.encargo(PESADO)
    respuesta = lab.votar(solicitud, SUSTITUTO)
    assert respuesta.status_code == 200, respuesta.text
    voto = lab.votos(solicitud)[0]
    assert (voto.UsuarioID, voto.IdDelegante, voto.NivelJerarquia) == (
        SUSTITUTO,
        PESADO,
        2,
    )
    assert voto.Ponderacion == 2
    # El puesto ya votó: ni el titular ni quien le reemplaza suman otra firma
    for quien in (PESADO, SUSTITUTO):
        assert codigo(lab.votar(solicitud, quien)) == "DECISION_DUPLICADA"
    assert lab.votar(solicitud, DOS).json()["estado"] == "APROBADA"


def test_el_puesto_en_el_consejo_no_se_encarga(lab: Lab) -> None:
    lab.encargo(CONSEJERA)
    solicitud = lab.sujeto_a_cupo(lab.solicitud(3000))
    assert codigo(lab.votar(solicitud, SUSTITUTO)) == "APROBACION_ORGANO_REQUERIDA"


@pytest.mark.parametrize("caso", ["vencido", "futuro", "revocado"])
def test_encargo_fuera_de_vigencia_no_decide(lab: Lab, caso: str) -> None:
    dia = timedelta(1)
    lab.encargo(
        DOS,
        **{
            "vencido": {"Desde": hoy() - 5 * dia, "Hasta": hoy() - dia},
            "futuro": {"Desde": hoy() + dia, "Hasta": hoy() + 5 * dia},
            "revocado": {"RevocadoPor": ADMIN, "FechaRevocacionUTC": hoy()},
        }[caso],
    )
    assert codigo(lab.votar(lab.solicitud(8000), SUSTITUTO)) == "SIN_PERMISO"


# --- Configuración: doble aprobación y vigencias -----------------------------------


def test_la_configuracion_la_aprueba_otra_persona(lab: Lab) -> None:
    nuevos = exigiendo(nivelJerarquiaMinimo=2)
    sin_permiso = lab.proponer("niveles", nuevos, hoy(), DOS)
    assert (sin_permiso.status_code, codigo(sin_permiso)) == (403, "SIN_PERMISO")
    propuesta = lab.proponer("niveles", nuevos, hoy())
    assert propuesta.status_code == 202, propuesta.text
    id_ = propuesta.json()["idSolicitud"]
    # Mientras no se apruebe, rige la anterior
    assert lab.votar(lab.solicitud(3000), UNO).status_code == 200

    propia = lab.aprobar_cambio(id_, ADMIN)
    assert (propia.status_code, codigo(propia)) == (403, "APROBADOR_ES_SOLICITANTE")
    eventos = {(f.CodigoEvento, f.Resultado) for f in lab.auditoria(propia)}
    assert ("APR_AUTOAPROBACION_INTENTO", "Fallido") in eventos

    aprobada = lab.aprobar_cambio(id_, OTRO_ADMIN)
    assert aprobada.status_code == 200, aprobada.text
    assert codigo(lab.votar(lab.solicitud(3000), UNO)) == "NIVEL_INSUFICIENTE"
    evento = next(
        f
        for f in lab.auditoria(aprobada)
        if f.CodigoEvento == "CRE_CONFIGURACION_PROGRAMADA"
    )
    cambios = json.loads(evento.Cambios)
    assert (evento.UsuarioID, evento.IdObjetivo) == (OTRO_ADMIN, "niveles:0")
    assert cambios["solicitante"] == llave(A, ADMIN)
    assert [f["nivelJerarquiaMinimo"] for f in cambios["antes"]["filas"]] == [1, 2]
    assert [f["nivelJerarquiaMinimo"] for f in cambios["despues"]["filas"]] == [2, 2]


def test_vigencia_futura_y_versiones(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    manana = hoy() + timedelta(1)
    pasada = lab.proponer("niveles", NIVELES, hoy() - timedelta(1))
    assert (pasada.status_code, codigo(pasada)) == (422, "VIGENCIA_PASADA")
    solapes = [NIVELES[0], {**NIVELES[1], "montoDesde": "4000"}]
    assert codigo(lab.proponer("niveles", solapes, manana)) == "RANGOS_SOLAPADOS"
    hueco = [NIVELES[0], {**NIVELES[1], "montoDesde": "6000"}]
    assert codigo(lab.proponer("niveles", hueco, manana)) == "HUECO_EN_NIVELES"

    propuesta = lab.proponer("niveles", exigiendo(nivelJerarquiaMinimo=2), manana)
    id_ = propuesta.json()["idSolicitud"]
    otra = lab.proponer("niveles", NIVELES, manana)
    assert codigo(otra) == "SOLICITUD_YA_PENDIENTE"
    assert lab.aprobar_cambio(id_, OTRO_ADMIN).status_code == 200
    repetida = lab.proponer("niveles", NIVELES, manana)
    assert codigo(repetida) == "VIGENCIA_SOLAPADA"

    versiones = lab.pedir("GET", f"{API}/configuracion/niveles", ADMIN).json()
    assert [
        (v["vigenciaDesde"], v["vigenciaHasta"]) for v in versiones["versiones"]
    ] == [(manana.isoformat(), None), ("2026-01-01", hoy().isoformat())]
    for fecha, nivel in ((hoy(), 1), (manana, 2)):
        simulado = lab.pedir(
            "GET",
            f"{API}/niveles-aprobacion?monto=3000&fecha={fecha.isoformat()}",
            ADMIN,
        )
        assert simulado.json()["nivelRequerido"] == nivel

    hoy_alcanza, manana_no = lab.solicitud(3000), lab.solicitud(3000)
    assert lab.votar(hoy_alcanza, UNO).status_code == 200
    monkeypatch.setattr(registro_solicitud, "hoy", lambda: manana)
    assert codigo(lab.votar(manana_no, UNO)) == "NIVEL_INSUFICIENTE"
    assert lab.votar(manana_no, DOS).status_code == 200


def test_una_exigencia_que_sube_descarta_la_firma_menor(lab: Lab) -> None:
    lab.configurar("niveles", exigiendo(aprobacionesRequeridas=2))
    solicitud = lab.solicitud(3000)
    lab.votar(solicitud, UNO)
    lab.configurar(
        "niveles", exigiendo(aprobacionesRequeridas=2, nivelJerarquiaMinimo=2)
    )
    assert lab.votar(solicitud, DOS).json()["votos"] == 1
    assert lab.votar(solicitud, OTRO_DOS).json()["estado"] == "APROBADA"


# --- Auditoría -------------------------------------------------------------------


def test_la_decision_llega_a_la_auditoria_con_su_codigo_de_soporte(lab: Lab) -> None:
    solicitud = lab.sujeto_a_cupo(lab.solicitud(3000))
    rechazada = lab.votar(solicitud, GERENTE)
    assert rechazada.json()["traceId"] == rechazada.headers["X-Request-Id"]
    fallos = [f for f in lab.auditoria(rechazada) if f.CodigoEvento == "CRE_DECISION"]
    assert [(f.Resultado, f.UsuarioID) for f in fallos] == [("Fallido", GERENTE)]
    assert "APROBACION_ORGANO_REQUERIDA" in fallos[0].Descripcion

    aprobada = lab.votar(solicitud, CONSEJERA)
    eventos = {f.CodigoEvento: f for f in lab.auditoria(aprobada)}
    assert set(eventos) == {"CRE_DECISION", "CRE_PLAN_GUARDADO"}
    decision = eventos["CRE_DECISION"]
    assert (
        decision.IdEntidad,
        decision.Resultado,
        decision.UsuarioID,
        decision.IdAgencia,
        decision.IdObjetivo,
    ) == (A, "Exitoso", CONSEJERA, "001", str(solicitud))
    cambios = json.loads(decision.Cambios)
    esperado = {
        "estado": "APROBADA",
        "decision": "APROBAR",
        "nivel": 5,
        "organo": CONSEJO,
        "ponderacion": 1,
        "motivos": ["MONTO", "SUJETO_CUPO"],
    }
    assert {k: cambios[k] for k in esperado} == esperado
    # Ni la identificación de quien pide ni la de quien decide
    assert not {f"QAC{solicitud}", cedula(CONSEJERA)} & set(
        re.findall(r"\w+", decision.Cambios + decision.Descripcion)
    )


def test_un_voto_no_se_modifica_ni_se_borra(lab: Lab) -> None:
    solicitud = lab.solicitud(3000)
    lab.votar(solicitud, UNO)
    for sql in (
        "UPDATE Credito.CreditoAprobacion SET NivelJerarquia=9 WHERE IdSolicitud=?",
        "DELETE Credito.CreditoAprobacion WHERE IdSolicitud=?",
    ):
        with pytest.raises(Exception, match="El voto no se modifica ni se elimina"):
            lab.sql(sql, solicitud)
    assert lab.votos(solicitud)[0].NivelJerarquia == 1


# --- Aislamiento entre cooperativas ------------------------------------------------


def test_cada_cooperativa_ve_y_decide_solo_lo_suyo(lab: Lab) -> None:
    ajena = lab.solicitud(3000, A)
    for respuesta in (lab.votar(ajena, DOS, B), lab.expediente(ajena, DOS, B)):
        assert (respuesta.status_code, codigo(respuesta)) == (
            404,
            "SOLICITUD_NO_ENCONTRADA",
        )
    # El intento se audita en la cooperativa de quien lo hizo, no en la otra
    intento = lab.votar(ajena, DOS, B)
    assert [f.IdEntidad for f in lab.auditoria(intento, B)] == [B]
    assert lab.auditoria(intento, A) == []
    assert (lab.estado(ajena), lab.votos(ajena)) == ("REVISION_MANUAL", [])


def test_mismos_identificadores_en_dos_cooperativas(lab: Lab) -> None:
    """Misma persona, solicitud y monto por número: cada una con sus reglas."""
    lab.configurar("niveles", exigiendo(nivelJerarquiaMinimo=5), B)
    en_a = lab.solicitud(3000, A)
    global _NUMEROS
    siguientes, _NUMEROS = _NUMEROS, iter([en_a])
    en_b = lab.solicitud(3000, B)
    _NUMEROS = siguientes
    assert en_a == en_b

    assert codigo(lab.votar(en_b, UNO, B)) == "NIVEL_INSUFICIENTE"
    respuesta = lab.votar(en_a, UNO, A)
    assert respuesta.json()["estado"] == "APROBADA"
    assert (lab.estado(en_a, A), lab.estado(en_b, B)) == (
        "APROBADA",
        "REVISION_MANUAL",
    )
    assert (len(lab.votos(en_a, A)), lab.votos(en_b, B)) == (1, [])
    assert {f.IdEntidad for f in lab.auditoria(respuesta, A)} == {A}
    assert lab.auditoria(respuesta, B) == []


def test_la_configuracion_no_cruza_de_cooperativa(lab: Lab) -> None:
    id_ = lab.proponer("niveles", exigiendo(nivelJerarquiaMinimo=5), hoy()).json()[
        "idSolicitud"
    ]
    ajena = lab.aprobar_cambio(id_, OTRO_ADMIN, B)
    assert (ajena.status_code, codigo(ajena)) == (404, "SOLICITUD_NO_ENCONTRADA")
    assert lab.aprobar_cambio(id_, OTRO_ADMIN, A).status_code == 200
    ruta = f"{API}/niveles-aprobacion?monto=3000"
    assert lab.pedir("GET", ruta, ADMIN, A).json()["nivelRequerido"] == 5
    assert lab.pedir("GET", ruta, ADMIN, B).json()["nivelRequerido"] == 1


def test_sin_cooperativa_en_la_conexion_no_se_ve_nada(
    lab: Lab, bases: dict[str, str]
) -> None:
    """RLS por debajo de la aplicación."""
    solicitud = lab.solicitud(3000)
    lab.votar(solicitud, UNO)
    motor: Engine = create_engine(BASE.format(bases["cooperativa"]), poolclass=NullPool)
    for contexto, visibles in ((None, 0), (B, 0), (A, 1)):
        with motor.connect() as c:
            if contexto is not None:
                c.exec_driver_sql(
                    "EXEC sys.sp_set_session_context N'IdEntidad',?", (contexto,)
                )
            for tabla in ("CreditoSolicitud", "CreditoAprobacion"):
                assert (
                    c.exec_driver_sql(
                        f"SELECT COUNT(*) FROM Credito.{tabla} WHERE IdSolicitud=?",  # nosec B608
                        (solicitud,),
                    ).scalar_one()
                    == visibles
                ), (tabla, contexto)
