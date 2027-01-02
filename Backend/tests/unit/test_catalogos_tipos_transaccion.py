"""PAR-I04 (#872): administración de los tipos de transacción propios."""

from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection

from app.core.database.db import cooperativa
from app.core.database.entidad import Entidad
from app.modules.catalogos import tipos_transaccion as tipos
from app.modules.parametros import campos_adicionales
from app.modules.seguridad.funciones_catalogo import funcion_api
from tests.sesion import simular_sesion, usuario_con_roles

_RUTA = "/api/v1/catalogos/tipos-transaccion-propios"
_NUEVO = {
    "codigo": "DEP_REMESA",
    "nombre": "Depósito de remesas",
    "tipoBase": "Deposito",
    "idCanales": [4],
    "idSubProductos": [12, 11],
}
_EDICION = {
    "nombre": "Depósito de remesas",
    "activo": True,
    "version": 3,
    "idCanales": [4],
    "idSubProductos": [11, 12],
}


class Base:
    """Responde cada sentencia del módulo y anota las escrituras."""

    def __init__(self) -> None:
        self.ocupado: set[Any] = set()
        self.tipo: dict[str, Any] | None = {
            "Codigo": "DEP_REMESA",
            "Nombre": "Depósito de remesas",
            "CodigoTipoBase": "Deposito",
            "Estado": "A",
            "Version": 3,
        }
        self.subproductos_activos = {11, 12}
        self.parametros: list[tuple[Any, Any]] = []
        self.conn = MagicMock(spec=Connection)
        self.conn.execute.side_effect = self._ejecutar

    def _ejecutar(self, sentencia: Any, parametros: Any = None) -> MagicMock:
        self.parametros.append((sentencia, parametros))
        filas: list[dict[str, Any]] = []
        if sentencia in (tipos._TIPO, tipos._TIPOS) and self.tipo:
            filas = [self.tipo]
        elif sentencia is tipos._CANALES_TIPO:
            filas = [{"Codigo": "DEP_REMESA", "IdCanal": 4}]
        elif sentencia is tipos._SUBPRODUCTOS_TIPO:
            filas = [{"Codigo": "DEP_REMESA", "IdSubProducto": i} for i in (11, 12)]
        elif sentencia is tipos._DISPONIBLES:
            filas = [
                {
                    "IdCanal": 4,
                    "CodigoCanal": "VENT",
                    "NombreCanal": "Ventanilla",
                    "CodigoTipo": "Deposito",
                }
            ]
        resultado = MagicMock()
        resultado.first.return_value = (1,) if sentencia in self.ocupado else None
        resultado.mappings.return_value.all.return_value = filas
        resultado.mappings.return_value.one_or_none.return_value = (
            filas[0] if filas else None
        )
        resultado.mappings.return_value.__iter__ = lambda _: iter(filas)
        if sentencia is tipos._SUBPRODUCTOS_VALIDOS:
            resultado.scalars.return_value = [
                i for i in parametros["ids"] if i in self.subproductos_activos
            ]
        return resultado

    def enviado(self, sentencia: Any) -> list[Any]:
        return [p for s, p in self.parametros if s is sentencia]


@pytest.fixture
def base() -> Base:
    return Base()


@pytest.fixture
def auditar(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    falso = MagicMock()
    falso.return_value.__exit__.return_value = False
    monkeypatch.setattr(tipos, "auditar", falso)
    monkeypatch.setattr(campos_adicionales, "actual", lambda: Entidad(41))
    return falso


def _cliente(base: Base, rol: str = "ADMIN") -> TestClient:
    app = FastAPI()
    app.include_router(tipos.router, prefix="/api/v1/catalogos")
    app.dependency_overrides[cooperativa] = lambda: base.conn
    simular_sesion(app, usuario_con_roles(rol))
    return TestClient(app)


def test_alta_guarda_reglas_y_audita(base: Base, auditar: MagicMock) -> None:
    r = _cliente(base).post(_RUTA, json=_NUEVO)
    assert r.status_code == 201, r.text
    esperado = {
        **_NUEVO,
        "activo": True,
        "version": 1,
        "idSubProductos": [11, 12],
    }
    assert r.json() == esperado
    assert base.enviado(tipos._INSERTAR) == [
        {
            "entidad": 41,
            "codigo": "DEP_REMESA",
            "nombre": "Depósito de remesas",
            "base": "Deposito",
        }
    ]
    assert [p["id"] for p in base.enviado(tipos._INSERTAR_CANAL)[0]] == [4]
    assert [p["id"] for p in base.enviado(tipos._INSERTAR_SUBPRODUCTO)[0]] == [11, 12]
    evento = auditar.return_value.__enter__.return_value
    evento.confirmar.assert_called_once_with(
        base.conn, cambios={"antes": None, "despues": esperado}
    )


@pytest.mark.parametrize(
    "cambio",
    [
        {"tipoBase": "Aporte_Certificado"},
        {"tipoBase": "Transferencia_Enviada"},
        {"codigo": "a b"},
        {"codigo": "x" * 31},
        {"nombre": "=SUMA(1)"},
        {"nombre": " "},
        {"idCanales": []},
        {"idCanales": [4, 4]},
        {"idSubProductos": [0]},
        {"naturaleza": "D"},
    ],
)
def test_alta_invalida_no_consulta(
    base: Base, auditar: MagicMock, cambio: dict[str, Any]
) -> None:
    assert _cliente(base).post(_RUTA, json={**_NUEVO, **cambio}).status_code == 422
    base.conn.execute.assert_not_called()


@pytest.mark.parametrize("sentencia", ["_CODIGO_OCUPADO", "_NOMBRE_OCUPADO"])
def test_codigo_o_nombre_ocupado(
    base: Base, auditar: MagicMock, sentencia: str
) -> None:
    base.ocupado = {getattr(tipos, sentencia)}
    r = _cliente(base).post(_RUTA, json=_NUEVO)
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "TIPO_PROPIO_DUPLICADO")
    assert not base.enviado(tipos._INSERTAR)


