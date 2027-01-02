"""#845 · Transferencias inusuales retenidas hasta que el cliente responda, en SQL Server real.

Base desechable con el núcleo, el autorizador, la numeración, las retenciones y los avisos
reales, y las migraciones 202612291600 a 202612291602, 202612311200 y 202612311201 con su
aislamiento por entidad. Se reemplazan el motor contable, el calendario y las reglas de otros
módulos (socios, matriz).
Corre igual que test_notificaciones_sql.py: workflow "SQL aislado E6" o NOT_SQL_LOCAL=1.
"""

import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from itertools import count
from threading import Barrier
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.database import entidad
from app.core.security import operador
from app.modules.caja import aprobacion_monetaria, transferencias
from app.modules.caja import repository as caja_repo
from app.modules.caja.schemas import Comprobante, TransferenciaVentanilla
from app.modules.cuentas import retenciones
from app.modules.cuentas import service as cuentas_service
from app.modules.notificaciones import service as avisos_service
from app.modules.organizacion import repository as org_repo
from app.modules.parametros.schemas import CobroComision
from app.modules.transacciones import confirmacion_cliente as cliente
from app.modules.transacciones import inusuales, nucleo
from app.modules.transacciones.contabilidad_ventanilla import dependencias_retiro
from app.modules.transacciones.dependencias import DependenciasNoConfiguradas
from scripts import generar_aislamiento as rls
from tests.integration.test_eventos_avisos_sql import _BACKEND, _bloque, _tabla
from tests.integration.test_notificaciones_sql import (
    _AJENAS,
    _ANTERIOR,
    _EN_CI,
    _ENVIOS,
    _PLANTILLAS,
    _admin,
    _migrar,
    _motor,
    pytestmark,
)
from tests.sesion import usuario_con_roles

__all__ = ["_EN_CI", "pytestmark"]

_TABLA_MIGRACION = "cooperativa/202612291600_trx_operacion_inusual"
_VALORES = "cooperativa/202612291601_trx_operacion_inusual_valores"
_CATALOGOS = "seguridad/202612291602_trx_operacion_inusual"
_FRECUENCIA = "cooperativa/202612311200_trx_operacion_inusual_frecuencia"
_FRECUENCIA_VALORES = (
    "cooperativa/202612311201_trx_operacion_inusual_frecuencia_valores"
)
_ID = "IdEntidad smallint NOT NULL DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad')))"
_CAJERO, _JORNADA, _CANAL = 1, 55, 4
_TERCERO, _DESTINO, _NUMERO_DESTINO = 12, 3, "4010000000003333"

_ESQUEMAS = [
    "Clientes",
    "Parametros",
    "Contabilidad",
    "Auditoria",
    "Sistema",
    "Cuentas",
    "Transacciones",
    "Caja",
    "Canal",
    "ProductosFinancieros",
    "Catalogo",
    "Organizacion",
    "Seguridad",
]

_TABLAS = f"""
    ALTER TABLE Clientes.Cliente ADD
        TipoDocumento varchar(10) NOT NULL DEFAULT 'C',
        Identificacion varchar(13) NOT NULL DEFAULT '0102030405';
    ALTER TABLE Cuentas.Cuenta ADD {_ID}, MontoAperturaAplicado decimal(18,2),
        FechaActivacion datetime2;
    ALTER TABLE Cuentas.Cuenta ALTER COLUMN Estado varchar(20) NOT NULL;
    ALTER TABLE Cuentas.Cuenta ADD PRIMARY KEY (IdCuenta, IdEntidad);
    ALTER TABLE Cuentas.MovimientoTransaccion ADD {_ID};
    ALTER TABLE Transacciones.Transaccion ADD {_ID}, ClaveIdempotencia varchar(64),
        IdSolicitud bigint;
    ALTER TABLE Transacciones.Transaccion ADD PRIMARY KEY (IdTransaccion, IdEntidad);
    CREATE UNIQUE INDEX UX_Clave ON Transacciones.Transaccion(IdEntidad, IdCanal, ClaveIdempotencia)
        WHERE ClaveIdempotencia IS NOT NULL;
    CREATE UNIQUE INDEX UX_Solicitud ON Transacciones.Transaccion(IdEntidad, IdSolicitud)
        WHERE IdSolicitud IS NOT NULL;
    CREATE INDEX IX_Transaccion_Cuenta_Fecha
        ON Transacciones.Transaccion(IdCuenta, FechaHoraSistema);
    CREATE TABLE Transacciones.TransaccionTipoEntidad({_ID}, IdTransaccion bigint NOT NULL,
        Codigo varchar(30) NOT NULL, Nombre nvarchar(80) NOT NULL,
        PRIMARY KEY (IdEntidad, IdTransaccion));
    ALTER TABLE Canal.Canal ADD PRIMARY KEY (IdCanal);
    CREATE TABLE Canal.HorarioAtencion(IdEntidad smallint, IdCanal int, DiaISO int,
        AbreMinuto int, CierraMinuto int);
    CREATE TABLE Clientes.ClienteDocumento(IdCliente int, TipoDocumento varchar(10),
        Numero varchar(20), FechaVencimiento date, CodigoPaisEmision char(3),
        Estado varchar(12), Principal bit, {_ID});
    CREATE TABLE Catalogo.TipoDocumentoIdentidad(Codigo varchar(10) PRIMARY KEY, Activo bit,
        RequiereVencimiento bit, RequierePais bit);
    CREATE TABLE Catalogo.TipoRetencion(Codigo varchar(20) PRIMARY KEY, Estado char(1));
    CREATE TABLE Catalogo.Paises(CodigoPais char(3) PRIMARY KEY, Estado char(1));
    CREATE TABLE Catalogo.Ciudad(IdCiudad int PRIMARY KEY, CodigoPais char(3));
    CREATE TABLE Organizacion.Agencia(IdAgencia char(3) NOT NULL, IdCiudad int, Estado char(1),
        {_ID}, PRIMARY KEY (IdAgencia, IdEntidad));
    CREATE TABLE Cuentas.CuentaEvento(IdCuentaEvento bigint IDENTITY PRIMARY KEY, IdCuenta int,
        TipoEvento varchar(20), EstadoAnterior varchar(20), EstadoActual varchar(20),
        Detalle nvarchar(100), RealizadoPor int, IdAgencia char(3), FechaEvento datetime2, {_ID});
    CREATE TABLE Cuentas.Retencion(IdRetencion bigint IDENTITY NOT NULL, {_ID},
        IdCuenta int NOT NULL, IdSubProductoOrigen int, TipoRetencion varchar(20) NOT NULL,
        Monto decimal(18,2) NOT NULL, MontoSolicitado decimal(18,2) NOT NULL,
        MontoPagado decimal(18,2) NOT NULL DEFAULT 0, ClaveEvento varchar(100) NOT NULL UNIQUE,
        ClaveLiberacion varchar(100), Motivo nvarchar(250) NOT NULL,
        DocumentoReferencia nvarchar(60) NOT NULL, Origen varchar(10) NOT NULL,
        ModuloOrigen varchar(30), FechaInicio date NOT NULL, FechaFin date,
        Estado varchar(12) NOT NULL, IdSolicitud bigint, IdSolicitudLiberacion bigint,
        IdAsiento int, IdAsientoLiberacion int, MotivoLiberacion nvarchar(250),
        CreadoPor int NOT NULL, IdEventoBloqueo bigint,
        PRIMARY KEY (IdRetencion, IdEntidad));
    CREATE UNIQUE INDEX UX_Liberacion ON Cuentas.Retencion(ClaveLiberacion)
        WHERE ClaveLiberacion IS NOT NULL;
    CREATE TABLE Caja.JornadasCaja(IdJornadaCaja int NOT NULL, IdUsuario int, IdCajaFisica int,
        IdAgencia char(3), FechaHoraApertura datetime2 DEFAULT SYSDATETIME(),
        FechaHoraCierre datetime2, DineroInicial decimal(18,2) DEFAULT 0,
        Estado varchar(12) DEFAULT 'ABIERTA', Observacion varchar(200), {_ID},
        PRIMARY KEY (IdJornadaCaja, IdEntidad));
    CREATE TABLE Caja.DotacionesCaja(IdJornadaCaja int, TipoDotacion varchar(12), {_ID});
    CREATE TABLE Caja.DevolucionesCaja(IdJornadaCaja int);
    CREATE TABLE Caja.MovimientosCaja(IdJornadaCaja int, {_ID});
    CREATE TABLE Caja.CuadreCaja(IdCuadreCaja int, IdJornadaCaja int, IdUsuario int,
        FechaHoraCuadre datetime2, SaldoInicial decimal(18,2), TotalDotaciones decimal(18,2),
        TotalDepositos decimal(18,2), TotalRetiros decimal(18,2), TotalPagos decimal(18,2),
        TotalDevolucionesBoveda decimal(18,2), SaldoFinalFisico decimal(18,2),
        DiferenciaDinero decimal(18,2), EstadoCuadre varchar(12), IdAutorizadoPor int,
        IdFechaContable int, Observaciones varchar(200), BorradorConteo nvarchar(max), {_ID});
    CREATE TABLE Transacciones.TipoTransaccion(CodigoTipo varchar(30) PRIMARY KEY,
        Nombre nvarchar(80), Naturaleza char(1), AfectaSaldo bit, Estado char(1));
    CREATE TABLE Transacciones.TipoTransaccionCanal(CodigoTipo varchar(30), IdCanal int,
        Permitido bit, CodigoProcesamiento varchar(6), CodigoTipoAsiento varchar(30),
        CodigoMovimientoCaja varchar(20), PrefijoComprobante varchar(3),
        PRIMARY KEY (IdCanal, CodigoTipo));
    CREATE TABLE Transacciones.TransaccionComision(IdTransaccion bigint, IdComision int,
        MontoAplicado decimal(18,2), IdTransaccionCobro bigint, {_ID});
    CREATE TABLE Transacciones.TransaccionPersona(IdTransaccion bigint, Rol varchar(12),
        IdCliente int, CodigoTipoDocumento varchar(10), NumeroDocumento varchar(20),
        Nombre nvarchar(150), DocumentoVerificado bit, DeclaraOrigenFondos nvarchar(250), {_ID});
    CREATE TABLE Transacciones.ReintentoVentanilla(IdTransaccion bigint PRIMARY KEY,
        Huella binary(32), Comprobante nvarchar(max), {_ID});
    CREATE TABLE Transacciones.RechazoVentanillaSinCuenta(ClaveIdempotencia char(12),
        Huella binary(32), IdAgencia char(3), IdJornada int, IdCajero int,
        TipoTransaccion varchar(30), Resultado nvarchar(max), {_ID});
    CREATE TABLE Transacciones.SecuenciaDiaria(IdEntidad smallint, FechaSistema date,
        UltimoNumero int, PRIMARY KEY (IdEntidad, FechaSistema));
    CREATE TABLE Transacciones.SecuenciaComprobante(IdEntidad smallint, IdAgencia varchar(3),
        IdCanal int, UltimoNumero bigint, PRIMARY KEY (IdEntidad, IdAgencia, IdCanal));
    CREATE TABLE Auditoria.EventoPendiente(IdEvento uniqueidentifier PRIMARY KEY,
        CodigoEvento varchar(40), Contenido nvarchar(max), {_ID});
    CREATE TABLE ProductosFinancieros.TipoProducto(IdTipoProducto int PRIMARY KEY,
        Codigo varchar(25), Nombre varchar(60));
    ALTER TABLE Parametros.ParametroValor ADD {_ID}, CreadoPor varchar(64), IdSolicitud bigint;
    ALTER TABLE Parametros.Parametro ADD Unidad varchar(15);
    ALTER TABLE Contabilidad.FechaContable ADD IdFechaContable int;
"""

