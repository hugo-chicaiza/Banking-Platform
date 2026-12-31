from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.api.middleware import TraceIdMiddleware
from app.core.config.logs import trace_id_actual
from app.core.database.db import cooperativa
from app.modules.creditos import solicitudes_api
from app.modules.creditos.solicitudes_api import router
from tests.niveles_credito import fijar
from tests.sesion import simular_sesion, usuario_con_roles


@pytest.mark.parametrize(
    ("estado", "almacenado", "omitir_mongo", "tiene_plan", "modo", "status"),
    [
        ("APROBADA", False, True, True, "GENERADO", 200),
        ("APROBADA", False, False, True, "GENERADO", 200),
        ("APROBADA", True, True, True, "GENERADO", 200),
        ("APROBADA", True, True, False, "NO_DISPONIBLE", 503),
        ("APROBADA", True, False, False, "ARCHIVADO", 200),
        ("REVISION_MANUAL", False, True, True, "NO_DISPONIBLE", 503),
        (None, False, True, True, None, 404),
    ],
)
def test_descarga_version_aprobada_sin_mongo(
    monkeypatch, estado, almacenado, omitir_mongo, tiene_plan, modo, status
):
    from datetime import date
    from decimal import Decimal
    from types import SimpleNamespace

    from app.core.documentos import ServicioDocumentos
    from app.core.documentos.almacen import AlmacenMemoria
    from app.core.pdf import Institucion
    from app.modules.creditos import plan_versionado
    from app.modules.creditos.amortizacion import calcular_plan
    from app.modules.creditos.schemas import Simulacion, SistemaAmortizacion

    fecha = date(2026, 12, 16)
    cuotas = calcular_plan(
        monto=Decimal(100),
        plazo_meses=1,
        tasa_nominal_anual=Decimal(0),
        sistema=SistemaAmortizacion.FRANCES,
        primer_vencimiento=fecha,
        seguros=[],
        impuestos=[],
    )
    plan = Simulacion(
        tasa_nominal_anual=Decimal(0),
        cuota_referencial=Decimal(100),
        total_intereses=Decimal(0),
        total_seguros=Decimal(0),
        total_impuestos=Decimal(0),
        costo_total=Decimal(100),
        plan=cuotas,
    )
    pdf_archivado = b"%PDF-1.4\n%%EOF"
    almacen = AlmacenMemoria()
    servicio = ServicioDocumentos(almacen, bytes(32), 1024, id_entidad=1)
    referencia = servicio.guardar(
        pdf_archivado, origen="creditos", generado_por_sistema=True
    )
    mongo = MagicMock(return_value=servicio)
    generar = MagicMock(wraps=plan_versionado.generar_pdf)
    settings = SimpleNamespace(creditos_omitir_mongo_plan_pdf=omitir_mongo)
    monkeypatch.setattr(plan_versionado, "get_settings", lambda: settings)
    monkeypatch.setattr(solicitudes_api, "get_settings", lambda: settings)
    monkeypatch.setattr(plan_versionado, "obtener_servicio", mongo)
    monkeypatch.setattr(plan_versionado, "generar_pdf", generar)
    monkeypatch.setattr(
        plan_versionado,
        "institucion_actual",
        lambda _: Institucion(nombre="Cooperativa QA"),
    )
    auditar = MagicMock()
    monkeypatch.setattr("app.core.security.operador.encolar_evento", auditar)

    app = FastAPI()
    app.include_router(router)
    simular_sesion(app, usuario_con_roles("ASESOR"))
    conn = MagicMock()
    app.dependency_overrides[cooperativa] = lambda: conn
    resultado = conn.execute.return_value
    resultado.scalar.return_value = estado
    resultado.mappings.return_value.__iter__.return_value = [
        {
            "version_plan": 1,
            "fecha_plan": fecha,
            "tamano": referencia.tamano,
            "almacenado": almacenado,
            "tiene_plan": tiene_plan,
        }
    ]
    resultado.mappings.return_value.one_or_none.return_value = {
        "ClaveDocumento": referencia.clave,
        "HashSha256": bytes.fromhex(referencia.sha256),
        "PdfAlmacenado": almacenado,
        "FechaPlan": fecha,
        "PlanEstructurado": plan.model_dump_json() if tiene_plan else None,
    }

    with TestClient(app) as api:
        listado = api.get("/creditos/solicitudes/7/planes")
        if estado is None:
            assert listado.status_code == 404
        else:
            assert listado.status_code == 200
            assert listado.json()[0]["modoDescarga"] == modo
        generar.assert_not_called()
        respuesta = api.get("/creditos/solicitudes/7/planes/1")

    assert respuesta.status_code == status, respuesta.text
    if status == 200:
        assert respuesta.content.startswith(b"%PDF-")
        assert (
            respuesta.headers["Content-Disposition"]
            == 'attachment; filename="plan-7-v1.pdf"'
        )
        assert respuesta.headers["Cache-Control"] == "no-store"
        assert auditar.call_args.kwargs["cambios"]["generadoAlDescargar"] == (
            modo == "GENERADO"
        )
    if modo == "GENERADO":
        generar.assert_called_once_with(conn, 7, 1, fecha, plan)
    else:
        generar.assert_not_called()
    if modo == "ARCHIVADO":
        mongo.assert_called_once_with()
        assert respuesta.content == pdf_archivado
    else:
        mongo.assert_not_called()
    assert list(almacen.documentos) == [referencia.clave]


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
    monkeypatch.setattr(solicitudes_api.politica_roles, "nivel_auditado", lambda _: 3)
    conn.execute.return_value.scalar_one.return_value = 17
    trazas = []

    def evento(*args, **kwargs):
        trazas.append((kwargs["codigo"], trace_id_actual.get()))
        if kwargs["codigo"] == "CRE_SOLICITUD_EVALUADA":
            assert kwargs["cambios"]["idHistorial"] == "17"
            assert kwargs["cambios"]["nivelJerarquia"] == 3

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
    fijar(monkeypatch)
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
