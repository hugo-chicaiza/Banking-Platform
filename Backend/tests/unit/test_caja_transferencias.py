from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core.api.rate_limit import ContadorPeticiones, LimitePeticionesMiddleware
from app.core.database.db import cooperativa
from app.core.security.auth import id_usuario_auditoria, usuario_actual
from app.main import app
from app.modules.aprobaciones import identidad
from app.modules.aprobaciones.registro import Objetivo
from app.modules.caja import aprobacion_monetaria, service, transferencias
from app.modules.caja.schemas import Comprobante, TransferenciaVentanilla
from app.modules.parametros.schemas import CobroComision
from app.modules.transacciones import nucleo
from app.modules.transacciones.dependencias import DatosAsiento
from tests.sesion import usuario_con_roles

RUTA = "/api/v1/caja/cuentas-destino/consulta"
CUERPO = {"numeroCuentaDestino": "AH000004"}


def test_consulta_destino_enmascara_y_exige_permiso(monkeypatch):
    cajero = usuario_con_roles("CAJERO")
    sin_permiso = replace(cajero, permisos=())
    monkeypatch.setitem(app.dependency_overrides, usuario_actual, lambda: sin_permiso)
    monkeypatch.setitem(app.dependency_overrides, id_usuario_auditoria, lambda: 1)
    conn = MagicMock()
    monkeypatch.setitem(app.dependency_overrides, cooperativa, lambda: conn)
    lector = conn.execute.return_value.mappings.return_value.one_or_none
    lector.return_value = {"IdCuenta": 4, "NombreTitular": "Ana Lucía Ejemplo"}
    operable = MagicMock(return_value=(True, []))
    monkeypatch.setattr(transferencias, "cuenta_operable", operable)
    client = TestClient(app)
    assert client.post(RUTA, json=CUERPO).status_code == 403
    lector.assert_not_called()

    monkeypatch.setitem(app.dependency_overrides, usuario_actual, lambda: cajero)
    respuesta = client.post(RUTA, json=CUERPO)
    assert respuesta.status_code == 200
    assert respuesta.json() == {"titularEnmascarado": "A*** E***"}
    assert respuesta.headers["cache-control"] == "no-store"
    operable.assert_called_once_with(conn, 4, "C", "VENT")

    operable.return_value = (False, ["CERTIFICADO_REQUIERE_APORTE_ESPECIALIZADO"])
    invalida = client.post(RUTA, json=CUERPO)
    assert invalida.status_code == 422
    assert invalida.json()["code"] == "CUENTA_DESTINO_INVALIDA"
    lector.return_value = None
    inexistente = client.post(RUTA, json=CUERPO)
    assert inexistente.status_code == 422
    assert inexistente.json()["code"] == invalida.json()["code"]
    assert inexistente.json()["detail"] == invalida.json()["detail"]


def test_consulta_destino_usa_limite_sensible(monkeypatch):
    cajero = usuario_con_roles("CAJERO")
    monkeypatch.setitem(app.dependency_overrides, usuario_actual, lambda: cajero)
    monkeypatch.setitem(app.dependency_overrides, id_usuario_auditoria, lambda: 1)
    conn = MagicMock()
    monkeypatch.setitem(app.dependency_overrides, cooperativa, lambda: conn)
    lector = conn.execute.return_value.mappings.return_value.one_or_none
    lector.return_value = None
    client = TestClient(
        LimitePeticionesMiddleware(
            app,
            escritura=100,
            lectura=100,
            sensible=1,
            contador_peticiones=ContadorPeticiones(),
        )
    )
    assert client.post(RUTA, json=CUERPO).status_code == 422
    respuesta = client.post(RUTA, json=CUERPO)
    assert respuesta.status_code == 429
    assert int(respuesta.headers["retry-after"]) > 0
    lector.assert_called_once()


