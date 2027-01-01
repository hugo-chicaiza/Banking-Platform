"""GOB-I03 · Autorización, cobro único por período, reverso y requisitos por producto.

Corre sobre SQLite para probar las consultas de verdad. Los bloqueos, las políticas de fila y
las migraciones se prueban en tests/integration/test_gob_i03_aportes_sql.py.
"""

from collections.abc import Iterator
from contextlib import nullcontext
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import Engine, create_engine, event, func, insert, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import StaticPool

from app.core.database import entidad
from app.core.tareas import registro
from app.modules.aprobaciones.registro import Objetivo
from app.modules.creditos import registro_solicitud
from app.modules.cuentas import aportes, aportes_debito
from app.modules.cuentas import aportes_automaticos as automaticos
from app.modules.cuentas import aportes_repository as repo
from app.modules.cuentas.aportes_automaticos import AUTORIZACION, COBRO
from app.modules.productos import programacion
from app.modules.productos import requisitos_aportes as requisitos
from tests.sesion import usuario_con_roles

HOY = date(2027, 1, 15)
AHORA = datetime(2027, 1, 15, 15, tzinfo=UTC)
CUENTA, AHORRO, CLIENTE = 501, 601, 100
_TABLAS = (
    (
        "CREATE TABLE Cuentas.AporteAutomatico (IdAporteAutomatico INTEGER PRIMARY KEY,"
        " IdEntidad, IdCuenta, IdCuentaAhorro, IdCliente, IdAgencia, Modalidad, Dia, IdCredito,"
        " Monto, VigenciaDesde, VigenciaHasta, IdArchivo, Estado, RegistradoPor, RegistradoUtc,"
        " VerificadoPor, VerificadoUtc, SuspendidoPor, SuspendidoUtc, MotivoSuspension)"
    ),
    (
        "CREATE TABLE Cuentas.AporteAutomaticoCobro (IdCobro INTEGER PRIMARY KEY, IdEntidad,"
        " IdAporteAutomatico, IdCuenta, Periodo, Monto, Estado, CodigoMotivo, Intentos,"
        " PrimerIntento, UltimoIntento, IdTransaccion, UNIQUE(IdEntidad, IdCuenta, Periodo))"
    ),
    (
        "CREATE TABLE Cuentas.Cuenta (IdCuenta, IdEntidad, NumeroCuenta, IdCliente, IdAgencia,"
        " IdSubProducto, Estado, FechaActivacion)"
    ),
    (
        "INSERT INTO Cuentas.Cuenta VALUES"
        " (601,1,'000000001234',100,'001',11,'Activa','2026-01-01 12:00:00.000000'),"
        " (602,1,'000000005678',999,'001',11,'Activa','2026-01-01 12:00:00.000000'),"
        " (501,1,'000000009999',100,'001',12,'Activa','2026-12-01 12:00:00.000000')"
    ),
    (
        "CREATE TABLE ProductosFinancieros.SubProducto (IdEntidad, IdSubProducto, IdProducto,"
        " CodigoSubProducto, NombreSubProducto, Estado, EstadoSubProducto)"
    ),
    (
        "INSERT INTO ProductosFinancieros.SubProducto VALUES"
        " (1,11,1,'AHO001-STD','Ahorro','A','Activo'),"
        " (1,12,2,'APO001-STD','Certificados','A','Activo'),"
        " (1,13,3,'CRE001','Consumo','A','Activo')"
    ),
    (
        "CREATE TABLE ProductosFinancieros.Producto (IdProducto, TipoCuenta, Estado,"
        " EstadoProducto)"
    ),
    (
        "INSERT INTO ProductosFinancieros.Producto VALUES (1,'Ahorro','A','Activo'),"
        " (2,NULL,'A','Activo'), (3,NULL,'A','Activo')"
    ),
    (
        "CREATE TABLE ProductosFinancieros.ProductoRestriccion (IdEntidad, IdSubProducto,"
        " TipoRestriccion, Dias, Monto, VigenciaDesde, VigenciaHasta, Estado)"
    ),
    "CREATE TABLE Credito.Credito (IdEntidad, IdCredito, IdCliente, Estado)",
    "INSERT INTO Credito.Credito VALUES (1,70,100,'Vigente'), (1,71,999,'Vigente')",
    (
        "CREATE TABLE Credito.CreditoCuota (IdEntidad, IdCredito, Vencimiento, Estado,"
        " ReemplazadaDesde)"
    ),
    (
        "CREATE TABLE Clientes.ClienteArchivo (IdEntidad, IdArchivo, IdCliente, ClaseDocumento,"
        " NombreOriginal, EstadoAnalisis, Reemplazado, FechaSubida)"
    ),
    (
        "INSERT INTO Clientes.ClienteArchivo VALUES"
        " (1,9,100,'AUTORIZACION_DEBITO','firmada.pdf','Limpio',0,NULL),"
        " (1,10,100,'AUTORIZACION_DEBITO','sospechosa.pdf','Pendiente',0,NULL),"
        " (1,11,999,'AUTORIZACION_DEBITO','ajena.pdf','Limpio',0,NULL)"
    ),
)


