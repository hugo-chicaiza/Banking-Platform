"""Planificador unico: cadencias, estado A/I, ultima ejecucion y aislamiento de errores."""

import asyncio
from datetime import datetime
from unittest.mock import Mock

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import entidad as entidad_actual
from app.core.database.entidad import Entidad
from app.core.security import modulos
from app.core.tareas import __main__ as comando
from app.core.tareas import catalogo, planificador, registro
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

    def falso(codigo, _entidad):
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
    planificador.ejecutar_codigo(codigo, Entidad(1))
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


DOS = [Entidad(1, "org_uno"), Entidad(2, "org_dos")]


def test_cada_entidad_corre_aparte_y_el_fallo_de_una_no_detiene_a_otra(monkeypatch):
    monkeypatch.setattr(planificador, "entidades_activas", lambda: DOS)
    vistas = []

    def activas():
        actual = entidad_actual._id_para_conexion()
        vistas.append(actual)
        if actual == 1:
            raise RuntimeError("sin lectura")
        return {"SIS_VIGILANTE": None}

    corridas = []
    monkeypatch.setattr(planificador, "activas", activas)
    monkeypatch.setattr(planificador, "horarios", dict)
    monkeypatch.setattr(
        "app.core.tareas.ejecutor.ejecutar",
        lambda t: corridas.append((t.codigo, entidad_actual._id_para_conexion())),
    )
    intentos = {}
    asyncio.run(planificador.ciclo_unico(intentos))
    assert vistas == [1, 2]
    assert corridas == [("SIS_VIGILANTE", 2)]
    assert list(intentos) == [2]


def test_las_globales_corren_solo_en_la_principal(monkeypatch):
    monkeypatch.setattr(catalogo, "entidades_activas", lambda: DOS[::-1])
    assert [e.id for e in catalogo.entidades_de("SIS_VIGILANTE")] == [1, 2]
    for codigo in catalogo.GLOBALES:
        assert codigo in registro.TAREAS
        assert [e.id for e in catalogo.entidades_de(codigo)] == [1]


def test_organizacion_de_cada_entidad(monkeypatch):
    monkeypatch.setattr(
        "app.integrations.workos_client.get_organizacion_id", lambda: "org_config"
    )
    assert catalogo.organizacion_de(DOS[1]) == "org_dos"
    assert catalogo.organizacion_de(Entidad(1)) == "org_config"
    with pytest.raises(LookupError):
        catalogo.organizacion_de(Entidad(2))


def test_cada_tarea_tiene_modulo_o_es_base():
    for codigo in registro.CADENCIAS:
        modulo = catalogo.modulo_de(codigo)
        if modulo is None:
            assert codigo in catalogo.GLOBALES or codigo[:4] in (
                "APR_",
                "AUD_",
                "NOT_",
                "ORG_",
                "SEG_",
                "SES_",
                "SIS_",
            )
        else:
            assert not modulos.POR_CODIGO[modulo].base


def test_cada_entidad_omite_las_tareas_de_modulos_no_contratados(monkeypatch):
    monkeypatch.setattr(planificador, "entidades_activas", lambda: DOS)
    monkeypatch.setattr(modulos, "_leer", lambda i: {"cuentas"} if i == 2 else set())
    en_bd = dict.fromkeys(["SIS_VIGILANTE", "CTA_INACTIVIDAD", "SES_CIERRE_VENCIDAS"])
    monkeypatch.setattr(planificador, "activas", lambda: en_bd)
    monkeypatch.setattr(planificador, "horarios", dict)
    corridas = []
    monkeypatch.setattr(
        planificador, "ejecutar_codigo", lambda c, e: corridas.append((e.id, c))
    )
    asyncio.run(planificador.ciclo_unico({}))
    assert sorted(c for c in corridas if c[1] == "CTA_INACTIVIDAD") == [
        (2, "CTA_INACTIVIDAD")
    ]
    assert {(1, "SIS_VIGILANTE"), (1, "SES_CIERRE_VENCIDAS")} <= set(corridas)


def test_sin_leer_los_modulos_las_base_siguen(monkeypatch):
    def caido(_id):
        raise SQLAlchemyError

    monkeypatch.setattr(modulos, "_leer", caido)
    monkeypatch.setattr(
        planificador,
        "activas",
        lambda: {"SIS_VIGILANTE": None, "CTA_INACTIVIDAD": None},
    )
    monkeypatch.setattr(planificador, "horarios", dict)
    corridas = []
    monkeypatch.setattr(
        planificador, "ejecutar_codigo", lambda c, _e: corridas.append(c)
    )
    asyncio.run(planificador.ciclo_unico({}))
    assert corridas == ["SIS_VIGILANTE"]


def test_el_comando_omite_la_tarea_de_un_modulo_no_contratado(monkeypatch, capsys):
    monkeypatch.setattr(modulos, "_leer", lambda _id: set())
    ejecutar = Mock()
    monkeypatch.setattr("app.core.tareas.ejecutor.ejecutar", ejecutar)
    assert comando.main(["ejecutar", "CTA_INACTIVIDAD"]) == 0
    assert '"OMITIDA"' in capsys.readouterr().out
    ejecutar.assert_not_called()
