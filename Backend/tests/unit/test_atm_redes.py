"""E10-04 (#507): partidas por red, importación de liquidación, aplicación con asiento
y verificación del cierre diario. Sin base de datos: un conector simulado responde por
el texto del SQL y el motor de asientos se reemplaza por un registro de llamadas.

Criterio 1 (retiro de 20,00 con tarjeta propia en cajero de otra entidad): depende del
paso 2 (autorización con tarjeta ajena/propia en canal externo), que el código no tiene
(ver el informe); aquí solo se prueba que la plantilla RED_CONSUMO_PROPIO debita el
CAPITAL del producto y acredita 25909010 (migración 202612160910).
"""

import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text

from app.modules.aprobaciones.registro import Objetivo
from app.modules.atm import redes
from app.modules.contabilidad import cierre_diario

MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations"
CABECERA = "Sentido,Referencia,Monto,Fecha\n"
BUENO = CABECERA + "P,RRN000001,20.00,2026-12-15\nC,RRN000002,5.50,2026-12-15\n"


def _codigo(error: pytest.ExceptionInfo) -> str:
    assert isinstance(error.value, HTTPException)
    return cast(dict[str, str], error.value.detail)["code"]


class _Resultado:
    def __init__(self, filas: list[dict[str, Any]] | None = None, valor: Any = None):
        self.filas, self.valor = filas or [], valor

    def mappings(self):
        return self

    def __iter__(self):
        return iter(self.filas)

    def one_or_none(self):
        return self.filas[0] if self.filas else None

    def scalar_one(self):
        return self.valor


class _Conexion:
    """Responde por fragmentos del SQL y registra las escrituras."""

    def __init__(self, partidas, estado="Importada", lineas=None, saldos=None):
        self.partidas = partidas
        self.liquidacion = {
            "IdLiquidacionRed": 7,
            "IdRed": 1,
            "HuellaArchivo": "h" * 64,
            "IdCuentaContableBanco": 55,
            "Estado": estado,
            "Lineas": json.dumps(lineas or []),
        }
        self.saldos = saldos or {}
        self.escrituras: list[tuple[str, dict[str, Any]]] = []

    def in_transaction(self):
        return True

    def execute(self, sql, params=None):
        texto = str(sql)
        params = params or {}
        if (
            "FROM ATM.PartidaRed AS p" in texto
            and "OPENJSON" in texto
            and "JOIN" in texto
            and "SELECT p.IdPartidaRed" in texto
        ):
            claves = {(k["s"], k["r"]) for k in json.loads(params["claves"])}
            return _Resultado(
                [p for p in self.partidas if (p["Sentido"], p["Referencia"]) in claves]
            )
        if "SELECT * FROM ATM.LiquidacionRed" in texto:
            return _Resultado([self.liquidacion])
        if (
            "UPDATE p SET Estado = 'Liquidada'" in texto
            or "UPDATE ATM.LiquidacionRed" in texto
        ):
            self.escrituras.append((texto, params))
            return _Resultado()
        if "FROM ATM.PartidaRed AS p" in texto and "GROUP BY" in texto:
            sentido = params["sentido"]
            return _Resultado(
                [
                    {"IdRed": 1, "CodigoRed": "VISA", "Total": Decimal(t)}
                    for s, t in self.saldos.get("partidas", [])
                    if s == sentido
                ]
            )
        raise AssertionError(texto)

    def scalar(self, sql, params=None):
        texto = str(sql)
        if "OBJECT_ID" in texto:
            return 1
        if "Organizacion.Agencia" in texto:
            return "001"
        if "SELECT Saldo" in texto or "AS Saldo" in texto:
            return self.saldos["saldo"][params["cuenta"]]  # type: ignore[index]
        raise AssertionError(texto)


def _partida(id_, sentido, ref, monto, estado="Abierta"):
    return {
        "IdPartidaRed": id_,
        "Sentido": sentido,
        "Referencia": ref,
        "Monto": Decimal(monto),
        "Estado": estado,
    }


