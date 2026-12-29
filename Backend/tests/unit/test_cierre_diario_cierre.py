"""E4-06 (#384), PR 2: cierre diario (POST /cierres-diarios y GET .../pendiente).

Sin BD: se monkeypatchea cierre_diario_repository con un calendario en memoria y la
conexión es un Mock con begin(). El evento de éxito se encola en la transacción
(`_evento_encolado`); el de bloqueo queda en `eventos_auditados` (conftest).
"""

import json
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.core.api.errors import problema
from app.core.database.db import cooperativa
from app.core.security.operador import resolver_id_interno
from app.main import app
from app.modules.atm import redes
from app.modules.contabilidad import cierre_diario, repository
from app.modules.contabilidad import cierre_diario_repository as repo
from app.modules.contabilidad import seguro_depositos_repository as repo_seguro
from tests.sesion import ID_AUDITORIA, simular_sesion, usuario_con_roles

_BASE = "/api/v1/contabilidad/cierres-diarios"
_PENDIENTE = f"{_BASE}/pendiente"
_BACKEND = Path(__file__).resolve().parents[2]

# Calendario de prueba: jueves 26 a martes 1 (vigente). 28 y 29: fin de semana.
_CALENDARIO = {
    date(2026, 11, 26): (326, True),
    date(2026, 11, 27): (327, True),
    date(2026, 11, 28): (328, False),
    date(2026, 11, 29): (329, False),
    date(2026, 11, 30): (330, True),
    date(2026, 12, 1): (331, True),
    date(2026, 12, 2): (332, True),
}
_VIGENTE = date(2026, 12, 1)
_CODIGOS_PASOS = [
    "TRANSACCIONES_SIN_ASIENTO",
    "JORNADAS_ABIERTAS",
    "ASIENTOS_SIN_CONTABILIZAR",
    "RETENIDOS",
    "CUADRE_DEL_DIA",
    "RED_PARTIDAS",  # E10-04: saldos de redes contra partidas abiertas
    "SEGURO_DEPOSITOS",  # E4-09: solo actúa el último día contable del mes
]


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
def cal(monkeypatch):
    """Calendario y cierres en memoria; los conteos de los pasos se cambian aquí."""
    estado = {
        "cerrados": set(),  # IdFechaContable con fila CERRADO
        "meses_abiertos": {(2026, 11), (2026, 12)},  # PeriodoContable ABIERTO
        "conteos": {
            "transacciones": 0,
            "jornadas": 0,
            "asientos": 0,
            "retenidos": 0,
        },
        "totales": {
            "numero_asientos": 4,
            "total_debitos": Decimal("1500.00"),
            "total_creditos": Decimal("1500.00"),
        },
        "insertados": [],
        "orden": [],
        "fecha_jornadas": [],
    }

    def _fila(fecha):
        id_, contable = _CALENDARIO[fecha]
        return {
            "id_fecha_contable": id_,
            "fecha": fecha,
            "es_dia_contable": contable,
            "estado_cierre": "CERRADO" if id_ in estado["cerrados"] else None,
        }

    def _dia_por_fecha(conn, fecha):
        estado["orden"].append("dia_por_fecha")
        return _fila(fecha) if fecha in _CALENDARIO else None

    def _ultimo_cerrado(conn):
        fechas = [f for f, (i, _) in _CALENDARIO.items() if i in estado["cerrados"]]
        if not fechas:
            return None
        f = max(fechas)
        return {"id_fecha_contable": _CALENDARIO[f][0], "fecha": f}

    def _siguiente(conn, despues_de):
        fechas = sorted(f for f, (_, c) in _CALENDARIO.items() if c and f > despues_de)
        return _fila(fechas[0]) if fechas else None

    def _anterior(conn, antes_de):
        fechas = sorted(f for f, (_, c) in _CALENDARIO.items() if c and f < antes_de)
        return _fila(fechas[-1]) if fechas else None

    def _primero_abierto(conn, desde, antes_de):
        fechas = sorted(
            f
            for f, (_, c) in _CALENDARIO.items()
            if c
            and desde <= f < antes_de
            and (f.year, f.month) in estado["meses_abiertos"]
        )
        return _fila(fechas[0]) if fechas else None

    def _abierto_entre(conn, desde, hasta):
        return any(
            c and desde < f < hasta and i not in estado["cerrados"]
            for f, (i, c) in _CALENDARIO.items()
        )

    def _bloquear_dia(conn, id_):
        estado["orden"].append("bloquear_dia")
        return "CERRADO" if id_ in estado["cerrados"] else None

    def _jornadas(conn, fecha):
        estado["fecha_jornadas"].append(fecha)
        return estado["conteos"]["jornadas"]

    def _insertar(conn, datos):
        estado["orden"].append("insertar")
        estado["insertados"].append(datos)
        estado["cerrados"].add(datos["id"])
        return {"fecha_cierre": datetime(2026, 12, 2, 0, 30)}

    def _reservar(conn, id_):
        estado["orden"].append(f"reservar:{id_}")

    def _applock(conn):
        estado["orden"].append("applock")

    monkeypatch.setattr(cierre_diario, "_fecha_vigente", lambda conn: _VIGENTE)
    monkeypatch.setattr(repository, "bloquear_dia_contable", _reservar)
    monkeypatch.setattr(repository, "bloquear_contabilizacion", _applock)
    monkeypatch.setattr(repo, "dia_por_fecha", _dia_por_fecha)
    monkeypatch.setattr(repo, "ultimo_cerrado", _ultimo_cerrado)
    monkeypatch.setattr(repo, "siguiente_dia_contable", _siguiente)
    monkeypatch.setattr(repo, "ultimo_dia_contable_antes", _anterior)
    monkeypatch.setattr(repo, "primer_dia_contable_abierto", _primero_abierto)
    monkeypatch.setattr(repo, "hay_dia_abierto_entre", _abierto_entre)
    monkeypatch.setattr(repo, "bloquear_dia", _bloquear_dia)
    monkeypatch.setattr(
        repo,
        "transacciones_sin_asiento",
        lambda conn, i: estado["conteos"]["transacciones"],
    )
    monkeypatch.setattr(repo, "jornadas_abiertas", _jornadas)
    monkeypatch.setattr(
        repo, "asientos_sin_contabilizar", lambda conn, i: estado["conteos"]["asientos"]
    )
    monkeypatch.setattr(
        repo, "retenidos_descuadrados", lambda conn: estado["conteos"]["retenidos"]
    )

    def _totales(conn, i):
        estado["orden"].append("totales")
        return estado["totales"]

    monkeypatch.setattr(repo, "totales_del_dia", _totales)
    monkeypatch.setattr(repo, "insertar_cierre", _insertar)
    # E4-09: ningún día de estas pruebas es el último día contable de su mes
    monkeypatch.setattr(repo_seguro, "ultimo_dia_contable", lambda conn, d, h: None)
    # E10-04: sin diferencias en redes (se prueba en test_atm_redes)
    monkeypatch.setattr(redes, "verificar_cuentas", lambda conn, fecha: [])
    return estado


