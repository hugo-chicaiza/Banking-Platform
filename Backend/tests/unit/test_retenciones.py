from datetime import date, datetime
from decimal import Decimal
from typing import cast
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import Connection

from app.core.security.auth import normalizar_roles, require_permiso
from app.main import app
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.registro import Objetivo
from app.modules.aprobaciones.servicio import Servicio
from app.modules.cuentas import cambio_subproducto as cambio
from app.modules.cuentas import retenciones as r
from app.modules.cuentas import retenciones_aprobacion as aprobacion
from tests.sesion import usuario_con_roles


@pytest.mark.parametrize("fase", ["preparar", "aplicar"])
@pytest.mark.parametrize("saldo_retenido", [0, 60])
def test_cambio_subproducto_bloquea_una_retencion_activa(
    monkeypatch, fase, saldo_retenido
):
    objetivo = Objetivo("Cuenta", "8", "001")
    datos = {"idSubProducto": 5, "realizadoPor": 1}
    conn = Mock(spec=Connection)
    conn.exec_driver_sql.return_value.scalar.return_value = 4
    conn.execute.return_value.scalar.return_value = 1
    actual = Mock(
        return_value={"IdCuenta": 8, "SaldoRetenido": Decimal(saldo_retenido)}
    )
    validar_destino = Mock()
    monkeypatch.setattr(cambio, "_actual", actual)
    monkeypatch.setattr(cambio, "_validar", validar_destino)
    manejador = cambio.CambioSubproducto()

    with pytest.raises(HTTPException) as error:
        if fase == "preparar":
            manejador.preparar(conn, objetivo, datos, date(2026, 11, 25))
        else:
            manejador.aplicar(conn, objetivo, datos, "solicitante", 3)

    assert error.value.status_code == 409
    assert isinstance(error.value.detail, dict)
    assert cast(dict[str, object], error.value.detail)["code"] == (
        "CUENTA_CON_RETENCIONES_ACTIVAS"
    )
    actual.assert_called_once_with(conn, objetivo, bloquear=True)
    validar_destino.assert_not_called()
    if saldo_retenido == 0:
        assert "Estado='Activa'" in str(conn.execute.call_args.args[0])
    else:
        conn.execute.assert_not_called()


def test_liberar_la_retencion_habilita_una_solicitud_nueva(monkeypatch):
    conn = Mock(spec=Connection)
    conn.exec_driver_sql.return_value.scalar.return_value = 4
    conn.execute.return_value.scalar.return_value = None
    monkeypatch.setattr(
        cambio,
        "_actual",
        Mock(
            return_value={
                "IdCuenta": 8,
                "SaldoRetenido": Decimal(0),
                "IdSubProducto": 4,
            }
        ),
    )
    monkeypatch.setattr(cambio, "_validar", Mock(return_value=1))
    plan = cambio.CambioSubproducto().preparar(
        conn,
        Objetivo("Cuenta", "8", "001"),
        {"idSubProducto": 5, "realizadoPor": 1},
        date(2026, 11, 25),
    )
    assert plan.version == "4"