def _linea(fila, sentido, ref, monto):
    return {
        "numeroFila": fila,
        "sentido": sentido,
        "referencia": ref,
        "monto": monto,
        "fecha": "2026-12-15",
    }


# ---------------------------------------------------------------------------
# Criterio 5: esquema y tipos inválidos, 422 sin aplicar nada
# ---------------------------------------------------------------------------


def test_csv_valido_se_lee_con_montos_normalizados():
    lineas = redes.leer_csv("liq.csv", BUENO.encode())
    assert [x["referencia"] for x in lineas] == ["RRN000001", "RRN000002"]
    assert lineas[1]["monto"] == "5.50"


@pytest.mark.parametrize(
    "contenido, nombre",
    [
        ("Sentido,Referencia,Monto\nP,RRN1,1.00\n", "a.csv"),  # columnas de menos
        (CABECERA + "X,RRN1,1.00,2026-12-15\n", "a.csv"),  # sentido
        (CABECERA + "P,RRN1,20,00,2026-12-15\n", "a.csv"),  # coma decimal: 5 columnas
        (CABECERA + "P,RRN1,abc,2026-12-15\n", "a.csv"),  # monto no numérico
        (CABECERA + "P,RRN1,-1.00,2026-12-15\n", "a.csv"),  # monto negativo
        (CABECERA + "P,RRN1,0.00,2026-12-15\n", "a.csv"),  # monto cero
        (CABECERA + "P,RRN1,1.005,2026-12-15\n", "a.csv"),  # tres decimales
        (CABECERA + "P,RRN1,1.00,2026-02-30\n", "a.csv"),  # fecha imposible
        (CABECERA + "P,RRN1,1.00,15/12/2026\n", "a.csv"),  # formato de fecha
        (CABECERA + "P,RRN 1,1.00,2026-12-15\n", "a.csv"),  # referencia con espacio
        (CABECERA + "P,4111111111111111,1.00,2026-12-15\n", "a.csv"),  # PAN
        (CABECERA + "P,RRN1,1.00,2026-12-15\nP,RRN1,2.00,2026-12-15\n", "a.csv"),
        (CABECERA, "a.csv"),  # sin líneas
        (BUENO, "a.txt"),  # extensión
        (BUENO, ""),  # sin nombre
    ],
)
def test_csv_invalido_responde_422(contenido, nombre):
    with pytest.raises(HTTPException) as error:
        redes.leer_csv(nombre, contenido.encode())
    assert error.value.status_code == 422
    assert _codigo(error) == "ARCHIVO_INVALIDO"


def test_csv_binario_o_demasiado_grande_responde_422():
    for contenido in (b"\xff\xfe\x00\x00", BUENO.encode() + b"x" * redes.MAX_BYTES):
        with pytest.raises(HTTPException) as error:
            redes.leer_csv("a.csv", contenido)
        assert _codigo(error) == "ARCHIVO_INVALIDO"


def test_importar_invalido_no_toca_la_base():
    conn = MagicMock()
    with pytest.raises(HTTPException) as error:
        redes.importar(
            conn, MagicMock(), "127.0.0.1", 1, 1, 55, "a.csv", b"Sentido\nP\n"
        )
    assert error.value.status_code == 422
    conn.begin.assert_not_called()
    conn.execute.assert_not_called()


# ---------------------------------------------------------------------------
# Criterio 4: el mismo archivo dos veces se rechaza sin asientos
# ---------------------------------------------------------------------------


def test_mismo_archivo_importado_dos_veces_se_rechaza(monkeypatch):
    conn = MagicMock()
    conn.begin.return_value.__enter__.return_value = None
    conn.begin.return_value.__exit__.return_value = False
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = {
        "IdRed": 1,
        "CodigoRed": "VISA",
    }
    conn.scalar.return_value = 1  # la huella ya existe para la red
    monkeypatch.setattr(
        redes,
        "cuenta_para_plantilla",
        lambda *_: {
            "Estado": True,
            "EsImputable": True,
            "CodigoCuenta": "110305",
            "TieneHijas": 0,
        },
    )
    usuario = MagicMock()
    usuario.id_usuario = "u"
    with pytest.raises(HTTPException) as error:
        redes.importar(conn, usuario, "127.0.0.1", 1, 1, 55, "a.csv", BUENO.encode())
    assert error.value.status_code == 409
    assert _codigo(error) == "ARCHIVO_YA_IMPORTADO"
    insertados = [c for c in conn.execute.call_args_list if "INSERT" in str(c.args[0])]
    assert insertados == []


