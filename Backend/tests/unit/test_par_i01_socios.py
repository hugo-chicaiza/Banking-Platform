"""PAR-I01: intermediación solo con socios, operaciones autorizadas por segmento y lo
que ve el aprobador."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import ProgrammingError

from app.modules.aprobaciones.registro import Objetivo
from app.modules.creditos.desembolso_sis import AdaptadorDesembolso
from app.modules.cuentas import service as cuentas
from app.modules.organizacion import (
    actividades,
    aprobacion,
    autorizaciones,
    service,
    socios,
)
from app.modules.parametros.service import hoy
from app.modules.transacciones import nucleo

# Antes de que conftest las sustituya en cada prueba
_PERMITIDA = autorizaciones._permitida
_SEGMENTO = autorizaciones._segmento


def _codigo(error: pytest.ExceptionInfo[HTTPException]) -> str:
    detalle: Any = error.value.detail
    return str(detalle["code"])


@pytest.mark.parametrize(
    "tipo,autorizacion,socio,rechazo",
    [
        (None, None, False, None),  # sin tipo registrado no se bloquea nada
        ("Cerrada", None, True, None),
        ("Cerrada", "SEPS-1", False, "OPERACION_SOLO_SOCIOS"),
        ("Abierta", None, True, None),
        ("Abierta", "SEPS-1", False, None),
        ("Abierta", None, False, "AUTORIZACION_TERCEROS_REQUERIDA"),
    ],
)
def test_intermediacion_con_quien_no_es_socio(
    monkeypatch, tipo, autorizacion, socio, rechazo
):
    monkeypatch.setattr(socios, "_regla", lambda _: (tipo, autorizacion))
    conn = MagicMock()
    conn.execute.return_value.scalar.return_value = int(socio)
    if rechazo is None:
        socios.exigir(conn, 9)
        return
    with pytest.raises(HTTPException) as error:
        socios.exigir(conn, 9)
    assert _codigo(error) == rechazo


def test_el_aporte_que_hace_socio_no_se_bloquea(monkeypatch):
    monkeypatch.setattr(socios, "_regla", lambda _: ("Cerrada", None))
    monkeypatch.setattr(socios, "es_cuenta_de_aportaciones", lambda *_: True)
    socios.exigir_por_cuenta(MagicMock(), 1, 9)


@pytest.fixture
def base(monkeypatch):
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "before_cursor_execute", retval=True)
    def sin_bloqueos(conn, cursor, sql, params, context, executemany):
        return sql.replace("WITH (HOLDLOCK)", ""), params

    monkeypatch.setattr(autorizaciones, "_permitida", _PERMITIDA)
    monkeypatch.setattr(autorizaciones, "_segmento", lambda *_: 3)
    with engine.connect() as conn:
        conn.execute(text("ATTACH DATABASE ':memory:' AS Organizacion"))
        conn.execute(text("ATTACH DATABASE ':memory:' AS Transacciones"))
        conn.execute(
            text(
                """CREATE TABLE Organizacion.AutorizacionOperacion
                (IdAutorizacion INTEGER PRIMARY KEY, Segmento INT,
                 CodigoTransaccion TEXT, Permitida INT, VigenteDesde DATE,
                 Motivo TEXT, RegistradoPor INT)"""
            )
        )
        yield conn
    engine.dispose()


def _registrar(conn, permitida, desde, segmento=3, codigo="Deposito"):
    autorizaciones.registrar(
        conn,
        {
            "segmento": segmento,
            "codigo_transaccion": codigo,
            "permitida": permitida,
            "vigente_desde": desde,
            "motivo": "Resolución",
        },
        1,
    )


def test_manda_la_ultima_autorizacion_vigente_del_segmento(base):
    autorizaciones.exigir(base, "Deposito")  # sin registro no se restringe
    _registrar(base, False, hoy(), segmento=1)
    _registrar(base, False, hoy() + timedelta(days=1))
    autorizaciones.exigir(base, "Deposito")
    _registrar(base, False, hoy())
    with pytest.raises(HTTPException) as error:
        autorizaciones.exigir(base, "Deposito")
    assert _codigo(error) == "OPERACION_NO_AUTORIZADA"
    _registrar(base, True, hoy())
    autorizaciones.exigir(base, "Deposito")


def test_la_matriz_no_habilita_ni_opera_lo_no_autorizado(monkeypatch):
    monkeypatch.setattr(
        autorizaciones, "_permitida", lambda _, codigo, __: codigo != "Suspendida"
    )
    contenido = {
        "actividades": [{"codigoTransaccion": "Suspendida", "permitida": True}],
        "motivo": "Ajuste",
        "actor": 4,
    }
    destino = Objetivo("MatrizOficina", "Ventanilla", None)
    with pytest.raises(HTTPException) as error:
        aprobacion.MatrizActividades().preparar(MagicMock(), destino, contenido, hoy())
    assert _codigo(error) == "OPERACION_NO_AUTORIZADA"
    # Aunque el tipo de oficina no tenga matriz, la suspensión rige al operar
    monkeypatch.setattr(actividades, "_reglas", lambda *_: [])
    with pytest.raises(HTTPException) as error:
        actividades.verificar(MagicMock(), "005", "Suspendida", lambda: None)
    assert _codigo(error) == "OPERACION_NO_AUTORIZADA"


@pytest.mark.parametrize(
    "contenido,esperado",
    [
        (
            {
                "estado": "C",
                "fechaCierre": "2026-12-28",
                "resolucionCierre": "RES-1",
                "motivo": "Cierre",
                "fechaAvisoCierre": "2026-12-20",
            },
            {
                "fechaCierre": "2026-12-28",
                "resolucionCierre": "RES-1",
                "fechaAvisoCierre": "2026-12-20",
                "cierreDispuestoPorControl": False,
            },
        ),
        (
            {"cierreDispuestoPorControl": True},
            {"fechaAvisoCierre": None, "cierreDispuestoPorControl": True},
        ),
    ],
)
def test_el_aprobador_ve_la_constancia(monkeypatch, contenido, esperado):
    manejador = aprobacion.BajaAgencia()
    fila = {"Estado": "A", "FechaCreacion": datetime(2020, 1, 1)}
    monkeypatch.setattr(manejador, "_leer", lambda *_: fila)
    monkeypatch.setattr(manejador, "version", lambda *_: "v1")
    monkeypatch.setattr(service, "validar_cierre", lambda *_: None)
    monkeypatch.setattr(service, "validar_desactivacion", lambda *_: None)
    respuesta = MagicMock()
    respuesta.model_dump.return_value = {"estado": "A"}
    monkeypatch.setattr(service, "a_respuesta", lambda _: respuesta)
    monkeypatch.setattr(aprobacion, "_diferencias", lambda *_: [])
    plan = manejador.preparar(
        MagicMock(), Objetivo("Agencia", "005", "005"), contenido, date(2026, 12, 28)
    )
    assert plan.despues.items() >= esperado.items()


def test_codigos_de_transferencia_interbancaria_vigentes():
    engine = create_engine("sqlite://")
    with engine.connect() as conn:
        conn.execute(text("ATTACH DATABASE ':memory:' AS Transacciones"))
        conn.execute(
            text(
                """CREATE TABLE Transacciones.InterbancariaConfiguracion
                (IdOrganizacion TEXT, IdAgencia TEXT, Hito TEXT, CodigoTipo TEXT,
                 VigenciaDesde DATE)"""
            )
        )
        for agencia, hito, codigo, desde in (
            ("001", "I01", "Vieja", "2026-01-01"),
            ("001", "I01", "Envio", "2026-06-01"),
            ("002", "I01", "Envio", "2026-06-01"),
            ("002", "I03", "Reintegro", "2026-06-01"),
            ("003", "I01", "Futura", "2027-06-01"),
        ):
            conn.execute(
                text(
                    "INSERT INTO Transacciones.InterbancariaConfiguracion "
                    "VALUES('org_1',:a,:h,:c,:d)"
                ),
                {"a": agencia, "h": hito, "c": codigo, "d": desde},
            )
        codigos = actividades.transferencias_interbancarias(
            conn, "org_1", date(2026, 12, 28)
        )
        assert codigos == ["Envio"]
        assert not actividades.transferencias_interbancarias(
            conn, "org_2", date(2026, 12, 28)
        )
    engine.dispose()


@pytest.mark.parametrize(
    "naturaleza,aportaciones,rechazo",
    [
        ("C", False, "OPERACION_SOLO_SOCIOS"),  # abono de quien no es socio
        ("D", False, None),  # retirar lo suyo siempre se puede
        ("C", True, None),  # el aporte que lo hace socio
    ],
)
def test_la_operacion_de_cuenta_aplica_la_regla(
    monkeypatch, naturaleza, aportaciones, rechazo
):
    monkeypatch.setattr(socios, "_regla", lambda _: ("Cerrada", None))
    monkeypatch.setattr(socios, "es_cuenta_de_aportaciones", lambda *_: aportaciones)
    adaptador = AdaptadorDesembolso(Mock())
    adaptador.agencia = "005"
    for nombre in ("bloquear_contexto", "validar", "verificar_custodio"):
        monkeypatch.setattr(adaptador, nombre, lambda *_, **__: None)
    monkeypatch.setattr(nucleo, "fijar_fecha_contable", lambda *_: 20261228)
    monkeypatch.setattr(
        nucleo, "tipo_configurado", lambda *_: {"Naturaleza": naturaleza}
    )
    monkeypatch.setattr(nucleo.cuentas_repo, "obtener_titular_cuenta", lambda *_: 9)
    monkeypatch.setattr(nucleo.clientes_repo, "bloquear_cliente", lambda *_: None)
    monkeypatch.setattr(
        nucleo.repository,
        "obtener_cuenta",
        lambda _, id_: {"IdCuenta": id_, "Estado": "Activa"},
    )
    monkeypatch.setattr(nucleo.repository, "canal_fuera_de_horario", lambda *_: False)
    monkeypatch.setattr(
        nucleo.repository, "operacion_permitida_en_canal", lambda *_: True
    )
    monkeypatch.setattr(nucleo, "verificar_operable", lambda *_: None)
    monkeypatch.setattr(actividades, "_reglas", lambda *_: [])
    autorizar = Mock(return_value=({"CodigoRespuesta": "00"}, None))
    monkeypatch.setattr(nucleo, "autorizar", autorizar)
    conn = MagicMock()
    conn.execute.return_value.scalar.return_value = 0
    peticion = nucleo.Peticion(
        usuario=Mock(roles=("SUPERVISOR",)),
        id_usuario=1,
        ip="",
        clave="k",
        huella=b"",
        fecha_hora=datetime(2026, 12, 28, 10),
    )

    def validar() -> None:
        nucleo._validar(
            conn,
            adaptador,
            peticion,
            "Deposito",
            1,
            10,
            Decimal(100),
            prevalidacion=False,
        )

    if rechazo is None:
        validar()
        autorizar.assert_called_once()
        return
    with pytest.raises(HTTPException) as error:
        validar()
    assert _codigo(error) == rechazo
    autorizar.assert_not_called()


@pytest.mark.parametrize(
    "tipo,esperado",
    [
        ("AHORRO_VISTA", "OPERACION_SOLO_SOCIOS"),
        # pasa la regla y sigue hasta la elegibilidad
        ("CERTIFICADO_APORTACION", "SUBPRODUCTO_NO_ELEGIBLE"),
    ],
)
def test_apertura_de_quien_no_es_socio(monkeypatch, tipo, esperado):
    monkeypatch.setattr(socios, "_regla", lambda _: ("Cerrada", None))
    monkeypatch.setattr(
        cuentas.clientes_repository, "bloquear_cliente", lambda *_: {"a": 1}
    )
    monkeypatch.setattr(cuentas, "cliente_habilitado", lambda *_: Mock(habilitado=True))
    monkeypatch.setattr(
        cuentas.repository,
        "obtener_subproducto",
        lambda *_: {
            "tipo_producto": "Cuenta",
            "codigo_tipo_producto": tipo,
            "codigo_subproducto": "APO001-STD",
        },
    )
    monkeypatch.setattr(
        cuentas.productos_service, "cliente_elegible", lambda *_: (False, [])
    )
    conn = MagicMock()
    conn.execute.return_value.scalar.return_value = 0
    with pytest.raises(HTTPException) as error:
        cuentas.abrir_cuenta_pendiente(
            conn, Mock(id_cliente=9, id_sub_producto=1), "001", 1
        )
    assert _codigo(error) == esperado


@pytest.mark.parametrize("historial,ficha,esperado", [(2, 5, 2), (None, 4, 4)])
def test_segmento_del_historial_y_si_no_el_de_la_ficha(
    monkeypatch, historial, ficha, esperado
):
    monkeypatch.setattr(autorizaciones.segmento, "vigente", lambda *_: historial)
    monkeypatch.setattr(
        autorizaciones.repository, "obtener_entidad", lambda _: {"segmento": ficha}
    )
    assert _SEGMENTO(MagicMock(), hoy()) == esperado


def test_aprobar_otra_operacion_no_desactualiza_la_solicitud(base, monkeypatch):
    monkeypatch.setattr(autorizaciones, "_segmento", lambda *_: 3)
    manejador = aprobacion.AutorizacionSegmento()
    objetivo = Objetivo("AutorizacionOperacion", "3-Deposito", None)
    _registrar(base, True, hoy())
    antes = manejador.version(base, objetivo)
    _registrar(base, False, hoy(), codigo="Retiro")
    assert manejador.version(base, objetivo) == antes
    _registrar(base, False, hoy())
    assert manejador.version(base, objetivo) != antes
    plan = manejador.preparar(
        base,
        objetivo,
        {
            "segmento": 3,
            "codigoTransaccion": "Deposito",
            "permitida": True,
            "vigenteDesde": hoy().isoformat(),
            "motivo": "Levantamiento",
            "actor": 4,
        },
        hoy(),
    )
    assert (plan.antes["permitida"], plan.despues["permitida"]) == (False, True)


def test_la_suspension_rige_aunque_haya_una_autorizacion_programada(base):
    manana = hoy() + timedelta(days=1)
    _registrar(base, True, manana)
    _registrar(base, False, hoy())
    for fecha in (hoy(), manana):
        fila = autorizaciones.rige(base, 3, "Deposito", fecha)
        assert fila is not None and not fila["permitida"]
    # La levanta una autorización posterior
    _registrar(base, True, manana)
    fila = autorizaciones.rige(base, 3, "Deposito", manana)
    assert fila is not None and fila["permitida"]


def test_no_se_pide_una_autorizacion_hacia_atras(base):
    contenido = {
        "segmento": 3,
        "codigoTransaccion": "Deposito",
        "permitida": True,
        "vigenteDesde": (hoy() - timedelta(days=1)).isoformat(),
        "motivo": "Tarde",
        "actor": 4,
    }
    with pytest.raises(HTTPException) as error:
        aprobacion.AutorizacionSegmento().preparar(
            base,
            Objetivo("AutorizacionOperacion", "3-Deposito", None),
            contenido,
            hoy(),
        )
    assert _codigo(error) == "VIGENCIA_PASADA"


def test_sin_la_migracion_no_se_restringe_nada():
    conn = MagicMock()
    conn.execute.side_effect = ProgrammingError("", {}, Exception("42S02"))
    assert autorizaciones.rige(conn, 3, "Deposito", hoy()) is None
    conn.execute.side_effect = ProgrammingError("", {}, Exception("42000"))
    with pytest.raises(ProgrammingError):
        autorizaciones.listar(conn)


@pytest.mark.parametrize(
    "estado,pagado,socio",
    [
        ("Activa", None, True),
        ("Inactiva", None, True),
        ("Bloqueada", None, True),
        ("Activa", 40, True),  # redención a medio pagar
        ("Activa", 100, False),
        ("Cerrada", None, False),
        ("PendienteDeposito", None, False),
    ],
)
def test_quien_es_socio(estado, pagado, socio):
    engine = create_engine("sqlite://")
    with engine.connect() as conn:
        for sql in (
            "ATTACH DATABASE ':memory:' AS Cuentas",
            "ATTACH DATABASE ':memory:' AS ProductosFinancieros",
            (
                "CREATE TABLE Cuentas.Cuenta (IdCuenta INT, IdCliente INT, "
                "IdSubProducto INT, Estado TEXT, FechaActivacion TEXT)"
            ),
            (
                "CREATE TABLE Cuentas.RedencionAportes "
                "(IdCuenta INT, MontoNeto INT, MontoPagado INT)"
            ),
            (
                "CREATE TABLE ProductosFinancieros.SubProducto "
                "(IdSubProducto INT, IdProducto INT, CodigoSubProducto TEXT)"
            ),
            (
                "CREATE TABLE ProductosFinancieros.Producto "
                "(IdProducto INT, IdTipoProducto INT)"
            ),
            (
                "CREATE TABLE ProductosFinancieros.TipoProducto "
                "(IdTipoProducto INT, Codigo TEXT)"
            ),
            "INSERT INTO ProductosFinancieros.SubProducto VALUES (1,1,'APO001-STD')",
            "INSERT INTO ProductosFinancieros.Producto VALUES (1,1)",
            (
                "INSERT INTO ProductosFinancieros.TipoProducto VALUES "
                "(1,'CERTIFICADO_APORTACION')"
            ),
        ):
            conn.execute(text(sql))
        conn.execute(
            text("INSERT INTO Cuentas.Cuenta VALUES (1,9,1,:e,NULL)"), {"e": estado}
        )
        if pagado is not None:
            conn.execute(
                text("INSERT INTO Cuentas.RedencionAportes VALUES (1,100,:p)"),
                {"p": pagado},
            )
        assert bool(conn.execute(socios._ES_SOCIO, {"cliente": 9}).scalar()) is socio
        assert socios.total(conn) == int(socio)
    engine.dispose()
