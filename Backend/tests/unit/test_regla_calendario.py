"""Regla de días y vencimientos por subproducto (PAR-I03, #867)."""

from datetime import date, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import Connection

from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.registro import Objetivo
from app.modules.parametros.calendario import (
    REGLA_BASE,
    ConteoMeses,
    Desplazamiento,
    Regla,
)
from app.modules.productos import regla_calendario as r
from app.modules.productos import regla_calendario_api as api
from app.modules.productos import repository as repo

HOY = date(2026, 12, 28)
OBJETIVO = Objetivo("SubProductoCalendario", "7", None)
SIGUIENTE = {
    "vigenciaDesde": "2027-01-04",
    "desplazamiento": "SIGUIENTE",
    "baseDias": 360,
    "conteoMeses": "COMPLETOS",
}


def codigo(error: HTTPException) -> str:
    detalle = error.detail
    assert isinstance(detalle, dict)
    return str(dict(detalle)["code"])


def fila(id_: int, desde: date, revision: int = 1, **cambios: Any) -> dict[str, Any]:
    return {
        "id_regla": id_,
        "vigencia_desde": desde,
        "revision": revision,
        "desplazamiento": "SIGUIENTE",
        "base_dias": 360,
        "conteo_meses": "COMPLETOS",
        "id_solicitud": 90 + id_,
        "fecha_creacion": datetime(2026, 12, 28, 15, 0),
        **cambios,
    }


class Base:
    """Lo que la regla lee y escribe en la base de la cooperativa."""

    def __init__(self, tipo: str = "Credito", instalada: bool = True) -> None:
        self.tipo = tipo
        self.instalada = instalada
        self.filas: list[dict[str, Any]] = []
        self.altas: list[dict[str, Any]] = []
        self.conn = MagicMock(spec=Connection)
        self.conn.execute.side_effect = self._ejecutar

    def _ejecutar(self, consulta: Any, params: dict[str, Any] | None = None) -> Any:
        sql, resultado = str(consulta), MagicMock()
        if "OBJECT_ID" in sql:
            resultado.scalar.return_value = 1 if self.instalada else None
        elif "INSERT ProductosFinancieros.SubProductoCalendario" in sql:
            assert params is not None
            self.altas.append(params)
        elif "TOP (1) Desplazamiento" in sql:
            assert params is not None
            vigentes = [f for f in self.filas if f["vigencia_desde"] <= params["fecha"]]
            vigentes.sort(key=lambda f: (f["vigencia_desde"], f["revision"]))
            resultado.mappings.return_value.first.return_value = (
                vigentes[-1] if vigentes else None
            )
        elif "FROM ProductosFinancieros.SubProductoCalendario" in sql:
            resultado.mappings.return_value = list(self.filas)
        else:
            raise AssertionError(f"Consulta inesperada: {sql}")
        return resultado


@pytest.fixture
def base(monkeypatch: pytest.MonkeyPatch) -> Base:
    base = Base()
    monkeypatch.setattr(
        r.programacion,
        "subproducto",
        lambda _c, id_sub, **_k: {
            "IdSubProducto": id_sub,
            "NombreSubProducto": "Consumo",
            "NombreProducto": "Crédito de consumo",
            "TipoProducto": base.tipo,
        },
    )
    monkeypatch.setattr(r, "fecha_contable_vigente", lambda _c: HOY)
    monkeypatch.setattr(r.parametros, "hoy", lambda: HOY)
    monkeypatch.setattr(api, "hoy", lambda: HOY)
    return base


def preparar(base: Base, **cambios: Any) -> Any:
    return r.ProgramadorCalendario().preparar(
        base.conn, OBJETIVO, {**SIGUIENTE, **cambios}, HOY
    )


# ---------------------------------------------------------------------------
# Lectura de la regla que rige
# ---------------------------------------------------------------------------


def test_sin_la_tabla_o_sin_filas_rige_la_regla_de_siempre():
    for base in (Base(instalada=False), Base()):
        assert repo.regla_calendario_vigente(base.conn, 7, HOY) == REGLA_BASE


def test_rige_la_ultima_fecha_iniciada_y_su_ultima_revision():
    base = Base()
    base.filas = [
        fila(1, date(2026, 12, 1)),
        fila(2, date(2026, 12, 20)),
        fila(3, date(2026, 12, 20), 2, conteo_meses="REALES"),
        fila(4, date(2027, 1, 4), desplazamiento="ANTERIOR"),
    ]
    assert repo.regla_calendario_vigente(base.conn, 7, HOY) == Regla(
        Desplazamiento.SIGUIENTE, 360, ConteoMeses.REALES
    )
    assert repo.regla_calendario_vigente(base.conn, 7, date(2026, 11, 30)) == REGLA_BASE


