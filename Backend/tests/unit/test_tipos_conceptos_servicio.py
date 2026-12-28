"""E2-04 (#373): reglas de tipos de asiento y conceptos contables.

Sin BD: se monkeypatchea el repositorio y la conexión es un Mock con begin(). El evento
de éxito se busca en el INSERT a Auditoria.EventoPendiente (confirmar(), dentro de la
transacción); los fallos, en `eventos_auditados` (tests/conftest.py).
"""

import json
from datetime import date, datetime
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import Connection
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.modules.contabilidad import tipos_conceptos
from app.modules.contabilidad import tipos_conceptos_repository as repositorio
from app.modules.contabilidad.repository import TIPO_ASIENTO_MANUAL
from app.modules.contabilidad.schemas import (
    ConceptoContableCrear,
    ConceptoContableEditar,
    TipoAsientoEditar,
)
from tests.sesion import usuario_con_roles

_HOY = date(2026, 12, 8)
_USUARIO = usuario_con_roles("CONTADOR")
_IP = "10.0.0.1"


def _tipo(**cambios: Any) -> dict[str, Any]:
    fila = {
        "IdTipoAsiento": 7,
        "Codigo": "CAJA_DEPOSITO",
        "Nombre": "Depósito en ventanilla",
        "Descripcion": "Depósito de efectivo",
        "EsManual": False,
        "Modulo": "Caja",
        "RequiereAprobacion": False,
        "Estado": "A",
        "TienePlantillaVigente": 1,
    }
    return {**fila, **cambios}


def _manual(codigo: str, **cambios: Any) -> dict[str, Any]:
    return _tipo(
        Codigo=codigo,
        EsManual=True,
        Modulo="Contabilidad",
        RequiereAprobacion=True,
        TienePlantillaVigente=0,
        **cambios,
    )


def _concepto(**cambios: Any) -> dict[str, Any]:
    fila = {
        "IdConceptoContable": 3,
        "CodigoConcepto": "AJUSTE_FALTANTE",
        "ConceptoDetalle": "Ajuste por faltante",
        "Estado": "Activo",
        "TieneAsientos": 1,
    }
    return {**fila, **cambios}


def _error_bd(numero: int, texto: str = "") -> DBAPIError:
    return IntegrityError(
        "INSERT ...", {}, Exception(f"[23000] {texto} ({numero}) (SQLExecDirectW)")
    )


class RepoFalso:
    """Repositorio en memoria: un tipo y un concepto, y lo que se escribió."""

    def __init__(self) -> None:
        self.tipo: dict[str, Any] | None = _tipo()
        self.concepto: dict[str, Any] | None = _concepto()
        self.existe_codigo = False
        self.error_insert: DBAPIError | None = None
        self.error_update: DBAPIError | None = None
        self.fechas: list[date] = []
        self.tipos_escritos: list[dict[str, Any]] = []
        self.conceptos_escritos: list[dict[str, Any]] = []
        self.insertados: list[tuple[str, str]] = []

    # Tipos
    def listar_tipos(self, conn: Connection, fecha: date) -> list[dict[str, Any]]:
        self.fechas.append(fecha)
        return [self.tipo] if self.tipo else []

    def bloquear_tipo(
        self, conn: Connection, id_tipo: int, fecha: date
    ) -> dict[str, Any] | None:
        self.fechas.append(fecha)
        return dict(self.tipo) if self.tipo else None

    def obtener_tipo(
        self, conn: Connection, id_tipo: int, fecha: date
    ) -> dict[str, Any] | None:
        return dict(self.tipo) if self.tipo else None

    def actualizar_tipo(self, conn: Connection, id_tipo: int, **campos: Any) -> int:
        if self.error_update:
            raise self.error_update
        self.tipos_escritos.append(campos)
        assert self.tipo is not None
        self.tipo.update(
            Nombre=campos["nombre"],
            Descripcion=campos["descripcion"],
            Estado=campos["estado"],
            RequiereAprobacion=campos["requiere_aprobacion"],
        )
        return 1

    # Conceptos
    def listar_conceptos(self, conn: Connection) -> list[dict[str, Any]]:
        return [self.concepto] if self.concepto else []

    def bloquear_concepto(
        self, conn: Connection, id_concepto: int
    ) -> dict[str, Any] | None:
        return dict(self.concepto) if self.concepto else None

    def obtener_concepto(
        self, conn: Connection, id_concepto: int
    ) -> dict[str, Any] | None:
        return dict(self.concepto) if self.concepto else None

    def existe_codigo_concepto(self, conn: Connection, codigo: str) -> bool:
        return self.existe_codigo

    def insertar_concepto(self, conn: Connection, codigo: str, detalle: str) -> int:
        if self.error_insert:
            raise self.error_insert
        self.insertados.append((codigo, detalle))
        self.concepto = _concepto(
            IdConceptoContable=40,
            CodigoConcepto=codigo,
            ConceptoDetalle=detalle,
            TieneAsientos=0,
        )
        return 40

    def actualizar_concepto(
        self, conn: Connection, id_concepto: int, **campos: Any
    ) -> int:
        self.conceptos_escritos.append(campos)
        assert self.concepto is not None
        self.concepto.update(ConceptoDetalle=campos["detalle"], Estado=campos["estado"])
        return 1


