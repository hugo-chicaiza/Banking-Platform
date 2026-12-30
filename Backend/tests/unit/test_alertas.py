"""E8-09 · Alertas de seguridad: evaluacion de reglas, revision, triggers y aprobacion."""

import json
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.database.db import seguridad
from app.core.tareas import registro as registro_tareas
from app.main import app
from app.modules.aprobaciones import router as aprobaciones_router
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.registro import Objetivo
from app.modules.auditoria import alertas
from tests.sesion import simular_sesion, usuario_con_roles

BACKEND = Path(__file__).resolve().parents[2]
AHORA = datetime(2026, 12, 3, 15, 12, 0, tzinfo=UTC)


class _Resultado:
    def __init__(self, scalar_val=None, filas=None):
        self._scalar = scalar_val
        self._filas = filas or []

    def scalar_one(self):
        return self._scalar

    def scalar_one_or_none(self):
        return self._scalar

    def mappings(self):
        return self

    def first(self):
        return self._filas[0] if self._filas else None

    def all(self):
        return self._filas


class _MemoriaAlertas:
    """Simula SeguridadDB en memoria para evaluar reglas, listar y revisar alertas."""

    def __init__(self, reglas: list[dict], eventos: list[dict] | None = None):
        self.reglas = {r["Codigo"]: dict(r) for r in reglas}
        self.eventos = list(eventos or [])
        self.alertas: dict[int, dict] = {}
        self.alerta_eventos: list[tuple[int, int]] = []
        self._seq = 0
        self.pendientes: list[dict] = []
        self.falla_evento = False
        self._abierta = False

    def in_transaction(self):
        return self._abierta

    @contextmanager
    def begin(self):
        """Como en la base: si algo falla dentro, nada queda guardado."""
        antes = deepcopy((self.alertas, self.pendientes))
        self._abierta = True
        try:
            yield
        except BaseException:
            self.alertas, self.pendientes = antes
            raise
        finally:
            self._abierta = False

    def execute(self, sql, params=None):
        s = " ".join(str(sql).split())
        p = params or {}

        if s.startswith("INSERT Auditoria.EventoPendiente"):
            if self.falla_evento:
                raise RuntimeError("bandeja no disponible")
            self.pendientes.append(json.loads(p["contenido"]))
            return _Resultado()
        if "FROM Auditoria.ReglaAlerta WHERE Estado = 'A'" in s:
            return _Resultado(
                filas=[r for r in self.reglas.values() if r["Estado"] == "A"]
            )
        if "FROM Auditoria.ReglaAlerta WITH (UPDLOCK, HOLDLOCK)" in s:
            regla = self.reglas.get(p["codigo"])
            return _Resultado(filas=[regla] if regla else [])
        if "FROM Auditoria.ReglaAlerta ORDER BY Codigo" in s:
            return _Resultado(filas=[self.reglas[k] for k in sorted(self.reglas)])
        if s.startswith("UPDATE Auditoria.ReglaAlerta"):
            r = self.reglas[p["codigo"]]
            r["CantidadMinima"] = p["cantidad"]
            r["VentanaMinutos"] = p["ventana"]
            r["AgruparPor"] = p["agrupar_por"]
            r["Estado"] = p["estado"]
            r["FechaActualizacionUTC"] = datetime.now(UTC).replace(tzinfo=None)
            return _Resultado()

        if "FROM Auditoria.vw_Bitacora AS a" in s:
            filtrados = []
            for e in self.eventos:
                if e["CodigoEvento"] != p["codigo_evento"]:
                    continue
                if not (p["inicio"] <= e["FechaHoraUTC"] < p["fin"]):
                    continue
                if (
                    p.get("resultado") is not None
                    and e.get("Resultado") != p["resultado"]
                ):
                    continue
                if p.get("texto") is not None and p["texto"] not in (
                    e.get("Descripcion") or ""
                ):
                    continue
                filtrados.append(e)
            return _Resultado(filas=filtrados)

        if "FROM Auditoria.Alerta WITH (UPDLOCK, HOLDLOCK)" in s and "CodigoRegla" in s:
            for al in self.alertas.values():
                if (
                    al["CodigoRegla"] == p["regla"]
                    and al["ValorGrupo"] == p["grupo"]
                    and al["InicioVentanaUTC"] == p["inicio"]
                ):
                    return _Resultado(scalar_val=al["IdAlerta"])
            return _Resultado(scalar_val=None)

        if s.startswith("INSERT Auditoria.Alerta ("):
            self._seq += 1
            al_id = self._seq
            self.alertas[al_id] = {
                "IdAlerta": al_id,
                "CodigoRegla": p["regla"],
                "NombreRegla": self.reglas[p["regla"]]["Nombre"],
                "ValorGrupo": p["grupo"],
                "InicioVentanaUTC": p["inicio"],
                "FinVentanaUTC": p["fin"],
                "PrimerEventoId": p["primero"],
                "UltimoEventoId": p["ultimo"],
                "CantidadEventos": p["cantidad"],
                "Estado": "Nueva",
                "RevisadaPor": None,
                "NombreRevisor": None,
                "NotaRevision": None,
                "FechaCreacionUTC": datetime.now(UTC).replace(tzinfo=None),
                "FechaRevisionUTC": None,
            }
            return _Resultado(scalar_val=al_id)

        if s.startswith("INSERT Auditoria.AlertaEvento"):
            self.alerta_eventos.append((p["id_alerta"], p["auditoria_id"]))
            return _Resultado()

        if "FROM Auditoria.Alerta WITH (UPDLOCK, HOLDLOCK) WHERE IdAlerta = :id" in s:
            al = self.alertas.get(p["id"])
            return _Resultado(filas=[al] if al else [])

        if s.startswith("UPDATE Auditoria.Alerta SET Estado = 'Revisada'"):
            al = self.alertas[p["id"]]
            if al["Estado"] == "Nueva":
                al["Estado"] = "Revisada"
                al["RevisadaPor"] = p["revisor"]
                al["NombreRevisor"] = f"Usuario {p['revisor']}"
                al["NotaRevision"] = p["nota"]
                al["FechaRevisionUTC"] = datetime.now(UTC).replace(tzinfo=None)
            return _Resultado()

        if "FROM Auditoria.Alerta AS a" in s and "WHERE a.IdAlerta = :id" in s:
            al = self.alertas.get(p["id"])
            return _Resultado(filas=[al] if al else [])

        if "FROM Auditoria.AlertaEvento AS ae" in s:
            ids = {eid for aid, eid in self.alerta_eventos if aid == p["id"]}
            filas = [
                {
                    "IdEvento": None,
                    "Modulo": "seguridad",
                    "Severidad": "Seguridad",
                    "FechaHora": None,
                    "NombreUsuario": None,
                    "Canal": "API",
                    "TipoObjetivo": None,
                    "IdObjetivo": None,
                    "IdCorrelacion": None,
                    "FormatoAnterior": False,
                    **e,
                }
                for e in self.eventos
                if e["AuditoriaID"] in ids
            ]
            return _Resultado(filas=filas)

        if "SELECT COUNT(*) FROM Auditoria.Alerta WHERE Estado = 'Nueva'" in s:
            return _Resultado(
                scalar_val=sum(
                    1 for a in self.alertas.values() if a["Estado"] == "Nueva"
                )
            )
        if "SELECT COUNT(*) FROM Auditoria.Alerta" in s:
            est = p.get("estado")
            return _Resultado(
                scalar_val=sum(
                    1
                    for a in self.alertas.values()
                    if est is None or a["Estado"] == est
                )
            )
        if "FROM Auditoria.Alerta AS a" in s and "OFFSET" in s:
            est = p.get("estado")
            filas = [
                a for a in self.alertas.values() if est is None or a["Estado"] == est
            ]
            filas.sort(
                key=lambda a: (
                    0 if a["Estado"] == "Nueva" else 1,
                    -a["FechaCreacionUTC"].timestamp(),
                    -a["IdAlerta"],
                )
            )
            return _Resultado(filas=filas[p["offset"] : p["offset"] + p["page_size"]])
        raise AssertionError(f"Consulta no esperada en prueba: {s}")


