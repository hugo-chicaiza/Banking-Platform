"""NOT-I03.1 · Los hechos del negocio dejan su aviso en la misma transacción, en SQL Server real.

Base desechable con las tablas ajenas que leen los avisos, el procedimiento real
`usp_AplicarMovimientoCuenta` del guion del laboratorio E7 y las migraciones de avisos.
Corre igual que test_notificaciones_sql.py: workflow "SQL aislado E6" o NOT_SQL_LOCAL=1.
"""

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from time import monotonic, sleep
from types import SimpleNamespace
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.config.logs import _AgregarTraceId
from app.core.database import entidad, tras_confirmar
from app.core.trazabilidad import en_traza
from app.modules.auditoria import alertas
from app.modules.auth import avisos_personal, eventos_proveedor
from app.modules.clientes import repository as clientes
from app.modules.clientes import tareas as clientes_tareas
from app.modules.cuentas import service as cuentas
from app.modules.cuentas.schemas import CupoSolicitado
from app.modules.notificaciones import canales, eventos, service
from app.modules.organizacion import repository as org_repo
from app.modules.tarjetas import tareas as tarjetas_tareas
from app.modules.transacciones import repository as trx
from scripts import generar_aislamiento as rls
from tests.integration.test_notificaciones_sql import (
    _AJENAS,
    _ANTERIOR,
    _EN_CI,
    _ENVIOS,
    _PLANTILLAS,
    _TAREA,
    _admin,
    _canal_apagado,
    _migrar,
    _motor,
    pytestmark,
)

__all__ = ["_EN_CI", "pytestmark"]

_BACKEND = Path(__file__).resolve().parents[2]
_ENTIDAD = (
    "IdEntidad smallint NOT NULL DEFAULT "
    "(ISNULL(CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad')), 1))"
)


def _bloque(ruta: str, inicio: str, fin: str) -> str:
    sql = (_BACKEND / ruta).read_text(encoding="utf-8")
    desde = sql.index(inicio)
    return sql[desde : sql.index(fin, desde)]


def _tabla(nombre: str) -> str:
    return (
        _bloque("tests/sql/e303_cooperativa.sql", f"CREATE TABLE {nombre} (", ");")
        + ")"
    )


_OTRAS = f"""
    ALTER TABLE Cuentas.Cuenta ADD PRIMARY KEY (IdCuenta);
    ALTER TABLE Cuentas.MovimientoTransaccion ADD PRIMARY KEY (IdMovimiento);
    ALTER TABLE Transacciones.Transaccion ADD PRIMARY KEY (IdTransaccion);
    CREATE TABLE Transacciones.TipoTransaccion(
        CodigoTipo varchar(30) PRIMARY KEY, Nombre nvarchar(80));
    INSERT Transacciones.TipoTransaccion VALUES
        ('Deposito', N'Depósito'), ('Transferencia_Enviada', N'Transferencia'),
        ('Cobro_Comision', N'Cobro de comisión');
    CREATE TABLE Cuentas.CuentaAutorizado(
        IdCuentaAutorizado int PRIMARY KEY, IdCuenta int);
    CREATE TABLE Clientes.ClienteDocumento(
        IdDocumento int PRIMARY KEY, IdCliente int, TipoDocumento varchar(10),
        Principal bit, FechaVencimiento date, Estado varchar(12));
    CREATE TABLE Catalogo.TipoDocumentoIdentidad(
        Codigo varchar(10) PRIMARY KEY, Nombre nvarchar(60), AccionAlVencer varchar(12));
    CREATE TABLE Clientes.SeguimientoTarea(
        Evento varchar(40), IdReferencia int, FechaHito date, IdCliente int);
    CREATE TABLE Tarjeta.Tarjeta(
        IdTarjeta int PRIMARY KEY, IdCliente int, NumeroEnmascarado varchar(20),
        TipoTarjeta varchar(10), Estado varchar(20), FechaExpiracion date);
    CREATE TABLE Tarjeta.TarjetaHis(
        IdHistorial int IDENTITY PRIMARY KEY, IdTarjeta int, TipoEvento varchar(20),
        EstadoAnterior varchar(20), EstadoActual varchar(20), Descripcion nvarchar(100),
        RealizadoPor int);
    CREATE TABLE Auditoria.ReglaAlerta(
        Codigo varchar(50), Nombre nvarchar(120), Descripcion nvarchar(300),
        CodigoEvento varchar(100), FiltroResultado varchar(20), FiltroTexto nvarchar(100),
        CantidadMinima int, VentanaMinutos int, AgruparPor varchar(20),
        Estado char(1) DEFAULT 'A', {_ENTIDAD}, PRIMARY KEY(IdEntidad, Codigo));
    CREATE TABLE Auditoria.AlertaEvento(
        IdAlerta int, AuditoriaID int, PRIMARY KEY(IdAlerta, AuditoriaID));
    ALTER TABLE Auditoria.Bitacora ADD
        AuditoriaID int, UsuarioID int, Resultado varchar(20), FechaHoraUTC datetime2;
    CREATE TABLE Seguridad.EventoPersonal(
        Evento varchar(100) NOT NULL, UsuarioID int NOT NULL, Tipo varchar(40) NOT NULL,
        CreadoUTC datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
        Avisado bit NOT NULL DEFAULT 0, OrigenUTC datetime2, {_ENTIDAD},
        PRIMARY KEY(IdEntidad, Evento));
    CREATE TABLE Auditoria.Alerta(
        IdAlerta int PRIMARY KEY, CodigoRegla varchar(50), Estado varchar(10),
        FechaCreacionUTC datetime2 DEFAULT SYSUTCDATETIME(), {_ENTIDAD});
    CREATE TABLE Organizacion.Usuarios(
        UsuarioID int PRIMARY KEY, Email varchar(100), Estado varchar(10),
        RolesWorkOS varchar(200), KeyUsuario varchar(64), {_ENTIDAD});
    INSERT Auditoria.ReglaAlerta(Codigo, Nombre, CodigoEvento) VALUES
        ('R1', N'Intentos fallidos de acceso', 'LOGIN'),
        ('R2', N'Reversos repetidos', 'REVERSO'),
        ('R3', N'Accesos denegados repetidos', 'ACCESO_DENEGADO');
    INSERT Organizacion.Usuarios(UsuarioID, Email, Estado, RolesWorkOS) VALUES
        (1, 'admin@example.com', 'Activo', 'CAJERO,ADMIN'),
        (2, 'baja@example.com', 'Inactivo', 'ADMIN'),
        (3, 'caja@example.com', 'Activo', 'CAJERO'),
        (4, 'otro@example.com', 'Activo', 'ADMINISTRATIVO');
    INSERT Clientes.Cliente(IdCliente, IdEntidad, Nombres, Apellidos, RazonSocial,
        Estado, TelefonoCelular, Email, EmailVerificadoPor) VALUES
        (13, 1, 'Tres', 'Prueba', NULL, 'Activo', '0990000013', 'tres@example.com', NULL);
    INSERT ProductosFinancieros.Producto(CodigoProducto, NombreProducto, TipoProducto)
        VALUES ('AH', 'Ahorro a la vista', 'Cuenta');
    INSERT Cuentas.Cuenta
        (NumeroCuenta, IdCliente, IdAgencia, IdProducto, Saldo, CreadoPor, IdSubProducto)
    VALUES ('4010000000001111', 11, '001', 1, 1000, 1, 1),
           ('4010000000003333', 13, '001', 1, 1000, 1, 1),
           ('4010000000002222', 22, '001', 1, 1000, 1, 1);
"""
_PROVEEDOR = "seguridad/202612301800_seg_eventos_proveedor"
# IdCuenta de cada cliente
_CUENTA = {11: 1, 13: 2, 22: 3}