def _cerrar(client, fecha):
    return client.post(_BASE, json={"fecha": fecha})


def _evento_encolado(conn):
    (contenido,) = [
        args[1]["contenido"]
        for args, _ in conn.execute.call_args_list
        if "INSERT Auditoria.EventoPendiente" in str(args[0])
    ]
    return json.loads(contenido)


def _sin_evento_encolado(conn):
    return not any(
        "INSERT Auditoria.EventoPendiente" in str(args[0])
        for args, _ in conn.execute.call_args_list
    )


# ---------------------------------------------------------------------------
# POST: caso feliz
# ---------------------------------------------------------------------------


def test_cierra_el_dia_y_responde_201(client, conn, cal):
    cal["cerrados"].add(327)

    r = _cerrar(client, "2026-11-30")

    assert r.status_code == 201
    cuerpo = r.json()
    assert cuerpo["idFechaContable"] == 330
    assert cuerpo["fecha"] == "2026-11-30"
    assert cuerpo["estado"] == "CERRADO"
    assert (
        cuerpo["numeroAsientos"],
        cuerpo["totalDebitos"],
        cuerpo["totalCreditos"],
    ) == (
        4,
        1500.0,
        1500.0,
    )
    assert [p["codigo"] for p in cuerpo["pasos"]] == _CODIGOS_PASOS
    assert {p["estado"] for p in cuerpo["pasos"]} == {"OK"}
    assert cal["insertados"] == [
        {
            "id": 330,
            "actor": ID_AUDITORIA,
            "numero_asientos": 4,
            "total_debitos": Decimal("1500.00"),
            "total_creditos": Decimal("1500.00"),
        }
    ]
    conn.begin.assert_called_once()
    evento = _evento_encolado(conn)
    assert (evento["codigo"], evento["resultado"]) == ("CON_CIERRE_DIARIO", "Exitoso")
    assert evento["tablaAfectada"] == "Contabilidad.CierreDiario"
    assert evento["idObjetivo"] == "330"
    assert "asientos=4 debitos=1500.00 creditos=1500.00" in evento["descripcion"]