def test_transferencia_http_envio_y_repeticion(monkeypatch):
    cajero = usuario_con_roles("CAJERO")
    monkeypatch.setitem(app.dependency_overrides, usuario_actual, lambda: cajero)
    monkeypatch.setitem(app.dependency_overrides, id_usuario_auditoria, lambda: 1)
    conn = MagicMock()
    monkeypatch.setitem(app.dependency_overrides, cooperativa, lambda: conn)
    comprobante = Comprobante(
        id_transaccion=77,
        numero_comprobante="VENT-77",
        tipo_transaccion="Transferencia_Enviada",
        estado="Completada",
        codigo_respuesta="00",
        monto=Decimal(80),
        comision=Decimal(0),
        fecha_hora_sistema=datetime(2026, 12, 3, 12),
    )
    productor = MagicMock(
        side_effect=[
            (comprobante, False),
            (comprobante, True),
            aprobacion_monetaria.Pendiente(91),
        ]
    )
    monkeypatch.setattr(transferencias, "transferir", productor)
    client = TestClient(app)
    ruta = "/api/v1/caja/jornadas/55/transferencias"
    cuerpo = CUERPO | {
        "idCuenta": 3,
        "idClientePresentante": 19,
        "monto": "80.00",
        "registroUnico": "E711QA000001",
    }
    creada = client.post(ruta, json=cuerpo)
    assert creada.status_code == 201, creada.text
    repetida = client.post(ruta, json=cuerpo)
    assert repetida.status_code == 200
    assert repetida.headers["Idempotent-Replay"] == "true"
    assert repetida.json() == creada.json()
    pendiente = client.post(ruta, json=cuerpo | {"registroUnico": "E711QA000003"})
    assert pendiente.status_code == 202
    assert pendiente.json() == {
        "idSolicitud": 91,
        "estado": "Pendiente",
        "requiereAprobacion": True,
    }
    assert productor.call_args.args[3] == 55
    assert (
        productor.call_args.args[4].numero_cuenta_destino.get_secret_value()
        == CUERPO["numeroCuentaDestino"]
    )


@pytest.mark.parametrize(("origen", "destino"), [(7, 2), (2, 7)])
def test_nucleo_bloquea_cuentas_en_el_mismo_orden(monkeypatch, origen, destino):
    conn = MagicMock()
    adaptador = MagicMock()
    adaptador.cuentas_relacionadas.return_value = (destino,)
    adaptador.roles_cupo.return_value = ()
    peticion = nucleo.Peticion(usuario_con_roles("CAJERO"), 1, "", "clave", b"")
    peticion.fecha_hora = datetime(2026, 12, 3, 12)
    locks = []
    monkeypatch.setattr(nucleo, "fijar_fecha_contable", lambda *_: 1)
    monkeypatch.setattr(nucleo, "tipo_configurado", lambda *_: {"Naturaleza": "D"})
    monkeypatch.setattr(
        nucleo.cuentas_repo, "obtener_titular_cuenta", lambda _, id_: id_ + 10
    )
    monkeypatch.setattr(
        nucleo.clientes_repo,
        "bloquear_cliente",
        lambda _, id_: locks.append(("cliente", id_)),
    )

    def bloquear_cuenta(_, id_):
        locks.append(("cuenta", id_))
        return {"Estado": "Activa"}

    monkeypatch.setattr(nucleo.repository, "obtener_cuenta", bloquear_cuenta)
    monkeypatch.setattr(
        nucleo.repository, "operacion_permitida_en_canal", lambda *_: True
    )
    monkeypatch.setattr(nucleo, "verificar_operable", lambda *_: None)
    monkeypatch.setattr(
        nucleo, "autorizar", lambda *_, **__: ({"CodigoRespuesta": "00"}, [])
    )
    adaptador.bloquear_contexto.return_value = None
    nucleo._validar(
        conn,
        adaptador,
        peticion,
        transferencias.ENVIO,
        4,
        origen,
        Decimal(80),
        prevalidacion=False,
    )
    assert locks == [("cliente", 12), ("cliente", 17), ("cuenta", 2), ("cuenta", 7)]


def test_recepcion_revalida_cupo_antes_de_activar(monkeypatch):
    conn = MagicMock()
    deps = MagicMock(id_canal_ventanilla=4)
    cajero = usuario_con_roles("CAJERO")
    datos = TransferenciaVentanilla.model_validate(
        CUERPO
        | {
            "idCuenta": 3,
            "idClientePresentante": 19,
            "monto": "80.00",
            "registroUnico": "E711QA000002",
        }
    )
    adaptador = transferencias.AdaptadorTransferencia(
        deps, cajero, 1, 55, datos, b"", ""
    )
    adaptador.destino = 4
    adaptador.agencia = "001"
    peticion = nucleo.Peticion(cajero, 1, "", datos.registro_unico, b"")
    peticion.fecha_hora = datetime(2026, 12, 3, 12)
    peticion.id_fecha_contable = 19
    monkeypatch.setattr(nucleo, "tipo_configurado", lambda *_: {"Naturaleza": "C"})
    monkeypatch.setattr(
        nucleo.repository, "operacion_permitida_en_canal", lambda *_: True
    )
    activar = MagicMock()
    monkeypatch.setattr(transferencias, "activar_si_corresponde", activar)
    autorizar = MagicMock(
        side_effect=[
            ({"CodigoRespuesta": "61"}, []),
            ({"CodigoRespuesta": "00", "RequiereAprobacion": True}, []),
            ({"CodigoRespuesta": "00", "RequiereAprobacion": False}, []),
        ]
    )
    monkeypatch.setattr(nucleo, "autorizar", autorizar)
    with pytest.raises(HTTPException, match="CUENTA_DESTINO_INVALIDA"):
        adaptador.verificar_custodio(conn, peticion, datos.monto, False)
    activar.assert_not_called()
    adaptador.verificar_custodio(conn, peticion, datos.monto, False)
    assert adaptador.requiere_aprobacion_adicional()
    activar.reset_mock()
    adaptador.verificar_custodio(conn, peticion, datos.monto, False)
    assert not adaptador.requiere_aprobacion_adicional()
    activar.assert_called_once_with(conn, 4, datos.monto, 1)
    assert autorizar.call_args.args[1:4] == (transferencias.RECEPCION, 4, 4)
    assert autorizar.call_args.kwargs["capas"].id_fecha_contable == 19