@pytest.fixture(scope="module")
def motor():
    base = "LabEVT_" + uuid4().hex
    with entidad.en_entidad(entidad.Entidad(1)), _admin() as admin:
        admin.exec_driver_sql(f"CREATE DATABASE [{base}]")
        try:
            motor = _motor(base)
            entidad.instalar_contexto(motor)
            tras_confirmar.instalar(motor)
            with motor.begin() as conn:
                for esquema in [
                    "Clientes",
                    "Parametros",
                    "Contabilidad",
                    "Auditoria",
                    "Sistema",
                    "Cuentas",
                    "Transacciones",
                    "ProductosFinancieros",
                    "Catalogo",
                    "Tarjeta",
                    "Organizacion",
                    "Seguridad",
                ]:
                    conn.exec_driver_sql(f"CREATE SCHEMA {esquema}")
                conn.exec_driver_sql(_AJENAS)
                for tabla in (
                    "Cuentas.Cuenta",
                    "Cuentas.MovimientoTransaccion",
                    "Transacciones.Transaccion",
                    "ProductosFinancieros.Producto",
                ):
                    conn.exec_driver_sql(_tabla(tabla))
                conn.exec_driver_sql(_OTRAS)
                columnas = ", ".join(
                    f"[{c}] nvarchar(200)"
                    for c in org_repo._COLUMNAS_ENTIDAD.values()
                    if c != "IdEntidad"
                )
                conn.exec_driver_sql(
                    f"CREATE TABLE Organizacion.Entidad(IdEntidad smallint PRIMARY KEY, {columnas});"
                    "INSERT Organizacion.Entidad(IdEntidad, RazonSocial) VALUES "
                    "(1, N'Cooperativa de prueba'), (2, N'Otra cooperativa');"
                )
                conn.exec_driver_sql(
                    "CREATE VIEW Auditoria.vw_Bitacora AS "
                    "SELECT AuditoriaID, UsuarioID, Resultado, FechaHoraUTC, "
                    "CodigoEvento, NombreAccion FROM Auditoria.Bitacora"
                )
                conn.exec_driver_sql(
                    _bloque(
                        "scripts/sql/restaurar_objetos_e7_laboratorio.sql",
                        "CREATE OR ALTER PROCEDURE Cuentas.usp_AplicarMovimientoCuenta",
                        "\nGO",
                    )
                )
                conn.exec_driver_sql(
                    "DECLARE @db sysname = DB_NAME(); "
                    "EXEC sys.sp_set_session_context N'migration_database', @db;"
                )
                conn.exec_driver_sql(rls._base()["00_base.up.sql"])
            orden = (_ENVIOS, _TAREA, _ANTERIOR, _PLANTILLAS, _PROVEEDOR)
            # Repetible, y la reversa deja la base como estaba
            for paso in ("up", "up", "down", "down", "up"):
                for ruta in reversed(orden) if paso == "down" else orden:
                    _migrar(motor, ruta, paso)
            yield motor
            motor.dispose()
        finally:
            admin.exec_driver_sql(
                f"ALTER DATABASE [{base}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; "
                f"DROP DATABASE [{base}]"
            )


