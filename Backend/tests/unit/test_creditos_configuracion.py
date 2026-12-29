import json
from datetime import date
from decimal import Decimal
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import Connection

from app.core.database.db import cooperativa
from app.modules.aprobaciones import router as aprobaciones
from app.modules.aprobaciones.manejadores import Parametro
from app.modules.aprobaciones.registro import Objetivo
from app.modules.creditos import configuracion as c
from app.modules.creditos import repository, service
from app.modules.creditos.configuracion_api import router
from app.modules.creditos.configuracion_schemas import POR_SUBPRODUCTO, Clase, Tasa
from app.modules.creditos.schemas import SimulacionRequest
from tests.sesion import simular_sesion, usuario_con_roles

HOY = date(2026, 11, 30)
MANANA = date(2026, 12, 1)
TIPO = {"IdTipoCredito": 3, "Subsegmento": "CO", "CodigoTipoCredito": "CONSUMO"}
TASA = {
    "montoMinimo": "0",
    "montoMaximo": "1000",
    "plazoMinimoMeses": 1,
    "plazoMaximoMeses": 24,
    "tasaNominalAnual": "0.1600",
}
CONDICIONES = {
    "plazoMinimoMeses": 6,
    "plazoMaximoMeses": 24,
    "sistemasAmortizacion": ["FRANCES"],
    "diasGraciaMora": 0,
}
RUBRO = {
    "codigo": "SEGURO",
    "nombre": "Seguro de prueba",
    "tipoCalculo": "Porcentaje",
    "valor": "0.5",
    "idCuentaContable": 8,
}
NIVEL = {"montoDesde": 0, "montoHasta": 1000, "nivelJerarquiaMinimo": 1}
BANDA = {
    "estadoCartera": "Vencida",
    "diasDesde": 1,
    "diasHasta": 30,
    "nombre": "1–30 días",
}


def _error(error: HTTPException) -> str:
    return cast(dict[str, str], error.detail)["code"]


def _version(filas, desde=HOY, hasta=None):
    return {
        "IdConfiguracion": 21,
        "VigenciaDesde": desde,
        "VigenciaHasta": hasta,
        "PorConfirmar": True,
        "CreadoPor": None,
        "IdSolicitud": None,
        "Filas": json.dumps(filas),
    }


def _resultado(*filas, scalar=None):
    resultado = MagicMock()
    resultado.mappings.return_value = mappings = MagicMock()
    mappings.first.return_value = filas[0] if filas else None
    mappings.__iter__.return_value = iter(filas)
    resultado.scalar.return_value = scalar
    resultado.scalar_one_or_none.return_value = scalar
    return resultado


def _cliente(conn, cola=None):
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[cooperativa] = lambda: conn
    if cola is not None:
        app.dependency_overrides[aprobaciones.actual] = object
        app.dependency_overrides[aprobaciones.servicio] = lambda: cola
    simular_sesion(app, usuario_con_roles("ADMIN"))
    return TestClient(app)


def test_tasas_solapadas_incluyen_los_extremos():
    with pytest.raises(HTTPException) as error:
        c.validar_filas(
            "tasas", [TASA, {**TASA, "plazoMinimoMeses": 24, "plazoMaximoMeses": 36}]
        )
    assert cast(dict[str, object], error.value.detail)["code"] == "TASAS_SOLAPADAS"
    assert (
        len(
            c.validar_filas(
                "tasas",
                [TASA, {**TASA, "plazoMinimoMeses": 25, "plazoMaximoMeses": 36}],
            )
        )
        == 2
    )


def test_tope_por_segmento_consultado_en_vigencia(monkeypatch):
    consultas = []

    def valor(conn, clave, fecha):
        consultas.append((clave, fecha))
        return Decimal("15.99")

    monkeypatch.setattr(c.general, "valor", valor)
    with pytest.raises(HTTPException) as error:
        c.validar_tasas(
            cast(Connection, None),
            {"Subsegmento": "CO", "CodigoTipoCredito": "CRE-CO"},
            [Tasa.model_validate(TASA)],
            HOY,
        )
    assert cast(dict[str, object], error.value.detail)["code"] == "TASA_SUPERA_TOPE"
    assert consultas == [("CRE_TASA_MAXIMA_CO", HOY)]


