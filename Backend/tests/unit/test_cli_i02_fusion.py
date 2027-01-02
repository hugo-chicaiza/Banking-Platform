"""CLI-I02.3 (#933): reglas y aprobación de la unión de dos fichas, sin base de datos.

Lo que mueve la unión se prueba en `tests/integration/test_cli_i02_fusion_sql.py`.
"""

import json
from datetime import date
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import Connection

from app.core.database.db import cooperativa
from app.main import app
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.registro import Objetivo
from app.modules.clientes import (
    aprobacion_fusion,
    correos,
    fusion,
    fusion_movimiento,
    repository,
    router,
)
from app.modules.clientes.aprobacion_fusion import (
    CODIGO_FUSION,
    MANEJADOR_FUSION,
    TIPO_OBJETIVO,
    objetivo,
)
from tests.sesion import simular_sesion, usuario_con_roles

HOY = date(2026, 12, 30)
CONN = cast(Connection, MagicMock())
SIN_PRODUCTOS: dict[str, list[int]] = {
    clase: [] for clase in fusion.CantidadesFicha.model_fields
}
RIESGO = {
    "nivel_riesgo_laft": "Bajo",
    "resultado_evaluacion": "Aprobado",
    "es_pep": False,
    "tiene_antecedentes": False,
    "antecedentes": [],
}


def _ficha(id_cliente: int, estado: str = "Activo", **cambios: Any) -> fusion.Ficha:
    productos = SIN_PRODUCTOS | cambios.pop("productos", {})
    return fusion.Ficha(
        {
            "id_cliente": id_cliente,
            "estado": estado,
            "tipo_cliente": "Natural",
            "identificacion": f"PRUEBA{id_cliente}",
            "tipo_documento": "P",
            "nombres": "PRUEBA",
            "apellidos": "FICHA",
            "razon_social": None,
            "creado_por": 100 + id_cliente,
            "agencia": "001",
            "fecha_registro": date(2026, 1, 2),
        }
        | cambios,
        productos,
    )


@pytest.fixture
def fichas(monkeypatch: pytest.MonkeyPatch) -> dict[int, fusion.Ficha]:
    """La 10 es la repetida y la 20, la principal; nada impide unirlas."""
    guardadas = {10: _ficha(10, productos={"cuentas": [7]}), 20: _ficha(20)}
    monkeypatch.setattr(fusion, "leer", lambda _c, id_cliente: guardadas[id_cliente])
    monkeypatch.setattr(repository, "bloquear_cliente", lambda *_: None)
    monkeypatch.setattr(fusion, "impedimentos", lambda *_a, **_k: [])
    monkeypatch.setattr(fusion, "_riesgo", lambda *_: None)
    return guardadas


def _error(exc: pytest.ExceptionInfo[HTTPException]) -> tuple[int, str]:
    return exc.value.status_code, cast(dict[str, Any], exc.value.detail)["code"]


@pytest.mark.parametrize(
    ("repetida", "principal", "esperado"),
    [
        (_ficha(1), _ficha(2), []),
        (_ficha(1, "Cerrado"), _ficha(2), []),
        (_ficha(1, tipo_cliente="Juridico"), _ficha(2), ["TIPOS_DISTINTOS"]),
        (_ficha(1, "Eliminado"), _ficha(2), ["REPETIDA_CERRADA"]),
        (_ficha(1), _ficha(2, "Eliminado"), ["PRINCIPAL_CERRADA"]),
        (_ficha(1), _ficha(2, "Cerrado"), ["PRINCIPAL_CERRADA"]),
        (_ficha(1), _ficha(2, "Pendiente"), ["PRINCIPAL_MENOS_ACTIVA"]),
        (_ficha(1), _ficha(2, "Inactivo"), ["PRINCIPAL_MENOS_ACTIVA"]),
        (_ficha(1, "Inactivo"), _ficha(2, "Inactivo"), []),
    ],
)
def test_el_estado_y_el_tipo_deciden_si_se_pueden_unir(repetida, principal, esperado):
    assert fusion._por_estado(repetida, principal) == esperado


def test_se_informan_todos_los_impedimentos_y_no_solo_el_primero(monkeypatch):
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.one.return_value = {
        "GARANTIA_ENTRE_FICHAS": 1,
        "CREDITO_EN_TRAMITE": 0,
        "MISMA_EMPRESA": 1,
    }
    monkeypatch.setattr(fusion, "_aprobaciones_en_curso", lambda *_: True)
    codigos = fusion.impedimentos(conn, _ficha(1, "Eliminado"), _ficha(2), HOY)
    assert codigos == [
        "REPETIDA_CERRADA",
        "GARANTIA_ENTRE_FICHAS",
        "MISMA_EMPRESA",
        "APROBACION_EN_CURSO",
    ]
    with pytest.raises(HTTPException) as exc:
        fusion.exigir(codigos)
    assert _error(exc) == (409, "FICHAS_NO_SE_PUEDEN_UNIR")
    assert cast(dict[str, Any], exc.value.detail)["bloqueos"] == [
        fusion._MENSAJES[codigo] for codigo in codigos
    ]
    fusion.exigir([])


