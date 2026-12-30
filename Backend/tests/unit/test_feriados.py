"""E1-11 (#368): feriados nacionales y locales, y su efecto en el calendario contable.

Sin BD: se monkeypatchean feriados_repository (catálogo y FechaContable en memoria) y,
de contabilidad, el applock y fecha_modificable. La conexión es un Mock con begin();
el evento de éxito se encola en la transacción (`_evento_encolado`).
"""

import json
from dataclasses import replace
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.core.database.db import cooperativa
from app.core.security.operador import resolver_id_interno
from app.main import app
from app.modules.contabilidad import repository as contabilidad
from app.modules.contabilidad.repository import FechaModificable
from app.modules.parametros import feriados
from app.modules.parametros import feriados_repository as repo
from tests.sesion import ID_AUDITORIA, simular_sesion, usuario_con_roles

_BASE = "/api/v1/parametros/feriados"
# Calendario cargado: 2026-12-01 a 2027-01-05. Vigente: 2026-12-02.
_INICIO, _FIN = date(2026, 12, 1), date(2027, 1, 5)
_VIGENTE = date(2026, 12, 2)


def _nacional(id_, nombre, desde, hasta=None, **extra):
    return {
        "id_feriado": id_,
        "nombre": nombre,
        "fecha_desde": desde,
        "fecha_hasta": hasta or desde,
        "fecha_original": None,
        "es_trasladado": False,
        "motivo_traslado": None,
        "festiva_nacional": True,
        "id_ciudad": None,
        **extra,
    }


@pytest.fixture
def conn():
    conexion = MagicMock()
    conexion.begin.return_value.__enter__.return_value = None
    conexion.begin.return_value.__exit__.return_value = False
    return conexion


@pytest.fixture
def client(conn):
    app.dependency_overrides[cooperativa] = lambda: conn
    simular_sesion(app, usuario_con_roles("CONTADOR"))
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def db(monkeypatch):
    """Catálogo y calendario en memoria. `motivos`: fecha -> motivo de
    fn_FechaModificable (por defecto, los días hasta el vigente están EN_CURSO)."""
    calendario = {}
    dia = _INICIO
    while dia <= _FIN:
        calendario[dia] = {"es_feriado": False, "id_feriado": None}
        dia += timedelta(days=1)
    estado = {
        "feriados": {
            # Feriado pasado ya marcado (con vínculo)
            7: _nacional(7, "Día de prueba pasado", date(2026, 12, 1)),
            # Feriado local de dev: no está en el calendario contable
            8: {
                **_nacional(9, "Fundación de Quito", date(2026, 12, 6)),
                "id_feriado": 8,
                "festiva_nacional": False,
                "id_ciudad": 17,
            },
            # Navidad, futura, marcada con vínculo
            9: _nacional(9, "Navidad", date(2026, 12, 25)),
        },
        "calendario": calendario,
        "motivos": {},
        "siguiente": 50,
        "insertados": [],
        "actualizados": [],
        "eliminados": [],
        "verificados": [],
        "orden": [],
        "vigente": _VIGENTE,
        "lecturas_vigente": 0,
    }
    calendario[date(2026, 12, 1)] = {"es_feriado": True, "id_feriado": 7}
    calendario[date(2026, 12, 25)] = {"es_feriado": True, "id_feriado": 9}

    def _modificable(conn, fecha):
        estado["verificados"].append(fecha)
        if fecha not in estado["calendario"]:
            return FechaModificable(False, "FECHA_NO_ENCONTRADA")
        motivo = estado["motivos"].get(fecha)
        if motivo is None and fecha <= _VIGENTE:
            motivo = "FECHA_EN_CURSO"
        return FechaModificable(motivo is None, motivo)

    def _solape(conn, desde, hasta, excepto):
        return any(
            f["festiva_nacional"]
            and f["fecha_desde"] <= hasta
            and f["fecha_hasta"] >= desde
            and f["id_feriado"] != excepto
            for f in estado["feriados"].values()
        )

    def _solape_local(conn, ciudad, desde, hasta, excepto):
        return any(
            f["id_ciudad"] == ciudad
            and f["fecha_desde"] <= hasta
            and f["fecha_hasta"] >= desde
            and f["id_feriado"] != excepto
            for f in estado["feriados"].values()
        )

    def _insertar(conn, datos):
        estado["orden"].append("insertar")
        id_ = estado["siguiente"]
        estado["siguiente"] += 1
        estado["insertados"].append(datos)
        estado["feriados"][id_] = _nacional(
            id_,
            datos["nombre"],
            datos["fecha_desde"],
            datos["fecha_hasta"],
            festiva_nacional=datos["id_ciudad"] is None,
            id_ciudad=datos["id_ciudad"],
        )
        return id_

    def _actualizar(conn, id_, datos):
        estado["actualizados"].append((id_, datos))
        estado["feriados"][id_].update(
            {k: datos[k] for k in ("nombre", "fecha_desde", "fecha_hasta", "id_ciudad")}
        )
        return 1

    def _eliminar(conn, id_):
        estado["orden"].append("eliminar")
        estado["eliminados"].append(id_)
        return 1 if estado["feriados"].pop(id_, None) else 0

    def _dias_calendario(conn, desde, hasta):
        return {
            d: dict(v) for d, v in estado["calendario"].items() if desde <= d <= hasta
        }

    def _marcados_por(conn, id_, desde, hasta):
        return {
            d
            for d, v in estado["calendario"].items()
            if v["id_feriado"] == id_
            or (desde <= d <= hasta and v["es_feriado"] and v["id_feriado"] is None)
        }

    def _marcar(conn, fecha, id_):
        estado["orden"].append(f"marcar:{fecha.isoformat()}")
        estado["calendario"][fecha] = {"es_feriado": True, "id_feriado": id_}
        return 1

    def _desmarcar(conn, fecha):
        estado["orden"].append(f"desmarcar:{fecha.isoformat()}")
        estado["calendario"][fecha] = {"es_feriado": False, "id_feriado": None}
        return 1

    monkeypatch.setattr(
        contabilidad,
        "bloquear_contabilizacion",
        lambda conn: estado["orden"].append("applock"),
    )
    monkeypatch.setattr(contabilidad, "fecha_modificable", _modificable)

    def _bloquear(conn, id_):
        # Como la base: una copia, no el registro que luego se actualiza
        fila = estado["feriados"].get(id_)
        return dict(fila) if fila else None

    monkeypatch.setattr(repo, "bloquear", _bloquear)
    monkeypatch.setattr(repo, "hay_solape_nacional", _solape)
    monkeypatch.setattr(repo, "hay_solape_local", _solape_local)
    monkeypatch.setattr(feriados, "existe_ciudad", lambda conn, id_: id_ in (17, 18))
    monkeypatch.setattr(repo, "insertar", _insertar)
    monkeypatch.setattr(repo, "actualizar", _actualizar)
    monkeypatch.setattr(repo, "eliminar", _eliminar)
    monkeypatch.setattr(repo, "dias_del_calendario", _dias_calendario)
    monkeypatch.setattr(repo, "dias_marcados_por", _marcados_por)
    # Los comunes (202612292000) tienen sus pruebas en test_feriados_comunes.py
    monkeypatch.setattr(repo, "hay_nacionales_comunes", lambda conn: False)
    monkeypatch.setattr(repo, "marcar_dia", _marcar)
    monkeypatch.setattr(repo, "desmarcar_dia", _desmarcar)

    def _vigente(conn):
        estado["lecturas_vigente"] += 1
        return estado["vigente"]

    monkeypatch.setattr(repo, "fecha_contable_vigente", _vigente)
    return estado


