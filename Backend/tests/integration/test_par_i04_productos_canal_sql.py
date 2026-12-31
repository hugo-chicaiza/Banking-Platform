import os
from datetime import date

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.core.database.db import cooperativa
from app.core.database.entidad import Entidad, en_entidad
from app.modules.catalogos import horario_canal
from tests.integration.test_par_i02_oficiales_sql import motor_oficial  # noqa: F401
from tests.sesion import simular_sesion, usuario_con_roles

pytestmark = pytest.mark.skipif(
    os.getenv("PAR_I02_SQL_LOCAL") != "1", reason="Requiere SQL Server aislado."
)


def test_productos_por_canal_filtra_entidad_fecha_y_permiso(motor_oficial, monkeypatch):  # noqa: F811
    with motor_oficial.begin() as conn:
        conn.exec_driver_sql("CREATE SCHEMA Canal")
        conn.exec_driver_sql("CREATE SCHEMA ProductosFinancieros")
        conn.exec_driver_sql("""
            CREATE TABLE Canal.Canal(IdCanal int PRIMARY KEY, Estado char(1));
            CREATE TABLE ProductosFinancieros.Producto(
                IdEntidad smallint, IdProducto int, NombreProducto varchar(40),
                Estado char(1), TipoProducto varchar(12));
            CREATE TABLE ProductosFinancieros.SubProducto(
                IdEntidad smallint, IdSubProducto int, IdProducto int,
                NombreSubProducto varchar(40), Estado char(1));
            CREATE TABLE ProductosFinancieros.ProductoCanalCupo(
                IdEntidad smallint, IdSubProducto int, IdCanal int, EstadoCupo char(1),
                VigenciaDesde date, VigenciaHasta date);
            INSERT Canal.Canal VALUES (1,'A'),(2,'I');
            INSERT ProductosFinancieros.Producto VALUES
                (41,1,'Producto propio','A','Cuenta'),(42,1,'Producto ajeno','A','Tarjeta');
            INSERT ProductosFinancieros.SubProducto VALUES
                (41,10,1,'Ahorros','A'),(41,11,1,'Programado','A'),(42,10,1,'Debito','A');
            INSERT ProductosFinancieros.ProductoCanalCupo VALUES
                (41,10,1,'A','20261231','20261231'),(41,11,1,'A','20270101',NULL),
                (42,10,1,'I','20260101',NULL),(42,10,2,'A','20260101',NULL);
        """)

    monkeypatch.setattr(horario_canal, "hoy", lambda: date(2026, 12, 31))
    monkeypatch.setattr(horario_canal, "_TAMANO_PAGINA", 1)

    def cliente(id_entidad: int, rol: str) -> TestClient:
        app = FastAPI()
        app.include_router(horario_canal.router)
        simular_sesion(app, usuario_con_roles(rol))

        @app.middleware("http")
        async def fijar_entidad(request: Request, call_next):
            with en_entidad(Entidad(id_entidad)):
                return await call_next(request)

        def conexion():
            with motor_oficial.connect() as conn:
                yield conn

        app.dependency_overrides[cooperativa] = conexion
        return TestClient(app)

    ruta = "/canales/1/productos"
    with cliente(41, "CAJERO") as cajero:
        assert cajero.get(ruta).status_code == 403
    with cliente(41, "ADMIN") as propia:
        assert propia.get("/canales/2/productos").status_code == 404
        assert propia.get(ruta, params={"idEntidad": 42}).status_code == 400
        primera = propia.get(ruta)
        assert primera.status_code == 200, primera.text
        assert primera.headers["cache-control"] == "no-store"
        assert primera.json() == {
            "fecha": "2026-12-31",
            "subproductos": [
                {
                    "idSubProducto": 10,
                    "producto": "Producto propio",
                    "subproducto": "Ahorros",
                    "cupoVigente": True,
                }
            ],
            "siguiente": 10,
        }
        segunda = propia.get(ruta, params={"despues": 10}).json()
        assert segunda["subproductos"][0]["subproducto"] == "Programado"
        assert segunda["subproductos"][0]["cupoVigente"] is False
        assert segunda["siguiente"] is None
    with cliente(42, "ASESOR") as otra:
        filas = otra.get(ruta).json()["subproductos"]
        assert filas == [
            {
                "idSubProducto": 10,
                "producto": "Producto ajeno",
                "subproducto": "Debito",
                "cupoVigente": False,
            }
        ]


def test_operaciones_listadas_son_las_de_caja_para_el_canal(motor_oficial):  # noqa: F811
    with motor_oficial.begin() as conn:
        conn.exec_driver_sql("CREATE SCHEMA Canal")
        conn.exec_driver_sql("CREATE SCHEMA Transacciones")
        conn.exec_driver_sql("""
            CREATE TABLE Canal.Canal(IdCanal int PRIMARY KEY, Estado char(1));
            CREATE TABLE Transacciones.TipoTransaccion(
                CodigoTipo varchar(30) PRIMARY KEY, Nombre nvarchar(100));
            CREATE TABLE Transacciones.TipoTransaccionCanal(
                CodigoTipo varchar(30), IdCanal int, Permitido bit,
                PRIMARY KEY (CodigoTipo,IdCanal));
            INSERT Canal.Canal VALUES (1,'A'),(2,'A'),(3,'I');
            INSERT Transacciones.TipoTransaccion VALUES
                ('Deposito',N'Depósito'),('Retiro',N'Retiro'),('Pago',N'Pago');
            INSERT Transacciones.TipoTransaccionCanal VALUES
                ('Deposito',1,1),('Retiro',1,0),('Pago',2,1),('Retiro',3,1);
        """)

    app = FastAPI()
    app.include_router(horario_canal.router)
    simular_sesion(app, usuario_con_roles("ASESOR"))

    def conexion():
        with motor_oficial.connect() as conn:
            yield conn

    app.dependency_overrides[cooperativa] = conexion
    with en_entidad(Entidad(41)), TestClient(app) as http:
        assert http.get("/canales/3/operaciones").status_code == 404
        assert (
            http.get("/canales/1/operaciones", params={"idEntidad": 42}).status_code
            == 400
        )
        assert http.get("/canales/1/operaciones").json() == [
            {"codigo": "Deposito", "nombre": "Depósito", "permitido": True},
            {"codigo": "Retiro", "nombre": "Retiro", "permitido": False},
        ]
        assert http.get("/canales/2/operaciones").json() == [
            {"codigo": "Pago", "nombre": "Pago", "permitido": True}
        ]
