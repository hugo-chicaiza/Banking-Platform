"""HTTP, PDFs reales, auditoría y aislamiento sobre SQL Server desechable."""

import json
import os
import re
from dataclasses import replace
from hashlib import sha256
from io import BytesIO

import pyodbc
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from app.core.api.middleware import TraceIdMiddleware
from app.core.database.db import cooperativa
from app.core.database.entidad import Entidad, en_entidad, instalar_contexto
from app.core.pdf.institucion import Institucion
from app.modules.parametros import personalizacion_api
from app.modules.transacciones import comprobantes
from app.modules.transacciones.router import router
from scripts.generar_aislamiento import politicas
from tests.integration import test_par_i07_migracion_sql as sql_local
from tests.sesion import simular_sesion, usuario_con_roles

pytestmark = pytest.mark.skipif(
    os.getenv("PAR_I07_SQL_LOCAL") != "1", reason="SQL aislado"
)
laboratorio = sql_local.laboratorio
_MIGRACIONES = sql_local.BACKEND / "migrations"
_SEGURIDAD = (
    _MIGRACIONES / "seguridad/202612291630_par_i07_evento_envio_simulado.up.sql"
)
_COOPERATIVA = (
    _MIGRACIONES / "cooperativa/202612291631_par_i07_comprobantes_verificables.up.sql"
)
_EVENTO_ENVIO = "TRX_COMPROBANTE_ENVIO_SIMULADO"


def test_migraciones_de_comprobantes_y_evento_repetibles(laboratorio):
    db = laboratorio
    db.execute("CREATE SCHEMA Auditoria")
    db.execute("""
        CREATE TABLE Auditoria.TipoEvento (
            CodigoEvento varchar(100) PRIMARY KEY, Modulo varchar(50) NOT NULL,
            Severidad varchar(12) NOT NULL, EnTransaccion bit NOT NULL,
            Estado char(1) NOT NULL DEFAULT 'A'
        );
    """)
    cambio = _SEGURIDAD.read_text(encoding="utf-8")
    db.execute(cambio)
    db.execute(cambio)
    assert [
        tuple(fila) for fila in db.execute("SELECT * FROM Auditoria.TipoEvento")
    ] == [(_EVENTO_ENVIO, "transacciones", "Sensible", True, "A")]


def _crear_tablas(db):
    db.execute(sql_local._sql("up"))
    for esquema in (
        "Auditoria",
        "Caja",
        "Contabilidad",
        "Cuentas",
        "Clientes",
        "Transacciones",
    ):
        db.execute(f"CREATE SCHEMA {esquema}")
    db.execute("""
        CREATE TABLE Auditoria.EventoPendiente
            (IdEvento uniqueidentifier, CodigoEvento varchar(100), Contenido nvarchar(max));
        CREATE TABLE Caja.JornadasCaja (IdJornadaCaja int PRIMARY KEY, IdAgencia char(3), IdUsuario int);
        CREATE TABLE Contabilidad.FechaContable (IdFechaContable int PRIMARY KEY, Fecha date);
        CREATE TABLE Cuentas.Cuenta (IdCuenta int PRIMARY KEY, NumeroCuenta varchar(30));
        CREATE TABLE Cuentas.MovimientoTransaccion
            (IdMovimiento bigint IDENTITY, IdTransaccion bigint, IdCuenta int,
             RolCuenta varchar(20), TipoMovimiento char(1),
             Monto decimal(18,2), SaldoAnterior decimal(18,2), SaldoPosterior decimal(18,2));
        CREATE TABLE Clientes.Cliente (IdCliente int PRIMARY KEY, RazonSocial nvarchar(100),
            Nombres nvarchar(50), Apellidos nvarchar(50));
        CREATE TABLE Transacciones.Transaccion
            (IdEntidad smallint NOT NULL, IdTransaccion bigint PRIMARY KEY, NumeroComprobante varchar(30),
             TipoTransaccion varchar(30), TipoOperacion varchar(10), IdTransaccionRelacionada bigint NULL,
             Monto decimal(18,2), FechaHoraSistema datetime2, IdFechaContable int,
             IdCuenta int, IdJornadaCaja int, CreadoPor int, IdAgencia char(3), Estado varchar(15),
             IdTarjeta int NULL, IdCuentaDestino int NULL);
        CREATE TABLE Transacciones.TransaccionPersona
            (IdTransaccion bigint PRIMARY KEY, Rol varchar(12), IdCliente int, Nombre nvarchar(150),
             DocumentoVerificado bit);
        CREATE TABLE Transacciones.TransaccionComision
            (IdTransaccion bigint, IdTransaccionCobro bigint, MontoAplicado decimal(18,2));
        INSERT Caja.JornadasCaja VALUES (1,'001',7),(2,'001',8),(3,'002',7);
        INSERT Contabilidad.FechaContable VALUES (1,'20261229');
        INSERT Cuentas.Cuenta VALUES (1,'987654321234');
        INSERT Transacciones.Transaccion VALUES
            (41,1,'REC-001','Deposito','Normal',NULL,100,'20261229',1,1,1,7,'001','Completada',NULL,NULL),
            (42,2,'REC-002','Deposito','Normal',NULL,80,'20261229',1,1,1,7,'001','Completada',NULL,NULL),
            (41,3,'REC-003','Deposito','Normal',NULL,60,'20261229',1,1,2,8,'001','Completada',NULL,NULL);
    """)
    e707 = _MIGRACIONES / "cooperativa/202611301900_comprobante_impresion.up.sql"
    db.execute(e707.read_text(encoding="utf-8"))
    db.execute("""
        ALTER TABLE Transacciones.ComprobanteImpresion ADD IdEntidad smallint NOT NULL
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad')));
    """)
    politicas_sql = politicas(
        [
            {
                "esquema": "Transacciones",
                "tabla": nombre,
                "grupo": "Propia",
                "tipo": "smallint",
            }
            for nombre in ("Transaccion", "ComprobanteImpresion")
        ]
    )
    db.execute(politicas_sql["10_politica_Transacciones.up.sql"])
    cambio = _COOPERATIVA.read_text(encoding="utf-8")
    with pytest.raises(pyodbc.Error, match="57986"):
        db.execute(cambio)
    db.execute(politicas_sql["activar_Transacciones.sql"])
    db.execute(cambio)
    db.execute(cambio)


