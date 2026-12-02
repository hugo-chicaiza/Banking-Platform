"""E7-03 / E7-04 contra la exportación institucional local, con datos ficticios.

Cubre: depositante tercero y declaración de origen de fondos (E7-03 AC2), exceso del límite
de efectivo aceptado con aviso (E7-03 AC3), rollback de la activación de una cuenta
pendiente cuando falla la identificación, documento verificado del retiro (E7-04) y que la
auditoría no reciba el número de documento.
"""

import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from typing import cast
from uuid import uuid4

import pyodbc
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.pool import NullPool

from app.core.config.settings import get_settings
from app.core.database.db import cooperativa
from app.core.security.operador import resolver_id_interno
from app.modules.caja import service
from app.modules.caja.router import router
from app.modules.caja.schemas import DepositoVentanilla, RetiroVentanilla
from app.modules.transacciones.contabilidad_ventanilla import (
    DependenciasDeposito,
    DependenciasRetiro,
)
from tests.caja_contexto import usuario
from tests.e7_jornadas import jornada_nueva
from tests.sesion import simular_sesion

pytestmark = pytest.mark.skipif(
    os.getenv("E7_CAJ09_EXPORTACION_SQL") != "1",
    reason="Requiere la exportación institucional restaurada y la semilla CAJ-09.",
)

CAJERO = 7
CAJERO_SIN_EFECTIVO = 10  # usuario ficticio del laboratorio, solo para E7-04 AC3
CAJERO_DEPOSITO_PARALELO = 11  # usuario ficticio: depósito simultáneo a un retiro
DOCUMENTO_FICTICIO = "0999999999"
CONTEO = text("""
    SELECT (SELECT COUNT(*) FROM Transacciones.Transaccion),
           (SELECT COUNT(*) FROM Transacciones.TransaccionPersona),
           (SELECT COUNT(*) FROM Cuentas.MovimientoTransaccion),
           (SELECT COUNT(*) FROM Caja.MovimientosCaja),
           (SELECT COUNT(*) FROM Contabilidad.AsientoContable)
""")


def motor() -> Engine:
    def abrir():
        return pyodbc.connect(
            "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
            "DATABASE=CooperativaDB_E7_Actual_Lab;Trusted_Connection=yes;"
            "Encrypt=yes;TrustServerCertificate=yes;",
            timeout=5,
        )

    return create_engine("mssql+pyodbc://", creator=abrir, poolclass=NullPool)


def nueva_cuenta(conn: Connection, estado: str) -> int:
    numero = f"E7PER-{uuid4().hex[:12]}"
    conn.execute(
        text("""
            INSERT Cuentas.Cuenta (
                NumeroCuenta,IdCliente,IdAgencia,IdProducto,IdSubProducto,
                Estado,CreadoPor,MontoAperturaAplicado
            )
            SELECT :numero,IdCliente,IdAgencia,IdProducto,IdSubProducto,:estado,CreadoPor,20
            FROM Cuentas.Cuenta WHERE NumeroCuenta='E7LAB-CUENTA'
        """),
        {"numero": numero, "estado": estado},
    )
    return int(
        conn.scalar(
            text("SELECT IdCuenta FROM Cuentas.Cuenta WHERE NumeroCuenta=:n"),
            {"n": numero},
        )
    )