_DATOS = """
    SET IDENTITY_INSERT Canal.Canal ON;
    INSERT Canal.Canal(IdCanal, CodigoCanal, NombreCanal, Descripcion, RequiereJornadaCaja)
        VALUES (4, 'VENT', 'Ventanilla', '', 1);
    SET IDENTITY_INSERT Canal.Canal OFF;
    INSERT Catalogo.TipoDocumentoIdentidad VALUES ('CED', 1, 0, 0);
    INSERT Catalogo.TipoRetencion VALUES ('Administrativa', 'A');
    INSERT Catalogo.Paises VALUES ('ECU', 'A');
    INSERT Catalogo.Ciudad VALUES (1, 'ECU');
    INSERT Contabilidad.FechaContable(IdFechaContable, Fecha) VALUES (1, CONVERT(date,
        SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time'));
    INSERT Transacciones.TipoTransaccion VALUES
        ('Transferencia_Enviada', N'Transferencia enviada', 'D', 1, 'A'),
        ('Transferencia_Recibida', N'Transferencia recibida', 'C', 1, 'A');
    INSERT Transacciones.TipoTransaccionCanal VALUES
        ('Transferencia_Enviada', 4, 1, '400000', 'CUENTAS_TRANSFERENCIA_INTERNA', NULL, 'VEN'),
        ('Transferencia_Recibida', 4, 1, '410000', 'CUENTAS_TRANSFERENCIA_INTERNA', NULL, 'VEN');
    INSERT ProductosFinancieros.TipoProducto VALUES (1, 'AHORRO', 'Cuenta de ahorros');
    INSERT ProductosFinancieros.Producto(CodigoProducto, NombreProducto, TipoProducto, IdTipoProducto)
        VALUES ('AH', 'Ahorro a la vista', 'Cuenta', 1);
    INSERT ProductosFinancieros.ProductoCanalCupo
        VALUES (1, 1, 4, 'A', 1000000, 1000000, 1000000, 500, '20260101', NULL);
    INSERT Clientes.Cliente(IdCliente, IdEntidad, Nombres, Apellidos, Estado, TelefonoCelular, Email)
        VALUES (12, 1, 'Doce', 'Prueba', 'Activo', '0990000012', 'doce@example.com');
    INSERT Organizacion.Agencia(IdAgencia, IdCiudad, Estado, IdEntidad)
        VALUES ('001', 1, 'A', 1), ('001', 1, 'A', 2);
    INSERT Caja.JornadasCaja(IdJornadaCaja, IdUsuario, IdAgencia, IdEntidad)
        VALUES (55, 1, '001', 1), (55, 1, '001', 2), (56, 1, '001', 1);
    INSERT Caja.DotacionesCaja VALUES (55, 'INICIAL', 1), (55, 'INICIAL', 2), (56, 'INICIAL', 1);
    SET IDENTITY_INSERT Cuentas.Cuenta ON;
    INSERT Cuentas.Cuenta(IdCuenta, NumeroCuenta, IdCliente, IdAgencia, IdProducto, Saldo,
                          CreadoPor, IdSubProducto, IdEntidad)
    VALUES (3, '4010000000003333', 12, '001', 1, 0, 1, 1, 1),
           (5, '4010000000005555', 22, '001', 1, 9000, 1, 1, 2);
    SET IDENTITY_INSERT Cuentas.Cuenta OFF;
    INSERT Parametros.Parametro(Clave, Modulo, Descripcion, TipoDato, EsSensible, AdmiteAgencia)
        VALUES ('FUNCION_CAJA_TRANSFERENCIA', 'Caja', '', 'Booleano', 1, 1);
    INSERT Parametros.ParametroValor(IdParametro, Valor, VigenciaDesde, IdEntidad)
        SELECT IdParametro, 'true', '20260101', e.n
        FROM Parametros.Parametro CROSS JOIN (VALUES (1), (2)) e(n);
"""

_AUTORIZADOR = (
    "CREATE TABLE Canal.CanalCupoClienteCustom (",
    "CREATE TABLE ProductosFinancieros.ProductoCanalCupo (",
    "CREATE TABLE ProductosFinancieros.ProductoRestriccion (",
    "CREATE TABLE Transacciones.ComisionTipoTransaccion (",
    "CREATE TABLE Transacciones.Comisiones (",
    "CREATE TABLE Transacciones.ComisionValor (",
    "CREATE TABLE Parametros.LimiteOperacion (",
)
_POLITICAS = {
    "Caja": ("DotacionesCaja", "JornadasCaja"),
    "Clientes": ("Cliente",),
    "Cuentas": ("Cuenta", "MovimientoTransaccion", "Retencion"),
    "Organizacion": ("Agencia",),
    "Parametros": ("ParametroValor",),
    "Transacciones": ("Transaccion",),
}


def _crear(conn) -> None:
    for esquema in _ESQUEMAS:
        conn.exec_driver_sql(f"CREATE SCHEMA {esquema}")
    conn.exec_driver_sql(_AJENAS)
    for tabla in (
        "Canal.Canal",
        "Cuentas.Cuenta",
        "Cuentas.MovimientoTransaccion",
        "Transacciones.Transaccion",
        "ProductosFinancieros.Producto",
    ):
        conn.exec_driver_sql(_tabla(tabla))
    for inicio in _AUTORIZADOR:
        conn.exec_driver_sql(
            _bloque("tests/sql/e6_qa_autorizador_semilla.sql", inicio, "\n);") + ")"
        )
    # Una por una: un índice no ve en su mismo lote la columna recién agregada
    for sentencia in _TABLAS.strip().split(";\n"):
        conn.exec_driver_sql(sentencia)
    conn.exec_driver_sql(_DATOS)
    columnas = ", ".join(
        f"[{c}] nvarchar(200)"
        for c in org_repo._COLUMNAS_ENTIDAD.values()
        if c != "IdEntidad"
    )
    conn.exec_driver_sql(
        f"CREATE TABLE Organizacion.Entidad(IdEntidad smallint PRIMARY KEY, {columnas});"
        "INSERT Organizacion.Entidad(IdEntidad, RazonSocial, Telefono) VALUES "
        "(1, N'Cooperativa de prueba', '02 123 4567'), (2, N'Otra cooperativa', '022345678');"
    )
    conn.exec_driver_sql(
        "CREATE VIEW Auditoria.vw_Bitacora AS "
        "SELECT CodigoEvento, NombreAccion FROM Auditoria.Bitacora"
    )
    conn.exec_driver_sql(
        _bloque(
            "scripts/sql/restaurar_objetos_e7_laboratorio.sql",
            "CREATE OR ALTER PROCEDURE Cuentas.usp_AplicarMovimientoCuenta",
            "\nGO",
        )
    )
    for archivo in (
        "fn_CalcularComision",
        "fn_CupoVigenteFecha",
        "usp_AutorizarOperacion",
    ):
        conn.exec_driver_sql(
            (_BACKEND / f"tests/sql/e6_qa_{archivo}.sql").read_text(encoding="utf-8")
        )
    conn.exec_driver_sql(
        "DECLARE @db sysname = DB_NAME(); "
        "EXEC sys.sp_set_session_context N'migration_database', @db;"
    )
    conn.exec_driver_sql(rls._base()["00_base.up.sql"])
    for esquema, tablas in _POLITICAS.items():
        predicados = ", ".join(
            f"ADD {tipo} PREDICATE Aislamiento.fn_{fn}(IdEntidad) ON {esquema}.{t}"
            for t in tablas
            for tipo, fn in (("FILTER", "Filtro"), ("BLOCK", "Bloqueo"))
        )
        conn.exec_driver_sql(
            f"CREATE SECURITY POLICY Aislamiento.Entidad_{esquema} {predicados} "
            "WITH (STATE = ON, SCHEMABINDING = ON)"
        )


