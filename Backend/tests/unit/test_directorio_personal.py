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
            IdInternoSolicitante=1,
            IdInternoResolutor=2,
            IdEncargo=None,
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


def _actor_directorio(numero, roles=("ADMIN",), permisos=()):
    return Actor(str(numero), "org_1", None, numero, roles, frozenset(permisos), ())


@pytest.mark.parametrize(
    "roles", [("ADMIN", "CAJERO"), ("ADMIN", "ASESOR"), ("AUDITOR",), ("ADMIN",)]
)
def test_directorio_no_hereda_permisos_de_administracion(roles, monkeypatch):
    from app.modules.aprobaciones import router
    from app.modules.aprobaciones.servicio import Servicio
    from app.modules.auth.router import sincronizar_directorio

    op = d.OPERACION_DIRECTORIO
    permisos = (
        ()
        if roles == ("ADMIN",)
        else (d.PERMISO, op.permiso_aprobacion, "seg:directorio:sincronizar")
    )
    actor = _actor_directorio(1, roles, permisos)
    destino = d.Movimiento.model_validate(CAMBIO).objetivo()
    with pytest.raises(HTTPException) as fallo:
        Servicio.puede_solicitar(actor, op, destino)
    assert fallo.value.status_code == 403
    assert not op.permite_aprobar(actor)
    monkeypatch.setattr(router, "actual", lambda _: actor)
    sync = Mock()
    monkeypatch.setattr(d, "sincronizar", sync)
    with pytest.raises(HTTPException) as fallo:
        sincronizar_directorio(MagicMock(permisos=permisos))
    assert fallo.value.status_code == 403
    sync.assert_not_called()


def test_directorio_decision_directa_y_ajena():
    from app.modules.aprobaciones import lecturas
    from app.modules.aprobaciones.manejadores import registro_inicial
    from app.modules.aprobaciones.servicio import Delegacion, Servicio

    servicio = Servicio(MagicMock(), MagicMock(), registro_inicial())
    op = d.OPERACION_DIRECTORIO
    destino = d.Movimiento.model_validate(CAMBIO).objetivo()
    solicitante = _actor_directorio(1, permisos=(d.PERMISO,))
    Servicio.puede_solicitar(solicitante, op, destino)
    aprobador = _actor_directorio(2, permisos=(op.permiso_aprobacion,))
    afectado = _actor_directorio(7, permisos=(op.permiso_aprobacion, d.PERMISO))
    con_encargo = _actor_directorio(3)
    encargo = Delegacion(4, aprobador, frozenset())
    fila = {
        "IdObjetivo": destino.id,
        "IdAgencia": None,
        "SolicitadoPor": "1",
        "IdInternoSolicitante": 1,
    }
    assert lecturas.puede_decidir(servicio, aprobador, op, fila, [])
    assert servicio._autorizar_decision(aprobador, op, fila, "denegado") is None
    assert servicio.delegacion_para([encargo], con_encargo, op, fila) is None
    for actor in (afectado, con_encargo):
        assert not lecturas.puede_decidir(servicio, actor, op, fila, [encargo])
        with pytest.raises(HTTPException) as denegado:
            servicio._autorizar_decision(actor, op, fila, "denegado")
        assert denegado.value.status_code == 403
    with pytest.raises(HTTPException):
        Servicio.puede_solicitar(afectado, op, destino)


@pytest.mark.parametrize(
    "caso", ["encargo", "otro_vinculo", "mixto", "sin_permiso", "mismo_actor"]
)
def test_sincronizacion_revalida_decision_sin_efectos(entorno, monkeypatch, caso):
    _, conn = entorno
    m = d.Movimiento.model_validate(CAMBIO)
    destino = m.objetivo()
    fila = ("user_7", "Activo", "CAJERO", 2, None, None, False)
    conn.execute.return_value.one_or_none.return_value = fila
    version = d.Directorio().version(conn, destino)
    prueba = congelar({"cambio": CAMBIO, "version": version})
    decision = SimpleNamespace(
        Contenido=prueba.texto,
        HashContenido=prueba.huella,
        SolicitadoPor="1",
        ResueltoPor="1" if caso == "mismo_actor" else "2",
        IdObjetivo=destino.id,
        IdInternoSolicitante=1,
        IdInternoResolutor=9 if caso == "otro_vinculo" else 2,
        IdEncargo=4 if caso == "encargo" else None,
    )
    conn.execute.return_value.one_or_none.side_effect = [decision, fila]
    actor = _actor_directorio(
        2,
        ("ADMIN", "ASESOR") if caso == "mixto" else ("ADMIN",),
        () if caso == "sin_permiso" else (d.OPERACION_DIRECTORIO.permiso_aprobacion,),
    )
    monkeypatch.setattr(
        d.identidad,
        "vigente",
        Mock(side_effect=[_actor_directorio(1, permisos=(d.PERMISO,)), actor]),
    )
    with pytest.raises(HTTPException) as error:
        d._sincronizar(20)
    assert error.value.status_code == 403
    cast(Mock, d.service._aplicar_rol_en_workos).assert_not_called()
    cast(Mock, d.acceso_personal.evento).assert_not_called()


