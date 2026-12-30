import pytest
from fastapi import HTTPException
from pydantic import TypeAdapter, ValidationError

from app.core.api import validaciones as v
from app.modules.auth.schemas import NombreNuevo, UsuarioCreate
from app.modules.clientes.schemas import CambiosSensibles, ClienteBusqueda


@pytest.mark.parametrize(
    "correo",
    ["ana.perez@example.com", "a1@sub-dominio.example.org", "o'neil+x@example.org"],
)
def test_correo_valido(correo):
    assert v.es_correo(correo)


@pytest.mark.parametrize(
    "correo",
    [
        "a@b.c",
        "a@example.com",
        "ab@b.c",
        ".ab@example.com",
        "ab.@example.com",
        "a..b@example.com",
        "ab@example..com",
        "ab@-example.com",
        "ab@example.c0m",
        "ab@localhost",
        "m***@example.com",
    ],
)
def test_correo_invalido(correo):
    assert not v.es_correo(correo)


@pytest.mark.parametrize(
    "nombre", ["Al", "María José", "Ñu", "O'Brien", "Pérez-Gil", "Ma. Ana"]
)
def test_nombre_valido(nombre):
    assert v.es_nombre(nombre)


@pytest.mark.parametrize("nombre", ["A", "A.", " - ", "Ana2", "Ana_", "Ana!"])
def test_nombre_invalido(nombre):
    assert not v.es_nombre(nombre)


def test_razon_social_admite_numeros_y_signos():
    assert v.es_razon_social("29 de Octubre & Cía.")
    assert not v.es_razon_social("A.")


def test_mensaje_claro_y_lo_guardado_se_relee():
    tipo = TypeAdapter(NombreNuevo)
    with pytest.raises(ValidationError) as error:
        tipo.validate_python("A")
    assert error.value.errors()[0]["msg"] == v.MENSAJE_NOMBRE
    assert tipo.validate_python("A", context=v.ALMACENADO) == "A"
    alta = {
        "username": "usuario1",
        "nombres": "A",
        "apellidos": "B",
        "email": "a@b.c",
        "cedula": "1710034065",
        "idAgencia": "001",
        "rol": "ADMIN",
    }
    with pytest.raises(ValidationError):
        UsuarioCreate.model_validate(alta)
    assert UsuarioCreate.model_validate(alta, context=v.ALMACENADO).nombres == "A"


def test_busqueda_y_cambios_congelados_no_se_endurecen():
    assert ClienteBusqueda(email="a@b.co").email == "a@b.co"
    assert CambiosSensibles(nombres="A", email="a@b.co").nombres == "A"


def test_edicion_revisa_solo_lo_que_cambia():
    v.exigir({"telefono": "1", "nombres": None}, nombres=v.DE_NOMBRE)
    with pytest.raises(HTTPException) as error:
        v.exigir({"nombres": "A"}, nombres=v.DE_NOMBRE)
    assert error.value.status_code == 422


@pytest.mark.parametrize(
    "nombre",
    ["Nguyễn", "Mª José", "O‘Brien", "Oʼbrien", "D´Ángelo", "Ana\u00a0María"],
)
def test_nombres_legitimos(nombre):
    assert v.es_nombre(nombre)


@pytest.mark.parametrize(
    "invisible", ["\x00", "\x1c", "\x85", "\u200b", "\u200e", "\ufeff"]
)
def test_los_caracteres_invisibles_se_rechazan(invisible):
    assert not v.es_nombre(f"Ana{invisible}")
    assert not v.es_razon_social(f"Comercial{invisible}")
    assert not v.es_correo(f"an{invisible}a@example.com")


def test_el_representante_admite_coma():
    assert v.es_representante("Pérez Gil, Juan")
    assert not v.es_nombre("Pérez Gil, Juan")
    assert not v.es_representante(",,")


@pytest.mark.parametrize(
    "correo", ["josé@example.com", "ab/c@example.com", "ab#c@example.com"]
)
def test_correos_con_caracteres_poco_comunes(correo):
    assert v.es_correo(correo)