def test_producto_con_reglas_solo_se_consulta_si_existe_la_tabla():
    conn = MagicMock(spec=Connection)
    conn.execute.return_value.scalar.return_value = None
    assert repo.tiene_reglas_calendario(conn, 2) is False
    assert conn.execute.call_count == 1


# ---------------------------------------------------------------------------
# Propuesta y aplicación por la cola de aprobaciones
# ---------------------------------------------------------------------------


def test_la_operacion_esta_registrada_y_pide_segunda_persona():
    operacion = registro_inicial().obtener(r.CODIGO, r.TIPO_OBJETIVO)
    assert operacion.tabla_auditada == r.TABLA
    assert operacion.solicitud_directa is False


def test_la_propuesta_muestra_la_regla_anterior_y_la_nueva(base):
    plan = preparar(base)
    comunes = {
        "subproducto": "Consumo",
        "producto": "Crédito de consumo",
        "vigenciaDesde": "2027-01-04",
        "baseDias": 360,
        "conteoMeses": "COMPLETOS",
    }
    assert plan.antes == {**comunes, "desplazamiento": "NINGUNO"}
    assert plan.despues == {**comunes, "desplazamiento": "SIGUIENTE"}
    assert plan.contenido == SIGUIENTE
    assert base.altas == []


@pytest.mark.parametrize(
    ("tipo", "cambios", "esperado"),
    [
        ("Credito", {"baseDias": 365}, "BASE_NO_PERMITIDA"),
        ("Cuenta", {}, "REGLA_NO_APLICA"),
        (
            "Cuenta",
            {"desplazamiento": "NINGUNO", "conteoMeses": "REALES"},
            "REGLA_NO_APLICA",
        ),
        ("Tarjeta", {}, "PRODUCTO_SIN_CALENDARIO"),
        ("Inversion", {}, "PRODUCTO_SIN_CALENDARIO"),
        ("Credito", {"vigenciaDesde": "2026-12-27"}, "VIGENCIA_PASADA"),
        ("Credito", {"desplazamiento": "NINGUNO"}, "SIN_CAMBIOS"),
        ("Credito", {"desplazamiento": "OTRO"}, "CONTENIDO_INVALIDO"),
        ("Credito", {"baseDias": 366}, "CONTENIDO_INVALIDO"),
        ("Credito", {"aprobado": True}, "CONTENIDO_INVALIDO"),
    ],
)
def test_rechaza_lo_que_el_calculo_no_sabe_aplicar(base, tipo, cambios, esperado):
    base.tipo = tipo
    with pytest.raises(HTTPException) as error:
        preparar(base, **cambios)
    assert error.value.status_code == 422
    assert codigo(error.value) == esperado


def test_en_cuentas_se_elige_la_base_de_365(base):
    base.tipo = "Cuenta"
    plan = preparar(base, desplazamiento="NINGUNO", baseDias=365)
    assert (plan.antes["baseDias"], plan.despues["baseDias"]) == (360, 365)


def test_no_rige_antes_de_la_fecha_contable_en_curso(base, monkeypatch):
    monkeypatch.setattr(r, "fecha_contable_vigente", lambda _c: date(2027, 1, 5))
    with pytest.raises(HTTPException) as error:
        preparar(base)
    assert codigo(error.value) == "VIGENCIA_PASADA"


def test_sin_la_migracion_responde_no_disponible(base):
    base.instalada = False
    with pytest.raises(HTTPException) as error:
        preparar(base)
    assert error.value.status_code == 503
    assert codigo(error.value) == "REGLAS_CALENDARIO_NO_DISPONIBLES"


@pytest.mark.parametrize(
    "objetivo",
    [
        Objetivo("SubProducto", "7", None),
        Objetivo("SubProductoCalendario", "7", "001"),
        Objetivo("SubProductoCalendario", "0", None),
        Objetivo("SubProductoCalendario", "2147483648", None),
        Objetivo("SubProductoCalendario", "٧", None),
        Objetivo("SubProductoCalendario", "7;DROP", None),
    ],
)
def test_el_objetivo_es_un_subproducto_de_la_institucion(base, objetivo):
    with pytest.raises(HTTPException) as error:
        r.ProgramadorCalendario().preparar(base.conn, objetivo, SIGUIENTE, HOY)
    assert codigo(error.value) == "OBJETIVO_INVALIDO"
    base.conn.execute.assert_not_called()