@pytest.fixture
def repo(monkeypatch) -> RepoFalso:
    falso = RepoFalso()
    for nombre in (
        "listar_tipos",
        "bloquear_tipo",
        "obtener_tipo",
        "actualizar_tipo",
        "listar_conceptos",
        "bloquear_concepto",
        "obtener_concepto",
        "existe_codigo_concepto",
        "insertar_concepto",
        "actualizar_concepto",
    ):
        monkeypatch.setattr(repositorio, nombre, getattr(falso, nombre))
    monkeypatch.setattr(
        tipos_conceptos, "ahora_ecuador", lambda: datetime(2026, 12, 8, 20, 30)
    )
    return falso


@pytest.fixture
def conn() -> MagicMock:
    conexion = MagicMock()
    conexion.begin.return_value.__enter__.return_value = None
    conexion.begin.return_value.__exit__.return_value = False
    return conexion


def _eventos_encolados(conn: MagicMock) -> list[dict[str, Any]]:
    return [
        json.loads(args[1]["contenido"])
        for args, _ in conn.execute.call_args_list
        if "INSERT Auditoria.EventoPendiente" in str(args[0])
    ]


def _problema(error: pytest.ExceptionInfo[HTTPException]) -> tuple[int, str, str]:
    detalle = cast(dict[str, Any], error.value.detail)
    return error.value.status_code, detalle["code"], detalle["message"]


def _editar_tipo(conn: MagicMock, **cuerpo: Any) -> dict[str, Any]:
    return tipos_conceptos.editar_tipo(
        cast(Connection, conn), 7, TipoAsientoEditar(**cuerpo), _USUARIO, _IP
    )


def _editar_concepto(conn: MagicMock, **cuerpo: Any) -> dict[str, Any]:
    return tipos_conceptos.editar_concepto(
        cast(Connection, conn), 3, ConceptoContableEditar(**cuerpo), _USUARIO, _IP
    )


def _sin_escrituras(repo: RepoFalso, conn: MagicMock, eventos: list[Any]) -> None:
    assert repo.tipos_escritos == []
    assert repo.conceptos_escritos == []
    assert repo.insertados == []
    assert _eventos_encolados(conn) == []
    assert eventos == []


# ---------------------------------------------------------------------------
# GET /tipos-asiento
# ---------------------------------------------------------------------------


def test_listar_tipos_traduce_la_fila_y_usa_la_fecha_de_hoy(repo, conn):
    tipos = tipos_conceptos.listar_tipos(cast(Connection, conn))

    assert tipos == [
        {
            "id_tipo_asiento": 7,
            "codigo": "CAJA_DEPOSITO",
            "nombre": "Depósito en ventanilla",
            "descripcion": "Depósito de efectivo",
            "es_manual": False,
            "origen": "AUTOMATICO",
            "modulo": "Caja",
            "requiere_aprobacion": False,
            "tiene_plantilla_vigente": True,
            "estado": "Activo",
        }
    ]
    # Fecha de hoy en Ecuador, no la fecha contable (a las 20:30 ya sería mañana)
    assert repo.fechas == [_HOY]


def test_listar_tipos_manual_tiene_origen_manual(repo, conn):
    repo.tipo = _manual(TIPO_ASIENTO_MANUAL)

    (tipo,) = tipos_conceptos.listar_tipos(cast(Connection, conn))

    assert (tipo["es_manual"], tipo["origen"]) == (True, "MANUAL")


