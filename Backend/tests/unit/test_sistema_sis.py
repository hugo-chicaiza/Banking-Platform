"""E7-01: adaptador del canal SIS para procesos internos."""

from decimal import Decimal
from typing import cast
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.modules.transacciones import nucleo, sistema

VALIDA = {
    "CodigoMovimientoCaja": None,
    "CodigoProcesamiento": "210000",
    "CodigoTipoAsiento": "CAJA_DEPOSITO",
    "PrefijoComprobante": "SIS",
}


def conexion(fila: dict | None) -> Mock:
    conn = Mock()
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = fila
    return conn


def test_catalogo_valido() -> None:
    deps = sistema.DependenciasSistema(6, "ECU", "Deposito")
    deps.cargar(conexion(VALIDA))
    assert (deps.procesamiento, deps.evento, deps.prefijo) == (
        "210000",
        "CAJA_DEPOSITO",
        "SIS",
    )


@pytest.mark.parametrize(
    "fila",
    [
        None,
        {**VALIDA, "CodigoProcesamiento": "21000"},
        {**VALIDA, "CodigoProcesamiento": "ABCDEF"},
        {**VALIDA, "CodigoTipoAsiento": None},
        {**VALIDA, "PrefijoComprobante": None},
        {**VALIDA, "PrefijoComprobante": "S1S"},
    ],
)
def test_catalogo_incompleto_falla_cerrado(fila: dict | None) -> None:
    with pytest.raises(HTTPException) as error:
        sistema.DependenciasSistema(6, "ECU", "Deposito").cargar(conexion(fila))
    assert error.value.status_code == 503
    assert cast(dict, error.value.detail)["code"] == "CONFIGURACION_INCOMPLETA"


def test_catalogo_exige_canal_sis_sin_jornada() -> None:
    conn = conexion(VALIDA)
    sistema.DependenciasSistema(6, "ECU", "Deposito").cargar(conn)
    sql = str(conn.execute.call_args.args[0])
    assert "canal.CodigoCanal = :codigo" in sql
    assert "canal.RequiereJornadaCaja = 0" in sql
    assert "c.Permitido = 1" in sql
    parametros = conn.execute.call_args.args[1]
    assert (parametros["codigo"], parametros["sin_jornada"]) == ("SIS", 1)


@pytest.mark.parametrize(
    "previa",
    [
        {"TipoTransaccion": "Retiro", "IdCuenta": 10, "Monto": Decimal("5.00")},
        {"TipoTransaccion": "Deposito", "IdCuenta": 11, "Monto": Decimal("5.00")},
        {"TipoTransaccion": "Deposito", "IdCuenta": 10, "Monto": Decimal("5.01")},
    ],
)
def test_clave_reutilizada_con_otro_contenido(previa: dict) -> None:
    """La comparación de tipo, cuenta y monto es del núcleo, común a todos los canales."""
    with pytest.raises(HTTPException) as error:
        nucleo.validar_repeticion(previa, "Deposito", 10, Decimal("5.00"))
    assert error.value.status_code == 409
    nucleo.validar_repeticion(
        {"TipoTransaccion": "Deposito", "IdCuenta": 10, "Monto": Decimal("5.00")},
        "Deposito",
        10,
        Decimal("5.00"),
    )


def test_sin_cupos_ni_aprobacion_y_evento_propio() -> None:
    adaptador = sistema.AdaptadorSistema(
        sistema.DependenciasSistema(6, "ECU", "Deposito"), "E9", 10, Decimal("5.00")
    )
    assert adaptador.aplica_cupos is False
    assert adaptador.codigo_canal == "SIS"
    assert adaptador.evento("Deposito") == "TRX_OPERACION"
    assert "proceso=E9" in adaptador.detalle()


def test_usuario_de_sistema_no_es_una_persona() -> None:
    usuario = sistema.usuario_sistema("E9-11")
    assert usuario.id_usuario == "sistema:E9-11"
    assert usuario.roles == ("SISTEMA",) and usuario.permisos == ()
    assert usuario.id_organizacion is None


@pytest.mark.parametrize(
    ("clave", "monto"),
    [("", "1.00"), ("x" * 65, "1.00"), ("ok", "0"), ("ok", "-1"), ("ok", "1.001")],
)
def test_entradas_invalidas(clave: str, monto: str) -> None:
    with pytest.raises(ValueError):
        sistema.ejecutar_interna(
            Mock(),
            proceso="E9",
            clave=clave,
            tipo="Deposito",
            id_cuenta=10,
            monto=Decimal(monto),
            id_canal_sis=6,
            codigo_pais="ECU",
            id_usuario_sistema=7,
        )


def test_huella_depende_del_contenido() -> None:
    base = sistema.huella("E9", "Deposito", 10, Decimal("5.00"))
    assert base == sistema.huella("E9", "Deposito", 10, Decimal(5))
    assert base != sistema.huella("E9", "Deposito", 10, Decimal("5.01"))
    assert base != sistema.huella("E6", "Deposito", 10, Decimal("5.00"))