def _evento_encolado(conn):
    (contenido,) = [
        args[1]["contenido"]
        for args, _ in conn.execute.call_args_list
        if "INSERT Auditoria.EventoPendiente" in str(args[0])
    ]
    return json.loads(contenido)


def _sin_evento(conn):
    return not any(
        "INSERT Auditoria.EventoPendiente" in str(args[0])
        for args, _ in conn.execute.call_args_list
    )


def _alta(**cambios):
    return {
        "nombre": "Feriado de prueba",
        "fechaDesde": "2026-12-28",
        "fechaHasta": "2026-12-28",
        **cambios,
    }


def _feriado_del_dia(db, fecha):
    return db["calendario"][fecha]


# ---------------------------------------------------------------------------
# POST
# ---------------------------------------------------------------------------


def test_alta_registra_y_marca_el_dia(client, conn, db):
    r = client.post(_BASE, json=_alta())

    assert r.status_code == 201
    assert r.json() == {
        "idFeriado": 50,
        "nombre": "Feriado de prueba",
        "fechaDesde": "2026-12-28",
        "fechaHasta": "2026-12-28",
        "fechaOriginal": None,
        "esTrasladado": False,
        "motivoTraslado": None,
        "festivaNacional": True,
        "idCiudad": None,
    }
    assert db["insertados"] == [
        {
            "nombre": "Feriado de prueba",
            "fecha_desde": date(2026, 12, 28),
            "fecha_hasta": date(2026, 12, 28),
            "fecha_original": None,
            "motivo_traslado": None,
            "id_ciudad": None,
            "actor": ID_AUDITORIA,
        }
    ]
    assert _feriado_del_dia(db, date(2026, 12, 28)) == {
        "es_feriado": True,
        "id_feriado": 50,
    }
    assert db["orden"] == ["applock", "insertar", "marcar:2026-12-28"]
    # Una para saber si los nacionales son comunes y otra con toda la escritura
    assert conn.begin.call_count == 2
    evento = _evento_encolado(conn)
    assert (evento["codigo"], evento["resultado"]) == ("PAR_FERIADO_EDITADO", "Exitoso")
    assert evento["tablaAfectada"] == "Contabilidad.Feriado"
    assert evento["idObjetivo"] == "50"
    assert "accion=alta dias_marcados=1" in evento["descripcion"]


def test_alta_de_un_rango_marca_cada_dia(client, db):
    r = client.post(_BASE, json=_alta(fechaDesde="2026-12-28", fechaHasta="2026-12-29"))

    assert r.status_code == 201
    assert db["verificados"] == [date(2026, 12, 28), date(2026, 12, 29)]
    assert all(
        _feriado_del_dia(db, d)["id_feriado"] == 50
        for d in (date(2026, 12, 28), date(2026, 12, 29))
    )


def test_alta_trasladada(client, db):
    r = client.post(
        _BASE,
        json=_alta(fechaOriginal="2026-12-27", motivoTraslado="Decreto ejecutivo"),
    )

    assert r.status_code == 201
    assert r.json()["esTrasladado"] is True
    assert db["insertados"][0]["fecha_original"] == date(2026, 12, 27)
    assert db["insertados"][0]["motivo_traslado"] == "Decreto ejecutivo"