def test_listar_tipos_inactivo(repo, conn):
    repo.tipo = _tipo(Estado="I", TienePlantillaVigente=0)

    (tipo,) = tipos_conceptos.listar_tipos(cast(Connection, conn))

    assert (tipo["estado"], tipo["tiene_plantilla_vigente"]) == ("Inactivo", False)


# ---------------------------------------------------------------------------
# PATCH /tipos-asiento/{id}
# ---------------------------------------------------------------------------


def test_editar_tipo_inexistente_es_404_y_queda_auditado(repo, conn, eventos_auditados):
    repo.tipo = None

    with pytest.raises(HTTPException) as error:
        _editar_tipo(conn, nombre="Otro")

    assert _problema(error) == (
        404,
        "TIPO_ASIENTO_NO_ENCONTRADO",
        "El tipo de asiento no existe.",
    )
    assert repo.tipos_escritos == []
    (evento,) = eventos_auditados
    assert (evento.accion, evento.resultado) == ("CON_TIPO_ASIENTO_EDITADO", "Fallido")
    assert "motivo=TIPO_ASIENTO_NO_ENCONTRADO" in evento.descripcion


def test_requiere_aprobacion_true_en_tipo_automatico_es_422(repo, conn):
    with pytest.raises(HTTPException) as error:
        _editar_tipo(conn, requiere_aprobacion=True)

    assert _problema(error) == (
        422,
        "APROBACION_SOLO_MANUAL",
        "requiereAprobacion solo se acepta en tipos manuales.",
    )
    assert repo.tipos_escritos == []
    assert _eventos_encolados(conn) == []


def test_requiere_aprobacion_false_en_tipo_automatico_no_cambia_nada(
    repo, conn, eventos_auditados
):
    tipo = _editar_tipo(conn, requiere_aprobacion=False)

    assert tipo["requiere_aprobacion"] is False
    _sin_escrituras(repo, conn, eventos_auditados)


def test_false_en_automatico_con_nombre_nuevo_escribe_solo_el_nombre(repo, conn):
    tipo = _editar_tipo(conn, requiere_aprobacion=False, nombre="Depósito")

    assert tipo["nombre"] == "Depósito"
    assert repo.tipos_escritos == [
        {
            "nombre": "Depósito",
            "descripcion": "Depósito de efectivo",
            "estado": "A",
            "requiere_aprobacion": False,
        }
    ]
    (evento,) = _eventos_encolados(conn)
    assert evento["codigo"] == "CON_TIPO_ASIENTO_EDITADO"
    assert evento["cambios"]["antes"] == {"nombre": "Depósito en ventanilla"}
    assert evento["cambios"]["despues"] == {"nombre": "Depósito"}


def test_tipo_manual_guarda_requiere_aprobacion(repo, conn):
    repo.tipo = _manual("MANUAL_GENERAL")

    tipo = _editar_tipo(conn, requiere_aprobacion=False)

    assert tipo["requiere_aprobacion"] is False
    assert repo.tipos_escritos[0]["requiere_aprobacion"] is False
    (evento,) = _eventos_encolados(conn)
    assert evento["tablaAfectada"] == "Contabilidad.TiposAsiento"
    assert evento["idObjetivo"] == "7"
    assert evento["cambios"]["antes"] == {"requiere_aprobacion": True}
    assert evento["cambios"]["despues"] == {"requiere_aprobacion": False}


def test_asiento_manual_tambien_guarda_requiere_aprobacion(repo, conn):
    """Solo se guarda: E4-04 sigue pidiendo aprobación (no lee la columna)."""
    repo.tipo = _manual(TIPO_ASIENTO_MANUAL)

    tipo = _editar_tipo(conn, requiere_aprobacion=False)

    assert tipo["requiere_aprobacion"] is False


@pytest.mark.parametrize("codigo", ["CAJA_DEPOSITO", "BOVEDA_TRASLADO"])
def test_desactivar_automatico_con_plantilla_vigente_es_409(
    repo, conn, eventos_auditados, codigo
):
    # TienePlantillaVigente lo calcula el repositorio con PlantillaAsiento y
    # PlantillaBoveda (BOVEDA_TRASLADO solo tiene PlantillaBoveda); ver el SQL abajo
    repo.tipo = _tipo(Codigo=codigo)

    with pytest.raises(HTTPException) as error:
        _editar_tipo(conn, estado="Inactivo")

    assert _problema(error) == (
        409,
        "TIPO_ASIENTO_CON_PLANTILLA_VIGENTE",
        "Un tipo automático con plantilla vigente no se desactiva.",
    )
    assert repo.tipos_escritos == []
    (evento,) = eventos_auditados
    assert "motivo=TIPO_ASIENTO_CON_PLANTILLA_VIGENTE" in evento.descripcion


