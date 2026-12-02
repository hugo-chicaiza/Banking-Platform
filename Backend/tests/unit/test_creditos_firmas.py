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