def test_sincronizar_no_acepta_permiso_revocado_o_solo_en_sesion(monkeypatch):
    from app.modules.aprobaciones import router
    from app.modules.auth.router import sincronizar_directorio

    permiso = ("seg:directorio:sincronizar",)
    sync = Mock()
    monkeypatch.setattr(d, "sincronizar", sync)
    for sesion, vigente in [(permiso, ()), ((), permiso)]:
        actor = _actor_directorio(1, permisos=vigente)
        monkeypatch.setattr(router, "actual", Mock(return_value=actor))
        with pytest.raises(HTTPException) as fallo:
            sincronizar_directorio(MagicMock(permisos=sesion))
        assert fallo.value.status_code == 403
    sync.assert_not_called()


def test_directorio_rechaza_solicitante_reasignado(monkeypatch):
    from app.modules.aprobaciones import servicio as cola
    from app.modules.aprobaciones.auditoria import ContextoAuditoria
    from app.modules.aprobaciones.manejadores import registro_inicial

    servicio = cola.Servicio(MagicMock(), MagicMock(), registro_inicial())
    fila = {
        "CodigoTransaccion": d.CODIGO,
        "TipoObjetivo": "Directorio",
        "IdObjetivo": "7",
        "IdAgencia": None,
        "SolicitadoPor": "1",
        "IdInternoSolicitante": 1,
    }
    monkeypatch.setattr(cola.repo, "obtener", lambda *_: fila)
    monkeypatch.setattr(
        servicio,
        "identidad_vigente",
        lambda *_: _actor_directorio(8, permisos=(d.PERMISO,)),
    )
    with pytest.raises(HTTPException) as fallo:
        servicio.aprobar(
            _actor_directorio(2, permisos=(d.OPERACION_DIRECTORIO.permiso_aprobacion,)),
            20,
            None,
            ContextoAuditoria(),
        )
    assert fallo.value.status_code == 409


def test_contrato_directorio_y_baja_no_pierde_traza():
    import json
    from pathlib import Path

    from app.main import app

    raiz = Path(__file__).resolve().parents[2]
    api = app.openapi()["paths"]
    contrato = json.loads(
        (raiz / "docs/seg-i04.openapi.json").read_text(encoding="utf8")
    )
    for ruta, metodos in contrato["paths"].items():
        for metodo, operacion in metodos.items():
            publicada = api[ruta][metodo]
            assert operacion["operationId"] == publicada["operationId"]
            assert operacion.get("description") == publicada.get("description")
            assert set(operacion["responses"]) == set(publicada["responses"])
            assert all(
                "X-Request-Id" in r["headers"] for r in operacion["responses"].values()
            )
    assert (
        "BAJA_PERSONAL_REGISTRADA"
        in contrato["paths"]["/api/v1/usuarios/{idUsuario}"]["patch"]["description"]
    )


@pytest.mark.parametrize(
    "datos",
    [
        ALTA,
        CAMBIO,
        BAJA,
        {
            "accion": "Cambio",
            "usuario": 7,
            "roles": ["CAJERO", "ASESOR"],
            "desde": None,
            "hasta": None,
        },
    ],
)
def test_fotografia_de_directorio_y_version(entorno, datos):
    from datetime import datetime

    _, conn = entorno
    fila = (
        "user_7",
        "Activo",
        "CAJERO,ASESOR",
        2,
        datetime(2026, 12, 28, 13),
        None,
        False,
    )
    consulta = conn.execute.return_value.one_or_none
    consulta.return_value = fila
    destino = d.Movimiento.model_validate(datos).objetivo()
    op = d.Directorio()
    plan = op.preparar(conn, destino, datos, date.today())
    prueba = congelar(
        {
            "cambio": datos,
            "antes": plan.antes,
            "despues": plan.despues,
            "version": plan.version,
        }
    )
    evidencia = d.verificar(prueba.texto, prueba.huella)
    assert d._completo(evidencia)
    assert "user_7" not in str(plan.antes)
    if datos == ALTA:
        assert plan.antes == {"existe": False}
        assert plan.despues["agencias"] == ["002"]
        assert plan.despues["roles"] == ["CAJERO"]
        assert "email" not in plan.despues and "cedula" not in plan.despues
    else:
        consulta.assert_called_once()
        assert plan.antes == {
            "estado": "Activo",
            "agencia": "002",
            "roles": ["CAJERO", "ASESOR"],
            "desde": "2026-12-28T13:00:00+00:00",
            "hasta": None,
            "soporte": False,
        }
        consulta.return_value = (*fila[:5], datetime(2027, 1, 1), False)
        assert op.version(conn, destino) != plan.version
        assert plan.antes["hasta"] is None
        assert not d._completo(evidencia | {"antes": {}})
    if datos == BAJA:
        assert plan.despues["estado"] == "Inactivo" and plan.despues["roles"] == []
        assert plan.despues["finInmediato"] and plan.despues["revocarAgencias"]
    elif datos == CAMBIO:
        assert plan.despues["soporte"] and plan.despues["roles"] == ["ADMIN"]
    elif datos != ALTA:
        assert plan.antes["roles"] == plan.despues["roles"]
        assert plan.despues["desde"] is None and plan.despues["hasta"] is None
    for campo in ("desde", "hasta", "roles", "soporte"):
        incompleto = dict(plan.despues)
        del incompleto[campo]
        assert not d._completo(evidencia | {"despues": incompleto})


