"""ORG-01 (POST) y ORG-02 (PATCH) de agencias, sin BD.

El repositorio se reemplaza por un almacén en memoria que imita las restricciones reales
de Organizacion.Agencia (PK, UQ_Agencia_Codigo,
UX_Agencia_UnaMatriz, FK a Catalogo.Ciudad).
"""

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import DBAPIError

from app.core.database.db import cooperativa
from app.core.security import audit
from app.modules.aprobaciones import router as aprobaciones
from app.modules.aprobaciones.contratos import SolicitudAceptada
from app.modules.aprobaciones.identidad import Actor
from app.modules.organizacion import bovedas_agencia, service
from app.modules.organizacion import repository as repo
from app.modules.organizacion import router as organizacion_router
from app.modules.organizacion.router import router
from tests.sesion import ID_AUDITORIA, USUARIO, simular_sesion, usuario_con_roles


def _codigo_json(respuesta: Any) -> str:
    return str(respuesta.json()["code"])


def _codigo(exc: Any) -> str:
    detalle: Any = exc.detail
    return str(detalle["code"])


BASE = "https://testserver/api/v1/agencias"
CREADA = datetime(2026, 11, 12, 9, 0)


def _fila(
    id_agencia: str, codigo: str, tipo: str = "Sucursal", **otros: Any
) -> dict[str, Any]:
    return {
        "IdAgencia": id_agencia,
        "Codigo": codigo,
        "TipoAgencia": tipo,
        "Estado": "A",
        "IdCiudad": 1,
        "Telefono": None,
        "Direccion": None,
        "FechaCreacion": CREADA,
        **otros,
    }


@dataclass
class BdFalsa:
    agencias: dict[str, dict[str, Any]] = field(default_factory=dict)
    ciudades: set[int] = field(default_factory=lambda: {1, 2})
    activas: dict[str, list[str]] = field(default_factory=dict)
    actualizaciones: list[dict[str, Any]] = field(default_factory=list)
    error_en_escritura: Exception | None = None
    siguiente_id: int = 5
    con_cajeros: set[str] = field(default_factory=set)
    cortes: int = 0

    def leer(self, _conn: Any, id_agencia: str, *, bloquear: bool = False) -> Any:
        fila = self.agencias.get(id_agencia)
        if fila is None:
            return None
        return dict(fila)

    def ciudad(self, _conn: Any, id_ciudad: int) -> bool:
        return id_ciudad in self.ciudades

    def conflictos(
        self,
        _conn: Any,
        *,
        id_agencia: str | None,
        codigo: Any,
        matriz: bool,
    ) -> set[str]:
        otras = [a for k, a in self.agencias.items() if k != id_agencia]
        resultado = set()
        if codigo is not None and any(a["Codigo"] == codigo for a in otras):
            resultado.add("Codigo")
        if matriz and any(a["TipoAgencia"] == "Matriz" for a in otras):
            resultado.add("Matriz")
        return resultado

    def insertar(self, _conn: Any, datos: dict[str, Any]) -> str:
        if self.error_en_escritura is not None:
            raise self.error_en_escritura
        id_agencia = f"{self.siguiente_id:03d}"
        self.siguiente_id += 1
        self.agencias[id_agencia] = _fila(
            id_agencia,
            datos["codigo"],
            datos["tipo_agencia"],
            Estado="I",
            IdCiudad=datos["id_ciudad"],
            Telefono=datos["telefono"],
            Direccion=datos["direccion"],
        )
        return id_agencia

    def actualizar(self, _conn: Any, id_agencia: str, cambios: dict[str, Any]) -> int:
        if self.error_en_escritura is not None:
            raise self.error_en_escritura
        self.actualizaciones.append(cambios)
        fila = self.agencias.get(id_agencia)
        if fila is None:
            return 0
        for campo, valor in cambios.items():
            fila[repo.COLUMNAS_EDITABLES[campo]] = valor
        return 1

    def dependencias(self, _conn: Any, id_agencia: str) -> list[str]:
        return list(self.activas.get(id_agencia, []))

    def corte(self, _conn: Any) -> None:
        self.cortes += 1

    def cajeros(self, id_agencia: str) -> bool:
        return id_agencia in self.con_cajeros


@pytest.fixture
def bd(monkeypatch: pytest.MonkeyPatch) -> BdFalsa:
    falsa = BdFalsa(
        agencias={
            "001": _fila("001", "MTZ-UIO", "Matriz"),
            "002": _fila("002", "SUC-SGQ"),
            "003": _fila(
                "003",
                "SUC-GYE",
                Estado="I",
                ResolucionApertura="CA-2026-01",
                PermisoFuncionamiento="SEPS-2026-01",
            ),
            "004": _fila("004", "SUC-CUE", Estado="C"),
        }
    )
    monkeypatch.setattr(repo, "obtener_agencia", falsa.leer)
    monkeypatch.setattr(repo, "existe_ciudad", falsa.ciudad)
    monkeypatch.setattr(repo, "conflictos_de_unicidad", falsa.conflictos)
    monkeypatch.setattr(repo, "insertar_agencia", falsa.insertar)
    monkeypatch.setattr(repo, "actualizar_agencia", falsa.actualizar)
    monkeypatch.setattr(repo, "dependencias_activas", falsa.dependencias)
    monkeypatch.setattr(repo, "bloquear_corte_asignaciones", falsa.corte)
    monkeypatch.setattr(service, "_cajeros_vigentes", falsa.cajeros)
    monkeypatch.setattr(repo, "bovedas_para_activar", lambda *_: (True, True))
    return falsa