def test_cierre_no_confirma_si_falla_la_evidencia(conn, cal, monkeypatch):
    from app.core.security.operador import RegistroAuditado

    def falla(registro, conexion):
        assert conexion is conn
        assert cal["orden"][-1] == "insertar"
        raise RuntimeError("bandeja no disponible")

    monkeypatch.setattr(RegistroAuditado, "confirmar", falla)
    with pytest.raises(RuntimeError, match="bandeja no disponible"):
        cierre_diario.cerrar(
            conn,
            usuario_con_roles("CONTADOR"),
            ID_AUDITORIA,
            "local",
            date(2026, 11, 30),
        )
    assert conn.begin.return_value.__exit__.call_args.args[0] is RuntimeError
    conn.commit.assert_not_called()


def test_reserva_el_dia_antes_del_applock_y_registra_al_final(client, cal):
    """El día se reserva primero: espera a las operaciones que ya lo fijaron, y ellas
    necesitan el applock de contabilización para terminar. Con el applock, que serializa
    el cierre con el motor, bóveda y las aprobaciones, se vuelve a leer y se verifica."""
    assert _cerrar(client, "2026-11-30").status_code == 201

    assert cal["orden"] == [
        "dia_por_fecha",
        "reservar:330",
        "applock",
        "dia_por_fecha",
        "bloquear_dia",
        "totales",  # CUADRE_DEL_DIA
        "totales",  # el registro del cierre
        "insertar",
    ]


def test_jornadas_se_buscan_hasta_el_dia_que_se_cierra(client, cal):
    assert _cerrar(client, "2026-11-30").status_code == 201

    assert cal["fecha_jornadas"] == [date(2026, 11, 30)]


# ---------------------------------------------------------------------------
# Orden y primer cierre
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fecha", ["2026-11-26", "2026-11-27", "2026-11-30"])
def test_primer_cierre_admite_cualquier_dia_contable_pasado(client, cal, fecha):
    r = _cerrar(client, fecha)

    assert r.status_code == 201
    assert r.json()["fecha"] == fecha


def test_despues_del_primer_cierre_se_exige_el_orden(client, conn, cal):
    cal["cerrados"].add(326)

    r = _cerrar(client, "2026-11-30")

    assert r.status_code == 409
    assert r.json()["code"] == "DIA_ANTERIOR_ABIERTO"
    assert cal["insertados"] == []
    assert _sin_evento_encolado(conn)


def test_los_dias_no_contables_no_bloquean_el_orden(client, cal):
    cal["cerrados"].update({326, 327})

    assert _cerrar(client, "2026-11-30").status_code == 201


def test_dia_anterior_al_ultimo_cierre_es_409(client, cal):
    cal["cerrados"].add(327)

    r = _cerrar(client, "2026-11-26")

    assert r.status_code == 409
    assert r.json()["code"] == "DIA_ANTERIOR_AL_INICIO"


@pytest.mark.parametrize("fecha", ["2026-12-01", "2026-12-02"])
def test_no_se_cierra_el_dia_en_curso_ni_uno_futuro(client, cal, fecha):
    r = _cerrar(client, fecha)

    assert r.status_code == 409
    assert r.json()["code"] == "DIA_EN_CURSO"


@pytest.mark.parametrize("fecha", ["2026-11-28", "2026-11-29"])
def test_dia_no_contable_es_409(client, cal, fecha):
    r = _cerrar(client, fecha)

    assert r.status_code == 409
    assert r.json()["code"] == "DIA_NO_CONTABLE"


def test_fecha_fuera_del_calendario_es_404(client, cal, eventos_auditados):
    r = _cerrar(client, "2025-01-02")

    assert r.status_code == 404
    assert r.json()["code"] == "FECHA_NO_ENCONTRADA"
    fallo = eventos_auditados[-1]
    assert (fallo.accion, fallo.resultado) == ("CON_CIERRE_DIARIO", "Fallido")
    assert "motivo=FECHA_NO_ENCONTRADA" in fallo.descripcion


def test_dia_ya_cerrado_es_409(client, cal):
    cal["cerrados"].add(330)

    r = _cerrar(client, "2026-11-30")

    assert r.status_code == 409
    assert r.json()["code"] == "DIA_YA_CERRADO"