@pytest.mark.parametrize("codigo", ["BOVEDA_PROVISION", "CONTA_PAGO_SEGUROS"])
def test_desactivar_automatico_sin_plantilla(repo, conn, codigo):
    repo.tipo = _tipo(Codigo=codigo, TienePlantillaVigente=0)

    tipo = _editar_tipo(conn, estado="Inactivo")

    assert tipo["estado"] == "Inactivo"
    assert repo.tipos_escritos[0]["estado"] == "I"
    (evento,) = _eventos_encolados(conn)
    assert evento["cambios"] == {
        "antes": {"estado": "Activo"},
        "despues": {"estado": "Inactivo"},
    }


@pytest.mark.parametrize("codigo", [TIPO_ASIENTO_MANUAL, "MANUAL_RECLASIFICACION"])
def test_desactivar_tipo_protegido_es_409(repo, conn, eventos_auditados, codigo):
    repo.tipo = _manual(codigo)

    with pytest.raises(HTTPException) as error:
        _editar_tipo(conn, estado="Inactivo")

    assert _problema(error) == (
        409,
        "TIPO_ASIENTO_PROTEGIDO",
        "El sistema usa este tipo de asiento y no se puede desactivar.",
    )
    assert repo.tipos_escritos == []
    (evento,) = eventos_auditados
    assert "motivo=TIPO_ASIENTO_PROTEGIDO" in evento.descripcion


def test_tipos_protegidos_son_los_que_el_sistema_busca_por_codigo():
    assert tipos_conceptos.TIPOS_PROTEGIDOS == {
        "ASIENTO_MANUAL",
        "MANUAL_APERTURA",  # E4-08 (#386): asiento de apertura
        "MANUAL_RECLASIFICACION",
    }


def test_desactivar_otro_manual(repo, conn):
    repo.tipo = _manual("MANUAL_GENERAL")

    assert _editar_tipo(conn, estado="Inactivo")["estado"] == "Inactivo"


def test_tipo_protegido_si_se_renombra(repo, conn):
    repo.tipo = _manual(TIPO_ASIENTO_MANUAL)

    assert _editar_tipo(conn, nombre="Asiento manual general")["nombre"] == (
        "Asiento manual general"
    )


@pytest.mark.parametrize("vigente", [0, 1])
def test_activar_no_tiene_bloqueo(repo, conn, vigente):
    repo.tipo = _tipo(Estado="I", TienePlantillaVigente=vigente)

    assert _editar_tipo(conn, estado="Activo")["estado"] == "Activo"
    assert repo.tipos_escritos[0]["estado"] == "A"


def test_ya_inactivo_no_escribe_aunque_tenga_plantilla(repo, conn, eventos_auditados):
    repo.tipo = _tipo(Estado="I")

    assert _editar_tipo(conn, estado="Inactivo")["estado"] == "Inactivo"
    _sin_escrituras(repo, conn, eventos_auditados)


def test_valores_identicos_responden_200_sin_escribir_ni_evento(
    repo, conn, eventos_auditados
):
    # El esquema recorta los espacios: el nombre queda igual al actual
    tipo = _editar_tipo(
        conn,
        nombre="  Depósito en ventanilla ",
        descripcion="Depósito de efectivo",
        estado="Activo",
        requiere_aprobacion=False,
    )

    assert tipo["nombre"] == "Depósito en ventanilla"
    _sin_escrituras(repo, conn, eventos_auditados)


def test_error_de_bd_al_editar_tipo_se_traduce_y_queda_auditado(
    repo, conn, eventos_auditados
):
    repo.error_update = _error_bd(57001)

    with pytest.raises(HTTPException) as error:
        _editar_tipo(conn, nombre="Otro")

    assert _problema(error)[:2] == (409, "REGISTRO_INMUTABLE")
    (evento,) = eventos_auditados
    assert evento.resultado == "Fallido"


# ---------------------------------------------------------------------------
# GET /conceptos
# ---------------------------------------------------------------------------


def test_listar_conceptos(repo, conn):
    assert tipos_conceptos.listar_conceptos(cast(Connection, conn)) == [
        {
            "id_concepto_contable": 3,
            "codigo": "AJUSTE_FALTANTE",
            "detalle": "Ajuste por faltante",
            "estado": "Activo",
            "tiene_asientos": True,
        }
    ]