@pytest.fixture
def conn() -> MagicMock:
    return MagicMock()


@pytest.fixture
def app(conn: MagicMock) -> Iterator[FastAPI]:
    aplicacion = FastAPI()
    aplicacion.include_router(router, prefix="/api/v1")
    aplicacion.dependency_overrides[cooperativa] = lambda: conn
    simular_sesion(aplicacion, usuario_con_roles("ADMIN"))
    yield aplicacion


@pytest.fixture
def cliente(app: FastAPI) -> TestClient:
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def eventos(monkeypatch: pytest.MonkeyPatch) -> list[audit.EventoAuditoria]:
    lista: list[audit.EventoAuditoria] = []
    monkeypatch.setattr(audit, "registrar", lista.append)
    return lista


@pytest.fixture
def bandeja(monkeypatch):
    escribir = Mock()
    monkeypatch.setattr(service, "encolar", escribir)
    return escribir


NUEVA = {
    "codigo": "SUC-AMB",
    "tipoAgencia": "Sucursal",
    "idCiudad": 2,
    "telefono": "032 123 456",
    "direccion": "Av. Cevallos y Montalvo",
}


# --- ORG-01 · creación --------------------------------------------------------------


def test_crea_agencia_inactiva(cliente, bd, conn, bandeja) -> None:
    r = cliente.post(BASE, json=NUEVA)

    assert r.status_code == 201, r.text
    assert r.json() == {
        "idAgencia": "005",
        "codigo": "SUC-AMB",
        "tipoAgencia": "Sucursal",
        "estado": "I",
        "idCiudad": 2,
        "telefono": "032 123 456",
        "direccion": "Av. Cevallos y Montalvo",
        "fechaCreacion": "2026-11-12T09:00:00-05:00",
        **dict.fromkeys(
            (
                "codigoSeps",
                "responsable",
                "resolucionApertura",
                "fechaInformeAsambleaApertura",
                "permisoFuncionamiento",
                "fechaCierre",
                "resolucionCierre",
                "fechaAvisoCierre",
                "cierreDispuestoPorControl",
                "fechaInformeAsambleaCierre",
            )
        ),
    }
    conn.commit.assert_called_once()
    argumentos = bandeja.call_args.args
    assert argumentos[1] == "ORG_AGENCIA_CREADA"
    assert argumentos[2].id_interno == ID_AUDITORIA
    assert argumentos[2].roles == ("ADMIN",)
    cambios = bandeja.call_args.kwargs["cambios"]
    assert cambios["antes"] is None
    assert cambios["despues"] == r.json()
    assert argumentos[5].agencia_actor == "001"


@pytest.fixture
def boveda_baja(monkeypatch):
    actor = Actor(
        "user_prueba", "org_prueba", None, ID_AUDITORIA, ("ADMIN",), frozenset(), ()
    )
    monkeypatch.setattr(aprobaciones, "actual", lambda _: actor)
    fila = {
        "id_boveda": 7,
        "codigo_boveda": "PUL-002",
        "tipo_boveda": "Menor",
        "id_agencia": "002",
        "id_boveda_superior": 6,
        "limite_minimo": 0,
        "limite_maximo": 1000,
        "saldo_actual": 0,
        "estado": "A",
    }
    monkeypatch.setattr(bovedas_agencia.bovedas, "obtener_boveda", lambda *a, **k: fila)
    monkeypatch.setattr(bovedas_agencia.bovedas, "tiene_inventario", lambda *_: False)
    monkeypatch.setattr(bovedas_agencia.bovedas, "tiene_subordinadas", lambda *_: False)
    monkeypatch.setattr(
        bovedas_agencia.bovedas, "tiene_operacion_pendiente", lambda *_: False
    )
    actualizar = Mock(side_effect=lambda _conn, _id, estado: fila.update(estado=estado))
    escribir = Mock()
    monkeypatch.setattr(bovedas_agencia.bovedas, "actualizar_estado", actualizar)
    monkeypatch.setattr(bovedas_agencia, "encolar", escribir)
    return fila, actualizar, escribir


RUTA_BAJA_BOVEDA = "/api/v1/organizacion/agencias/002/bovedas/7/estado"