@pytest.mark.parametrize("falla_contable", [None, "periodo", "lineas"])
def test_cambio_tras_liberacion_reclasifica_el_saldo_completo_o_falla_sin_cambiar_cuenta(
    monkeypatch, falla_contable
):
    conn = Mock(spec=Connection)
    conn.exec_driver_sql.return_value.scalar.return_value = 4
    cuenta = {
        "IdCuenta": 8,
        "IdCliente": 22,
        "IdSubProducto": 4,
        "IdTipoProducto": 1,
        "IdAgencia": "001",
        "Estado": "Activa",
        "Saldo": Decimal(125),
        "SaldoRetenido": Decimal(0),
        "FechaNacimiento": date(2008, 1, 1),
    }
    fila = Mock()
    fila.mappings.return_value.one_or_none.return_value = cuenta
    retencion = Mock()
    retencion.scalar.return_value = None
    destino = Mock()
    destino.mappings.return_value.one_or_none.return_value = {
        "IdProducto": 6,
        "IdTipoProducto": 1,
    }
    conn.execute.side_effect = [fila, retencion, destino, None, None]
    monkeypatch.setattr(cambio, "obtener_titular_cuenta", Mock(return_value=22))
    monkeypatch.setattr(
        cambio.clientes, "bloquear_cliente", Mock(return_value={"estado": "Activo"})
    )
    bloquear = Mock()
    monkeypatch.setattr(cambio, "bloquear_cuenta", bloquear)
    monkeypatch.setattr(
        cambio, "ahora_ecuador", Mock(return_value=datetime(2026, 11, 25, 19))
    )
    monkeypatch.setattr(cambio, "edad_mayoria", Mock(return_value=18))
    monkeypatch.setattr(cambio, "cliente_elegible", Mock(return_value=(True, [])))
    exigir = Mock()
    monkeypatch.setattr(cambio.requisitos_producto, "exigir", exigir)
    cuenta_contable = Mock(side_effect=[2001, 2002])
    monkeypatch.setattr(cambio, "cuenta_contable", cuenta_contable)
    dia_contable = date(2026, 11, 26)
    monkeypatch.setattr(
        cambio, "obtener_por_id", Mock(return_value={"fecha": dia_contable})
    )
    movimientos = Mock(
        return_value=[
            {
                "tipo_movimiento": "DEBITO",
                "id_cuenta_contable": 2001,
                "monto": Decimal(125),
            },
            {
                "tipo_movimiento": "CREDITO",
                "id_cuenta_contable": 9999 if falla_contable == "lineas" else 2002,
                "monto": Decimal(125),
            },
        ]
    )
    monkeypatch.setattr(cambio, "movimientos_asiento", movimientos)
    monkeypatch.setattr(cambio, "fijar_fecha_contable", Mock(return_value=20261126))
    asiento = Mock(
        return_value=45,
        side_effect=cambio.ErrorContable("Período cerrado")
        if falla_contable == "periodo"
        else None,
    )
    monkeypatch.setattr(cambio, "generar_asiento", asiento)

    objetivo = Objetivo("Cuenta", "8", "001")
    datos = {"idSubProducto": 5, "realizadoPor": 1}
    manejador = cambio.CambioSubproducto()
    if falla_contable:
        with pytest.raises(HTTPException) as error:
            manejador.aplicar(conn, objetivo, datos, "solicitante", 3)
        assert error.value.status_code == 503
    else:
        manejador.aplicar(conn, objetivo, datos, "solicitante", 3)

    bloquear.assert_called_once_with(conn, 8)
    exigir.assert_called_once()
    assert exigir.call_args.args[2] == 5  # los requisitos del destino
    assert cuenta_contable.call_args_list == [
        ((conn, 4, "CAPITAL", dia_contable), {}),
        ((conn, 5, "CAPITAL", dia_contable), {}),
    ]
    assert movimientos.call_count == (0 if falla_contable == "periodo" else 1)
    operacion = asiento.call_args.args[1]
    assert operacion.codigo_plantilla == "CUENTAS_RECLASIFICACION"
    assert operacion.clave_evento == "CTA-SUBPRODUCTO:3"
    assert operacion.importes == {"PRINCIPAL": Decimal(125), "RETENIDO": Decimal(0)}
    assert operacion.cuentas_por_rol == {
        ("PRODUCTO", "CAPITAL"): 2001,
        ("CONTRAPRODUCTO", "CAPITAL"): 2002,
    }
    consultas = [str(llamada.args[0]) for llamada in conn.execute.call_args_list]
    assert "UPDATE Cuentas.CuentaAutorizado" in consultas[3]
    if falla_contable:
        assert len(consultas) == 4
    else:
        assert "INSERT Cuentas.CuentaEvento" in consultas[4]
        parametros = conn.execute.call_args.args[1]
        assert (
            parametros["producto"],
            parametros["destino"],
            parametros["cuenta"],
        ) == (6, 5, 8)
        assert "Asiento 45." in parametros["detalle"]
    conn.commit.assert_not_called()