def test_politica_responde_202_y_usa_la_cola(monkeypatch):
    class Conexion:
        def rollback(self):
            pass

    class Cola:
        def solicitar(self, _actor, codigo, objetivo, contenido, fecha, _contexto):
            assert codigo == "PAR-EDITAR"
            assert objetivo.id == "CRE_EDAD_MINIMA"
            assert contenido == {"valor": "21", "vigenciaDesde": "2026-12-01"}
            assert fecha == HOY
            return 15

    monkeypatch.setattr(c, "fecha_contable", lambda _: HOY)
    monkeypatch.setattr(
        c.general, "definicion", lambda _, clave: {"Clave": clave, "Modulo": "Creditos"}
    )
    monkeypatch.setattr(aprobaciones, "contexto", lambda *_: None)
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[cooperativa] = Conexion
    app.dependency_overrides[aprobaciones.actual] = lambda: None
    app.dependency_overrides[aprobaciones.servicio] = Cola
    simular_sesion(app)
    respuesta = TestClient(app).put(
        "/creditos/parametros-politica/EDAD_MINIMA",
        json={"valor": "21", "vigenciaDesde": "2026-12-01"},
    )
    assert respuesta.status_code == 202, respuesta.text
    assert respuesta.json() == {
        "idSolicitud": 15,
        "estado": "Pendiente",
        "requiereAprobacion": True,
    }


@pytest.mark.parametrize(
    ("clase", "filas", "codigo"),
    [
        ("tasas", [{**TASA, "plazoMinimoMeses": 25}], "PLAZO_INVALIDO"),
        ("tasas", [{**TASA, "montoMinimo": 1500}], "RANGO_INVALIDO"),
        ("seguros", [{**RUBRO, "valor": "100.01"}], "FILA_INVALIDA"),
        ("seguros", [RUBRO, {**RUBRO, "nombre": "Otro seguro"}], "RUBRO_DUPLICADO"),
        ("impuestos", [{**RUBRO, "obligatorio": False}], "IMPUESTO_OBLIGATORIO"),
        ("condiciones", [], "CONDICIONES_INVALIDAS"),
        ("condiciones", [{**CONDICIONES, "plazoMinimoMeses": 25}], "PLAZO_INVALIDO"),
        (
            "condiciones",
            [{**CONDICIONES, "sistemasAmortizacion": ["FRANCES", "FRANCES"]}],
            "SISTEMA_DUPLICADO",
        ),
        (
            "niveles",
            [NIVEL, {**NIVEL, "montoDesde": 1000, "montoHasta": None}],
            "RANGOS_SOLAPADOS",
        ),
        ("bandas", [{**BANDA, "diasDesde": 31}], "RANGO_INVALIDO"),
    ],
)
def test_rechaza_reglas_ambiguas_o_invalidas(clase, filas, codigo):
    with pytest.raises(HTTPException) as error:
        c.validar_filas(clase, filas)
    assert _error(error.value) == codigo


def test_bandas_pueden_repetir_los_dias_en_estados_distintos():
    filas = c.validar_filas("bandas", [BANDA, {**BANDA, "estadoCartera": "NoDevenga"}])
    assert [f.model_dump(by_alias=True)["estadoCartera"] for f in filas] == [
        "Vencida",
        "NoDevenga",
    ]