def test_baja_logica_boveda_en_dos_pasos(cliente, bd, boveda_baja, conn):
    fila, actualizar, escribir = boveda_baja
    eliminado_con_agencia_activa = cliente.patch(RUTA_BAJA_BOVEDA, json={"estado": "E"})
    assert eliminado_con_agencia_activa.status_code == 409
    assert _codigo_json(eliminado_con_agencia_activa) == "AGENCIA_ACTIVA"
    actualizar.assert_not_called()
    escribir.assert_not_called()

    desactivar = cliente.patch(RUTA_BAJA_BOVEDA, json={"estado": "I"})
    assert desactivar.status_code == 200, desactivar.text
    assert desactivar.json()["estado"] == fila["estado"] == "I"
    assert escribir.call_args.args[1] == "ORG_BOVEDA_EDITADA"
    assert escribir.call_args.kwargs["objetivo"] == "7"
    assert escribir.call_args.kwargs["cambios"]["antes"]["estado"] == "A"
    assert escribir.call_args.kwargs["cambios"]["despues"]["estado"] == "I"

    bd.agencias["002"]["Estado"] = "I"
    for _ in range(2):
        eliminar = cliente.patch(RUTA_BAJA_BOVEDA, json={"estado": "E"})
        assert eliminar.status_code == 200, eliminar.text
        assert eliminar.json()["estado"] == fila["estado"] == "E"
    assert actualizar.call_count == escribir.call_count == 2
    conn.commit.assert_not_called()


@pytest.mark.parametrize(
    ("dependencia", "codigo"),
    [
        ("tiene_inventario", "BOVEDA_CON_SALDO"),
        ("tiene_subordinadas", "BOVEDA_CON_SUBORDINADAS"),
        ("tiene_operacion_pendiente", "BOVEDA_CON_OPERACION"),
    ],
)
def test_desactivar_boveda_rechaza_recursos_pendientes(
    cliente, bd, boveda_baja, monkeypatch, dependencia, codigo
):
    _, actualizar, escribir = boveda_baja
    monkeypatch.setattr(bovedas_agencia.bovedas, dependencia, lambda *_: True)
    respuesta = cliente.patch(RUTA_BAJA_BOVEDA, json={"estado": "I"})
    assert respuesta.status_code == 409
    assert _codigo_json(respuesta) == codigo
    actualizar.assert_not_called()
    escribir.assert_not_called()


def test_baja_boveda_exige_admin_y_la_agencia_asociada(cliente, app, bd, boveda_baja):
    respuesta = cliente.patch(
        RUTA_BAJA_BOVEDA.replace("/002/", "/003/"), json={"estado": "I"}
    )
    assert respuesta.status_code == 404
    assert _codigo_json(respuesta) == "BOVEDA_NO_ENCONTRADA"
    simular_sesion(app, usuario_con_roles("SUPERVISOR"))
    respuesta = cliente.patch(RUTA_BAJA_BOVEDA, json={"estado": "I"})
    assert respuesta.status_code == 403
    _, actualizar, escribir = boveda_baja
    actualizar.assert_not_called()
    escribir.assert_not_called()


def test_listado_incluye_agencia_recien_creada(cliente, bd, monkeypatch):
    def listar(conn, estado):
        return [
            bd.leer(conn, id_agencia)
            for id_agencia, fila in bd.agencias.items()
            if estado is None or fila["Estado"] == estado
        ]

    monkeypatch.setattr(repo, "listar_agencias", listar)
    url = "https://testserver/api/v1/organizacion/agencias"
    creada = cliente.post(url, json=NUEVA)
    assert creada.status_code == 201
    listado = cliente.get(url, params={"estado": "I"})
    assert listado.status_code == 200
    assert creada.json() in listado.json()
    assert {item["estado"] for item in listado.json()} == {"I"}


def test_campos_opcionales_pueden_omitirse(cliente, bd) -> None:
    r = cliente.post(
        BASE,
        json={
            "codigo": "SUC-LOJ",
            "tipoAgencia": "Sucursal",
            "idCiudad": 1,
        },
    )

    assert r.status_code == 201, r.text
    assert r.json()["idAgencia"] == "005"
    assert r.json()["telefono"] is None


@pytest.mark.parametrize(
    ("cambios", "codigo"),
    [
        ({"codigo": "SUC-SGQ"}, "CODIGO_DUPLICADO"),
        ({"tipoAgencia": "Matriz"}, "MATRIZ_YA_EXISTE"),
    ],
)
def test_crear_duplicados_409(cliente, bd, conn, eventos, cambios, codigo) -> None:
    r = cliente.post(BASE, json={**NUEVA, **cambios})

    assert r.status_code == 409
    assert r.json()["code"] == codigo
    assert "005" not in bd.agencias
    conn.commit.assert_not_called()
    conn.rollback.assert_called()
    assert eventos[-1].resultado == "Fallido"


def test_ciudad_inexistente_422(cliente, bd) -> None:
    r = cliente.post(BASE, json={**NUEVA, "idCiudad": 99})

    assert r.status_code == 422
    assert r.json()["code"] == "CIUDAD_NO_ENCONTRADA"


@pytest.mark.parametrize(
    "cambios",
    [
        {"idAgencia": "005"},
        {"idAgencia": "05"},
        {"idAgencia": "0055"},
        {"idAgencia": "a05"},
        {"codigo": ""},
        {"codigo": "A" * 21},
        {"codigo": "suc amb"},
        {"tipoAgencia": "Oficina"},
        {"idCiudad": 0},
        {"idCiudad": 2_147_483_648},
        {"telefono": "12"},
        {"telefono": "abc-def-ghi"},
        {"direccion": "x" * 251},
        {"direccion": "linea\nnueva"},
        {"keyAgencia": "org_01AMBATO"},  # columna retirada: el campo ya no existe
        {"estado": "A"},
        {"fechaCreacion": "2026-01-01T00:00:00"},
        {"id_agencia": "007"},
    ],
)
def test_crear_con_datos_invalidos_400(cliente, bd, cambios) -> None:
    r = cliente.post(BASE, json={**NUEVA, **cambios})

    assert r.status_code == 400, r.text
    assert r.json()["code"] == "DATOS_INVALIDOS"
    assert "005" not in bd.agencias and "007" not in bd.agencias