def test_persona_origen_fondos_exceso_y_documento_sql(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = motor()
    creados: dict[str, object] = {}
    try:
        with engine.begin() as conn:
            assert conn.scalar(
                text("SELECT CONVERT(int,SERVERPROPERTY('EngineEdition'))")
            ) not in (5, 8), "Solo SQL Server local"
            cuenta = nueva_cuenta(conn, "Activa")
            pendiente = nueva_cuenta(conn, "PendienteDeposito")
            titular = conn.scalar(
                text("SELECT IdCliente FROM Cuentas.Cuenta WHERE IdCuenta=:id"),
                {"id": cuenta},
            )
            tipo_titular, doc_titular = (
                str(valor).strip()
                for valor in conn.execute(
                    text(
                        "SELECT TipoDocumento, Identificacion FROM Clientes.Cliente "
                        "WHERE IdCliente=:id"
                    ),
                    {"id": titular},
                ).one()
            )
            jornada, caja = conn.execute(
                text(
                    "SELECT IdJornadaCaja, IdCajaFisica FROM Caja.JornadasCaja "
                    "WHERE IdUsuario=:u AND Estado='ABIERTA'"
                ),
                {"u": CAJERO},
            ).one()
            denominacion = conn.scalar(
                text("SELECT IdDenominacion FROM Catalogo.Denominacion WHERE Valor=10")
            )
            canal = conn.scalar(
                text("SELECT IdCanal FROM Canal.Canal WHERE CodigoCanal='VENT'")
            )
            if not conn.scalar(
                text(
                    "SELECT COUNT(*) FROM Catalogo.TipoDocumentoIdentidad WHERE Codigo='E7T'"
                )
            ):
                conn.execute(
                    text("""
                    INSERT Catalogo.TipoDocumentoIdentidad (
                        Codigo,Nombre,Algoritmo,PatronCaracteres,LongitudMinima,LongitudMaxima,
                        AplicaNatural,AplicaJuridico,RequierePais,RequiereVencimiento,
                        PermitePrincipal,AccionAlVencer
                    ) VALUES ('E7T',N'Documento ficticio E7','NINGUNO','DIGITOS',
                              10,10,1,0,0,0,0,'Avisar')
                    """)
                )
                creados["documento"] = True
            # Umbral bajo solo para la agencia del laboratorio; prevalece sobre el global.
            creados["umbral"] = conn.scalar(
                text("""
                INSERT Parametros.ParametroValor (IdParametro,IdAgencia,Valor,VigenciaDesde)
                OUTPUT inserted.IdParametroValor
                SELECT IdParametro,'001','50.00','20200101' FROM Parametros.Parametro
                WHERE Clave='CAJ_MONTO_ORIGEN_FONDOS'
                """)
            )
            creados["series"] = conn.scalar(
                text("""
                INSERT Parametros.ParametroValor (IdParametro,IdAgencia,Valor,VigenciaDesde)
                OUTPUT inserted.IdParametroValor
                SELECT IdParametro,'001','["10.00"]','20200101' FROM Parametros.Parametro
                WHERE Clave='CAJ_SERIES_DENOMINACIONES'
                """)
            )
            creados["limite"] = conn.scalar(
                text(
                    "SELECT LimiteEfectivoCaja FROM Caja.CajaFisica WHERE IdCajaFisica=:c"
                ),
                {"c": caja},
            )
            assert creados["umbral"] is not None, "Falta la migración 202612021200"

        monkeypatch.setenv("APP_ENV", "development")
        monkeypatch.setenv("CAJA_DEPOSITO_CANAL", str(canal))
        monkeypatch.setenv("CAJA_DEPOSITO_PAIS", "ECU")
        monkeypatch.setenv("CAJA_DEPOSITO_MOVIMIENTO", "DEPOSITO")
        monkeypatch.setenv("CAJA_DEPOSITO_PROCESAMIENTO", "210000")
        get_settings.cache_clear()

        def conexion() -> Iterator[Connection]:
            with engine.connect() as conn:
                yield conn

        app = FastAPI()
        app.include_router(router)
        simular_sesion(app, usuario("CAJERO"))
        app.dependency_overrides[cooperativa] = conexion
        app.dependency_overrides[resolver_id_interno] = lambda: CAJERO
        ruta = f"/caja/jornadas/{jornada}/depositos"

        def deposito(id_cuenta: int, monto: int, **extra: object) -> dict:
            return {
                "idCuenta": id_cuenta,
                "monto": f"{monto}.00",
                "registroUnico": uuid4().hex[:12].upper(),
                "desglose": [{"idDenominacion": denominacion, "cantidad": monto // 10}],
                **extra,
            }

        tercero = {
            "rol": "Tercero",
            "tipoDocumento": "E7T",
            "numeroDocumento": DOCUMENTO_FICTICIO,
            "nombre": "Persona Ficticia E7",
        }
        with TestClient(app) as cliente:
            # Sobre el umbral sin identificar: rechazo registrado, sin movimientos.
            with engine.connect() as conn:
                antes = tuple(conn.execute(CONTEO).one())
            r = cliente.post(ruta, json=deposito(cuenta, 60))
            assert r.status_code == 422 and r.json()["code"] == "DEPOSITANTE_REQUERIDO"
            r = cliente.post(ruta, json=deposito(cuenta, 60, depositante=tercero))
            assert r.status_code == 422, r.text
            assert r.json()["code"] == "DECLARACION_ORIGEN_FONDOS_REQUERIDA"
            r = cliente.post(
                ruta,
                json=deposito(
                    cuenta, 40, depositante={"rol": "Titular", "idCliente": titular + 1}
                ),
            )
            assert r.json()["code"] == "DEPOSITANTE_NO_ES_TITULAR"
            with engine.connect() as conn:
                despues = tuple(conn.execute(CONTEO).one())
            assert despues == (antes[0] + 3, *antes[1:]), "Rechazos sin movimientos"

            # Cuenta pendiente: el rechazo no deja la cuenta activada.
            r = cliente.post(ruta, json=deposito(pendiente, 60))
            assert r.status_code == 422
            with engine.connect() as conn:
                assert (
                    conn.scalar(
                        text("SELECT Estado FROM Cuentas.Cuenta WHERE IdCuenta=:id"),
                        {"id": pendiente},
                    )
                    == "PendienteDeposito"
                )

            # Tercero con declaración: se acepta y guarda la persona en el mismo commit.
            cuerpo = deposito(
                cuenta,
                60,
                depositante=tercero,
                declaracionOrigenFondos="Venta ficticia de bienes",
            )
            r = cliente.post(ruta, json=cuerpo)
            assert r.status_code == 201, r.text
            id_tx = r.json()["idTransaccion"]
            assert "excedenteLimiteEfectivo" not in r.json()
            # CAJ_SERIES_DENOMINACIONES: el billete de 10 exige registrar su serie.
            assert r.json()["denominacionesConSerie"] == [denominacion]
            repetido = cliente.post(ruta, json=cuerpo)
            assert repetido.status_code == 200
            assert repetido.headers["Idempotent-Replay"] == "true"
            with engine.connect() as conn:
                fila = (
                    conn.execute(
                        text("""
                        SELECT Rol,IdCliente,CodigoTipoDocumento,NumeroDocumento,Nombre,
                               DocumentoVerificado,DeclaraOrigenFondos
                        FROM Transacciones.TransaccionPersona WHERE IdTransaccion=:id
                        """),
                        {"id": id_tx},
                    )
                    .mappings()
                    .one()
                )
                assert dict(fila) == {
                    "Rol": "Tercero",
                    "IdCliente": None,
                    "CodigoTipoDocumento": "E7T",
                    "NumeroDocumento": DOCUMENTO_FICTICIO,
                    "Nombre": "Persona Ficticia E7",
                    "DocumentoVerificado": True,
                    "DeclaraOrigenFondos": "Venta ficticia de bienes",
                }
                assert tuple(conn.execute(CONTEO).one()) == (
                    despues[0] + 2,  # rechazo de la pendiente + depósito
                    despues[1] + 1,
                    despues[2] + 1,
                    despues[3] + 1,
                    despues[4] + 1,
                )
                auditoria = conn.scalar(
                    text("""
                    SELECT TOP (1) Contenido FROM Auditoria.EventoPendiente
                    WHERE Contenido LIKE :registro ORDER BY IdEvento DESC
                    """),
                    {"registro": f"%{id_tx}%"},
                )
                assert auditoria is not None
                assert DOCUMENTO_FICTICIO not in auditoria
                assert "Persona Ficticia" not in auditoria

            # Exceso del límite de efectivo: se acepta y el comprobante pide devolver.
            with engine.begin() as conn:
                saldo = service.saldo_esperado(service._totales(conn, jornada))
                conn.execute(
                    text(
                        "UPDATE Caja.CajaFisica SET LimiteEfectivoCaja=:l "
                        "WHERE IdCajaFisica=:c"
                    ),
                    {"l": saldo + 10, "c": caja},
                )
            r = cliente.post(ruta, json=deposito(cuenta, 30))
            assert r.status_code == 201, r.text
            assert Decimal(r.json()["excedenteLimiteEfectivo"]) == Decimal("20.00")

        if os.getenv("E7_CAJ11_EXPORTACION_SQL") != "1":
            return
        adaptador = DependenciasRetiro(int(canal), "ECU", "RETIRO", "010000")

        def retirar(
            tipo_doc: str | None,
            numero_doc: str | None,
            monto: int = 10,
            cajero: int = CAJERO,
            id_jornada: int = jornada,
            clave: str | None = None,
            presentante: int = titular,
        ) -> object:
            intento = RetiroVentanilla.model_validate(
                {
                    "idCuenta": cuenta,
                    "idClientePresentante": presentante,
                    "tipoDocumentoVerificado": tipo_doc,
                    "numeroDocumentoVerificado": numero_doc,
                    "monto": f"{monto}.00",
                    "registroUnico": clave or uuid4().hex[:12].upper(),
                    "desglose": [
                        {"idDenominacion": denominacion, "cantidad": monto // 10}
                    ],
                }
            )
            with engine.connect() as conn:
                return service.operacion_ventanilla(
                    conn,
                    usuario("CAJERO"),
                    cajero,
                    id_jornada,
                    intento,
                    "127.0.0.1",
                    adaptador,
                    "Retiro",
                )

        def rechazo_retiro(codigo: str, *args: object, **kwargs: object) -> None:
            with pytest.raises(HTTPException) as error:
                retirar(*args, **kwargs)  # type: ignore[arg-type]
            assert cast(dict[str, str], error.value.detail)["code"] == codigo

        def persona_de(id_transaccion: int) -> tuple:
            with engine.connect() as conn:
                return tuple(
                    conn.execute(
                        text("""
                        SELECT Rol,IdCliente,CodigoTipoDocumento,NumeroDocumento,
                               DocumentoVerificado
                        FROM Transacciones.TransaccionPersona WHERE IdTransaccion=:id
                        """),
                        {"id": id_transaccion},
                    ).one()
                )

        rechazo_retiro("DOCUMENTO_NO_VERIFICADO", None, doc_titular)
        rechazo_retiro("DOCUMENTO_NO_VERIFICADO", tipo_titular, None)
        rechazo_retiro("DOCUMENTO_NO_COINCIDE", "E7T", doc_titular)
        rechazo_retiro("DOCUMENTO_NO_COINCIDE", tipo_titular, "0000000001")
        comprobante, repeticion = retirar(tipo_titular, doc_titular)  # type: ignore[misc]
        assert not repeticion
        assert persona_de(comprobante.id_transaccion) == (
            "Titular",
            titular,
            tipo_titular,
            None,
            True,
        )

        # E7-04 / E6-01: retira un autorizado vigente con SU documento, no el del titular.
        doc_autorizado = f"E7A{uuid4().hex[:7].upper()}"
        with engine.begin() as conn:
            autorizado = conn.scalar(
                text("""
                INSERT Clientes.Cliente
                    (Identificacion,TipoDocumento,TipoCliente,Nombres,Apellidos,
                     Genero,EstadoCivil,FechaNacimiento,TelefonoCelular,ConsentimientoDatos,
                     FechaConsentimiento,CreadoPor,Estado)
                OUTPUT inserted.IdCliente
                VALUES (:doc,'E7T','Natural','Autorizado','Ficticio E7','F','Soltero','19900101',
                        '0000000000',1,SYSUTCDATETIME(),7,'Activo')
                """),
                {"doc": doc_autorizado},
            )
            ajeno = conn.scalar(
                text("""
                INSERT Clientes.Cliente
                    (Identificacion,TipoDocumento,TipoCliente,Nombres,Apellidos,
                     Genero,EstadoCivil,FechaNacimiento,TelefonoCelular,ConsentimientoDatos,
                     FechaConsentimiento,CreadoPor,Estado)
                OUTPUT inserted.IdCliente
                VALUES (:doc,'E7T','Natural','Tercero','Ficticio E7','F','Soltero','19900101',
                        '0000000000',1,SYSUTCDATETIME(),7,'Activo')
                """),
                {"doc": f"E7N{uuid4().hex[:7].upper()}"},
            )
            id_autorizacion = conn.scalar(
                text("""
                INSERT Cuentas.CuentaAutorizado
                    (IdCuenta,IdClienteAutorizado,Rol,FechaInicio,CreadoPor)
                OUTPUT inserted.IdCuentaAutorizado
                VALUES (:cuenta,:cliente,'Firmante',
                        DATEADD(day,-1,CONVERT(date,SYSDATETIMEOFFSET()
                            AT TIME ZONE 'SA Pacific Standard Time')),7)
                """),
                {"cuenta": cuenta, "cliente": autorizado},
            )
        rechazo_retiro(
            "PERSONA_NO_AUTORIZADA", "E7T", doc_autorizado, presentante=ajeno
        )
        rechazo_retiro(
            "DOCUMENTO_NO_COINCIDE", tipo_titular, doc_titular, presentante=autorizado
        )
        por_autorizado, _ = retirar(  # type: ignore[misc]
            "E7T", doc_autorizado.lower(), presentante=autorizado
        )
        assert persona_de(por_autorizado.id_transaccion) == (
            "Autorizado",
            autorizado,
            "E7T",
            None,
            True,
        )
        with engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE Cuentas.CuentaAutorizado SET RevocadoEn=SYSUTCDATETIME() "
                    "WHERE IdCuentaAutorizado=:id"
                ),
                {"id": id_autorizacion},
            )
        rechazo_retiro(
            "PERSONA_NO_AUTORIZADA", "E7T", doc_autorizado, presentante=autorizado
        )

        # E7-04 AC3: la cuenta tiene fondos, pero la ventanilla del segundo cajero no.
        # Jornada ficticia dedicada con dotación de 100: los rechazos no cambian su efectivo.
        with engine.begin() as conn:
            jornada_b = jornada_nueva(conn, CAJERO_SIN_EFECTIVO, Decimal(100))
            efectivo_b = service.saldo_esperado(service._totales(conn, jornada_b))
        retiro_b = int(efectivo_b // 10) * 10 + 50
        assert retiro_b <= 500, "Debe quedar dentro del cupo por transacción"
        with TestClient(app) as cliente:
            fondeo = cliente.post(
                ruta,
                json=deposito(
                    cuenta,
                    retiro_b + 50,
                    depositante={"rol": "Titular", "idCliente": titular},
                    declaracionOrigenFondos="Fondeo ficticio de laboratorio",
                ),
            )
            assert fondeo.status_code == 201, fondeo.text
        clave = uuid4().hex[:12].upper()
        with engine.connect() as conn:
            antes_b = tuple(conn.execute(CONTEO).one())
        with pytest.raises(HTTPException) as error:
            retirar(
                tipo_titular,
                doc_titular,
                retiro_b,
                CAJERO_SIN_EFECTIVO,
                jornada_b,
                clave,
            )
        assert error.value.status_code == 409
        assert (
            cast(dict[str, str], error.value.detail)["code"]
            == "EFECTIVO_INSUFICIENTE_EN_CAJA"
        )
        with engine.connect() as conn:
            assert tuple(conn.execute(CONTEO).one()) == (antes_b[0] + 1, *antes_b[1:])
            assert conn.execute(
                text(
                    "SELECT Estado, CodigoRespuesta FROM Transacciones.Transaccion "
                    "WHERE ClaveIdempotencia=:c"
                ),
                {"c": clave},
            ).one() == ("Rechazada", "05")

        # Depósito y retiro simultáneos sobre la misma cuenta desde jornadas distintas:
        # el núcleo bloquea cliente → cuenta en ambos, sin interbloqueo y sin perder saldo.
        with engine.begin() as conn:
            jornada_c = jornada_nueva(conn, CAJERO_DEPOSITO_PARALELO, Decimal(100))
            saldo_antes = conn.scalar(
                text("SELECT Saldo FROM Cuentas.Cuenta WHERE IdCuenta=:id"),
                {"id": cuenta},
            )
        deposito_c = DependenciasDeposito(int(canal), "ECU", "DEPOSITO", "210000")
        barrera = Barrier(2)

        def depositar_en_c():
            intento = DepositoVentanilla.model_validate(
                deposito(cuenta, 20) | {"registroUnico": uuid4().hex[:12].upper()}
            )
            barrera.wait(timeout=10)
            with engine.connect() as conn:
                return service.operacion_ventanilla(
                    conn,
                    usuario("CAJERO"),
                    CAJERO_DEPOSITO_PARALELO,
                    jornada_c,
                    intento,
                    "127.0.0.1",
                    deposito_c,
                    "Deposito",
                )

        def retirar_en_a():
            barrera.wait(timeout=10)
            return retirar(tipo_titular, doc_titular, 10)

        with ThreadPoolExecutor(max_workers=2) as ejecutores:
            futuros = [
                ejecutores.submit(depositar_en_c),
                ejecutores.submit(retirar_en_a),
            ]
            resultados = [f.result(timeout=30) for f in futuros]
        assert all(not repeticion for _, repeticion in resultados)
        with engine.connect() as conn:
            assert conn.scalar(
                text("SELECT Saldo FROM Cuentas.Cuenta WHERE IdCuenta=:id"),
                {"id": cuenta},
            ) == saldo_antes + 20 - 10 - sum(c.comision or 0 for c, _ in resultados)
    finally:
        with engine.begin() as conn:
            if "limite" in creados:
                conn.execute(
                    text(
                        "UPDATE Caja.CajaFisica SET LimiteEfectivoCaja=:l "
                        "WHERE IdCajaFisica=(SELECT IdCajaFisica FROM Caja.JornadasCaja "
                        "WHERE IdUsuario=:u AND Estado='ABIERTA')"
                    ),
                    {"l": creados["limite"], "u": CAJERO},
                )
            if creados.get("series") is not None:
                conn.execute(
                    text("DELETE Parametros.ParametroValor WHERE IdParametroValor=:id"),
                    {"id": creados["series"]},
                )
            if creados.get("umbral") is not None:
                conn.execute(
                    text("DELETE Parametros.ParametroValor WHERE IdParametroValor=:id"),
                    {"id": creados["umbral"]},
                )
        engine.dispose()
        get_settings.cache_clear()


HUELLA_SIN_EFECTOS = text("""
    SELECT (SELECT COUNT(*) FROM Transacciones.Transaccion),
           (SELECT COUNT(*) FROM Transacciones.TransaccionPersona),
           (SELECT COUNT(*) FROM Transacciones.ReintentoVentanilla),
           (SELECT COUNT(*) FROM Transacciones.RechazoVentanillaSinCuenta),
           (SELECT COUNT(*) FROM Cuentas.MovimientoTransaccion),
           (SELECT COUNT(*) FROM Caja.MovimientosCaja),
           (SELECT COUNT(*) FROM Contabilidad.AsientoContable),
           (SELECT COUNT(*) FROM Auditoria.EventoPendiente),
           (SELECT COALESCE(SUM(UltimoNumero), 0) FROM Transacciones.SecuenciaComprobante),
           (SELECT COALESCE(SUM(UltimoNumero), 0) FROM Transacciones.SecuenciaDiaria),
           (SELECT COUNT(*) FROM Cuentas.CuentaEvento)
""")


def test_prevalidacion_sin_efectos_sql(monkeypatch: pytest.MonkeyPatch) -> None:
    """E7-03: prevalidar no numera, no registra, no activa ni crea rechazos."""
    engine = motor()
    umbral = None
    try:
        with engine.begin() as conn:
            assert conn.scalar(
                text("SELECT CONVERT(int,SERVERPROPERTY('EngineEdition'))")
            ) not in (5, 8), "Solo SQL Server local"
            pendiente = nueva_cuenta(conn, "PendienteDeposito")
            titular = conn.scalar(
                text("SELECT IdCliente FROM Cuentas.Cuenta WHERE IdCuenta=:id"),
                {"id": pendiente},
            )
            jornada = conn.scalar(
                text(
                    "SELECT IdJornadaCaja FROM Caja.JornadasCaja "
                    "WHERE IdUsuario=:u AND Estado='ABIERTA'"
                ),
                {"u": CAJERO},
            )
            denominacion = conn.scalar(
                text("SELECT IdDenominacion FROM Catalogo.Denominacion WHERE Valor=10")
            )
            canal = conn.scalar(
                text("SELECT IdCanal FROM Canal.Canal WHERE CodigoCanal='VENT'")
            )
            umbral = conn.scalar(
                text("""
                INSERT Parametros.ParametroValor (IdParametro,IdAgencia,Valor,VigenciaDesde)
                OUTPUT inserted.IdParametroValor
                SELECT IdParametro,'001','50.00','20200101' FROM Parametros.Parametro
                WHERE Clave='CAJ_MONTO_ORIGEN_FONDOS'
                """)
            )
        monkeypatch.setenv("APP_ENV", "development")
        monkeypatch.setenv("CAJA_DEPOSITO_CANAL", str(canal))
        monkeypatch.setenv("CAJA_DEPOSITO_PAIS", "ECU")
        monkeypatch.setenv("CAJA_DEPOSITO_MOVIMIENTO", "DEPOSITO")
        monkeypatch.setenv("CAJA_DEPOSITO_PROCESAMIENTO", "210000")
        get_settings.cache_clear()

        def conexion() -> Iterator[Connection]:
            with engine.connect() as conn:
                yield conn

        app = FastAPI()
        app.include_router(router)
        simular_sesion(app, usuario("CAJERO"))
        app.dependency_overrides[cooperativa] = conexion
        app.dependency_overrides[resolver_id_interno] = lambda: CAJERO
        ruta = f"/caja/jornadas/{jornada}/operaciones/prevalidacion"
        base = {
            "tipo": "Deposito",
            "idCuenta": pendiente,
            "monto": "60.00",
            "desglose": [{"idDenominacion": denominacion, "cantidad": 6}],
        }
        with engine.connect() as conn:
            antes = tuple(conn.execute(HUELLA_SIN_EFECTOS).one())
        with TestClient(app) as cliente:
            falta = cliente.post(ruta, json=base)
            assert falta.status_code == 422, falta.text
            assert falta.json()["code"] == "DEPOSITANTE_REQUERIDO"
            bajo = cliente.post(
                ruta,
                json={
                    **base,
                    "monto": "10.00",
                    "desglose": [{"idDenominacion": denominacion, "cantidad": 1}],
                },
            )
            assert (
                bajo.status_code == 422 and bajo.json()["code"] == "MONTO_BAJO_APERTURA"
            )
            ok = cliente.post(
                ruta,
                json={
                    **base,
                    "depositante": {"rol": "Titular", "idCliente": titular},
                    "declaracionOrigenFondos": "Ahorros ficticios",
                },
            )
            assert ok.status_code == 200, ok.text
            assert ok.json()["activaCuenta"] is True
            assert ok.json()["requiereAutorizacion"] is False
        with engine.connect() as conn:
            assert tuple(conn.execute(HUELLA_SIN_EFECTOS).one()) == antes
            assert (
                conn.scalar(
                    text("SELECT Estado FROM Cuentas.Cuenta WHERE IdCuenta=:id"),
                    {"id": pendiente},
                )
                == "PendienteDeposito"
            )
    finally:
        if umbral is not None:
            with engine.begin() as conn:
                conn.execute(
                    text("DELETE Parametros.ParametroValor WHERE IdParametroValor=:id"),
                    {"id": umbral},
                )
        engine.dispose()
        get_settings.cache_clear()