def test_otro_cierre_del_mismo_dia_que_gano_la_carrera_es_409(client, cal, monkeypatch):
    def _duplicado(conn, datos):
        raise IntegrityError(
            "INSERT ...",
            {},
            Exception("[23000] Violation of PRIMARY KEY. (2627) (SQLExecDirectW)"),
        )

    monkeypatch.setattr(repo, "insertar_cierre", _duplicado)

    r = _cerrar(client, "2026-11-30")

    assert r.status_code == 409
    assert r.json()["code"] == "DIA_YA_CERRADO"
    assert "PRIMARY" not in r.text


# ---------------------------------------------------------------------------
# Verificaciones: 409 CIERRE_BLOQUEADO
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("conteo", "codigo"),
    [
        ("transacciones", "TRANSACCIONES_SIN_ASIENTO"),
        ("jornadas", "JORNADAS_ABIERTAS"),
        ("asientos", "ASIENTOS_SIN_CONTABILIZAR"),
        ("retenidos", "RETENIDOS"),
    ],
)
def test_cada_verificacion_fallida_bloquea_el_cierre(
    client, conn, cal, eventos_auditados, conteo, codigo
):
    cal["conteos"][conteo] = 3

    r = _cerrar(client, "2026-11-30")

    assert r.status_code == 409
    cuerpo = r.json()
    assert cuerpo["code"] == "CIERRE_BLOQUEADO"
    assert len(cuerpo["bloqueos"]) == 1
    assert cuerpo["bloqueos"][0].startswith(f"{codigo}: 3 ")
    assert cal["insertados"] == []
    assert _sin_evento_encolado(conn)
    bloqueo = eventos_auditados[-1]
    assert (bloqueo.accion, bloqueo.resultado) == ("CON_CIERRE_BLOQUEADO", "Fallido")
    assert bloqueo.id_registro == "330"
    assert f"fecha=2026-11-30 pasos={codigo}" in bloqueo.descripcion
    assert not any(e.accion == "CON_CIERRE_DIARIO" for e in eventos_auditados)


def test_retenido_descuadrado_detiene_el_cierre_integral(client, cal):
    """E6-05 (#394): un descalce entre el retenido y las retenciones activas detiene
    el cierre, sin llamar a usp_ValidarCierreDiario."""
    cal["conteos"]["retenidos"] = 1

    r = _cerrar(client, "2026-11-30")

    assert r.json()["code"] == "CIERRE_BLOQUEADO"
    assert r.json()["bloqueos"] == [
        "RETENIDOS: 1 cuenta(s) con saldo retenido distinto de sus retenciones activas."
    ]


def test_descuadre_de_debitos_y_creditos_bloquea(client, cal):
    cal["totales"]["total_creditos"] = Decimal("1499.99")

    r = _cerrar(client, "2026-11-30")

    assert r.status_code == 409
    assert r.json()["bloqueos"] == [
        "CUADRE_DEL_DIA: Los débitos y créditos del día no cuadran."
    ]


def test_informa_todos_los_pasos_fallidos_en_orden(client, cal):
    cal["conteos"].update(transacciones=1, jornadas=2, asientos=3, retenidos=4)

    r = _cerrar(client, "2026-11-30")

    codigos = [b.split(":")[0] for b in r.json()["bloqueos"]]
    assert codigos == _CODIGOS_PASOS[:4]


@pytest.mark.parametrize("conteo", ["transacciones", "jornadas", "retenidos"])
def test_paso_no_disponible_no_bloquea(client, cal, conteo):
    """La vista o la tabla no existe en esta base: se informa y no bloquea."""
    cal["conteos"][conteo] = None

    r = _cerrar(client, "2026-11-30")

    assert r.status_code == 201
    no_disponibles = [p for p in r.json()["pasos"] if p["estado"] == "NO_DISPONIBLE"]
    assert len(no_disponibles) == 1
    assert no_disponibles[0]["cantidad"] is None


# ---------------------------------------------------------------------------
# GET /cierres-diarios/pendiente
# ---------------------------------------------------------------------------


def test_pendiente_del_primer_cierre_propone_el_primer_dia_abierto(client, cal):
    r = client.get(_PENDIENTE)

    assert r.status_code == 200
    cuerpo = r.json()
    assert cuerpo["fecha"] == "2026-11-26"
    assert cuerpo["idFechaContable"] == 326
    assert cuerpo["primerCierre"] is True
    assert cuerpo["ultimoCerrado"] is None
    assert cuerpo["puedeCerrar"] is True
    assert [p["codigo"] for p in cuerpo["pasos"]] == _CODIGOS_PASOS
    assert cal["insertados"] == []