def test_alta_de_un_anio_sin_calendario_se_guarda_sin_marcar(client, db):
    """FECHA_NO_ENCONTRADA no bloquea: lo aplicará la generación anual (E4-05)."""
    r = client.post(_BASE, json=_alta(fechaDesde="2027-02-16", fechaHasta="2027-02-17"))

    assert r.status_code == 201
    assert len(db["insertados"]) == 1
    assert not any(p.startswith("marcar") for p in db["orden"])


def test_alta_que_cruza_el_fin_del_calendario_marca_solo_lo_existente(client, db):
    r = client.post(_BASE, json=_alta(fechaDesde="2027-01-05", fechaHasta="2027-01-06"))

    assert r.status_code == 201
    assert [p for p in db["orden"] if p.startswith("marcar")] == ["marcar:2027-01-05"]


def test_alta_vincula_un_dia_sembrado_sin_idferiado_sin_verificarlo(client, db):
    """Un día que ya era feriado (sin vínculo) no cambia EsDiaContable: solo gana el
    IdFeriado y no pasa por fn_FechaModificable."""
    db["calendario"][date(2026, 12, 31)] = {"es_feriado": True, "id_feriado": None}
    db["motivos"][date(2026, 12, 31)] = "FECHA_CON_MOVIMIENTOS"

    r = client.post(_BASE, json=_alta(fechaDesde="2026-12-31", fechaHasta="2026-12-31"))

    assert r.status_code == 201
    assert db["verificados"] == []
    assert _feriado_del_dia(db, date(2026, 12, 31))["id_feriado"] == 50


@pytest.mark.parametrize(
    "motivo",
    ["FECHA_EN_CURSO", "DIA_CERRADO", "PERIODO_CERRADO", "FECHA_CON_MOVIMIENTOS"],
)
def test_alta_en_un_dia_que_no_se_puede_cambiar_es_409(client, conn, db, motivo):
    db["motivos"][date(2026, 12, 29)] = motivo

    r = client.post(_BASE, json=_alta(fechaDesde="2026-12-28", fechaHasta="2026-12-29"))

    assert r.status_code == 409
    assert r.json()["code"] == motivo
    assert not any(p.startswith("marcar") for p in db["orden"])
    assert _sin_evento(conn)


# Fechas sin calendario (bug del front: entraban días pasados de años sin calendario)


@pytest.mark.parametrize("fecha", ["2025-06-10", "2026-11-30", "2026-12-02"])
def test_dia_pasado_o_vigente_sin_calendario_es_fecha_en_curso(client, conn, db, fecha):
    """FECHA_NO_ENCONTRADA ya no deja pasar un día igual o anterior al vigente."""
    db["calendario"].pop(date.fromisoformat(fecha), None)

    r = client.post(_BASE, json=_alta(fechaDesde=fecha, fechaHasta=fecha))

    assert r.status_code == 409
    assert r.json()["code"] == "FECHA_EN_CURSO"
    assert _sin_evento(conn)


def test_dia_futuro_sin_calendario_se_guarda(client, db):
    r = client.post(_BASE, json=_alta(fechaDesde="2027-03-01", fechaHasta="2027-03-01"))

    assert r.status_code == 201
    assert not any(p.startswith("marcar") for p in db["orden"])


def test_sin_fecha_vigente_un_dia_sin_calendario_es_fecha_en_curso(client, db):
    """Como fn_FechaModificable: sin fecha vigente, nada se puede cambiar."""
    db["vigente"] = None

    r = client.post(_BASE, json=_alta(fechaDesde="2027-03-01", fechaHasta="2027-03-01"))

    assert r.status_code == 409
    assert r.json()["code"] == "FECHA_EN_CURSO"


def test_la_fecha_vigente_se_lee_una_sola_vez_por_operacion(client, db):
    r = client.post(_BASE, json=_alta(fechaDesde="2027-03-01", fechaHasta="2027-03-03"))

    assert r.status_code == 201
    assert db["lecturas_vigente"] == 1


def test_con_calendario_no_lee_la_fecha_vigente(client, db):
    assert client.post(_BASE, json=_alta()).status_code == 201

    assert db["lecturas_vigente"] == 0


def test_mover_a_un_dia_pasado_sin_calendario_es_409(client, db):
    r = client.patch(
        f"{_BASE}/9", json={"fechaDesde": "2025-06-10", "fechaHasta": "2025-06-10"}
    )

    assert r.status_code == 409
    assert r.json()["code"] == "FECHA_EN_CURSO"
    assert _feriado_del_dia(db, date(2026, 12, 25))["id_feriado"] == 9


def test_borrar_un_feriado_pasado_sin_calendario_es_409(client, conn, db):
    """El día que se quita también se valida: un feriado guardado en un día pasado
    sin calendario no se borra por la API (se limpia en la base)."""
    db["feriados"][20] = _nacional(20, "Pasado sin calendario", date(2025, 6, 10))

    r = client.delete(f"{_BASE}/20")

    assert r.status_code == 409
    assert r.json()["code"] == "FECHA_EN_CURSO"
    assert db["eliminados"] == []
    assert _sin_evento(conn)


def test_mover_un_feriado_pasado_sin_calendario_es_409(client, db):
    db["feriados"][20] = _nacional(20, "Pasado sin calendario", date(2025, 6, 10))

    r = client.patch(
        f"{_BASE}/20", json={"fechaDesde": "2027-03-01", "fechaHasta": "2027-03-01"}
    )

    assert r.status_code == 409
    assert r.json()["code"] == "FECHA_EN_CURSO"


