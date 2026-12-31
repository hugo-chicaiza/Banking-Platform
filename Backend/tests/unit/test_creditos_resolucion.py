from datetime import date
from decimal import Decimal
from typing import cast
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.modules.creditos import niveles, resolucion
from app.modules.creditos.schemas import Simulacion
from tests.niveles_credito import fijar

FECHA = date(2026, 12, 1)


@pytest.fixture
def solicitud(monkeypatch):
    conn = MagicMock()
    original = {
        "IdSolicitud": 7,
        "CreadoPor": 1,
        "Identificacion": "DEUDOR",
        "IdGarante": None,
        "Monto": Decimal(1000),
        "PlazoMeses": 12,
        "DeclaraLicitudFondos": True,
        "TasaNominalAnual": Decimal("0.10"),
        "CuotaReferencial": Decimal(100),
        "CapacidadPago": Decimal(500),
        "TotalIntereses": Decimal(200),
        "TotalSeguros": Decimal(0),
        "TotalImpuestos": Decimal(0),
    }
    plan = Simulacion(
        tasa_nominal_anual=Decimal("0.10"),
        cuota_referencial=Decimal(100),
        total_intereses=Decimal(200),
        total_seguros=Decimal(0),
        total_impuestos=Decimal(0),
        costo_total=Decimal(1200),
        plan=[],
    )
    condiciones = {
        "Monto": Decimal(1000),
        "Plazo": 12,
        "NivelRequerido": 3,
        "VotosRequeridos": 2,
        "Simulacion": plan.model_dump_json(),
        "RequiereConfirmacion": False,
        "ConfirmadoUTC": None,
        "PonderacionRequerida": None,
    }
    votos = []
    almacen = MagicMock()
    monkeypatch.setattr(resolucion, "solicitud_en_revision", lambda *_: original)
    monkeypatch.setattr(
        resolucion.expediente, "documento_operador", lambda _: "APROBADOR"
    )
    fijar(monkeypatch, 3, 2)
    monkeypatch.setattr(resolucion, "_plan", lambda *_: plan)
    monkeypatch.setattr(resolucion, "_limite_cuota", lambda *_: Decimal(30))
    monkeypatch.setattr(resolucion.plan_versionado, "guardar_plan", almacen)

    def ejecutar(sentencia, parametros):
        respuesta = MagicMock()
        consulta = str(sentencia)
        if sentencia is resolucion._VOTOS:
            respuesta.mappings.return_value.all.return_value = list(votos)
        elif sentencia is resolucion._CONDICIONES:
            respuesta.mappings.return_value.one_or_none.return_value = (
                condiciones if votos else None
            )
            respuesta.mappings.return_value.one.return_value = condiciones
        elif "INSERT Credito.CreditoAprobacion" in consulta:
            votos.append(
                {
                    "UsuarioID": parametros["actor"],
                    "Decision": parametros["decision"],
                    "IdDelegante": parametros["delegante"],
                    "NivelJerarquia": parametros["nivel"],
                    "Organo": parametros["organo"],
                    "Ponderacion": parametros["ponderacion"],
                }
            )
        elif "INSERT Credito.CreditoCondicionesAprobacion" in consulta:
            condiciones.update(
                Monto=parametros["monto"],
                Plazo=parametros["plazo"],
                RequiereConfirmacion=bool(parametros["cambio"]),
            )
        else:
            respuesta.all.return_value = []
        return respuesta

    conn.execute.side_effect = ejecutar
    return conn, votos, almacen


def decidir(conn, actor=2, nivel=3, **datos):
    entrada = resolucion.Decision.model_validate(
        {"decision": "APROBAR", "observacion": "QA", **datos}
    )
    return resolucion.decidir(conn, 7, "002", actor, nivel, entrada, FECHA)


def test_comite_registra_votos_distintos_y_guarda_un_plan(solicitud):
    conn, votos, almacen = solicitud
    primero = decidir(conn)
    assert primero.estado == "REVISION_MANUAL"
    assert primero.votos == 1
    almacen.assert_not_called()
    with pytest.raises(HTTPException) as duplicado:
        decidir(conn)
    assert cast(dict[str, str], duplicado.value.detail)["code"] == "DECISION_DUPLICADA"
    segundo = decidir(conn, actor=3)
    assert segundo.estado == "APROBADA"
    assert segundo.inicio_vigencia == FECHA
    assert len(votos) == 2
    almacen.assert_called_once()