def test_huella_depende_solo_del_contenido():
    assert redes.huella(b"a") == redes.huella(b"a") != redes.huella(b"b")
    assert len(redes.huella(b"a")) == 64


def test_aplicar_liquidacion_ya_aplicada_se_rechaza_sin_asiento(monkeypatch):
    llamadas = []
    monkeypatch.setattr(redes, "generar_asiento", lambda *a: llamadas.append(a))
    conn = _Conexion([], estado="Aplicada")
    with pytest.raises(HTTPException) as error:
        redes.aplicar_liquidacion(
            cast(Any, conn), Objetivo("LiquidacionRed", "7", None), 9
        )
    assert error.value.status_code == 409
    assert _codigo(error) == "LIQUIDACION_YA_APLICADA"
    assert llamadas == [] and conn.escrituras == []


# ---------------------------------------------------------------------------
# Criterio 2: una línea empareja y otra no
# ---------------------------------------------------------------------------


def _preparar_aplicacion(monkeypatch):
    llamadas: list[Any] = []
    monkeypatch.setattr(
        redes,
        "obtener_fecha_contable_actual",
        lambda _: {"id_fecha_contable": 300, "fecha": date(2026, 12, 15)},
    )

    def asiento(conn, operacion):
        llamadas.append(operacion)
        return 4321

    monkeypatch.setattr(redes, "generar_asiento", asiento)
    lineas = [_linea(2, "P", "RRN000001", "20.00"), _linea(3, "C", "RRN999999", "5.50")]
    conn = _Conexion([_partida(11, "P", "RRN000001", "20.00")], lineas=lineas)
    return conn, llamadas


def test_linea_que_empareja_se_liquida_y_la_otra_queda_como_diferencia(monkeypatch):
    conn, llamadas = _preparar_aplicacion(monkeypatch)
    redes.aplicar_liquidacion(cast(Any, conn), Objetivo("LiquidacionRed", "7", None), 9)

    (operacion,) = llamadas
    assert operacion.codigo_plantilla == "RED_LIQUIDACION"
    assert operacion.clave_evento == "RED_LIQUIDACION:7"
    assert operacion.id_usuario == 9
    assert operacion.importes == {
        "COBRAR": Decimal(0),
        "PAGAR": Decimal("20.00"),
        "BANCO_ENTRADA": Decimal(0),
        "BANCO_SALIDA": Decimal("20.00"),
    }
    assert operacion.cuentas_por_rol == {("CONTRAPRODUCTO", "BANCO"): 55}
    partidas, liquidacion = conn.escrituras
    assert json.loads(partidas[1]["ids"]) == [11]
    guardadas = json.loads(liquidacion[1]["lineas"])
    assert [x["resultado"] for x in guardadas] == ["Emparejada", "SinPartida"]
    assert liquidacion[1]["asiento"] == 4321


def test_neto_a_favor_entra_al_banco(monkeypatch):
    conn, llamadas = _preparar_aplicacion(monkeypatch)
    conn.liquidacion["Lineas"] = json.dumps(
        [_linea(2, "C", "RRN7", "30.00"), _linea(3, "P", "RRN8", "10.00")]
    )
    conn.partidas = [
        _partida(1, "C", "RRN7", "30.00"),
        _partida(2, "P", "RRN8", "10.00"),
    ]
    redes.aplicar_liquidacion(cast(Any, conn), Objetivo("LiquidacionRed", "7", None), 9)
    importes = llamadas[0].importes
    assert (
        importes["BANCO_ENTRADA"] == Decimal("20.00") and importes["BANCO_SALIDA"] == 0
    )