def _esperar_despachos() -> None:
    tras_confirmar._ejecutor().shutdown(wait=True)
    tras_confirmar._ejecutor.cache_clear()


@pytest.fixture(autouse=True)
def _servicio(motor, monkeypatch):
    ajustes = SimpleNamespace(app_env="development")
    monkeypatch.setattr(canales, "get_settings", lambda: ajustes)
    monkeypatch.setattr(service, "get_engine", lambda _db: motor)
    monkeypatch.setattr(alertas, "get_engine", lambda _db: motor)
    monkeypatch.setattr(tarjetas_tareas, "get_engine", lambda _db: motor)
    monkeypatch.setattr(tarjetas_tareas.audit, "registrar", lambda *_: None)
    with entidad.en_entidad(entidad.Entidad(1)):
        yield
        # Antes de retirar los reemplazos: ningún hilo queda enviando
        _esperar_despachos()


def _filas(motor, sql: str, numero: int = 1, **params):
    with entidad.en_entidad(entidad.Entidad(numero)), motor.connect() as conn:
        return conn.execute(text(sql), params).all()


def _uno(motor, sql: str, **params):
    return _filas(motor, sql, **params)[0][0]


def _avisos(motor, clave: str, numero: int = 1):
    return _filas(
        motor,
        "SELECT IdEnvio, ClaveIdempotencia, Evento, Categoria, IdCliente, IdUsuario, "
        "Asunto, Texto, Estado FROM Notificaciones.Envio "
        "WHERE ClaveIdempotencia LIKE :clave ORDER BY IdEnvio",
        numero,
        clave=clave,
    )


def _intentos(motor, id_envio: int):
    return _filas(
        motor,
        "SELECT Canal, Resultado, DestinoEnmascarado FROM Notificaciones.Intento "
        "WHERE IdEnvio = :id ORDER BY IdIntento",
        id=id_envio,
    )


def _terminado(motor, clave: str, limite: float = 60):
    """Los avisos de la clave, cuando el despacho automático los cerró."""
    fin = monotonic() + limite
    while True:
        filas = _avisos(motor, clave)
        if filas and all(f.Estado not in ("Pendiente", "EnCurso") for f in filas):
            return filas
        assert monotonic() < fin, f"sin entregar: {filas}"
        sleep(0.05)


def _transaccion(conn, cuenta: int, tipo: str, monto: int, codigo: str = "00") -> int:
    ahora = datetime(2026, 12, 28, 10, 15)
    return trx.insertar_transaccion(
        conn,
        {
            "numero_comprobante": f"CMP-{uuid4().hex[:12]}",
            "secuencial": "000001",
            "registro_unico": uuid4().hex[:12].upper(),
            "numero_autorizacion": "000001",
            "mti": "0200",
            "codigo_procesamiento": "000000",
            "stan": "000001",
            "rrn": "000000000001",
            "tipo_operacion": "Normal",
            "tipo_transaccion": tipo,
            "id_cuenta": cuenta,
            "id_cuenta_destino": None,
            "id_canal": 1,
            "id_agencia": "001",
            "id_jornada": None,
            "id_relacionada": None,
            "monto": monto,
            "codigo_pais": "ECU",
            "codigo_respuesta": codigo,
            "ip": "192.0.2.10",
            "estado": "Completada" if codigo == "00" else "Rechazada",
            "creado_por": 1,
            "id_fecha_contable": 1,
            "fecha_hora": ahora,
        },
    )


def _deposito(conn, cliente: int = 11, monto: int = 50) -> int:
    cuenta = _CUENTA[cliente]
    tx = _transaccion(conn, cuenta, "Deposito", monto)
    return trx.aplicar_movimiento_cuenta(conn, tx, cuenta, "C", None, Decimal(monto), 1)


def _dice_la_hora_de_ecuador(texto: str) -> bool:
    """Empieza con la fecha y hora de hace un momento en Ecuador, no en UTC."""
    hallado = re.match(r"El (\d\d/\d\d/\d{4} a las \d\d:\d\d) se ", texto)
    assert hallado, texto
    dicha = datetime.strptime(hallado[1], "%d/%m/%Y a las %H:%M")
    ahora = datetime.now(ZoneInfo("America/Guayaquil")).replace(tzinfo=None)
    return abs(ahora - dicha) < timedelta(minutes=5)