def test_una_ficha_no_se_une_consigo_misma():
    with pytest.raises(HTTPException) as exc:
        fusion.leer_ambas(CONN, 5, 5)
    assert _error(exc) == (422, "MISMA_FICHA")


def test_las_fichas_se_bloquean_siempre_en_el_mismo_orden(monkeypatch):
    orden: list[int] = []
    monkeypatch.setattr(repository, "bloquear_cliente", lambda _c, i: orden.append(i))
    monkeypatch.setattr(fusion, "leer", lambda _c, i: _ficha(i))
    fusion.leer_ambas(CONN, 9, 4, bloquear=True)
    fusion.leer_ambas(CONN, 4, 9, bloquear=True)
    assert orden == [4, 9, 4, 9]


@pytest.mark.parametrize(
    ("repetida", "principal", "queda"),
    [
        ("Bloqueado", "Activo", "Bloqueado"),
        ("Suspendido", "Activo", "Suspendido"),
        ("Suspendido", "Bloqueado", "Bloqueado"),
        ("Activo", "Bloqueado", "Bloqueado"),
        ("Inactivo", "Activo", "Activo"),
    ],
)
def test_el_bloqueo_de_la_repetida_no_se_pierde(repetida, principal, queda):
    assert fusion.estado_resultante(_ficha(1, repetida), _ficha(2, principal)) == queda


@pytest.mark.parametrize(
    ("repetida", "principal", "reevaluar"),
    [
        (RIESGO, RIESGO, False),
        (None, RIESGO, False),
        (RIESGO | {"es_pep": True}, None, False),
        (RIESGO | {"nivel_riesgo_laft": "Alto"}, RIESGO, True),
        (RIESGO, RIESGO | {"nivel_riesgo_laft": "Alto"}, False),
        (RIESGO | {"resultado_evaluacion": "Observado"}, RIESGO, True),
        (RIESGO | {"es_pep": True}, RIESGO, True),
        (RIESGO | {"tiene_antecedentes": True}, RIESGO, True),
        (RIESGO | {"antecedentes": ["X"]}, RIESGO | {"antecedentes": ["Y"]}, True),
    ],
)
def test_un_riesgo_mayor_en_la_repetida_pide_evaluar_de_nuevo(
    monkeypatch, repetida, principal, reevaluar
):
    riesgos = {1: [repetida] if repetida else [], 2: [principal] if principal else []}
    monkeypatch.setattr(
        repository, "listar_evaluaciones_riesgo", lambda _c, i, **_k: riesgos[i]
    )
    assert fusion.exige_reevaluar(CONN, _ficha(1), _ficha(2)) is reevaluar


def test_la_operacion_esta_en_la_cola_y_solo_por_su_ruta():
    operacion = registro_inicial().obtener(CODIGO_FUSION, TIPO_OBJETIVO)
    assert operacion.permiso_aprobacion == "clientes:aprobar"
    assert operacion.roles_ejecucion == {"ADMIN", "ASESOR", "SUPERVISOR"}
    assert not operacion.solicitud_directa


def _contenido(**cambios: Any) -> dict[str, Any]:
    return {
        "idClientePrincipal": 20,
        "motivo": "PRUEBA de unión",
        "modificadoPor": 3,
        "direccionIp": "127.0.0.1",
    } | cambios


def test_el_plan_dice_que_queda_sin_datos_personales(fichas):
    fichas[10] = _ficha(10, "Bloqueado", productos={"cuentas": [7]})
    plan = MANEJADOR_FUSION.preparar(CONN, objetivo(10), _contenido(), HOY)
    assert plan.antes["productosRepetida"]["cuentas"] == 1
    assert plan.despues == {
        "idClienteRepetido": 10,
        "estadoRepetida": "Eliminado",
        "idClientePrincipal": 20,
        "estadoPrincipal": "Bloqueado",
        "reevaluarRiesgo": False,
        "motivo": "PRUEBA de unión",
    }
    assert plan.contenido["huellaPrincipal"] == fichas[20].huella()
    assert MANEJADOR_FUSION.version(CONN, objetivo(10)) == fichas[10].huella()
    assert "PRUEBA10" not in json.dumps([plan.contenido, plan.antes, plan.despues])