@pytest.fixture(scope="module")
def motor():
    base = "LabINU_" + uuid4().hex
    with entidad.en_entidad(entidad.Entidad(1)), _admin() as admin:
        admin.exec_driver_sql(f"CREATE DATABASE [{base}]")
        try:
            motor = _motor(base)
            entidad.instalar_contexto(motor)
            with motor.begin() as conn:
                _crear(conn)
            for ruta in (_ENVIOS, _ANTERIOR, _PLANTILLAS):
                _migrar(motor, ruta, "up")
            orden = (
                _TABLA_MIGRACION,
                _VALORES,
                _CATALOGOS,
                _FRECUENCIA,
                _FRECUENCIA_VALORES,
            )
            # Repetibles, y la reversa deja la base como estaba
            for paso in ("up", "up", "down", "down", "up"):
                for ruta in reversed(orden) if paso == "down" else orden:
                    _migrar(motor, ruta, paso)
            with entidad.en_entidad(entidad.Entidad(2)):
                _migrar(motor, _VALORES, "up")
                _migrar(motor, _FRECUENCIA_VALORES, "up")
            yield motor
            motor.dispose()
        finally:
            admin.exec_driver_sql(
                f"ALTER DATABASE [{base}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; "
                f"DROP DATABASE [{base}]"
            )


@pytest.fixture(autouse=True)
def _contexto(motor, monkeypatch):
    """Lo que no es de esta historia: contabilidad, calendario, socios y matriz."""
    asientos = count(1)
    hoy = date.today()
    monkeypatch.setattr(nucleo, "fecha_contable", lambda *_: 1)
    monkeypatch.setattr(nucleo, "fijar_fecha_contable", lambda *_: 1)
    monkeypatch.setattr(caja_repo, "id_fecha_contable", lambda *_: 1)
    monkeypatch.setattr(retenciones, "fecha_contable", lambda *_: (1, hoy))
    monkeypatch.setattr(retenciones, "fijar_fecha", lambda *_: (1, hoy))
    monkeypatch.setattr(retenciones, "_contabilizar", lambda *_, **__: next(asientos))
    monkeypatch.setattr(transferencias, "obtener_por_id", lambda *_: {"fecha": hoy})
    monkeypatch.setattr(transferencias, "cuenta_contable", lambda *_: 1)
    monkeypatch.setattr(transferencias, "generar_asiento", lambda *_: next(asientos))
    monkeypatch.setattr(nucleo, "calcular_comisiones", lambda *_, **__: [])
    monkeypatch.setattr(nucleo.actividades, "verificar", lambda *_: None)
    monkeypatch.setattr(nucleo.socios, "exigir_por_cuenta", lambda *_: None)
    monkeypatch.setattr(cuentas_service, "edad_mayoria", lambda *_: 18)
    monkeypatch.setattr(avisos_service, "programar_despacho", lambda *_: None)
    monkeypatch.setattr(operador.audit, "registrar", lambda *_: None)
    monkeypatch.setattr(cliente, "get_engine", lambda _db: motor)
    with entidad.en_entidad(entidad.Entidad(1)):
        _funcion(motor, True)
        yield


# --- Ayudas ------------------------------------------------------------------------


@dataclass
class Socio:
    id_cliente: int
    id_cuenta: int
    cedula: str


_numeros = count(100)


def _ejecutar(motor, sql: str, **params) -> None:
    with motor.begin() as conn:
        conn.execute(text(sql), params)


def _uno(motor, sql: str, **params) -> Any:
    with motor.connect() as conn:
        return conn.execute(text(sql), params).scalar_one()


def _parametro(motor, clave: str, valor: str) -> None:
    _ejecutar(
        motor,
        "UPDATE v SET Valor = :valor FROM Parametros.ParametroValor v "
        "JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro WHERE p.Clave = :clave",
        clave=clave,
        valor=valor,
    )


def _funcion(motor, encendida: bool) -> None:
    _parametro(motor, inusuales.FUNCION, "true" if encendida else "false")


def _cuenta(motor, id_cliente: int, saldo: int, estado: str = "Activa") -> int:
    numero = f"40200000{next(_numeros):08d}"
    return _uno_escrito(
        motor,
        "INSERT Cuentas.Cuenta(NumeroCuenta, IdCliente, IdAgencia, IdProducto, Saldo, "
        "CreadoPor, IdSubProducto, Estado, MontoAperturaAplicado) OUTPUT inserted.IdCuenta "
        "VALUES (:numero, :cliente, '001', 1, :saldo, 1, 1, :estado, 10)",
        numero=numero,
        cliente=id_cliente,
        saldo=saldo,
        estado=estado,
    )


def _uno_escrito(motor, sql: str, **params) -> Any:
    with motor.begin() as conn:
        return conn.execute(text(sql), params).scalar_one()


def _socio(motor, historial: list[int] | None = None, saldo: int = 20000) -> Socio:
    """Cliente nuevo; `historial` son transferencias a terceros de hace diez días."""
    id_cliente = next(_numeros)
    cedula = f"17{id_cliente:08d}"
    _ejecutar(
        motor,
        "INSERT Clientes.Cliente(IdCliente, IdEntidad, Nombres, Apellidos, Estado, "
        "TelefonoCelular, Email) VALUES (:id, 1, 'Ana', 'Prueba', 'Activo', '0990000000', "
        "'ana@example.com'); "
        "INSERT Clientes.ClienteDocumento(IdCliente, TipoDocumento, Numero, Estado, Principal) "
        "VALUES (:id, 'CED', :cedula, 'REGISTRADO', 1)",
        id=id_cliente,
        cedula=cedula,
    )
    socio = Socio(id_cliente, _cuenta(motor, id_cliente, saldo), cedula)
    for monto in historial or []:
        _pasada(motor, socio.id_cuenta, monto, timedelta(days=10))
    return socio


def _pasada(
    motor, id_cuenta: int, monto: int, hace: timedelta, destino: int = _DESTINO
) -> None:
    _ejecutar(
        motor,
        "INSERT Transacciones.Transaccion(NumeroComprobante, Secuencial, RegistroUnico, "
        "CodigoProcesamiento, TipoTransaccion, IdCuenta, IdCuentaDestino, IdCanal, IdAgencia, "
        "Monto, FechaHoraSistema, CreadoPor, IdFechaContable, FechaSistema, FechaDispositivo, "
        "HoraDispositivo) VALUES (:ru, '000000', :ru, '400000', 'Transferencia_Enviada', "
        ":cuenta, :destino, 4, '001', :monto, :fecha, 1, 0, '20000101', '20000101', '00:00')",
        ru=uuid4().hex[:12],
        cuenta=id_cuenta,
        destino=destino,
        monto=monto,
        fecha=_ahora(motor) - hace,
    )


def _ahora(motor) -> datetime:
    with motor.connect() as conn:
        return nucleo.reloj(conn)


def _clave() -> str:
    return uuid4().hex[:12].upper()


def _datos(
    socio: Socio,
    monto: int | str,
    clave: str,
    destino: str = _NUMERO_DESTINO,
    cuenta: int | None = None,
) -> TransferenciaVentanilla:
    return TransferenciaVentanilla.model_validate(
        {
            "idCuenta": cuenta or socio.id_cuenta,
            "monto": str(monto),
            "registroUnico": clave,
            "idClientePresentante": socio.id_cliente,
            "tipoDocumentoVerificado": "CED",
            "numeroDocumentoVerificado": socio.cedula,
            "numeroCuentaDestino": destino,
        }
    )


def _transferir(
    motor,
    socio: Socio,
    monto: int | str,
    *,
    clave: str | None = None,
    destino: str = _NUMERO_DESTINO,
    jornada: int = _JORNADA,
    cuenta: int | None = None,
):
    datos = _datos(socio, monto, clave or _clave(), destino, cuenta)
    with motor.connect() as conn:
        return transferencias.transferir(
            conn,
            usuario_con_roles("CAJERO"),
            _CAJERO,
            jornada,
            datos,
            "192.0.2.10",
            dependencias_retiro(DependenciasNoConfiguradas()),
        )