def _saldo(motor, cliente: int = 11):
    return _uno(
        motor, "SELECT Saldo FROM Cuentas.Cuenta WHERE IdCuenta=:c", c=_CUENTA[cliente]
    )


def test_el_deposito_confirmado_avisa_solo_en_menos_de_un_minuto(motor):
    saldo = _saldo(motor)
    with motor.begin() as conn:
        id_movimiento = _deposito(conn)
    confirmado = monotonic()
    (aviso,) = _terminado(motor, f"MOV:{id_movimiento}")
    demora = monotonic() - confirmado
    print(f"\nTIEMPO confirmacion-entrega: {demora:.3f} s")
    assert demora < 60
    assert _saldo(motor) == saldo + 50
    assert (aviso.Estado, aviso.Categoria, aviso.IdCliente) == (
        "Entregado",
        "OPERACION",
        11,
    )
    assert aviso.Texto.startswith("Transacción exitosa. Depósito: se acreditó $50.00 ")
    assert "terminada en 1111" in aviso.Texto
    assert "4010000000001111" not in aviso.Texto
    assert [i.Resultado for i in _intentos(motor, aviso.IdEnvio)] == ["Entregado"] * 2


def test_si_se_revierte_no_hay_aviso_ni_envio(motor):
    saldo = _saldo(motor)
    intentos = "SELECT COUNT(*) FROM Notificaciones.Intento"
    antes = _uno(motor, intentos)
    with motor.connect() as conn:
        id_movimiento = _deposito(conn)
        conn.rollback()
    _esperar_despachos()
    assert not _avisos(motor, f"MOV:{id_movimiento}")
    assert _uno(motor, intentos) == antes and _saldo(motor) == saldo


def test_reprocesar_no_vuelve_a_enviar(motor):
    with motor.begin() as conn:
        id_movimiento = _deposito(conn)
    (aviso,) = _terminado(motor, f"MOV:{id_movimiento}")
    enviados = _intentos(motor, aviso.IdEnvio)
    service.despachar(entidad.Entidad(1), aviso.IdEnvio)
    service.ejecutar()
    assert _intentos(motor, aviso.IdEnvio) == enviados
    with pytest.raises(DBAPIError), motor.begin() as conn:
        eventos.movimiento(conn, id_movimiento)
    assert len(_avisos(motor, f"MOV:{id_movimiento}")) == 1


def test_un_interbloqueo_al_componer_el_aviso_no_deja_un_aviso_falso(motor):
    """La otra sesión edita la cooperativa y después pide la cuenta del depósito."""
    saldo, avisos = _saldo(motor), "SELECT COUNT(*) FROM Notificaciones.Envio"
    antes = _uno(motor, avisos)
    with motor.connect() as otra, ThreadPoolExecutor(1) as hilo:
        otra.exec_driver_sql(
            "UPDATE Organizacion.Entidad SET RazonSocial = RazonSocial WHERE IdEntidad = 1"
        )

        def depositar() -> None:
            with entidad.en_entidad(entidad.Entidad(1)), motor.begin() as conn:
                conn.exec_driver_sql("SET DEADLOCK_PRIORITY LOW")
                _deposito(conn)

        futuro = hilo.submit(depositar)
        sleep(1)
        assert not futuro.done()
        otra.exec_driver_sql(
            "UPDATE Cuentas.Cuenta SET Saldo = Saldo WHERE IdCuenta = 1"
        )
        with pytest.raises(DBAPIError, match="1205"):
            futuro.result(timeout=20)
        otra.rollback()
    assert _saldo(motor) == saldo and _uno(motor, avisos) == antes


def test_con_un_canal_caido_muchos_avisos_salen_en_menos_de_un_minuto(motor):
    with _canal_apagado(motor, "SMS"):
        inicio, claves = monotonic(), []
        for _ in range(60):
            with motor.begin() as conn:
                claves.append(f"MOV:{_deposito(conn)}")
        for clave in claves:
            (aviso,) = _terminado(motor, clave, 60 - (monotonic() - inicio))
            assert aviso.Estado == "Entregado"
        print(f"\nTIEMPO 60 avisos con SMS caido: {monotonic() - inicio:.1f} s")


def test_el_fallo_de_un_canal_lleva_la_traza_del_deposito(motor, caplog):
    caplog.handler.addFilter(_AgregarTraceId())
    traza = f"deposito-{uuid4().hex}"
    with _canal_apagado(motor, "SMS"):
        with en_traza(traza), motor.begin() as conn:
            clave = f"MOV:{_deposito(conn)}"
        (aviso,) = _terminado(motor, clave)
    donde = "FROM Notificaciones.EnvioComposicion WHERE IdEnvio = :id"
    assert _uno(motor, f"SELECT Traza {donde}", id=aviso.IdEnvio) == traza
    fallos = [
        r
        for r in caplog.records
        if f"NOT_INTENTO_FALLIDO envio={aviso.IdEnvio} canal=SMS" in r.getMessage()
    ]
    assert fallos and {r.__dict__["trace_id"] for r in fallos} == {traza}


