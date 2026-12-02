from datetime import date, datetime
from decimal import Decimal
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.modules.clientes import habilitacion
from app.modules.cuentas import service as cuentas
from app.modules.cuentas.schemas import CuentaPendienteCreate

FECHA = date(2026, 11, 24)


def _cliente(**cambios):
    consulta = MagicMock()
    consulta.mappings.return_value.first.return_value = {
        "Estado": "Activo",
        "ConsentimientoDatos": True,
        "FechaConsentimiento": datetime(2026, 11, 23),
        "TipoCliente": "Natural",
        "TipoDocumento": "C",
        "FechaNacimiento": date(1990, 1, 1),
        "ResultadoEvaluacion": "Aprobado",
        "EsPEP": False,
        "NivelRiesgoLAFT": "Bajo",
        "IdSolicitud": None,
        "AntecedenteImpeditivo": False,
        **cambios,
    }
    return consulta


def test_antecedente_impeditivo_bloquea_una_evaluacion_aprobada(monkeypatch):
    monkeypatch.setattr(habilitacion.general, "valor", lambda *_: False)
    conn = MagicMock()
    conn.execute.return_value = _cliente(AntecedenteImpeditivo=True)

    resultado = habilitacion.cliente_habilitado(conn, 3, FECHA)

    assert not resultado.habilitado
    assert "ANTECEDENTE_IMPIDE_VINCULACION" in resultado.motivos


def test_activacion_revalida_riesgo_y_no_cambia_la_cuenta_si_vencio(monkeypatch):
    monkeypatch.setattr(habilitacion.general, "valor", lambda *_: False)
    monkeypatch.setattr(cuentas, "hoy", lambda: FECHA)
    monkeypatch.setattr(
        cuentas.repository,
        "obtener_subproducto",
        lambda *_: {"estado_producto": "A", "estado_subproducto": "A"},
    )
    conn, cuenta = MagicMock(), MagicMock()
    cuenta.mappings.return_value.first.return_value = {
        "Estado": "PendienteDeposito",
        "IdCliente": 3,
        "IdSubProducto": 25,
        "MontoAperturaAplicado": Decimal(20),
    }
    conn.execute.side_effect = [cuenta, _cliente(ResultadoEvaluacion=None)]

    with pytest.raises(HTTPException) as error:
        cuentas.activar_si_corresponde(conn, 5, Decimal(20), 12)

    assert error.value.status_code == 409
    detalle = cast(dict[str, Any], error.value.detail)
    assert detalle["code"] == "CLIENTE_NO_HABILITADO"
    assert "RIESGO_NO_APROBADO_VIGENTE" in detalle["bloqueos"]
    assert conn.execute.call_count == 2


def test_requiere_estado_consentimiento_y_evaluacion(monkeypatch):
    monkeypatch.setattr(habilitacion.general, "valor", lambda *_: False)
    conn = MagicMock()
    conn.execute.return_value = _cliente(
        Estado="Pendiente", ConsentimientoDatos=False, ResultadoEvaluacion=None
    )
    resultado = habilitacion.cliente_habilitado(conn, 3, FECHA)
    assert not resultado.habilitado
    assert resultado.motivos == [
        "CLIENTE_NO_ACTIVO",
        "CONSENTIMIENTO_NO_VIGENTE",
        "RIESGO_NO_APROBADO_VIGENTE",
        "ARCHIVOS_NO_EXIGIDOS",
    ]


@pytest.mark.parametrize(
    ("guardado", "vigente"),
    [
        # 20:30 en Ecuador del 24/11 ya es 25/11 en UTC: el consentimiento es de hoy
        (datetime(2026, 11, 25, 1, 30), True),
        (datetime(2026, 11, 25, 4, 59), True),
        # 00:00 del 25/11 en Ecuador: posterior al día consultado
        (datetime(2026, 11, 25, 5, 0), False),
    ],
)
def test_consentimiento_se_compara_en_el_dia_de_ecuador(monkeypatch, guardado, vigente):
    monkeypatch.setattr(habilitacion.general, "valor", lambda *_: False)
    conn = MagicMock()
    conn.execute.return_value = _cliente(FechaConsentimiento=guardado)
    motivos = habilitacion.cliente_habilitado(conn, 3, FECHA).motivos
    assert ("CONSENTIMIENTO_NO_VIGENTE" not in motivos) is vigente


@pytest.mark.parametrize("aplicada", [False, True])
def test_pep_exige_comprobante_de_aprobacion(monkeypatch, aplicada):
    monkeypatch.setattr(habilitacion.general, "valor", lambda *_: False)
    conn, comprobante = MagicMock(), MagicMock()
    comprobante.first.return_value = (1,) if aplicada else None
    conn.execute.side_effect = [_cliente(EsPEP=True, IdSolicitud=12), comprobante]
    assert habilitacion.cliente_habilitado(conn, 3, FECHA).habilitado is aplicada
    assert conn.execute.call_args.args[1] == {"solicitud": 12}


@pytest.mark.parametrize("faltantes", [[], ["IDENTIDAD"]])
def test_archivos_activos_exigen_evidencia_limpia(monkeypatch, faltantes):
    monkeypatch.setattr(
        habilitacion.general,
        "valor",
        lambda _conn, clave, *_args: True if clave == "CLI_EXIGE_ARCHIVOS" else 18,
    )
    conn, catalogo, archivos = MagicMock(), MagicMock(), MagicMock()
    catalogo.scalar_one.return_value = 1
    archivos.scalars.return_value = faltantes
    conn.execute.side_effect = [_cliente(), catalogo, archivos]
    resultado = habilitacion.cliente_habilitado(conn, 3, FECHA)
    assert resultado.habilitado is (not faltantes)
    assert resultado.motivos == [f"ARCHIVO_OBLIGATORIO_FALTANTE:{c}" for c in faltantes]