def test_borrar_un_feriado_futuro_sin_calendario(client, db):
    db["feriados"][21] = _nacional(21, "Futuro sin calendario", date(2027, 3, 1))

    assert client.delete(f"{_BASE}/21").status_code == 204
    assert db["eliminados"] == [21]


def test_cambiar_el_nombre_de_un_feriado_pasado_sin_calendario(client, db):
    """Sin cambio de fechas no hay días que validar."""
    db["feriados"][20] = _nacional(20, "Pasado sin calendario", date(2025, 6, 10))

    r = client.patch(f"{_BASE}/20", json={"nombre": "Corregido"})

    assert r.status_code == 200
    assert db["verificados"] == []


@pytest.mark.parametrize(
    "cambios",
    [
        {"fechaDesde": "0009-06-10", "fechaHasta": "0009-06-10"},
        {"fechaDesde": "1899-12-31", "fechaHasta": "1900-01-01"},
    ],
)
def test_anio_fuera_del_rango_del_get_es_422(client, db, cambios):
    r = client.post(_BASE, json=_alta(**cambios))

    assert r.status_code == 422
    assert r.json()["code"] == "RANGO_INVALIDO"
    assert db["insertados"] == []
    assert db["orden"] == []


def test_patch_a_un_anio_fuera_del_rango_es_422(client, db):
    r = client.patch(
        f"{_BASE}/9", json={"fechaDesde": "0009-12-25", "fechaHasta": "0009-12-25"}
    )

    assert r.status_code == 422
    assert r.json()["code"] == "RANGO_INVALIDO"
    assert db["actualizados"] == []


def test_sql_fecha_vigente_usa_la_expresion_de_fn_fechamodificable():
    conn = MagicMock()
    conn.execute.return_value.scalar.return_value = date(2026, 12, 2)

    assert repo.fecha_contable_vigente(conn) == date(2026, 12, 2)
    sql = str(conn.execute.call_args.args[0])
    assert "Contabilidad.fn_IdFechaContable(" in sql
    assert "SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time'" in sql


def test_alta_de_un_dia_pasado_es_fecha_en_curso(client, db):
    r = client.post(_BASE, json=_alta(fechaDesde="2026-12-02", fechaHasta="2026-12-02"))

    assert r.status_code == 409
    assert r.json()["code"] == "FECHA_EN_CURSO"


def test_alta_que_se_solapa_con_otro_nacional_es_409(client, db):
    r = client.post(_BASE, json=_alta(fechaDesde="2026-12-24", fechaHasta="2026-12-25"))

    assert r.status_code == 409
    assert r.json()["code"] == "FERIADO_DUPLICADO"
    assert db["insertados"] == []


def test_alta_sobre_un_dia_marcado_por_otro_feriado_es_409(client, db):
    db["calendario"][date(2026, 12, 28)] = {"es_feriado": True, "id_feriado": 33}

    r = client.post(_BASE, json=_alta())

    assert r.status_code == 409
    assert r.json()["code"] == "FERIADO_DUPLICADO"


def test_alta_con_nombre_y_fecha_repetidos_en_la_bd_es_409(client, db, monkeypatch):
    def _unico(conn, datos):
        raise IntegrityError(
            "INSERT ...",
            {},
            Exception("[23000] Cannot insert duplicate key. (2601) (SQLExecDirectW)"),
        )

    monkeypatch.setattr(repo, "insertar", _unico)

    r = client.post(_BASE, json=_alta())

    assert r.status_code == 409
    assert r.json()["code"] == "FERIADO_DUPLICADO"
    assert "duplicate" not in r.text


@pytest.mark.parametrize(
    ("cambios", "code"),
    [
        ({"fechaDesde": "2026-12-29", "fechaHasta": "2026-12-28"}, "RANGO_INVALIDO"),
        (
            {"fechaDesde": "2026-12-01", "fechaHasta": "2026-12-16"},
            "RANGO_DEMASIADO_LARGO",
        ),
        ({"fechaOriginal": "2026-12-27"}, "TRASLADO_INCOMPLETO"),
        ({"motivoTraslado": "Decreto"}, "TRASLADO_INCOMPLETO"),
        (
            {"fechaOriginal": "2026-12-28", "motivoTraslado": "Decreto"},
            "TRASLADO_INVALIDO",
        ),
    ],
)
def test_alta_valida_los_check_de_la_tabla_con_422(client, conn, db, cambios, code):
    r = client.post(_BASE, json=_alta(**cambios))

    assert r.status_code == 422
    assert r.json()["code"] == code
    assert db["insertados"] == []
    assert db["orden"] == []


@pytest.mark.parametrize(
    "cambios",
    [
        {"nombre": ""},
        {"nombre": "x" * 151},
        {"motivoTraslado": "x" * 201, "fechaOriginal": "2026-12-27"},
        {"fechaDesde": "28/12/2026"},
        {"idCiudad": 0},
        {"esExtraordinario": True},
        {"anulado": False},
    ],
)
def test_alta_con_datos_invalidos_es_400(client, db, cambios):
    r = client.post(_BASE, json=_alta(**cambios))

    assert r.status_code == 400
    assert r.json()["code"] == "DATOS_INVALIDOS"


def test_alta_sin_campos_requeridos_es_400(client, db):
    r = client.post(_BASE, json={"nombre": "Sin fechas"})

    assert r.status_code == 400


# ---------------------------------------------------------------------------
# PATCH
# ---------------------------------------------------------------------------