def test_liberacion_cta_reintenta_sin_duplicar_asiento_y_respeta_modulo(monkeypatch):
    conn = Mock(spec=Connection)
    cuenta = {"IdCuenta": 8, "SaldoRetenido": Decimal(60)}
    retencion = {
        "Origen": "Modulo",
        "ModuloOrigen": "Creditos",
        "Estado": "Activa",
        "ClaveLiberacion": None,
        "IdAsiento": 10,
        "IdRetencion": 9,
        "IdSubProductoOrigen": 4,
        "Monto": Decimal(60),
    }
    ahora = datetime(2026, 11, 25, 19)
    fecha_operacion = (27, date(2026, 11, 26))
    monkeypatch.setattr(r, "ahora_ecuador", Mock(return_value=ahora))
    monkeypatch.setattr(r, "fijar_fecha", Mock(return_value=fecha_operacion))
    contabilizar = Mock(return_value=11)
    monkeypatch.setattr(r, "_contabilizar", contabilizar)
    with pytest.raises(HTTPException) as error:
        r.liberar_retencion(
            conn, cuenta, retencion, 1, "Garantía resuelta", clave="QA-9"
        )
    assert error.value.status_code == 409
    conn.execute.assert_not_called()

    assert (
        r.liberar_retencion(
            conn,
            cuenta,
            retencion,
            1,
            "Garantía resuelta",
            clave="QA-9",
            modulo="Creditos",
            solicitud=3,
        )
        == 11
    )
    contabilizar.assert_called_once_with(
        conn,
        cuenta,
        1,
        "QA-9",
        Decimal(60),
        ahora,
        fecha_operacion,
        alta=False,
        asiento_original=10,
        subproducto_origen=4,
    )
    sql, parametros = conn.execute.call_args.args
    assert "SaldoRetenido=SaldoRetenido-:monto" in str(sql)
    assert (parametros["estado"], parametros["asiento"], parametros["monto"]) == (
        "Liberada",
        11,
        Decimal(60),
    )

    liberada = {
        **retencion,
        "Estado": "Liberada",
        "ClaveLiberacion": "QA-9",
        "IdSolicitudLiberacion": 3,
        "MotivoLiberacion": "Garantía resuelta",
        "IdAsientoLiberacion": 11,
    }
    assert (
        r.liberar_retencion(
            conn,
            {**cuenta, "SaldoRetenido": Decimal(0)},
            liberada,
            1,
            "Garantía resuelta",
            clave="QA-9",
            modulo="Creditos",
            solicitud=3,
        )
        == 11
    )
    assert contabilizar.call_count == conn.execute.call_count == 1


@pytest.mark.parametrize(
    ("tipo", "saldo", "monto"),
    [("OrdenJudicial", 40, 40), ("OrdenJudicial", 0, 0), ("Administrativa", 100, 60)],
)
def test_importe_retenido_respeta_el_disponible(tipo, saldo, monto):
    alta = r.Alta.model_validate(
        {
            "tipoRetencion": tipo,
            "monto": 60,
            "motivo": "Orden de prueba",
            "documentoReferencia": "QA-123",
        }
    )
    fila = {"Estado": "Activa", "Saldo": Decimal(saldo), "SaldoRetenido": Decimal(0)}
    assert r.monto_aplicable(fila, alta) == monto


def test_retencion_administrativa_rechaza_monto_mayor_al_disponible():
    alta = r.Alta.model_validate(
        {
            "tipoRetencion": "Administrativa",
            "monto": 60,
            "motivo": "Prueba",
            "documentoReferencia": "QA-123",
        }
    )
    with pytest.raises(HTTPException) as error:
        r.monto_aplicable(
            {"Estado": "Activa", "Saldo": Decimal(100), "SaldoRetenido": Decimal(50)},
            alta,
        )
    assert error.value.status_code == 409
    assert isinstance(error.value.detail, dict)
    assert cast(dict[str, object], error.value.detail)["code"] == "SALDO_INSUFICIENTE"


def test_alta_y_liberacion_requieren_permiso_y_cola():
    paths = app.openapi()["paths"]
    for ruta in (
        "/api/v1/cuentas/{idCuenta}/retenciones",
        "/api/v1/cuentas/{idCuenta}/retenciones/{idRet}/liberacion",
    ):
        assert "202" in paths[ruta]["post"]["responses"]
        assert paths[ruta]["post"]["security"]

    registro = registro_inicial()
    for codigo, tipo in [
        ("CTA-RETENCION", "CuentaRetencion"),
        ("CTA-LIBERACION", "Retencion"),
    ]:
        op = registro.obtener(codigo, tipo)
        assert op.permiso_aprobacion == op.permiso_ejecucion == "cta-retencion"
        assert not op.solicitud_directa
        assert op.base == "cooperativa"