def test_desde_el_primer_dia_propuesto_se_cierra_el_mes_completo(client, cal):
    """Ningún día contable del mes queda fuera: es lo que exige el cierre mensual."""
    cerrados = []
    while (fecha := client.get(_PENDIENTE).json()["fecha"]) is not None:
        assert _cerrar(client, fecha).status_code == 201
        cerrados.append(fecha)

    assert cerrados == ["2026-11-26", "2026-11-27", "2026-11-30"]


def test_primer_cierre_no_propone_meses_previos_aunque_sigan_abiertos(
    client, cal, monkeypatch
):
    """Los meses anteriores al sistema siguen ABIERTOS y no se cierran."""
    monkeypatch.setitem(_CALENDARIO, date(2026, 10, 30), (303, True))
    cal["meses_abiertos"].add((2026, 10))

    assert client.get(_PENDIENTE).json()["fecha"] == "2026-11-26"


def test_primer_cierre_con_el_mes_anterior_cerrado_propone_el_mes_vigente(
    client, cal, monkeypatch
):
    monkeypatch.setattr(cierre_diario, "_fecha_vigente", lambda conn: date(2026, 12, 2))
    cal["meses_abiertos"].discard((2026, 11))

    assert client.get(_PENDIENTE).json()["fecha"] == "2026-12-01"


@pytest.mark.parametrize(
    ("fecha", "inicio"),
    [
        (date(2026, 12, 15), date(2026, 11, 1)),
        (date(2026, 12, 1), date(2026, 11, 1)),
        (date(2027, 1, 31), date(2026, 12, 1)),
    ],
)
def test_inicio_del_mes_anterior(fecha, inicio):
    assert cierre_diario._inicio_mes_anterior(fecha) == inicio


def test_primer_cierre_sin_meses_abiertos_propone_el_ultimo_dia(client, cal):
    cal["meses_abiertos"].clear()

    cuerpo = client.get(_PENDIENTE).json()

    assert (cuerpo["fecha"], cuerpo["primerCierre"]) == ("2026-11-30", True)


def test_primer_dia_abierto_busca_en_los_meses_abiertos():
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.first.return_value = None

    desde = date(2026, 11, 1)
    assert repo.primer_dia_contable_abierto(conn, desde, _VIGENTE) is None

    sql, params = conn.execute.call_args.args
    assert "p.Estado = 'ABIERTO'" in str(sql)
    assert "f.Fecha >= :desde AND f.Fecha < :fecha" in str(sql)
    assert "ORDER BY f.Fecha\n" in str(sql)
    assert params == {"desde": desde, "fecha": _VIGENTE}


def test_pendiente_es_el_dia_contable_siguiente_al_ultimo_cerrado(client, cal):
    cal["cerrados"].add(327)

    cuerpo = client.get(_PENDIENTE).json()

    assert (cuerpo["fecha"], cuerpo["ultimoCerrado"]) == ("2026-11-30", "2026-11-27")
    assert cuerpo["primerCierre"] is False


def test_pendiente_sin_dias_por_cerrar(client, cal):
    cal["cerrados"].add(330)

    cuerpo = client.get(_PENDIENTE).json()

    assert cuerpo["fecha"] is None
    assert cuerpo["puedeCerrar"] is False
    assert cuerpo["pasos"] == []


def test_pendiente_informa_las_verificaciones_sin_escribir(client, conn, cal):
    cal["conteos"]["jornadas"] = 2

    cuerpo = client.get(_PENDIENTE).json()

    assert cuerpo["puedeCerrar"] is False
    jornadas = next(p for p in cuerpo["pasos"] if p["codigo"] == "JORNADAS_ABIERTAS")
    assert (jornadas["estado"], jornadas["cantidad"]) == ("FALLIDO", 2)
    assert cal["insertados"] == []
    assert "applock" not in cal["orden"]
    assert _sin_evento_encolado(conn)


# ---------------------------------------------------------------------------
# Registro de pasos ampliable
# ---------------------------------------------------------------------------