@pytest.mark.parametrize(
    ("cambio", "codigo"),
    [
        ({"idCanales": [4, 9]}, "CANAL_NO_ADMITE_TIPO_PROPIO"),
        # El canal existe, pero no permite ese tipo base.
        ({"tipoBase": "Retiro"}, "CANAL_NO_ADMITE_TIPO_PROPIO"),
        ({"idSubProductos": [11, 99]}, "SUBPRODUCTO_NO_DISPONIBLE"),
    ],
)
def test_reglas_que_la_cooperativa_no_puede_usar(
    base: Base, auditar: MagicMock, cambio: dict[str, Any], codigo: str
) -> None:
    r = _cliente(base).post(_RUTA, json={**_NUEVO, **cambio})
    assert (r.status_code, r.json()["detail"]["code"]) == (422, codigo)
    assert not base.enviado(tipos._INSERTAR)


def test_edicion_audita_anterior_y_nuevo(base: Base, auditar: MagicMock) -> None:
    # El subproducto 12 se dio de baja después: no impide editar lo demás.
    base.subproductos_activos = {11}
    r = _cliente(base).put(f"{_RUTA}/dep_remesa", json={**_EDICION, "activo": False})
    assert r.status_code == 200, r.text
    assert (r.json()["activo"], r.json()["version"]) == (False, 4)
    assert r.json()["codigo"] == "DEP_REMESA"
    assert base.enviado(tipos._ACTUALIZAR)[0]["estado"] == "I"
    cambios = auditar.return_value.__enter__.return_value.confirmar.call_args.kwargs[
        "cambios"
    ]
    assert (cambios["antes"]["activo"], cambios["despues"]["activo"]) == (True, False)
    assert (cambios["antes"]["version"], cambios["despues"]["version"]) == (3, 4)


def test_edicion_sin_cambios_no_escribe(base: Base, auditar: MagicMock) -> None:
    r = _cliente(base).put(f"{_RUTA}/DEP_REMESA", json=_EDICION)
    assert (r.status_code, r.json()["version"]) == (200, 3)
    assert not base.enviado(tipos._ACTUALIZAR)
    auditar.return_value.__enter__.return_value.confirmar.assert_not_called()


def test_edicion_desactualizada_o_inexistente(base: Base, auditar: MagicMock) -> None:
    cliente = _cliente(base)
    vieja = cliente.put(f"{_RUTA}/DEP_REMESA", json={**_EDICION, "version": 2})
    assert (vieja.status_code, vieja.json()["detail"]["code"]) == (
        409,
        "VERSION_DESACTUALIZADA",
    )
    base.tipo = None
    assert cliente.put(f"{_RUTA}/OTRO", json=_EDICION).status_code == 404
    assert not base.enviado(tipos._ACTUALIZAR)
    # El tipo base no se cambia: las transacciones hechas dependen de él.
    con_base = cliente.put(
        f"{_RUTA}/DEP_REMESA", json={**_EDICION, "tipoBase": "Retiro"}
    )
    assert con_base.status_code == 422


def test_lectura_y_permisos(base: Base, auditar: MagicMock) -> None:
    r = _cliente(base, "ASESOR").get(_RUTA)
    assert r.status_code == 200, r.text
    assert r.headers["Cache-Control"] == "no-store"
    assert r.json()["tipos"][0]["idSubProductos"] == [11, 12]
    assert r.json()["canalesDisponibles"] == [
        {
            "idCanal": 4,
            "codigo": "VENT",
            "nombre": "Ventanilla",
            "tiposBase": ["Deposito"],
        }
    ]
    assert all(
        p["entidad"] == 41 for s, p in base.parametros if s is not tipos._DISPONIBLES
    )
    assert _cliente(base, "ASESOR").post(_RUTA, json=_NUEVO).status_code == 403
    assert _cliente(base, "CAJERO").get(_RUTA).status_code == 403
    assert funcion_api("GET", _RUTA) == "catalogos.consultar"
    assert funcion_api("POST", _RUTA) == "catalogos.crear"
    assert funcion_api("PUT", f"{_RUTA}/DEP_REMESA") == "catalogos.editar"