def _reglas_semilla() -> list[dict]:
    ahora = datetime(2026, 12, 3, 0, 0, 0)
    return [
        {
            "Codigo": "ACCESOS_DENEGADOS_USUARIO",
            "Nombre": "Accesos denegados repetidos por usuario",
            "Descripcion": "401/403 repetidos",
            "CodigoEvento": "ACCESO_DENEGADO",
            "FiltroResultado": "Fallido",
            "FiltroTexto": None,
            "CantidadMinima": 5,
            "VentanaMinutos": 15,
            "AgruparPor": "Usuario",
            "Estado": "A",
            "FechaActualizacionUTC": ahora,
        },
        {
            "Codigo": "AUTOAPROBACION_INTENTO",
            "Nombre": "Intento de autoaprobacion",
            "Descripcion": "Autoaprobacion",
            "CodigoEvento": "APR_AUTOAPROBACION_INTENTO",
            "FiltroResultado": "Fallido",
            "FiltroTexto": None,
            "CantidadMinima": 1,
            "VentanaMinutos": 60,
            "AgruparPor": "Usuario",
            "Estado": "A",
            "FechaActualizacionUTC": ahora,
        },
        {
            "Codigo": "LOGIN_FALLIDO_ORIGEN",
            "Nombre": "Inicios de sesion fallidos desde un origen",
            "Descripcion": "Login fallido",
            "CodigoEvento": "LOGIN",
            "FiltroResultado": "Fallido",
            "FiltroTexto": None,
            "CantidadMinima": 5,
            "VentanaMinutos": 15,
            "AgruparPor": "IP",
            "Estado": "A",
            "FechaActualizacionUTC": ahora,
        },
        {
            "Codigo": "REVERSOS_CAJERO_DIA",
            "Nombre": "Reversos acumulados en el dia por operador",
            "Descripcion": "Reversos",
            "CodigoEvento": "REVERSAR_TRANSACCION",
            "FiltroResultado": "Exitoso",
            "FiltroTexto": None,
            "CantidadMinima": 3,
            "VentanaMinutos": 1440,
            "AgruparPor": "Usuario",
            "Estado": "A",
            "FechaActualizacionUTC": ahora,
        },
        {
            "Codigo": "RAFAGA_RECHAZOS_LIMITE",
            "Nombre": "Rafaga de operaciones rechazadas por limite",
            "Descripcion": "Rechazos codigo 61",
            "CodigoEvento": "TRX_RECHAZADA",
            "FiltroResultado": None,
            "FiltroTexto": "codigo=61",
            "CantidadMinima": 5,
            "VentanaMinutos": 10,
            "AgruparPor": "Agencia",
            "Estado": "A",
            "FechaActualizacionUTC": ahora,
        },
        {
            "Codigo": "INTEGRIDAD_BITACORA_ROTA",
            "Nombre": "Fallo de verificacion de integridad",
            "Descripcion": "Integridad rota",
            "CodigoEvento": "AUD_INTEGRIDAD_ROTA",
            "FiltroResultado": "Fallido",
            "FiltroTexto": None,
            "CantidadMinima": 1,
            "VentanaMinutos": 60,
            "AgruparPor": "Ninguno",
            "Estado": "A",
            "FechaActualizacionUTC": ahora,
        },
        {
            "Codigo": "TAREA_O_RELEVO_ATRASADO",
            "Nombre": "Tarea programada o relevo atrasado",
            "Descripcion": "Tarea atrasada",
            "CodigoEvento": "SIS_TAREA_SIN_EJECUTAR",
            "FiltroResultado": "Fallido",
            "FiltroTexto": None,
            "CantidadMinima": 1,
            "VentanaMinutos": 60,
            "AgruparPor": "Ninguno",
            "Estado": "A",
            "FechaActualizacionUTC": ahora,
        },
    ]


