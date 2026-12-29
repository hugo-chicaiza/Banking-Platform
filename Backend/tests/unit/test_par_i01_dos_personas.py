"""PAR-I01: reasignación, tipo de oficina y matriz se aplican con una segunda persona."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.registro import Objetivo
from app.modules.organizacion import actividades, aprobacion, service, traspaso
from app.modules.organizacion.schemas import AgenciaEstadoUpdate, AgenciaUpdate

OFICINA = Objetivo("Agencia", "005", "005")
REASIGNAR = {
    "estado": "R",
    "idAgenciaDestino": "002",
    "motivo": "Cierre",
    "actor": 4,
}
FILA = {
    "TipoAgencia": "Ventanilla",
    "Estado": "A",
    "FechaCreacion": datetime(2020, 1, 1),
}


def _codigo(error: pytest.ExceptionInfo[HTTPException]) -> str:
    detalle: Any = error.value.detail
    return str(detalle["code"])


@pytest.fixture
def manejador(monkeypatch: pytest.MonkeyPatch) -> aprobacion.BajaAgencia:
    propio = aprobacion.BajaAgencia()
    monkeypatch.setattr(propio, "_leer", lambda *_: FILA)
    monkeypatch.setattr(propio, "version", lambda *_: "v1")
    monkeypatch.setattr(service, "validar_reasignacion", lambda *_: None)
    monkeypatch.setattr(service, "validar_cambio_tipo", lambda *_: None)
    monkeypatch.setattr(traspaso, "cuentas", lambda *_, **__: [{}, {}])
    monkeypatch.setattr(traspaso, "creditos", lambda *_, **__: [{}])
    monkeypatch.setattr(traspaso, "exigir_plantilla", lambda *_: None)
    monkeypatch.setattr(traspaso, "posicion", lambda *_: {})
    monkeypatch.setattr(
        traspaso,
        "diferencias",
        lambda *_: [{"codigo_cuenta": "2101", "importe": Decimal("10.00")}],
    )
    return propio


def test_reasignacion_congela_lo_aprobado_y_avisa_diferencias(
    manejador: aprobacion.BajaAgencia, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = manejador.preparar(MagicMock(), OFICINA, REASIGNAR, date(2026, 12, 28))
    assert (plan.contenido["totalCuentas"], plan.contenido["totalCreditos"]) == (2, 1)
    assert plan.antes["diferenciasSaldo"] == [
        {"codigoCuenta": "2101", "importe": "10.00"}
    ]
    ejecutar = MagicMock()
    monkeypatch.setattr(traspaso, "ejecutar", ejecutar)
    manejador.aplicar(MagicMock(), OFICINA, plan.contenido, "solicitante", 31)
    assert ejecutar.call_args.args[1:] == ("005", "002")
    assert ejecutar.call_args.kwargs == {"actor": 4, "id_solicitud": 31}

    ejecutar.reset_mock()
    monkeypatch.setattr(traspaso, "cuentas", lambda *_, **__: [{}, {}, {}])
    with pytest.raises(HTTPException) as error:
        manejador.aplicar(MagicMock(), OFICINA, plan.contenido, "solicitante", 31)
    assert _codigo(error) == "SOLICITUD_DESACTUALIZADA"
    ejecutar.assert_not_called()


def test_reasignacion_sin_nada_que_mover(
    manejador: aprobacion.BajaAgencia, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(traspaso, "cuentas", lambda *_, **__: [])
    monkeypatch.setattr(traspaso, "creditos", lambda *_, **__: [])
    with pytest.raises(HTTPException) as error:
        manejador.preparar(MagicMock(), OFICINA, REASIGNAR, date(2026, 12, 28))
    assert _codigo(error) == "NADA_QUE_REASIGNAR"


def test_cambio_de_tipo_se_aplica_al_aprobar(
    manejador: aprobacion.BajaAgencia, monkeypatch: pytest.MonkeyPatch
) -> None:
    contenido = {"estado": "T", "tipoAgencia": "Agencia", "motivo": "Crece"}
    monkeypatch.setattr(
        service,
        "a_respuesta",
        lambda _: MagicMock(model_dump=lambda **__: {"tipoAgencia": "Ventanilla"}),
    )
    plan = manejador.preparar(MagicMock(), OFICINA, contenido, date(2026, 12, 28))
    assert plan.despues == {"tipoAgencia": "Agencia"}
    actualizar = MagicMock()
    monkeypatch.setattr(aprobacion.repository, "actualizar_agencia", actualizar)
    manejador.aplicar(MagicMock(), OFICINA, plan.contenido, "solicitante", 1)
    assert actualizar.call_args.args[1:] == ("005", {"tipo_agencia": "Agencia"})


def test_matriz_se_valida_al_pedirla_y_solo_se_guarda_al_aprobar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(actividades, "listar", lambda *_: [])
    reemplazar = MagicMock()
    monkeypatch.setattr(actividades, "reemplazar", reemplazar)
    objetivo = Objetivo("MatrizOficina", "CNB", None)
    contenido = {
        "actividades": [{"codigoTransaccion": "Deposito", "permitida": True}],
        "motivo": "Alta",
        "actor": 4,
    }
    conn = MagicMock()
    matriz = aprobacion.MatrizActividades()
    plan = matriz.preparar(conn, objetivo, contenido, date(2026, 12, 28))
    conn.begin_nested.return_value.rollback.assert_called_once()
    matriz.aplicar(conn, objetivo, plan.contenido, "solicitante", 2)
    assert reemplazar.call_count == 2


def test_las_dos_operaciones_usan_el_codigo_ya_catalogado() -> None:
    registro = registro_inicial()
    for tipo in ("Agencia", "MatrizOficina"):
        operacion = registro.obtener("ORG-AGENCIA-EDITAR", tipo)
        assert operacion.permiso_aprobacion == "agencias:aprobar"
    baja = registro.obtener("ORG-AGENCIA-EDITAR", "Agencia")
    assert callable(baja.evento_ejecucion)
    assert baja.evento_ejecucion({"motivo": "Baja"}) == "ORG_AGENCIA_ESTADO"
    assert baja.evento_ejecucion({"estado": "R"}) == "ORG_AGENCIA_EDITADA"


def test_el_cierre_avisa_el_saldo_que_quedara_en_la_oficina(
    manejador: aprobacion.BajaAgencia, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Depósitos en otra oficina dejan saldo en cuentas de uso automático, que no
    admiten asiento manual: se avisa al aprobador, no se bloquea."""
    cierre = aprobacion.PropuestaCierreAgencia.model_construct(
        fecha_cierre=date(2026, 12, 28)
    )
    monkeypatch.setattr(manejador, "_cambio", lambda *_: (cierre, None, "C"))
    monkeypatch.setattr(
        service,
        "a_respuesta",
        lambda _: MagicMock(model_dump=lambda **__: {"estado": "A"}),
    )
    monkeypatch.setattr(cierre.__class__, "model_dump", lambda *_, **__: {})
    plan = manejador.preparar(MagicMock(), OFICINA, {}, date(2026, 12, 28))
    assert plan.antes["diferenciasSaldo"] == [
        {"codigoCuenta": "2101", "importe": "10.00"}
    ]