def test_sesion_de_cumplimiento_puede_solicitar_con_permiso_y_agencia():
    roles = normalizar_roles(["org-cumplimiento"], None)
    assert roles == ("CUMPLIMIENTO",)
    sesion = usuario_con_roles(*roles)
    assert require_permiso("cta-retencion")(sesion) == sesion
    operacion = registro_inicial().obtener("CTA-RETENCION", "CuentaRetencion")
    actor = Actor(
        "cumplimiento", "org-qa", None, 1, roles, frozenset(sesion.permisos), ("001",)
    )
    Servicio.puede_solicitar(actor, operacion, Objetivo("CuentaRetencion", "8", "001"))

    with pytest.raises(HTTPException) as ausencia:
        require_permiso("cta-retencion")(usuario_con_roles("ASESOR"))
    assert ausencia.value.status_code == 403
    with pytest.raises(HTTPException) as agencia:
        Servicio.puede_solicitar(
            actor, operacion, Objetivo("CuentaRetencion", "8", "002")
        )
    assert agencia.value.status_code == 404


@pytest.mark.parametrize("fase", ["preparar", "aplicar"])
def test_rechaza_fecha_fin_anterior_al_dia_contable_tras_el_corte(monkeypatch, fase):
    conn = Mock(spec=Connection)
    conn.execute.return_value.one_or_none.return_value = None
    ahora = datetime(2026, 11, 27, 19)
    monkeypatch.setattr(r, "ahora_ecuador", Mock(return_value=ahora))
    monkeypatch.setattr(aprobacion, "ahora_ecuador", Mock(return_value=ahora))
    dia = Mock(return_value=(8, date(2026, 11, 30)))
    monkeypatch.setattr(r, "fecha_contable", dia)
    monkeypatch.setattr(r, "fijar_fecha", dia)
    monkeypatch.setattr(
        r,
        "cuenta",
        Mock(
            return_value={
                "IdCuenta": 8,
                "Estado": "Activa",
                "Saldo": Decimal(100),
                "SaldoRetenido": Decimal(0),
            }
        ),
    )
    manejador = aprobacion.AltaRetencion()
    objetivo = Objetivo("CuentaRetencion", "8", "001")
    datos = {
        "datos": {
            "tipoRetencion": "Administrativa",
            "monto": "10.00",
            "motivo": "Motivo de prueba",
            "documentoReferencia": "QA-1",
            "fechaFin": "2026-11-27",
        },
        "actor": 1,
    }
    with pytest.raises(HTTPException) as error:
        if fase == "preparar":
            manejador.preparar(conn, objetivo, datos, ahora.date())
        else:
            manejador.aplicar(conn, objetivo, datos, "solicitante", 5)
    assert error.value.status_code == (422 if fase == "preparar" else 409)
    assert isinstance(error.value.detail, dict)
    assert cast(dict[str, object], error.value.detail)["code"] == (
        "FECHA_RETENCION_INVALIDA" if fase == "preparar" else "SOLICITUD_DESACTUALIZADA"
    )
    assert conn.execute.call_count == (0 if fase == "preparar" else 1)


def test_consulta_retenciones_limita_cuenta_a_la_agencia_en_sql():
    conn = Mock(spec=Connection)
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = None
    with pytest.raises(HTTPException) as error:
        r.listar(conn, 8, "002")
    assert error.value.status_code == 404
    conn.execute.assert_called_once()
    sql, parametros = conn.execute.call_args.args
    assert "WHERE IdCuenta=:id AND IdAgencia=" in str(sql)
    assert parametros == {"id": 8, "agencia": "002"}