@pytest.mark.parametrize("campo", ["codigo", "tipoAgencia", "idCiudad"])
def test_crear_sin_obligatorio_400(cliente, bd, campo) -> None:
    cuerpo = {k: v for k, v in NUEVA.items() if k != campo}

    assert cliente.post(BASE, json=cuerpo).status_code == 400


def test_carrera_perdida_en_el_indice_devuelve_409(cliente, bd) -> None:
    """Otra transacción creó la Matriz entre la verificación y el INSERT."""
    del bd.agencias["001"]
    bd.error_en_escritura = _error_sql(
        "Cannot insert duplicate key row in object 'Organizacion.Agencia' with unique"
        " index 'UX_Agencia_UnaMatriz'. The duplicate key value is (Matriz). (2601)"
        " (SQLExecDirectW)"
    )

    r = cliente.post(BASE, json={**NUEVA, "tipoAgencia": "Matriz"})

    assert r.status_code == 409
    assert r.json()["code"] == "MATRIZ_YA_EXISTE"
    assert "Matriz)" not in r.text


def test_ids_generados_en_orden(cliente, bd) -> None:
    primero = cliente.post(BASE, json=NUEVA)
    segundo = cliente.post(BASE, json={**NUEVA, "codigo": "SUC-LOJ"})
    assert primero.status_code == 201, primero.text
    assert segundo.status_code == 201, segundo.text
    assert primero.json()["idAgencia"] == "005"
    assert segundo.json()["idAgencia"] == "006"
    assert "005" in bd.agencias and "006" in bd.agencias


@pytest.mark.parametrize("longitud", [10, 11, 20])
def test_codigo_de_agencia_en_alta_y_edicion(cliente, bd, bandeja, longitud) -> None:
    codigo = "A" * longitud
    respuesta = cliente.post(BASE, json={**NUEVA, "codigo": codigo})
    assert respuesta.status_code == 201, respuesta.text
    assert respuesta.json()["codigo"] == codigo
    id_agencia = respuesta.json()["idAgencia"]

    nuevo_codigo = "B" * longitud
    actualizada = _patch(cliente, id_agencia, {"codigo": nuevo_codigo})
    assert actualizada.status_code == 200, actualizada.text
    assert actualizada.json()["codigo"] == nuevo_codigo
    cambios = bandeja.call_args.kwargs["cambios"]
    assert cambios["antes"]["codigo"] == codigo
    assert cambios["despues"]["codigo"] == nuevo_codigo

    duplicada = cliente.post(BASE, json={**NUEVA, "codigo": nuevo_codigo})
    assert duplicada.status_code == 409
    assert _codigo_json(duplicada) == "CODIGO_DUPLICADO"

    demasiado_largo = _patch(cliente, id_agencia, {"codigo": "C" * 21})
    assert demasiado_largo.status_code == 400
    assert _codigo_json(demasiado_largo) == "DATOS_INVALIDOS"
    assert bd.agencias[id_agencia]["Codigo"] == nuevo_codigo


def test_repositorio_inserta_id_siguiente_de_la_entidad() -> None:
    conexion = MagicMock()
    conexion.execute.return_value.scalar_one.return_value = 3
    datos = {
        "codigo": "SUC-AMB",
        "tipo_agencia": "Sucursal",
        "id_ciudad": 2,
        "telefono": None,
        "direccion": None,
    }
    assert repo.insertar_agencia(conexion, datos) == "003"
    assert conexion.execute.call_count == 2
    sentencia_numero = str(conexion.execute.call_args_list[0].args[0])
    # Entidad 1: su secuencia de siempre; las demás: MAX + 1 propio, hasta 999
    una, otras = sentencia_numero.split("ELSE", 1)
    assert "IF @entidad = 1" in una
    assert "NEXT VALUE FOR Organizacion.SeqAgenciaId" in una
    assert "MAX(TRY_CONVERT(int, IdAgencia))" in otras
    assert "WHERE IdEntidad = @entidad" in otras
    assert "IF @numero > 999" in otras
    # Lote sin parámetros: un SET de sesión quedaría en la conexión del pool
    assert "NOCOUNT" not in sentencia_numero
    assert "SET @numero = (" in otras
    assert "SELECT @numero =" not in otras
    (sentencia_insert,) = conexion.execute.call_args_list[1].args
    assert 'INSERT INTO "Organizacion"."Agencia"' in str(sentencia_insert)
    parametros = sentencia_insert.compile().params
    assert parametros["IdAgencia"] == "003" and parametros["Estado"] == "I"
    assert "id_agencia" not in datos


def test_id_enviado_por_cliente_es_rechazado(cliente, bd) -> None:
    respuesta = cliente.post(BASE, json={**NUEVA, "idAgencia": "007"})
    assert respuesta.status_code == 400
    assert respuesta.json()["code"] == "DATOS_INVALIDOS"
    assert "007" not in bd.agencias