@pytest.mark.parametrize(
    ("destino", "contenido", "codigo"),
    [
        (objetivo(10), _contenido(motivo=" "), "CONTENIDO_INVALIDO"),
        (objetivo(10), _contenido(otro=1), "CONTENIDO_INVALIDO"),
        (Objetivo("ClienteFusion", "x", None), _contenido(), "OBJETIVO_INVALIDO"),
        (Objetivo("ClienteFusion", "10", "1"), _contenido(), "OBJETIVO_INVALIDO"),
    ],
)
def test_se_rechaza_un_pedido_mal_formado(fichas, destino, contenido, codigo):
    with pytest.raises(HTTPException) as exc:
        MANEJADOR_FUSION.preparar(CONN, destino, contenido, HOY)
    assert _error(exc) == (422, codigo)


@pytest.fixture
def aplicar(monkeypatch, fichas):
    """Aplica la unión pedida con las fichas como estaban; anota lo que se llamó."""
    contenido = MANEJADOR_FUSION.preparar(
        CONN, objetivo(10), _contenido(), HOY
    ).contenido
    pasos: list[Any] = []
    monkeypatch.setattr(aprobacion_fusion, "fecha_contable", lambda: HOY)
    monkeypatch.setattr(aprobacion_fusion, "_participantes", lambda *_: (3, 4))
    monkeypatch.setattr(fusion, "cerrar_repetida", lambda *_: pasos.append("cerrar"))
    monkeypatch.setattr(fusion, "unir", lambda *_a, **k: pasos.append(k))

    def _aplicar() -> list[Any]:
        MANEJADOR_FUSION.aplicar(CONN, objetivo(10), contenido, "PRUEBA", 55)
        return pasos

    return _aplicar


def test_al_aprobar_se_cierra_la_repetida_y_luego_se_une(aplicar):
    cerrar, union = aplicar()
    assert cerrar == "cerrar"
    assert (union["solicitado_por"], union["aprobado_por"]) == (3, 4)
    assert (union["id_solicitud"], union["hoy"]) == (55, HOY)


@pytest.mark.parametrize("cambiada", [10, 20])
def test_si_una_ficha_cambio_hay_que_volver_a_pedirla(fichas, aplicar, cambiada):
    fichas[cambiada] = _ficha(cambiada, productos={"cuentas": [7, 8]})
    with pytest.raises(HTTPException) as exc:
        aplicar()
    assert _error(exc) == (409, "SOLICITUD_DESACTUALIZADA")


@pytest.mark.parametrize("aprobador", [110, 120])
def test_quien_registro_una_ficha_no_aprueba_su_union(monkeypatch, aplicar, aprobador):
    monkeypatch.setattr(aprobacion_fusion, "_participantes", lambda *_: (3, aprobador))
    with pytest.raises(HTTPException) as exc:
        aplicar()
    assert _error(exc) == (403, "APROBADOR_INCOMPATIBLE")


def test_un_impedimento_nuevo_detiene_la_union_aprobada(monkeypatch, aplicar):
    excluidas: list[Any] = []

    def _impedimentos(*_a: Any, excluir: int | None = None) -> list[str]:
        excluidas.append(excluir)
        return ["CREDITO_EN_TRAMITE"]

    monkeypatch.setattr(fusion, "impedimentos", _impedimentos)
    with pytest.raises(HTTPException) as exc:
        aplicar()
    assert _error(exc) == (409, "FICHAS_NO_SE_PUEDEN_UNIR")
    assert excluidas == [55]  # la propia solicitud no se cuenta como otra en curso


def _motor(monkeypatch: pytest.MonkeyPatch, fila: tuple[int, int] | None) -> None:
    motor = MagicMock()
    conn = motor.connect.return_value.__enter__.return_value
    conn.execute.return_value.first.return_value = fila
    monkeypatch.setattr(aprobacion_fusion, "get_engine", lambda _base: motor)


def test_quien_pidio_y_quien_aprobo_salen_de_la_solicitud(monkeypatch):
    _motor(monkeypatch, (3, 4))
    assert aprobacion_fusion._participantes(55, objetivo(10)) == (3, 4)
    _motor(monkeypatch, None)
    with pytest.raises(HTTPException) as exc:
        aprobacion_fusion._participantes(55, objetivo(10))
    assert _error(exc) == (409, "APROBACION_NO_VALIDA")


def test_la_cola_no_ofrece_aprobar_a_quien_registro_la_ficha(monkeypatch, fichas):
    _motor(monkeypatch, None)
    aprobacion_fusion.validar_aprobador_fusion(objetivo(10), 4)
    with pytest.raises(HTTPException) as exc:
        aprobacion_fusion.validar_aprobador_fusion(objetivo(10), 110)
    assert _error(exc) == (403, "APROBADOR_INCOMPATIBLE")