def test_si_el_aviso_no_se_puede_guardar_el_saldo_no_cambia(motor):
    saldo = _saldo(motor)
    movimientos = "SELECT COUNT(*) FROM Cuentas.MovimientoTransaccion"
    antes = _uno(motor, movimientos)
    with motor.begin() as conn:
        conn.exec_driver_sql(
            "ALTER TABLE Notificaciones.Envio WITH NOCHECK "
            "ADD CONSTRAINT CK_Falla CHECK (1 = 0)"
        )
    try:
        with pytest.raises(DBAPIError, match="CK_Falla"), motor.begin() as conn:
            _deposito(conn)
    finally:
        with motor.begin() as conn:
            conn.exec_driver_sql(
                "ALTER TABLE Notificaciones.Envio DROP CONSTRAINT CK_Falla"
            )
    assert _saldo(motor) == saldo and _uno(motor, movimientos) == antes


def test_cada_entidad_ve_solo_sus_avisos(motor):
    with entidad.en_entidad(entidad.Entidad(2)), motor.begin() as conn:
        ajeno = _deposito(conn, 22)
    with motor.begin() as conn:
        propio = _deposito(conn)
    assert not _avisos(motor, f"MOV:{ajeno}")
    assert [f.IdCliente for f in _avisos(motor, f"MOV:{ajeno}", 2)] == [22]
    assert not _avisos(motor, f"MOV:{propio}", 2)


def test_transferencia_avisa_a_cada_titular_y_la_comision_aparte(motor):
    with motor.begin() as conn:
        tx = _transaccion(conn, 1, "Transferencia_Enviada", 20)
        debito = trx.aplicar_movimiento_cuenta(
            conn, tx, 1, "D", "Origen", Decimal(20), 1
        )
        credito = trx.aplicar_movimiento_cuenta(
            conn, tx, 2, "C", "Destino", Decimal(20), 1
        )
        cobro = _transaccion(conn, 1, "Cobro_Comision", 1)
        comision = trx.aplicar_movimiento_cuenta(
            conn, cobro, 1, "D", None, Decimal(1), 1
        )
    filas = [_terminado(motor, f"MOV:{m}")[0] for m in (debito, credito, comision)]
    assert [(f.IdCliente, f.Evento) for f in filas] == [
        (11, "MOVIMIENTO_DEBITO"),
        (13, "MOVIMIENTO_CREDITO"),
        (11, "MOVIMIENTO_DEBITO"),
    ]
    assert all(f.Texto.startswith("Transacción exitosa. ") for f in filas)
    assert "Cobro de comisión" in filas[2].Texto


def test_dos_cuentas_distintas_no_se_esperan(motor):
    with motor.connect() as uno:
        primero = _deposito(uno, 11)  # sin confirmar
        with motor.connect() as dos:
            dos.exec_driver_sql("SET LOCK_TIMEOUT 3000")
            segundo = _deposito(dos, 13)
            dos.commit()
        uno.commit()
    assert _terminado(motor, f"MOV:{primero}") and _terminado(motor, f"MOV:{segundo}")


def test_el_rechazo_registrado_avisa(motor):
    with motor.begin() as conn:
        tx = _transaccion(conn, 1, "Deposito", 30, "51")
        eventos.rechazo(conn, tx)
    (aviso,) = _terminado(motor, f"RECHAZO:{tx}")
    assert aviso.Categoria == "OPERACION" and "rechazó" in aviso.Texto
    assert "exitosa" not in aviso.Texto


def test_cambio_de_correo_avisa_al_nuevo_y_al_anterior(motor):
    anterior, nuevo = "uno@example.com", "cambiado@example.com"
    with motor.begin() as conn:
        conn.execute(
            text("UPDATE Clientes.Cliente SET Email=:e WHERE IdCliente=11"),
            {"e": nuevo},
        )
        clientes.insertar_historial_cliente(
            conn,
            id_cliente=11,
            tipo_operacion="U",
            campo="Email",
            modificado_por=1,
            direccion_ip="192.0.2.10",
            observaciones="prueba",
            valor_anterior=anterior,
            valor_nuevo=nuevo,
        )
        eventos.datos_cambiados(conn, 11, ["email"])
    ultimo = _uno(motor, "SELECT MAX(IdHistorial) FROM Clientes.ClientesHis")
    filas = _terminado(motor, f"DATOS:{ultimo}%")
    assert [f.ClaveIdempotencia for f in filas] == [
        f"DATOS:{ultimo}",
        f"DATOS:{ultimo}:ANTERIOR",
    ]
    assert all(_dice_la_hora_de_ecuador(f.Texto) for f in filas)
    destinos = [
        {i.Canal: i.DestinoEnmascarado for i in _intentos(motor, f.IdEnvio)}
        for f in filas
    ]
    assert destinos[0]["CORREO"].startswith("c") and set(destinos[0]) == {
        "SMS",
        "CORREO",
    }
    assert destinos[1]["CORREO"].startswith("u") and set(destinos[1]) == {
        "CORREO",
        "APP",
    }
    # Ni en el aviso ni en los intentos queda un correo en claro
    guardado = str(filas) + str([_intentos(motor, f.IdEnvio) for f in filas])
    assert anterior not in guardado and nuevo not in guardado
    assert not re.search(r"0991234567", guardado)
    with pytest.raises(DBAPIError, match="no se modifica"), motor.begin() as conn:
        conn.exec_driver_sql("DELETE Notificaciones.EnvioContactoAnterior")
    # La otra entidad no ve a qué apunta
    assert not _filas(motor, "SELECT * FROM Notificaciones.EnvioContactoAnterior", 2)