# --- ORG-02 · actualización parcial ---------------------------------------------------


def _patch(cliente: TestClient, id_agencia: str, cuerpo: dict[str, Any]) -> Any:
    return cliente.patch(f"{BASE}/{id_agencia}", json=cuerpo)


def test_patch_parcial_solo_cambia_lo_enviado(cliente, bd, conn, bandeja) -> None:
    r = _patch(cliente, "002", {"telefono": "022 999 888", "direccion": None})

    assert r.status_code == 200, r.text
    assert bd.actualizaciones == [{"telefono": "022 999 888"}]  # direccion ya era NULL
    assert r.json()["codigo"] == "SUC-SGQ"
    conn.commit.assert_called_once()
    detalle = bandeja.call_args.kwargs["cambios"]
    assert detalle["antes"]["telefono"] is None
    assert detalle["despues"] == r.json()


def test_patch_borra_opcional_con_null(cliente, bd) -> None:
    bd.agencias["002"]["Direccion"] = "Calle 1"

    r = _patch(cliente, "002", {"direccion": None})

    assert r.status_code == 200
    assert bd.agencias["002"]["Direccion"] is None


def test_patch_sin_cambios_reales_no_escribe(cliente, bd, conn, eventos) -> None:
    r = _patch(cliente, "002", {"codigo": "SUC-SGQ"})

    assert r.status_code == 200
    assert bd.actualizaciones == []
    conn.commit.assert_not_called()
    assert eventos == []


@pytest.mark.parametrize(
    "cuerpo",
    [
        {},
        {"motivo": "solo motivo"},
        {"idAgencia": "009"},
        {"fechaCreacion": "2026-01-01T00:00:00"},
        {"codigo": None},
        {"tipoAgencia": None},
        {"idCiudad": None},
        {"estado": None, "motivo": "x"},
        {"estado": "I"},
        {"estado": "C", "motivo": "cierre"},
        {"estado": "X", "motivo": "x"},
        {"motivo": "\u0007"},
    ],
)
def test_patch_invalido_400(cliente, bd, cuerpo) -> None:
    r = _patch(cliente, "002", cuerpo)

    assert r.status_code == 400, r.text
    assert bd.actualizaciones == []


def test_patch_ruta_con_id_mal_formado_400(cliente, bd) -> None:
    assert _patch(cliente, "1", {"telefono": "022 999 888"}).status_code == 400


def test_patch_agencia_inexistente_404(cliente, bd) -> None:
    r = _patch(cliente, "999", {"telefono": "022 999 888"})

    assert r.status_code == 404
    assert r.json()["code"] == "AGENCIA_NO_ENCONTRADA"


@pytest.mark.parametrize(
    ("cambios", "codigo"),
    [
        ({"codigo": "MTZ-UIO"}, "CODIGO_DUPLICADO"),
        ({"tipoAgencia": "Matriz"}, "MATRIZ_YA_EXISTE"),
    ],
)
def test_patch_unicidad_409(cliente, bd, cambios, codigo) -> None:
    r = _patch(cliente, "002", {**cambios, **_motivo(cambios)})

    assert r.status_code == 409
    assert r.json()["code"] == codigo
    assert bd.actualizaciones == []


