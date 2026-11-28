"""E5-06: turno único de evaluación de riesgo y reevaluación autorizada.

SQL del repositorio y rutas nuevas, sin base de datos real.
"""

from datetime import date
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.modules.aprobaciones.contratos import SolicitudAceptada
from app.modules.aprobaciones.registro import Objetivo
from app.modules.clientes import repository, router, service
from app.modules.clientes.aprobacion_reevaluacion_riesgo import ReevaluacionRiesgo
from app.modules.clientes.schemas import (
    EstadoEvaluacionRiesgo,
    SolicitudReevaluacionRiesgo,
)
from tests.sesion import USUARIO

HOY = date(2026, 11, 28)


def _conn(filas: list[dict[str, Any]] | None = None) -> MagicMock:
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value = filas or []
    return conn


def _sql(conn: MagicMock, llamada: int = 0) -> tuple[str, dict[str, Any]]:
    args = conn.execute.call_args_list[llamada].args
    return str(args[0]), args[1]


def test_tipos_antecedente_activos_usa_parametro_expandible():
    assert repository.tipos_antecedente_activos(_conn(), []) == []
    fila = {
        "id_tipo_antecedente": 2,
        "categoria": "Critico",
        "impide_vinculacion": True,
    }
    conn = _conn([fila])
    assert repository.tipos_antecedente_activos(conn, [2, 5]) == [fila]
    sql, params = _sql(conn)
    assert "Estado = 'Activo'" in sql
    assert params == {"ids": [2, 5]}


@pytest.mark.parametrize(
    ("filas", "esperado"),
    [
        ([{"evaluado": 1, "id_apertura": 4}], {"evaluado": True, "id_apertura": 4}),
        (
            [{"evaluado": 0, "id_apertura": None}],
            {"evaluado": False, "id_apertura": None},
        ),
        ([], {"evaluado": False, "id_apertura": None}),
    ],
)
def test_estado_evaluacion_riesgo_del_repositorio(filas, esperado):
    conn = _conn(filas)
    assert repository.estado_evaluacion_riesgo(conn, 10) == esperado
    sql, params = _sql(conn)
    assert "Clientes.RiesgoReevaluacion" in sql and "UPDLOCK" in sql
    assert params == {"id_cliente": 10}


def test_registrar_intento_devuelve_el_id_y_falla_sin_fila():
    conn = _conn([{"id_intento": 9}])
    assert repository.registrar_intento_riesgo(conn, 10, 3, 12) == 9
    assert _sql(conn)[1] == {"id_cliente": 10, "id_apertura": 3, "evaluador": 12}
    with pytest.raises(RuntimeError, match="intento"):
        repository.registrar_intento_riesgo(_conn([]), 10, None, 12)


def test_vincular_liberar_y_abrir_reevaluacion():
    conn = _conn()
    repository.vincular_intento_riesgo(conn, 9, id_solicitud=40)
    sql, params = _sql(conn)
    assert "UPDATE Clientes.RiesgoEvaluacionIntento" in sql
    assert params == {"id_intento": 9, "id_evaluacion": None, "id_solicitud": 40}

    repository.liberar_intento_riesgo(conn, 9)
    sql, params = _sql(conn, 1)
    assert "DELETE FROM Clientes.RiesgoEvaluacionIntento" in sql
    assert "IdEvaluacion IS NULL AND IdSolicitud IS NULL" in sql
    assert params == {"id_intento": 9}

    repository.registrar_reevaluacion_riesgo(
        conn, 10, motivo="Nuevo certificado", solicitado_por=12, id_solicitud=50
    )
    sql, params = _sql(conn, 2)
    assert "INSERT INTO Clientes.RiesgoReevaluacion" in sql
    assert params == {
        "id_cliente": 10,
        "motivo": "Nuevo certificado",
        "solicitado_por": 12,
        "id_solicitud": 50,
    }


def _request() -> Request:
    return Request({"type": "http", "client": ("192.0.2.10", 1), "headers": []})


def test_ruta_estado_delega_en_el_servicio(monkeypatch):
    estado = EstadoEvaluacionRiesgo(puede_evaluar=False, motivo="REQUIERE_REEVALUACION")
    monkeypatch.setattr(service, "estado_evaluacion_riesgo", lambda _c, _i: estado)
    assert router.consultar_estado_evaluacion_riesgo(10, MagicMock()) is estado