def test_pin_y_autorizados_avisan_al_titular(motor):
    with motor.begin() as conn:
        conn.exec_driver_sql(
            "INSERT Tarjeta.Tarjeta VALUES "
            "(9, 11, '411111******4444', 'Debito', 'Activa', '2030-01-01'); "
            "INSERT Tarjeta.TarjetaHis (IdTarjeta, TipoEvento) VALUES (9, 'CambioPin'); "
            "INSERT Cuentas.CuentaAutorizado VALUES (7, 1);"
        )
        eventos.pin_cambiado(conn, 9)
        eventos.autorizado(conn, 11, 7, alta=True)
        eventos.autorizado(conn, 11, 7, alta=False)
    (pin,) = _terminado(motor, "PIN_HIS:%")
    assert pin.Categoria == "SEGURIDAD" and "terminada en 4444" in pin.Texto
    filas = _terminado(motor, "AUT:7:%")
    assert [f.ClaveIdempotencia for f in filas] == ["AUT:7:ALTA", "AUT:7:FIN"]
    assert all("terminada en 1111" in f.Texto for f in filas)
    assert all(_dice_la_hora_de_ecuador(f.Texto) for f in (pin, *filas))


@pytest.fixture(scope="module")
def cupos(motor):
    """Tablas y funciones reales de cupos; el producto permite $1,000 al día."""
    linea = "linea_base/cooperativa.sql"
    with motor.begin() as conn:
        conn.exec_driver_sql("CREATE SCHEMA Canal")
        for tabla in (
            "Canal.Canal",
            "Canal.CanalCupoClienteCustom",
            "Canal.CuposModHis",
            "ProductosFinancieros.TipoProducto",
            "ProductosFinancieros.ProductoCanalCupo",
        ):
            conn.exec_driver_sql(_tabla(tabla))
        conn.exec_driver_sql("""
            ALTER TABLE Canal.CuposModHis ADD
                SolicitadoPorCliente bit, DocumentoVerificado varchar(1);
            ALTER TABLE Transacciones.TipoTransaccion ADD Naturaleza char(1);
            ALTER TABLE Contabilidad.FechaContable ADD
                IdFechaContable int IDENTITY, HoraCorte time(0) DEFAULT '19:00';
            CREATE TABLE Auditoria.EventoPendiente(IdEvento uniqueidentifier,
                CodigoEvento varchar(50), Contenido nvarchar(max));
        """)
        conn.exec_driver_sql("""
            MERGE Contabilidad.FechaContable AS f
            USING (SELECT DATEADD(day, n, CONVERT(date, SYSUTCDATETIME())) AS Fecha
                   FROM (VALUES (-1), (0), (1), (2)) AS d(n)) AS d ON d.Fecha = f.Fecha
            WHEN MATCHED THEN UPDATE SET EsDiaContable = 1, HoraCorte = '19:00'
            WHEN NOT MATCHED THEN INSERT (Fecha, EsDiaContable) VALUES (d.Fecha, 1);
            INSERT Canal.Canal(CodigoCanal, NombreCanal, Descripcion)
                VALUES ('ATM', 'Cajero automático', 'ATM');
            INSERT ProductosFinancieros.ProductoCanalCupo(IdCanal, IdSubProducto,
                CupoDiarioMaximo, CupoMensualMaximo, MontoMaxTransaccion,
                MaxTransaccionesDia) VALUES (1, 1, 1000, 5000, 500, 20);
        """)
        for inicio in (
            "CREATE FUNCTION Contabilidad.fn_IdFechaContable",
            "CREATE   FUNCTION Canal.fn_CupoVigenteFecha",
        ):
            conn.exec_driver_sql(_bloque(linea, inicio, "\nGO"))


def _cambiar_cupo(motor, diario: int, vigencia: str | None = None, **opciones):
    pedido = CupoSolicitado.model_validate(
        {
            "cupoDiario": str(diario),
            "cupoMensual": "5000",
            "montoMaxTransaccion": "100",
            "maxTransaccionesDia": 20,
            "fechaVigencia": vigencia,
            "solicitadoPorCliente": True,
            "documentoVerificado": "C",
        }
    )
    with motor.connect() as conn:
        return cuentas.actualizar_cupo(conn, _CUENTA[11], 1, pedido, 1, **opciones)