def test_un_paso_registrado_se_ejecuta_y_puede_bloquear(client, cal, monkeypatch):
    monkeypatch.setattr(cierre_diario, "PASOS", list(cierre_diario.PASOS))
    cierre_diario.registrar_paso(
        cierre_diario.Paso(
            "DEVENGO_PRUEBA",
            "Devengo de prueba",
            lambda conn, dia: cierre_diario.Resultado(
                "FALLIDO", 1, "Falta el devengo."
            ),
        )
    )

    r = _cerrar(client, "2026-11-30")

    assert r.json()["bloqueos"] == ["DEVENGO_PRUEBA: Falta el devengo."]


def _paso_que_escribe(cal, monkeypatch, estado: cierre_diario.Estado = "OK"):
    monkeypatch.setattr(cierre_diario, "PASOS", list(cierre_diario.PASOS))

    def verificar(conn, dia):
        cal["orden"].append("verificar_escritura")
        return cierre_diario.Resultado(estado, 0, "Vista previa.")

    def aplicar(conn, dia, contexto):
        cal["orden"].append("aplicar")
        cal["aplicados"] = (dia, contexto.actor)

    cierre_diario.registrar_paso(
        cierre_diario.Paso("ASIENTO_PRUEBA", "Asiento de prueba", verificar, aplicar)
    )


def test_la_escritura_corre_despues_de_los_pasos_y_antes_de_los_totales(
    client, cal, monkeypatch
):
    _paso_que_escribe(cal, monkeypatch)

    r = _cerrar(client, "2026-11-30")

    assert r.status_code == 201
    orden = cal["orden"]
    assert orden.index("verificar_escritura") < orden.index("aplicar")
    # La última lectura de totales es la del registro (la primera es CUADRE_DEL_DIA)
    ultimos_totales = len(orden) - 1 - orden[::-1].index("totales")
    assert orden.index("aplicar") < ultimos_totales < orden.index("insertar")
    dia, actor = cal["aplicados"]
    assert dia == cierre_diario.Dia(330, date(2026, 11, 30))
    assert actor == ID_AUDITORIA


def test_la_vista_previa_no_escribe(client, cal, monkeypatch):
    _paso_que_escribe(cal, monkeypatch)

    r = client.get(_PENDIENTE)

    assert r.status_code == 200
    assert "verificar_escritura" in cal["orden"]
    assert "aplicar" not in cal["orden"]


def test_si_un_paso_falla_no_se_escribe(client, cal, monkeypatch):
    _paso_que_escribe(cal, monkeypatch, estado="FALLIDO")

    r = _cerrar(client, "2026-11-30")

    assert r.status_code == 409
    assert "aplicar" not in cal["orden"]
    assert "insertar" not in cal["orden"]


def test_si_la_escritura_falla_no_se_cierra_el_dia(client, cal, monkeypatch):
    monkeypatch.setattr(cierre_diario, "PASOS", list(cierre_diario.PASOS))

    def aplicar(conn, dia, contexto):
        raise problema(409, "SEGURO_DEPOSITOS_RECHAZADO", "Rechazado.")

    cierre_diario.registrar_paso(
        cierre_diario.Paso(
            "ASIENTO_PRUEBA",
            "Asiento de prueba",
            lambda conn, dia: cierre_diario.Resultado("OK", 0, "Bien."),
            aplicar,
        )
    )

    r = _cerrar(client, "2026-11-30")

    assert r.status_code == 409
    assert r.json()["code"] == "SEGURO_DEPOSITOS_RECHAZADO"
    assert "insertar" not in cal["orden"]


def test_no_se_registra_dos_veces_el_mismo_paso(monkeypatch):
    monkeypatch.setattr(cierre_diario, "PASOS", list(cierre_diario.PASOS))

    with pytest.raises(ValueError, match="RETENIDOS"):
        cierre_diario.registrar_paso(
            cierre_diario.Paso("RETENIDOS", "Otro", lambda conn, dia: None)  # type: ignore[arg-type,return-value]
        )


# ---------------------------------------------------------------------------
# Roles, matriz y vínculo
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("rol", ["CONTADOR", "ADMIN", "SUPERVISOR"])
def test_roles_del_cierre(client, cal, rol):
    simular_sesion(app, usuario_con_roles(rol))

    assert client.get(_PENDIENTE).status_code == 200
    assert _cerrar(client, "2026-11-30").status_code == 201


@pytest.mark.parametrize(
    "rol", ["AUDITOR", "CAJERO", "ASESOR", "APROBADOR_CREDITO", "CUMPLIMIENTO"]
)
@pytest.mark.parametrize("metodo", ["GET", "POST"])
def test_otros_roles_reciben_403(client, cal, rol, metodo):
    simular_sesion(app, usuario_con_roles(rol))

    if metodo == "GET":
        r = client.get(_PENDIENTE)
    else:
        r = _cerrar(client, "2026-11-30")

    assert r.status_code == 403
    assert r.json()["code"] == "SIN_PERMISO"
    assert cal["insertados"] == []