@pytest.mark.parametrize(
    ("aviso", "control", "aceptada"),
    [
        (None, False, False),
        ("2026-12-25", False, False),  # 4 días
        ("2026-12-30", False, False),  # futuro
        ("2026-12-24", False, True),  # 5 días
        (None, True, True),  # dispuesta o autorizada por el control
    ],
)
def test_suspension_exige_aviso_y_queda_registrado(
    manejador: aprobacion.BajaAgencia,
    monkeypatch: pytest.MonkeyPatch,
    aviso: str | None,
    control: bool,
    aceptada: bool,
) -> None:
    """COMF arts. 200 y 201: la suspensión pide la misma constancia que el cierre."""
    contenido = {
        "motivo": "Obras",
        "fechaAvisoCierre": aviso,
        "cierreDispuestoPorControl": control,
    }
    monkeypatch.setattr(service, "validar_desactivacion", lambda *_: None)
    monkeypatch.setattr(
        service,
        "a_respuesta",
        lambda _: MagicMock(model_dump=lambda **__: {"estado": "A"}),
    )
    if not aceptada:
        with pytest.raises(HTTPException) as error:
            manejador.preparar(MagicMock(), OFICINA, contenido, date(2026, 12, 29))
        assert _codigo(error) == "AVISO_SUSPENSION_REQUERIDO"
        return
    plan = manejador.preparar(MagicMock(), OFICINA, contenido, date(2026, 12, 29))
    monkeypatch.setattr(aprobacion.repository, "actualizar_estado", lambda *_: True)
    conn = MagicMock()
    manejador.aplicar(conn, OFICINA, plan.contenido, "solicitante", 1)
    valores = conn.execute.call_args.args[0].compile().params
    assert valores["FechaAvisoCierre"] == (date.fromisoformat(aviso) if aviso else None)
    assert valores["CierreDispuestoPorControl"] is control


@pytest.mark.parametrize("modelo", [AgenciaUpdate, AgenciaEstadoUpdate])
def test_el_aviso_solo_acompana_a_la_suspension(modelo: Any) -> None:
    aviso = {"fechaAvisoCierre": "2026-12-01", "motivo": "x"}
    assert modelo.model_validate({**aviso, "estado": "I"}).fecha_aviso_cierre
    with pytest.raises(ValidationError):
        modelo.model_validate({**aviso, "estado": "A"})
