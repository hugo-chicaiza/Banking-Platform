"""Run existing Productos migrations and E3-05/E4-01 on a local SQL projection."""

import csv
import json
import os
from collections import Counter
from contextlib import nullcontext
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import cast
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text

from app.modules.contabilidad import cuentas_producto as cp
from app.modules.contabilidad import plantillas
from app.modules.productos import service as productos
from app.modules.productos.schemas import ProductoUpdate
from tests.integration.e201_sql_lab import batches, connect, quote
from tests.integration.e401_catalogo_lab import _familias

BACKEND = Path(__file__).resolve().parents[2]
EVIDENCE = BACKEND.parents[1] / "diagnostico-contabilidad"
pytestmark = pytest.mark.skipif(
    os.environ.get("E201_AUDITORIA_SQL_LOCAL") != "1",
    reason="Requiere instancia local descartable de SQL Server",
)
ROOTS = {
    "PRODUCTIVO": "1401",
    "CONSUMO": "1402",
    "INMOBILIARIO": "1403",
    "MICROCREDITO": "1404",
    "VIVIENDA_IP": "1408",
    "EDUCATIVO": "1473",
}
CODES = {
    "CP": "PRODUCTIVO",
    "EP": "PRODUCTIVO",
    "PY": "PRODUCTIVO",
    "CO": "CONSUMO",
    "EC": "EDUCATIVO",
    "ES": "EDUCATIVO",
    "VI": "VIVIENDA_IP",
    "VS": "VIVIENDA_IP",
    "IN": "INMOBILIARIO",
    "MI": "MICROCREDITO",
    "AS": "MICROCREDITO",
    "AA": "MICROCREDITO",
}
DDL = """
CREATE TABLE Contabilidad.CuentasContables (
 IdCuentaContable int PRIMARY KEY, CodigoCuenta varchar(30) UNIQUE, NombreCuenta nvarchar(150),
 Naturaleza varchar(12), IdCuentaSuperior int, Estado bit, EsImputable bit,
 SoloAutomatica bit, EsCatalogoRegulador bit, EsCuentaValuacion bit);
CREATE TABLE Contabilidad.RolCuentaProducto (CodigoRol varchar(30) PRIMARY KEY, Nombre nvarchar(200));
CREATE TABLE Contabilidad.ClaseCuentaProducto (
 IdClase int IDENTITY PRIMARY KEY, IdTipoProducto int, IdTipoCredito int, CodigoRol varchar(30),
 Situacion varchar(30), Condicion varchar(30), Tramo int, CuentaBase varchar(30),
 Nivel varchar(20), Obligatorio bit, SoloConTasa bit, Orden int, Estado char(1));
CREATE TABLE Contabilidad.CuentaProducto (
 IdCuentaProducto int IDENTITY PRIMARY KEY, IdClase int, IdProducto int NULL, IdSubProducto int NULL,
 IdCuentaContable int, VigenciaDesde date, VigenciaHasta date NULL, Estado char(1), IdSolicitud int NULL);
CREATE TABLE Credito.TipoCredito (IdTipoCredito int PRIMARY KEY, CodigoTipoCredito varchar(45),
 Nombre varchar(60), Descripcion varchar(255), Estado char(1));
CREATE TABLE Credito.CreditoSolicitud (IdProducto int, IdTipoCredito int, Estado varchar(30));
CREATE TABLE Cuentas.Cuenta (IdProducto int);
CREATE TABLE Tarjeta.Tarjeta (IdProducto int);
CREATE TABLE ProductosFinancieros.TipoProducto (
 IdTipoProducto int PRIMARY KEY, Codigo varchar(30), Nombre varchar(60),
 SubcuentaCatalogo varchar(30), GeneraNumeroCuenta bit);
CREATE TABLE ProductosFinancieros.Producto (
 IdProducto int PRIMARY KEY, IdTipoProducto int, IdTipoCredito int, CodigoProducto varchar(40),
 TipoProducto varchar(10) CONSTRAINT CK_Producto_Tipo CHECK (TipoProducto IN ('Credito','Cuenta','Tarjeta')));
CREATE TABLE ProductosFinancieros.SubProducto (
 IdSubProducto int PRIMARY KEY, IdProducto int, CodigoSubProducto varchar(40), NombreSubProducto varchar(60));
CREATE TABLE ProductosFinancieros.SubProductoCondicion (
 IdSubProducto int, TasaInteresAnual decimal(12,4), Estado varchar(12), VigenciaDesde date, VigenciaHasta date);
CREATE TABLE ProductosFinancieros.ProductoSeguro (IdProducto int, IdSubProducto int, IdSeguro int, Estado char(1));
CREATE TABLE ProductosFinancieros.ProductoComision (IdProducto int, IdSubProducto int, IdComision int, Estado char(1));
CREATE TABLE Credito.Seguro (IdSeguro int);
CREATE TABLE Credito.TasaInteres (
 TipoTasa varchar(30) CONSTRAINT CK_TasaInteres_TipoTasa CHECK (TipoTasa='CREDITO'));
CREATE TABLE Transacciones.Comisiones (IdComision int,
 TipoComision varchar(30) CONSTRAINT CK_Comisiones_Tipo CHECK (TipoComision='Otro'));
INSERT Credito.TipoCredito VALUES (1,'CONSUMO','Consumo',NULL,'A'),(2,'MICRO','Micro',NULL,'A');
INSERT ProductosFinancieros.TipoProducto VALUES
 (1,'CUENTA_AHORRO','Ahorro','210135',1),(2,'CUENTA_CORRIENTE','Corriente','210110',1),
 (3,'TARJETA','Tarjeta',NULL,0),(4,'CREDITO','Credito',NULL,0);
"""