def test_la_version_cambia_si_otra_solicitud_agrego_una_regla(base):
    programador = r.ProgramadorCalendario()
    inicial = programador.version(base.conn, OBJETIVO)
    assert programador.version(base.conn, OBJETIVO) == inicial
    base.filas = [fila(1, date(2027, 1, 4))]
    assert programador.version(base.conn, OBJETIVO) != inicial


def test_aplicar_agrega_una_fila_con_su_solicitud(base):
    r.ProgramadorCalendario().aplicar(base.conn, OBJETIVO, SIGUIENTE, "EC0001", 55)
    assert base.altas == [
        {
            "sub": 7,
            "desplazamiento": "SIGUIENTE",
            "base_dias": 360,
            "conteo_meses": "COMPLETOS",
            "desde": date(2027, 1, 4),
            "solicitud": 55,
            "actor": "EC0001",
        }
    ]


def test_no_se_aplica_si_la_fecha_paso_mientras_esperaba(base, monkeypatch):
    monkeypatch.setattr(r.parametros, "hoy", lambda: date(2027, 1, 5))
    with pytest.raises(HTTPException) as error:
        r.ProgramadorCalendario().aplicar(base.conn, OBJETIVO, SIGUIENTE, "EC0001", 55)
    assert codigo(error.value) == "VIGENCIA_PASADA"
    assert base.altas == []


# ---------------------------------------------------------------------------
# Consulta y propuesta por la API
# ---------------------------------------------------------------------------


def test_la_consulta_distingue_el_estado_de_cada_regla(base, monkeypatch):
    base.filas = [
        fila(1, date(2026, 12, 1)),
        fila(2, date(2026, 12, 20)),
        fila(3, date(2026, 12, 20), 2, conteo_meses="REALES"),
        fila(4, date(2027, 1, 4), desplazamiento="ANTERIOR", id_solicitud=None),
    ]
    monkeypatch.setattr(
        api,
        "_solicitudes",
        lambda *_a: [
            {
                "IdSolicitud": 99,
                "Estado": "Pendiente",
                "NombreSolicitante": None,
                "IdInternoSolicitante": 4,
            },
            {
                "IdSolicitud": 93,
                "Estado": "Ejecutada",
                "NombreSolicitante": "Ana",
                "IdInternoSolicitante": 3,
            },
        ],
    )
    vista = api.leer(base.conn, 7, "org").model_dump(mode="json", by_alias=True)

    assert [(h["idRegla"], h["estado"]) for h in vista["historial"]] == [
        (4, "Programada"),
        (3, "Vigente"),
        (2, "Reemplazada"),
        (1, "Anterior"),
    ]
    assert vista["historial"][0]["responsable"] == "Registro previo"
    assert vista["historial"][1]["responsable"] == "Ana(3)"
    assert vista["vigente"] == {
        "desplazamiento": "SIGUIENTE",
        "baseDias": 360,
        "conteoMeses": "REALES",
    }
    assert vista["opciones"] == {
        "desplazamientos": ["NINGUNO", "SIGUIENTE", "ANTERIOR"],
        "basesDias": [360],
        "conteosMeses": ["COMPLETOS", "REALES"],
    }
    assert vista["solicitudPendiente"] == 99


def test_la_consulta_funciona_sin_reglas_ni_migracion(base, monkeypatch):
    base.instalada, base.tipo = False, "Tarjeta"
    monkeypatch.setattr(api, "_solicitudes", lambda *_a: [])
    vista = api.leer(base.conn, 7, "org").model_dump(mode="json", by_alias=True)
    assert vista == {
        "fechaConsulta": "2026-12-28",
        "vigente": {
            "desplazamiento": "NINGUNO",
            "baseDias": 360,
            "conteoMeses": "COMPLETOS",
        },
        "opciones": None,
        "historial": [],
        "solicitudPendiente": None,
    }


def test_proponer_envia_la_regla_a_la_cola(base, monkeypatch):
    cola = MagicMock()
    cola.solicitar.return_value = 55
    monkeypatch.setattr(api.apr, "contexto", lambda *_a: "contexto")
    respuesta = api.solicitar(
        7,
        r.ReglaCalendarioNueva.model_validate(SIGUIENTE),
        MagicMock(),
        MagicMock(),
        MagicMock(),
        SimpleNamespace(id=1),  # type: ignore[arg-type]
        cola,
    )
    assert respuesta.id_solicitud == 55
    assert cola.solicitar.call_args.args[1:] == (
        r.CODIGO,
        OBJETIVO,
        SIGUIENTE,
        HOY,
        "contexto",
    )