# ---------------------------------------------------------------------------
# POST /conceptos
# ---------------------------------------------------------------------------


def _crear(conn: MagicMock, codigo: str = "AJUSTE_FX") -> dict[str, Any]:
    return tipos_conceptos.crear_concepto(
        cast(Connection, conn),
        ConceptoContableCrear(codigo=codigo, detalle="Ajuste cambiario"),
        _USUARIO,
        _IP,
    )


def test_crear_concepto(repo, conn, eventos_auditados):
    concepto = _crear(conn)

    assert concepto == {
        "id_concepto_contable": 40,
        "codigo": "AJUSTE_FX",
        "detalle": "Ajuste cambiario",
        "estado": "Activo",
        "tiene_asientos": False,
    }
    assert repo.insertados == [("AJUSTE_FX", "Ajuste cambiario")]
    (evento,) = _eventos_encolados(conn)
    assert evento["codigo"] == "CON_CONCEPTO_CREADO"
    assert evento["tablaAfectada"] == "Contabilidad.ConceptoContable"
    assert evento["idObjetivo"] == "40"
    assert evento["cambios"]["despues"]["estado"] == "Activo"
    assert eventos_auditados == []  # el éxito va solo por la bandeja


def test_crear_concepto_duplicado_no_inserta(repo, conn, eventos_auditados):
    repo.existe_codigo = True

    with pytest.raises(HTTPException) as error:
        _crear(conn, "AJUSTE_FALTANTE")

    assert _problema(error) == (
        409,
        "CONCEPTO_DUPLICADO",
        "Ya existe un concepto contable con ese código.",
    )
    assert repo.insertados == []
    (evento,) = eventos_auditados
    assert (evento.accion, evento.resultado) == ("CON_CONCEPTO_CREADO", "Fallido")


@pytest.mark.parametrize("numero", [2627, 2601])
def test_crear_concepto_en_carrera_es_409(repo, conn, numero):
    repo.error_insert = _error_bd(numero, "UQ_ConceptoContable_Codigo")

    with pytest.raises(HTTPException) as error:
        _crear(conn)

    assert _problema(error)[:2] == (409, "CONCEPTO_DUPLICADO")


def test_crear_concepto_otro_error_de_bd_no_es_duplicado(repo, conn):
    repo.error_insert = _error_bd(547, "FK_Otra")

    with pytest.raises(HTTPException) as error:
        _crear(conn)

    assert _problema(error)[1] != "CONCEPTO_DUPLICADO"


# ---------------------------------------------------------------------------
# PATCH /conceptos/{id}
# ---------------------------------------------------------------------------


def test_editar_concepto_inexistente_es_404(repo, conn, eventos_auditados):
    repo.concepto = None

    with pytest.raises(HTTPException) as error:
        _editar_concepto(conn, estado="Inactivo")

    assert _problema(error) == (
        404,
        "CONCEPTO_NO_ENCONTRADO",
        "El concepto contable no existe.",
    )
    (evento,) = eventos_auditados
    assert (evento.accion, evento.resultado) == ("CON_CONCEPTO_EDITADO", "Fallido")


def test_concepto_con_asientos_se_desactiva(repo, conn):
    """Criterio 3: no se borra; se desactiva aunque tenga asientos."""
    concepto = _editar_concepto(conn, estado="Inactivo")

    assert concepto["estado"] == "Inactivo"
    assert concepto["tiene_asientos"] is True
    assert repo.conceptos_escritos == [
        {"detalle": "Ajuste por faltante", "estado": "Inactivo"}
    ]


def test_editar_detalle_del_concepto_queda_auditado(repo, conn):
    _editar_concepto(conn, detalle="Ajuste por faltante de caja")

    (evento,) = _eventos_encolados(conn)
    assert evento["codigo"] == "CON_CONCEPTO_EDITADO"
    assert evento["idObjetivo"] == "3"
    assert evento["cambios"]["antes"] == {"detalle": "Ajuste por faltante"}
    assert evento["cambios"]["despues"] == {"detalle": "Ajuste por faltante de caja"}


def test_concepto_identico_no_escribe_ni_audita(repo, conn, eventos_auditados):
    _editar_concepto(conn, detalle="Ajuste por faltante", estado="Activo")

    _sin_escrituras(repo, conn, eventos_auditados)