def seed(db):
    for schema in (
        "Contabilidad",
        "Credito",
        "ProductosFinancieros",
        "Transacciones",
        "Cuentas",
        "Tarjeta",
    ):
        db.execute("CREATE SCHEMA " + schema)
    db.execute(DDL)
    capture = json.loads((EVIDENCE / "azure-cooperativa.json").read_bytes())
    snapshot = json.loads((EVIDENCE / "azure-verificaciones.json").read_bytes())
    db.cursor().executemany(
        "INSERT Contabilidad.CuentasContables VALUES (?,?,?,?,?,?,?,?,?,?)",
        [
            tuple(
                c[key]
                for key in (
                    "IdCuentaContable",
                    "CodigoCuenta",
                    "NombreCuenta",
                    "Naturaleza",
                    "IdCuentaSuperior",
                    "Estado",
                    "EsImputable",
                    "SoloAutomatica",
                    "EsCatalogoRegulador",
                    "EsCuentaValuacion",
                )
            )
            for c in capture["cuentas"]
        ],
    )
    db.cursor().executemany(
        "INSERT Contabilidad.RolCuentaProducto VALUES (?,?)",
        [(r["CodigoRol"], r["Nombre"]) for r in snapshot["roles"]],
    )
    db.execute("SET IDENTITY_INSERT Contabilidad.ClaseCuentaProducto ON")
    db.cursor().executemany(
        "INSERT Contabilidad.ClaseCuentaProducto (IdClase,IdTipoProducto,IdTipoCredito,"
        "CodigoRol,Situacion,Condicion,Tramo,CuentaBase,Nivel,Obligatorio,SoloConTasa,Orden,Estado)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [
            tuple(
                c[k]
                for k in (
                    "IdClase",
                    "IdTipoProducto",
                    "IdTipoCredito",
                    "CodigoRol",
                    "Situacion",
                    "Condicion",
                    "Tramo",
                    "CuentaBase",
                    "Nivel",
                    "Obligatorio",
                    "SoloConTasa",
                    "Orden",
                    "Estado",
                )
            )
            for c in snapshot["clases"]
        ],
    )
    db.execute("SET IDENTITY_INSERT Contabilidad.ClaseCuentaProducto OFF")
    ids = {c["CodigoCuenta"]: c["IdCuentaContable"] for c in capture["cuentas"]}
    db.execute("SET IDENTITY_INSERT Contabilidad.CuentaProducto ON")
    db.cursor().executemany(
        "INSERT Contabilidad.CuentaProducto (IdCuentaProducto,IdClase,IdProducto,IdSubProducto,"
        "IdCuentaContable,VigenciaDesde,VigenciaHasta,Estado,IdSolicitud) VALUES (?,?,?,?,?,?,?,?,NULL)",
        [
            (
                m["IdCuentaProducto"],
                m["IdClase"],
                m["IdProducto"],
                m["IdSubProducto"],
                ids[m["CodigoCuenta"]],
                m["VigenciaDesde"],
                m["VigenciaHasta"],
                m["Estado"],
            )
            for m in snapshot["mapeos"]
        ],
    )
    db.execute("SET IDENTITY_INSERT Contabilidad.CuentaProducto OFF")
    db.execute(
        "EXEC sys.sp_set_session_context N'migration_database', ?", db.getinfo(16)
    )
    for name in (
        "202611291000_productos_grupos.up.sql",
        "202611291200_productos_segmentos_credito.up.sql",
    ):
        batches(db, BACKEND / "migrations/cooperativa" / name)


