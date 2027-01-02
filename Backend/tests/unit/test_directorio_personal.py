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
    "roles": ["ASESOR"],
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
    monkeypatch.setattr(d.service, "get_organizacion_id", lambda: "org_1")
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
        "_validar_ultimo_admin",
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
def test_movimiento_aprobado(entorno, datos, caplog):
    from app.core.trazabilidad import en_traza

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
        with en_traza("traza-exito"), caplog.at_level("INFO"):
            assert d.sincronizar().modificados == 1
        evento = cast(Mock, d.audit.registrar_en_transaccion).call_args.args[1]
        assert evento.correlacion == "traza-exito"
        assert (evento.usuario, evento.sujeto) == (None, "sys")
        assert evento.cambios["solicitante"] == 1 and evento.cambios["aprobador"] == 2
        assert "entidad=1 solicitud=20 resultado=Exitoso" in caplog.text
    assert (
        cast(Mock, d.audit.registrar_en_transaccion)
        .call_args.args[1]
        .cambios["solicitud"]
        == 20
    )
    assert cast(Mock, d.acceso_personal.evento).call_args.args[-1] == (datos != ALTA)


def test_trazas_independientes_fuera_de_peticion(entorno, monkeypatch):
    from app.core.config.logs import trace_id_actual
    from app.core.trazabilidad import SIN_TRAZA

    _, conn = entorno
    token = trace_id_actual.set(SIN_TRAZA)
    try:
        d._finalizar(conn, 7, 19, "Baja", d._Autoria(1, 2))
        baja = cast(Mock, d.audit.registrar_en_transaccion).call_args.args[1]
        assert trace_id_actual.get() == SIN_TRAZA
        monkeypatch.setattr(d, "_pendientes", lambda: [20])
        monkeypatch.setattr(d, "_sincronizar", Mock(side_effect=ValueError))
        registro = Mock()
        monkeypatch.setattr(d.audit, "registrar", registro)
        for _ in range(2):
            assert d.sincronizar().errores == 1
            assert trace_id_actual.get() == SIN_TRAZA
        ids = {
            baja.correlacion,
            *(c.args[0].correlacion for c in registro.call_args_list),
        }
        assert len(ids) == 3 and not ids.intersection({None, SIN_TRAZA})
    finally:
        trace_id_actual.reset(token)


def test_la_baja_la_ejecuta_quien_aprueba(entorno):
    _, conn = entorno
    conn.execute.return_value.rowcount = 1
    conn.execute.return_value.first.return_value = SimpleNamespace(
        IdInternoSolicitante=1, IdInternoResolutor=2
    )
    destino = d.Movimiento.model_validate(BAJA).objetivo()
    d.Directorio().aplicar(conn, destino, BAJA, "1", 20)
    evento = cast(Mock, d.audit.registrar_en_transaccion).call_args.args[1]
    assert (evento.usuario, evento.sujeto) == (2, None)
    assert evento.cambios == {
        "solicitud": 20,
        "accion": "Baja",
        "solicitante": 1,
        "aprobador": 2,
    }


@pytest.mark.parametrize("ejecutor", [None, "user_admin"])
def test_fallo_de_sincronizacion_identifica_al_ejecutor(entorno, monkeypatch, ejecutor):
    monkeypatch.setattr(d, "_pendientes", lambda: [20])
    recibido = Mock(side_effect=ValueError)
    monkeypatch.setattr(d, "_sincronizar", recibido)
    registro = Mock()
    monkeypatch.setattr(d.audit, "registrar", registro)
    assert (d.sincronizar(ejecutor) if ejecutor else d.sincronizar()).errores == 1
    recibido.assert_called_once_with(20, ejecutor or "sys")
    assert registro.call_args.args[0].sujeto == (ejecutor or "sys")