def test_configuracion_solo_cambia_tras_aprobacion(monkeypatch):
    conn = MagicMock(spec=Connection)
    vigente = _version([TASA])
    nueva = {**TASA, "tasaNominalAnual": "0.1500"}
    contenido = {
        "vigenciaDesde": MANANA.isoformat(),
        "motivo": "Actualizar la tasa aprobada",
        "filas": [nueva],
    }

    def ejecutar(query, params):
        sql = str(query)
        if "JOIN Credito.TipoCredito" in sql:
            assert params == {"id": 7}
            return _resultado(TIPO)
        if "FROM Credito.Configuracion" in sql:
            assert "UPDLOCK,HOLDLOCK" in sql
            assert params == {"clase": "tasas", "id": 7}
            return _resultado(vigente)
        if "fn_ConfiguracionVigente" in sql:
            assert params["fecha"] == MANANA
            return _resultado(scalar=vigente["Filas"])
        if sql.lstrip().startswith(("UPDATE", "INSERT")):
            return _resultado()
        raise AssertionError(f"Consulta inesperada: {sql}")

    conn.execute.side_effect = ejecutar
    monkeypatch.setattr(c, "obtener_fecha_contable_actual", lambda _: {"fecha": HOY})
    monkeypatch.setattr(c.general, "valor", lambda *_: Decimal(16))
    monkeypatch.setattr(aprobaciones, "contexto", lambda *_: None)
    programador = c.Programador()
    objetivo = Objetivo(c.TIPO_OBJETIVO, "tasas:7", None)
    cola = MagicMock()

    def proponer(_actor, codigo, destino, datos, fecha, _contexto):
        assert (codigo, destino, fecha) == (c.CODIGO, objetivo, HOY)
        plan = programador.preparar(conn, destino, datos, fecha)
        assert plan.antes["filas"] == [TASA]
        assert plan.despues["filas"] == [nueva]
        return 15

    cola.solicitar.side_effect = proponer
    respuesta = _cliente(conn, cola).put(
        "/creditos/configuracion/tasas?alcance=7", json=contenido
    )
    assert respuesta.status_code == 202, respuesta.text
    assert respuesta.json()["idSolicitud"] == 15
    assert conn.rollback.call_count == 1
    assert all(
        str(llamada.args[0]).lstrip().startswith("SELECT")
        for llamada in conn.execute.call_args_list
    )

    conn.execute.reset_mock()
    programador.aplicar(conn, objetivo, contenido, "user_prueba", 15)
    cierre, alta = conn.execute.call_args_list[-2:]
    assert str(cierre.args[0]).lstrip().startswith("UPDATE")
    assert str(alta.args[0]).lstrip().startswith("INSERT")
    assert cierre.args[1]["hasta"] == HOY
    assert alta.args[1]["desde"] == MANANA
    assert alta.args[1]["solicitud"] == 15
    assert alta.args[1]["actor"] == "user_prueba"
    assert json.loads(alta.args[1]["filas"]) == [nueva]


@pytest.mark.parametrize(
    ("clase", "id_", "inicio", "cuenta", "codigo"),
    [
        ("seguros", "7", date(2026, 11, 29), 1, "VIGENCIA_PASADA"),
        ("seguros", "7", HOY, 1, "VIGENCIA_SOLAPADA"),
        ("seguros", "7", MANANA, None, "CUENTA_CONTABLE_NO_ENCONTRADA"),
        ("seguros", "x", MANANA, 1, "OBJETIVO_INVALIDO"),
    ],
)
def test_programar_valida_fecha_objetivo_y_cuenta(
    monkeypatch, clase, id_, inicio, cuenta, codigo
):
    conn = MagicMock(spec=Connection)
    conn.execute.side_effect = [
        _resultado(TIPO),
        _resultado(_version([RUBRO])),
        _resultado(scalar=cuenta),
    ]
    monkeypatch.setattr(c, "fecha_contable", lambda _: HOY)
    objetivo = Objetivo(c.TIPO_OBJETIVO, f"{clase}:{id_}", None)
    with pytest.raises(HTTPException) as error:
        c.Programador().preparar(
            conn,
            objetivo,
            {"vigenciaDesde": inicio, "motivo": "Cambiar cobertura", "filas": [RUBRO]},
            HOY,
        )
    assert _error(error.value) == codigo


def test_primer_seguro_programado_con_cuenta_valida_y_sin_version(monkeypatch):
    conn = MagicMock(spec=Connection)
    conn.execute.side_effect = [
        _resultado(TIPO),
        _resultado(),
        _resultado(scalar=1),
        _resultado(),
        _resultado(),
    ]
    monkeypatch.setattr(c, "fecha_contable", lambda _: HOY)
    plan = c.Programador().preparar(
        conn,
        Objetivo(c.TIPO_OBJETIVO, "seguros:7", None),
        {"vigenciaDesde": MANANA, "motivo": "Agregar cobertura", "filas": [RUBRO]},
        HOY,
    )
    assert plan.antes == {"filas": None}
    assert plan.despues["filas"] == [{**RUBRO, "obligatorio": True}]
    assert conn.execute.call_args_list[2].args[1] == {"id": 8}