def _codigo(error: HTTPException) -> str:
    return cast(dict[str, str], error.detail)["code"]


@pytest.fixture
def motor(monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    motor = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(motor, "connect")
    def _esquemas(dbapi, _registro):
        for esquema in ("Clientes", "Credito", "Cuentas", "ProductosFinancieros"):
            dbapi.execute(f"ATTACH ':memory:' AS {esquema}")

    with motor.begin() as conn:
        for sentencia in _TABLAS:
            conn.exec_driver_sql(sentencia)
    monkeypatch.setattr(
        automaticos, "auditar", lambda *_a, **_k: nullcontext(MagicMock())
    )
    monkeypatch.setattr(
        repo,
        "cuenta",
        Mock(
            return_value={
                "IdCuenta": CUENTA,
                "IdCliente": CLIENTE,
                "IdSubProducto": 12,
                "Estado": "Activa",
                "EstadoCliente": "Activo",
            }
        ),
    )
    monkeypatch.setattr(repo, "redencion", Mock(return_value=None))
    with entidad.en_entidad(entidad.Entidad(1)):
        yield motor
    motor.dispose()


@pytest.fixture
def banco(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Lo que el cobro pide a otros módulos: saldo, tope, restricciones y contabilidad."""
    estado = SimpleNamespace(
        saldo=Decimal("100.00"), restricciones=[], debitos=[], eventos=[]
    )
    estado.validar = Mock(return_value=aportes.AporteValidado(CLIENTE, "CA"))
    monkeypatch.setattr(aportes, "validar_aporte", estado.validar)
    monkeypatch.setattr(aportes_debito.actividades, "verificar", Mock())
    monkeypatch.setattr(aportes_debito.nucleo, "verificar_operable", Mock())
    monkeypatch.setattr(
        aportes_debito.repository, "saldo_disponible", lambda *_: estado.saldo
    )
    monkeypatch.setattr(
        aportes_debito.productos_repo,
        "restricciones_vigentes",
        lambda *_: estado.restricciones,
    )

    def debitar(_conn, autorizacion, *_a):
        estado.debitos.append(autorizacion["Monto"])
        estado.saldo -= autorizacion["Monto"]
        return 9000 + len(estado.debitos)

    monkeypatch.setattr(aportes_debito, "_debitar", debitar)
    monkeypatch.setattr(
        aportes_debito,
        "encolar_evento",
        lambda _conn, **datos: estado.eventos.append(datos),
    )
    return estado


def _datos(**cambios: Any) -> automaticos.NuevaAutorizacion:
    return automaticos.NuevaAutorizacion.model_validate(
        {
            "idCuentaAhorro": AHORRO,
            "monto": "5.00",
            "modalidad": "DIA_FIJO",
            "dia": 10,
            "vigenciaDesde": "2027-01-15",
            "vigenciaHasta": "2029-01-15",
            "idArchivo": 9,
            **cambios,
        }
    )


def _registrar(motor: Engine, actor: int = 7, hoy: date = HOY, **cambios: Any) -> int:
    with motor.connect() as conn:
        return automaticos.registrar(
            conn,
            usuario_con_roles("ASESOR"),
            actor,
            "001",
            CUENTA,
            _datos(**cambios),
            hoy,
            "",
        )


def _verificar(motor: Engine, id_: int, actor: int = 8, aprobada: bool = True) -> None:
    with motor.connect() as conn:
        automaticos.verificar(
            conn,
            usuario_con_roles("SUPERVISOR"),
            actor,
            "001",
            CUENTA,
            id_,
            automaticos.Verificacion(aprobada=aprobada),
            HOY,
            AHORA,
            "",
        )


def _suspender(motor: Engine, id_: int) -> None:
    with motor.connect() as conn:
        automaticos.suspender(
            conn,
            usuario_con_roles("ASESOR"),
            7,
            "001",
            CUENTA,
            id_,
            automaticos.Suspension(motivo="Lo pidió el cliente"),
            AHORA,
            "",
        )


def _activa(motor: Engine, **cambios: Any) -> int:
    valores = {
        "IdEntidad": 1,
        "IdCuenta": CUENTA,
        "IdCuentaAhorro": AHORRO,
        "IdCliente": CLIENTE,
        "IdAgencia": "001",
        "Modalidad": "DIA_FIJO",
        "Dia": 10,
        "Monto": Decimal("5.00"),
        "VigenciaDesde": date(2027, 1, 1),
        "VigenciaHasta": date(2028, 12, 31),
        "IdArchivo": 9,
        "Estado": "ACTIVA",
        "RegistradoPor": 7,
        "VerificadoPor": 8,
        **cambios,
    }
    with motor.begin() as conn:
        conn.execute(insert(AUTORIZACION).values(**valores))
        return int(
            conn.execute(
                select(func.max(AUTORIZACION.c.IdAporteAutomatico))
            ).scalar_one()
        )


def _cobrar(motor: Engine, id_: int, fecha: date = HOY) -> bool:
    with motor.begin() as conn:
        return aportes_debito.cobrar(
            conn, id_autorizacion=id_, fecha=fecha, canal=5, actor=99
        )


def _cobros(motor: Engine) -> list[tuple[int, str, str | None, int]]:
    with motor.connect() as conn:
        return [
            (f.Periodo, f.Estado, f.CodigoMotivo, f.Intentos)
            for f in conn.execute(select(COBRO).order_by(COBRO.c.Periodo))
        ]


# --- Autorización -------------------------------------------------------------------


@pytest.mark.parametrize(
    "cambios",
    [
        {"dia": None},
        {"idCredito": 70},
        {"modalidad": "CON_CUOTA"},
        {"modalidad": "CON_CUOTA", "dia": None},
        {"dia": 29},
        {"monto": "0"},
        {"vigenciaHasta": "2029-01-16"},
        {"vigenciaHasta": "2027-01-14"},
    ],
)
def test_una_autorizacion_incoherente_no_se_acepta(cambios):
    with pytest.raises(ValidationError):
        _datos(**cambios)


def test_dos_anios_desde_un_29_de_febrero():
    assert automaticos.limite(date(2028, 2, 29)) == date(2030, 2, 28)


@pytest.mark.parametrize(
    ("cambios", "codigo"),
    [
        ({"idCuentaAhorro": 602}, "CUENTA_AHORRO_INVALIDA"),
        ({"idCuentaAhorro": CUENTA}, "CUENTA_AHORRO_INVALIDA"),
        ({"idArchivo": 10}, "DOCUMENTO_AUTORIZACION_INVALIDO"),
        ({"idArchivo": 11}, "DOCUMENTO_AUTORIZACION_INVALIDO"),
        (
            {"modalidad": "CON_CUOTA", "dia": None, "idCredito": 71},
            "CREDITO_INVALIDO",
        ),
        (
            {"vigenciaDesde": "2027-01-14", "vigenciaHasta": "2028-01-14"},
            "VIGENCIA_INVALIDA",
        ),
    ],
)
def test_solo_datos_del_mismo_cliente(motor, cambios, codigo):
    with pytest.raises(HTTPException) as error:
        _registrar(motor, **cambios)
    assert _codigo(error.value) == codigo


def test_quien_registra_no_verifica(motor, banco):
    id_ = _registrar(motor)
    with pytest.raises(HTTPException) as error:
        _verificar(motor, id_, actor=7)
    assert error.value.status_code == 403
    assert _codigo(error.value) == "VALIDACION_PROPIA_DENEGADA"
    # Sin verificar no se cobra
    assert _cobrar(motor, id_, date(2027, 2, 10)) is False
    _verificar(motor, id_)
    assert _cobrar(motor, id_, date(2027, 2, 10)) is True


def test_una_sola_en_curso_y_una_vencida_deja_crear_otra(motor):
    _registrar(motor)
    with pytest.raises(HTTPException) as error:
        _registrar(motor)
    assert _codigo(error.value) == "APORTE_AUTOMATICO_EXISTENTE"
    _registrar(
        motor,
        hoy=date(2029, 1, 16),
        vigenciaDesde="2029-01-16",
        vigenciaHasta="2030-01-16",
    )
    with motor.connect() as conn:
        estados = conn.execute(select(AUTORIZACION.c.Estado)).scalars().all()
    assert estados == ["VENCIDA", "PENDIENTE"]


def test_rechazada_no_se_vuelve_a_verificar(motor):
    id_ = _registrar(motor)
    _verificar(motor, id_, aprobada=False)
    with pytest.raises(HTTPException) as error:
        _verificar(motor, id_)
    assert _codigo(error.value) == "ESTADO_INVALIDO"


def test_consulta_y_opciones_solo_de_su_cooperativa(motor):
    _registrar(motor)
    with motor.connect() as conn:
        opciones = automaticos.opciones(conn, CUENTA, "001")
        propia = automaticos.consultar(conn, CUENTA, "001", 7, HOY)
        with entidad.en_entidad(entidad.Entidad(2)):
            ajena = automaticos.consultar(conn, CUENTA, "001", 7, HOY)
            with pytest.raises(HTTPException) as error:
                automaticos._bloquear(conn, CUENTA, 1, "001")
    assert [c.terminacion for c in opciones.cuentas] == ["1234"]
    assert opciones.creditos == [70]
    assert [d.id_archivo for d in opciones.documentos] == [9]
    assert propia.autorizaciones[0].registrada_por_mi is True
    assert propia.autorizaciones[0].id_archivo == 9
    assert ajena.autorizaciones == []
    assert _codigo(error.value) == "APORTE_AUTOMATICO_NO_ENCONTRADO"


# --- Cobro --------------------------------------------------------------------------


def test_dos_ejecuciones_cobran_una_sola_vez(motor, banco):
    id_ = _activa(motor)
    assert _cobrar(motor, id_) is True
    assert _cobrar(motor, id_) is False
    assert banco.debitos == [Decimal("5.00")]
    assert _cobros(motor) == [(202701, "COBRADO", None, 1)]
    # El mes siguiente vuelve a tocar
    assert _cobrar(motor, id_, date(2027, 2, 9)) is False
    assert _cobrar(motor, id_, date(2027, 2, 10)) is True


def test_la_base_impide_un_segundo_cobro_del_periodo(motor, banco):
    _cobrar(motor, _activa(motor))
    with motor.begin() as conn, pytest.raises(IntegrityError):
        conn.execute(insert(COBRO).values(IdEntidad=1, IdCuenta=CUENTA, Periodo=202701))


def test_cambiar_la_autorizacion_no_cobra_dos_veces_el_mes(motor, banco):
    primera = _activa(motor)
    assert _cobrar(motor, primera) is True
    _suspender(motor, primera)
    assert _cobrar(motor, _activa(motor, Monto=Decimal("8.00"))) is False
    assert banco.debitos == [Decimal("5.00")]


def test_suspendida_o_vencida_no_se_cobra(motor, banco):
    id_ = _activa(motor)
    _suspender(motor, id_)
    _suspender(motor, id_)  # Repetir no falla
    assert _cobrar(motor, id_) is False
    vencida = _activa(motor, VigenciaHasta=date(2027, 1, 14))
    assert _cobrar(motor, vencida) is False
    assert (banco.debitos, _cobros(motor)) == ([], [])


def test_sin_fondos_no_cobra_una_parte_y_reintenta(motor, banco):
    id_ = _activa(motor)
    banco.saldo = Decimal("3.00")
    assert _cobrar(motor, id_) is False
    assert banco.debitos == []
    assert _cobros(motor) == [(202701, "PENDIENTE", "SIN_FONDOS", 1)]
    assert banco.eventos[-1]["codigo"] == "CTA_APORTE_NO_COBRADO"
    banco.saldo = Decimal("5.00")
    assert _cobrar(motor, id_, date(2027, 1, 16)) is True
    assert _cobros(motor) == [(202701, "COBRADO", None, 2)]


def test_el_saldo_minimo_del_ahorro_no_se_toca(motor, banco):
    id_ = _activa(motor)
    banco.saldo = Decimal("9.99")
    banco.restricciones = [
        {"tipo_restriccion": "SALDO_MINIMO", "monto": Decimal(5), "dias": None}
    ]
    assert _cobrar(motor, id_) is False
    assert _cobros(motor)[0][2] == "SIN_FONDOS"


@pytest.mark.parametrize(
    ("tipo", "dias", "cobra"),
    [
        ("SIN_TRANSFERENCIAS_SALIDA", None, False),
        ("SIN_RETIROS", None, False),
        ("SIN_RETIROS_DIAS", 900, False),
        ("SIN_RETIROS_DIAS", 30, True),
        ("APORTE_MINIMO", None, True),
    ],
)
def test_restricciones_del_ahorro(motor, banco, tipo, dias, cobra):
    banco.restricciones = [{"tipo_restriccion": tipo, "monto": None, "dias": dias}]
    assert _cobrar(motor, _activa(motor)) is cobra
    assert _cobros(motor)[0][2] == (None if cobra else "AHORRO_SIN_DEBITOS")


def test_sobre_el_tope_se_omite_el_periodo(motor, banco):
    id_ = _activa(motor)
    banco.validar.side_effect = HTTPException(422, {"code": "TOPE_APORTES_EXCEDIDO"})
    assert _cobrar(motor, id_) is False
    banco.validar.side_effect = None
    assert _cobrar(motor, id_, date(2027, 1, 16)) is False
    assert banco.debitos == []
    assert _cobros(motor) == [(202701, "OMITIDO", "TOPE_APORTES_EXCEDIDO", 1)]


def test_un_fallo_de_configuracion_no_se_anota_como_motivo(motor, banco, monkeypatch):
    falla = HTTPException(503, {"code": "CONFIGURACION_INCOMPLETA"})
    monkeypatch.setattr(aportes_debito, "_debitar", Mock(side_effect=falla))
    with pytest.raises(HTTPException):
        _cobrar(motor, _activa(motor))
    assert _cobros(motor) == []


@pytest.mark.parametrize(
    ("cuotas", "cobra", "registrado"),
    [
        ([("2027-01-12", "PAGADA", None)], True, [(202701, "COBRADO", None, 1)]),
        (
            [("2027-01-12", "PARCIAL", None)],
            False,
            [(202701, "PENDIENTE", "CUOTA_PENDIENTE", 1)],
        ),
        (
            [("2026-12-12", "VENCIDA", None), ("2027-01-12", "PAGADA", None)],
            False,
            [(202701, "PENDIENTE", "CUOTA_PENDIENTE", 1)],
        ),
        ([("2027-01-20", "PAGADA", None)], False, []),
        ([("2027-01-12", "PAGADA", "2027-01-05")], False, []),
        ([("2026-12-12", "PAGADA", None)], False, []),
    ],
)
def test_con_la_cuota_solo_si_ya_esta_pagada(motor, banco, cuotas, cobra, registrado):
    with motor.begin() as conn:
        for vence, estado, reemplazo in cuotas:
            conn.exec_driver_sql(
                "INSERT INTO Credito.CreditoCuota VALUES (1,70,?,?,?)",
                (vence, estado, reemplazo),
            )
    id_ = _activa(motor, Modalidad="CON_CUOTA", Dia=None, IdCredito=70)
    assert _cobrar(motor, id_) is cobra
    assert _cobros(motor) == registrado


def test_otra_cooperativa_no_cobra_ni_ve(motor, banco):
    id_ = _activa(motor)
    with entidad.en_entidad(entidad.Entidad(2)):
        assert _cobrar(motor, id_) is False
        with motor.connect() as conn:
            assert aportes_debito._siguiente(conn, HOY, 0) is None
    assert _cobros(motor) == []


def test_el_debito_mueve_contabiliza_y_certifica_el_mismo_monto(monkeypatch):
    d = aportes_debito
    configuracion = SimpleNamespace(
        asiento=d.PLANTILLA, movimiento=None, prefijo="APA", procesamiento="400000"
    )
    monkeypatch.setattr(d, "configuracion_canal", Mock(return_value=configuracion))
    monkeypatch.setattr(d.nucleo, "tipo_configurado", lambda *_: {"Naturaleza": "D"})
    monkeypatch.setattr(d.nucleo, "reloj", lambda _: datetime(2027, 1, 15, 1, 5))
    monkeypatch.setattr(d.nucleo, "fijar_fecha_contable", lambda *_: 20270115)
    monkeypatch.setattr(d, "bloquear_numeracion", lambda _: True)
    monkeypatch.setattr(d, "numerar_transaccion", MagicMock())
    monkeypatch.setattr(d.aportes_pago, "_registro_unico", lambda *_: "A" * 12)
    monkeypatch.setattr(d, "cuenta_contable", lambda _c, sub, *_: f"cta-{sub}")
    movimiento, asiento, emitir = Mock(), Mock(), Mock()
    monkeypatch.setattr(d.repository, "insertar_transaccion", Mock(return_value=9001))
    monkeypatch.setattr(d.repository, "vincular_clave", Mock())
    monkeypatch.setattr(d.repository, "aplicar_movimiento_cuenta", movimiento)
    monkeypatch.setattr(d, "generar_asiento", asiento)
    monkeypatch.setattr(d.libro, "emitir", emitir)
    autorizacion = {
        "IdCuenta": CUENTA,
        "IdCuentaAhorro": AHORRO,
        "IdCliente": CLIENTE,
        "IdAgencia": "001",
        "Monto": Decimal("5.00"),
    }
    preparado = d._Preparado("CA", 12, 11)
    assert d._debitar(MagicMock(), autorizacion, preparado, 202701, HOY, 5, 99) == 9001
    assert [c.args[2:6] for c in movimiento.call_args_list] == [
        (AHORRO, "D", "Origen", Decimal("5.00")),
        (CUENTA, "C", "Destino", Decimal("5.00")),
    ]
    operacion = asiento.call_args.args[1]
    assert operacion.importes == {"PRINCIPAL": Decimal("5.00")}
    assert operacion.cuentas_por_rol == {
        ("PRODUCTO", "CAPITAL"): "cta-11",
        ("CONTRAPRODUCTO", "CAPITAL"): "cta-12",
    }
    assert emitir.call_args.kwargs["monto"] == Decimal("5.00")
    configuracion.asiento = "OTRA"
    with pytest.raises(HTTPException) as error:
        d._debitar(MagicMock(), autorizacion, preparado, 202701, HOY, 5, 99)
    assert error.value.status_code == 503


def test_un_error_no_detiene_a_los_demas(motor, banco, monkeypatch):
    primera, segunda = _activa(motor), _activa(motor, IdCuenta=502)
    seguridad = MagicMock()
    seguridad.connect.return_value.__enter__.return_value.execute.return_value.scalar_one_or_none.return_value = 99
    cooperativa = Mock(wraps=motor)
    monkeypatch.setattr(
        aportes_debito,
        "get_engine",
        lambda base: seguridad if base == "seguridad" else cooperativa,
    )
    monkeypatch.setattr(aportes, "fecha_contable", lambda _: HOY)
    canal = MagicMock()
    canal.__enter__.return_value.execute.return_value.scalar_one_or_none.return_value = 5
    cooperativa.connect.side_effect = [canal, *(motor.connect() for _ in range(3))]
    original = aportes_debito.cobrar

    def cobrar(conn, **datos):
        if datos["id_autorizacion"] == primera:
            raise HTTPException(503, {"code": "CONFIGURACION_INCOMPLETA"})
        return original(conn, **datos)

    monkeypatch.setattr(aportes_debito, "cobrar", cobrar)
    conteo = aportes_debito.ejecutar()
    assert (conteo.procesados, conteo.modificados, conteo.errores) == (2, 1, 1)
    assert segunda != primera


def test_la_tarea_corre_despues_del_debito_de_la_cuota():
    assert aportes_debito.CODIGO in registro.TAREAS
    cuota = registro.CADENCIAS["CRE_DEBITO_AUTOMATICO"]
    assert str(registro.CADENCIAS[aportes_debito.CODIGO]) != str(cuota)


# --- Reverso ------------------------------------------------------------------------


@pytest.fixture
def original(monkeypatch):
    fila = {
        "IdTransaccion": 9001,
        "TipoTransaccion": aportes_debito.TIPO,
        "TipoOperacion": "Normal",
        "Estado": "Completada",
        "AgenciaOperacion": "001",
        "IdCuenta": AHORRO,
        "IdCuentaDestino": CUENTA,
        "Monto": Decimal("5.00"),
    }
    monkeypatch.setattr(
        aportes_debito.repository, "obtener_transaccion", lambda *_a, **_k: fila
    )
    monkeypatch.setattr(aportes_debito.repository, "existe_reverso", lambda *_: False)
    monkeypatch.setattr(
        aportes_debito.repository, "movimientos_de_transaccion", lambda *_: []
    )
    monkeypatch.setattr(aportes_debito.service, "verificar_cuentas_del_reverso", Mock())
    return fila


OBJETIVO = Objetivo("Transaccion", "9001", "001")
CONTENIDO = {"motivo": "Cobro indebido", "organizacion": "org", "ip": ""}


def test_el_reverso_anula_el_certificado_y_no_se_vuelve_a_cobrar(
    motor, banco, original, monkeypatch
):
    id_ = _activa(motor)
    _cobrar(motor, id_)
    d = aportes_debito
    actor = SimpleNamespace(id_interno=8, alcance=Mock())
    monkeypatch.setattr(d.identidad, "vigente", Mock(return_value=actor))
    monkeypatch.setattr(d.nucleo, "reloj", Mock())
    monkeypatch.setattr(d.nucleo, "fijar_fecha_contable", Mock())
    monkeypatch.setattr(d, "bloquear_numeracion", lambda _: True)
    monkeypatch.setattr(d.reversos, "_insertar_espejo", Mock(return_value=9002))
    monkeypatch.setattr(d.repository, "vincular_solicitud", Mock())
    monkeypatch.setattr(d.repository, "registrar_motivo_reverso", Mock())
    invertir, anular = Mock(), Mock()
    monkeypatch.setattr(d.reversos, "_invertir_partidas", invertir)
    monkeypatch.setattr(d.reversos, "_confirmar_estado_original", Mock())
    monkeypatch.setattr(d.libro, "anular", anular)
    with motor.begin() as conn:
        assert d.transaccion_de_cobro(conn, CUENTA, 1, "001") == 9001
        d.ReversarAporte().aplicar(conn, OBJETIVO, CONTENIDO, "user_1", 33)
        anular.assert_called_once_with(conn, 9001, 9002)
    invertir.assert_called_once()
    assert _cobros(motor) == [(202701, "REVERSADO", None, 1)]
    assert _cobrar(motor, id_, date(2027, 1, 16)) is False
    with motor.connect() as conn, pytest.raises(HTTPException) as error:
        d.transaccion_de_cobro(conn, CUENTA, 1, "001")
    assert _codigo(error.value) == "COBRO_NO_ENCONTRADO"


@pytest.mark.parametrize(
    ("cambios", "codigo"),
    [
        ({"TipoTransaccion": "Deposito"}, "TRANSACCION_NO_ENCONTRADA"),
        ({"AgenciaOperacion": "002"}, "TRANSACCION_NO_ENCONTRADA"),
        ({"Estado": "Reversada"}, "YA_REVERSADA"),
    ],
)
def test_solo_se_reversa_un_cobro_vigente(motor, original, cambios, codigo):
    original.update(cambios)
    with motor.connect() as conn, pytest.raises(HTTPException) as error:
        aportes_debito.ReversarAporte().preparar(conn, OBJETIVO, CONTENIDO, HOY)
    assert _codigo(error.value) == codigo


def test_con_liquidacion_aprobada_no_se_reversa(motor, original, monkeypatch):
    monkeypatch.setattr(repo, "redencion", Mock(return_value={"IdRedencion": 1}))
    with motor.connect() as conn, pytest.raises(HTTPException) as error:
        aportes_debito.ReversarAporte().preparar(conn, OBJETIVO, CONTENIDO, HOY)
    assert _codigo(error.value) == "REVERSO_NO_SOPORTADO"


# --- Requisitos por producto --------------------------------------------------------


@pytest.mark.parametrize(
    ("total", "desde", "codigos"),
    [
        ("50.00", date(2026, 7, 19), []),
        ("49.99", date(2026, 7, 19), ["APORTE_MINIMO_NO_CUMPLIDO"]),
        ("50.00", date(2026, 7, 20), ["ANTIGUEDAD_NO_CUMPLIDA"]),
        ("0.00", None, ["APORTE_MINIMO_NO_CUMPLIDO", "ANTIGUEDAD_NO_CUMPLIDA"]),
    ],
)
def test_minimo_y_antiguedad(total, desde, codigos):
    motivos = requisitos.evaluar(
        Decimal(total), desde, HOY, minimo=Decimal(50), dias=180
    )
    assert [m.codigo for m in motivos] == codigos


def test_sin_requisitos_no_se_consulta_al_cliente():
    conn = MagicMock()
    assert requisitos.faltantes(conn, CLIENTE, HOY, minimo=None, dias=None) == []
    conn.execute.assert_not_called()


def test_productos_que_el_cliente_no_puede_pedir(motor, monkeypatch):
    total = Mock(return_value=Decimal("20.00"))
    monkeypatch.setattr(repo, "total_aportes_cliente", total)
    with motor.begin() as conn:
        for fila in (
            (1, 13, "APORTE_MINIMO", None, 50, "2027-01-01", None, "A"),
            (1, 13, "ANTIGUEDAD_APORTES_DIAS", 180, None, "2027-01-01", None, "A"),
            (1, 11, "APORTE_MINIMO", None, 10, "2027-01-01", None, "A"),  # Cumple
            (1, 11, "APORTE_MINIMO", None, 90, "2027-02-01", None, "A"),  # Futura
            (1, 12, "APORTE_MINIMO", None, 90, "2027-01-01", None, "A"),
            (2, 11, "APORTE_MINIMO", None, 90, "2027-01-01", None, "A"),
        ):
            conn.exec_driver_sql(
                "INSERT INTO ProductosFinancieros.ProductoRestriccion"
                " VALUES (?,?,?,?,?,?,?,?)",
                fila,
            )
        resultado = requisitos.productos_restringidos(conn, CLIENTE, HOY)
    assert [(p.id_sub_producto, [m.detalle for m in p.motivos]) for p in resultado] == [
        (
            13,
            [
                "Requiere USD 50.00 en aportes y tiene USD 20.00.",
                "Requiere 180 días con aportes y tiene 45.",
            ],
        )
    ]


def test_la_solicitud_de_credito_se_rechaza_con_el_motivo(monkeypatch):
    r = registro_solicitud
    falta = requisitos.RequisitoFaltante(codigo="X", detalle="Requiere USD 50.00")
    de_producto = Mock(return_value=[falta])
    monkeypatch.setattr(r.requisitos_aportes, "de_producto", de_producto)
    monkeypatch.setattr(
        r,
        "cliente_habilitado",
        Mock(return_value=SimpleNamespace(habilitado=True, motivos=[])),
    )
    operador = {"Cedula": "0000000001", "AgenciaID": "001"}
    seguridad = MagicMock()
    seguridad.connect.return_value.__enter__.return_value.execute.return_value.mappings.return_value.one_or_none.return_value = operador
    monkeypatch.setattr(r, "get_engine", lambda _: seguridad)
    monkeypatch.setattr(r.socios, "exigir", Mock())
    monkeypatch.setattr(r.situacion, "_situacion", Mock())
    monkeypatch.setattr(r.buro, "exigir_reporte_vigente", Mock())
    datos = r.NuevaSolicitud.model_validate(
        {
            "idCliente": CLIENTE,
            "idSubProducto": 13,
            "idCuentaDestino": AHORRO,
            "monto": "100.00",
            "plazoMeses": 12,
            "sistemaAmortizacion": "FRANCES",
            "proposito": "Prueba",
            "consienteConsultaBuro": True,
            "declaraLicitudFondos": True,
        }
    )
    with pytest.raises(HTTPException) as error:
        r.registrar(MagicMock(), datos, None, 7)
    assert _codigo(error.value) == "REQUISITO_APORTES_NO_CUMPLIDO"
    assert de_producto.call_args.args[1:3] == (CLIENTE, 13)


@pytest.mark.parametrize("cargo", ["Vocal", "Representante"])
def test_un_cargo_exige_el_aporte_minimo_y_dice_cuanto_falta(monkeypatch, cargo):
    monkeypatch.setattr(requisitos.general, "valor", lambda *_: Decimal(100))
    total = Mock(return_value=(Decimal("99.99"), HOY))
    monkeypatch.setattr(requisitos, "_aportes", total)
    with pytest.raises(HTTPException) as error:
        requisitos.exigir_para_cargo(MagicMock(), CLIENTE, cargo, HOY)
    assert error.value.status_code == 422
    assert _codigo(error.value) == "REQUISITO_APORTES_NO_CUMPLIDO"
    assert cast(Any, error.value.detail)["bloqueos"] == [
        "Requiere USD 100.00 en aportes y tiene USD 99.99."
    ]
    total.return_value = (Decimal(100), HOY)
    requisitos.exigir_para_cargo(MagicMock(), CLIENTE, cargo, HOY)


@pytest.mark.parametrize("cargo", ["Gerente", "GerenteSubrogante", "Secretario"])
def test_los_cargos_que_no_son_de_socios_no_exigen_aportes(monkeypatch, cargo):
    valor = Mock()
    monkeypatch.setattr(requisitos.general, "valor", valor)
    requisitos.exigir_para_cargo(MagicMock(), CLIENTE, cargo, HOY)
    valor.assert_not_called()


def test_sin_minimo_vigente_no_se_exige_pero_un_valor_danado_si_detiene(monkeypatch):
    valor = Mock(side_effect=HTTPException(404))
    monkeypatch.setattr(requisitos.general, "valor", valor)
    requisitos.exigir_para_cargo(MagicMock(), CLIENTE, "Vocal", HOY)
    valor.side_effect = HTTPException(422)
    with pytest.raises(HTTPException):
        requisitos.exigir_para_cargo(MagicMock(), CLIENTE, "Vocal", HOY)


def test_sqlite_acepta_las_fechas_de_los_modelos(motor):
    """Evita un falso verde: las fechas se comparan como fechas y no como texto suelto."""
    id_ = _activa(motor)
    with motor.begin() as conn:
        conn.execute(update(AUTORIZACION).values(VigenciaDesde=date(2027, 1, 16)))
        assert aportes_debito._autorizacion(conn, id_, HOY) is None
        assert conn.execute(
            text("SELECT COUNT(*) FROM Cuentas.AporteAutomatico")
        ).scalar()


# --- Programación de los requisitos ---------------------------------------------------


@pytest.mark.parametrize(
    ("tipo_producto", "subproducto", "restriccion", "codigo"),
    [
        ("Credito", "CRE001", "SALDO_MINIMO", "TIPO_PRODUCTO_INVALIDO"),
        ("Cuenta", "APO001-STD", "APORTE_MINIMO", "RESTRICCION_INVALIDA"),
        ("Credito", "CRE001", "APORTE_MINIMO", None),
        ("Cuenta", "AHO001-STD", "ANTIGUEDAD_APORTES_DIAS", None),
    ],
)
def test_donde_se_puede_exigir_aportes(
    monkeypatch, tipo_producto, subproducto, restriccion, codigo
):
    fila = {
        "TipoProducto": tipo_producto,
        "CodigoSubProducto": subproducto,
        "NombreSubProducto": "S",
        "NombreProducto": "P",
    }
    monkeypatch.setattr(programacion, "subproducto", lambda *_a, **_k: fila)
    monkeypatch.setattr(programacion, "filas", lambda *_: [])
    programador = programacion.Programador()
    programar = Mock(return_value={})
    monkeypatch.setattr(programador, "_programar", programar)
    monkeypatch.setattr(programador, "version", lambda *_: "v")
    cambio = {
        "clase": "restricciones",
        "accion": "programar",
        "datos": {"tipoRestriccion": restriccion},
    }
    objetivo = Objetivo("SubProducto", "13", None)
    if codigo is None:
        programador.preparar(MagicMock(), objetivo, cambio, HOY)
        programar.assert_called_once()
        return
    with pytest.raises(HTTPException) as error:
        programador.preparar(MagicMock(), objetivo, cambio, HOY)
    assert _codigo(error.value) == codigo