def test_el_cambio_de_cupo_avisa_al_titular(motor, cupos, monkeypatch):
    def textos():
        return [f.Texto for f in _avisos(motor, "CUPO:%")]

    # Sin cupo propio regía el del producto
    _cambiar_cupo(motor, 300)
    (primero,) = _terminado(motor, "CUPO:%")
    assert (primero.Evento, primero.Categoria, primero.IdCliente) == (
        "CUPO_CAMBIADO",
        "SEGURIDAD",
        11,
    )
    assert _dice_la_hora_de_ecuador(primero.Texto)
    assert (
        "se cambiaron el límite por operación de $500.00 a $100.00 y el límite diario de "
        "$1,000.00 a $300.00 para Cajero automático en su cuenta terminada en 1111. Si no "
    ) in primero.Texto

    _cambiar_cupo(motor, 300)  # nada cambia
    assert len(textos()) == 1

    _cambiar_cupo(motor, 300, "2099-12-31")
    assert "se cambió la vigencia de los límites" in textos()[1]
    assert "Vigente hasta el 31/12/2099." in textos()[1]

    # Con una fecha ya vencida vuelve a regir el del producto
    assert _cambiar_cupo(motor, 300, "2020-01-01").origen == "Producto"
    assert "el límite diario de $300.00 a $1,000.00" in textos()[2]
    assert "2020" not in textos()[2]

    # El propio está vencido: lo anterior es el del producto, no los $300 guardados
    _cambiar_cupo(motor, 400)
    assert "el límite diario de $1,000.00 a $400.00" in textos()[3]

    with pytest.raises(HTTPException):
        _cambiar_cupo(motor, 500, agencia="002")

    def caido(*_):
        raise RuntimeError("sin aviso")

    with monkeypatch.context() as cambios:
        cambios.setattr(service, "encolar_nuevo", caido)
        with pytest.raises(RuntimeError, match="sin aviso"):
            _cambiar_cupo(motor, 500)
    diario = "SELECT CupoDiario FROM Canal.CanalCupoClienteCustom"
    assert _uno(motor, diario) == 400 and len(textos()) == 4
    # Un cambio sin aviso conserva su historial y su auditoría
    assert _uno(motor, "SELECT COUNT(*) FROM Canal.CuposModHis") == 5
    assert _uno(motor, "SELECT COUNT(*) FROM Auditoria.EventoPendiente") == 5


def test_documento_y_tarjeta_vencidos_no_se_duplican(motor, monkeypatch):
    hoy = date(2026, 12, 28)
    monkeypatch.setattr(tarjetas_tareas.ciclo, "hoy", lambda: hoy)
    with motor.begin() as conn:
        conn.exec_driver_sql(
            "INSERT Catalogo.TipoDocumentoIdentidad VALUES ('C', N'Cédula', 'Avisar'); "
            "INSERT Clientes.ClienteDocumento VALUES "
            "(5, 13, 'C', 0, '2026-12-01', 'REGISTRADO'); "
            "INSERT Tarjeta.Tarjeta VALUES "
            "(10, 13, '411111******5555', 'Debito', 'Activa', '2026-12-01');"
        )
    cambios = []
    for _ in range(2):
        with motor.begin() as conn:
            documentos = clientes_tareas._documentos(conn, hoy)
        cambios.append(
            (
                documentos["CLI_DOCUMENTO_VENCIDO"].modificados,
                tarjetas_tareas.vencer().modificados,
            )
        )
    assert cambios == [(1, 1), (0, 0)]
    (documento,) = _terminado(motor, "DOC:5:%")
    (tarjeta,) = _terminado(motor, "TARVENCE:10")
    assert documento.Categoria == tarjeta.Categoria == "INFORMATIVO"


def test_la_alerta_llega_a_los_administradores_y_se_recupera(motor, monkeypatch):
    monkeypatch.setattr(alertas, "evaluar_alertas", lambda _c: alertas.Conteo())
    with motor.begin() as conn:
        conn.exec_driver_sql(
            "INSERT Auditoria.Alerta (IdAlerta, CodigoRegla, Estado) "
            "VALUES (3, 'R1', 'Nueva')"
        )

    # La base de avisos falla después de confirmadas las alertas
    def caido(_c):
        raise RuntimeError("sin cooperativa")

    with monkeypatch.context() as caida:
        caida.setattr(service, "remitente", caido)
        with pytest.raises(RuntimeError, match="sin cooperativa"):
            alertas.tarea_evaluar()
    assert _uno(motor, "SELECT COUNT(*) FROM Auditoria.Alerta") == 1
    assert not _avisos(motor, "ALERTA:%")
    alertas.tarea_evaluar()
    alertas.tarea_evaluar()
    (aviso,) = _terminado(motor, "ALERTA:%")
    assert (aviso.ClaveIdempotencia, aviso.IdUsuario, aviso.Categoria) == (
        "ALERTA:3:1",
        1,
        "SEGURIDAD",
    )
    assert "Intentos fallidos de acceso" in aviso.Texto
    assert "192.0.2" not in aviso.Texto