@pytest.mark.parametrize(
    "clase", ["tasas", "seguros", "impuestos", "condiciones", "bandas", "niveles"]
)
def test_consulta_distingue_version_propia_y_base_heredada(monkeypatch, clase: Clase):
    conn = MagicMock(spec=Connection)
    rubro_bd = {
        "codigo": "SEGURO",
        "nombre": "Seguro de prueba",
        "tipo_calculo": "Porcentaje",
        "valor": Decimal("0.5"),
        "id_cuenta_contable": 8,
        "obligatorio": True,
    }
    tasa_bd = {
        "monto_minimo": None,
        "monto_maximo": None,
        "plazo_maximo_meses": 24,
        "tasa_nominal_anual": Decimal("0.1600"),
    }
    alcance = 7 if clase in POR_SUBPRODUCTO else 0 if clase == "niveles" else 3
    consultas = {
        "tasas": (_resultado(tasa_bd), [{**TASA, "montoMaximo": None}]),
        "seguros": (_resultado(rubro_bd), [{**RUBRO, "obligatorio": True}]),
        "impuestos": (
            _resultado({**rubro_bd, "tipo_calculo": "ValorFijo"}),
            [{**RUBRO, "tipoCalculo": "Fijo", "obligatorio": True}],
        ),
        "bandas": (_resultado(_version([BANDA])), [BANDA]),
    }
    base = consultas.get(clase)
    version = _version([], hasta=HOY)
    resultados = [_resultado(TIPO)] if alcance else []
    if base:
        resultados.append(base[0])
    resultados.append(_resultado(version))
    conn.execute.side_effect = resultados
    monkeypatch.setattr(c, "obtener_fecha_contable_actual", lambda _: {"fecha": HOY})

    respuesta = _cliente(conn).get(f"/creditos/configuracion/{clase}?alcance={alcance}")
    assert respuesta.status_code == 200, respuesta.text
    datos = respuesta.json()
    assert datos["fechaConsulta"] == HOY.isoformat()
    assert datos["versiones"][0]["vigenciaHasta"] == HOY.isoformat()
    assert datos["baseHeredada"] == (base[1] if base else None)
    assert datos["basePorConfirmar"] is (clase == "bandas")


def test_consulta_alcance_inexistente_devuelve_404():
    conn = MagicMock(spec=Connection)
    conn.execute.return_value = _resultado()
    respuesta = _cliente(conn).get(
        "/creditos/configuracion/recargos?alcance=8&fecha=2026-11-01"
    )
    assert respuesta.status_code == 404
    assert respuesta.json()["code"] == "ALCANCE_NO_ENCONTRADO"


def test_politica_consulta_fecha_historica_y_marca_tope_de_ejemplo(monkeypatch):
    conn = MagicMock(spec=Connection)
    fecha = date(2026, 11, 25)
    conn.execute.return_value = _resultado(
        {
            "clave": "TASA_MAXIMA_CO",
            "descripcion": "Tope de consumo",
            "tipoDato": "Decimal",
            "unidad": "Porcentaje",
            "idParametro": 128,
            "vigenciaDesde": fecha,
            "vigenciaHasta": HOY,
            "valor": "16.123456",
            "idSolicitud": None,
            "porConfirmar": True,
        }
    )
    monkeypatch.setattr(c, "obtener_fecha_contable_actual", lambda _: {"fecha": HOY})
    respuesta = _cliente(conn).get(f"/creditos/parametros-politica?fecha={fecha}")
    assert respuesta.status_code == 200, respuesta.text
    datos = respuesta.json()
    assert datos["fechaConsulta"] == fecha.isoformat()
    assert datos["fechaContable"] == HOY.isoformat()
    assert datos["parametros"][0]["valor"] == "16.123456"
    assert datos["parametros"][0]["porConfirmar"] is True
    assert conn.execute.call_args.args[1] == {
        "fecha": fecha,
        "modulo": c.MODULO_POLITICA,
    }


def test_politica_no_programa_parametros_de_otro_modulo(monkeypatch):
    conn = MagicMock(spec=Connection)
    cola = MagicMock()
    monkeypatch.setattr(c, "fecha_contable", lambda _: HOY)
    monkeypatch.setattr(c.general, "definicion", lambda *_: {"Modulo": "Cuentas"})
    respuesta = _cliente(conn, cola).put(
        "/creditos/parametros-politica/PLAZO",
        json={"valor": "30", "vigenciaDesde": str(MANANA)},
    )
    assert respuesta.status_code == 404
    cola.solicitar.assert_not_called()