def _evento(
    auditoria_id: int,
    codigo: str,
    *,
    resultado: str = "Fallido",
    usuario: int | None = None,
    ip: str | None = None,
    agencia: str | None = None,
    descripcion: str = "",
) -> dict:
    return {
        "AuditoriaID": auditoria_id,
        "CodigoEvento": codigo,
        "FechaHoraUTC": AHORA.replace(tzinfo=None),
        "UsuarioID": usuario,
        "DireccionIP": ip,
        "IdAgencia": agencia,
        "Resultado": resultado,
        "Descripcion": descripcion,
    }


@pytest.mark.parametrize(
    ("codigo_regla", "eventos", "grupo_esperado", "cantidad_esperada"),
    [
        (
            "ACCESOS_DENEGADOS_USUARIO",
            [_evento(i, "ACCESO_DENEGADO", usuario=7) for i in range(1, 6)],
            "7",
            5,
        ),
        (
            "AUTOAPROBACION_INTENTO",
            [_evento(10, "APR_AUTOAPROBACION_INTENTO", usuario=12)],
            "12",
            1,
        ),
        (
            "LOGIN_FALLIDO_ORIGEN",
            [_evento(20 + i, "LOGIN", ip="198.51.100.10") for i in range(5)],
            "198.51.100.10",
            5,
        ),
        (
            "REVERSOS_CAJERO_DIA",
            [
                _evento(
                    30 + i,
                    "REVERSAR_TRANSACCION",
                    resultado="Exitoso",
                    descripcion="usuario=user_cajero1 transaccion=99 motivo=error",
                )
                for i in range(3)
            ],
            "user_cajero1",
            3,
        ),
        (
            "RAFAGA_RECHAZOS_LIMITE",
            [
                _evento(
                    40 + i,
                    "TRX_RECHAZADA",
                    agencia="001",
                    descripcion="operacion=Retiro codigo=61",
                )
                for i in range(5)
            ],
            "001",
            5,
        ),
        (
            "INTEGRIDAD_BITACORA_ROTA",
            [_evento(50, "AUD_INTEGRIDAD_ROTA")],
            "GLOBAL",
            1,
        ),
        (
            "TAREA_O_RELEVO_ATRASADO",
            [_evento(60, "SIS_TAREA_SIN_EJECUTAR")],
            "GLOBAL",
            1,
        ),
    ],
)
def test_evaluacion_de_cada_regla_sembrada_e_idempotencia(
    codigo_regla, eventos, grupo_esperado, cantidad_esperada
):
    db = _MemoriaAlertas(_reglas_semilla(), eventos)

    primera = alertas.evaluar_alertas(db, AHORA)  # type: ignore[arg-type]
    segunda = alertas.evaluar_alertas(db, AHORA)  # type: ignore[arg-type]

    assert primera.modificados == 1
    assert segunda.modificados == 0
    assert len(db.alertas) == 1
    alerta = db.alertas[1]
    assert alerta["CodigoRegla"] == codigo_regla
    assert alerta["ValorGrupo"] == grupo_esperado
    assert alerta["CantidadEventos"] == cantidad_esperada
    assert len(db.alerta_eventos) == cantidad_esperada