def test_la_alerta_llega_tambien_a_la_persona_afectada(motor, monkeypatch):
    monkeypatch.setattr(alertas, "evaluar_alertas", lambda _c: alertas.Conteo())
    with motor.begin() as conn:
        # La 21 ya la revisó el administrador; la 22 vigila lo que hizo el usuario
        conn.exec_driver_sql(
            "INSERT Auditoria.Alerta (IdAlerta, CodigoRegla, Estado) VALUES "
            "(21, 'R3', 'Revisada'), (22, 'R2', 'Revisada');"
            "INSERT Auditoria.Bitacora (AuditoriaID, CodigoEvento, UsuarioID, Resultado, "
            "FechaHoraUTC) VALUES "
            "(1, 'ACCESO_DENEGADO', 3, 'Fallido', '2026-12-29T14:00:00'), "
            "(2, 'ACCESO_DENEGADO', 3, 'Fallido', '2026-12-29T14:05:00'), "
            "(3, 'ACCESO_DENEGADO', NULL, 'Fallido', '2026-12-29T14:06:00'), "
            "(4, 'ACCESO_DENEGADO', 4, 'Exitoso', '2026-12-29T14:07:00'), "
            "(5, 'REVERSO', 3, 'Fallido', '2026-12-29T14:08:00');"
            "INSERT Auditoria.AlertaEvento (IdAlerta, AuditoriaID) VALUES "
            "(21, 1), (21, 2), (21, 3), (21, 4), (22, 5);"
        )
    alertas.tarea_evaluar()
    alertas.tarea_evaluar()
    (aviso,) = _terminado(motor, "SOSPECHA:%")
    assert (aviso.ClaveIdempotencia, aviso.IdUsuario, aviso.Categoria) == (
        "SOSPECHA:21:3",
        3,
        "SEGURIDAD",
    )
    assert "solicitudes rechazadas hechas con su cuenta: 2." in aviso.Texto
    assert "29/12/2026 a las 09:05" in aviso.Texto


def test_un_cambio_de_factor_y_un_acceso_inusual_dejan_evento_y_aviso(
    motor, monkeypatch
):
    ajustes = SimpleNamespace(workos_client_id="client_prueba")
    monkeypatch.setattr(eventos_proveedor, "get_settings", lambda: ajustes)
    monkeypatch.setattr(eventos_proveedor, "get_engine", lambda _db: motor)
    monkeypatch.setattr(avisos_personal, "get_engine", lambda _db: motor)
    monkeypatch.setattr(eventos_proveedor, "_desde", lambda _c, ahora: ahora)
    bitacora = []
    monkeypatch.setattr(
        eventos_proveedor.audit,
        "registrar_en_transaccion",
        lambda _c, evento: bitacora.append((evento.accion, evento.usuario)),
    )
    with motor.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE Organizacion.Usuarios SET KeyUsuario = 'user_CAJA' WHERE UsuarioID = 3"
        )
    crudos = [
        {
            "id": f"event_{n}",
            "event": nombre,
            "created_at": "2026-12-29T14:00:00.000Z",
            "data": {"user_id": llave},
        }
        for n, (nombre, llave) in enumerate(
            [
                ("authentication_factor.deleted", "user_CAJA"),
                ("authentication.radar_risk_detected", "user_CAJA"),
                # Los ids de WorkOS distinguen mayúsculas: no es la misma persona
                ("authentication_factor.deleted", "user_caja"),
            ]
        )
    ]
    monkeypatch.setattr(eventos_proveedor, "leer", lambda _d: iter(crudos))
    conteos = [eventos_proveedor.ejecutar() for _ in range(2)]
    assert [(c.modificados, c.errores) for c in conteos] == [(2, 0), (0, 0)]
    assert bitacora == [("SEG_AUTENTICACION_CAMBIADA", 3), ("SEG_ACCESO_INUSUAL", 3)]
    avisos = _terminado(motor, "SEG:1:%")
    assert [a.IdUsuario for a in avisos] == [3, 3]
    textos = " ".join(a.Texto for a in avisos)
    assert "Se quitó un método" in textos
    assert "acceso inusual" in textos
    assert _uno(motor, "SELECT COUNT(*) FROM Seguridad.EventoPersonal") == 2
    assert not _uno(
        motor, "SELECT COUNT(*) FROM Seguridad.EventoPersonal WHERE Avisado = 0"
    )


def test_la_tarea_del_proveedor_nace_inactiva(motor):
    sql = "SELECT Estado FROM Sistema.Tarea WHERE Codigo = 'SEG_EVENTOS_PROVEEDOR'"
    assert _uno(motor, sql) == "I"


def test_la_reversa_del_contacto_anterior_se_niega_con_datos(motor):
    assert _uno(motor, "SELECT COUNT(*) FROM Notificaciones.EnvioContactoAnterior")
    with pytest.raises(DBAPIError, match="avisos registrados"):
        _migrar(motor, _ANTERIOR, "down")
    predicados = (
        "SELECT COUNT(*) FROM sys.security_predicates WHERE target_object_id = "
        "OBJECT_ID(N'Notificaciones.EnvioContactoAnterior')"
    )
    assert _uno(motor, predicados) == 2