def test_sin_emparejadas_no_hay_asiento_y_monto_distinto_queda_abierto(monkeypatch):
    conn, llamadas = _preparar_aplicacion(monkeypatch)
    conn.partidas = [_partida(11, "P", "RRN000001", "19.00")]
    redes.aplicar_liquidacion(cast(Any, conn), Objetivo("LiquidacionRed", "7", None), 9)
    assert llamadas == []
    (liquidacion,) = conn.escrituras
    assert [x["resultado"] for x in json.loads(liquidacion[1]["lineas"])] == [
        "MontoDistinto",
        "SinPartida",
    ]


def test_partida_ya_liquidada_no_se_empareja_otra_vez():
    lineas = [_linea(2, "P", "RRN1", "20.00")]
    conn = _Conexion([_partida(1, "P", "RRN1", "20.00", "Liquidada")])
    (resultado,) = redes.emparejar(cast(Any, conn), 1, lineas, bloquear=True)
    assert resultado["resultado"] == "YaLiquidada" and resultado["idPartidaRed"] is None


def test_plan_de_aprobacion_resume_el_efecto():
    conn = _Conexion(
        [_partida(11, "P", "RRN000001", "20.00")],
        lineas=[_linea(2, "P", "RRN000001", "20.00"), _linea(3, "C", "X", "1.00")],
    )
    plan = redes.AplicacionLiquidacion().preparar(
        cast(Any, conn), Objetivo("LiquidacionRed", "7", None), {}, date(2026, 12, 15)
    )
    assert plan.despues["emparejadas"] == 1 and plan.despues["diferencias"] == 1
    assert plan.despues["netoBanco"] == "-20.00"
    assert plan.version == redes.AplicacionLiquidacion().version(
        cast(Any, conn), Objetivo("LiquidacionRed", "7", None)
    )


def test_operacion_siempre_con_aprobacion():
    op = redes.OPERACION_LIQUIDACION
    assert op.codigo == "CON-RED-LIQUIDAR" and op.solicitud_directa is False
    assert op.aplicar_con_aprobador is redes.aplicar_liquidacion
    assert op.evento_ejecucion == "RED_LIQUIDACION_APLICADA"


# ---------------------------------------------------------------------------
# Criterio 3: verificación del cierre diario
# ---------------------------------------------------------------------------


def _verificar(saldo_cobrar, saldo_pagar, partidas):
    conn = _Conexion(
        [],
        saldos={
            "saldo": {
                "16909005": Decimal(saldo_cobrar),
                "25909010": Decimal(saldo_pagar),
            },
            "partidas": partidas,
        },
    )
    return redes._verificar_cierre(
        cast(Any, conn), cierre_diario.Dia(1, date(2026, 12, 15))
    )


def test_cierre_ok_si_saldos_igualan_partidas_abiertas():
    resultado = _verificar("5.50", "20.00", [("C", "5.50"), ("P", "20.00")])
    assert resultado.estado == "OK"


def test_cierre_se_detiene_ante_una_diferencia():
    resultado = _verificar("5.50", "25.00", [("C", "5.50"), ("P", "20.00")])
    assert resultado.estado == "FALLIDO" and resultado.cantidad == 1
    assert "25909010" in resultado.detalle


def test_verificacion_desglosa_por_red():
    conn = _Conexion(
        [],
        saldos={
            "saldo": {"16909005": Decimal("5.50"), "25909010": Decimal(0)},
            "partidas": [("C", "5.50")],
        },
    )
    informe = redes.verificar_cuentas(cast(Any, conn), date(2026, 12, 15))
    cobrar = next(x for x in informe if x["cuenta"] == "16909005")
    assert cobrar["porRed"] == [
        {"idRed": 1, "codigoRed": "VISA", "monto": Decimal("5.50")}
    ]
    assert cobrar["diferencia"] == 0


