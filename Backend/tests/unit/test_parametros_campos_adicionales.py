from dataclasses import replace
from decimal import Decimal

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.modules.parametros.campos_adicionales import (
    Campo,
    validar_guardado,
    valores_visibles,
)
from app.modules.parametros.campos_definicion_api import NuevaDefinicionCampo
from app.modules.parametros.campos_valores import CamposEntrada

ADMIN = frozenset({"ADMIN"})
LECTOR = frozenset({"ASESOR"})
CAMPO = Campo("registro", "TEXTO", True, ADMIN | LECTOR, ADMIN, longitud_maxima=4)
PRIVADO = replace(CAMPO, clave="dato_privado", roles_lectura=ADMIN)


def test_oculta_campos_sin_visibilidad_y_rechaza_escritura_sin_permiso():
    datos = {"registro": "AB", "dato_privado": "CD"}
    assert valores_visibles([PRIVADO, CAMPO], LECTOR, datos) == {"registro": "AB"}
    assert valores_visibles([PRIVADO, CAMPO], frozenset(), datos) == {}
    with pytest.raises(HTTPException, match="CAMPO_NO_HABILITADO"):
        validar_guardado([PRIVADO, CAMPO], LECTOR, {"registro": "XY"}, datos)
    with pytest.raises(HTTPException, match="CAMPO_NO_HABILITADO"):
        validar_guardado([CAMPO], ADMIN, {"no_configurado": "XY"}, datos)


def test_obligatorio_respeta_visibilidad_y_distingue_omision_de_borrado():
    assert validar_guardado([PRIVADO], LECTOR, {}, {}) == {}
    with pytest.raises(HTTPException, match="CAMPO_ADICIONAL_REQUERIDO"):
        validar_guardado([CAMPO], ADMIN, {}, {})
    assert validar_guardado([CAMPO], ADMIN, {}, {"registro": "AB"}) == {}
    with pytest.raises(HTTPException, match="CAMPO_ADICIONAL_REQUERIDO"):
        validar_guardado([CAMPO], ADMIN, {"registro": None}, {"registro": "AB"})
    opcional = replace(CAMPO, obligatorio=False)
    assert validar_guardado(
        [opcional], ADMIN, {"registro": None}, {"registro": "AB"}
    ) == {"registro": None}


@pytest.mark.parametrize(
    ("tipo", "valor", "esperado"),
    [
        ("TEXTO", "  a  ", "a"),
        ("TEXTO", "😀😀", "😀😀"),
        ("DECIMAL", "12.3750", "12.375"),
        ("DECIMAL", "-0.00", "0"),
        ("ENTERO", -12, "-12"),
        ("FECHA", "2028-02-29", "2028-02-29"),
        ("BOOLEANO", False, "false"),
    ],
)
def test_valores_canonicos(tipo, valor, esperado):
    campo = replace(CAMPO, tipo=tipo)
    assert validar_guardado([campo], ADMIN, {"registro": valor}, {}) == {
        "registro": esperado
    }


@pytest.mark.parametrize(
    ("tipo", "valor"),
    [
        ("TEXTO", "😀😀😀"),
        ("TEXTO", "a\tb"),
        ("TEXTO", 10),
        ("TEXTO", "\ud800"),
        ("BOOLEANO", "true"),
        ("ENTERO", True),
        ("ENTERO", "1.0"),
        ("DECIMAL", "1e-2"),
        ("DECIMAL", "1.23456"),
        ("DECIMAL", "0" * 10_000),
        ("FECHA", "2027-02-29"),
        ("FECHA", "20261228"),
    ],
)
def test_rechaza_tipos_longitudes_y_formatos_invalidos(tipo, valor):
    campo = replace(CAMPO, tipo=tipo)
    with pytest.raises(HTTPException, match="VALOR_ADICIONAL_INVALIDO"):
        validar_guardado([campo], ADMIN, {"registro": valor}, {})


def test_limites_numericos_son_inclusivos_y_no_redondean():
    campo = replace(
        CAMPO, tipo="DECIMAL", minimo=Decimal("-1.25"), maximo=Decimal("0.3125")
    )
    for valor in ("-1.25", "0.3125"):
        assert validar_guardado([campo], ADMIN, {"registro": valor}, {}) == {
            "registro": valor
        }
    for valor in ("-1.2501", "0.3126"):
        with pytest.raises(HTTPException, match="VALOR_ADICIONAL_INVALIDO"):
            validar_guardado([campo], ADMIN, {"registro": valor}, {})


@pytest.mark.parametrize("valor", ["1.0", "1e0", "1.5"])
def test_el_json_no_convierte_decimales_en_enteros_o_booleanos(valor):
    with pytest.raises(ValidationError):
        CamposEntrada.model_validate_json('{"valores":{"registro":' + valor + "}}")


def test_el_json_conserva_los_tipos_aceptados_por_la_validacion_del_campo():
    entrada = CamposEntrada.model_validate_json(
        '{"valores":{"texto":"01","entero":1,"booleano":true,"opcional":null}}'
    ).valores
    assert entrada == {"texto": "01", "entero": 1, "booleano": True, "opcional": None}
    assert type(entrada["entero"]) is int
    assert type(entrada["booleano"]) is bool


@pytest.mark.parametrize(
    "alteracion",
    [
        {"idEntidad": 42},
        {"patron": "(a+)+"},
        {"esPersonal": True},
        {"esPersonal": False, "finalidad": "Aplicación"},
        {"roles": [{"rol": "ADMIN"}, {"rol": "ADMIN", "puedeEditar": True}]},
        {"obligatorio": True, "roles": [{"rol": "ASESOR"}]},
        {"tipo": "ENTERO", "minimo": "0.5000"},
        {"tipo": "DECIMAL", "minimo": "3.0", "maximo": "2.0"},
        {"etiqueta": "   "},
    ],
)
def test_definicion_rechaza_reglas_no_admitidas(alteracion):
    configuracion = {
        "clave": "campo",
        "etiqueta": "Campo",
        "tipo": "TEXTO",
        "esPersonal": False,
        "roles": [{"rol": "ADMIN", "puedeEditar": True}],
    }
    with pytest.raises(ValidationError):
        NuevaDefinicionCampo.model_validate({**configuracion, **alteracion})
