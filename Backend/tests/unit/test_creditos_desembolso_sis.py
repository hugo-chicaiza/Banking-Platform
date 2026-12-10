from datetime import date, datetime
from decimal import Decimal
from typing import cast
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.core.security.auth import Usuario
from app.modules.creditos import desembolso, desembolso_sis
from app.modules.creditos.schemas import Simulacion
from app.modules.transacciones import nucleo


class Resultado:
    def __init__(self, fila=None, escalar=None):
        self.fila, self.escalar = fila, escalar

    def mappings(self):
        return self

    def one_or_none(self):
        return self.fila

    def scalar_one_or_none(self):
        return self.escalar


def _simulacion() -> Simulacion:
    return Simulacion(
        tasa_nominal_anual=Decimal("0.1"),
        cuota_referencial=Decimal("10.00"),
        total_intereses=Decimal(0),
        total_seguros=Decimal(0),
        total_impuestos=Decimal(0),
        costo_total=Decimal("10.00"),
        plan=[],
    )


def test_preparar_orden_con_plan_aprobado_y_sin_solca(monkeypatch):
    fila = {
        "IdCuentaDestino": 10,
        "IdSubProducto": 3,
        "IdTipoCredito": 2,
        "Monto": Decimal("10.00"),
        "Destino": 4,
        "Aprobacion": date(2026, 12, 1),
        "VersionPlan": 2,
    }
    conn = Mock()
    conn.execute.return_value = Resultado(fila=fila)
    monkeypatch.setattr(desembolso, "cargar_plan_aprobado", lambda *_: _simulacion())
    monkeypatch.setattr(desembolso_sis.service, "_rubros", lambda *_: ([], []))

    orden = desembolso_sis.preparar_orden(conn, 7, "001")

    assert (orden.solicitud, orden.cuenta, orden.version_aprobada) == (7, 10, 2)
    assert orden.neto == Decimal(0)
    assert conn.execute.call_count == 1


def test_preparar_orden_falla_si_falta_cuenta_o_version():
    conn = Mock()
    conn.execute.return_value = Resultado(
        fila={
            "IdCuentaDestino": None,
            "IdSubProducto": 3,
            "Destino": 4,
            "Aprobacion": date(2026, 12, 1),
            "VersionPlan": None,
        }
    )
    with pytest.raises(HTTPException) as error:
        desembolso_sis.preparar_orden(conn, 7, "001")
    detalle = cast(dict[str, str], error.value.detail)
    assert detalle["code"] == "REQUISITOS_INCOMPLETOS"


def test_preparar_orden_rechaza_impuestos_cambiados(monkeypatch):
    fila = {
        "IdCuentaDestino": 10,
        "IdSubProducto": 3,
        "IdTipoCredito": 2,
        "Monto": Decimal("10.00"),
        "Destino": 4,
        "Aprobacion": date(2026, 12, 1),
        "VersionPlan": 2,
    }
    conn = Mock()
    conn.execute.return_value = Resultado(fila=fila)
    monkeypatch.setattr(desembolso, "cargar_plan_aprobado", lambda *_: _simulacion())
    monkeypatch.setattr(
        desembolso_sis.service,
        "_rubros",
        lambda *_: ([], [{"codigo": "IVA", "tipo_calculo": "Fijo", "valor": "1.00"}]),
    )

    with pytest.raises(HTTPException) as error:
        desembolso_sis.preparar_orden(conn, 7, "001")

    assert cast(dict[str, str], error.value.detail)["code"] == "PLAN_DESACTUALIZADO"


def test_preparar_orden_rechaza_solca_duplicado(monkeypatch):
    fila = {
        "IdCuentaDestino": 10,
        "IdSubProducto": 3,
        "IdTipoCredito": 2,
        "Monto": Decimal("10.00"),
        "Destino": 4,
        "Aprobacion": date(2026, 12, 1),
        "VersionPlan": 2,
    }
    aprobado = _simulacion().model_copy(update={"total_impuestos": Decimal("2.00")})
    rubro = {"codigo": "SOLCA", "tipo_calculo": "Fijo", "valor": "1.00"}
    conn = Mock()
    conn.execute.return_value = Resultado(fila=fila)
    monkeypatch.setattr(desembolso, "cargar_plan_aprobado", lambda *_: aprobado)
    monkeypatch.setattr(
        desembolso_sis.service, "_rubros", lambda *_: ([], [rubro, rubro])
    )

    with pytest.raises(HTTPException) as error:
        desembolso_sis.preparar_orden(conn, 7, "001")

    assert cast(dict[str, str], error.value.detail)["code"] == "SOLCA_NO_CONFIGURADO"


def test_preparar_orden_exige_auxiliar_de_solca(monkeypatch):
    fila = {
        "IdCuentaDestino": 10,
        "IdSubProducto": 3,
        "IdTipoCredito": 2,
        "Monto": Decimal("10.00"),
        "Destino": 4,
        "Aprobacion": date(2026, 12, 1),
        "VersionPlan": 2,
    }
    aprobado = _simulacion().model_copy(update={"total_impuestos": Decimal("1.00")})
    rubro = {"codigo": "SOLCA", "tipo_calculo": "Fijo", "valor": "1.00"}
    conn = Mock()
    conn.execute.side_effect = [Resultado(fila=fila), Resultado(escalar=None)]
    monkeypatch.setattr(desembolso, "cargar_plan_aprobado", lambda *_: aprobado)
    monkeypatch.setattr(desembolso_sis.service, "_rubros", lambda *_: ([], [rubro]))

    with pytest.raises(HTTPException) as error:
        desembolso_sis.preparar_orden(conn, 7, "001")

    assert cast(dict[str, str], error.value.detail)["code"] == "SOLCA_SIN_AUXILIAR"