def test_cambiar_solo_el_nombre_de_un_feriado_pasado_no_toca_el_calendario(client, db):
    r = client.patch(f"{_BASE}/7", json={"nombre": "Día pasado corregido"})

    assert r.status_code == 200
    assert r.json()["nombre"] == "Día pasado corregido"
    assert db["verificados"] == []
    assert not any(p.startswith(("marcar", "desmarcar")) for p in db["orden"])


def test_mover_un_feriado_desmarca_y_marca(client, conn, db):
    r = client.patch(
        f"{_BASE}/9", json={"fechaDesde": "2026-12-28", "fechaHasta": "2026-12-28"}
    )

    assert r.status_code == 200
    assert db["verificados"] == [date(2026, 12, 25), date(2026, 12, 28)]
    assert _feriado_del_dia(db, date(2026, 12, 25)) == {
        "es_feriado": False,
        "id_feriado": None,
    }
    assert _feriado_del_dia(db, date(2026, 12, 28))["id_feriado"] == 9
    descripcion = _evento_encolado(conn)["descripcion"]
    assert "accion=edicion dias_marcados=1 dias_desmarcados=1" in descripcion


def test_ampliar_un_feriado_solo_verifica_el_dia_nuevo(client, db):
    r = client.patch(f"{_BASE}/9", json={"fechaHasta": "2026-12-26"})

    assert r.status_code == 200
    assert db["verificados"] == [date(2026, 12, 26)]


@pytest.mark.parametrize(
    ("fecha_bloqueada", "cuerpo"),
    [
        # el día que se quita no se puede cambiar
        (date(2026, 12, 25), {"fechaDesde": "2026-12-28", "fechaHasta": "2026-12-28"}),
        # el día que se agrega no se puede cambiar
        (date(2026, 12, 28), {"fechaDesde": "2026-12-28", "fechaHasta": "2026-12-28"}),
    ],
)
def test_mover_valida_los_dias_que_se_quitan_y_los_que_se_agregan(
    client, conn, db, fecha_bloqueada, cuerpo
):
    db["motivos"][fecha_bloqueada] = "DIA_CERRADO"

    r = client.patch(f"{_BASE}/9", json=cuerpo)

    assert r.status_code == 409
    assert r.json()["code"] == "DIA_CERRADO"
    assert _sin_evento(conn)


def test_quitar_el_traslado(client, db):
    db["feriados"][9].update(
        fecha_original=date(2026, 12, 24), motivo_traslado="Decreto", es_trasladado=True
    )

    r = client.patch(f"{_BASE}/9", json={"fechaOriginal": None, "motivoTraslado": None})

    assert r.status_code == 200
    assert r.json()["esTrasladado"] is False
    assert db["actualizados"][0][1]["fecha_original"] is None


@pytest.mark.parametrize(
    ("id_", "cuerpo", "status", "code"),
    [
        (77, {"nombre": "X"}, 404, "FERIADO_NO_ENCONTRADO"),
        (9, {}, 422, "CAMBIO_VACIO"),
        (9, {"idCiudad": 17}, 422, "FERIADO_AMBITO_INMUTABLE"),
        (8, {"idCiudad": None}, 422, "FERIADO_AMBITO_INMUTABLE"),
        (8, {"idCiudad": 99}, 422, "CIUDAD_NO_ENCONTRADA"),
        (9, {"fechaHasta": "2026-12-24"}, 422, "RANGO_INVALIDO"),
        (9, {"motivoTraslado": "Decreto"}, 422, "TRASLADO_INCOMPLETO"),
        (
            9,
            {"fechaDesde": "2026-12-01", "fechaHasta": "2026-12-01"},
            409,
            "FERIADO_DUPLICADO",
        ),
    ],
)
def test_errores_del_patch(client, db, id_, cuerpo, status, code):
    r = client.patch(f"{_BASE}/{id_}", json=cuerpo)

    assert r.status_code == status
    assert r.json()["code"] == code
    assert db["actualizados"] == []


# ---------------------------------------------------------------------------
# DELETE
# ---------------------------------------------------------------------------


def test_baja_desmarca_y_borra(client, conn, db):
    r = client.delete(f"{_BASE}/9")

    assert r.status_code == 204
    assert r.content == b""
    assert db["eliminados"] == [9]
    assert db["orden"] == ["applock", "desmarcar:2026-12-25", "eliminar"]
    assert _feriado_del_dia(db, date(2026, 12, 25)) == {
        "es_feriado": False,
        "id_feriado": None,
    }
    evento = _evento_encolado(conn)
    assert "accion=baja dias_marcados=0 dias_desmarcados=1" in evento["descripcion"]
    assert evento["idObjetivo"] == "9"


def test_baja_desmarca_dias_sembrados_sin_vinculo_en_su_rango(client, db):
    db["calendario"][date(2026, 12, 25)] = {"es_feriado": True, "id_feriado": None}

    assert client.delete(f"{_BASE}/9").status_code == 204

    assert _feriado_del_dia(db, date(2026, 12, 25))["es_feriado"] is False


def test_baja_de_un_feriado_pasado_es_409(client, conn, db):
    r = client.delete(f"{_BASE}/7")

    assert r.status_code == 409
    assert r.json()["code"] == "FECHA_EN_CURSO"
    assert db["eliminados"] == []
    assert _sin_evento(conn)


def test_baja_de_un_feriado_que_no_existe_es_404(client, db):
    r = client.delete(f"{_BASE}/77")

    assert r.status_code == 404
    assert r.json()["code"] == "FERIADO_NO_ENCONTRADO"
    assert db["eliminados"] == []


# ---------------------------------------------------------------------------
# Feriados locales (PAR-I03, #867)
# ---------------------------------------------------------------------------