def _extraer_codigo(pdf: bytes) -> tuple[str, str]:
    texto = PdfReader(BytesIO(pdf)).pages[0].extract_text()
    codigo = re.search(r"Código de verificación\s+([A-F0-9]{32})", texto)
    assert codigo is not None
    return codigo.group(1), texto


def test_comprobante_real_valido_alterado_simulacion_y_dos_entidades(
    laboratorio, monkeypatch
):
    db = laboratorio
    _crear_tablas(db)
    nombre_base = db.execute("SELECT DB_NAME()").fetchval()
    clave = os.environ["PAR_I07_SQL_PASSWORD"].replace("}", "}}")
    cadena = (
        "DRIVER={ODBC Driver 18 for SQL Server};SERVER=127.0.0.1,11435;"
        f"DATABASE={nombre_base};UID=sa;PWD={{{clave}}};Encrypt=yes;TrustServerCertificate=yes;"
    )
    engine = create_engine(
        "mssql+pyodbc://",
        creator=lambda: pyodbc.connect(cadena, timeout=8),
        hide_parameters=True,
        poolclass=NullPool,
    )
    instalar_contexto(engine)
    app = FastAPI()
    app.include_router(router)
    app.include_router(personalizacion_api.router)
    _organizacion = Entidad(41, "org_sintetica_a")

    @app.middleware("http")
    async def contexto(request, call_next):
        with en_entidad(_organizacion):
            return await call_next(request)

    def conexion():
        with engine.connect() as conn:
            yield conn

    app.dependency_overrides[cooperativa] = conexion
    app.add_middleware(TraceIdMiddleware)
    monkeypatch.setattr(
        comprobantes, "institucion_actual", lambda _: Institucion("Lab")
    )
    monkeypatch.setattr(comprobantes, "_nombre_cajero", lambda *_: "Operador QA")
    admin = usuario_con_roles("ADMIN")
    cajero = replace(usuario_con_roles("CAJERO"), id_interno=7)
    diseno = "/personalizacion/comprobantes/ventanilla"
    verificar = "/transacciones/comprobantes/verificar"
    emitir_a = "/transacciones/1/comprobante"
    simular_a = emitir_a + "/envio-simulado"
    formato_a = {
        "titulo": "<b>Ventanilla {{ 2 + 3 }}</b>",
        "pie": "<script>A</script>",
        "formato": "COMPACTO",
    }

    try:
        with TestClient(app) as cliente:
            simular_sesion(app, cajero)
            assert cliente.put(diseno, json=formato_a).status_code == 403
            simular_sesion(app, admin)
            assert cliente.put(diseno, json=formato_a).json() == formato_a
            simular_sesion(app, cajero)
            sin_copia = cliente.post(simular_a)
            assert sin_copia.status_code == 404
            assert sin_copia.json()["traceId"] == sin_copia.headers["X-Request-Id"]
            original = cliente.get(emitir_a)
            assert original.status_code == 200
            codigo, texto = _extraer_codigo(original.content)
            assert formato_a["titulo"] in " ".join(texto.split())
            assert formato_a["pie"] in texto
            payload = {
                "codigo": codigo.lower(),
                "sha256": sha256(original.content).hexdigest(),
            }
            consulta = cliente.post(verificar, json=payload)
            assert consulta.json() == {"valido": True}
            assert consulta.headers["Cache-Control"] == "no-store"
            alterado = sha256(original.content + b"\n% modificado").hexdigest()
            assert cliente.post(
                verificar, json={**payload, "sha256": alterado}
            ).json() == {"valido": False}
            assert cliente.post(
                verificar, json={**payload, "codigo": "0" * 32}
            ).json() == {"valido": False}
            assert cliente.post(
                verificar, json={**payload, "idEntidad": 41}
            ).status_code in (400, 422)
            copia = cliente.get(emitir_a)
            nuevo_codigo, _ = _extraer_codigo(copia.content)
            assert nuevo_codigo != codigo
            assert cliente.post(verificar, json=payload).json() == {"valido": True}
            enviado = cliente.post(simular_a)
            assert enviado.json() == {"estado": "SIMULADO"}
            assert (
                cliente.post("/transacciones/3/comprobante/envio-simulado").status_code
                == 404
            )
            simular_sesion(app, replace(cajero, id_agencia="002"))
            assert cliente.post(verificar, json=payload).json() == {"valido": False}
            assert cliente.post(simular_a).status_code == 404
            simular_sesion(app, replace(cajero, id_interno=8))
            assert cliente.post(simular_a).status_code == 404
            simular_sesion(app, replace(cajero, permisos=()))
            assert cliente.post(verificar, json=payload).status_code == 403
            assert cliente.post(simular_a).status_code == 403

            _organizacion = Entidad(42, "org_sintetica_b")
            simular_sesion(app, admin)
            assert cliente.get(diseno).json()["titulo"] == "Comprobante de ventanilla"
            assert (
                cliente.put(
                    diseno, json={**formato_a, "titulo": "Comprobante B"}
                ).status_code
                == 200
            )
            simular_sesion(app, cajero)
            assert cliente.post(verificar, json=payload).json() == {"valido": False}
            assert cliente.get(emitir_a).status_code == 404
            assert cliente.post(simular_a).status_code == 404
            respuesta_b = cliente.get("/transacciones/2/comprobante")
            codigo_b, texto_b = _extraer_codigo(respuesta_b.content)
            assert "Comprobante B" in texto_b and formato_a["titulo"] not in texto_b
            assert cliente.post(
                verificar,
                json={
                    "codigo": codigo_b,
                    "sha256": sha256(respuesta_b.content).hexdigest(),
                },
            ).json() == {"valido": True}
    finally:
        engine.dispose()

    sql_local._entidad(db, 41)
    impresiones = db.execute("""
        SELECT IdImpresion, CodigoVerificacion, HashVerificacion
        FROM Transacciones.ComprobanteImpresion ORDER BY IdImpresion
    """).fetchall()
    assert len(impresiones) == 2
    assert impresiones[0].CodigoVerificacion == codigo
    assert impresiones[0].HashVerificacion == sha256(original.content).digest()
    assert impresiones[1].HashVerificacion == sha256(copia.content).digest()
    [contenido] = [
        fila[0]
        for fila in db.execute(
            "SELECT Contenido FROM Auditoria.EventoPendiente WHERE CodigoEvento = ?",
            _EVENTO_ENVIO,
        )
    ]
    evento = json.loads(contenido)
    assert evento["idObjetivo"] == str(impresiones[1].IdImpresion)
    assert evento["agencia"] == "001"
    assert evento["correlacion"] == enviado.headers["X-Request-Id"]
    assert evento["cambios"]["idTransaccion"] == 1
    assert codigo not in contenido and nuevo_codigo not in contenido