def test_envio_rechaza_destino_de_certificados(monkeypatch):
    conn = MagicMock()
    cajero = usuario_con_roles("CAJERO")
    datos = TransferenciaVentanilla.model_validate(
        CUERPO
        | {
            "idCuenta": 3,
            "idClientePresentante": 19,
            "monto": "80.00",
            "registroUnico": "E711QA000008",
        }
    )
    adaptador = transferencias.AdaptadorTransferencia(
        MagicMock(), cajero, 1, 55, datos, b"", ""
    )
    adaptador.destino = 4
    monkeypatch.setattr(service.AdaptadorVentanilla, "validar", MagicMock())
    monkeypatch.setattr(transferencias, "_id_destino", lambda *_: 4)
    operable = MagicMock(
        return_value=(False, ["CERTIFICADO_REQUIERE_APORTE_ESPECIALIZADO"])
    )
    monkeypatch.setattr(transferencias, "cuenta_operable", operable)
    peticion = nucleo.Peticion(cajero, 1, "", datos.registro_unico, b"")

    with pytest.raises(HTTPException, match="CUENTA_DESTINO_INVALIDA") as error:
        adaptador.validar(conn, peticion, ingreso=False)

    assert error.value.status_code == 422
    operable.assert_called_once_with(conn, 4, "C", "VENT")


@pytest.mark.parametrize("permiso", [False, True])
def test_transferencia_aprobada_revalida_permiso_y_destino(monkeypatch, permiso):
    datos = TransferenciaVentanilla.model_validate(
        CUERPO
        | {
            "idCuenta": 3,
            "idClientePresentante": 19,
            "monto": "80.00",
            "registroUnico": "E711QA000002",
        }
    )
    usuario = replace(usuario_con_roles("CAJERO"), id_organizacion="org_e711")
    contenido = aprobacion_monetaria._contenido(
        usuario, datos, transferencias.ENVIO, 1, "", 4
    )
    assert CUERPO["numeroCuentaDestino"] not in str(contenido)
    conn = MagicMock()
    conn.scalar.return_value = "AH000009"
    productor = MagicMock()
    monkeypatch.setattr(transferencias, "transferir", productor)
    actor = identidad.Actor(
        usuario.id_usuario,
        "org_e711",
        "Cajero",
        1,
        ("CAJERO",),
        frozenset({"caj-transferir"} if permiso else ()),
        ("001",),
    )
    monkeypatch.setattr(identidad, "vigente", lambda *_: actor)
    objetivo = Objetivo("OperacionVentanilla", "55:E711QA000002", "001")
    with pytest.raises(
        HTTPException, match="CUENTA_DESTINO_INVALIDA" if permiso else "SIN_PERMISO"
    ):
        aprobacion_monetaria.Monetaria().aplicar(
            conn, objetivo, contenido, actor.sujeto, 71
        )
    productor.assert_not_called()
    if permiso:
        conn.scalar.return_value = CUERPO["numeroCuentaDestino"]
        aprobacion_monetaria.Monetaria().aplicar(
            conn, objetivo, contenido, actor.sujeto, 71
        )
        assert productor.call_args.kwargs["id_solicitud_aprobada"] == 71
        assert productor.call_args.kwargs["destino_aprobado"] == 4
        assert (
            productor.call_args.args[4].numero_cuenta_destino.get_secret_value()
            == CUERPO["numeroCuentaDestino"]
        )


def test_transferencia_aprobada_rechaza_numero_reasignado(monkeypatch):
    datos = TransferenciaVentanilla.model_validate(
        CUERPO
        | {
            "idCuenta": 3,
            "idClientePresentante": 19,
            "monto": "80.00",
            "registroUnico": "E711QA000008",
        }
    )
    adaptador = transferencias.AdaptadorTransferencia(
        MagicMock(),
        usuario_con_roles("CAJERO"),
        1,
        55,
        datos,
        b"",
        "",
        destino_aprobado=4,
    )
    monkeypatch.setattr(transferencias, "_id_destino", lambda *_: 8)

    with pytest.raises(HTTPException, match="CUENTA_DESTINO_INVALIDA") as error:
        adaptador.cuentas_relacionadas(MagicMock(), 3)

    assert error.value.status_code == 409