@pytest.mark.parametrize("abierta", [None, 8])
def test_unir_deja_rastro_en_las_dos_fichas(monkeypatch, abierta):
    historial: list[tuple[int, str, str]] = []
    turnos: list[int] = []
    monkeypatch.setattr(fusion, "exige_reevaluar", lambda *_: True)
    monkeypatch.setattr(correos, "maximo_secundarios", lambda _c: 3)
    monkeypatch.setattr(
        fusion_movimiento, "mover", lambda *_a, **_k: {"T": {"movido": ["1"]}}
    )
    monkeypatch.setattr(repository, "actualizar_estado_cliente", MagicMock())
    monkeypatch.setattr(repository, "invalidar_riesgos_cliente", MagicMock())
    monkeypatch.setattr(
        repository,
        "estado_evaluacion_riesgo",
        lambda *_: {"evaluado": True, "id_apertura": abierta},
    )
    monkeypatch.setattr(
        repository,
        "registrar_reevaluacion_riesgo",
        lambda _c, id_cliente, **_k: turnos.append(id_cliente),
    )
    monkeypatch.setattr(
        repository,
        "insertar_historial_cliente",
        lambda _c, **k: historial.append(
            (k["id_cliente"], k["campo"], k["valor_nuevo"])
        ),
    )
    conn = MagicMock()
    fusion.unir(
        conn,
        _ficha(10, "Bloqueado"),
        _ficha(20),
        motivo="PRUEBA",
        solicitado_por=3,
        aprobado_por=4,
        direccion_ip="127.0.0.1",
        id_solicitud=55,
        hoy=HOY,
    )
    assert historial == [
        (10, "Estado", "Eliminado"),
        (10, "FichaUnida", "20"),
        (20, "FichaUnida", "10"),
        (20, "Estado", "Bloqueado"),
    ]
    vinculo = conn.execute.call_args.args[1]
    assert (vinculo["solicitado_por"], vinculo["aprobado_por"]) == (3, 4)
    assert json.loads(vinculo["resumen"])["tablas"] == {"T": {"movido": ["1"]}}
    assert turnos == ([] if abierta else [20])  # no abre un turno si ya hay uno


def test_el_resumen_agrupa_por_tabla_y_accion():
    conn = MagicMock()
    conn.execute.return_value.all.return_value = [
        ("Cuentas.Cuenta", "7", "movido"),
        ("Cuentas.Cuenta", "8", "movido"),
        ("Cuentas.CuentaAutorizado", "1", "finalizado"),
    ]
    assert fusion_movimiento.mover(
        conn,
        principal=20,
        repetida=10,
        fecha=HOY,
        actor=3,
        id_solicitud=55,
        maximo_correos=3,
    ) == {
        "Cuentas.Cuenta": {"movido": ["7", "8"]},
        "Cuentas.CuentaAutorizado": {"finalizado": ["1"]},
    }


@pytest.fixture
def cliente(monkeypatch):
    monkeypatch.setattr(router, "hoy", lambda: HOY)
    app.dependency_overrides[cooperativa] = lambda: CONN
    simular_sesion(app, usuario_con_roles("ASESOR"))
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_comparar_muestra_impedimentos_y_enmascara_el_documento(
    monkeypatch, fichas, cliente
):
    monkeypatch.setattr(
        fusion, "impedimentos", lambda *_a, **_k: ["CREDITO_EN_TRAMITE"]
    )
    respuesta = cliente.get("/api/v1/clientes/10/fusion/20")
    assert respuesta.status_code == 200, respuesta.text
    cuerpo = respuesta.json()
    assert (cuerpo["repetida"]["idCliente"], cuerpo["principal"]["idCliente"]) == (
        10,
        20,
    )
    assert cuerpo["repetida"]["cantidades"]["cuentas"] == 1
    assert cuerpo["impedimentos"][0]["codigo"] == "CREDITO_EN_TRAMITE"
    assert "PRUEBA10" not in respuesta.text


def test_pedir_la_union_la_deja_en_la_cola(monkeypatch, cliente):
    servicio = MagicMock()
    servicio.solicitar.return_value = 55
    monkeypatch.setattr(router.aprobaciones, "servicio", lambda: servicio)
    monkeypatch.setattr(router.aprobaciones, "actual", lambda _u: "actor")
    monkeypatch.setattr(router.aprobaciones, "contexto", lambda *_: "contexto")
    respuesta = cliente.post(
        "/api/v1/clientes/10/fusion",
        json={"idClientePrincipal": 20, "motivo": "PRUEBA de unión"},
    )
    assert respuesta.status_code == 202, respuesta.text
    assert respuesta.json()["idSolicitud"] == 55
    _, codigo, destino, contenido, *_ = servicio.solicitar.call_args.args
    assert (codigo, destino) == (CODIGO_FUSION, objetivo(10))
    assert (contenido["idClientePrincipal"], contenido["motivo"]) == (
        20,
        "PRUEBA de unión",
    )