def test_comprobante_devuelve_montos_textuales_y_restringe_actor():
    conn = Mock()
    conn.execute.return_value = Resultado(
        fila={
            "idCredito": 4,
            "idTransaccion": 9,
            "comprobante": "D-1",
            "principal": Decimal("100.00"),
            "solca": Decimal("1.00"),
            "neto": Decimal("99.00"),
            "actor": 12,
        }
    )

    assert desembolso_sis.comprobante(conn, 7, "001", 12) == {
        "idCredito": 4,
        "idTransaccion": 9,
        "comprobante": "D-1",
        "principal": "100.00",
        "solca": "1.00",
        "neto": "99.00",
    }
    with pytest.raises(HTTPException) as error:
        desembolso_sis.comprobante(conn, 7, "001", 13)
    assert error.value.status_code == 403


def test_comprobante_ausente_no_fabrica_resultado():
    conn = Mock()
    conn.execute.return_value = Resultado()
    assert desembolso_sis.comprobante(conn, 7, "001", 12) is None


def test_dependencia_de_contabilidad_exige_contexto_completo():
    orden = desembolso_sis.Orden(7, "001", 10, 3, 4, 2, _simulacion(), Decimal(0), None)
    dependencias = desembolso_sis.ContabilidadDesembolso(1, "ECU", orden, 12)
    with pytest.raises(RuntimeError, match="contexto contable"):
        dependencias.contabilizar(Mock(), Mock())


def test_adaptador_no_acepta_desembolso_que_no_acredita():
    orden = desembolso_sis.Orden(7, "001", 10, 3, 4, 2, _simulacion(), Decimal(0), None)
    adaptador = desembolso_sis.AdaptadorDesembolso(
        desembolso_sis.ContabilidadDesembolso(1, "ECU", orden, 12)
    )
    with pytest.raises(HTTPException) as error:
        adaptador.validar(
            Mock(),
            nucleo.Peticion(
                usuario=Usuario("u", "s", None, "u", "e", (), ()),
                id_usuario=12,
                ip="127.0.0.1",
                clave="k",
                huella=b"h",
            ),
            False,
        )
    assert (
        cast(dict[str, str], error.value.detail)["code"] == "DESEMBOLSO_NO_CONFIGURADO"
    )


def test_adaptador_revalida_actor_y_agencia_en_reintento():
    orden = desembolso_sis.Orden(7, "001", 10, 3, 4, 2, _simulacion(), Decimal(0), None)
    dependencias = desembolso_sis.ContabilidadDesembolso(1, "ECU", orden, 12)
    adaptador = desembolso_sis.AdaptadorDesembolso(dependencias)
    adaptador.validar_repeticion(Mock(), {"CreadoPor": 12, "IdAgencia": "001 "})
    with pytest.raises(HTTPException) as error:
        adaptador.validar_repeticion(Mock(), {"CreadoPor": 11, "IdAgencia": "001"})
    assert error.value.status_code == 403


def test_confirma_credito_y_pdf_en_la_fecha_contable_despues_del_corte(monkeypatch):
    plan = _simulacion()
    orden = desembolso_sis.Orden(7, "001", 10, 3, 4, 2, plan, Decimal(0), None)
    dependencias = desembolso_sis.ContabilidadDesembolso(1, "ECU", orden, 12)
    dependencias.plan = plan
    instante = datetime(2026, 12, 9, 20)
    dependencias.instante = instante
    fecha_contable = date(2026, 12, 10)
    resultado = desembolso_sis.sistema.ResultadoSistema(
        id_transaccion=100,
        numero_comprobante="D-1",
        tipo_transaccion=desembolso_sis.TIPO,
        estado="Completada",
        codigo_respuesta="00",
        monto=Decimal("10.00"),
        comision=Decimal(0),
    )
    monkeypatch.setattr(
        desembolso_sis.sistema.AdaptadorSistema,
        "resultado",
        Mock(return_value=resultado),
    )
    calendario = Mock(return_value={"fecha": fecha_contable})
    monkeypatch.setattr(desembolso.contabilidad_repo, "obtener_por_id", calendario)
    guardar_pdf = Mock()
    monkeypatch.setattr(desembolso_sis.plan_versionado, "guardar_plan", guardar_pdf)
    confirmar = Mock(return_value=42)
    monkeypatch.setattr(desembolso, "confirmar_desembolso", confirmar)
    garantia = Mock()
    monkeypatch.setattr(desembolso, "constituir_deposito_garantia", garantia)
    conn = Mock()
    peticion = nucleo.Peticion(
        usuario=Usuario("u", "s", None, "u", "e", (), ()),
        id_usuario=12,
        ip="127.0.0.1",
        clave="CRE-DESEMBOLSO:7",
        huella=b"h",
        id_fecha_contable=9,
    )

    obtenido = desembolso_sis.AdaptadorDesembolso(dependencias).resultado(
        conn, peticion, {}, "Desembolso"
    )

    assert obtenido is resultado
    calendario.assert_called_once_with(conn, 9)
    guardar_pdf.assert_called_once_with(conn, 7, plan, fecha_contable)
    assert confirmar.call_args.kwargs["fecha_contable"] == fecha_contable
    assert confirmar.call_args.kwargs["instante"] == instante
    assert garantia.call_args.kwargs["fecha"] == fecha_contable