def test_alta_local_no_toca_el_calendario_contable(client, conn, db):
    r = client.post(_BASE, json=_alta(idCiudad=17))

    assert r.status_code == 201
    assert r.json()["idCiudad"] == 17
    assert r.json()["festivaNacional"] is False
    assert db["orden"] == ["applock", "insertar"]
    assert _feriado_del_dia(db, date(2026, 12, 28))["es_feriado"] is False
    evento = _evento_encolado(conn)
    assert "accion=alta dias_marcados=0" in evento["descripcion"]


def test_un_local_puede_coincidir_con_un_nacional_y_con_el_de_otra_ciudad(client, db):
    navidad = {"fechaDesde": "2026-12-25", "fechaHasta": "2026-12-25"}

    assert client.post(_BASE, json=_alta(idCiudad=17, **navidad)).status_code == 201
    assert client.post(_BASE, json=_alta(idCiudad=18, **navidad)).status_code == 201
    r = client.post(_BASE, json=_alta(idCiudad=17, nombre="Otro", **navidad))

    assert r.status_code == 409
    assert r.json()["code"] == "FERIADO_DUPLICADO"
    assert _feriado_del_dia(db, date(2026, 12, 25))["id_feriado"] == 9


def test_un_nacional_puede_coincidir_con_un_local(client, db):
    r = client.post(_BASE, json=_alta(fechaDesde="2026-12-06", fechaHasta="2026-12-06"))

    assert r.status_code == 201
    assert _feriado_del_dia(db, date(2026, 12, 6))["es_feriado"] is True


def test_alta_local_en_una_ciudad_que_no_existe_es_422(client, conn, db):
    r = client.post(_BASE, json=_alta(idCiudad=99))

    assert r.status_code == 422
    assert r.json()["code"] == "CIUDAD_NO_ENCONTRADA"
    assert db["insertados"] == []
    assert _sin_evento(conn)


@pytest.mark.parametrize("fecha", ["2026-11-30", "2026-12-02"])
def test_alta_local_en_un_dia_pasado_o_vigente_es_409(client, conn, db, fecha):
    r = client.post(_BASE, json=_alta(idCiudad=17, fechaDesde=fecha, fechaHasta=fecha))

    assert r.status_code == 409
    assert r.json()["code"] == "FECHA_EN_CURSO"
    assert _sin_evento(conn)


def test_alta_local_sin_fecha_vigente_es_409(client, db):
    db["vigente"] = None

    r = client.post(_BASE, json=_alta(idCiudad=17))

    assert r.json()["code"] == "FECHA_EN_CURSO"


def test_mover_un_local_de_fecha_y_de_ciudad(client, db):
    r = client.patch(
        f"{_BASE}/8",
        json={"fechaDesde": "2026-12-07", "fechaHasta": "2026-12-07", "idCiudad": 18},
    )

    assert r.status_code == 200
    assert r.json()["idCiudad"] == 18
    assert r.json()["festivaNacional"] is False
    assert db["feriados"][8]["fecha_desde"] == date(2026, 12, 7)
    assert db["orden"] == ["applock"]


def test_un_local_pasado_se_renombra_pero_no_se_mueve_ni_se_borra(client, db):
    db["feriados"][8].update(
        fecha_desde=date(2026, 12, 1), fecha_hasta=date(2026, 12, 1)
    )

    assert client.patch(f"{_BASE}/8", json={"nombre": "Otro"}).status_code == 200
    movido = client.patch(f"{_BASE}/8", json={"idCiudad": 18})
    borrado = client.delete(f"{_BASE}/8")

    assert movido.json()["code"] == borrado.json()["code"] == "FECHA_EN_CURSO"
    assert db["eliminados"] == []


def test_baja_de_un_local_no_desmarca_el_calendario(client, db):
    # El mismo día es feriado nacional: borrar el local no lo toca
    db["feriados"][8].update(
        fecha_desde=date(2026, 12, 25), fecha_hasta=date(2026, 12, 25)
    )

    assert client.delete(f"{_BASE}/8").status_code == 204

    assert db["eliminados"] == [8]
    assert _feriado_del_dia(db, date(2026, 12, 25)) == {
        "es_feriado": True,
        "id_feriado": 9,
    }


# ---------------------------------------------------------------------------
# GET y es_habil
# ---------------------------------------------------------------------------


def test_listar_por_anio(client, monkeypatch):
    """También prueba que /parametros/{clave} no captura la ruta estática."""
    llamadas = []

    def _listar(conn, inicio, fin):
        llamadas.append((inicio, fin))
        return [_nacional(9, "Navidad", date(2026, 12, 25))]

    monkeypatch.setattr(repo, "listar", _listar)

    r = client.get(_BASE, params={"anio": 2026})

    assert r.status_code == 200
    assert [f["nombre"] for f in r.json()] == ["Navidad"]
    assert llamadas == [(date(2026, 1, 1), date(2026, 12, 31))]


@pytest.mark.parametrize(
    "consulta", ["", "?anio=1899", "?anio=dos", "?anio=2026&incluirAnulados=true"]
)
def test_listar_con_parametros_invalidos_es_400(client, consulta):
    r = client.get(f"{_BASE}{consulta}")

    assert r.status_code == 400


@pytest.mark.parametrize("valor", [True, False, None])
def test_es_habil_lee_el_calendario_contable(monkeypatch, valor):
    monkeypatch.setattr(repo, "es_dia_contable", lambda conn, fecha: valor)

    assert feriados.es_habil(MagicMock(), date(2026, 12, 25)) is valor


