from datetime import date
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.modules.aprobaciones.congelacion import congelar
from app.modules.aprobaciones.identidad import Actor
from app.modules.auth import directorio as d

ALTA = {
    "accion": "Alta",
    "alta": {
        "username": "jperez",
        "nombres": "Juan",
        "apellidos": "Pérez",
        "email": "juan@example.com",
        "cedula": "1710034065",
        "idAgencia": "002",
        "rol": "CAJERO",
    },
}
CAMBIO = {
    "accion": "Cambio",
    "usuario": 7,
    "roles": ["ADMIN"],
    "soporte": True,
    "desde": "2026-12-01T00:00:00Z",
    "hasta": "2099-12-31T00:00:00Z",
}
BAJA = {"accion": "Baja", "usuario": 7}


@pytest.mark.parametrize(
    "datos",
    [
        {"accion": "Alta"},
        BAJA | {"roles": ["ADMIN"]},
        CAMBIO | {"desde": None},
        CAMBIO | {"roles": ["ADMIN", "ADMIN"]},
        CAMBIO | {"hasta": "2020-01-01T00:00:00Z"},
        CAMBIO | {"usuario": None},
        CAMBIO | {"roles": []},
        CAMBIO | {"roles": None},
        BAJA | {"idEntidad": 2},
    ],
)
def test_contratos_invalidos(datos):
    with pytest.raises(ValidationError):
        d.Movimiento.model_validate(datos)


@pytest.fixture
def entorno(monkeypatch):
    motor = MagicMock()
    conn = motor.begin.return_value.__enter__.return_value
    monkeypatch.setattr(d, "get_engine", lambda _: motor)
    monkeypatch.setattr(d, "id_actual", lambda: 1)
    monkeypatch.setattr(d, "get_organizacion_id", lambda: "org_1")
    monkeypatch.setattr(d.acceso_personal, "evento", MagicMock())
    monkeypatch.setattr(d.acceso_personal, "despachar", lambda: 0)
    monkeypatch.setattr(d.audit, "registrar_en_transaccion", MagicMock())
    monkeypatch.setattr(d.politica_roles, "vigente", MagicMock())
    monkeypatch.setattr(d, "jornada_abierta_de_usuario", lambda *a, **kw: False)
    monkeypatch.setattr(d.agencias_repository, "asignaciones", lambda *_: ["002"])
    monkeypatch.setattr(d.aprobacion_alta, "_validar_alta", MagicMock())
    for nombre in (
        "bloquear_corte_caja",
        "_serializar_cambios_administrativos",
        "_aplicar_rol_en_workos",
        "_invitar",
        "impedir_edicion_durante_recuperacion",
        "comprobar_alta_disponible",
    ):
        monkeypatch.setattr(d.service, nombre, MagicMock())
    monkeypatch.setattr(d.service, "insertar_alta", lambda *_: 7)
    monkeypatch.setattr(
        d.service,
        "_cargar",
        lambda *a, **kw: {
            "Estado": "Activo",
            "RolesWorkOS": "CAJERO",
            "AgenciaID": 2,
            "KeyUsuario": "user_7",
        },
    )
    monkeypatch.setattr(d.service, "_usuario_workos", lambda _: None)
    monkeypatch.setattr(d.service, "_invitaciones_pendientes", lambda _: [])
    monkeypatch.setattr(
        d.identidad,
        "vigente",
        lambda s, o: Actor(
            s,
            o,
            None,
            int(s),
            ("ADMIN",),
            frozenset({d.PERMISO, "seg:directorio:aprobar"}),
            (),
        ),
    )
    return motor, conn


# REQ asvs 7.4.2
@pytest.mark.parametrize("datos", [ALTA, CAMBIO, BAJA])
def test_movimiento_aprobado(entorno, datos):
    motor, conn = entorno
    m = d.Movimiento.model_validate(datos)
    destino = m.objetivo()
    fila = ("user_7", "Activo", "CAJERO", 2, None, None, False)
    conn.execute.return_value.one_or_none.return_value = fila
    conn.execute.return_value.rowcount = 1
    manejador = d.Directorio()
    plan = manejador.preparar(conn, destino, datos, date.today())
    manejador.aplicar(conn, destino, plan.contenido, "1", 20)
    if datos != BAJA:
        prueba = congelar({"cambio": datos, "version": plan.version})
        decision = SimpleNamespace(
            Contenido=prueba.texto,
            HashContenido=prueba.huella,
            SolicitadoPor="1",
            ResueltoPor="2",
            IdObjetivo=destino.id,
        )
        conn.execute.return_value.one_or_none.side_effect = [decision, fila]
        motor.connect.return_value.__enter__.return_value.scalars.return_value.all.return_value = [
            20
        ]
        assert d.sincronizar().modificados == 1
    assert (
        cast(Mock, d.audit.registrar_en_transaccion)
        .call_args.args[1]
        .cambios["solicitud"]
        == 20
    )
    assert cast(Mock, d.acceso_personal.evento).call_args.args[-1] == (datos != ALTA)


def test_sin_comprobante_no_sincroniza(entorno):
    _, conn = entorno
    conn.execute.return_value.one_or_none.return_value = None
    assert not d._sincronizar(7)
    cast(Mock, d.service._aplicar_rol_en_workos).assert_not_called()
    with pytest.raises(HTTPException):
        d._independiente(d.Movimiento.model_validate(BAJA).objetivo(), 7)