def read03(db, commit=False):
    sql = (
        BACKEND / "scripts/sql/productos_reinicio/03_cuentas_contables_por_tipo.sql"
    ).read_text(encoding="utf-8")
    if commit:
        sql = sql.replace("DECLARE @confirmar bit = 0;", "DECLARE @confirmar bit = 1;")
    cursor = db.execute(sql)
    groups = []
    while True:
        if cursor.description:
            groups.append(cursor.fetchall())
        if not cursor.nextset():
            return groups


def code_ids(conn):
    return dict(
        conn.execute(
            text(
                "SELECT CodigoCuenta,IdCuentaContable FROM Contabilidad.CuentasContables"
            )
        ).all()
    )


def template_lines(ids):
    lines = {
        f.codigo: [
            {
                "lado": l.lado,
                "base": l.base,
                "origen": l.origen,
                "rol": l.rol,
                "cuenta": ids[l.cuenta] if l.origen == "FIJA" else None,
            }
            for l in f.lineas
        ]
        for f in _familias()
        if f.codigo
        in (
            "CREDITO_PAGO_CUENTA",
            "CREDITO_INTERES_DEVENGO",
            "CREDITO_SEGURO_COBRO_CUENTA",
        )
    }
    manifest = json.loads(
        (
            BACKEND / "scripts/sql/manifiestos_e403/credito_desembolso_cuenta_dev.json"
        ).read_bytes()
    )
    version = (
        manifest["borrador"] if isinstance(manifest, dict) else manifest[0]["borrador"]
    )
    lines["CREDITO_DESEMBOLSO_CUENTA"] = [
        {**l, "cuenta": ids["25059005"]} if l["origen"] == "FIJA" else l
        for l in version["lineas"]
    ]
    return lines


def prove_families(conn, sub_id, fecha, ids, templates, cartera, capital):
    def resolve(role, **dimensions):
        return cp.cuenta_contable(conn, sub_id, role, fecha, **dimensions)

    accounts = {
        "CARTERA": resolve("CARTERA", situacion="POR_VENCER", tramo=1),
        "INTERES_POR_COBRAR": resolve("INTERES_POR_COBRAR"),
        "INTERES_GANADO": resolve("INTERES_GANADO"),
    }
    assert accounts["CARTERA"] == ids[cartera]
    totals = {}
    components = {
        "PRINCIPAL": Decimal("2487.50"),
        "IMPUESTO": Decimal("12.50"),
        "INTERES": Decimal("4.11"),
        "SEGURO": Decimal("1.23"),
    }
    for name, lines in templates.items():
        simulation = plantillas.simular(
            conn,
            plantillas.Simulacion(
                lineas=lines,
                montos={l["base"]: components[l["base"]] for l in lines},
                producto=accounts,
                contraproducto={"CAPITAL": capital},
            ),
        )
        entry = simulation["lineas"]
        assert simulation["total"] == sum(
            l["monto"] for l in entry if l["lado"] == "CREDITO"
        )
        totals[name] = str(simulation["total"])
        for definition, line in zip(lines, entry, strict=True):
            if definition["origen"] == "PRODUCTO":
                assert line["cuenta"] == accounts[definition["rol"]]
    return totals


