from dataclasses import replace
from datetime import date
from unittest.mock import MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.modules.creditos import firmas
from tests.sesion import simular_sesion, usuario_con_roles


def test_pdf_exige_permiso_y_tipo_antes_de_registrar(monkeypatch):
    app = FastAPI()
    app.include_router(firmas.router)
    registrar = MagicMock()
    monkeypatch.setattr(firmas, "_registrar", registrar)
    asesor = usuario_con_roles("ASESOR")
    ruta = "/creditos/solicitudes/7/firmas/1/CONTRATO/pdf"
    simular_sesion(app, asesor)
    with TestClient(app) as cliente:
        assert cliente.post(ruta, content=b"x").status_code == 403
        simular_sesion(
            app, replace(asesor, permisos=(*asesor.permisos, "cre-documento"))
        )
        assert cliente.post(ruta, content=b"x").status_code == 415
        # The bound applies before the first document-store or SQL call.
        monkeypatch.setattr(firmas, "_MAXIMO", 16)
        assert (
            cliente.post(
                ruta, content=b"x" * 32, headers={"Content-Type": "application/pdf"}
            ).status_code
            == 413
        )
    registrar.assert_not_called()


def test_vigencia_considera_el_limite_inclusivo_y_rechaza_fechas_indeterminadas(
    monkeypatch,
):
    conn = MagicMock()
    cierre = date(2026, 12, 1)
    limite = date(2026, 11, 1)
    monkeypatch.setattr(firmas.vencimiento, "fecha_limite", lambda *_: limite)
    assert firmas._vigente(conn, limite, cierre)
    assert not firmas._vigente(conn, date(2026, 10, 31), cierre)
    assert not firmas._vigente(conn, None, cierre)
    assert not firmas._vigente(conn, date(2026, 12, 2), cierre)


def test_evidencia_exige_permiso_y_version_de_condiciones():
    app = FastAPI()
    app.include_router(firmas.router)
    asesor = usuario_con_roles("ASESOR")
    ruta = "/creditos/solicitudes/7/planes/1/evidencias-desembolso/"
    datos = {"referencia": "00000000-0000-0000-0000-000000000001"}
    with TestClient(app) as cliente:
        simular_sesion(app, asesor)
        assert cliente.post(ruta + "SEGURO_ACEPTADO", json=datos).status_code == 403
        simular_sesion(app, replace(asesor, permisos=("cre-documento",)))
        seguro = cliente.post(ruta + "SEGURO_ACEPTADO", json=datos)
        assert seguro.status_code == 422
        assert seguro.json()["code"] == "VERSION_CONDICIONES_INVALIDA"
        garantia = cliente.post(
            ruta + "GARANTIA_CONSTITUIDA", json={**datos, "versionCondiciones": 1}
        )
        assert garantia.status_code == 422
        assert garantia.json()["code"] == "VERSION_CONDICIONES_INVALIDA"


def test_requisito_distingue_evidencia_pendiente_de_faltante(monkeypatch):
    from app.core.database.db import cooperativa

    app = FastAPI()
    app.include_router(firmas.router)
    asesor = replace(
        usuario_con_roles("ASESOR"),
        id_agencia="002",
        id_interno=7,
        permisos=("cre-documento",),
    )
    simular_sesion(app, asesor)
    conn = MagicMock()
    consulta, soportes, evidencias = (MagicMock() for _ in range(3))
    conn.execute.side_effect = (consulta, soportes, evidencias)
    consulta.mappings.return_value.one_or_none.return_value = {
        "Estado": "APROBADA",
        "InicioVigencia": date(2026, 12, 1),
        "VersionPlan": 1,
        "CuentaActiva": True,
    }
    soportes.scalars.return_value = ["PAGARE", "CONTRATO"]
    evidencias.all.return_value = [("SEGURO_ACEPTADO", 0)]
    monkeypatch.setattr(
        firmas,
        "obtener_fecha_contable_actual",
        lambda _conn: {"fecha": date(2026, 12, 1)},
    )
    monkeypatch.setattr(firmas, "_vigente", lambda *_: True)
    app.dependency_overrides[cooperativa] = lambda: conn
    with TestClient(app) as cliente:
        respuesta = cliente.get("/creditos/solicitudes/7/requisitos-desembolso")
    assert respuesta.status_code == 200
    estados = {fila["codigo"]: fila["estado"] for fila in respuesta.json()}
    assert estados["GARANTIA_CONSTITUIDA"] == "FALTANTE"
    assert estados["SEGURO_ACEPTADO"] == "PENDIENTE_VALIDACION"
    assert estados["PLAN_VERSIONADO"] == "CUMPLIDO"