def test_cerrar_exige_id_interno(client, cal):
    app.dependency_overrides[resolver_id_interno] = lambda: None

    r = _cerrar(client, "2026-11-30")

    assert r.status_code == 403
    assert r.json()["code"] == "USUARIO_INTERNO_NO_VINCULADO"
    assert cal["insertados"] == []


def test_fuera_de_la_matriz_es_403(client, cal):
    simular_sesion(app, replace(usuario_con_roles("CONTADOR"), id_agencia="002"))

    r = _cerrar(client, "2026-11-30")

    assert r.status_code == 403
    assert r.json()["code"] == "ACCESO_EXCLUSIVO_MATRIZ"


# ---------------------------------------------------------------------------
# Contrato
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ruta", "metodo", "operation_id", "estados"),
    [
        (_PENDIENTE, "get", "CON07Pendiente", {"200", "401", "403"}),
        (_BASE, "post", "CON07Cerrar", {"201", "400", "401", "403", "404", "409"}),
    ],
)
def test_contrato_en_openapi(ruta, metodo, operation_id, estados):
    operacion = app.openapi()["paths"][ruta][metodo]

    assert operacion["operationId"] == operation_id
    assert operacion["x-roles"] == ["CONTADOR", "ADMIN", "SUPERVISOR"]
    assert estados <= set(operacion["responses"])
    assert "501" not in operacion["responses"]


def test_contrato_documenta_los_codigos_del_cierre():
    respuestas = app.openapi()["paths"][_BASE]["post"]["responses"]

    for code in [
        "CIERRE_BLOQUEADO",
        "DIA_ANTERIOR_ABIERTO",
        "DIA_ANTERIOR_AL_INICIO",
        "DIA_YA_CERRADO",
        "DIA_EN_CURSO",
        "DIA_NO_CONTABLE",
        *_CODIGOS_PASOS,
    ]:
        assert code in respuestas["409"]["description"]
    assert "FECHA_NO_ENCONTRADA" in respuestas["404"]["description"]


def test_contrato_cuerpos():
    esquemas = app.openapi()["components"]["schemas"]

    crear = esquemas["CierreDiarioCrear"]
    assert set(crear["properties"]) == {"fecha"}
    assert crear["required"] == ["fecha"]
    assert crear["additionalProperties"] is False
    paso = esquemas["PasoCierre"]
    assert paso["properties"]["estado"]["enum"] == ["OK", "FALLIDO", "NO_DISPONIBLE"]
    assert set(esquemas["CierrePendiente"]["properties"]) == {
        "fecha",
        "idFechaContable",
        "primerCierre",
        "ultimoCerrado",
        "puedeCerrar",
        "pasos",
    }


@pytest.mark.parametrize(
    "cuerpo",
    [
        {},
        {"fecha": "30/11/2026"},
        {"fecha": "2026-11-31"},
        {"fecha": 20261130},
        {"fecha": "2026-11-30", "forzar": True},
    ],
)
def test_cuerpo_invalido_es_400(client, cal, cuerpo):
    r = client.post(_BASE, json=cuerpo)

    assert r.status_code == 400
    assert r.json()["code"] == "DATOS_INVALIDOS"
    assert cal["insertados"] == []


@pytest.mark.parametrize("url", [f"{_PENDIENTE}?fecha=2026-11-30", f"{_BASE}?forzar=1"])
def test_parametros_de_consulta_son_400(client, cal, url):
    r = (
        client.get(url)
        if "pendiente" in url
        else client.post(url, json={"fecha": "2026-11-30"})
    )

    assert r.status_code == 400
    assert r.json()["code"] == "PARAMETRO_INVALIDO"


# ---------------------------------------------------------------------------
# Concurrencia con el trigger del PR 1
# ---------------------------------------------------------------------------


