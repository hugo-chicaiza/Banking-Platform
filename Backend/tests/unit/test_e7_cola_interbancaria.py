"""La correlación y la cola conservan identidad, alcance y propiedad del trabajo."""

from datetime import date
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException

from app.modules.aprobaciones.servicio import causa
from app.modules.interbancarias import trabajos
from app.modules.interbancarias.correlacion import Correlacion, Decision
from app.modules.interbancarias.modelos import Intencion


@pytest.fixture
def intencion():
    return Intencion(
        "org",
        "001",
        uuid4(),
        "TIB-ORDEN",
        "ORDEN",
        "50",
        "solicitante",
        date(2026, 12, 12),
        {"monto": "42.00"},
        True,
    )


def test_correlacion_recupera_la_solicitud_original_y_rechaza_otra_huella(intencion):
    conn = Mock()
    bind = Correlacion(intencion)
    lectura = conn.execute.return_value.mappings.return_value.one_or_none
    lectura.return_value = None
    assert bind.recuperar(conn) is None

    conn.execute.return_value.rowcount = 1
    bind.vincular(conn, 70)
    assert conn.execute.call_args.args[1] == intencion.parametros() | {
        "solicitud": 70,
        "cerrada": False,
    }
    fila = {
        "Huella": intencion.parametros()["huella"],
        "Cerrada": False,
        "IdSolicitud": 70,
        "Estado": "Ejecutada",
        "CodigoError": None,
        "ResueltoPor": "tercero",
        "IdInternoResolutor": 12,
    }
    lectura.return_value = fila
    assert bind.recuperar(conn) == 70
    assert bind.decision(conn) == Decision(
        70, "Ejecutada", actor="tercero", id_actor=12
    )
    conn.execute.reset_mock()
    assert bind.cerrar_sin_publicar(conn).id_solicitud == 70
    conn.execute.assert_called_once()

    lectura.return_value = fila | {"Huella": bytes(32)}
    with pytest.raises(HTTPException) as error:
        bind.recuperar(conn)
    assert causa(error.value)[0] == "CORRELACION_INCOMPATIBLE"
    conn.execute.return_value.rowcount = 0
    with pytest.raises(HTTPException) as error:
        bind.vincular(conn, 71)
    assert causa(error.value)[0] == "CORRELACION_INCOMPATIBLE"


def test_cancelar_antes_de_publicar_bloquea_el_reintento_de_alta(intencion):
    conn = Mock()
    bind = Correlacion(intencion)
    cursor = conn.execute.return_value
    lectura = cursor.mappings.return_value.one_or_none
    lectura.return_value = None
    cursor.rowcount = 1
    assert bind.cerrar_sin_publicar(conn) == Decision(None, "Cancelada")
    assert conn.execute.call_args.args[1]["solicitud"] is None
    assert conn.execute.call_args.args[1]["cerrada"] is True
    lectura.return_value = {"Cerrada": True, "Huella": intencion.parametros()["huella"]}
    conn.execute.reset_mock()
    with pytest.raises(HTTPException) as error:
        bind.recuperar(conn)
    assert causa(error.value)[0] == "CORRELACION_CANCELADA"
    conn.execute.assert_called_once()


def test_encolar_reutiliza_clave_sin_admitir_otro_contenido(intencion):
    conn = Mock()
    cursor = conn.execute.return_value
    lectura = cursor.mappings.return_value.one_or_none
    lectura.return_value = None
    cursor.scalar_one.return_value = 25
    assert trabajos.encolar(conn, intencion, "Reintegrar") == 25
    assert conn.execute.call_args.args[1] == intencion.parametros() | {
        "tipo": "Reintegrar"
    }
    lectura.return_value = {"IdTrabajo": 25, "Huella": intencion.parametros()["huella"]}
    conn.execute.reset_mock()
    assert trabajos.encolar(conn, intencion, "Reintegrar") == 25
    conn.execute.assert_called_once()
    lectura.return_value = {"IdTrabajo": 25, "Huella": bytes(32)}
    with pytest.raises(HTTPException) as error:
        trabajos.encolar(conn, intencion, "Reintegrar")
    assert causa(error.value)[0] == "CORRELACION_INCOMPATIBLE"


def test_toma_reconstruye_intencion_y_cercado_impide_confirmar_trabajo_ajeno(intencion):
    conn = Mock()
    cursor = conn.execute.return_value
    lectura = cursor.mappings.return_value.one_or_none
    with pytest.raises(ValueError):
        trabajos.tomar(conn, "org", 0)
    conn.execute.assert_not_called()
    lectura.return_value = None
    assert trabajos.tomar(conn, "org", 60) is None
    lectura.return_value = {
        "IdTrabajo": 25,
        "Tipo": "Reintegrar",
        "IdOrganizacion": intencion.organizacion,
        "IdAgencia": intencion.agencia,
        "Correlacion": str(intencion.correlacion),
        "Operacion": intencion.operacion,
        "TipoObjetivo": intencion.tipo_objetivo,
        "IdObjetivo": intencion.id_objetivo,
        "Actor": intencion.actor,
        "FechaNegocio": intencion.fecha,
        "Contenido": intencion.parametros()["contenido"],
        "Obligacion": 1,
        "Intentos": 3,
        "Huella": intencion.parametros()["huella"],
    }
    tomado = trabajos.tomar(conn, "org", 60)
    assert tomado is not None and tomado.intencion == intencion and tomado.intentos == 3
    args = conn.execute.call_args.args[1]
    assert args == {"org": "org", "token": tomado.token, "segundos": 60}
    assert str(UUID(tomado.token)) == tomado.token
    conn.scalar.return_value = None
    assert not trabajos.vigente(conn, tomado)
    assert conn.scalar.call_args.args[1] == {
        "org": "org",
        "id": 25,
        "token": tomado.token,
    }
    cursor.rowcount = 0
    assert not trabajos.resolver(conn, tomado, estado="Hecho")
    assert conn.execute.call_args.args[1]["token"] == tomado.token
    cursor.rowcount = 1
    assert trabajos.resolver(conn, tomado, estado="Pendiente", demora=16, fallo=True)
    assert conn.execute.call_args.args[1]["fallo"] == 1
    assert conn.execute.call_args.args[1]["demora"] == 16


def test_reactivacion_se_limita_a_la_agencia_y_deja_evidencia(intencion):
    conn = Mock()
    with pytest.raises(ValueError):
        trabajos.reactivar(conn, 25, "org", "002", "", "motivo")
    conn.execute.assert_not_called()
    cursor = conn.execute.return_value
    cursor.scalar_one_or_none.return_value = None
    assert not trabajos.reactivar(conn, 25, "org", "002", "revisor", "motivo")
    assert conn.execute.call_args.args[1] == {"org": "org", "agencia": "002", "id": 25}
    cursor.scalar_one_or_none.return_value = intencion.correlacion
    assert trabajos.reactivar(conn, 25, "org", "001", "revisor", "motivo")
    assert conn.execute.call_args.args[1] == {
        "org": "org",
        "agencia": "001",
        "id": 25,
        "actor": "revisor",
        "motivo": "motivo",
        "correlacion": str(intencion.correlacion),
    }