def test_autoaprobacion_genera_alerta():
    db = _MemoriaAlertas(
        _reglas_semilla(),
        [_evento(101, "APR_AUTOAPROBACION_INTENTO", usuario=42)],
    )
    res = alertas.evaluar_alertas(db, AHORA)  # type: ignore[arg-type]
    assert res.modificados == 1
    assert db.alertas[1]["CodigoRegla"] == "AUTOAPROBACION_INTENTO"
    assert db.alertas[1]["ValorGrupo"] == "42"


def test_tarea_atrasada_genera_alerta():
    db = _MemoriaAlertas(
        _reglas_semilla(),
        [
            _evento(
                201, "SIS_TAREA_SIN_EJECUTAR", descripcion="tarea=AUD_EVALUAR_ALERTAS"
            )
        ],
    )
    res = alertas.evaluar_alertas(db, AHORA)  # type: ignore[arg-type]
    assert res.modificados == 1
    assert db.alertas[1]["CodigoRegla"] == "TAREA_O_RELEVO_ATRASADO"


def test_alerta_revisada_conserva_eventos_revisor_nota_y_no_se_elimina():
    db = _MemoriaAlertas(
        _reglas_semilla(),
        [_evento(301, "AUD_INTEGRIDAD_ROTA")],
    )
    alertas.evaluar_alertas(db, AHORA)  # type: ignore[arg-type]

    admin = replace(usuario_con_roles("ADMIN"), id_interno=15, id_agencia="001")
    simular_sesion(app, admin)
    app.dependency_overrides[seguridad] = lambda: db
    try:
        client = TestClient(app)
        rev = client.post(
            "/api/v1/auditoria/alertas/1/revision",
            json={"nota": "Verificado con equipo de seguridad"},
        )
        assert rev.status_code == 200
        assert rev.headers["Cache-Control"] == "no-store"
        cuerpo = rev.json()
        assert cuerpo["estado"] == "Revisada"
        assert cuerpo["revisadaPor"] == 15
        assert cuerpo["notaRevision"] == "Verificado con equipo de seguridad"
        (evento,) = db.pendientes
        assert (evento["codigo"], evento["tablaAfectada"], evento["idObjetivo"]) == (
            "AUD_ALERTA_REVISION",
            "Auditoria.Alerta",
            "1",
        )
        assert evento["resultado"] == "Exitoso"
        assert evento["correlacion"] == rev.headers["X-Request-Id"]
        # La nota es texto libre: queda en la alerta, no en la bitácora
        assert "Verificado" not in json.dumps(evento, ensure_ascii=False)

        det = client.get("/api/v1/auditoria/alertas/1")
        assert det.status_code == 200
        assert det.headers["Cache-Control"] == "no-store"
        detalle = det.json()
        assert detalle["estado"] == "Revisada"
        assert detalle["notaRevision"] == "Verificado con equipo de seguridad"
        assert [ev["id"] for ev in detalle["eventos"]] == [301]
    finally:
        app.dependency_overrides.clear()

    migracion = (
        BACKEND / "migrations/seguridad/202612041400_e809_alertas_seguridad.up.sql"
    ).read_text(encoding="utf-8")
    assert "trg_Alerta_NoEliminar" in migracion
    assert "AFTER DELETE" in migracion
    assert "THROW 57951" in migracion
    assert "trg_AlertaEvento_NoEliminar" in migracion
    assert "THROW 57952" in migracion