def test_ruta_reevaluacion_envia_a_la_cola(monkeypatch):
    cola = MagicMock()
    cola.solicitar.return_value = 61
    monkeypatch.setattr(router.aprobaciones, "servicio", lambda: cola)
    monkeypatch.setattr(router.aprobaciones, "actual", lambda _u: MagicMock())
    monkeypatch.setattr(router.aprobaciones, "contexto", lambda _r, _u: MagicMock())
    monkeypatch.setattr(
        service, "_validar_cliente_existe", lambda _c, _i: {"estado": "Activo"}
    )
    monkeypatch.setattr(
        repository,
        "estado_evaluacion_riesgo",
        lambda _c, _i: {"evaluado": True, "id_apertura": None},
    )
    resultado = router.solicitar_reevaluacion_riesgo(
        10,
        SolicitudReevaluacionRiesgo(motivo="  Nuevo certificado del cliente  "),
        _request(),
        USUARIO,
        12,
        MagicMock(),
    )
    assert isinstance(resultado, SolicitudAceptada)
    assert resultado.id_solicitud == 61
    args = cola.solicitar.call_args.args
    assert args[1] == "CLI-REEVALUAR-RIESGO"
    assert (args[2].tipo, args[2].id) == ("ClienteReevaluacionRiesgo", "10")
    assert args[3] == {
        "motivo": "Nuevo certificado del cliente",
        "solicitadoPor": 12,
        "direccionIp": "192.0.2.10",
    }


def test_motivo_de_reevaluacion_corto_se_rechaza():
    with pytest.raises(ValueError):
        SolicitudReevaluacionRiesgo(motivo="   corto   ")


def test_pep_sin_poder_leer_lo_registrado_no_se_confirma(monkeypatch):
    """El vínculo con la solicitud falla: la transacción se revierte y sale el error."""
    conn = MagicMock()
    conn.commit.side_effect = [None, RuntimeError("Fallo simulado")]
    monkeypatch.setattr(
        service, "_validar_cliente_existe", lambda _c, _i, **_k: {"estado": "Activo"}
    )
    monkeypatch.setattr(service.general, "valor", lambda *_: 12)
    monkeypatch.setattr(
        repository,
        "estado_evaluacion_riesgo",
        lambda _c, _i: {"evaluado": False, "id_apertura": None},
    )
    monkeypatch.setattr(repository, "registrar_intento_riesgo", lambda *_: 5)
    monkeypatch.setattr(repository, "vincular_intento_riesgo", MagicMock())
    solicitar = MagicMock(return_value=SolicitudAceptada(id_solicitud=7))
    with pytest.raises(RuntimeError, match="Fallo simulado"):
        service.registrar_evaluacion_riesgo(
            conn,
            10,
            service.RiesgoCreate.model_validate({"esPEP": True}),
            12,
            "192.0.2.10",
            solicitar=solicitar,
        )
    conn.rollback.assert_called()


def test_liberar_turno_que_falla_conserva_el_error_original(monkeypatch):
    conn = MagicMock()
    monkeypatch.setattr(
        service, "_validar_cliente_existe", lambda _c, _i, **_k: {"estado": "Activo"}
    )
    monkeypatch.setattr(service.general, "valor", lambda *_: 12)
    monkeypatch.setattr(
        repository,
        "estado_evaluacion_riesgo",
        lambda _c, _i: {"evaluado": False, "id_apertura": None},
    )
    monkeypatch.setattr(repository, "registrar_intento_riesgo", lambda *_: 5)
    monkeypatch.setattr(
        repository, "liberar_intento_riesgo", MagicMock(side_effect=RuntimeError("bd"))
    )
    original = HTTPException(409, "pendiente")
    with pytest.raises(HTTPException) as exc:
        service.registrar_evaluacion_riesgo(
            conn,
            10,
            service.RiesgoCreate.model_validate({"esPEP": True}),
            12,
            "192.0.2.10",
            solicitar=MagicMock(side_effect=original),
        )
    assert exc.value is original
    conn.rollback.assert_called()


def _contenido_riesgo(**cambios: Any) -> service.ContenidoRiesgo:
    return service.ContenidoRiesgo.model_validate(
        {
            "nivelRiesgoLAFT": "Medio",
            "esPEP": False,
            "resultadoEvaluacion": "Aprobado",
            "evaluador": 12,
            "direccionIp": "192.0.2.10",
            **cambios,
        }
    )


