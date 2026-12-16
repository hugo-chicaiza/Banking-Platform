"""Planificador unico: cadencias, estado A/I, ultima ejecucion y aislamiento de errores."""

import asyncio
from datetime import datetime
from unittest.mock import Mock

from app.core.tareas import planificador, registro
from app.core.tareas.cadencia import anual, cada, diaria, vencida
from app.modules.aprobaciones import tareas as apr

# 2026-12-15 12:00 en Ecuador (UTC-5) = 17:00 UTC
AHORA = datetime(2026, 12, 15, 17, 0)


def test_cada_tarea_del_registro_tiene_cadencia():
    esperadas = set(registro.TAREAS) | set(apr.CODIGOS) | {"APR_AUD_RELEVO"}
    assert set(registro.CADENCIAS) == esperadas
    assert set(registro.CONDICIONES) <= esperadas


def test_intervalo():
    assert vencida(cada(60), AHORA, None)
    assert vencida(cada(60), AHORA, datetime(2026, 12, 15, 16, 59))
    assert not vencida(cada(60), AHORA, datetime(2026, 12, 15, 16, 59, 30))
    assert not vencida(cada(900), AHORA, datetime(2026, 12, 15, 16, 50))


def test_diaria_hora_ecuador_una_vez_por_ventana():
    d = diaria("05:10")  # 10:10 UTC hoy
    assert vencida(d, AHORA, datetime(2026, 12, 14, 10, 10))
    assert not vencida(d, AHORA, datetime(2026, 12, 15, 10, 11))
    antes = datetime(2026, 12, 15, 10, 9)  # 05:09 en Ecuador: aun no toca
    assert not vencida(d, antes, datetime(2026, 12, 14, 10, 10))
    assert not vencida(diaria("13:00"), AHORA, datetime(2026, 12, 14, 18, 0))


def test_anual():
    a = anual(1, 1, "02:00")  # 07:00 UTC
    assert not vencida(a, AHORA, datetime(2026, 1, 1, 7, 1))
    assert vencida(a, AHORA, datetime(2025, 12, 1))
    assert not vencida(a, datetime(2026, 6, 1), datetime(2026, 1, 1, 7, 1))


def test_inactiva_no_corre_y_vencida_si():
    en_bd = {"SIS_VIGILANTE": None, "CTA_INACTIVIDAD": None}
    assert planificador.pendientes(en_bd, {}, AHORA) == [
        "CTA_INACTIVIDAD",
        "SIS_VIGILANTE",
    ]
    assert "TAR_VENCER" not in planificador.pendientes(en_bd, {}, AHORA)


def test_reinicio_usa_la_ultima_ejecucion_y_no_duplica():
    en_bd = {c: AHORA for c in registro.CADENCIAS}
    assert planificador.pendientes(en_bd, {}, AHORA) == []
    intentos = {"SIS_VIGILANTE": AHORA}
    en_bd = {"SIS_VIGILANTE": datetime(2026, 12, 15, 16, 0)}
    assert planificador.pendientes(en_bd, intentos, AHORA) == []


def test_atm06_apagada_no_se_planifica(monkeypatch):
    estado = {"on": False}
    monkeypatch.setitem(
        registro.CONDICIONES, "ATM06_RECUPERACION", lambda: estado["on"]
    )
    en_bd = {"ATM06_RECUPERACION": None}
    assert planificador.pendientes(en_bd, {}, AHORA) == []
    estado["on"] = True
    assert planificador.pendientes(en_bd, {}, AHORA) == ["ATM06_RECUPERACION"]


def test_ciclo_corre_vencidas_una_vez_y_un_error_no_lo_tumba(monkeypatch, caplog):
    monkeypatch.setattr(
        planificador, "activas", lambda: {"SIS_VIGILANTE": None, "CRE_MORA": None}
    )
    monkeypatch.setattr(planificador, "horarios", dict)
    monkeypatch.setattr(planificador, "ahora_utc", lambda: AHORA)
    llamadas = []

    def falso(codigo):
        llamadas.append(codigo)
        if codigo == "CRE_MORA":
            raise RuntimeError("secreto-sql")

    monkeypatch.setattr(planificador, "ejecutar_codigo", falso)
    intentos = {}
    asyncio.run(planificador.ciclo_unico(intentos))
    asyncio.run(planificador.ciclo_unico(intentos))  # misma ventana: no repite
    assert sorted(llamadas) == ["CRE_MORA", "SIS_VIGILANTE"]
    assert "secreto-sql" not in caplog.text and "RuntimeError" in caplog.text


def test_lectura_de_estado_fallida_no_tumba_el_ciclo(monkeypatch):
    def cae():
        raise RuntimeError("bd caida")

    monkeypatch.setattr(planificador, "activas", cae)
    ejecutar = Mock()
    monkeypatch.setattr(planificador, "ejecutar_codigo", ejecutar)
    asyncio.run(planificador.ciclo_unico({}))
    ejecutar.assert_not_called()


def test_aprobaciones_usa_su_ejecutor(monkeypatch):
    codigo = "APR_RECUPERACION"
    llamada = Mock()
    monkeypatch.setattr(apr, "ejecutar", llamada)
    monkeypatch.setattr("app.modules.aprobaciones.router.servicio", lambda: "cola")
    monkeypatch.setattr(
        "app.integrations.workos_client.get_organizacion_id", lambda: "org"
    )
    planificador.ejecutar_codigo(codigo)
    llamada.assert_called_once_with("cola", "org", codigo)


def test_horario_editado_sustituye_al_del_codigo():
    ayer = datetime(2026, 12, 14, 23, 0)
    # TAR_VENCER es diaria 00:10; con 23:50 editada hoy a las 12:00 aun no toca
    en_bd = {"TAR_VENCER": datetime(2026, 12, 15, 5, 11)}
    assert planificador.pendientes(en_bd, {}, AHORA) == []
    antes = {"TAR_VENCER": ayer}
    assert planificador.pendientes(antes, {}, AHORA) == ["TAR_VENCER"]
    assert (
        planificador.pendientes(antes, {}, AHORA, {"TAR_VENCER": ("23:50", None)}) == []
    )
    # intervalo editado: SIS_VIGILANTE (300 s) pasa a 1 hora
    reciente = {"SIS_VIGILANTE": datetime(2026, 12, 15, 16, 30)}
    assert planificador.pendientes(reciente, {}, AHORA) == ["SIS_VIGILANTE"]
    assert (
        planificador.pendientes(reciente, {}, AHORA, {"SIS_VIGILANTE": (None, 3600)})
        == []
    )
    # un valor invalido o de otro tipo se ignora (queda el del codigo)
    assert planificador.pendientes(
        reciente, {}, AHORA, {"SIS_VIGILANTE": ("99:99", 10)}
    ) == ["SIS_VIGILANTE"]