def _retenida(motor, socio: Socio, monto: int | str = 5000, **extra) -> int:
    resultado, repeticion = _transferir(motor, socio, monto, **extra)
    assert isinstance(resultado, inusuales.OperacionPendiente)
    assert not repeticion
    return resultado.id_operacion


def _confirmar(motor, id_operacion: int, id_cliente: int) -> Comprobante:
    with motor.connect() as conn:
        return cliente.confirmar(conn, id_operacion, id_cliente, ip="192.0.2.20")


def _rechazar(motor, id_operacion: int, id_cliente: int) -> None:
    with motor.connect() as conn:
        cliente.rechazar(conn, id_operacion, id_cliente)


def _codigo(accion: Callable[[], object]) -> str:
    with pytest.raises(HTTPException) as error:
        accion()
    detalle: Any = error.value.detail
    return str(detalle["code"])


def _saldos(motor, id_cuenta: int) -> tuple[Decimal, Decimal]:
    with motor.connect() as conn:
        fila = conn.execute(
            text(
                "SELECT Saldo, SaldoRetenido FROM Cuentas.Cuenta WHERE IdCuenta = :id"
            ),
            {"id": id_cuenta},
        ).one()
    return fila.Saldo, fila.SaldoRetenido


def _operacion(motor, id_operacion: int) -> Any:
    with motor.connect() as conn:
        return conn.execute(
            text("""
            SELECT o.*, r.Estado AS EstadoRetencion, r.Monto AS MontoRetenido,
                   r.ModuloOrigen, r.ClaveEvento
            FROM Transacciones.OperacionInusual o
            JOIN Cuentas.Retencion r ON r.IdRetencion = o.IdRetencion
            WHERE o.IdOperacion = :id
        """),
            {"id": id_operacion},
        ).one()


def _movimientos(motor, id_cuenta: int) -> int:
    return _uno(
        motor,
        "SELECT COUNT(*) FROM Cuentas.MovimientoTransaccion WHERE IdCuenta = :id",
        id=id_cuenta,
    )


def _aviso(motor, clave: str) -> Any:
    with motor.connect() as conn:
        return conn.execute(
            text(
                "SELECT Evento, Categoria, IdCliente, Texto FROM Notificaciones.Envio "
                "WHERE ClaveIdempotencia = :clave"
            ),
            {"clave": clave},
        ).one()


def _eventos(motor, id_operacion: int) -> list[str]:
    with motor.connect() as conn:
        return list(
            conn.scalars(
                text("""
                SELECT CodigoEvento FROM Auditoria.EventoPendiente
                WHERE JSON_VALUE(Contenido, '$.tipoObjetivo') = :tabla
                  AND JSON_VALUE(Contenido, '$.idObjetivo') = :id
            """),
                {"tabla": inusuales.TABLA, "id": str(id_operacion)},
            )
        )


def _vencida(motor, id_operacion: int) -> None:
    _ejecutar(
        motor,
        "UPDATE Transacciones.OperacionInusual SET Creada = DATEADD(day, -3, Creada), "
        "Vence = DATEADD(day, -2, Vence) WHERE IdOperacion = :id",
        id=id_operacion,
    )


def _a_la_vez(*acciones: Callable[[], object]) -> list[object]:
    """Corre las acciones juntas; una excepción cuenta como resultado."""
    salida = Barrier(len(acciones))

    def correr(accion: Callable[[], object]) -> object:
        with entidad.en_entidad(entidad.Entidad(1)):
            salida.wait(20)
            try:
                return accion()
            except (HTTPException, DBAPIError) as error:
                return error

    with ThreadPoolExecutor(len(acciones)) as hilos:
        return [f.result(60) for f in [hilos.submit(correr, a) for a in acciones]]


# --- Perfil y regla ----------------------------------------------------------------


def test_fuera_del_perfil_queda_pendiente_y_lo_habitual_pasa(motor):
    socio = _socio(motor, [200] * 5)
    antes = _saldos(motor, _DESTINO)[0]
    resultado, _ = _transferir(motor, socio, 200)
    assert isinstance(resultado, Comprobante) and resultado.estado == "Completada"
    assert _saldos(motor, socio.id_cuenta) == (19800, 0)

    id_operacion = _retenida(motor, socio, 5000)
    assert _saldos(motor, socio.id_cuenta) == (19800, 5000)
    assert _saldos(motor, _DESTINO)[0] == antes + 200
    fila = _operacion(motor, id_operacion)
    # 5 × 200 = 1.000; cuentan los 5.000 y los 200 de hoy
    assert (fila.PerfilCantidad, fila.PerfilPromedio) == (5, 200)
    assert (fila.Limite, fila.Acumulado) == (1000, 5200)
    assert (fila.Estado, fila.IdTransaccion, fila.EstadoRetencion) == (
        "Pendiente",
        None,
        "Activa",
    )
    assert fila.Vence - fila.Creada == timedelta(hours=24)
    assert (fila.IdCajero, fila.IdJornadaCaja, fila.IdAgencia) == (1, 55, "001")
    assert fila.ClaveEvento.startswith("INUSUAL:1:4:")
    # Ni la cuenta destino ni el documento quedan en claro
    assert _NUMERO_DESTINO not in fila.Contenido
    assert socio.cedula not in fila.Contenido
    assert _eventos(motor, id_operacion) == ["TRX_INUSUAL_RETENIDA"]


def test_fraccionar_en_un_dia_no_evita_la_confirmacion(motor):
    socio = _socio(motor, [200] * 5)
    for _ in range(2):
        assert isinstance(_transferir(motor, socio, 500)[0], Comprobante)
    # 1.000 exactos no superan el límite; un centavo más, sí
    _retenida(motor, socio, "0.01")
    # Lo pendiente cuenta igual que lo enviado
    otro = _socio(motor, [200] * 5)
    _retenida(motor, otro, 1001)
    _retenida(motor, otro, 10)


def test_sin_historial_aplica_su_propio_limite(motor):
    nuevo = _socio(motor, [9000] * 4)
    assert isinstance(_transferir(motor, nuevo, 300)[0], Comprobante)
    otro = _socio(motor)
    fila = _operacion(motor, _retenida(motor, otro, "300.01"))
    assert (fila.PerfilCantidad, fila.Limite) == (0, 300)


def test_el_monto_minimo_protege_a_quien_mueve_poco(motor):
    socio = _socio(motor, [10] * 5)
    assert isinstance(_transferir(motor, socio, 500)[0], Comprobante)


def test_el_perfil_solo_mira_transferencias_a_terceros_de_la_ventana(motor):
    socio = _socio(motor, [200] * 5)
    propia = _cuenta(motor, socio.id_cliente, 0)
    _pasada(motor, socio.id_cuenta, 9000, timedelta(days=5), destino=propia)
    _pasada(motor, socio.id_cuenta, 9000, timedelta(days=91))
    _pasada(motor, propia, 800, timedelta(days=3))  # desde otra cuenta suya, sí
    _pasada(motor, socio.id_cuenta, 7, timedelta(hours=23))  # hoy: no es historial
    with motor.connect() as conn:
        perfil = inusuales.perfil(conn, socio.id_cliente, _ahora(motor), 90)
    assert (perfil.cantidad, perfil.promedio) == (6, 300)


def test_entre_cuentas_propias_nunca_se_retiene(motor):
    socio = _socio(motor)
    propia = _cuenta(motor, socio.id_cliente, 0)
    numero = _uno(
        motor, "SELECT NumeroCuenta FROM Cuentas.Cuenta WHERE IdCuenta = :id", id=propia
    )
    resultado, _ = _transferir(motor, socio, 9000, destino=numero)
    assert isinstance(resultado, Comprobante)
    assert _saldos(motor, propia) == (9000, 0)
    # Tampoco suma al acumulado del día
    assert isinstance(_transferir(motor, socio, 300)[0], Comprobante)


@pytest.mark.parametrize("caso", ["false", "sin_fila"])
def test_con_la_funcion_apagada_todo_sigue_igual(motor, caso):
    socio = _socio(motor)
    if caso == "false":
        _funcion(motor, False)
        resultado, _ = _transferir(motor, socio, 9000)
    else:
        cambio = "UPDATE Parametros.Parametro SET Estado = :e WHERE Clave = :c"
        _ejecutar(motor, cambio, e="I", c=inusuales.FUNCION)
        try:
            resultado, _ = _transferir(motor, socio, 9000)
        finally:
            _ejecutar(motor, cambio, e="A", c=inusuales.FUNCION)
    assert isinstance(resultado, Comprobante) and resultado.monto == 9000
    assert _saldos(motor, socio.id_cuenta) == (11000, 0)
    assert not _uno(
        motor,
        "SELECT COUNT(*) FROM Transacciones.OperacionInusual WHERE IdCliente = :id",
        id=socio.id_cliente,
    )


@pytest.mark.parametrize("valor", ["0", "-5", "texto"])
def test_un_parametro_invalido_detiene_la_operacion(motor, valor):
    socio = _socio(motor)
    _parametro(motor, "TRX_INUSUAL_MULTIPLO", valor)
    try:
        codigo = _codigo(lambda: _transferir(motor, socio, 10))
    finally:
        _parametro(motor, "TRX_INUSUAL_MULTIPLO", "5")
    assert codigo == "CONFIGURACION_INCOMPLETA"
    assert _saldos(motor, socio.id_cuenta) == (20000, 0)


