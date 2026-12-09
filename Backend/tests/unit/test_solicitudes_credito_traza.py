from unittest.mock import MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.api.middleware import TraceIdMiddleware
from app.core.config.logs import trace_id_actual
from app.core.database.db import cooperativa
from app.modules.creditos import solicitudes_api
from app.modules.creditos.solicitudes_api import router
from tests.sesion import simular_sesion, usuario_con_roles


def test_consulta_de_solicitudes_correlaciona_respuesta_y_log(monkeypatch):
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.add_middleware(TraceIdMiddleware)
    simular_sesion(app, usuario_con_roles("ASESOR"))
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value = []
    app.dependency_overrides[cooperativa] = lambda: conn
    trazas = []
    monkeypatch.setattr(
        "app.core.api.middleware.logger.info",
        lambda *args: trazas.append(trace_id_actual.get()),
    )

    with TestClient(app) as api:
        listado = api.get("/api/v1/creditos/solicitudes")
        historial = api.get("/api/v1/creditos/solicitudes/7/historial")

    assert listado.status_code == 200
    assert listado.headers["Cache-Control"] == "no-store"
    assert historial.status_code == 404
    assert historial.json()["traceId"] == historial.headers["X-Request-Id"]
    assert trazas == [
        listado.headers["X-Request-Id"],
        historial.headers["X-Request-Id"],
    ]
    assert trazas[0] != trazas[1]
    assert conn.execute.call_count == 2
    assert conn.execute.call_args.args[1]["agencia"] == "001"
    assert conn.execute.call_args.args[1]["actor"] == 1


def test_registro_incluye_la_traza_en_la_auditoria(monkeypatch):
    from datetime import date
    from decimal import Decimal

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.add_middleware(TraceIdMiddleware)
    simular_sesion(app, usuario_con_roles("ASESOR"))
    conn = MagicMock()
    conn.execution_options.return_value = conn
    conn.execute.return_value.mappings.return_value = [
        {
            "id_solicitud": 7,
            "numero_solicitud": "2026-0000001",
            "id_cliente": 2,
            "id_sub_producto": 3,
            "monto": Decimal(1000),
            "plazo_meses": 12,
            "cuota_referencial": Decimal(100),
            "estado": "APROBADA",
            "fecha_solicitud": date(2026, 11, 30),
        }
    ]
    app.dependency_overrides[cooperativa] = lambda: conn
    monkeypatch.setattr(solicitudes_api.registro, "registrar", lambda *_: 7)
    conn.execute.return_value.scalar_one.return_value = 17
    trazas = []

    def evento(*args, **kwargs):
        trazas.append((kwargs["codigo"], trace_id_actual.get()))
        if kwargs["codigo"] == "CRE_SOLICITUD_EVALUADA":
            assert kwargs["cambios"]["idHistorial"] == "17"

    monkeypatch.setattr("app.core.security.operador.encolar_evento", evento)
    monkeypatch.setattr(solicitudes_api, "encolar_evento", evento)
    with TestClient(app) as api:
        respuesta = api.post(
            "/api/v1/creditos/solicitudes",
            json={
                "idCliente": 2,
                "idSubProducto": 3,
                "idCuentaDestino": 4,
                "monto": "1000",
                "plazoMeses": 12,
                "sistemaAmortizacion": "FRANCES",
                "proposito": "Estudios",
                "consienteConsultaBuro": True,
                "declaraLicitudFondos": True,
            },
        )

    assert respuesta.status_code == 201, respuesta.text
    assert respuesta.json()["estado"] == "APROBADA"
    assert trazas == [
        ("CRE_SOLICITUD_REGISTRADA", respuesta.headers["X-Request-Id"]),
        ("CRE_SOLICITUD_EVALUADA", respuesta.headers["X-Request-Id"]),
        ("CRE_PLAN_GUARDADO", respuesta.headers["X-Request-Id"]),
    ]


def test_expediente_requiere_rol_y_enlaza_auditoria_con_traza(monkeypatch):
    from decimal import Decimal
    from types import SimpleNamespace

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.add_middleware(TraceIdMiddleware)
    conn = MagicMock()
    app.dependency_overrides[cooperativa] = lambda: conn
    monkeypatch.setattr(
        solicitudes_api.politica_roles,
        "vigente",
        lambda: SimpleNamespace(niveles={"APROBADOR_CREDITO": 4}),
    )
    eventos = []
    monkeypatch.setattr(
        "app.core.security.operador.encolar_evento",
        lambda _, **evento: eventos.append((evento, trace_id_actual.get())),
    )
    consulta = MagicMock(
        return_value=solicitudes_api.expediente.Expediente(
            monto=Decimal(1000),
            plazo_meses=12,
            cuota_referencial=Decimal(90),
            capacidad_evaluada=Decimal(200),
            nivel_requerido=3,
            ingreso_mensual=None,
            gasto_mensual=None,
            cuota_deuda_externa=None,
            fecha_declaracion=None,
            score=None,
            dias_mora=None,
            deuda_sistema=None,
            fecha_reporte=None,
            garantes=[],
            historial=[],
        )
    )
    monkeypatch.setattr(solicitudes_api.expediente, "consultar", consulta)
    url = "/api/v1/creditos/solicitudes/7/expediente-aprobacion"
    simular_sesion(app, usuario_con_roles("ASESOR"))
    with TestClient(app) as api:
        assert api.get(url).status_code == 403
        consulta.assert_not_called()
        simular_sesion(app, usuario_con_roles("APROBADOR_CREDITO"))
        respuesta = api.get(url)
    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.headers["Cache-Control"] == "no-store"
    consulta.assert_called_once_with(conn, 7, "001", 1, 4, ver_financiero=False)
    ((evento, trace),) = eventos
    assert evento["codigo"] == "CRE_EXPEDIENTE_CONSULTADO"
    assert evento["id_objetivo"] == "7"
    assert trace == respuesta.headers["X-Request-Id"]


def test_expediente_ajeno_no_lee_datos_hijos(monkeypatch):
    import pytest
    from fastapi import HTTPException

    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = None
    servicio = solicitudes_api.expediente
    monkeypatch.setattr(servicio, "documento_operador", lambda _: "QA-1")
    with pytest.raises(HTTPException) as rechazado:
        servicio.consultar(conn, 9, "002", 3, 1, ver_financiero=False)
    assert rechazado.value.status_code == 404
    conn.execute.assert_called_once()