def test_tipo_de_oficina_activa_pide_segunda_persona(
    cliente, bd, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PAR-I01: no se aplica al guardar; queda la solicitud."""
    bd.agencias["001"]["TipoAgencia"] = "Sucursal"
    pedidas: list[dict] = []

    def solicitar(*args, **kwargs):
        pedidas.append(kwargs["cambios"])
        return lambda _: SolicitudAceptada(id_solicitud=7)

    monkeypatch.setattr(organizacion_router, "_solicitar_baja", solicitar)

    r = _patch(cliente, "002", {"tipoAgencia": "Matriz", "motivo": "Traslado"})

    assert r.status_code == 202
    assert pedidas == [{"estado": "T", "tipoAgencia": "Matriz"}]
    assert bd.actualizaciones == []


def _motivo(cambios: dict) -> dict:
    return {"motivo": "Cambio"} if "tipoAgencia" in cambios else {}


@pytest.mark.parametrize(
    ("id_agencia", "cuerpo"),
    [
        ("003", {"tipoAgencia": "Matriz"}),  # inactiva promovida a Matriz
        ("002", {"tipoAgencia": "Matriz", "estado": "I", "motivo": "x"}),
    ],
)
def test_una_matriz_inactiva_no_se_permite(cliente, bd, id_agencia, cuerpo) -> None:
    bd.agencias["001"]["TipoAgencia"] = "Sucursal"

    r = _patch(cliente, id_agencia, cuerpo)

    assert r.status_code == 409
    assert _codigo_json(r) == "MATRIZ_NO_DESACTIVABLE"
    assert bd.actualizaciones == []


def test_matriz_no_pasa_a_sucursal(cliente, bd) -> None:
    r = _patch(cliente, "001", {"tipoAgencia": "Sucursal"})

    assert r.status_code == 409
    assert r.json()["code"] == "CAMBIO_MATRIZ_NO_PERMITIDO"


def test_patch_ciudad_inexistente_422(cliente, bd) -> None:
    r = _patch(cliente, "002", {"idCiudad": 77})

    assert r.status_code == 422
    assert r.json()["code"] == "CIUDAD_NO_ENCONTRADA"


def test_patch_rechaza_key_agencia_retirada(cliente, bd):
    r = _patch(cliente, "002", {"keyAgencia": None})
    assert r.status_code == 400
    assert r.json()["code"] == "DATOS_INVALIDOS"
    assert bd.actualizaciones == []


# --- ORG-02 · desactivación y reactivación --------------------------------------------

DESACTIVAR = {"estado": "I", "motivo": "Cierre de la sucursal aprobado"}


@pytest.mark.parametrize(
    "prefijo", [BASE, "https://testserver/api/v1/organizacion/agencias"]
)
def test_sucursal_sin_bloqueos_encola(cliente, bd, conn, eventos, monkeypatch, prefijo):
    actor = Mock()
    cola = Mock()
    cola.solicitar.return_value = 47
    monkeypatch.setattr(aprobaciones, "actual", lambda _: actor)
    monkeypatch.setattr(aprobaciones, "servicio", lambda: cola)
    r = cliente.patch(f"{prefijo}/002", json=DESACTIVAR)
    assert r.status_code == 202
    assert r.json() == {
        "idSolicitud": 47,
        "estado": "Pendiente",
        "requiereAprobacion": True,
    }
    objetivo = cola.solicitar.call_args.args[2]
    assert (objetivo.tipo, objetivo.id, objetivo.agencia) == ("Agencia", "002", "002")
    assert bd.agencias["002"]["Estado"] == "A"
    assert bd.actualizaciones == []
    # La verificación previa ya serializa con las asignaciones de E1-04
    assert bd.cortes == 1
    conn.commit.assert_not_called()
    assert eventos == []


def test_desactivar_bloqueado_por_actividad_real(cliente, bd, conn, eventos) -> None:
    bd.activas["002"] = ["jornadas abiertas", "cuentas activas"]

    r = _patch(cliente, "002", DESACTIVAR)

    assert r.status_code == 409
    assert r.json()["code"] == "AGENCIA_CON_OPERACION"
    assert r.json()["bloqueos"] == ["jornadas abiertas", "cuentas activas"]
    assert bd.actualizaciones == []
    conn.commit.assert_not_called()
    assert eventos[-1].resultado == "Fallido"
    assert "motivo=Cierre" in eventos[-1].descripcion


def test_desactivar_bloqueado_por_cajeros_institucionales(cliente, bd, conn) -> None:
    # Cajeros E1-04 (incluidos los de solo AgenciaID) bloquean la baja bajo el corte
    bd.con_cajeros.add("002")
    bd.activas["002"] = ["cajas físicas activas"]

    r = _patch(cliente, "002", DESACTIVAR)

    assert r.status_code == 409
    assert r.json()["bloqueos"] == [
        "cajas físicas activas",
        "cajeros asignados vigentes",
    ]
    assert bd.cortes == 1
    assert bd.actualizaciones == []
    conn.commit.assert_not_called()


def test_cajeros_vigentes_consulta_seguridad(monkeypatch) -> None:
    motor = MagicMock()
    seg = motor.connect.return_value.__enter__.return_value
    consulta = Mock(return_value=True)
    monkeypatch.setattr(
        service, "get_engine", lambda nombre: {"seguridad": motor}[nombre]
    )
    monkeypatch.setattr(service.agencias_repository, "tiene_cajeros_vigentes", consulta)

    assert service._cajeros_vigentes("002")
    consulta.assert_called_once_with(seg, "002")


def test_no_desactiva_la_matriz(cliente, bd) -> None:
    r = _patch(cliente, "001", DESACTIVAR)

    assert r.status_code == 409
    assert r.json()["code"] == "MATRIZ_NO_DESACTIVABLE"


def test_desactivar_dos_veces_es_idempotente(cliente, bd, conn) -> None:
    r = _patch(cliente, "003", DESACTIVAR)

    assert r.status_code == 200
    assert r.json()["estado"] == "I"
    assert bd.actualizaciones == []
    conn.commit.assert_not_called()


def test_reactiva_agencia_inactiva(cliente, bd) -> None:
    r = _patch(cliente, "003", {"estado": "A", "motivo": "Reapertura"})

    assert r.status_code == 200
    assert r.json()["estado"] == "A"


def test_agencia_en_estado_c_no_se_modifica(cliente, bd) -> None:
    r = _patch(cliente, "004", {"telefono": "022 999 888"})

    assert r.status_code == 409
    assert r.json()["code"] == "ESTADO_NO_HABILITADO"


def test_desactivar_y_editar_en_la_misma_peticion(cliente, bd) -> None:
    r = _patch(cliente, "002", {**DESACTIVAR, "telefono": "022 111 222"})

    assert r.status_code == 409
    assert r.json()["code"] == "BAJA_CON_EDICION"
    assert bd.actualizaciones == []


def test_update_sin_filas_afectadas_404(cliente, bd, conn, monkeypatch) -> None:
    """El UPDATE no afectó filas: no se confirma nada."""
    monkeypatch.setattr(repo, "actualizar_agencia", lambda *_a: 0)

    r = _patch(cliente, "002", {"telefono": "022 111 222"})

    assert r.status_code == 404
    conn.commit.assert_not_called()


# --- Autorización ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "roles", [("SUPERVISOR",), ("CAJERO",), ("ASESOR",), ("AUDITOR", "CONTADOR")]
)
def test_solo_admin(app, bd, roles) -> None:
    simular_sesion(app, usuario_con_roles(*roles))
    cliente = TestClient(app, raise_server_exceptions=False)

    assert cliente.post(BASE, json=NUEVA).status_code == 403
    assert _patch(cliente, "002", DESACTIVAR).status_code == 403
    assert bd.actualizaciones == [] and "005" not in bd.agencias


def test_admin_no_registrado_403(app, bd) -> None:
    from dataclasses import replace

    simular_sesion(app, replace(USUARIO, roles=("ADMIN",), id_interno=None))
    cliente = TestClient(app, raise_server_exceptions=False)

    r = cliente.post(BASE, json=NUEVA)

    assert r.status_code == 403
    assert r.json()["code"] == "USUARIO_NO_REGISTRADO"


def test_sin_sesion_401(bd, conn) -> None:
    aplicacion = FastAPI()
    aplicacion.include_router(router, prefix="/api/v1")
    aplicacion.dependency_overrides[cooperativa] = lambda: conn
    cliente = TestClient(aplicacion, raise_server_exceptions=False)

    assert cliente.post(BASE, json=NUEVA).status_code == 401


def test_parametros_de_consulta_desconocidos_400(cliente, bd) -> None:
    assert cliente.post(f"{BASE}?forzar=1", json=NUEVA).status_code == 400


# --- Traducción de errores de SQL ------------------------------------------------------


def _error_sql(mensaje: str) -> DBAPIError:
    return DBAPIError("INSERT ...", {"codigo": "SECRETO"}, Exception(mensaje))


@pytest.mark.parametrize(
    ("restriccion", "numero", "status", "codigo"),
    [
        ("PK_Agencia", 2627, 409, "AGENCIA_YA_EXISTE"),
        ("UQ_Agencia_Codigo", 2627, 409, "CODIGO_DUPLICADO"),
        ("UX_Agencia_UnaMatriz", 2601, 409, "MATRIZ_YA_EXISTE"),
        ("FK_Agencia_Ciudad", 547, 422, "CIUDAD_NO_ENCONTRADA"),
        ("CK_Agencia_Estado", 547, 422, "ESTADO_INVALIDO"),
        ("CK_Agencia_Tipo", 547, 422, "TIPO_AGENCIA_INVALIDO"),
    ],
)
def test_traduce_restricciones_sin_filtrar_valores(
    restriccion, numero, status, codigo
) -> None:
    exc = _error_sql(
        f"Violation of constraint '{restriccion}'. Value is (dato-sensible). "
        f"({numero}) (SQLExecDirectW)"
    )

    resultado = service.traducir_error_agencia(exc)

    assert resultado.status_code == status
    assert _codigo(resultado) == codigo
    assert "dato-sensible" not in str(resultado.detail)


def test_otro_error_de_bd_usa_el_traductor_comun() -> None:
    exc = _error_sql("Deadlock victim (1205) (SQLExecDirectW)")

    resultado = service.traducir_error_agencia(exc)

    assert resultado.status_code == 500
    assert _codigo(resultado) == "ERROR_INTERNO"


# --- Repositorio: SQL fijo y dependencias ---------------------------------------------


def test_update_rechaza_campos_no_editables() -> None:
    with pytest.raises(ValueError, match="no editables"):
        repo.actualizar_agencia(MagicMock(), "002", {"id_agencia": "003"})


def test_update_solo_escribe_los_campos_presentes() -> None:
    conexion = MagicMock()
    conexion.execute.return_value.rowcount = 1

    assert repo.actualizar_agencia(conexion, "002", {"estado": "I"}) == 1

    (sentencia,) = conexion.execute.call_args.args
    asignado = str(sentencia).split("WHERE")[0]
    assert "IdAgencia" not in asignado  # IdAgencia nunca se asigna
    assert "Estado" in asignado and "Codigo" not in asignado
    assert sorted(sentencia.compile().params.values()) == ["002", "I"]


def test_lectura_bloqueada_para_patch() -> None:
    conexion = MagicMock()
    conexion.execute.return_value.mappings.return_value.first.return_value = None

    repo.obtener_agencia(conexion, "002", bloquear=True)

    assert "UPDLOCK, HOLDLOCK" in str(conexion.execute.call_args.args[0])


def test_dependencias_solo_recursos_activos() -> None:
    sql = repo.DEPENDENCIAS_ACTIVAS
    assert "Estado = 'ABIERTA'" in sql["jornadas abiertas"]
    assert "Estado = 1" in sql["cajas físicas activas"]
    # Los cajeros vigentes salen de E1-04 (SeguridadDB), no de la historia de Caja
    assert "cajeros asignados vigentes" not in sql
    assert "CajerosAsignadosAgencia" not in " ".join(sql.values())
    assert "Estado = 'Activa'" in sql["cuentas activas"]
    assert "Estado = 'PENDIENTE'" in sql["desembolsos de crédito pendientes"]
    assert all("HOLDLOCK" in consulta for consulta in sql.values())
    # Historial (Transaccion, asientos, movimientos) no bloquea la desactivación
    assert not any(
        tabla in " ".join(sql.values())
        for tabla in ("Transacciones.Transaccion", "Contabilidad.", "MovimientosCaja")
    )


def test_dependencias_devuelve_las_que_tienen_filas() -> None:
    conexion = MagicMock()
    resultados = iter([(1,), None, None, (1,), None, None])
    conexion.execute.return_value.first.side_effect = lambda: next(resultados)

    assert repo.dependencias_activas(conexion, "002") == [
        "jornadas abiertas",
        "ATM activos",
    ]


@pytest.mark.parametrize("estado", ["A", "I", "C"])
def test_consulta_agencia_para_edicion(cliente, bd, conn, monkeypatch, estado):
    from unittest.mock import Mock

    bd.agencias["002"].update(
        Telefono="022345678", Direccion="Av. Central", IdCiudad=2, Estado=estado
    )
    leer = Mock(side_effect=bd.leer)
    monkeypatch.setattr(repo, "obtener_agencia", leer)
    r = cliente.get(f"{BASE}/002")
    assert r.status_code == 200, r.text
    assert r.json()["telefono"] == "022345678"
    assert r.json()["direccion"] == "Av. Central"
    assert r.json()["idCiudad"] == 2
    leer.assert_called_once_with(conn, "002", bloquear=False)
    conn.commit.assert_not_called()
    assert bd.actualizaciones == []


@pytest.mark.parametrize("valor", [None, "", "   "])
def test_consulta_agencia_campos_vacios_son_null(cliente, bd, valor):
    bd.agencias["002"].update(Telefono=valor, Direccion=valor)
    r = cliente.get(f"{BASE}/002")
    assert r.status_code == 200
    assert r.json()["telefono"] is None
    assert r.json()["direccion"] is None
    assert r.json()["idCiudad"] == 1


def test_consulta_agencia_inexistente(cliente, bd):
    r = cliente.get(f"{BASE}/999")
    assert r.status_code == 404
    assert _codigo_json(r) == "AGENCIA_NO_ENCONTRADA"


def test_consulta_agencia_exige_admin(cliente, app, bd, monkeypatch):
    from unittest.mock import Mock

    leer = Mock(side_effect=AssertionError("No debe consultar la agencia"))
    monkeypatch.setattr(repo, "obtener_agencia", leer)
    simular_sesion(app, usuario_con_roles("ASESOR"))
    r = cliente.get(f"{BASE}/002")
    assert r.status_code == 403
    assert _codigo_json(r) == "SIN_PERMISO"
    leer.assert_not_called()


@pytest.mark.parametrize("id_agencia", ["01", "0001", "abc", "A-1"])
def test_consulta_agencia_valida_id_como_patch(cliente, bd, id_agencia):
    assert cliente.get(f"{BASE}/{id_agencia}").status_code == 400


def test_listado_ordinario_excluye_cerradas_y_eliminadas_que_conserva_directorio(
    cliente, bd, monkeypatch
):
    bd.agencias["006"] = _fila("006", "SUC-ELIMINADA", Estado="E")
    monkeypatch.setattr(
        repo, "listar_agencias", lambda _conn, _estado: list(bd.agencias.values())
    )

    ordinario = cliente.get("/api/v1/organizacion/agencias")
    directorio = cliente.get("/api/v1/seguridad/directorio-agencias")

    assert ordinario.status_code == directorio.status_code == 200
    assert {item["estado"] for item in ordinario.json()} == {"A", "I"}
    assert {item["estado"] for item in directorio.json()} == {"A", "I", "C", "E"}


@pytest.mark.parametrize("telefono", ["------", "123+4567", "+1234567890123456"])
def test_alta_rechaza_telefono_invalido(cliente, bd, telefono):
    respuesta = cliente.post(BASE, json={**NUEVA, "telefono": telefono})
    assert respuesta.status_code == 400
    assert len(bd.agencias) == 4


def test_alta_propaga_el_trace_id_al_outbox(app, bd, bandeja):
    from app.core.api.middleware import TraceIdMiddleware

    app.add_middleware(TraceIdMiddleware)
    with TestClient(app) as cliente:
        respuesta = cliente.post(BASE, json=NUEVA)

    assert respuesta.status_code == 201
    contexto = bandeja.call_args.args[5]
    assert contexto.correlacion == respuesta.headers["X-Request-Id"]
    assert contexto.correlacion


def test_la_suspension_lleva_el_aviso_a_la_segunda_persona(
    cliente, bd, monkeypatch: pytest.MonkeyPatch
) -> None:
    pedidas: list[dict] = []

    def solicitar(*args, **kwargs):
        pedidas.append(kwargs["cambios"])
        return lambda _: SolicitudAceptada(id_solicitud=7)

    monkeypatch.setattr(organizacion_router, "_solicitar_baja", solicitar)

    r = cliente.patch(
        "/api/v1/organizacion/agencias/002",
        json={"estado": "I", "motivo": "Obras", "fechaAvisoCierre": "2026-12-01"},
    )

    assert r.status_code == 202, r.text
    assert pedidas == [
        {"fechaAvisoCierre": "2026-12-01", "cierreDispuestoPorControl": False}
    ]