@pytest.mark.parametrize(
    ("actor", "nivel", "codigo"),
    [
        (1, 3, "APROBADOR_IGUAL_CREADOR"),
        (2, 2, "NIVEL_INSUFICIENTE"),
    ],
)
def test_rechaza_nivel_y_creador_sin_guardar_voto(solicitud, actor, nivel, codigo):
    conn, votos, almacen = solicitud
    with pytest.raises(HTTPException) as error:
        decidir(conn, actor, nivel)
    assert error.value.status_code == 403
    assert cast(dict[str, str], error.value.detail)["code"] == codigo
    assert votos == []
    almacen.assert_not_called()


def test_rechaza_deudor_y_garante(solicitud, monkeypatch):
    conn, votos, _ = solicitud
    monkeypatch.setattr(resolucion.expediente, "documento_operador", lambda _: "DEUDOR")
    with pytest.raises(HTTPException) as error:
        decidir(conn)
    assert cast(dict[str, str], error.value.detail)["code"] == "APROBADOR_ES_DEUDOR"
    monkeypatch.setattr(
        resolucion.expediente, "documento_operador", lambda _: "APROBADOR"
    )
    conn.execute.side_effect = None
    conn.execute.return_value.all.return_value = [("APROBADOR", None)]
    with pytest.raises(HTTPException) as error:
        decidir(conn)
    assert cast(dict[str, str], error.value.detail)["code"] == "APROBADOR_ES_GARANTE"
    assert not votos


def test_propuesta_reducida_espera_confirmacion(solicitud):
    conn, _, almacen = solicitud
    primero = decidir(conn, monto="900")
    assert primero.confirmacion_pendiente
    segundo = decidir(conn, actor=3)
    assert segundo.estado == "REVISION_MANUAL"
    assert segundo.confirmacion_pendiente
    almacen.assert_not_called()


def test_fallo_del_documento_impide_actualizar_a_aprobada(solicitud):
    conn, _, almacen = solicitud
    decidir(conn)
    almacen.side_effect = RuntimeError("almacen no disponible")
    with pytest.raises(RuntimeError, match="almacen no disponible"):
        decidir(conn, actor=3)
    assert not any(
        "SET Estado='APROBADA'" in str(llamada.args[0])
        for llamada in conn.execute.call_args_list
    )


def test_sobre_el_maximo_va_al_consejo_con_las_firmas_del_parametro(monkeypatch):
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.all.return_value = [
        {
            "Desde": Decimal(1),
            "Hasta": Decimal(100),
            "Nivel": 3,
            "Votos": 1,
            "Ponderacion": None,
        }
    ]
    parametro = MagicMock(return_value=2)
    monkeypatch.setattr(niveles.general, "valor", parametro)
    monkeypatch.setattr(niveles.configuracion, "vigente", lambda *_: None)
    exigencia = niveles.resolver(
        conn, monto=Decimal(101), fecha=FECHA, agencia="002", tipo=4
    )
    assert exigencia == niveles.Exigencia(
        3, 2, ("ConsejoAdministracion",), ("MONTO", "SOBRE_LIMITE_ADMINISTRACION")
    )
    parametro.assert_called_once_with(
        conn, "CRE_APROBACIONES_SOBRE_MAXIMO", FECHA, "002"
    )


def test_reduccion_de_plazo_no_burla_capacidad_de_pago(solicitud, monkeypatch):
    conn, votos, almacen = solicitud
    monkeypatch.setattr(resolucion, "_limite_cuota", lambda *_: Decimal(10))
    with pytest.raises(HTTPException) as error:
        decidir(conn, plazoMeses=6)
    assert error.value.status_code == 422
    assert cast(dict[str, str], error.value.detail)["code"] == "CUOTA_INGRESO_MAX"
    assert not votos
    almacen.assert_not_called()