@pytest.mark.parametrize("agencia", [None, "002"])
def test_cambio_subproducto_rechaza_agencia_ajena_antes_de_bloquear(
    monkeypatch, agencia
):
    conn = Mock(spec=Connection)
    conn.execute.return_value.mappings.return_value = []
    proteger_cliente = Mock()
    proteger_cuenta = Mock()
    monkeypatch.setattr(cambio.clientes, "bloquear_cliente", proteger_cliente)
    monkeypatch.setattr(cambio, "bloquear_cuenta", proteger_cuenta)

    with pytest.raises(HTTPException) as error:
        cambio.CambioSubproducto().preparar(
            conn,
            Objetivo("Cuenta", "8", agencia),
            {"idSubProducto": 5, "realizadoPor": 1},
            date(2026, 12, 1),
        )

    assert error.value.status_code == 404
    if agencia is None:
        conn.execute.assert_not_called()
    else:
        assert conn.execute.call_count == 1
        sql, parametros = conn.execute.call_args.args
        assert "IdAgencia = :agencia" in str(sql)
        assert parametros == {"id_cuenta": 8, "agencia": agencia}
    proteger_cliente.assert_not_called()
    proteger_cuenta.assert_not_called()


def test_pago_judicial_exige_permisos_independientes_y_encola_por_api():
    contrato = app.openapi()["paths"]
    ruta = "/api/v1/cuentas/{idCuenta}/retenciones/{idRet}/ejecucion"
    assert "202" in contrato[ruta]["post"]["responses"]
    op = registro_inicial().obtener("RET-EJECUTAR", "Retencion")
    assert op.permiso_ejecucion == "ret-ejecutar"
    assert op.permiso_aprobacion == "ret-ejecutar:aprobar"
    assert not op.solicitud_directa
    assert op.codigos_excluyentes == {"CTA-LIBERACION"}
    assert (
        "RET-EJECUTAR"
        in registro_inicial().obtener("CTA-LIBERACION", "Retencion").codigos_excluyentes
    )
    with pytest.raises(HTTPException) as denegado:
        require_permiso("ret-ejecutar")(usuario_con_roles("CUMPLIMIENTO", "ADMIN"))
    assert denegado.value.status_code == 403


def test_liberacion_solo_por_lo_que_queda(monkeypatch):
    conn = Mock(spec=Connection)
    contabilizar = Mock(return_value=42)
    monkeypatch.setattr(r, "_contabilizar", contabilizar)
    monkeypatch.setattr(r, "fijar_fecha", lambda *_: (1, date.today()))
    ret = {
        "Origen": "Manual",
        "ClaveLiberacion": None,
        "Estado": "Activa",
        "IdAsiento": 1,
        "IdSubProductoOrigen": 1,
        "IdRetencion": 2,
        "Monto": Decimal(60),
        "MontoPagado": Decimal(20),
    }
    r.liberar_retencion(
        conn,
        {"IdCuenta": 1, "SaldoRetenido": Decimal(40)},
        ret,
        7,
        "Orden",
        clave="CTA-LIBERACION:5",
        solicitud=5,
    )
    assert contabilizar.call_args.args[4] == 40
    assert conn.execute.call_args.args[1]["monto"] == 40


def test_vencimiento_revalida_tipo_judicial(monkeypatch):
    from unittest.mock import MagicMock

    from app.modules.cuentas import retenciones_tarea as tarea

    engine = MagicMock()
    conn = engine.connect.return_value.__enter__.return_value
    conn.execute.return_value.all.return_value = [(1, 2)]
    conn.execute.return_value.scalar.return_value = None
    monkeypatch.setattr(tarea, "get_engine", lambda _: engine)
    monkeypatch.setattr(tarea, "resolver_id_fecha_contable", lambda *_: 1)
    monkeypatch.setattr(tarea, "obtener_por_id", lambda *_: {"fecha": date.today()})
    monkeypatch.setattr(r, "cuenta", lambda *_: {})
    monkeypatch.setattr(
        r,
        "retencion",
        lambda *_: {"Estado": "Activa", "TipoRetencion": "OrdenJudicial"},
    )
    liberar = Mock()
    monkeypatch.setattr(r, "liberar_retencion", liberar)
    tarea.liberar_vencidas()
    liberar.assert_not_called()


def test_orden_judicial_sin_levantamiento_no_se_libera():
    with pytest.raises(HTTPException, match="LEVANTAMIENTO_REQUERIDO"):
        r.verificar_levantamiento(Mock(), {}, {"TipoRetencion": "OrdenJudicial"}, None)