@pytest.fixture
def revisable():
    db = _MemoriaAlertas(_reglas_semilla(), [_evento(301, "AUD_INTEGRIDAD_ROTA")])
    alertas.evaluar_alertas(db, AHORA)  # type: ignore[arg-type]
    simular_sesion(app, usuario_con_roles("ADMIN"))
    app.dependency_overrides[seguridad] = lambda: db
    yield db
    app.dependency_overrides.clear()


_REVISION = "/api/v1/auditoria/alertas/1/revision"


def test_sin_su_evento_la_revision_no_se_guarda(revisable, eventos_auditados):
    revisable.falla_evento = True
    respuesta = TestClient(app, raise_server_exceptions=False).post(
        _REVISION, json={"nota": "Nota reservada"}
    )
    assert respuesta.status_code == 500
    assert revisable.alertas[1]["Estado"] == "Nueva" and revisable.pendientes == []
    (fallo,) = [e for e in eventos_auditados if e.accion == "AUD_ALERTA_REVISION"]
    assert fallo.resultado == "Fallido" and "reservada" not in str(fallo)


def test_una_revision_rechazada_no_deja_evento_de_exito(revisable):
    cliente = TestClient(app)
    assert cliente.post(_REVISION, json={"nota": "a", "estado": "X"}).status_code == 400
    assert revisable.alertas[1]["Estado"] == "Nueva"
    otra = cliente.post(_REVISION.replace("/1/", "/9/"), json={"nota": "a"})
    assert (otra.status_code, otra.json()["code"]) == (404, "ALERTA_NO_ENCONTRADA")
    assert cliente.post(_REVISION, json={"nota": "a"}).status_code == 200
    repetida = cliente.post(_REVISION, json={"nota": "b"})
    assert (repetida.status_code, repetida.json()["code"]) == (
        409,
        "ALERTA_YA_REVISADA",
    )
    assert len(revisable.pendientes) == 1