@pytest.mark.parametrize(
    ("cambios", "catalogo", "parametro", "code"),
    [
        ({"tieneAntecedentes": True}, None, 12, "ANTECEDENTE_REQUERIDO"),
        (
            {"tieneAntecedentes": True, "idTipoAntecedente": 2},
            None,
            12,
            "CATALOGO_INVALIDO",
        ),
        (
            {"tieneAntecedentes": True, "idTipoAntecedente": 2},
            {"impide_vinculacion": True},
            12,
            "ANTECEDENTE_IMPIDE_VINCULACION",
        ),
        ({}, None, HTTPException(404, "no"), "PARAMETRO_NO_DISPONIBLE"),
        ({}, None, 0, "PARAMETRO_INVALIDO"),
        ({}, None, "12", "PARAMETRO_INVALIDO"),
    ],
)
def test_validar_datos_riesgo_rechaza_lo_incoherente(
    monkeypatch, cambios, catalogo, parametro, code
):
    """La solicitud PEP congelada se revalida al aprobarse (cola E0-08)."""
    monkeypatch.setattr(repository, "tipo_antecedente_activo", lambda _c, _i: catalogo)

    def valor(*_: Any) -> Any:
        if isinstance(parametro, HTTPException):
            raise parametro
        return parametro

    monkeypatch.setattr(service.general, "valor", valor)
    with pytest.raises(HTTPException) as exc:
        service.validar_datos_riesgo(MagicMock(), _contenido_riesgo(**cambios), HOY)
    assert exc.value.status_code in (422, 503)
    detalle: Any = exc.value.detail
    assert detalle["code"] == code


def test_validar_datos_riesgo_propaga_otros_errores_del_parametro(monkeypatch):
    def valor(*_: Any) -> Any:
        raise HTTPException(500, "caido")

    monkeypatch.setattr(service.general, "valor", valor)
    with pytest.raises(HTTPException) as exc:
        service.validar_datos_riesgo(MagicMock(), _contenido_riesgo(), HOY)
    assert exc.value.status_code == 500


def test_evaluacion_que_habilita_al_cliente_relee_y_audita(
    monkeypatch, eventos_auditados
):
    from tests.unit.test_clientes_riesgo_aprobacion import _riesgo_row

    monkeypatch.setattr(
        service, "_validar_cliente_existe", lambda _c, _i, **_k: {"estado": "Pendiente"}
    )
    monkeypatch.setattr(service.general, "valor", lambda *_: 36)
    monkeypatch.setattr(
        repository,
        "estado_evaluacion_riesgo",
        lambda _c, _i: {"evaluado": False, "id_apertura": None},
    )
    monkeypatch.setattr(repository, "registrar_intento_riesgo", lambda *_: 5)
    monkeypatch.setattr(repository, "vincular_intento_riesgo", MagicMock())
    monkeypatch.setattr(
        repository, "insertar_evaluacion_riesgo", lambda *_a, **_k: _riesgo_row()
    )
    monkeypatch.setattr(
        repository,
        "listar_evaluaciones_riesgo",
        lambda *_a, **_k: [_riesgo_row(estado_cliente="Activo")],
    )
    monkeypatch.setattr(service, "activar_si_cumple", lambda *_a, **_k: True)
    resultado = service.registrar_evaluacion_riesgo(
        MagicMock(),
        10,
        service.RiesgoCreate.model_validate({"esPEP": False}),
        12,
        "1.1.1.1",
    )
    assert isinstance(resultado, service.RiesgoRegistrado)
    assert resultado.estado_cliente == "Activo"
    assert {e.accion for e in eventos_auditados} >= {
        "CLI_RIESGO_EVALUADO",
        "CLI_HABILITADO",
    }


@pytest.mark.parametrize(
    ("objetivo", "fila", "status"),
    [
        (Objetivo("ClienteReevaluacionRiesgo", "abc", None), None, 422),
        (Objetivo("ClienteReevaluacionRiesgo", "10", "001"), None, 422),
        (Objetivo("ClienteReevaluacionRiesgo", "10", None), None, 404),
    ],
)
def test_reevaluacion_objetivo_invalido_o_cliente_inexistente(
    monkeypatch, objetivo, fila, status
):
    monkeypatch.setattr(repository, "bloquear_cliente", lambda _c, _i: fila)
    with pytest.raises(HTTPException) as exc:
        ReevaluacionRiesgo().version(MagicMock(), objetivo)
    assert exc.value.status_code == status
