"""Pruebas unitarias de E8-08: monitor de tareas programadas y reporte SIS-01."""

import re
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.database.db import cooperativa, seguridad
from app.core.security import modulos
from app.core.tareas import ejecutor, registro
from app.core.tareas.ejecutor import Conteo, Tarea, TareaEnCurso
from app.main import app
from app.modules.reportes import definicion
from app.modules.reportes import repository as reportes_repo
from app.modules.reportes import tareas as reporte_tareas
from app.modules.sistema import repository as sistema_repo
from tests.sesion import simular_sesion, usuario_con_roles

BASE = "/api/v1/sistema/tareas"
BACKEND = Path(__file__).resolve().parents[2]


class _FakeResult:
    def __init__(
        self,
        rows: list[dict[str, Any]] | None = None,
        scalar: Any = None,
        rowcount: int = 0,
    ):
        self.rowcount = rowcount
        self._rows = rows or []
        self._scalar = scalar

    def mappings(self) -> "_FakeResult":
        return self

    def all(self) -> list[dict[str, Any]]:
        return list(self._rows)

    def first(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None

    def scalar_one(self) -> Any:
        return self._scalar


class _FakeSegConn:
    def __init__(
        self,
        tareas: list[dict[str, Any]],
        ejecuciones: list[dict[str, Any]],
    ) -> None:
        self.tareas = tareas
        self.ejecuciones = ejecuciones

    def commit(self) -> None:
        self.commits = getattr(self, "commits", 0) + 1

    def rollback(self) -> None:
        pass

    def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> _FakeResult:
        sql = str(stmt)
        p = params or {}
        if (
            "FROM Sistema.TareaEjecucion AS e" in sql
            and "JOIN Sistema.Tarea AS t" in sql
        ):
            modulos = {t["Codigo"]: t["Modulo"] for t in self.tareas}
            filtradas = [
                {**e, "Modulo": modulos.get(e["Codigo"], "")}
                for e in sorted(
                    self.ejecuciones, key=lambda x: x["IdEjecucion"], reverse=True
                )
                if (p.get("codigo") is None or e["Codigo"] == p["codigo"])
                and (p.get("resultado") is None or e["Resultado"] == p["resultado"])
            ]
            return _FakeResult(filtradas)
        if "MERGE Sistema.TareaEntidad" in sql and "estado" in p:
            for t in self.tareas:
                if t["Codigo"] == p["codigo"] and t["Estado"] == p["anterior"]:
                    t["Estado"] = p["estado"]
                    return _FakeResult(rowcount=1)
            return _FakeResult(rowcount=0)
        if "MERGE Sistema.TareaEntidad" in sql:
            for t in self.tareas:
                if t["Codigo"] == p["codigo"]:
                    t["HorarioHora"] = p["hora"]
                    t["HorarioIntervaloSeg"] = p["intervalo"]
                    t["Programacion"] = p["programacion"]
            return _FakeResult(rowcount=1)
        if "WITH ultimas AS" in sql:
            por_codigo: dict[str, dict[str, Any]] = {}
            for ej in sorted(self.ejecuciones, key=lambda x: x["IdEjecucion"]):
                por_codigo[ej["Codigo"]] = ej
            return _FakeResult(list(por_codigo.values()))
        if re.search(r"FROM Sistema\.Tarea\b", sql) and "WHERE Codigo = :codigo" in sql:
            return _FakeResult(
                [t for t in self.tareas if t["Codigo"] == p.get("codigo")]
            )
        if re.search(r"FROM Sistema\.Tarea\b", sql):
            return _FakeResult(
                sorted(self.tareas, key=lambda t: (t["Modulo"], t["Codigo"]))
            )
        if "SELECT COUNT(*)" in sql and "FROM Sistema.TareaEjecucion" in sql:
            filas = [e for e in self.ejecuciones if e["Codigo"] == p.get("codigo")]
            return _FakeResult(scalar=len(filas))
        if "SELECT TOP (1) *" in sql and "FROM Sistema.TareaEjecucion" in sql:
            filas = sorted(
                [e for e in self.ejecuciones if e["Codigo"] == p.get("codigo")],
                key=lambda x: x["IdEjecucion"],
                reverse=True,
            )
            return _FakeResult(filas[:1])
        if "FROM Sistema.TareaEjecucion" in sql:
            filas = sorted(
                [e for e in self.ejecuciones if e["Codigo"] == p.get("codigo")],
                key=lambda x: x["IdEjecucion"],
                reverse=True,
            )
            offset = int(p.get("offset", 0))
            limit = int(p.get("page_size", 25))
            return _FakeResult(filas[offset : offset + limit])
        raise AssertionError(f"SQL no simulado: {sql}")


@pytest.fixture
def estado_base() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    tareas = [
        {
            "Codigo": "SIS_VIGILANTE",
            "Descripcion": "Vigilante de ventanas",
            "Modulo": "Sistema",
            "Programacion": "cada 5 min",
            "Estado": "A",
            "PermiteManual": False,
            "VentanaEsperadaMin": 15,
        },
        {
            "Codigo": "CTA_INACTIVIDAD",
            "Descripcion": "Marca cuentas inactivas",
            "Modulo": "Cuentas",
            "Programacion": "diaria",
            "Estado": "A",
            "PermiteManual": True,
            "VentanaEsperadaMin": 1500,
        },
        {
            "Codigo": "AUD_VERIFICAR_INTEGRIDAD",
            "Descripcion": "Verifica cadena de bitácora",
            "Modulo": "Auditoria",
            "Programacion": "diaria",
            "Estado": "A",
            "PermiteManual": True,
            "VentanaEsperadaMin": 1500,
        },
    ]
    ejecuciones = [
        {
            "IdEjecucion": 1,
            "Codigo": "SIS_VIGILANTE",
            "InicioUTC": datetime(2026, 12, 3, 10, 0, tzinfo=UTC),
            "FinUTC": datetime(2026, 12, 3, 10, 0, 2, tzinfo=UTC),
            "Resultado": "Exitoso",
            "Procesados": 0,
            "Modificados": 0,
            "CodigoError": None,
            "EjecutadaPor": None,
            "Motivo": None,
        },
        {
            "IdEjecucion": 2,
            "Codigo": "CTA_INACTIVIDAD",
            "InicioUTC": datetime(2026, 12, 3, 5, 5, tzinfo=UTC),
            "FinUTC": datetime(2026, 12, 3, 5, 5, 4, tzinfo=UTC),
            "Resultado": "Fallido",
            "Procesados": 10,
            "Modificados": 0,
            "CodigoError": "TAREA_ERROR",
            "EjecutadaPor": None,
            "Motivo": None,
        },
        {
            "IdEjecucion": 3,
            "Codigo": "AUD_VERIFICAR_INTEGRIDAD",
            "InicioUTC": datetime(2026, 12, 3, 6, 0, tzinfo=UTC),
            "FinUTC": datetime(2026, 12, 3, 6, 0, 5, tzinfo=UTC),
            "Resultado": "Parcial",
            "Procesados": 120,
            "Modificados": 0,
            "CodigoError": "TAREA_PARCIAL",
            "EjecutadaPor": None,
            "Motivo": None,
        },
    ]
    return tareas, ejecuciones


@pytest.fixture
def cliente(estado_base):
    tareas, ejecuciones = estado_base
    conn = _FakeSegConn(tareas, ejecuciones)
    app.dependency_overrides[seguridad] = lambda: conn
    yield TestClient(app), conn
    app.dependency_overrides.clear()


def test_listar_tareas_ordena_fallidas_primero_e_incluye_permite_manual(cliente):
    http, _ = cliente
    simular_sesion(app, usuario_con_roles("AUDITOR"))

    r = http.get(BASE)

    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    items = r.json()
    assert [i["codigo"] for i in items] == [
        "CTA_INACTIVIDAD",
        "AUD_VERIFICAR_INTEGRIDAD",
        "SIS_VIGILANTE",
    ]
    assert items[0]["ultimaEjecucion"]["resultado"] == "Fallido"
    assert items[0]["permiteManual"] is True
    assert items[2]["permiteManual"] is False


def test_historial_ejecuciones_paginado_y_404(cliente):
    http, _ = cliente
    simular_sesion(app, usuario_con_roles("ADMIN"))

    ok = http.get(
        f"{BASE}/CTA_INACTIVIDAD/ejecuciones", params={"page": 1, "pageSize": 10}
    )
    assert ok.status_code == 200
    assert ok.headers["cache-control"] == "no-store"
    cuerpo = ok.json()
    assert cuerpo["total"] == 1
    assert cuerpo["items"][0]["idEjecucion"] == 2
    assert cuerpo["items"][0]["duracionMs"] == 4000

    no_existe = http.get(f"{BASE}/NO_EXISTE/ejecuciones")
    assert no_existe.status_code == 404
    assert no_existe.json()["code"] == "TAREA_NO_EXISTE"


def test_roles_consulta_y_ejecucion_manual_403(cliente):
    http, _ = cliente

    simular_sesion(app, usuario_con_roles("SUPERVISOR"))
    assert http.get(BASE).status_code == 403
    assert http.get(f"{BASE}/CTA_INACTIVIDAD/ejecuciones").status_code == 403

    simular_sesion(app, usuario_con_roles("AUDITOR"))
    assert http.get(BASE).status_code == 200
    r_post = http.post(
        f"{BASE}/CTA_INACTIVIDAD/ejecuciones",
        json={"motivo": "Reproceso controlado"},
    )
    assert r_post.status_code == 403
    assert r_post.json()["code"] == "SIN_PERMISO"


def test_ejecucion_manual_rechaza_motivo_invalido_404_y_409(cliente, monkeypatch):
    http, _ = cliente
    simular_sesion(app, usuario_con_roles("ADMIN"))

    corto = http.post(f"{BASE}/CTA_INACTIVIDAD/ejecuciones", json={"motivo": "abc"})
    assert corto.status_code == 400
    assert corto.json()["code"] == "DATOS_INVALIDOS"

    no_existe = http.post(
        f"{BASE}/TAREA_FALSA/ejecuciones", json={"motivo": "Reproceso valido"}
    )
    assert no_existe.status_code == 404
    assert no_existe.json()["code"] == "TAREA_NO_EXISTE"

    no_manual = http.post(
        f"{BASE}/SIS_VIGILANTE/ejecuciones", json={"motivo": "Intentar manual"}
    )
    assert no_manual.status_code == 409
    assert no_manual.json()["code"] == "TAREA_NO_MANUAL"

    monkeypatch.setattr(
        ejecutor,
        "ejecutar",
        lambda *a, **k: (_ for _ in ()).throw(TareaEnCurso("CTA_INACTIVIDAD")),
    )
    en_curso = http.post(
        f"{BASE}/CTA_INACTIVIDAD/ejecuciones", json={"motivo": "Reproceso valido"}
    )
    assert en_curso.status_code == 409
    assert en_curso.json()["code"] == "TAREA_EN_CURSO"


def test_ejecucion_manual_usa_ejecutor_registra_auditoria_y_es_idempotente(
    cliente, monkeypatch, eventos_auditados
):
    http, conn = cliente
    simular_sesion(app, usuario_con_roles("ADMIN"))

    estado_negocio = {"cuentas_marcadas": {"1001", "1002"}}
    llamadas: list[tuple[str, str | None, str | None]] = []

    def _simular_ejecutor(
        tarea: Tarea, *, por: str | None = None, motivo: str | None = None
    ):
        llamadas.append((tarea.codigo, por, motivo))
        # Simula tarea idempotente: solo marca pendientes y en segunda corrida no duplica.
        nuevas = 1 if "1003" not in estado_negocio["cuentas_marcadas"] else 0
        estado_negocio["cuentas_marcadas"].add("1003")
        nuevo_id = len(conn.ejecuciones) + 1
        conn.ejecuciones.append(
            {
                "IdEjecucion": nuevo_id,
                "Codigo": tarea.codigo,
                "InicioUTC": datetime(2026, 12, 3, 12, 0, tzinfo=UTC),
                "FinUTC": datetime(2026, 12, 3, 12, 0, 1, tzinfo=UTC),
                "Resultado": "Exitoso",
                "Procesados": 3,
                "Modificados": nuevas,
                "CodigoError": None,
                "EjecutadaPor": por,
                "Motivo": motivo,
            }
        )
        return Conteo(procesados=3, modificados=nuevas)

    monkeypatch.setattr(ejecutor, "ejecutar", _simular_ejecutor)
    monkeypatch.setitem(
        registro.TAREAS,
        "CTA_INACTIVIDAD",
        Tarea("CTA_INACTIVIDAD", lambda: Conteo(3, 1)),
    )

    r1 = http.post(
        f"{BASE}/CTA_INACTIVIDAD/ejecuciones",
        json={"motivo": "Reproceso por caída nocturna"},
    )
    r2 = http.post(
        f"{BASE}/CTA_INACTIVIDAD/ejecuciones",
        json={"motivo": "Verificación de idempotencia"},
    )

    assert r1.status_code == 200
    assert r1.headers["cache-control"] == "no-store"
    assert r1.json()["resultado"] == "Exitoso"
    assert r1.json()["modificados"] == 1
    assert r1.json()["ejecucion"]["ejecutadaPor"] == "user_prueba"
    assert r1.json()["ejecucion"]["motivo"] == "Reproceso por caída nocturna"

    assert r2.status_code == 200
    assert r2.json()["modificados"] == 0
    assert estado_negocio["cuentas_marcadas"] == {"1001", "1002", "1003"}
    assert [c[0] for c in llamadas] == ["CTA_INACTIVIDAD", "CTA_INACTIVIDAD"]
    assert [e.accion for e in eventos_auditados] == [
        "SIS_TAREA_MANUAL",
        "SIS_TAREA_MANUAL",
    ]


def test_reporte_sis_01_registrado_y_consulta_vista(cliente, monkeypatch):
    _, seg_conn = cliente
    defn = definicion.obtener("SIS-01")
    assert defn is not None
    assert defn.base == "seguridad"

    class _FakeCoop:
        def execute(self, stmt: Any, params: dict[str, Any] | None = None):
            sql = str(stmt)
            if "FROM Reportes.Definicion" in sql:
                return _FakeResult(
                    [
                        {
                            "Codigo": "SIS-01",
                            "Nombre": "Ejecución de tareas programadas",
                            "Modulo": "sistema",
                            "Roles": "ADMIN,AUDITOR",
                            "RangoMaximoDias": 366,
                            "FilasMaximas": 50000,
                            "Formatos": "CSV,PDF",
                            "Estado": "A",
                        }
                    ]
                )
            return _FakeResult([])

    @contextmanager
    def _fake_conexion_reportes(base: str):
        assert base == "seguridad"
        yield seg_conn

    monkeypatch.setattr(reportes_repo, "conexion_reportes", _fake_conexion_reportes)
    monkeypatch.setattr(reportes_repo, "registrar_ejecucion", lambda **kw: None)
    app.dependency_overrides[cooperativa] = lambda: _FakeCoop()
    http = TestClient(app)

    simular_sesion(app, usuario_con_roles("CAJERO"))
    denegado = http.post(
        "/api/v1/reportes/SIS-01/vista",
        json={"filtros": {"desde": "2026-12-03", "hasta": "2026-12-03"}},
    )
    assert denegado.status_code == 403

    simular_sesion(app, usuario_con_roles("AUDITOR"))
    ok = http.post(
        "/api/v1/reportes/SIS-01/vista",
        json={
            "filtros": {
                "desde": "2026-12-03",
                "hasta": "2026-12-03",
                "resultado": "Fallido",
            }
        },
    )
    app.dependency_overrides.clear()

    assert ok.status_code == 200
    datos = ok.json()
    assert datos["total"] == 1
    assert datos["items"][0]["codigo"] == "CTA_INACTIVIDAD"
    assert datos["totales"]["procesados"] == 10.0
    assert reporte_tareas.REPORTE_SIS_01.codigo == "SIS-01"


def test_migraciones_e808_incluyen_tipo_evento_y_reporte():
    seg_up = (
        BACKEND
        / "migrations/seguridad/202612041300_e808_sistema_tareas_auditoria.up.sql"
    ).read_text(encoding="utf-8")
    coop_up = (
        BACKEND / "migrations/cooperativa/202612041300_e808_reporte_tareas.up.sql"
    ).read_text(encoding="utf-8")
    assert "SIS_TAREA_MANUAL" in seg_up and "THROW 57940" in seg_up
    assert (
        "SIS-01" in coop_up and "ADMIN,AUDITOR" in coop_up and "THROW 57940" in coop_up
    )


def test_cambiar_estado_solo_admin_valida_y_audita(cliente, eventos_auditados):
    http, conn = cliente
    url = f"{BASE}/CTA_INACTIVIDAD/estado"
    cuerpo = {"estado": "I", "motivo": "Mantenimiento programado"}

    simular_sesion(app, usuario_con_roles("AUDITOR"))
    assert http.patch(url, json=cuerpo).status_code == 403

    simular_sesion(app, usuario_con_roles("ADMIN"))
    assert http.patch(url, json={**cuerpo, "motivo": "abc"}).status_code == 400
    assert http.patch(url, json={**cuerpo, "estado": "X"}).status_code == 400
    assert http.patch(url, json={**cuerpo, "extra": 1}).status_code == 400
    assert http.patch(f"{BASE}/mala-ruta/estado", json=cuerpo).status_code in (400, 404)
    assert http.patch(f"{BASE}/NO_EXISTE/estado", json=cuerpo).json()["code"] == (
        "TAREA_NO_EXISTE"
    )

    eventos_auditados.clear()
    r = http.patch(url, json=cuerpo)
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    assert r.json() == {
        "codigo": "CTA_INACTIVIDAD",
        "estado": "I",
        "estadoAnterior": "A",
        "critica": False,
    }
    assert conn.tareas[1]["Estado"] == "I"
    assert conn.commits == 1
    assert [e.accion for e in eventos_auditados] == ["SIS_TAREA_ESTADO"]
    assert eventos_auditados[0].cambios["motivo"] == "Mantenimiento programado"

    repetido = http.patch(url, json=cuerpo)
    assert repetido.status_code == 409
    assert repetido.json()["code"] == "TAREA_ESTADO_SIN_CAMBIO"

    activar = http.patch(url, json={"estado": "A", "motivo": "Fin del mantenimiento"})
    assert activar.status_code == 200 and conn.tareas[1]["Estado"] == "A"


@pytest.mark.parametrize("codigo", ["AUD_VERIFICAR_INTEGRIDAD", "SIS_VIGILANTE"])
def test_desactivar_tarea_critica_exige_confirmacion(
    cliente, eventos_auditados, codigo
):
    http, _conn = cliente
    simular_sesion(app, usuario_con_roles("ADMIN"))
    url = f"{BASE}/{codigo}/estado"
    cuerpo = {"estado": "I", "motivo": "Apagado planificado"}

    sin = http.patch(url, json=cuerpo)
    assert sin.status_code == 409
    assert sin.json()["code"] == "CONFIRMACION_REQUERIDA"
    assert eventos_auditados == []

    con = http.patch(url, json={**cuerpo, "confirmarCritica": True})
    assert con.status_code == 200 and con.json()["critica"] is True
    assert eventos_auditados[0].cambios["critica"] is True
    assert eventos_auditados[0].cambios["confirmada"] is True


def test_migracion_estado_tarea_idempotente():
    up = (
        BACKEND / "migrations/seguridad/202612151100_sistema_tarea_estado.up.sql"
    ).read_text(encoding="utf-8")
    assert "SIS_TAREA_ESTADO" in up and "NOT EXISTS" in up and "THROW 57940" in up


def test_cambiar_horario_solo_admin_valida_audita_y_se_refleja(
    cliente, eventos_auditados
):
    http, conn = cliente
    url = f"{BASE}/CTA_INACTIVIDAD/horario"  # diaria 00:05
    cuerpo = {"hora": "03:30", "motivo": "Mover fuera del horario pico"}

    simular_sesion(app, usuario_con_roles("AUDITOR"))
    assert http.patch(url, json=cuerpo).status_code == 403

    simular_sesion(app, usuario_con_roles("ADMIN"))
    for malo in (
        {**cuerpo, "hora": "24:00"},
        {**cuerpo, "hora": "7:5"},
        {**cuerpo, "motivo": "abc"},
        {**cuerpo, "extra": 1},
        {"motivo": cuerpo["motivo"]},
        {**cuerpo, "intervaloSegundos": 120},
        {"intervaloSegundos": 59, "motivo": cuerpo["motivo"]},
        {"intervaloSegundos": 86401, "motivo": cuerpo["motivo"]},
    ):
        assert http.patch(url, json=malo).status_code == 400, malo
    # tipo equivocado: una tarea diaria no admite intervalo
    r = http.patch(url, json={"intervaloSegundos": 120, "motivo": cuerpo["motivo"]})
    assert r.status_code == 400 and r.json()["code"] == "HORARIO_INVALIDO"
    assert http.patch(f"{BASE}/NO_EXISTE/horario", json=cuerpo).json()["code"] == (
        "TAREA_NO_EXISTE"
    )

    eventos_auditados.clear()
    r = http.patch(url, json=cuerpo)
    assert r.status_code == 200
    assert r.json()["hora"] == "03:30" and r.json()["critica"] is False
    assert conn.tareas[1]["HorarioHora"] == "03:30"
    assert conn.tareas[1]["Programacion"] == "diaria a las 03:30 (Ecuador)"
    assert [e.accion for e in eventos_auditados] == ["SIS_TAREA_HORARIO"]
    assert eventos_auditados[0].cambios["programacionAnterior"] == "diaria"

    simular_sesion(app, usuario_con_roles("AUDITOR"))
    item = next(i for i in http.get(BASE).json() if i["codigo"] == "CTA_INACTIVIDAD")
    assert (item["tipoHorario"], item["hora"]) == ("diaria", "03:30")


def test_cambiar_intervalo_respeta_la_ventana_y_las_criticas(
    cliente, eventos_auditados
):
    http, _conn = cliente
    simular_sesion(app, usuario_con_roles("ADMIN"))
    url = f"{BASE}/SIS_VIGILANTE/horario"  # cada 300 s, ventana 15 min
    motivo = "Ajuste de vigilancia"
    sin = http.patch(url, json={"intervaloSegundos": 120, "motivo": motivo})
    assert sin.status_code == 409 and sin.json()["code"] == "CONFIRMACION_REQUERIDA"
    largo = http.patch(
        url,
        json={"intervaloSegundos": 901, "motivo": motivo, "confirmarCritica": True},
    )
    assert largo.status_code == 400 and largo.json()["code"] == "HORARIO_INVALIDO"
    ok = http.patch(
        url,
        json={"intervaloSegundos": 120, "motivo": motivo, "confirmarCritica": True},
    )
    assert ok.status_code == 200 and ok.json()["programacion"] == "cada 2 minutos"


def test_migracion_horario_tarea_idempotente():
    up = (
        BACKEND / "migrations/seguridad/202612162110_tareas_horario_editable.up.sql"
    ).read_text(encoding="utf-8")
    assert "SIS_TAREA_HORARIO" in up and "NOT EXISTS" in up and "THROW 57950" in up
    assert up.count("COL_LENGTH") == 2


def test_cambio_de_estado_compara_el_anterior_tambien_en_el_destino():
    sql = str(sistema_repo._CAMBIAR_ESTADO)
    assert "WHEN MATCHED AND ISNULL(d.Estado, :anterior) = :anterior" in sql


def test_a_mano_no_corre_la_tarea_de_un_modulo_no_contratado(cliente, monkeypatch):
    http, _ = cliente
    simular_sesion(app, usuario_con_roles("ADMIN"))
    monkeypatch.setattr(modulos, "_leer", lambda _id: set())
    respuesta = http.post(
        f"{BASE}/CTA_INACTIVIDAD/ejecuciones", json={"motivo": "Prueba de operación"}
    )
    assert respuesta.status_code == 403
    assert respuesta.json()["code"] == "MODULO_NO_CONTRATADO"