# --- Frecuencia --------------------------------------------------------------------

_POR_CANTIDAD = (
    "SELECT COUNT(*) FROM Transacciones.OperacionInusual WHERE Acumulado <= Limite"
)


@pytest.fixture
def sin_rastro(motor):
    """Las retenidas solo por cantidad impiden la reversa: no quedan para otras pruebas."""
    yield
    _ejecutar(
        motor, "DELETE FROM Transacciones.OperacionInusual WHERE Acumulado <= Limite"
    )


def _envios_de_hoy(motor, socio: Socio, cantidad: int, **extra) -> None:
    for _ in range(cantidad):
        _pasada(motor, socio.id_cuenta, 1, timedelta(hours=1), **extra)


def test_la_undecima_del_dia_espera_al_cliente(motor, sin_rastro):
    socio = _socio(motor)
    for _ in range(10):
        assert isinstance(_transferir(motor, socio, 1)[0], Comprobante)
    id_operacion = _retenida(motor, socio, 1)
    fila = _operacion(motor, id_operacion)
    assert (fila.CantidadDia, fila.LimiteCantidad) == (11, 10)
    assert (fila.Acumulado, fila.Limite) == (11, 300)
    assert _saldos(motor, socio.id_cuenta) == (19990, 1)
    cambios = _evento_de(motor, id_operacion, "TRX_INUSUAL_RETENIDA")["cambios"]
    assert (cambios["cantidadDia"], cambios["limiteCantidad"]) == (11, 10)


def test_los_dias_con_actividad_son_tramos_de_24_horas(motor):
    socio = _socio(motor)
    real = _ahora(motor)
    ahora = real.replace(hour=12, minute=0, second=0, microsecond=0)
    base = ahora - timedelta(days=10)  # mediodía: ahí empieza un tramo

    def pasada(horas: int) -> None:
        _pasada(motor, socio.id_cuenta, 1, real - (base + timedelta(hours=horas)))

    def dias() -> int:
        with motor.connect() as conn:
            return inusuales.perfil(conn, socio.id_cliente, ahora, 90).dias_activos

    assert dias() == 0
    pasada(11)  # 23:00
    pasada(13)  # 01:00 del día siguiente, mismo tramo
    assert dias() == 1
    pasada(25)  # 13:00 de ese mismo día: otro tramo
    assert dias() == 2


def test_quien_envia_seguido_tiene_un_limite_mayor(motor, sin_rastro):
    socio = _socio(motor)
    for dias in (10, 20):
        for _ in range(3):
            _pasada(motor, socio.id_cuenta, 1, timedelta(days=dias, hours=12))
    _envios_de_hoy(motor, socio, 14)
    # 5 veces 3 envíos por día con actividad
    assert isinstance(_transferir(motor, socio, 1)[0], Comprobante)
    fila = _operacion(motor, _retenida(motor, socio, 1))
    assert (fila.PerfilCantidad, fila.CantidadDia, fila.LimiteCantidad) == (6, 16, 15)


def test_cuenta_lo_pendiente_pero_no_lo_que_el_cliente_ya_confirmo(motor, sin_rastro):
    socio = _socio(motor)
    _envios_de_hoy(motor, socio, 8)
    primera = _retenida(motor, socio, 5000)
    # El monto pendiente ya no debe decidir: desde aquí solo manda la cantidad
    _parametro(motor, "TRX_INUSUAL_MONTO_SIN_HISTORIAL", "10000")
    try:
        # 8 enviadas, 1 pendiente y esta: 10
        assert isinstance(_transferir(motor, socio, 1)[0], Comprobante)
        segunda = _retenida(motor, socio, 1)
        assert _operacion(motor, segunda).CantidadDia == 11
        _rechazar(motor, segunda, socio.id_cliente)
        _confirmar(motor, primera, socio.id_cliente)
        # La confirmada no cuenta: vuelven a ser 10
        assert isinstance(_transferir(motor, socio, 1)[0], Comprobante)
    finally:
        _parametro(motor, "TRX_INUSUAL_MONTO_SIN_HISTORIAL", "300")


def test_una_pendiente_vencida_no_cuenta(motor):
    socio = _socio(motor)
    _envios_de_hoy(motor, socio, 9)
    id_operacion = _retenida(motor, socio, 5000)
    _vencida(motor, id_operacion)
    try:
        assert isinstance(_transferir(motor, socio, 1)[0], Comprobante)
    finally:
        cliente.vencer_pendientes()


def test_los_envios_entre_cuentas_propias_no_cuentan(motor, sin_rastro):
    socio = _socio(motor)
    propia = _cuenta(motor, socio.id_cliente, 0)
    _envios_de_hoy(motor, socio, 9)
    _envios_de_hoy(motor, socio, 5, destino=propia)
    assert isinstance(_transferir(motor, socio, 1)[0], Comprobante)
    assert _operacion(motor, _retenida(motor, socio, 1)).CantidadDia == 11


def test_dos_ordenes_a_la_vez_en_el_limite_solo_una_pasa(motor, sin_rastro):
    socio = _socio(motor)
    _envios_de_hoy(motor, socio, 9)
    resultados = _a_la_vez(*[lambda: _transferir(motor, socio, 1)] * 2)
    assert not any(isinstance(r, Exception) for r in resultados), resultados
    tipos = sorted(type(r[0]).__name__ for r in resultados)  # type: ignore[index]
    assert tipos == ["Comprobante", "OperacionPendiente"]


@pytest.mark.parametrize(
    "cambio",
    [
        "CantidadDia = NULL",
        "LimiteCantidad = NULL",
        "CantidadDia = NULL, LimiteCantidad = NULL",
        "CantidadDia = LimiteCantidad",
    ],
)
def test_la_base_rechaza_una_retencion_sin_motivo(motor, sin_rastro, cambio):
    socio = _socio(motor)
    _envios_de_hoy(motor, socio, 10)
    id_operacion = _retenida(motor, socio, 1)
    with pytest.raises(DBAPIError, match="CK_OperacionInusual_Perfil"):
        _ejecutar(
            motor,
            f"UPDATE Transacciones.OperacionInusual SET {cambio} "
            "WHERE IdOperacion = :id",
            id=id_operacion,
        )


@pytest.mark.parametrize("columna", ["CantidadDia", "LimiteCantidad"])
def test_la_cantidad_y_su_limite_van_juntos(motor, columna):
    id_operacion = _retenida(motor, _socio(motor), 5000)
    with pytest.raises(DBAPIError, match="CK_OperacionInusual_Perfil"):
        _ejecutar(
            motor,
            f"UPDATE Transacciones.OperacionInusual SET {columna} = NULL "
            "WHERE IdOperacion = :id",
            id=id_operacion,
        )


def test_la_migracion_convive_con_retenidas_por_monto(motor):
    """Se revierte y se aplica con filas guardadas; quedan como las del backend anterior."""
    assert not _uno(motor, _POR_CANTIDAD)
    socio = _socio(motor)
    id_operacion = _retenida(motor, socio, 5000)
    try:
        for id_entidad in (1, 2):
            with entidad.en_entidad(entidad.Entidad(id_entidad)):
                _migrar(motor, _FRECUENCIA_VALORES, "down")
        _migrar(motor, _FRECUENCIA, "down")
        assert not hasattr(_operacion(motor, id_operacion), "CantidadDia")
    finally:
        _migrar(motor, _FRECUENCIA, "up")
        for id_entidad in (1, 2):
            with entidad.en_entidad(entidad.Entidad(id_entidad)):
                _migrar(motor, _FRECUENCIA_VALORES, "up")
    _intacta(motor)
    fila = _operacion(motor, id_operacion)
    assert (fila.CantidadDia, fila.LimiteCantidad) == (None, None)
    _rechazar(motor, id_operacion, socio.id_cliente)
    assert _saldos(motor, socio.id_cuenta) == (20000, 0)


def _intacta(motor) -> None:
    assert (
        _uno(
            motor,
            "SELECT COUNT(*) FROM sys.security_predicates WHERE target_object_id = "
            "OBJECT_ID(N'Transacciones.OperacionInusual')",
        )
        == 2
    )
    assert _uno(
        motor,
        "SELECT COL_LENGTH(N'Transacciones.OperacionInusual', N'CantidadDia') "
        "+ COL_LENGTH(N'Transacciones.OperacionInusual', N'LimiteCantidad')",
    )
    assert "CantidadDia" in _uno(
        motor,
        "SELECT definition FROM sys.check_constraints "
        "WHERE name = 'CK_OperacionInusual_Perfil' AND is_not_trusted = 0",
    )


def test_la_reversa_se_niega_con_una_retenida_solo_por_cantidad(motor, sin_rastro):
    assert not _uno(motor, _POR_CANTIDAD)
    socio = _socio(motor)
    _envios_de_hoy(motor, socio, 10)
    _retenida(motor, socio, 1)
    with pytest.raises(DBAPIError, match="solo por cantidad"):
        _migrar(motor, _FRECUENCIA, "down")
    _intacta(motor)