def test_sincronizacion_manual_identifica_a_la_persona(monkeypatch):
    from app.modules.aprobaciones import router
    from app.modules.auth.router import sincronizar_directorio

    permiso = ("seg:directorio:sincronizar",)
    actor = _actor_directorio(1, permisos=permiso)
    monkeypatch.setattr(router, "actual", lambda _: actor)
    sync = Mock()
    monkeypatch.setattr(d, "sincronizar", sync)
    sincronizar_directorio(MagicMock(permisos=permiso))
    sync.assert_called_once_with("1")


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
    ruta_sync = "/api/v1/usuarios/directorio/sincronizar"
    for documento in (
        contrato,
        json.loads((raiz / "contract/usuarios.json").read_text(encoding="utf8")),
    ):
        respuesta = documento["paths"][ruta_sync]["post"]["responses"]["200"]
        esquema = respuesta["content"]["application/json"]["schema"]
        assert (
            esquema
            == api[ruta_sync]["post"]["responses"]["200"]["content"][
                "application/json"
            ]["schema"]
        )
        nombre = esquema["$ref"].split("/")[-1]
        assert (
            documento["components"]["schemas"][nombre]
            == app.openapi()["components"]["schemas"][nombre]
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
        assert plan.despues["soporte"] and plan.despues["roles"] == ["ASESOR"]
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
        Contenido=prueba.texto,
        HashContenido=prueba.huella,
        IdObjetivo=destino.id,
        IdInternoSolicitante=8,
        IdInternoResolutor=9,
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


def test_cambio_vencido_se_audita_despues_de_revertir(entorno, monkeypatch, caplog):
    from app.core.trazabilidad import en_traza

    motor, conn = entorno
    datos = CAMBIO | {
        "desde": "2001-01-01T08:00:00-05:00",
        "hasta": "2001-01-02T08:00:00-05:00",
        "soporte": False,
    }
    destino = d.Movimiento.model_validate(datos).objetivo()
    fila = ("user_7", "Activo", "CAJERO", 2, None, None, False)
    lectura = conn.execute.return_value.one_or_none
    lectura.return_value = fila
    prueba = congelar(
        {"cambio": datos, "version": d.Directorio().version(conn, destino)}
    )
    lectura.side_effect = [
        SimpleNamespace(
            Contenido=prueba.texto,
            HashContenido=prueba.huella,
            SolicitadoPor="1",
            ResueltoPor="2",
            IdObjetivo=destino.id,
            IdInternoSolicitante=1,
            IdInternoResolutor=2,
            IdEncargo=None,
        ),
        fila,
    ]
    motor.connect.return_value.__enter__.return_value.scalars.return_value.all.return_value = [
        20
    ]

    def registrar(evento):
        assert motor.begin.return_value.__exit__.call_args.args[0] is HTTPException
        assert evento.resultado == "Fallido"
        assert evento.id_registro == "20"
        assert evento.correlacion == "traza-prueba"
        assert evento.descripcion == "VIGENCIA_AGOTADA"

    registro = Mock(side_effect=registrar)
    monkeypatch.setattr(d.audit, "registrar", registro)
    with en_traza("traza-prueba"):
        resultado = d.sincronizar()
    assert (resultado.procesados, resultado.modificados, resultado.errores) == (1, 0, 1)
    registro.assert_called_once()
    assert "entidad=1" in caplog.text and "VIGENCIA_AGOTADA" in caplog.text
    cast(Mock, d.service._aplicar_rol_en_workos).assert_not_called()
    cast(Mock, d.acceso_personal.evento).assert_not_called()
    cast(Mock, d.audit.registrar_en_transaccion).assert_not_called()


def test_fallos_sin_detalles_y_revocacion_separada(entorno, monkeypatch, caplog):
    motor, _ = entorno
    motor.connect.return_value.__enter__.return_value.scalars.return_value.all.return_value = [
        20,
        21,
        22,
    ]
    registro = Mock()
    monkeypatch.setattr(d.audit, "registrar", registro)
    monkeypatch.setattr(
        d,
        "_sincronizar",
        Mock(
            side_effect=[
                HTTPException(409, {"code": "privado", "message": "privado"}),
                d.SQLAlchemyError("privado"),
                ValueError("privado"),
            ]
        ),
    )
    monkeypatch.setattr(d.acceso_personal, "despachar", lambda: 2)
    assert d.sincronizar().errores == 5
    eventos = [c.args[0] for c in registro.call_args_list]
    assert [e.descripcion for e in eventos] == [
        "OPERACION_RECHAZADA",
        "ERROR_SQL",
        "DATOS_INVALIDOS",
        "REVOCACION_PENDIENTE",
    ]
    assert eventos[-1].id_registro is None
    assert len({e.correlacion for e in eventos}) == 1
    assert "privado" not in caplog.text + repr(eventos)


EXPIRAR = {
    "accion": "Cambio",
    "usuario": 7,
    "roles": ["CAJERO"],
    "hasta": "2001-01-02T08:00:00-05:00",
}


@pytest.mark.parametrize(
    "caso", ["nuevo", "historico", "sin_foto", "sin_fila", "ultimo_admin"]
)
def test_expiracion_solo_acorta_el_fin(entorno, monkeypatch, caso):
    from datetime import datetime

    _, conn = entorno
    foto = ("user_7", "Activo", "CAJERO", 2, None, None, False)
    lectura = conn.execute.return_value.one_or_none
    lectura.return_value = foto
    destino = d.Movimiento.model_validate(EXPIRAR).objetivo()
    plan = d.Directorio().preparar(conn, destino, EXPIRAR, date.today())
    assert plan.despues["expiracionRetroactiva"] is True
    if caso == "historico":
        del plan.despues["expiracionRetroactiva"]
    prueba = congelar(
        {
            "cambio": EXPIRAR,
            "version": plan.version,
            "antes": None if caso == "sin_foto" else plan.antes,
            "despues": plan.despues,
        }
    )
    lectura.side_effect = [
        SimpleNamespace(
            Contenido=prueba.texto,
            HashContenido=prueba.huella,
            SolicitadoPor="1",
            ResueltoPor="2",
            IdObjetivo=destino.id,
            IdInternoSolicitante=1,
            IdInternoResolutor=2,
            IdEncargo=None,
        ),
        foto,
    ]
    conn.execute.return_value.rowcount = int(caso != "sin_fila")
    ultimo = Mock(side_effect=HTTPException(409) if caso == "ultimo_admin" else None)
    monkeypatch.setattr(d.service, "_validar_ultimo_admin", ultimo)
    roles = Mock()
    monkeypatch.setattr(d.repository, "actualizar_rol", roles)
    if caso == "nuevo":
        assert d._sincronizar(20)
        ultimo.assert_called_once()
        sql, params = conn.execute.call_args_list[-2].args
        assert "SET VigenteHastaUTC=:h" in str(sql)
        assert params == {"e": 1, "u": 7, "h": datetime(2001, 1, 2, 13)}
        cast(Mock, d.acceso_personal.evento).assert_called_once_with(
            conn, 7, "Cambio", True
        )
        cast(Mock, d.audit.registrar_en_transaccion).assert_called_once()
    else:
        with pytest.raises(HTTPException) as error:
            d._sincronizar(20)
        assert error.value.status_code == 409
        cast(Mock, d.acceso_personal.evento).assert_not_called()
        cast(Mock, d.audit.registrar_en_transaccion).assert_not_called()
    roles.assert_not_called()
    cast(Mock, d.service._aplicar_rol_en_workos).assert_not_called()


@pytest.mark.parametrize(
    "caso", ["alta", "roles", "soporte", "desde", "extension", "igual"]
)
def test_rechaza_periodo_vencido_no_restrictivo(entorno, caso):
    from datetime import datetime

    _, conn = entorno
    datos = dict(EXPIRAR)
    if caso == "alta":
        datos = ALTA | {"hasta": EXPIRAR["hasta"]}
    if caso == "roles":
        datos["roles"] = ["ASESOR"]
    fin = {"extension": datetime(2000, 1, 1), "igual": datetime(2001, 1, 2, 13)}.get(
        caso
    )
    inicio = datetime(1999, 1, 1) if caso in ("desde", "soporte") else None
    if caso == "soporte":
        datos["desde"] = "1999-01-01T00:00:00Z"
    conn.execute.return_value.one_or_none.return_value = (
        "user_7",
        "Activo",
        "CAJERO",
        2,
        inicio,
        fin,
        caso == "soporte",
    )
    destino = d.Movimiento.model_validate(datos).objetivo()
    with pytest.raises(HTTPException) as error:
        d.Directorio().preparar(conn, destino, datos, date.today())
    assert d._motivo(error.value) == "VIGENCIA_AGOTADA"


@pytest.mark.parametrize(
    "caso", ["matriz", "segregacion", "incompatibles", "nivel", "jornada"]
)
def test_expirar_no_exige_una_asignacion_coherente(entorno, monkeypatch, caso):
    from app.modules.auth.politica_roles import PoliticaRoles

    _, conn = entorno
    roles = ["CAJERO", "ASESOR"]
    datos = EXPIRAR | {"roles": roles}
    foto = ("user_7", "Activo", "CAJERO,ASESOR", 2, None, None, False)
    politica = PoliticaRoles.model_construct(
        niveles={"ADMIN": 1 if caso == "nivel" else 9, "CAJERO": 2, "ASESOR": 2},
        privilegiados=set(),
        incompatibles=[("CAJERO", "ASESOR")] if caso == "incompatibles" else [],
    )
    monkeypatch.setattr(d.politica_roles, "vigente", lambda: politica)
    monkeypatch.setattr(
        d.service,
        "_cargar",
        lambda *a, **kw: {
            "Estado": "Activo",
            "RolesWorkOS": "CAJERO,ASESOR",
            "AgenciaID": 2,
            "KeyUsuario": "user_7",
        },
    )
    monkeypatch.setattr(d.service, "_validar_ultimo_admin", Mock())
    if caso == "matriz":
        # La agencia principal no figura en las asignaciones: PRINCIPAL_NO_ASIGNADA.
        monkeypatch.setattr(d.agencias_repository, "asignaciones", lambda *_: ["003"])
    if caso == "segregacion":
        monkeypatch.setattr(
            d.segregacion,
            "validar_asignacion",
            Mock(side_effect=d.problema(422, "PERMISOS_INCOMPATIBLES", "x")),
        )
    if caso == "jornada":
        monkeypatch.setattr(d, "jornada_abierta_de_usuario", lambda *a, **kw: True)
    lectura = conn.execute.return_value.one_or_none
    lectura.return_value = foto
    conn.execute.return_value.rowcount = 1

    def decidir(cambio):
        lectura.side_effect = None
        destino = d.Movimiento.model_validate(cambio).objetivo()
        plan = d.Directorio().preparar(conn, destino, cambio, date.today())
        prueba = congelar(
            {
                "cambio": cambio,
                "version": plan.version,
                "antes": plan.antes,
                "despues": plan.despues,
            }
        )
        lectura.side_effect = [
            SimpleNamespace(
                Contenido=prueba.texto,
                HashContenido=prueba.huella,
                SolicitadoPor="1",
                ResueltoPor="2",
                IdObjetivo=destino.id,
                IdInternoSolicitante=1,
                IdInternoResolutor=2,
                IdEncargo=None,
            ),
            foto,
        ]

    decidir(datos)
    if caso in ("nivel", "jornada"):
        with pytest.raises(HTTPException) as error:
            d._sincronizar(20)
        assert d._motivo(error.value) == (
            "NIVEL_INSUFICIENTE" if caso == "nivel" else "CAMBIO_NO_DISPONIBLE"
        )
        cast(Mock, d.acceso_personal.evento).assert_not_called()
        return
    assert d._sincronizar(20)
    if caso == "segregacion":
        return
    # Un cambio ordinario de acceso conserva todas las validaciones.
    decidir(datos | {"hasta": "2099-01-01T00:00:00Z"})
    with pytest.raises(HTTPException) as error:
        d._sincronizar(21)
    assert d._motivo(error.value) == (
        "PRINCIPAL_NO_ASIGNADA" if caso == "matriz" else "ROLES_INCOMPATIBLES"
    )


@pytest.mark.parametrize(
    "cambio",
    [
        {"roles": ["ADMIN"]},
        {"roles": ["CAJERO", "ADMIN"]},
        {"roles": ["ADMIN"], "hasta": "2099-01-01T00:00:00Z"},
        {"hasta": "2099-01-01T00:00:00Z"},
        {"hasta": "2001-01-03T00:00:00Z"},
        {"desde": "1999-01-01T00:00:00Z"},
        {"desde": "1999-01-01T00:00:00Z", "soporte": True},
    ],
)
def test_marca_de_expiracion_no_concede_acceso(entorno, monkeypatch, cambio):
    """Una marca congelada no evita validaciones si el cambio no solo retira acceso."""
    from datetime import datetime

    _, conn = entorno
    datos = EXPIRAR | cambio
    destino = d.Movimiento.model_validate(datos).objetivo()
    foto = ("user_7", "Activo", "CAJERO", 2, None, datetime(2001, 1, 2, 14), False)
    lectura = conn.execute.return_value.one_or_none
    lectura.return_value = foto
    antes, version = d.Directorio()._foto(conn, destino)
    despues = d._despues(d.Movimiento.model_validate(datos), antes)
    prueba = congelar(
        {
            "cambio": datos,
            "version": version,
            "antes": antes,
            "despues": {**despues, "expiracionRetroactiva": True},
        }
    )
    lectura.side_effect = [
        SimpleNamespace(
            Contenido=prueba.texto,
            HashContenido=prueba.huella,
            SolicitadoPor="1",
            ResueltoPor="2",
            IdObjetivo=destino.id,
            IdInternoSolicitante=1,
            IdInternoResolutor=2,
            IdEncargo=None,
        ),
        foto,
    ]
    roles, expirar = Mock(), Mock()
    monkeypatch.setattr(d.repository, "actualizar_rol", roles)
    monkeypatch.setattr(d, "_expirar", expirar)
    with pytest.raises(HTTPException) as error:
        d._sincronizar(20)
    assert d._motivo(error.value) == "VIGENCIA_AGOTADA"
    roles.assert_not_called()
    expirar.assert_not_called()
    cast(Mock, d.service._aplicar_rol_en_workos).assert_not_called()
    cast(Mock, d.acceso_personal.evento).assert_not_called()


@pytest.mark.parametrize(
    ("codigo", "definitivo"),
    [
        ("VIGENCIA_AGOTADA", True),
        ("SOLICITUD_DESACTUALIZADA", True),
        ("DECISION_NO_DIRECTA", True),
        ("PRINCIPAL_NO_ASIGNADA", False),
        ("SIN_PERMISO", False),
        ("WORKOS_NO_DISPONIBLE", False),
        ("CODIGO_AJENO", False),
    ],
)
def test_fallo_indica_codigo_y_si_es_definitivo(
    entorno, monkeypatch, codigo, definitivo
):
    registro = Mock()
    monkeypatch.setattr(d.audit, "registrar", registro)
    monkeypatch.setattr(d, "_pendientes", lambda: [20])
    monkeypatch.setattr(
        d, "_sincronizar", Mock(side_effect=d.problema(409, codigo, "privado"))
    )
    assert d.sincronizar().errores == 1
    evento = registro.call_args.args[0]
    esperado = "OPERACION_RECHAZADA" if codigo == "CODIGO_AJENO" else codigo
    assert evento.descripcion == esperado
    assert evento.cambios["definitivo"] is definitivo
    assert evento.cambios["entidad"] == 1


@pytest.mark.parametrize("fase", ["lectura", "movimiento", "despacho"])
def test_fallo_de_lote_conserva_traza_y_entidad(entorno, monkeypatch, caplog, fase):
    from app.core.trazabilidad import en_traza

    registro = Mock()
    monkeypatch.setattr(d.audit, "registrar", registro)
    fallo = RuntimeError("privado")
    monkeypatch.setattr(
        d,
        "_pendientes",
        Mock(return_value=[20], side_effect=fallo if fase == "lectura" else None),
    )
    monkeypatch.setattr(
        d,
        "_sincronizar",
        Mock(return_value=False, side_effect=fallo if fase == "movimiento" else None),
    )
    monkeypatch.setattr(d.acceso_personal, "despachar", Mock(side_effect=fallo))
    for entidad in (1, 2):
        monkeypatch.setattr(d, "id_actual", Mock(return_value=entidad))
        with en_traza(f"traza-{entidad}"), pytest.raises(RuntimeError):
            d.sincronizar()
        evento = registro.call_args.args[0]
        assert evento.correlacion == f"traza-{entidad}"
        assert evento.id_registro == ("20" if fase == "movimiento" else None)
        assert f"entidad={entidad} " in caplog.text
    assert "privado" not in caplog.text + repr(registro.call_args_list)


def _decidida(conn, datos, foto):
    """Prepara el movimiento y deja su decisión independiente lista para sincronizar."""
    lectura = conn.execute.return_value.one_or_none
    lectura.side_effect = None
    lectura.return_value = foto
    conn.execute.return_value.rowcount = 1
    destino = d.Movimiento.model_validate(datos).objetivo()
    plan = d.Directorio().preparar(conn, destino, datos, date.today())
    prueba = congelar(
        {
            "cambio": plan.contenido,
            "version": plan.version,
            "antes": plan.antes,
            "despues": plan.despues,
        }
    )
    assert d._completo(d.verificar(prueba.texto, prueba.huella))
    lectura.side_effect = [
        SimpleNamespace(
            Contenido=prueba.texto,
            HashContenido=prueba.huella,
            SolicitadoPor="1",
            ResueltoPor="2",
            IdObjetivo=destino.id,
            IdInternoSolicitante=1,
            IdInternoResolutor=2,
            IdEncargo=None,
        ),
        foto,
    ]
    return plan


SOLO_ROLES = {"accion": "Cambio", "usuario": 7, "roles": ["ASESOR"]}


def _vigencia_guardada(conn):
    return next(
        c.args[1]
        for c in conn.execute.call_args_list
        if "SET VigenteDesdeUTC=:d" in str(c.args[0])
    )


@pytest.mark.parametrize("soporte", [True, False])
def test_cambio_solo_de_roles_conserva_la_vigencia(entorno, soporte):
    from datetime import datetime

    _, conn = entorno
    desde, hasta = datetime(2026, 12, 1, 5, 0, 0, 123456), datetime(2099, 1, 1)
    foto = ("user_7", "Activo", "CAJERO", 2, desde, hasta, soporte)
    plan = _decidida(conn, SOLO_ROLES, foto)

    for campo in ("desde", "hasta", "soporte", "estado", "agencia"):
        assert plan.antes[campo] == plan.despues[campo]
    assert plan.despues["roles"] == ["ASESOR"]
    assert d._sincronizar(20)
    guardada = _vigencia_guardada(conn)
    assert (guardada["d"], guardada["h"], guardada["t"]) == (desde, hasta, int(soporte))


@pytest.mark.parametrize(
    "vigencia", [{"soporte": False}, {"hasta": None}, {"desde": None, "hasta": None}]
)
def test_vigencia_enviada_reemplaza_la_anterior(entorno, vigencia):
    from datetime import datetime

    _, conn = entorno
    foto = ("user_7", "Activo", "CAJERO", 2, None, datetime(2099, 1, 1), False)
    plan = _decidida(conn, SOLO_ROLES | vigencia, foto)

    assert plan.antes["hasta"] is not None and plan.despues["hasta"] is None


def test_vigencia_modificada_tras_solicitar_no_se_pisa(entorno):
    from datetime import datetime

    _, conn = entorno
    foto = ("user_7", "Activo", "CAJERO", 2, None, datetime(2099, 1, 1), False)
    _decidida(conn, SOLO_ROLES, foto)
    lectura = conn.execute.return_value.one_or_none
    decision = next(lectura.side_effect)
    lectura.side_effect = [decision, (*foto[:5], datetime(2050, 1, 1), False)]

    with pytest.raises(HTTPException) as error:
        d._sincronizar(20)
    assert d._motivo(error.value) == "SOLICITUD_DESACTUALIZADA"


def _persona(monkeypatch, **campos):
    fila = {
        "UsuarioID": 7,
        "Email": "x@example.com",
        "Estado": "Invitado",
        "RolesWorkOS": "CAJERO",
        "AgenciaID": 2,
        "KeyUsuario": None,
        **campos,
    }
    monkeypatch.setattr(d.service, "_cargar", lambda *a, **kw: fila)
    monkeypatch.setattr(d.repository, "actualizar_rol", Mock())
    return fila, (
        fila["KeyUsuario"],
        fila["Estado"],
        fila["RolesWorkOS"],
        2,
        None,
        None,
        False,
    )


@pytest.mark.parametrize("acepto", [None, "user_7"])
def test_invitado_cambia_de_rol_solo_con_la_decision(entorno, monkeypatch, acepto):
    _, conn = entorno
    fila, foto = _persona(monkeypatch)
    monkeypatch.setattr(d.service, "_resolver_sin_vinculo", lambda *_: acepto)
    _decidida(conn, SOLO_ROLES, foto)
    aplicar = cast(Mock, d.service._aplicar_rol_en_workos)
    aplicar.assert_not_called()

    assert d._sincronizar(20)
    # Sin aceptar: se reemplaza la invitación. Ya aceptada: se actualiza la membresía
    assert aplicar.call_args.args[:3] == (fila, acepto, ("ASESOR",))
    cast(Mock, d.repository.actualizar_rol).assert_called_once_with(conn, 7, "ASESOR")


def test_invitado_no_recibe_varios_roles(entorno, monkeypatch):
    _, conn = entorno
    _, foto = _persona(monkeypatch)
    conn.execute.return_value.one_or_none.return_value = foto
    datos = SOLO_ROLES | {"roles": ["ASESOR", "CAJERO"]}
    destino = d.Movimiento.model_validate(datos).objetivo()

    with pytest.raises(HTTPException) as error:
        d.Directorio().preparar(conn, destino, datos, date.today())
    assert d._motivo(error.value) == "USUARIO_PENDIENTE_DE_VINCULO"


def test_vigencia_de_un_invitado_no_reenvia_la_invitacion(entorno, monkeypatch):
    _, conn = entorno
    _, foto = _persona(monkeypatch)
    monkeypatch.setattr(d.service, "_resolver_sin_vinculo", lambda *_: None)
    datos = SOLO_ROLES | {"roles": ["CAJERO"], "hasta": "2099-01-01T00:00:00Z"}
    _decidida(conn, datos, foto)

    assert d._sincronizar(20)
    cast(Mock, d.service._aplicar_rol_en_workos).assert_not_called()


def test_retirar_roles_a_un_usuario_inactivo(entorno, monkeypatch):
    _, conn = entorno
    _, foto = _persona(
        monkeypatch, Estado="Inactivo", KeyUsuario="user_7", RolesWorkOS="ADMIN,CAJERO"
    )
    ultimo = Mock()
    monkeypatch.setattr(d.service, "_validar_ultimo_admin", ultimo)
    monkeypatch.setattr(d.service, "_exigir_administrador_en_proveedor", Mock())
    _decidida(conn, SOLO_ROLES | {"roles": ["CAJERO"]}, foto)

    assert d._sincronizar(20)
    ultimo.assert_called_once()
    espera = cast(Mock, d.service.impedir_edicion_durante_recuperacion)
    assert espera.call_args.kwargs == {"quita_roles": True}


def test_conservar_administrador_no_lo_restaura_en_el_proveedor(entorno, monkeypatch):
    _, conn = entorno
    _, foto = _persona(
        monkeypatch, Estado="Activo", KeyUsuario="user_7", RolesWorkOS="ADMIN"
    )
    monkeypatch.setattr(
        d.service,
        "_membresia",
        lambda _: SimpleNamespace(roles=[{"slug": "org-cajero"}], role=None),
    )
    _decidida(conn, SOLO_ROLES | {"roles": ["ADMIN", "AUDITOR"]}, foto)

    with pytest.raises(HTTPException) as error:
        d._sincronizar(20)
    assert d._motivo(error.value) == "ROLES_DESINCRONIZADOS"
    cast(Mock, d.service._aplicar_rol_en_workos).assert_not_called()


@pytest.mark.parametrize("retorno", [-2, -3, -999, None])
def test_error_tecnico_corte_no_es_contencion(entorno, monkeypatch, retorno):
    from app.modules.organizacion.repository import bloquear_corte_asignaciones

    motor, _ = entorno
    motor.connect.return_value.__enter__.return_value.scalar.return_value = retorno
    monkeypatch.setattr(d.service, "bloquear_corte_caja", bloquear_corte_asignaciones)
    monkeypatch.setattr(d, "_pendientes", lambda: [165])
    registro = Mock()
    monkeypatch.setattr(d.audit, "registrar", registro)
    assert d.sincronizar() == d.ConteoDirectorio(procesados=1, errores=1)
    assert registro.call_args.args[0].descripcion == "ERROR_BLOQUEO_CAJA"


def test_lote_directorio_concurrente(entorno, monkeypatch):
    from dataclasses import asdict

    from app.core.trazabilidad import en_traza

    motor, _ = entorno
    lectura = motor.connect.return_value.__enter__.return_value.scalar
    lectura.side_effect = [
        "Aplicado",
        "Aplicado",
        "Pendiente",
        None,
        d.SQLAlchemyError(),
        "Rechazado",
    ]
    monkeypatch.setattr(d, "_pendientes", lambda: list(range(7)))
    bloqueo = d.CorteOcupado(409)
    sincronizar = Mock(
        side_effect=[True, False, bloqueo, bloqueo, bloqueo, bloqueo, bloqueo]
    )
    monkeypatch.setattr(d, "_sincronizar", sincronizar)
    espera = Mock()
    monkeypatch.setattr(d, "sleep", espera)
    registro = Mock()
    monkeypatch.setattr(d.audit, "registrar", registro)
    with en_traza("traza-1070"):
        resultado = d.sincronizar("manual")
    assert asdict(resultado) == {
        "procesados": 7,
        "modificados": 1,
        "errores": 3,
        "yaAplicados": 2,
        "pendientesReintento": 1,
    }
    assert set(asdict(d.Conteo())) == {"procesados", "modificados", "errores"}
    assert sincronizar.call_count == 7
    espera.assert_called_once()
    evento = registro.call_args_list[0].args[0]
    assert (evento.correlacion, evento.sujeto, evento.id_registro) == (
        "traza-1070",
        "manual",
        "3",
    )
    assert evento.cambios["definitivo"] is False
    assert evento.cambios["entidad"] == 1
    assert registro.call_count == 4
