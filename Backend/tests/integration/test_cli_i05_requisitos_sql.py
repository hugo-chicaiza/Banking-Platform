"""CLI-I05 (#947): sin lo exigido no se activa la cuenta, salvo excepción vigente.

Usa la cooperativa ficticia y la base desechable del ensayo de PAR-I04. Solo SQL Server
local: PAR_I04_SQL_LOCAL=1 y PAR_I04_SQL_PASSWORD la activan.
"""

from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pyodbc
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.core.database import entidad
from app.core.database.db import cooperativa
from app.modules.clientes import excepcion_requisito as excepcion
from app.modules.clientes import requisitos_producto as requisitos
from app.modules.cuentas.service import activar_si_corresponde
from app.modules.parametros.service import hoy
from app.modules.productos import requisitos_api
from app.modules.productos.repository import eliminar_producto
from tests.integration.ventanilla_sql_lab import (
    Ventanilla,
    abrir,
    base_desechable,
    migrar,
    motor,
    requiere_sql,
    sembrar,
)
from tests.sesion import simular_sesion, usuario_con_roles

pytestmark = requiere_sql
MIGRACION = "202701021400_cli_i05_requisitos_producto"
MANEJADOR = excepcion.OPERACION_EXCEPCION.manejador


@pytest.fixture(scope="module")
def base() -> Iterator[str]:
    with base_desechable() as nombre:
        with closing(abrir(nombre, autocommit=True)) as conn:
            migrar(conn, "202701020900_par_i04_tipos_propios", "up")
            migrar(conn, "202701021000_par_i05_fecha_valor", "up")
            for sentido in ("up", "up", "down", "down", "up"):
                migrar(conn, MIGRACION, sentido)
        yield nombre


@pytest.fixture(scope="module")
def lab(base: str) -> Ventanilla:
    return sembrar(base)