def test_cambio_regla_devuelve_202_y_aplica_tras_aprobacion(monkeypatch):
    db = _MemoriaAlertas(_reglas_semilla())
    solicitudes: list[dict] = []

    class _ColaFalsa:
        def solicitar(self, actor, codigo, objetivo, contenido, hoy, contexto):
            solicitudes.append(
                {
                    "id": 9001,
                    "actor": actor,
                    "codigo": codigo,
                    "objetivo": objetivo,
                    "contenido": contenido,
                }
            )
            return 9001

    admin = replace(
        usuario_con_roles("ADMIN"),
        id_interno=10,
        id_agencia="001",
        id_organizacion="org_test",
    )
    simular_sesion(app, admin)
    monkeypatch.setattr(
        aprobaciones_router.identidad,
        "vigente",
        lambda u, org: Actor(u, org, "Admin", 10, ("ADMIN",), frozenset(), ("001",)),
    )
    app.dependency_overrides[aprobaciones_router.servicio] = lambda: _ColaFalsa()
    try:
        client = TestClient(app)
        resp = client.put(
            "/api/v1/auditoria/reglas-alerta/LOGIN_FALLIDO_ORIGEN",
            json={
                "cantidadMinima": 8,
                "ventanaMinutos": 30,
                "agruparPor": "IP",
                "estado": "A",
            },
        )
        assert resp.status_code == 202
        assert resp.headers["Cache-Control"] == "no-store"
        assert resp.json() == {
            "idSolicitud": 9001,
            "estado": "Pendiente",
            "requiereAprobacion": True,
        }
    finally:
        app.dependency_overrides.clear()

    # Antes de aprobar, la regla conserva sus valores originales
    assert db.reglas["LOGIN_FALLIDO_ORIGEN"]["CantidadMinima"] == 5
    assert db.reglas["LOGIN_FALLIDO_ORIGEN"]["VentanaMinutos"] == 15

    # Tras aprobar, el manejador registrado aplica los nuevos valores
    op = registro_inicial().obtener("AUD-REGLA-ALERTA", "ReglaAlerta")
    assert op.permiso_aprobacion == "parametros:aprobar"
    assert op.roles_ejecucion == frozenset({"ADMIN"})
    op.manejador.aplicar(
        db,  # type: ignore[arg-type]
        Objetivo("ReglaAlerta", "LOGIN_FALLIDO_ORIGEN", None),
        solicitudes[0]["contenido"],
        "user_admin",
        9001,
    )
    assert db.reglas["LOGIN_FALLIDO_ORIGEN"]["CantidadMinima"] == 8
    assert db.reglas["LOGIN_FALLIDO_ORIGEN"]["VentanaMinutos"] == 30


def test_tarea_evaluar_alertas_esta_registrada():
    assert "AUD_EVALUAR_ALERTAS" in registro_tareas.TAREAS
    assert "AUD_EVALUAR_ALERTAS" in registro_tareas.codigos()