def test_la_reversa_tambien_ve_las_operaciones_de_otra_entidad(motor):
    assert not _uno(motor, _POR_CANTIDAD)
    with entidad.en_entidad(entidad.Entidad(2)):
        origen = _cuenta(motor, 22, 100)
        retencion = _uno_escrito(
            motor,
            "INSERT Cuentas.Retencion(IdCuenta, TipoRetencion, Monto, MontoSolicitado, "
            "ClaveEvento, Motivo, DocumentoReferencia, Origen, FechaInicio, Estado, "
            "CreadoPor) OUTPUT inserted.IdRetencion VALUES (:cuenta, 'Administrativa', 1, "
            "1, 'PRUEBA-ENTIDAD-2', 'Prueba', 'X', 'INTERNO', '20260101', 'Activa', 1)",
            cuenta=origen,
        )
        _ejecutar(
            motor,
            "INSERT Transacciones.OperacionInusual(IdCliente, IdCuenta, IdCuentaDestino, "
            "IdCanal, TipoTransaccion, Monto, ComisionReservada, ClaveIdempotencia, Huella, "
            "Contenido, HashContenido, IdCajero, IdAgencia, PerfilCantidad, PerfilPromedio, "
            "Limite, Acumulado, CantidadDia, LimiteCantidad, Creada, Vence, IdRetencion) "
            "VALUES (22, :cuenta, 5, 4, 'Transferencia_Enviada', 1, 0, 'E2', 0x0, '{}', 0x0, "
            "1, '001', 0, 0, 300, 11, 11, 10, '20260101', '20260102', :retencion)",
            cuenta=origen,
            retencion=retencion,
        )
    try:
        assert not _uno(motor, _POR_CANTIDAD)  # la entidad 1 no la ve
        with pytest.raises(DBAPIError, match="solo por cantidad"):
            _migrar(motor, _FRECUENCIA, "down")
        _intacta(motor)
    finally:
        with entidad.en_entidad(entidad.Entidad(2)):
            _ejecutar(
                motor,
                "DELETE FROM Transacciones.OperacionInusual WHERE IdCliente = 22; "
                "DELETE FROM Cuentas.Retencion WHERE IdRetencion = :retencion; "
                "DELETE FROM Cuentas.Cuenta WHERE IdCuenta = :cuenta",
                retencion=retencion,
                cuenta=origen,
            )


# --- Confirmar, rechazar y vencer --------------------------------------------------


def test_confirmar_dos_veces_mueve_el_dinero_una_vez(motor):
    socio = _socio(motor, [200] * 5)
    clave = _clave()
    id_operacion = _retenida(motor, socio, 5000, clave=clave)
    antes = _saldos(motor, _DESTINO)[0]
    comprobante = _confirmar(motor, id_operacion, socio.id_cliente)
    assert _confirmar(motor, id_operacion, socio.id_cliente) == comprobante
    assert _saldos(motor, socio.id_cuenta) == (15000, 0)
    assert _saldos(motor, _DESTINO)[0] == antes + 5000
    assert _movimientos(motor, socio.id_cuenta) == 1
    fila = _operacion(motor, id_operacion)
    assert (fila.Estado, fila.IdTransaccion, fila.EstadoRetencion) == (
        "Confirmada",
        comprobante.id_transaccion,
        "Ejecutada",
    )
    # El cajero que repite la orden recibe el comprobante
    repetida, repeticion = _transferir(motor, socio, 5000, clave=clave)
    assert repeticion and repetida == comprobante
    # Lo ya confirmado no vuelve a retener lo habitual
    assert isinstance(_transferir(motor, socio, 200)[0], Comprobante)


def _evento_de(motor, id_objetivo: int, codigo: str) -> dict:
    with motor.connect() as conn:
        contenido = conn.scalars(
            text("""
            SELECT Contenido FROM Auditoria.EventoPendiente
            WHERE CodigoEvento = :codigo
              AND JSON_VALUE(Contenido, '$.idObjetivo') = :id
        """),
            {"codigo": codigo, "id": str(id_objetivo)},
        ).one()
    return json.loads(contenido)


def test_la_reserva_ejecutada_figura_pagada(motor):
    socio = _socio(motor)
    id_operacion = _retenida(motor, socio)
    _confirmar(motor, id_operacion, socio.id_cliente)
    with motor.connect() as conn:
        fila = conn.execute(
            text("""
            SELECT r.Estado, r.Monto, r.MontoPagado FROM Cuentas.Retencion r
            JOIN Transacciones.OperacionInusual o ON o.IdRetencion = r.IdRetencion
            WHERE o.IdOperacion = :id
        """),
            {"id": id_operacion},
        ).one()
    assert fila.Estado == "Ejecutada" and fila.MontoPagado == fila.Monto


def test_la_auditoria_dice_que_confirmo_el_cliente(motor):
    socio = _socio(motor)
    comprobante = _confirmar(motor, _retenida(motor, socio), socio.id_cliente)
    with motor.connect() as conn:
        (contenido,) = conn.scalars(
            text("""
            SELECT Contenido FROM Auditoria.EventoPendiente
            WHERE CodigoEvento = 'TRX_INUSUAL_CONFIRMADA'
              AND JSON_VALUE(Contenido, '$.idObjetivo') = :id
        """),
            {"id": str(comprobante.id_transaccion)},
        ).all()
        persona = conn.execute(
            text("""
            SELECT Rol, IdCliente, CodigoTipoDocumento, NumeroDocumento
            FROM Transacciones.TransaccionPersona WHERE IdTransaccion = :id
        """),
            {"id": comprobante.id_transaccion},
        ).one()
    evento = json.loads(contenido)
    assert evento["sujeto"] == f"cliente:{socio.id_cliente}"
    assert evento["roles"] == ["CLIENTE"]
    assert socio.cedula not in contenido and _NUMERO_DESTINO not in contenido
    assert tuple(persona) == ("Titular", socio.id_cliente, "CED", None)


@pytest.mark.parametrize("salida", ["Rechazada", "Expirada", "Fallida"])
def test_si_no_se_ejecuta_el_disponible_vuelve_exacto(motor, salida):
    socio = _socio(motor, saldo=6000)
    clave = _clave()
    id_operacion = _retenida(motor, socio, "5000.55", clave=clave)
    assert _saldos(motor, socio.id_cuenta) == (6000, Decimal("5000.55"))
    if salida == "Rechazada":
        _rechazar(motor, id_operacion, socio.id_cliente)
        _rechazar(motor, id_operacion, socio.id_cliente)  # repetir no cambia nada
        codigo = "OPERACION_RECHAZADA_POR_CLIENTE"
    elif salida == "Expirada":
        _vencida(motor, id_operacion)
        assert cliente.vencer_pendientes().modificados == 1
        assert cliente.vencer_pendientes().procesados == 0
        codigo = "OPERACION_EXPIRADA"
    else:
        # La cuenta se bloquea mientras el cliente decide
        _ejecutar(
            motor,
            "UPDATE Cuentas.Cuenta SET Estado = 'Bloqueada' WHERE IdCuenta = :id",
            id=socio.id_cuenta,
        )
        assert (
            _codigo(lambda: _confirmar(motor, id_operacion, socio.id_cliente))
            == "CUENTA_NO_ACTIVA"
        )
        codigo = "OPERACION_NO_COMPLETADA"
    assert _saldos(motor, socio.id_cuenta) == (6000, 0)
    fila = _operacion(motor, id_operacion)
    assert (fila.Estado, fila.EstadoRetencion) == (salida, "Liberada")
    assert fila.CodigoFallo == ("CUENTA_NO_ACTIVA" if salida == "Fallida" else None)
    # Ni el cliente ni el cajero pueden revivirla con la misma clave
    assert _codigo(lambda: _confirmar(motor, id_operacion, socio.id_cliente)) == codigo
    assert _codigo(lambda: _transferir(motor, socio, "5000.55", clave=clave)) == codigo
    assert _movimientos(motor, socio.id_cuenta) == 0
    assert sorted(_eventos(motor, id_operacion)) == sorted(
        ["TRX_INUSUAL_RETENIDA", inusuales.evento(salida)]
    )
    # Cierra el cliente, salvo cuando vence sin respuesta
    cierre = _evento_de(motor, id_operacion, inusuales.evento(salida))
    assert (cierre["sujeto"], cierre["canal"]) == (
        ("sys", "TAREA")
        if salida == "Expirada"
        else (f"cliente:{socio.id_cliente}", "API")
    )
    texto = _aviso(motor, f"INUSUAL:{id_operacion}:FIN").Texto
    assert "volvió a estar disponible" in texto and "teléfono 02 123 4567" in texto


def test_confirmar_fuera_de_plazo_no_ejecuta_aunque_la_tarea_no_corra(motor):
    socio = _socio(motor)
    id_operacion = _retenida(motor, socio)
    _vencida(motor, id_operacion)
    assert (
        _codigo(lambda: _confirmar(motor, id_operacion, socio.id_cliente))
        == "OPERACION_EXPIRADA"
    )
    assert _operacion(motor, id_operacion).Estado == "Expirada"
    assert _saldos(motor, socio.id_cuenta) == (20000, 0)
    cierre = _evento_de(motor, id_operacion, "TRX_INUSUAL_EXPIRADA")
    assert cierre["sujeto"] == f"cliente:{socio.id_cliente}"