def test_foto_no_cruza_entidad(entorno, monkeypatch):
    _, conn = entorno
    monkeypatch.setattr(d, "id_actual", lambda: 2)
    conn.execute.return_value.one_or_none.return_value = None
    with pytest.raises(HTTPException) as exc:
        d.Directorio().preparar(
            conn, d.Movimiento.model_validate(BAJA).objetivo(), BAJA, date.today()
        )
    assert exc.value.status_code == 404
    sql, parametros = conn.execute.call_args.args
    assert "IdEntidad=:e" in str(sql) and "UPDLOCK,HOLDLOCK" in str(sql)
    assert parametros == {"e": 2, "u": 7}


def test_cambio_concurrente_impide_sincronizar(entorno):
    _, conn = entorno
    destino = d.Movimiento.model_validate(CAMBIO).objetivo()
    inicial = ("user_7", "Activo", "CAJERO", 2, None, None, False)
    lectura = conn.execute.return_value.one_or_none
    lectura.return_value = inicial
    plan = d.Directorio().preparar(conn, destino, CAMBIO, date.today())
    prueba = congelar(
        {
            "antes": plan.antes,
            "despues": plan.despues,
            "cambio": plan.contenido,
            "version": plan.version,
        }
    )
    decision = SimpleNamespace(
        Contenido=prueba.texto, HashContenido=prueba.huella, IdObjetivo=destino.id
    )
    lectura.side_effect = [decision, (*inicial[:2], "ASESOR", *inicial[3:])]
    with pytest.raises(HTTPException) as exc:
        d._sincronizar(20)
    assert exc.value.status_code == 409
    cast(Mock, d.service._aplicar_rol_en_workos).assert_not_called()
    cast(Mock, d.acceso_personal.evento).assert_not_called()


def test_alta_persona_solo_en_detalle_para_decisor(entorno):
    from datetime import datetime

    from app.modules.aprobaciones import lecturas
    from app.modules.aprobaciones.manejadores import registro_inicial
    from app.modules.aprobaciones.servicio import Servicio

    motor, conn = entorno
    destino = d.Movimiento.model_validate(ALTA).objetivo()
    plan = d.Directorio().preparar(conn, destino, ALTA, date.today())
    prueba = congelar(
        {
            "antes": plan.antes,
            "despues": plan.despues,
            "cambio": ALTA,
            "version": plan.version,
        }
    )
    congelado = d.verificar(prueba.texto, prueba.huella)
    fila = {
        "IdSolicitud": 12,
        "CodigoTransaccion": d.CODIGO,
        "TipoObjetivo": "Directorio",
        "IdObjetivo": destino.id,
        "IdAgencia": None,
        "Estado": "Pendiente",
        "FechaSolicitud": datetime(2026, 12, 27),
        "SolicitadoPor": "1",
        "NombreSolicitante": "Operador",
        "IdInternoSolicitante": 1,
        "ResueltoPor": None,
        "FechaResolucion": None,
        "Comentario": None,
        "CodigoError": None,
        "Contenido": prueba.texto,
        "HashContenido": prueba.huella,
    }
    cola = Servicio(motor, motor, registro_inicial())
    actor = _actor_directorio(2, permisos=(d.OPERACION_DIRECTORIO.permiso_aprobacion,))
    assert lecturas.resumen(cola, actor, fila).persona is None
    detalle = lecturas.resumen(cola, actor, fila, contenido_verificado=congelado)
    assert detalle.puede_aprobar and detalle.persona
    assert detalle.persona.identificacion != ALTA["alta"]["cedula"]
    assert (
        lecturas.resumen(
            cola, _actor_directorio(1), fila, contenido_verificado=congelado
        ).persona
        is None
    )