@pytest.fixture(autouse=True)
def _aprobada(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(excepcion, "_participantes", lambda *_: (7, 8))
    entidad.fijar(entidad.Entidad(1))
    yield


def _admin(v: Ventanilla) -> TestClient:
    app = FastAPI()
    app.include_router(requisitos_api.router, prefix="/productos")

    def conexion() -> Iterator[Connection]:
        with v.motor.connect() as conn:
            yield conn

    app.dependency_overrides[cooperativa] = conexion
    simular_sesion(app, replace(usuario_con_roles("ADMIN"), id_interno=7))
    return TestClient(app)


def _estados(conn: Connection, v: Ventanilla, fecha: date) -> dict[str, str]:
    evaluados = requisitos.evaluar(conn, v.titular, v.subproducto, fecha)
    return {r.codigo: r.estado for r in evaluados}


def test_sin_lo_exigido_no_se_activa_salvo_excepcion_vigente(lab: Ventanilla) -> None:
    v, dia = lab, hoy()
    ruta = f"/productos/subproductos/{v.subproducto}/requisitos"
    admin = _admin(v)
    with v.motor.begin() as conn:
        conn.execute(
            text("""
                INSERT Catalogo.ClaseDocumentoCliente
                    (Codigo,Nombre,ObligatorioNatural,ObligatorioJuridico,Estado)
                SELECT Codigo,Codigo,0,0,Estado FROM (VALUES ('IDENTIDAD_ANVERSO','A'),
                    ('PASAPORTE_DATOS','A'),('RUC','A'),('RETIRADA','A')) v(Codigo,Estado)
                WHERE NOT EXISTS (SELECT 1 FROM Catalogo.ClaseDocumentoCliente c
                                  WHERE c.Codigo=v.Codigo)
            """)
        )
    leido = admin.get(ruta).json()
    assert leido["requisitos"] == []
    codigos = [
        *requisitos.FIJOS,
        *(
            f"DOCUMENTO:{c}"
            for c in ("IDENTIDAD_ANVERSO", "PASAPORTE_DATOS", "RUC", "RETIRADA")
        ),
    ]
    cuerpo: dict[str, Any] = {
        "requisitos": [{"codigo": c} for c in codigos],
        "huella": leido["huella"],
    }
    guardado = admin.put(ruta, json=cuerpo)
    assert guardado.status_code == 200, guardado.text
    assert admin.put(ruta, json=cuerpo).status_code == 409  # huella vieja
    assert admin.get(ruta).json()["huella"] == guardado.json()["huella"]

    with v.motor.begin() as conn:
        conn.execute(
            text(
                "UPDATE Catalogo.ClaseDocumentoCliente SET Estado='I' WHERE Codigo='RETIRADA'"
            )
        )
        # El titular se identifica con pasaporte y es persona natural
        estados = _estados(conn, v, dia)
        assert estados == {
            c: "Pendiente"
            for c in codigos
            if c not in ("DOCUMENTO:IDENTIDAD_ANVERSO", "DOCUMENTO:RETIRADA")
        }

    with v.motor.begin() as conn:
        # Cada dato se cumple con su registro real
        conn.execute(
            text("""
                DECLARE @ciudad int=(SELECT TOP (1) IdCiudad FROM Catalogo.Ciudad);
                IF NOT EXISTS (SELECT 1 FROM Catalogo.TipoDireccion WHERE Codigo='Domicilio')
                    INSERT Catalogo.TipoDireccion (Codigo,Nombre,Estado)
                    VALUES ('Domicilio',N'Domicilio','A');
                INSERT Clientes.Direcciones (IdCliente,TipoDireccion,CalleDireccion,
                    ReferenciaUbicacion,EsPrincipal,CreadoPor,IdCiudad)
                VALUES (:c,'Domicilio','PRUEBA','PRUEBA',1,7,@ciudad);
                INSERT Credito.SituacionFinanciera (IdCliente,RelacionLaboral,
                    AntiguedadLaboralMeses,IngresoMensual,GastoMensual,CuotaDeudaExterna,
                    EsVigente,RegistradoPor,VigenteHasta)
                VALUES (:c,'DEPENDIENTE',12,500,100,0,1,7,DATEADD(day,30,:hoy));
                INSERT Catalogo.ActividadEconomica (Descripcion,AreaActividad,CodigoCIIU)
                    VALUES ('PRUEBA','PRUEBA','A');
                DECLARE @actividad int=SCOPE_IDENTITY();
                UPDATE Clientes.Cliente SET IdActividadEconomica=@actividad WHERE IdCliente=:c;
                INSERT Clientes.ClienteArchivo (IdCliente,ClaseDocumento,ClaveAlmacenamiento,
                    NombreOriginal,TipoContenido,TamanoBytes,HashSha256,EstadoAnalisis,
                    Version,Reemplazado,SubidoPor,FechaSubida)
                VALUES (:c,'PASAPORTE_DATOS','prueba/1','p.pdf','application/pdf',10,
                        CONVERT(binary(32),1),'Limpio',1,0,7,SYSUTCDATETIME()),
                       (:c,'RUC','prueba/2','r.pdf','application/pdf',10,
                        CONVERT(binary(32),2),'Limpio',1,0,7,DATEADD(day,-91,:hoy));
            """),
            {"c": v.titular, "hoy": dia},
        )
        pendientes = {c for c, e in _estados(conn, v, dia).items() if e == "Pendiente"}
        assert pendientes == {"CORREO_VERIFICADO", "IDENTIDAD_VERIFICADA"}
        conn.execute(
            text("""
                UPDATE ProductosFinancieros.SubProductoRequisito SET AntiguedadMaximaDias=90
                WHERE Codigo='DOCUMENTO:RUC'
            """)
        )
        assert _estados(conn, v, dia)["DOCUMENTO:RUC"] == "Pendiente"

    def activar() -> bool:
        with v.motor.begin() as conn:
            return activar_si_corresponde(conn, v.cuenta, Decimal(20), 7)

    with pytest.raises(HTTPException) as error:
        activar()
    detalle: Any = error.value.detail
    assert detalle["code"] == "REQUISITOS_PRODUCTO_PENDIENTES"
    assert len(detalle["bloqueos"]) == 3

    with v.motor.begin() as conn:
        limite = requisitos.limite_excepcion(conn, dia, "001")
        contenido = {
            "idSubProducto": v.subproducto,
            "codigos": sorted(
                {"CORREO_VERIFICADO", "IDENTIDAD_VERIFICADA", "DOCUMENTO:RUC"}
            ),
            "hasta": limite.isoformat(),
            "motivo": "PRUEBA",
        }
        destino = excepcion.objetivo(v.titular)
        plan = MANEJADOR.preparar(conn, destino, contenido, dia)
        assert plan.antes["nivelRiesgo"] == "Bajo"
        MANEJADOR.aplicar(conn, destino, plan.contenido, "user_lab", 1)
        assert MANEJADOR.version(conn, destino) != plan.version
        assert _estados(conn, v, limite)["CORREO_VERIFICADO"] == "Exceptuado"
        # Al día siguiente del plazo vuelve a exigirse y no se puede repetir
        vencida = limite + timedelta(days=1)
        assert _estados(conn, v, vencida)["CORREO_VERIFICADO"] == "Pendiente"
        with pytest.raises(HTTPException) as repetida:
            MANEJADOR.preparar(
                conn,
                destino,
                contenido | {"hasta": vencida.isoformat()},
                vencida,
            )
        detalle = repetida.value.detail
        assert detalle["code"] == "EXCEPCION_YA_USADA"
    assert activar()


def test_cada_cooperativa_exige_lo_suyo(base: str, lab: Ventanilla) -> None:
    with motor(base, 2).begin() as conn:
        for tabla in (
            "ProductosFinancieros.SubProductoRequisito",
            "Clientes.ExcepcionRequisito",
        ):
            assert conn.scalar(text(f"SELECT COUNT(*) FROM {tabla}")) == 0
        assert requisitos.evaluar(conn, lab.titular, lab.subproducto, hoy()) == []
    # Se libera la clave para que responda la política y no la clave primaria
    with lab.motor.begin() as conn:
        conn.execute(
            text("""
                DELETE ProductosFinancieros.SubProductoRequisito WHERE Codigo='DOMICILIO'
            """)
        )
    with (
        pytest.raises(DBAPIError, match="block predicate"),
        motor(base, 2).begin() as conn,
    ):
        conn.execute(
            text("""
                INSERT ProductosFinancieros.SubProductoRequisito
                    (IdEntidad,IdSubProducto,Codigo,TipoCliente)
                VALUES (1,:sub,'DOMICILIO','Ambos')
            """),
            {"sub": lab.subproducto},
        )


@pytest.mark.parametrize(
    ("codigo", "clase", "dias"),
    [("OTRO", None, None), ("DOMICILIO", None, 5), ("DOCUMENTO:RUC", None, None)],
)
def test_la_base_rechaza_configuraciones_incoherentes(
    lab: Ventanilla, codigo: str, clase: str | None, dias: int | None
) -> None:
    with (
        pytest.raises(DBAPIError, match="CK_SubProductoRequisito"),
        lab.motor.begin() as c,
    ):
        c.execute(text("DELETE ProductosFinancieros.SubProductoRequisito"))
        c.execute(
            text("""
                INSERT ProductosFinancieros.SubProductoRequisito
                    (IdSubProducto,Codigo,ClaseDocumento,AntiguedadMaximaDias,TipoCliente)
                VALUES (:sub,:codigo,:clase,:dias,'Ambos')
            """),
            {"sub": lab.subproducto, "codigo": codigo, "clase": clase, "dias": dias},
        )


def test_un_borrador_con_requisitos_se_puede_eliminar(lab: Ventanilla) -> None:
    with lab.motor.begin() as conn:
        producto = conn.execute(
            text("""
                SET NOCOUNT ON;
                INSERT ProductosFinancieros.Producto (CodigoProducto,NombreProducto,
                    TipoProducto,IdTipoProducto,TipoCuenta,Estado,EstadoProducto)
                VALUES ('BORR','PRUEBA','Cuenta',1,'Ahorro','I','Borrador');
                DECLARE @p int=SCOPE_IDENTITY();
                INSERT ProductosFinancieros.SubProducto (IdProducto,CodigoSubProducto,
                    NombreSubProducto,Estado,EstadoSubProducto)
                VALUES (@p,'BORR','PRUEBA','I','Borrador');
                INSERT ProductosFinancieros.SubProductoRequisito
                    (IdSubProducto,Codigo,TipoCliente)
                VALUES (SCOPE_IDENTITY(),'DOMICILIO','Ambos');
                SELECT @p;
            """)
        ).scalar_one()
        eliminar_producto(conn, producto)


def test_reversion_se_niega_con_registros(base: str, lab: Ventanilla) -> None:
    with (
        closing(abrir(base, autocommit=True)) as conn,
        pytest.raises(pyodbc.Error, match="58733"),
    ):
        migrar(conn, MIGRACION, "down")
    with lab.motor.begin() as conn:
        assert (
            conn.scalar(text("SELECT COUNT(*) FROM Clientes.ExcepcionRequisito")) == 3
        )