@pytest.mark.parametrize("tipo", ["P", "PAS", "C"])
@pytest.mark.parametrize("tiene_pasaporte", [False, True])
def test_pasaporte_principal_reemplaza_las_dos_caras(
    monkeypatch, tipo, tiene_pasaporte
):
    monkeypatch.setattr(
        habilitacion.general,
        "valor",
        lambda _conn, clave, *_args: True if clave == "CLI_EXIGE_ARCHIVOS" else 18,
    )
    conn, catalogo, archivos, pasaporte = (MagicMock() for _ in range(4))
    catalogo.scalar_one.return_value = 1
    archivos.scalars.return_value = ["CONSENTIMIENTO"]
    pasaporte.first.return_value = (1,) if tiene_pasaporte else None
    conn.execute.side_effect = [
        _cliente(TipoDocumento=tipo),
        catalogo,
        archivos,
        pasaporte,
    ]

    resultado = habilitacion.cliente_habilitado(conn, 3, FECHA)

    es_pasaporte = tipo in ("P", "PAS")
    assert conn.execute.call_args_list[2].args[1]["pasaporte"] is es_pasaporte
    assert "ARCHIVO_OBLIGATORIO_FALTANTE:CONSENTIMIENTO" in resultado.motivos
    assert ("ARCHIVO_OBLIGATORIO_FALTANTE:PASAPORTE_DATOS" in resultado.motivos) is (
        es_pasaporte and not tiene_pasaporte
    )
    assert conn.execute.call_count == (4 if es_pasaporte else 3)


@pytest.mark.parametrize(
    ("tutor", "limpio", "motivos"),
    [
        (None, False, ["TUTOR_VIGENTE_REQUERIDO"]),
        (
            {"IdArchivoSoporte": None},
            False,
            ["ARCHIVO_OBLIGATORIO_FALTANTE:RESPALDO_TUTOR"],
        ),
        (
            {"IdArchivoSoporte": 9},
            False,
            ["ARCHIVO_OBLIGATORIO_FALTANTE:RESPALDO_TUTOR"],
        ),
        ({"IdArchivoSoporte": 9}, True, []),
    ],
)
def test_menor_exige_respaldo_limpio_del_tutor_vigente(
    monkeypatch, tutor, limpio, motivos
):
    monkeypatch.setattr(
        habilitacion.general,
        "valor",
        lambda _conn, clave, *_args: True if clave == "CLI_EXIGE_ARCHIVOS" else 18,
    )
    relacion = MagicMock(return_value=tutor)
    monkeypatch.setattr(habilitacion.relaciones, "relacion_vigente", relacion)
    conn, catalogo, archivos, respaldo = (MagicMock() for _ in range(4))
    catalogo.scalar_one.return_value = 1
    archivos.scalars.return_value = []
    respaldo.first.return_value = (1,) if limpio else None
    conn.execute.side_effect = [
        _cliente(FechaNacimiento=date(2015, 5, 1)),
        catalogo,
        archivos,
        respaldo,
    ]

    assert habilitacion.cliente_habilitado(conn, 3, FECHA).motivos == motivos
    relacion.assert_called_once_with(conn, 3, "Tutor", FECHA)
    if tutor and tutor["IdArchivoSoporte"]:
        assert conn.execute.call_args.args[1] == {"cliente": 3, "archivo": 9}


def test_archivos_activos_sin_catalogo_fallan_cerrado(monkeypatch):
    monkeypatch.setattr(habilitacion.general, "valor", lambda *_: True)
    conn, catalogo = MagicMock(), MagicMock()
    catalogo.scalar_one.return_value = 0
    conn.execute.side_effect = [_cliente(), catalogo]
    with pytest.raises(HTTPException) as exc:
        habilitacion.cliente_habilitado(conn, 3, FECHA)
    assert exc.value.status_code == 503


def test_apertura_sin_comprobante_de_aprobacion_no_reserva_numero(monkeypatch):
    monkeypatch.setattr(habilitacion.general, "valor", lambda *_: False)
    monkeypatch.setattr(cuentas, "hoy", lambda: FECHA)
    monkeypatch.setattr(
        cuentas.clientes_repository, "bloquear_cliente", lambda *_: {"estado": "Activo"}
    )
    reservar = MagicMock()
    monkeypatch.setattr(cuentas, "siguiente_numero_cuenta", reservar)
    conn, comprobante = MagicMock(), MagicMock()
    comprobante.first.return_value = None
    conn.execute.side_effect = [_cliente(EsPEP=True, IdSolicitud=12), comprobante]
    with pytest.raises(HTTPException) as exc:
        cuentas.abrir_cuenta_pendiente(
            conn,
            CuentaPendienteCreate.model_validate({"idCliente": 3, "idSubProducto": 25}),
            "001",
            1,
        )
    assert exc.value.status_code == 409
    detalle = cast(dict[str, Any], exc.value.detail)
    assert detalle["code"] == "CLIENTE_NO_HABILITADO"
    assert detalle["bloqueos"][0] == "RIESGO_NO_APROBADO_VIGENTE"
    reservar.assert_not_called()
    conn.commit.assert_not_called()
    conn.rollback.assert_called_once()