def test_activar_concepto(repo, conn):
    repo.concepto = _concepto(Estado="Inactivo")

    assert _editar_concepto(conn, estado="Activo")["estado"] == "Activo"


# ---------------------------------------------------------------------------
# SQL del repositorio
# ---------------------------------------------------------------------------


def _sin_espacios(sql: str) -> str:
    return " ".join(sql.split())


def test_plantilla_vigente_cuenta_plantilla_asiento_no_vencida_y_boveda():
    for sql in (repositorio._TIPOS, repositorio._TIPO_BLOQUEADO):
        texto = _sin_espacios(sql)
        assert "p.Estado = 1" in texto
        assert "(p.VigenciaHasta IS NULL OR p.VigenciaHasta >= :fecha)" in texto
        # Las programadas también cuentan: no se filtra por VigenciaDesde
        assert "VigenciaDesde" not in texto
        assert "Contabilidad.PlantillaBoveda b" in texto


def test_holdlock_solo_en_la_lectura_con_bloqueo():
    bloqueada = _sin_espacios(repositorio._TIPO_BLOQUEADO)
    listado = _sin_espacios(repositorio._TIPOS)

    assert "Contabilidad.PlantillaBoveda b WITH (HOLDLOCK)" in bloqueada
    assert "Contabilidad.PlantillaAsiento p WITH (HOLDLOCK)" in bloqueada
    assert "Contabilidad.TiposAsiento t WITH (UPDLOCK, HOLDLOCK)" in bloqueada
    assert "HOLDLOCK" not in listado
    assert "UPDLOCK" not in listado


def test_repositorio_pasa_la_fecha_y_el_id_como_parametros():
    conexion = MagicMock()
    conexion.execute.return_value.mappings.return_value.first.return_value = None

    assert repositorio.bloquear_tipo(cast(Connection, conexion), 7, _HOY) is None
    (args, _) = conexion.execute.call_args
    assert args[1] == {"id": 7, "fecha": _HOY}


def test_alta_de_concepto_usa_output_into():
    conexion = MagicMock()
    conexion.execute.return_value.scalar_one.return_value = 40

    assert repositorio.insertar_concepto(cast(Connection, conexion), "A", "B") == 40
    sql = _sin_espacios(str(conexion.execute.call_args[0][0]))
    assert "OUTPUT inserted.IdConceptoContable INTO @nuevo" in sql
    assert "VALUES (:codigo, :detalle, 'Activo')" in sql


# ---------------------------------------------------------------------------
# Por HTTP: el usuario y la IP llegan al servicio y el error sale en ProblemDetails
# ---------------------------------------------------------------------------


@pytest.fixture
def client(conn, monkeypatch):
    from fastapi.testclient import TestClient

    from app.core.database.db import cooperativa
    from app.core.security import plataforma
    from app.main import app
    from tests.sesion import simular_sesion

    # Editar un tipo de asiento (catálogo común) pide la concesión de plataforma
    monkeypatch.setattr(plataforma, "_consultar", lambda _id: True)
    app.dependency_overrides[cooperativa] = lambda: conn
    simular_sesion(app, usuario_con_roles("CONTADOR"))
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_http_desactivar_asiento_manual_es_409(client, repo, eventos_auditados):
    repo.tipo = _manual(TIPO_ASIENTO_MANUAL)

    r = client.patch(
        "/api/v1/contabilidad/tipos-asiento/7", json={"estado": "Inactivo"}
    )

    assert r.status_code == 409
    assert r.json()["code"] == "TIPO_ASIENTO_PROTEGIDO"
    assert r.headers["content-type"].startswith("application/problem+json")
    (evento,) = eventos_auditados
    assert evento.accion == "CON_TIPO_ASIENTO_EDITADO"


def test_http_crear_concepto_es_201(client, repo, conn):
    r = client.post(
        "/api/v1/contabilidad/conceptos",
        json={"codigo": "AJUSTE_FX", "detalle": "Ajuste cambiario"},
    )

    assert r.status_code == 201
    assert r.json() == {
        "idConceptoContable": 40,
        "codigo": "AJUSTE_FX",
        "detalle": "Ajuste cambiario",
        "estado": "Activo",
        "tieneAsientos": False,
    }
    (evento,) = _eventos_encolados(conn)
    assert evento["codigo"] == "CON_CONCEPTO_CREADO"
    # La IP la resuelve ip_cliente (sin proxy de confianza en la prueba)
    assert evento["origen"] == "desconocida"