def test_un_fallo_tecnico_la_deja_pendiente_y_se_puede_reintentar(motor, monkeypatch):
    socio = _socio(motor)
    id_operacion = _retenida(motor, socio)
    registrar = transferencias.generar_asiento

    def caido(*_):
        raise HTTPException(503, {"code": "AJENO", "message": "caído"})

    monkeypatch.setattr(transferencias, "generar_asiento", caido)
    assert _codigo(lambda: _confirmar(motor, id_operacion, socio.id_cliente)) == "AJENO"
    fila = _operacion(motor, id_operacion)
    assert (fila.Estado, fila.EstadoRetencion) == ("Pendiente", "Activa")
    assert _saldos(motor, socio.id_cuenta) == (20000, 5000)
    monkeypatch.setattr(transferencias, "generar_asiento", registrar)
    _confirmar(motor, id_operacion, socio.id_cliente)
    assert _saldos(motor, socio.id_cuenta) == (15000, 0)


def test_un_fallo_al_vencer_una_no_detiene_a_las_demas(motor, monkeypatch):
    socios = [_socio(motor), _socio(motor)]
    ids = [_retenida(motor, s) for s in socios]
    for id_operacion in ids:
        _vencida(motor, id_operacion)
    vencer = cliente.vencer

    def con_fallo(conn, id_operacion):
        if id_operacion == ids[0]:
            raise RuntimeError("fallo simulado")
        return vencer(conn, id_operacion)

    monkeypatch.setattr(cliente, "vencer", con_fallo)
    conteo = cliente.vencer_pendientes()
    assert (conteo.procesados, conteo.modificados, conteo.errores) == (2, 1, 1)
    monkeypatch.setattr(cliente, "vencer", vencer)
    assert cliente.vencer_pendientes().modificados == 1
    assert [_operacion(motor, i).Estado for i in ids] == ["Expirada"] * 2


def test_se_confirma_con_la_jornada_cerrada_y_fuera_de_horario(motor):
    socio = _socio(motor)
    id_operacion = _retenida(motor, socio, jornada=56)
    _ejecutar(
        motor,
        "UPDATE Caja.JornadasCaja SET Estado = 'CERRADA', IdUsuario = 99 WHERE IdJornadaCaja = 56;"
        "INSERT Canal.HorarioAtencion SELECT 1, 4, n, NULL, NULL "
        "FROM (VALUES (1),(2),(3),(4),(5),(6),(7)) d(n)",
    )
    try:
        assert (
            _codigo(lambda: _transferir(motor, socio, 10)) == "CANAL_FUERA_DE_HORARIO"
        )
        comprobante = _confirmar(motor, id_operacion, socio.id_cliente)
    finally:
        _ejecutar(motor, "DELETE FROM Canal.HorarioAtencion")
    with motor.connect() as conn:
        fila = conn.execute(
            text("""
            SELECT IdJornadaCaja, CreadoPor, IdAgencia, IdFechaContable
            FROM Transacciones.Transaccion WHERE IdTransaccion = :id
        """),
            {"id": comprobante.id_transaccion},
        ).one()
    assert tuple(fila) == (56, _CAJERO, "001", 1)
    # El cuadre sale de los movimientos de caja, y no hay ninguno
    assert not _uno(motor, "SELECT COUNT(*) FROM Caja.MovimientosCaja")


def test_una_jornada_con_una_orden_retenida_tiene_actividad(motor):
    _ejecutar(
        motor,
        "INSERT Caja.JornadasCaja(IdJornadaCaja, IdUsuario, IdAgencia) VALUES (57, 1, '001')",
    )
    with motor.connect() as conn:
        assert not caja_repo.jornada_tiene_actividad(conn, 57)
        conn.execute(
            text("""
            UPDATE Transacciones.OperacionInusual SET IdJornadaCaja = 57
            WHERE IdOperacion = (SELECT MAX(IdOperacion) FROM Transacciones.OperacionInusual)
        """)
        )
        assert caja_repo.jornada_tiene_actividad(conn, 57)
        conn.rollback()


def test_la_comision_se_reserva_y_no_se_cobra_mas_de_lo_reservado(motor, monkeypatch):
    socio = _socio(motor)

    def tarifa(monto: str):
        cobro = CobroComision.model_construct(
            id_comision=1, monto_cobrar=Decimal(monto), id_exoneracion=None
        )
        monkeypatch.setattr(
            nucleo,
            "calcular_comisiones",
            lambda _c, tipo, *_, **__: [cobro] if tipo == transferencias.ENVIO else [],
        )

    monkeypatch.setattr(
        nucleo.impuesto_comision, "aplicar", lambda _c, cobros, *_: cobros
    )
    monkeypatch.setattr(nucleo, "obtener_por_id", lambda *_: {"fecha": date.today()})
    tarifa("0.57")
    id_operacion = _retenida(motor, socio)
    assert _saldos(motor, socio.id_cuenta) == (20000, Decimal("5000.57"))
    assert "más $0.57 de comisión" in _aviso(motor, f"INUSUAL:{id_operacion}").Texto
    tarifa("0.58")
    assert (
        _codigo(lambda: _confirmar(motor, id_operacion, socio.id_cliente))
        == "COMISION_SUPERA_RESERVA"
    )
    assert _operacion(motor, id_operacion).Estado == "Fallida"
    assert _saldos(motor, socio.id_cuenta) == (20000, 0)


def test_un_contenido_alterado_no_se_ejecuta(motor):
    socio = _socio(motor)
    id_operacion = _retenida(motor, socio)
    _ejecutar(
        motor,
        "UPDATE Transacciones.OperacionInusual SET Monto = 1 WHERE IdOperacion = :id",
        id=id_operacion,
    )
    assert (
        _codigo(lambda: _confirmar(motor, id_operacion, socio.id_cliente))
        == "CONTENIDO_ALTERADO"
    )
    assert _saldos(motor, socio.id_cuenta) == (20000, 0)


# --- Aprobación del empleado y cuenta destino --------------------------------------


def test_primero_aprueba_el_empleado_y_despues_confirma_el_cliente(motor, monkeypatch):
    socio = _socio(motor)

    def solicitar(*_, **__):
        raise aprobacion_monetaria.Pendiente(71)

    monkeypatch.setattr(aprobacion_monetaria, "solicitar", solicitar)
    _ejecutar(
        motor,
        "INSERT Parametros.LimiteOperacion VALUES (1, 'Transferencia_Enviada', 4, NULL, NULL, "
        "'A', '20260101', NULL, NULL, NULL, 1000)",
    )
    clave = _clave()
    try:
        with pytest.raises(aprobacion_monetaria.Pendiente):
            _transferir(motor, socio, 5000, clave=clave)
        assert _saldos(motor, socio.id_cuenta) == (20000, 0)
        datos = _datos(socio, 5000, clave)
        # Como el ejecutor de aprobaciones: su transacción, no la del núcleo
        with motor.begin() as conn:
            resultado, _ = transferencias.transferir(
                conn,
                usuario_con_roles("CAJERO"),
                _CAJERO,
                _JORNADA,
                datos,
                "",
                dependencias_retiro(DependenciasNoConfiguradas()),
                id_solicitud_aprobada=71,
                destino_aprobado=_DESTINO,
            )
        assert isinstance(resultado, inusuales.OperacionPendiente)
        assert _operacion(motor, resultado.id_operacion).IdSolicitud == 71
        # La aprobación guardada vale al confirmar: no se pide otra
        comprobante = _confirmar(motor, resultado.id_operacion, socio.id_cliente)
    finally:
        _ejecutar(motor, "DELETE FROM Parametros.LimiteOperacion")
    assert (
        _uno(
            motor,
            "SELECT IdSolicitud FROM Transacciones.Transaccion WHERE IdTransaccion = :id",
            id=comprobante.id_transaccion,
        )
        == 71
    )
    assert _saldos(motor, socio.id_cuenta) == (15000, 0)


def test_la_cuenta_destino_se_activa_solo_al_mover_dinero(motor, monkeypatch):
    monkeypatch.setattr(
        cuentas_service.repository,
        "obtener_subproducto",
        lambda *_: {"estado_producto": "A", "estado_subproducto": "A"},
    )
    monkeypatch.setattr(
        cuentas_service,
        "cliente_habilitado",
        lambda *_: SimpleNamespace(habilitado=True, motivos=[]),
    )
    monkeypatch.setattr(cuentas_service.requisitos_producto, "exigir", lambda *_: None)
    socio = _socio(motor)
    destino = _cuenta(motor, _TERCERO, 0, "PendienteDeposito")
    numero = _uno(
        motor,
        "SELECT NumeroCuenta FROM Cuentas.Cuenta WHERE IdCuenta = :id",
        id=destino,
    )
    estado = "SELECT Estado FROM Cuentas.Cuenta WHERE IdCuenta = :id"
    eventos = "SELECT COUNT(*) FROM Cuentas.CuentaEvento WHERE IdCuenta = :id"
    # Bajo el mínimo de apertura se rechaza como siempre
    assert (
        _codigo(lambda: _transferir(motor, socio, 5, destino=numero))
        == "MONTO_BAJO_APERTURA"
    )
    id_operacion = _retenida(motor, socio, destino=numero)
    assert _uno(motor, estado, id=destino) == "PendienteDeposito"
    assert _uno(motor, eventos, id=destino) == 0
    _confirmar(motor, id_operacion, socio.id_cliente)
    assert _uno(motor, estado, id=destino) == "Activa"
    assert _uno(motor, eventos, id=destino) == 1
    assert _saldos(motor, destino) == (5000, 0)