@pytest.mark.parametrize("fecha_corte", [HOY, MANANA])
def test_aprobacion_politica_usa_fecha_contable_y_revalida_antes_de_aplicar(
    monkeypatch, fecha_corte
):
    conn = MagicMock(spec=Connection)
    anterior = {
        "Estado": "A",
        "IdAgencia": None,
        "Valor": "0.100000",
        "VigenciaDesde": date(2026, 11, 1),
        "VigenciaHasta": None,
    }
    definicion = {
        "Modulo": "Creditos",
        "Clave": "CRE_TASA_MAXIMA_CO",
        "EsSensible": True,
        "TipoDato": "Decimal",
        "Estado": "A",
    }
    monkeypatch.setattr(c, "fecha_contable", lambda _: fecha_corte)
    monkeypatch.setattr(c.general, "definicion", lambda *_, **__: definicion)
    monkeypatch.setattr(c.general, "historial", lambda *_: [anterior])
    programar = MagicMock()
    monkeypatch.setattr(c.general, "programar", programar)
    objetivo = Objetivo("Parametro", definicion["Clave"], None)
    datos = {"valor": "16.123456", "vigenciaDesde": HOY.isoformat()}
    handler = Parametro()
    if fecha_corte == MANANA:
        for accion in (
            lambda: handler.preparar(conn, objetivo, datos, HOY),
            lambda: handler.aplicar(conn, objetivo, datos, "user_prueba", 4),
        ):
            with pytest.raises(HTTPException) as error:
                accion()
            assert _error(error.value) == "VIGENCIA_PASADA"
        programar.assert_not_called()
    else:
        plan = handler.preparar(conn, objetivo, datos, MANANA)
        assert plan.antes["valores"][0]["valor"] == anterior["Valor"]
        handler.aplicar(conn, objetivo, plan.contenido, "user_prueba", 4)
        programar.assert_called_once_with(
            conn,
            objetivo.id,
            "16.123456",
            HOY,
            agencia=None,
            actor="user_prueba",
            solicitud=4,
        )


def test_rubros_distingue_configuracion_vacia_y_herencia():
    conn = MagicMock(spec=Connection)
    conn.execute.side_effect = [
        _resultado(),
        _resultado({"version": 21, "posicion": None}),
        _resultado({"version": 21, "posicion": "0", "codigo": "SEGURO"}),
    ]
    assert repository.rubros_configurados(conn, "seguros", 7, HOY) is None
    assert repository.rubros_configurados(conn, "seguros", 7, HOY) == []
    rubros = repository.rubros_configurados(conn, "seguros", 7, HOY)
    assert rubros is not None
    assert rubros[0]["id"] == 2101


@pytest.mark.parametrize(
    ("disponibilidad", "codigo"),
    [
        ("tipo", None),
        ("ausente", "TASA_MAXIMA_NO_CONFIGURADA"),
        ("error", "PARAMETROS_NO_DISPONIBLES"),
    ],
)
def test_tope_heredado_solo_se_usa_si_no_hay_tope_del_segmento(
    monkeypatch, disponibilidad, codigo
):
    conn = MagicMock(spec=Connection)
    consultas = []

    def valor(_conn, clave, fecha):
        assert fecha == HOY
        consultas.append(clave)
        if disponibilidad == "error":
            raise HTTPException(503, {"code": "PARAMETROS_NO_DISPONIBLES"})
        if clave.endswith("CONSUMO") and disponibilidad == "tipo":
            return 16
        raise HTTPException(404)

    monkeypatch.setattr(c.general, "valor", valor)
    tasas = [Tasa.model_validate(TASA)]
    if codigo is None:
        c.validar_tasas(conn, TIPO, tasas, HOY)
    else:
        with pytest.raises(HTTPException) as error:
            c.validar_tasas(conn, TIPO, tasas, HOY)
        assert _error(error.value) == codigo
    assert consultas == (
        ["CRE_TASA_MAXIMA_CO"]
        if disponibilidad == "error"
        else ["CRE_TASA_MAXIMA_CO", "CRE_TASA_MAXIMA_CONSUMO"]
    )