def test_el_saldo_sale_de_las_lineas_y_no_del_codigo_de_la_cuenta():
    """Con la consulta real: `scalar` lee la primera columna, que debe ser el saldo."""
    with create_engine("sqlite://").connect() as conn:
        conn.execute(text("ATTACH DATABASE ':memory:' AS Contabilidad"))
        for sql in (
            "CREATE TABLE Contabilidad.CuentasContables (IdCuentaContable, CodigoCuenta)",
            (
                "CREATE TABLE Contabilidad.AsientoContable"
                " (IdAsientoContable, Estado, FechaAsiento)"
            ),
            (
                "CREATE TABLE Contabilidad.MovimientosContables"
                " (IdAsientoContable, IdCuentaContable, TipoMovimiento, Monto)"
            ),
            (
                "INSERT INTO Contabilidad.CuentasContables"
                " VALUES (1, '16909005'), (2, '25909010')"
            ),
            (
                "INSERT INTO Contabilidad.AsientoContable VALUES"
                " (10, 'CONTABILIZADO', '2026-12-15'), (11, 'BORRADOR', '2026-12-15'),"
                " (12, 'CONTABILIZADO', '2026-12-16')"
            ),
            (
                "INSERT INTO Contabilidad.MovimientosContables VALUES"
                " (10, 1, 'DEBITO', 8), (10, 1, 'CREDITO', 3),"
                " (11, 1, 'DEBITO', 100), (12, 1, 'DEBITO', 100)"
            ),
        ):
            conn.execute(text(sql))

        def saldo(cuenta: str, lado: str) -> Any:
            return conn.scalar(
                text(redes._SALDO_Y_PARTIDAS),
                {"cuenta": cuenta, "lado": lado, "fecha": "2026-12-15"},
            )

        assert saldo("16909005", "DEBITO") == 5
        assert saldo("25909010", "CREDITO") == 0


def test_paso_registrado_en_el_cierre_diario():
    assert [p.codigo for p in cierre_diario.PASOS].count("RED_PARTIDAS") == 1
    redes.registrar()
    assert [p.codigo for p in cierre_diario.PASOS].count("RED_PARTIDAS") == 1


# ---------------------------------------------------------------------------
# Migraciones
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "base, nombre",
    [
        ("cooperativa", "202612160900_atm_redes_partidas"),
        ("cooperativa", "202612160910_atm_redes_asientos"),
        ("seguridad", "202612160905_atm_redes"),
    ],
)
def test_migraciones_con_reversa_y_confirmacion_de_base(base, nombre):
    for sufijo in ("up", "down"):
        sql = (MIGRACIONES / base / f"{nombre}.{sufijo}.sql").read_text(
            encoding="utf-8"
        )
        assert "SESSION_CONTEXT(N'migration_database')" in sql
        assert "BEGIN TRANSACTION" in sql


def test_partidas_tienen_unicidad_por_red_sentido_referencia_y_huella():
    sql = (
        MIGRACIONES / "cooperativa/202612160900_atm_redes_partidas.up.sql"
    ).read_text(encoding="utf-8")
    assert "UQ_PartidaRed UNIQUE (IdRed, Sentido, Referencia)" in sql
    assert "UQ_LiquidacionRed_Huella UNIQUE (IdRed, HuellaArchivo)" in sql


def test_plantilla_de_consumo_propio_debita_capital_y_acredita_por_pagar():
    sql = (
        MIGRACIONES / "cooperativa/202612160910_atm_redes_asientos.up.sql"
    ).read_text(encoding="utf-8")
    assert (
        "('RED_CONSUMO_PROPIO', 1, 'DEBITO', 'PRODUCTO', NULL, 'CAPITAL', 'PRINCIPAL')"
        in sql
    )
    assert (
        "('RED_CONSUMO_PROPIO', 2, 'CREDITO', 'FIJA', '25909010', NULL, 'PRINCIPAL')"
        in sql
    )
    assert (
        "('RED_CONSUMO_AJENO', 1, 'DEBITO', 'FIJA', '16909005', NULL, 'PRINCIPAL')"
        in sql
    )
    assert (
        "('RED_CONSUMO_AJENO', 4, 'CREDITO', 'FIJA', '549005', NULL, 'COMISION')" in sql
    )