def test_segmentos_sql():
    database = "CooperativaDB_E201_Segmentos_" + uuid4().hex[:10]
    with connect("master") as db:
        db.execute("CREATE DATABASE " + quote(database))
    with connect(database) as db:
        seed(db)
        read_legacy = "SELECT * FROM Contabilidad.CuentaProducto WHERE IdCuentaProducto<=149 ORDER BY IdCuentaProducto"
        original = db.execute(read_legacy).fetchall()
        assert len(original) == 149
        preview, unresolved = read03(db)
        assert (
            db.execute("SELECT COUNT(*) FROM Contabilidad.CuentaProducto").fetchval()
            == 149
        )
        committed, _ = read03(db, commit=True)
        assert len(preview) == len(committed)
        assert not read03(db)[0]
        assert db.execute(read_legacy).fetchall() == original
        db.execute(
            "INSERT ProductosFinancieros.Producto (IdProducto,IdTipoProducto,CodigoProducto,TipoProducto)"
            " VALUES (1,1,'AHO001','Cuenta')"
        )
        db.execute(
            "INSERT ProductosFinancieros.SubProducto VALUES (1,1,'AHO001-PN','Ahorro')"
        )
        fecha = db.execute(
            "SELECT CONVERT(date,SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time')"
        ).fetchval()
        observed = {
            fila[0]: fila[1]
            for fila in db.execute(
                "SELECT Codigo,SegmentoContable FROM Credito.SegmentoCredito"
            ).fetchall()
        }
        assert observed == CODES
        for n, segment in enumerate(CODES, 100):
            db.execute(
                "INSERT Credito.TipoCredito (IdTipoCredito,CodigoTipoCredito,Segmento,Subsegmento)"
                " SELECT ?,Codigo,SegmentoContable,Codigo FROM Credito.SegmentoCredito WHERE Codigo=?",
                n,
                segment,
            )
            db.execute(
                "INSERT ProductosFinancieros.Producto (IdProducto,IdTipoProducto,IdTipoCredito,CodigoProducto,TipoProducto)"
                " VALUES (?,4,?,?,'Credito')",
                n,
                n,
                segment,
            )
            db.execute(
                "INSERT ProductosFinancieros.SubProducto VALUES (?,?,?,?)",
                n,
                n,
                segment,
                segment,
            )

    def creator():
        db = connect(database)
        db.autocommit = False
        return db

    engine = create_engine("mssql+pyodbc://", creator=creator)
    results = {}
    try:
        with engine.connect() as conn:
            ids = code_ids(conn)
            templates = template_lines(ids)
            capital = cp.cuenta_contable(conn, 1, "CAPITAL", fecha)
            assert capital == ids["21013505"]
            coverage = {}
            for n, (segment, portfolio) in enumerate(CODES.items(), 100):
                _, roles = cp.resolver(conn, n, fecha)
                assert len(roles) == 63, (segment, len(roles))
                invariants = conn.execute(
                    text("""
                    SELECT c.CodigoCuenta, c.Naturaleza, c.Estado, c.EsImputable,
                           p.CodigoCuenta AS Padre,
                           CASE WHEN EXISTS(SELECT 1 FROM Contabilidad.CuentasContables h
                                            WHERE h.IdCuentaSuperior=c.IdCuentaContable)
                                THEN 1 ELSE 0 END AS Hijas
                    FROM Contabilidad.CuentasContables c
                    LEFT JOIN Contabilidad.CuentasContables p ON p.IdCuentaContable=c.IdCuentaSuperior
                """)
                ).mappings()
                metadata = {r["CodigoCuenta"]: r for r in invariants}
                for role in roles:
                    base = metadata[role["CuentaBase"]]
                    assert role["Cuenta"], (segment, role)
                    assert (
                        cp.cuenta_contable(
                            conn,
                            n,
                            role["CodigoRol"],
                            fecha,
                            role["Situacion"],
                            role["Condicion"],
                            role["Tramo"],
                        )
                        == role["Cuenta"]["IdCuentaContable"]
                    )
                    assert base["Estado"] and base["EsImputable"] and not base["Hijas"]
                    if role["CodigoRol"] == "CARTERA":
                        assert base["Naturaleza"] == "DEUDORA"
                        assert base["Padre"] == base["CodigoCuenta"][:4]
                        assert metadata[base["Padre"]]["Padre"] == "14"
                        assert not metadata[base["Padre"]]["EsImputable"]
                assert not cp.roles_faltantes(conn, n, fecha)
                if portfolio not in ("CONSUMO", "MICROCREDITO"):
                    _, historical = cp.resolver(conn, n, fecha - timedelta(days=1))
                    assert not any(role["Cuenta"] for role in historical)
                coverage[portfolio] = roles
                results[segment] = {
                    "cartera": ROOTS[portfolio],
                    "roles": dict(Counter(r["CodigoRol"] for r in roles)),
                    "simulaciones": prove_families(
                        conn, n, fecha, ids, templates, ROOTS[portfolio] + "05", capital
                    ),
                }
            band_gaps = gaps_cuc(coverage)
            assert band_gaps["EDUCATIVO"]["sin_rol"] == []
            assert band_gaps["INMOBILIARIO"]["sin_rol"] == [
                "145130",
                "145930",
                "146730",
            ]
            assert band_gaps["VIVIENDA_IP"]["sin_rol"] == ["145630", "146430", "147230"]
            assert len(band_gaps["EDUCATIVO"]["rango_distinto_consumo"]) == 6
            check_flags(conn, fecha, ids)
            check_change(conn, fecha, ids)
    finally:
        engine.dispose()
    (BACKEND.parent / "resultado.json").write_text(
        json.dumps(
            {
                "base_local": database,
                "segmentos": results,
                "script_03_proyectados": len(preview),
                "script_03_sin_asignacion": [list(r) for r in unresolved],
                "cambio_segmento_con_solicitud": "rechazado",
                "mapeos_historicos_intactos": len(original),
                "brechas_tramos": band_gaps,
                "banderas_compatibles": True,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def check_change(conn, fecha, ids):
    ec = 104
    original = cp.cuenta_contable(conn, ec, "CARTERA", fecha, "POR_VENCER", tramo=1)
    assert original == ids["147305"]
    conn.execute(text("INSERT Credito.CreditoSolicitud VALUES (104,104,'APROBADA')"))
    actual = {
        "tipo_producto": "Credito",
        "estado": "I",
        "estado_catalogo": "Borrador",
        "id_tipo_credito": 104,
    }

    # Only the HTTP/audit envelope and product projection are substituted. The
    # authoritative credit reference check and E3-05 queries run on local SQL.
    def load_product(connection, product, *, bloquear=False):
        return actual

    sincronizar = Mock(
        side_effect=AssertionError(
            "Se intentó alterar el segmento de un crédito en uso"
        )
    )
    with (
        patch.object(productos.repo, "obtener_producto", load_product),
        patch.object(productos.repo, "sincronizar_tipo_credito", sincronizar),
        patch.object(productos, "auditar", return_value=nullcontext()),
        pytest.raises(HTTPException) as error,
    ):
        productos.actualizar_producto(
            conn,
            ec,
            ProductoUpdate.model_validate({"segmentoCredito": "CO"}),
            Mock(),
            "127.0.0.1",
        )
    assert error.value.status_code == 409
    detalle = cast(object, error.value.detail)
    assert isinstance(detalle, dict) and detalle["code"] == "PRODUCTO_NO_EDITABLE"
    sincronizar.assert_not_called()
    assert (
        conn.scalar(
            text("SELECT Subsegmento FROM Credito.TipoCredito WHERE IdTipoCredito=104")
        )
        == "EC"
    )
    assert (
        cp.cuenta_contable(conn, ec, "CARTERA", fecha, "POR_VENCER", tramo=1)
        == original
    )


def catalog():
    path = BACKEND / "scripts/sql/e201/cuc_segmento_1.csv"
    with path.open(encoding="utf-8-sig", newline="") as file:
        return {r["CodigoCuenta"]: r for r in csv.DictReader(file)}


def gaps_cuc(coverage):
    cuc = catalog()
    consumption = {
        (r["Situacion"], r["Condicion"], r["Tramo"]): r["CuentaBase"]
        for r in coverage["CONSUMO"]
        if r["CodigoRol"] == "CARTERA"
    }
    result = {}
    for segment, roles in coverage.items():
        used = {r["CuentaBase"] for r in roles if r["CodigoRol"] == "CARTERA"}
        for code in used:
            assert cuc[code]["CodigoCuentaSuperior"] == code[:4]
        parents = {code[:4] for code in used}
        mismatches = []
        for r in roles:
            if r["CodigoRol"] != "CARTERA":
                continue
            code = r["CuentaBase"]
            old = consumption[r["Situacion"], r["Condicion"], r["Tramo"]]
            label = cuc[code]["NombreCuenta"]
            if label != cuc[old]["NombreCuenta"]:
                mismatches.append([code, label, old, cuc[old]["NombreCuenta"]])
        result[segment] = {
            "sin_rol": sorted(
                c
                for c, r in cuc.items()
                if r["CodigoCuentaSuperior"] in parents and c not in used
            ),
            "rango_distinto_consumo": mismatches,
        }
    return result


def check_flags(conn, fecha, ids):
    with conn.begin_nested() as savepoint:
        from sqlalchemy import bindparam

        flag_query = text("""
            UPDATE Contabilidad.CuentasContables SET EsCatalogoRegulador=1
            WHERE CodigoCuenta IN :codes
        """).bindparams(bindparam("codes", expanding=True))
        conn.execute(flag_query, {"codes": list(catalog())})
        conn.execute(
            text(
                "UPDATE Contabilidad.CuentasContables SET SoloAutomatica=1 WHERE CodigoCuenta='2105'"
            )
        )
        assert cp.cuenta_contable(conn, 1, "RESTRINGIDO", fecha) == ids["2105"]
        assert (
            cp.cuenta_contable(conn, 104, "CARTERA", fecha, "POR_VENCER", tramo=1)
            == ids["147305"]
        )
        savepoint.rollback()