@pytest.mark.parametrize(
    ("plazo", "sistema", "tope", "codigo"),
    [
        (12, "FRANCES", "16", None),
        (4, "FRANCES", "16", "PLAZO_SUPERA_MAXIMO"),
        (12, "ALEMAN", "16", "AMORTIZACION_NO_PERMITIDA"),
        (12, "FRANCES", "15.99", "TASA_SUPERA_TOPE"),
    ],
)
def test_simulacion_respeta_tasa_y_condiciones_aprobadas(
    monkeypatch, plazo, sistema, tope, codigo
):
    conn = MagicMock(spec=Connection)
    tasa = {
        "tasa_nominal_anual": Decimal("0.1600"),
        "plazo_minimo_meses": 1,
        "plazo_maximo_meses": 36,
        "configurada": True,
        "monto_minimo": Decimal(0),
        "monto_maximo": None,
    }

    def ejecutar(query, params: Any = None):
        sql = str(query)
        if "FROM Credito.fn_TasasConfiguradas" in sql:
            assert params == {"id": 7, "tipo": 3, "fecha": HOY, "producto": 0}
            return _resultado(tasa, {**tasa, "plazo_maximo_meses": 5})
        if "SELECT Filas FROM Credito.fn_ConfiguracionVigente" in sql:
            assert params["fecha"] == HOY
            filas = [CONDICIONES] if params["clase"] == "condiciones" else [TASA]
            return _resultado(scalar=json.dumps(filas))
        if "JOIN Credito.TipoCredito" in sql:
            return _resultado(TIPO)
        if "OUTER APPLY OPENJSON" in sql:
            if params["clase"] == "seguros":
                return _resultado({"version": 21, "posicion": None})
            return _resultado(
                {
                    "version": 22,
                    "posicion": "0",
                    "tipo_calculo": "Porcentaje",
                    "valor": Decimal("0.5"),
                }
            )
        if "SubProductoCalendario" in sql:
            return _resultado(scalar=None)
        raise AssertionError(f"Consulta inesperada: {sql}")

    conn.execute.side_effect = ejecutar
    monkeypatch.setattr(c, "obtener_fecha_contable_actual", lambda _: {"fecha": HOY})
    monkeypatch.setattr(c.general, "valor", lambda *_: Decimal(tope))
    datos = SimulacionRequest.model_validate(
        {
            "idSubProducto": 7,
            "idTipoCredito": 3,
            "monto": 1000,
            "plazoMeses": plazo,
            "sistemaAmortizacion": sistema,
            "fechaPrimerVencimiento": "2026-12-01",
        }
    )
    if codigo:
        with pytest.raises(HTTPException) as error:
            service.simular(conn, datos)
        assert _error(error.value) == codigo
    else:
        plan = service.simular(conn, datos)
        assert len(plan.plan) == 12
        assert plan.tasa_nominal_anual == Decimal("0.1600")
        assert plan.total_impuestos == Decimal("5.00")
        assert plan.total_seguros == 0


def test_si_falta_configuracion_de_tasa_sigue_vigente_el_vinculo_previo():
    conn = MagicMock(spec=Connection)
    heredada = {"tasa_nominal_anual": Decimal("0.15")}
    conn.execute.side_effect = [_resultado(), _resultado(heredada)]
    assert repository.tasas_vigentes(conn, 3, HOY, None, 7) == [heredada]
    assert conn.execute.call_args.args[1]["id_sub"] == 7


def test_consulta_configuracion_sin_base_general(monkeypatch):
    conn = MagicMock(spec=Connection)
    conn.execute.side_effect = [_resultado(TIPO), _resultado(), _resultado()]
    monkeypatch.setattr(c, "obtener_fecha_contable_actual", lambda _: {"fecha": HOY})
    respuesta = _cliente(conn).get(
        "/creditos/configuracion/recargos?alcance=3&fecha=2026-11-15"
    )
    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json() == {
        "fechaConsulta": "2026-11-15",
        "versiones": [],
        "baseHeredada": None,
        "basePorConfirmar": False,
    }


def test_seguros_permite_el_mismo_codigo_en_rangos_disjuntos():
    filas = [
        {**RUBRO, "tipoCalculo": "Fijo", "montoHasta": "1000.00"},
        {**RUBRO, "tipoCalculo": "Fijo", "montoDesde": "1000.01"},
    ]
    assert len(c.validar_filas("seguros", filas)) == 2
    filas[1]["montoDesde"] = "1000.00"
    with pytest.raises(HTTPException) as error:
        c.validar_filas("seguros", filas)
    assert error.value.status_code == 422
    assert "RANGOS_SOLAPADOS" in str(error.value.detail)