# ---------------------------------------------------------------------------
# Roles, matriz y vínculo
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("rol", ["ADMIN", "SUPERVISOR", "CONTADOR"])
def test_roles_que_leen_y_escriben(client, db, monkeypatch, rol):
    monkeypatch.setattr(repo, "listar", lambda conn, i, f: [])
    simular_sesion(app, usuario_con_roles(rol))

    assert client.get(_BASE, params={"anio": 2026}).status_code == 200
    assert client.post(_BASE, json=_alta()).status_code == 201


@pytest.mark.parametrize(
    "rol", ["AUDITOR", "CAJERO", "ASESOR", "APROBADOR_CREDITO", "CUMPLIMIENTO"]
)
@pytest.mark.parametrize(
    ("metodo", "url", "cuerpo"),
    [
        ("GET", f"{_BASE}?anio=2026", None),
        ("POST", _BASE, _alta()),
        ("PATCH", f"{_BASE}/9", {"nombre": "X"}),
        ("DELETE", f"{_BASE}/9", None),
    ],
)
def test_otros_roles_reciben_403(client, db, rol, metodo, url, cuerpo):
    simular_sesion(app, usuario_con_roles(rol))

    r = client.request(metodo, url, json=cuerpo)

    assert r.status_code == 403
    assert r.json()["code"] == "SIN_PERMISO"
    assert db["orden"] == []


@pytest.mark.parametrize(
    ("metodo", "url", "cuerpo"),
    [
        ("POST", _BASE, _alta()),
        ("PATCH", f"{_BASE}/9", {"nombre": "X"}),
        ("DELETE", f"{_BASE}/9", None),
    ],
)
def test_las_escrituras_exigen_la_matriz(client, db, metodo, url, cuerpo):
    simular_sesion(app, replace(usuario_con_roles("ADMIN"), id_agencia="002"))

    r = client.request(metodo, url, json=cuerpo)

    assert r.status_code == 403
    assert r.json()["code"] == "ACCESO_EXCLUSIVO_MATRIZ"


def test_la_consulta_no_exige_la_matriz(client, monkeypatch):
    monkeypatch.setattr(repo, "listar", lambda conn, i, f: [])
    simular_sesion(app, replace(usuario_con_roles("CONTADOR"), id_agencia="002"))

    assert client.get(_BASE, params={"anio": 2026}).status_code == 200


@pytest.mark.parametrize(
    ("metodo", "url", "cuerpo"),
    [
        ("POST", _BASE, _alta()),
        ("PATCH", f"{_BASE}/9", {"nombre": "X"}),
        ("DELETE", f"{_BASE}/9", None),
    ],
)
def test_las_escrituras_exigen_id_interno(client, db, metodo, url, cuerpo):
    app.dependency_overrides[resolver_id_interno] = lambda: None

    r = client.request(metodo, url, json=cuerpo)

    assert r.status_code == 403
    assert r.json()["code"] == "USUARIO_INTERNO_NO_VINCULADO"
    assert db["orden"] == []


# ---------------------------------------------------------------------------
# Contrato
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ruta", "metodo", "operation_id", "estados"),
    [
        (_BASE, "get", "PARFeriados", {"200", "400", "401", "403"}),
        (_BASE, "post", "PARFeriadoCrear", {"201", "400", "403", "409", "422"}),
        (
            f"{_BASE}/{{id_feriado}}",
            "patch",
            "PARFeriadoEditar",
            {"200", "404", "409", "422"},
        ),
        (
            f"{_BASE}/{{id_feriado}}",
            "delete",
            "PARFeriadoEliminar",
            {"204", "404", "409", "422"},
        ),
    ],
)
def test_contrato_en_openapi(ruta, metodo, operation_id, estados):
    operacion = app.openapi()["paths"][ruta][metodo]

    assert operacion["operationId"] == operation_id
    assert operacion["x-roles"] == ["ADMIN", "SUPERVISOR", "CONTADOR"]
    assert estados <= set(operacion["responses"])


def test_contrato_documenta_los_codigos():
    respuestas = app.openapi()["paths"][_BASE]["post"]["responses"]

    for code in [
        "FERIADO_DUPLICADO",
        "FECHA_EN_CURSO",
        "DIA_CERRADO",
        "PERIODO_CERRADO",
        "FECHA_CON_MOVIMIENTOS",
    ]:
        assert code in respuestas["409"]["description"]
    for code in [
        "CIUDAD_NO_ENCONTRADA",
        "FERIADO_AMBITO_INMUTABLE",
        "RANGO_INVALIDO",
        "RANGO_DEMASIADO_LARGO",
        "TRASLADO_INCOMPLETO",
        "TRASLADO_INVALIDO",
    ]:
        assert code in respuestas["422"]["description"]


def test_contrato_cuerpos():
    esquemas = app.openapi()["components"]["schemas"]

    entrada = esquemas["FeriadoEntrada"]
    assert set(entrada["properties"]) == {
        "nombre",
        "fechaDesde",
        "fechaHasta",
        "fechaOriginal",
        "motivoTraslado",
        "idCiudad",
    }
    assert set(entrada["required"]) == {"nombre", "fechaDesde", "fechaHasta"}
    assert entrada["additionalProperties"] is False
    assert esquemas["FeriadoParche"]["additionalProperties"] is False
    assert "anulado" not in esquemas["Feriado"]["properties"]


# ---------------------------------------------------------------------------
# SQL del repositorio
# ---------------------------------------------------------------------------