def test_el_registro_que_inserta_el_cierre_es_el_que_lee_el_trigger():
    """Criterio 4 (ASVS 2.3.4): el trigger lee CierreDiario con HOLDLOCK dentro de la
    transacción de la operación, así que el INSERT del cierre espera a que la
    operación confirme; una operación que confirma después ve la fila CERRADO y
    recibe 56110 (DIA_CERRADO)."""
    trigger = (
        _BACKEND
        / "migrations/cooperativa/202611302100_contabilidad_cierre_diario.up.sql"
    ).read_text(encoding="utf-8")
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.first.return_value = {
        "fecha_cierre": datetime(2026, 12, 2)
    }

    repo.insertar_cierre(
        conn,
        {
            "id": 330,
            "actor": 1,
            "numero_asientos": 0,
            "total_debitos": 0,
            "total_creditos": 0,
        },
    )
    sql = str(conn.execute.call_args.args[0])

    assert "JOIN Contabilidad.CierreDiario AS c WITH (HOLDLOCK)" in trigger
    assert "c.Estado = ''CERRADO''" in trigger
    assert "INSERT INTO Contabilidad.CierreDiario" in sql
    assert "'CERRADO'" in sql and "EN_CIERRE" not in sql


# ---------------------------------------------------------------------------
# SQL del repositorio
# ---------------------------------------------------------------------------


def _sql(llamada, escalar: int | None = 0):
    conn = MagicMock()
    conn.execute.return_value.scalar.return_value = escalar
    conn.execute.return_value.mappings.return_value.first.return_value = None
    resultado = llamada(conn)
    return (
        resultado,
        str(conn.execute.call_args.args[0]),
        conn.execute.call_args.args[1],
    )


def test_sql_transacciones_sin_asiento_usa_la_vista_si_existe():
    resultado, sql, params = _sql(lambda c: repo.transacciones_sin_asiento(c, 330), 2)

    assert resultado == 2
    assert "OBJECT_ID(N'Contabilidad.vw_TransaccionesSinAsiento', N'V') IS NULL" in sql
    assert "WHERE IdFechaContable = :id" in sql
    assert params == {"id": 330}


def test_sql_sin_vista_devuelve_no_disponible():
    resultado, _, _ = _sql(lambda c: repo.transacciones_sin_asiento(c, 330), None)

    assert resultado is None


def test_sql_jornadas_abiertas_por_dia_de_apertura():
    _, sql, params = _sql(lambda c: repo.jornadas_abiertas(c, date(2026, 11, 30)))

    assert "OBJECT_ID(N'Caja.JornadasCaja', N'U') IS NULL" in sql
    assert "Contabilidad.fn_IdFechaContable(j.FechaHoraApertura)" in sql
    assert "j.Estado = 'ABIERTA'" in sql
    assert "f.Fecha <= :fecha" in sql
    assert params == {"fecha": date(2026, 11, 30)}


def test_sql_asientos_en_borrador_o_pendientes_del_dia():
    _, sql, params = _sql(lambda c: repo.asientos_sin_contabilizar(c, 330))

    assert "Estado IN ('BORRADOR', 'PENDIENTE_APROBACION')" in sql
    assert "IdFechaContable = :id" in sql
    assert params == {"id": 330}


def test_sql_retenidos_usa_la_vista_de_e605():
    _, sql, _ = _sql(repo.retenidos_descuadrados)

    assert "OBJECT_ID(N'Cuentas.vw_RetenidoDescuadrado', N'V') IS NULL" in sql
    assert "SELECT COUNT(*) FROM Cuentas.vw_RetenidoDescuadrado" in sql
    assert "usp_ValidarCierreDiario" not in sql


def test_sql_bloquea_el_dia_con_updlock_holdlock():
    resultado, sql, params = _sql(lambda c: repo.bloquear_dia(c, 330))

    assert resultado is None
    assert "Contabilidad.CierreDiario WITH (UPDLOCK, HOLDLOCK)" in sql
    assert params == {"id": 330}


def test_sql_totales_cuentan_los_asientos_contabilizados():
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.first.return_value = {
        "numero_asientos": 2,
        "total_debitos": Decimal(5),
        "total_creditos": Decimal(5),
    }

    totales = repo.totales_del_dia(conn, 330)
    sql = str(conn.execute.call_args.args[0])

    assert totales["numero_asientos"] == 2
    assert "Estado IN ('CONTABILIZADO', 'REVERSADO')" in sql


def test_sql_orden_ignora_los_dias_no_contables():
    _, sql, params = _sql(
        lambda c: repo.hay_dia_abierto_entre(c, date(2026, 11, 27), date(2026, 11, 30))
    )

    assert "f.EsDiaContable = 1" in sql
    assert "f.Fecha > :desde AND f.Fecha < :hasta" in sql
    assert "c.Estado = 'CERRADO'" in sql
    assert params == {"desde": date(2026, 11, 27), "hasta": date(2026, 11, 30)}