def test_firma_fisica_rechaza_aprobacion_caducada_antes_de_escribir(monkeypatch):
    from contextlib import nullcontext

    app = FastAPI()
    app.include_router(firmas.router)
    simular_sesion(
        app,
        replace(usuario_con_roles("ASESOR"), id_interno=7, permisos=("cre-documento",)),
    )
    conn = MagicMock()
    solicitud, version = MagicMock(), MagicMock()
    solicitud.mappings.return_value.one_or_none.return_value = {
        "Estado": "APROBADA",
        "InicioVigencia": date(2026, 10, 31),
    }
    version.scalar.return_value = 1
    conn.execute.side_effect = (solicitud, version)
    motor = MagicMock()
    motor.begin.return_value = nullcontext(conn)
    monkeypatch.setattr(firmas, "auditar", lambda *_: nullcontext())
    monkeypatch.setattr(firmas, "get_engine", lambda _: motor)
    monkeypatch.setattr(
        firmas,
        "obtener_fecha_contable_actual",
        lambda _conn: {"fecha": date(2026, 12, 1)},
    )
    monkeypatch.setattr(
        firmas.vencimiento, "fecha_limite", lambda *_: date(2026, 11, 1)
    )

    with TestClient(app) as cliente:
        respuesta = cliente.post(
            "/creditos/solicitudes/7/firmas/1/CONTRATO/archivo-fisico",
            json={"referencia": "00000000-0000-0000-0000-000000000001"},
        )

    assert respuesta.status_code == 409
    assert respuesta.json()["code"] == "PLAN_NO_VIGENTE"
    assert conn.execute.call_count == 2


def test_aprobacion_con_inicio_vigencia_igual_a_fecha_contable_es_vigente(
    monkeypatch,
):
    from app.core.database.db import cooperativa
    from app.modules.parametros import service as parametros_service

    app = FastAPI()
    app.include_router(firmas.router)
    asesor = replace(
        usuario_con_roles("ASESOR"),
        id_agencia="002",
        id_interno=7,
        permisos=("cre-documento",),
    )
    simular_sesion(app, asesor)
    conn = MagicMock()
    consulta, soportes, evidencias = (MagicMock() for _ in range(3))
    conn.execute.side_effect = (consulta, soportes, evidencias)
    fecha_calendario = date(2026, 12, 1)
    fecha_contable = date(2026, 12, 2)
    consulta.mappings.return_value.one_or_none.return_value = {
        "Estado": "APROBADA",
        "InicioVigencia": fecha_contable,
        "VersionPlan": 1,
        "CuentaActiva": True,
    }
    soportes.scalars.return_value = []
    evidencias.all.return_value = []
    monkeypatch.setattr(parametros_service, "hoy", lambda: fecha_calendario)
    monkeypatch.setattr(
        firmas,
        "obtener_fecha_contable_actual",
        lambda _conn: {"fecha": fecha_contable},
    )
    monkeypatch.setattr(
        firmas.vencimiento, "fecha_limite", lambda *_: date(2026, 11, 1)
    )
    app.dependency_overrides[cooperativa] = lambda: conn
    with TestClient(app) as cliente:
        respuesta = cliente.get("/creditos/solicitudes/7/requisitos-desembolso")
    assert respuesta.status_code == 200
    estados = {fila["codigo"]: fila["estado"] for fila in respuesta.json()}
    assert estados["APROBACION_VIGENTE"] == "CUMPLIDO"