@pytest.mark.parametrize("tarifa_compartida", [False, True])
def test_contabilizacion_usa_capital_de_cada_lado_y_protege_el_cobro(
    monkeypatch, tarifa_compartida
):
    conn = MagicMock()
    conn.execute.return_value.scalar_one.side_effect = [31, 41]
    conn.scalars.return_value = [9] if tarifa_compartida else [10]
    usuario = usuario_con_roles("CAJERO")
    solicitud = TransferenciaVentanilla.model_validate(
        CUERPO
        | {
            "idCuenta": 3,
            "idClientePresentante": 19,
            "monto": "80.00",
            "registroUnico": "E711QA000002",
        }
    )
    adaptador = transferencias.AdaptadorTransferencia(
        MagicMock(), usuario, 1, 55, solicitud, b"", ""
    )
    fecha = datetime(2026, 12, 3, 12)
    adaptador.fecha_hora = fecha
    adaptador.destino = 4
    adaptador.agencia = "001"
    cobro = CobroComision(
        id_comision=9,
        monto_base=Decimal(80),
        monto_cobrar=Decimal(2),
        id_exoneracion=None,
    )
    adaptador.cobros_recepcion = [cobro]
    datos = DatosAsiento(71, transferencias.ENVIO, "Normal", Decimal(80), "001", 81)
    monkeypatch.setattr(
        transferencias, "obtener_por_id", lambda *_: {"fecha": fecha.date()}
    )
    monkeypatch.setattr(
        transferencias,
        "cuenta_contable",
        lambda _conn, sub, *_: {31: 101, 41: 102}[sub],
    )
    movimiento = MagicMock()
    registrar_cobro = MagicMock()
    generar = MagicMock(return_value=301)
    monkeypatch.setattr(
        transferencias.repository, "aplicar_movimiento_cuenta", movimiento
    )
    monkeypatch.setattr(transferencias.cobro_ventanilla, "registrar", registrar_cobro)
    monkeypatch.setattr(transferencias, "generar_asiento", generar)
    if tarifa_compartida:
        with pytest.raises(HTTPException, match="COMISION_TRANSFERENCIA_AMBIGUA"):
            adaptador.contabilizar(conn, datos)
        registrar_cobro.assert_not_called()
        generar.assert_not_called()
    else:
        assert adaptador.contabilizar(conn, datos) == 301
        registrar_cobro.assert_called_once_with(conn, 71, [cobro], destino=True)
        assert generar.call_args.args[1].cuentas_por_rol == {
            ("PRODUCTO", "CAPITAL"): 101,
            ("CONTRAPRODUCTO", "CAPITAL"): 102,
        }
    movimiento.assert_called_once_with(conn, 71, 4, "C", None, Decimal(80), 81)


def test_rechazo_y_exito_se_numeran_con_la_misma_fila(monkeypatch):
    """Un envío rechazado se numera antes de `catalogar`: antes fallaba con 500."""
    conn = MagicMock()
    deps = MagicMock(id_canal_ventanilla=4)
    cajero = usuario_con_roles("CAJERO")
    datos = TransferenciaVentanilla.model_validate(
        CUERPO
        | {
            "idCuenta": 3,
            "idClientePresentante": 19,
            "monto": "80.00",
            "registroUnico": "E711QA000009",
        }
    )
    adaptador = transferencias.AdaptadorTransferencia(
        deps, cajero, 1, 55, datos, b"", ""
    )
    adaptador.agencia = "001"
    peticion = nucleo.Peticion(cajero, 1, "", datos.registro_unico, b"")
    peticion.fecha_hora = datetime(2026, 12, 9, 10)
    fila = transferencias.ConfiguracionCanal(
        "400000", transferencias.PLANTILLA, "", "VEN"
    )
    catalogo = MagicMock(return_value=fila)
    monkeypatch.setattr(transferencias, "configuracion_canal", catalogo)
    monkeypatch.setattr(transferencias, "bloquear_numeracion", lambda conn: True)
    monkeypatch.setattr(
        transferencias, "reservar_comprobante_ventanilla", lambda *a: "000123"
    )
    numerar = MagicMock(return_value="numeracion")
    monkeypatch.setattr(transferencias, "numerar_transaccion", numerar)

    assert adaptador.numerar(conn, peticion, transferencias.ENVIO) == "numeracion"
    assert catalogo.call_args.kwargs["reverso"] is True
    rechazo = numerar.call_args.args
    adaptador.catalogar(conn)
    assert catalogo.call_args.kwargs["reverso"] is False
    adaptador.numerar(conn, peticion, transferencias.ENVIO)
    assert catalogo.call_count == 2
    assert numerar.call_args.args == rechazo
    assert rechazo[2:4] == ("VEN", "400000")