def _sql(llamada):
    conn = MagicMock()
    conn.execute.return_value.scalar.return_value = None
    conn.execute.return_value.scalar_one.return_value = 50
    conn.execute.return_value.rowcount = 1
    conn.execute.return_value.mappings.return_value.first.return_value = None
    conn.execute.return_value.mappings.return_value = []
    conn.execute.return_value.scalars.return_value = []
    resultado = llamada(conn)
    return (
        resultado,
        str(conn.execute.call_args.args[0]),
        conn.execute.call_args.args[1],
    )


def test_sql_solape_nacional_bloquea_el_rango():
    resultado, sql, params = _sql(
        lambda c: repo.hay_solape_nacional(c, date(2026, 12, 24), date(2026, 12, 25), 9)
    )

    assert resultado is False
    assert "Contabilidad.Feriado WITH (UPDLOCK, HOLDLOCK)" in sql
    assert "FestivaNacional = 1" in sql
    assert "FechaDesde <= :hasta AND FechaHasta >= :desde" in sql
    assert params == {
        "desde": date(2026, 12, 24),
        "hasta": date(2026, 12, 25),
        "excepto": 9,
    }


def test_sql_solape_local_mira_solo_la_misma_ciudad():
    _, sql, params = _sql(
        lambda c: repo.hay_solape_local(
            c, 17, date(2026, 12, 6), date(2026, 12, 6), None
        )
    )

    assert "Contabilidad.Feriado WITH (UPDLOCK, HOLDLOCK)" in sql
    assert "FestivaLocal = 1 AND IdCiudad = :ciudad" in sql
    assert params["ciudad"] == 17


@pytest.mark.parametrize(
    ("ciudad", "nacional", "local"), [(None, True, False), (17, False, True)]
)
def test_sql_insertar_deriva_el_ambito_de_la_ciudad(ciudad, nacional, local):
    resultado, sql, params = _sql(
        lambda c: repo.insertar(
            c,
            {
                "nombre": "N",
                "fecha_desde": date(2026, 12, 28),
                "fecha_hasta": date(2026, 12, 28),
                "fecha_original": None,
                "motivo_traslado": None,
                "id_ciudad": ciudad,
                "actor": 1,
            },
        )
    )

    assert resultado == 50
    assert ":motivo_traslado, :nacional, :local, :id_ciudad, :actor" in sql
    assert (params["nacional"], params["local"]) == (nacional, local)
    assert params["id_ciudad"] == ciudad
    assert "CASE WHEN :fecha_original IS NULL THEN 0 ELSE 1 END" in sql
    assert "FechaRegistro" not in sql  # usa su default (hora de Ecuador)


def test_sql_actualizar_no_cambia_el_ambito():
    _, sql, params = _sql(
        lambda c: repo.actualizar(
            c,
            8,
            {
                "nombre": "N",
                "fecha_desde": date(2026, 12, 25),
                "fecha_hasta": date(2026, 12, 25),
                "fecha_original": None,
                "motivo_traslado": None,
                "id_ciudad": 18,
            },
        )
    )

    assert "IdCiudad = :id_ciudad" in sql
    assert "FestivaNacional" not in sql
    assert "FestivaLocal" not in sql
    assert params["id"] == 8


def test_dias_feriados_expande_y_recorta_los_rangos():
    conn = MagicMock()
    conn.execute.return_value.all.return_value = [
        SimpleNamespace(desde=date(2027, 2, 6), hasta=date(2027, 2, 9)),
        SimpleNamespace(desde=date(2027, 2, 9), hasta=date(2027, 2, 9)),
        SimpleNamespace(desde=date(2027, 2, 28), hasta=date(2027, 3, 2)),
    ]

    dias = repo.dias_feriados(conn, date(2027, 2, 8), date(2027, 2, 28), "001")

    assert dias == {date(2027, 2, 8), date(2027, 2, 9), date(2027, 2, 28)}
    sql = str(conn.execute.call_args.args[0])
    assert "a.IdAgencia = :agencia AND a.IdCiudad = f.IdCiudad" in sql
    assert "c.EsFeriado = 1 AND c.IdFeriado IS NULL" in sql
    assert conn.execute.call_args.args[1]["agencia"] == "001"


def test_sql_dias_marcados_incluye_los_sembrados_sin_vinculo():
    _, sql, params = _sql(
        lambda c: repo.dias_marcados_por(c, 9, date(2026, 12, 25), date(2026, 12, 25))
    )

    assert "WITH (UPDLOCK, HOLDLOCK)" in sql
    assert "IdFeriado = :id" in sql
    assert "EsFeriado = 1 AND IdFeriado IS NULL" in sql
    assert params == {"id": 9, "desde": date(2026, 12, 25), "hasta": date(2026, 12, 25)}


@pytest.mark.parametrize(
    ("llamada", "fragmento"),
    [
        (
            lambda c: repo.marcar_dia(c, date(2026, 12, 28), 9),
            "SET EsFeriado = 1, IdFeriado = :id",
        ),
        (
            lambda c: repo.desmarcar_dia(c, date(2026, 12, 28)),
            "SET EsFeriado = 0, IdFeriado = NULL",
        ),
        (
            lambda c: repo.eliminar(c, 9),
            "DELETE FROM Contabilidad.Feriado WHERE IdFeriado = :id",
        ),
        (lambda c: repo.es_dia_contable(c, date(2026, 12, 28)), "SELECT EsDiaContable"),
    ],
)
def test_sql_calendario_y_baja(llamada, fragmento):
    _, sql, _ = _sql(llamada)

    assert fragmento in sql