# --- Concurrencia ------------------------------------------------------------------


def test_dos_confirmaciones_a_la_vez_mueven_el_dinero_una_vez(motor):
    socio = _socio(motor)
    id_operacion = _retenida(motor, socio)
    uno, dos = _a_la_vez(
        *[lambda: _confirmar(motor, id_operacion, socio.id_cliente)] * 2
    )
    assert isinstance(uno, Comprobante) and uno == dos
    assert _movimientos(motor, socio.id_cuenta) == 1
    assert _saldos(motor, socio.id_cuenta) == (15000, 0)


@pytest.mark.parametrize("contra", ["rechazar", "vencer", "repetir"])
def test_confirmar_contra_otra_salida_a_la_vez_deja_un_solo_resultado(motor, contra):
    for _ in range(5):
        socio = _socio(motor)
        clave = _clave()
        id_operacion = _retenida(motor, socio, clave=clave)

        def otra(id_=id_operacion, s=socio, c=clave) -> object:
            if contra == "rechazar":
                return _rechazar(motor, id_, s.id_cliente)
            if contra == "repetir":
                return _transferir(motor, s, 5000, clave=c)
            _vencida(motor, id_)
            return cliente.vencer_pendientes()

        resultados = _a_la_vez(
            lambda id_=id_operacion, s=socio: _confirmar(motor, id_, s.id_cliente), otra
        )
        assert not any(isinstance(r, DBAPIError) for r in resultados), resultados
        fila = _operacion(motor, id_operacion)
        ejecutada = fila.Estado == "Confirmada"
        assert ejecutada or contra != "repetir"
        assert isinstance(resultados[0], Comprobante) == ejecutada
        assert _movimientos(motor, socio.id_cuenta) == int(ejecutada)
        assert _saldos(motor, socio.id_cuenta) == (15000 if ejecutada else 20000, 0)


def test_la_misma_clave_dos_veces_a_la_vez_reserva_una_vez(motor):
    socio = _socio(motor)
    clave = _clave()
    resultados = _a_la_vez(*[lambda: _transferir(motor, socio, 5000, clave=clave)] * 2)
    assert not any(isinstance(r, Exception) for r in resultados), resultados
    (uno, rep_uno), (dos, rep_dos) = resultados  # type: ignore[misc]
    assert uno == dos and {rep_uno, rep_dos} == {False, True}
    assert _saldos(motor, socio.id_cuenta) == (20000, 5000)


def test_repetir_con_otros_datos_o_en_otra_jornada_se_rechaza(motor):
    socio = _socio(motor)
    clave = _clave()
    _retenida(motor, socio, clave=clave)
    cambios: list[dict[str, Any]] = [{"monto": 5001}, {"monto": 5000, "jornada": 57}]
    for cambio in cambios:
        assert (
            _codigo(lambda c=cambio: _transferir(motor, socio, clave=clave, **c))
            == "REGISTRO_UNICO_REUTILIZADO"
        )
    # Apagar la función no permite ejecutar por otra vía lo que espera al cliente
    _funcion(motor, False)
    repetida, repeticion = _transferir(motor, socio, 5000, clave=clave)
    assert repeticion and isinstance(repetida, inusuales.OperacionPendiente)
    assert _saldos(motor, socio.id_cuenta) == (20000, 5000)


# --- Aislamiento -------------------------------------------------------------------


def test_otro_cliente_no_distingue_una_operacion_ajena_de_una_inexistente(motor):
    socio = _socio(motor)
    id_operacion = _retenida(motor, socio)
    for accion in (_confirmar, _rechazar):
        errores = []
        for id_ in (id_operacion, 999999999):
            with pytest.raises(HTTPException) as error:
                accion(motor, id_, _TERCERO)
            errores.append((error.value.status_code, error.value.detail))
        assert errores[0] == errores[1] and errores[0][0] == 404
    assert _operacion(motor, id_operacion).Estado == "Pendiente"


def test_otra_entidad_no_ve_ni_cambia_la_operacion(motor):
    socio = _socio(motor)
    id_operacion = _retenida(motor, socio)
    with entidad.en_entidad(entidad.Entidad(2)):
        assert not _uno(motor, "SELECT COUNT(*) FROM Transacciones.OperacionInusual")
        assert (
            _codigo(lambda: _confirmar(motor, id_operacion, socio.id_cliente))
            == "OPERACION_NO_ENCONTRADA"
        )
        _vencida(motor, id_operacion)
        assert cliente.vencer_pendientes().procesados == 0
        with pytest.raises(DBAPIError), motor.begin() as conn:
            conn.exec_driver_sql(
                "INSERT Transacciones.OperacionInusual(IdEntidad, IdCliente, IdCuenta, "
                "IdCuentaDestino, IdCanal, TipoTransaccion, Monto, ComisionReservada, "
                "ClaveIdempotencia, Huella, Contenido, HashContenido, IdCajero, IdAgencia, "
                "PerfilCantidad, PerfilPromedio, Limite, Acumulado, Creada, Vence, IdRetencion) "
                "VALUES (1, 12, 3, 4, 4, 'Transferencia_Enviada', 1, 0, 'X', 0x0, '{}', 0x0, 1, "
                "'001', 0, 0, 1, 2, '20260101', '20260102', 1)"
            )
    fila = _operacion(motor, id_operacion)
    assert fila.Estado == "Pendiente" and fila.Vence > _ahora(motor)
    # Cada entidad tiene sus propios valores
    assert (
        _uno(
            motor,
            "SELECT COUNT(*) FROM Parametros.ParametroValor WHERE IdEntidad = 1",
        )
        == 9
    )


# --- Avisos ------------------------------------------------------------------------


def test_el_aviso_lleva_todo_lo_que_pide_el_estandar(motor):
    socio = _socio(motor)
    id_operacion = _retenida(motor, socio, "5000.10")
    aviso = _aviso(motor, f"INUSUAL:{id_operacion}")
    fila = _operacion(motor, id_operacion)
    assert (aviso.Evento, aviso.Categoria, aviso.IdCliente) == (
        "OPERACION_POR_CONFIRMAR",
        "OPERACION",
        socio.id_cliente,
    )
    for dato in (
        f"{fila.Creada:%d/%m/%Y a las %H:%M}",
        "$5,000.10",
        f"OPI-{id_operacion:08d}",
        "Cooperativa de prueba, teléfono 02 123 4567",
        "canal Ventanilla",
        "(Cuenta de ahorros)",
        "Transferencia enviada",
        f"{fila.Vence:%d/%m/%Y a las %H:%M}",
    ):
        assert dato in aviso.Texto, dato
    assert "http" not in aviso.Texto and _NUMERO_DESTINO not in aviso.Texto
    assert socio.cedula not in aviso.Texto


def test_si_el_aviso_no_se_puede_guardar_no_queda_nada(motor):
    socio = _socio(motor)
    falla = "ALTER TABLE Notificaciones.Envio WITH NOCHECK ADD CONSTRAINT CK_Falla CHECK (1 = 0)"
    quitar = "ALTER TABLE Notificaciones.Envio DROP CONSTRAINT CK_Falla"
    _ejecutar(motor, falla)
    try:
        with pytest.raises(DBAPIError, match="CK_Falla"):
            _transferir(motor, socio, 5000)
    finally:
        _ejecutar(motor, quitar)
    sin_filas = (
        "SELECT COUNT(*) FROM Transacciones.OperacionInusual WHERE IdCliente = :id"
    )
    assert _saldos(motor, socio.id_cuenta) == (20000, 0)
    assert not _uno(motor, sin_filas, id=socio.id_cliente)
    # Al cerrarla tampoco: la reserva y el aviso cambian juntos
    id_operacion = _retenida(motor, socio)
    _ejecutar(motor, falla)
    try:
        with pytest.raises(DBAPIError, match="CK_Falla"):
            _rechazar(motor, id_operacion, socio.id_cliente)
    finally:
        _ejecutar(motor, quitar)
    assert _operacion(motor, id_operacion).Estado == "Pendiente"
    assert _saldos(motor, socio.id_cuenta) == (20000, 5000)


def test_sin_telefono_de_la_entidad_no_se_retiene_pero_si_se_libera(motor):
    socio = _socio(motor)
    id_operacion = _retenida(motor, socio)
    cambio = "UPDATE Organizacion.Entidad SET Telefono = :t WHERE IdEntidad = 1"
    _ejecutar(motor, cambio, t="PENDIENTE")
    try:
        assert (
            _codigo(lambda: _transferir(motor, socio, 6000))
            == "CONFIGURACION_INCOMPLETA"
        )
        _rechazar(motor, id_operacion, socio.id_cliente)
    finally:
        _ejecutar(motor, cambio, t="02 123 4567")
    assert _saldos(motor, socio.id_cuenta) == (20000, 0)
    assert "teléfono" not in _aviso(motor, f"INUSUAL:{id_operacion}:FIN").Texto
