from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.core.database import entidad
from app.modules.aprobaciones.identidad import Actor
from app.modules.auth import control_personal as control
from app.modules.auth import fallos_personal as fallos
from app.modules.parametros import personal


def test_intentos_y_bloqueo_1069():
    assert personal.LIMITES[personal.INTENTOS] == (1, 3, 3)
    assert personal.LIMITES[personal.BLOQUEO][:1] == (30,)
    assert control._limites((None, None, None, None)).intentos == 3
    for valor in (4, 5, 6):
        with pytest.raises(HTTPException) as error:
            personal.validar(personal.INTENTOS, valor)
        assert error.value.status_code == 422


@pytest.mark.parametrize("clave", personal.LIMITES)
def test_limites(clave):
    bajo, alto, normal = personal.LIMITES[clave]
    for v in (bajo, alto, normal):
        assert personal.validar(clave, v) == v
    for v in (bajo - 1, alto + 1, True, str(normal), None):
        with pytest.raises(HTTPException):
            personal.validar(clave, v)


@pytest.mark.parametrize(
    "roles,permisos,actor",
    [
        ((), [control.PERMISO], 8),
        (("ADMIN",), [], 8),
        (("ADMIN",), [control.PERMISO], 7),
    ],
)
def test_no_autodesbloqueo(roles, permisos, actor):
    with pytest.raises(HTTPException) as error:
        control.desbloquear(
            Actor("user_x", "org_1", None, actor, roles, frozenset(permisos), ()),
            7,
            control.DesbloqueoPersonal(referencia="CASO-123"),
            None,
        )
    assert error.value.status_code == 403


def test_no_atribuir_fallos_ambiguos(monkeypatch):
    conn = Mock()
    procesar = Mock(return_value=True)
    monkeypatch.setattr(fallos, "procesar", procesar)
    monkeypatch.setattr(
        fallos, "get_settings", lambda: Mock(workos_client_id="client_1")
    )
    correcto = {
        "user_id": "user_a",
        "organization_id": "org_a",
        "client_id": "client_1",
    }
    ahora = datetime.now(UTC)
    ev = fallos.EventoProveedor(
        id="event_abc",
        event="authentication.password_failed",
        created_at=ahora,
        data=correcto,
        context={"client_id": "client_1"},
    )
    with entidad.en_entidad(entidad.Entidad(1, "org_a")):
        for contexto in ({}, {"client_id": "client_2"}):
            assert not fallos.contabilizar(
                conn, ev.model_copy(update={"context": contexto})
            )
        for datos in (
            {"email": "a@example.org"},
            {"user_id": "user_a"},
            dict(correcto, user_id=None),
            dict(correcto, organization_id="org_b"),
            dict(correcto, client_id="client_b"),
        ):
            assert not fallos.contabilizar(conn, ev.model_copy(update={"data": datos}))
        for delta in (-31, 1):
            assert not fallos.contabilizar(
                conn,
                ev.model_copy(update={"created_at": ahora + timedelta(minutes=delta)}),
            )
        procesar.assert_not_called()
        assert fallos.contabilizar(conn, ev)
        procesar.assert_called_once_with(
            conn, "event_abc", "user_a", True, origen=ahora.replace(tzinfo=None)
        )


@pytest.mark.parametrize("sujeto,interno", [("user_admin", 12), ("user_otro", 11)])
def test_politica_no_admite_autoaprobacion(monkeypatch, sujeto, interno):
    from unittest.mock import MagicMock

    from app.modules.aprobaciones.auditoria import ContextoAuditoria
    from app.modules.aprobaciones.manejadores import registro_inicial
    from app.modules.aprobaciones.servicio import Servicio

    actor = Actor(
        "user_admin",
        "org_1",
        None,
        11,
        ("ADMIN",),
        frozenset({"parametros:aprobar"}),
        (),
    )
    servicio = Servicio(MagicMock(), MagicMock(), registro_inicial())
    monkeypatch.setattr(
        "app.modules.aprobaciones.servicio.repo.obtener",
        lambda *_: {
            "IdAgencia": None,
            "SolicitadoPor": sujeto,
            "IdInternoSolicitante": interno,
            "CodigoTransaccion": "PAR-EDITAR",
            "TipoObjetivo": "Parametro",
            "IdObjetivo": personal.INTENTOS,
        },
    )
    intento = Mock()
    monkeypatch.setattr(servicio, "_intento_propio", intento)
    with pytest.raises(HTTPException) as error:
        servicio.aprobar(actor, 1, "Revisado", ContextoAuditoria())
    assert error.value.status_code == 403
    intento.assert_called_once()


def test_catalogo_respeta_tope_de_sesion():
    from datetime import date

    from app.modules.parametros.mantenimiento import presentar

    actor = Actor("user_admin", "org_1", None, 11, ("ADMIN",), frozenset(), ())
    p = {
        "Clave": personal.INACTIVIDAD,
        "Modulo": "Seguridad",
        "Descripcion": "Inactividad",
        "TipoDato": "Entero",
        "Unidad": "min",
        "ValorMinimo": 5,
        "ValorMaximo": 60,
        "EsSensible": True,
        "AdmiteAgencia": False,
        "Estado": "A",
        "ValoresPermitidos": None,
    }
    assert presentar(p, [], None, date(2026, 12, 28), actor, {})["maximo"] == "15"
