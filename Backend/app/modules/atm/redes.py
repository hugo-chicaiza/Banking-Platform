"""E10-04 (#507) · Redes de pago: partidas, liquidación por archivo y verificación diaria.

Modelo de cuenta de control + detalle (E3-05): `16909005` (por cobrar a redes) y `25909010`
(por pagar a redes) son una sola cuenta para todas las redes; el detalle por red está en
`ATM.PartidaRed` (Sentido C = por cobrar, P = por pagar). Una red nueva no crea cuentas.

Archivo de liquidación (CSV UTF-8, columnas `Sentido,Referencia,Monto,Fecha`):
- Validación estricta de esquema y tipos antes de tocar la base (ASVS 5.1.1): un error
  responde 422 ARCHIVO_INVALIDO y no se guarda nada. La referencia es el RRN, STAN o la
  autorización; nunca un PAN (PCI DSS 10: el archivo con 13 a 19 dígitos seguidos se rechaza).
- La huella SHA-256 del archivo es única por red: el mismo archivo no se importa dos veces.
- Cada línea se empareja por (red, sentido, referencia) con una partida abierta del mismo
  monto. Lo emparejado se liquida al aplicar; lo demás queda como diferencia (la línea sin
  partida, o con otro monto) y su partida sigue abierta para investigar.
- Aplicar exige aprobación (CON-RED-LIQUIDAR, E0-08) y registra un asiento RED_LIQUIDACION
  con la clave de evento RED_LIQUIDACION:<id>; aplicar dos veces no repite asientos.

Verificación del cierre diario (paso RED_PARTIDAS): el saldo contable de cada cuenta de
control al cierre del día es igual a la suma de las partidas que seguían abiertas ese día.
"""

import csv
import hashlib
import io
import json
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import PurePath
from typing import Any

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.documentos.analisis import analizar
from app.core.security.auth import Usuario
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.atm.auditoria import auditar_atm
from app.modules.contabilidad import cierre_diario
from app.modules.contabilidad.asientos import (
    ErrorContable,
    OperacionContable,
    cuenta_imputable_ordinaria,
    generar_asiento,
)
from app.modules.contabilidad.cierre_diario import Resultado
from app.modules.contabilidad.repository import cuenta_para_plantilla
from app.modules.contabilidad.service import (
    ahora_ecuador,
    obtener_fecha_contable_actual,
)

COLUMNAS = ("Sentido", "Referencia", "Monto", "Fecha")
MAX_BYTES = 1024 * 1024
MAX_FILAS = 5000
CUENTA_POR_COBRAR = "16909005"
CUENTA_POR_PAGAR = "25909010"
PLANTILLA_LIQUIDACION = "RED_LIQUIDACION"
CODIGO_OPERACION = "CON-RED-LIQUIDAR"
TIPO_OBJETIVO = "LiquidacionRed"
PERMISO_APROBACION = "con-plantilla-aprobar"
ROLES = frozenset({"CONTADOR", "ADMIN", "SUPERVISOR"})
PASO_CIERRE = "RED_PARTIDAS"
_REFERENCIA = re.compile(r"[A-Za-z0-9._-]{1,40}")
_MONTO = re.compile(r"[0-9]{1,16}(\.[0-9]{1,2})?")
_FECHA = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_PAN = re.compile(r"(?<![0-9])[0-9]{13,19}(?![0-9])")
_CENTAVO = Decimal("0.01")

# SQL fijo (sin f-strings): lo variable viaja siempre como parámetro.
_CLAVES = text(
    """
    SELECT p.IdPartidaRed, p.Sentido, p.Referencia, p.Monto, p.Estado
    FROM ATM.PartidaRed AS p
    JOIN OPENJSON(:claves) WITH (s char(1) '$.s', r varchar(40) '$.r') AS k
      ON k.s = p.Sentido AND k.r = p.Referencia
    WHERE p.IdRed = :red
    """
)
_CLAVES_BLOQUEO = text(
    """
    SELECT p.IdPartidaRed, p.Sentido, p.Referencia, p.Monto, p.Estado
    FROM ATM.PartidaRed AS p WITH (UPDLOCK, HOLDLOCK)
    JOIN OPENJSON(:claves) WITH (s char(1) '$.s', r varchar(40) '$.r') AS k
      ON k.s = p.Sentido AND k.r = p.Referencia
    WHERE p.IdRed = :red
    """
)
_CONTAR_PARTIDAS = text(
    """
    SELECT COUNT(*) FROM ATM.PartidaRed AS p
    WHERE (:estado IS NULL OR p.Estado = :estado)
      AND (:red IS NULL OR p.IdRed = :red)
      AND (:sentido IS NULL OR p.Sentido = :sentido)
    """
)
_LISTAR_PARTIDAS = text(
    """
    SELECT p.IdPartidaRed, p.IdRed, r.CodigoRed, p.Sentido, p.Referencia,
           p.Monto, p.Fecha, p.Estado, p.IdTransaccion, p.IdLiquidacionRed
    FROM ATM.PartidaRed AS p
    JOIN ProductosFinancieros.Red AS r ON r.IdRed = p.IdRed
    WHERE (:estado IS NULL OR p.Estado = :estado)
      AND (:red IS NULL OR p.IdRed = :red)
      AND (:sentido IS NULL OR p.Sentido = :sentido)
    ORDER BY p.Fecha DESC, p.IdPartidaRed DESC
    OFFSET :desde ROWS FETCH NEXT :limite ROWS ONLY
    """
)


def archivo_invalido(errores: list[str] | None = None) -> Exception:
    return problema(
        422,
        "ARCHIVO_INVALIDO",
        "Use un CSV UTF-8 con las columnas Sentido, Referencia, Monto y Fecha.",
        bloqueos=(errores or [])[:20] or None,
    )


# ---------------------------------------------------------------------------
# Lectura y validación del archivo
# ---------------------------------------------------------------------------


def leer_csv(nombre: str, contenido: bytes) -> list[dict[str, Any]]:
    """Valida el archivo completo y devuelve sus líneas; ante cualquier error, 422."""
    if (
        not nombre
        or len(nombre) > 200
        or PurePath(nombre).suffix.lower() != ".csv"
        or not contenido
        or len(contenido) > MAX_BYTES
    ):
        raise archivo_invalido()
    if analizar(contenido, "text/csv").veredicto == "Rechazado":
        raise archivo_invalido()
    try:
        texto = contenido.decode("utf-8-sig")
        lector = csv.reader(io.StringIO(texto, newline=""), strict=True)
        filas = list(lector)
    except (UnicodeError, csv.Error):
        raise archivo_invalido() from None
    if not filas or tuple(filas[0]) != COLUMNAS:
        raise archivo_invalido(["Encabezado: se esperan las columnas del contrato."])
    cuerpo = filas[1:]
    if not cuerpo or len(cuerpo) > MAX_FILAS:
        raise archivo_invalido(["El archivo debe tener entre 1 y 5000 líneas."])
    lineas: list[dict[str, Any]] = []
    errores: list[str] = []
    vistas: set[tuple[str, str]] = set()
    for numero, valores in enumerate(cuerpo, start=2):
        if len(valores) != len(COLUMNAS):
            errores.append(f"Fila {numero}: número de columnas inválido.")
            continue
        sentido, referencia, monto, fecha = (v.strip() for v in valores)
        problemas = []
        if sentido not in ("C", "P"):
            problemas.append("Sentido")
        if not _REFERENCIA.fullmatch(referencia) or _PAN.search(referencia):
            problemas.append("Referencia")
        importe = _importe(monto)
        if importe is None:
            problemas.append("Monto")
        valida = _fecha(fecha)
        if valida is None:
            problemas.append("Fecha")
        if not problemas and (sentido, referencia) in vistas:
            problemas.append("Referencia repetida")
        if problemas:
            errores.append(f"Fila {numero}: {', '.join(problemas)}.")
            continue
        vistas.add((sentido, referencia))
        if (
            importe is None or valida is None
        ):  # pragma: no cover - ya descartado por problemas
            continue
        lineas.append(
            {
                "numeroFila": numero,
                "sentido": sentido,
                "referencia": referencia,
                "monto": str(importe),
                "fecha": valida.isoformat(),
            }
        )
    if errores:
        raise archivo_invalido(errores)
    return lineas


def _importe(valor: str) -> Decimal | None:
    if not _MONTO.fullmatch(valor):
        return None
    try:
        importe = Decimal(valor).quantize(_CENTAVO)
    except InvalidOperation:
        return None
    return importe if importe > 0 else None


def _fecha(valor: str) -> date | None:
    if not _FECHA.fullmatch(valor):
        return None
    try:
        return date.fromisoformat(valor)
    except ValueError:
        return None


def huella(contenido: bytes) -> str:
    return hashlib.sha256(contenido).hexdigest()


# ---------------------------------------------------------------------------
# Emparejamiento
# ---------------------------------------------------------------------------


def emparejar(
    conn: Connection, id_red: int, lineas: list[dict[str, Any]], *, bloquear: bool
) -> list[dict[str, Any]]:
    """Resultado de cada línea contra las partidas de la red: Emparejada (partida abierta
    del mismo monto), MontoDistinto (abierta con otro monto), YaLiquidada o SinPartida."""
    claves = json.dumps([{"s": f["sentido"], "r": f["referencia"]} for f in lineas])
    filas = conn.execute(
        _CLAVES_BLOQUEO if bloquear else _CLAVES,
        {"claves": claves, "red": id_red},
    ).mappings()
    partidas = {(f["Sentido"], f["Referencia"]): f for f in filas}
    resultado = []
    for linea in lineas:
        partida = partidas.get((linea["sentido"], linea["referencia"]))
        if partida is None:
            estado, id_partida = "SinPartida", None
        elif partida["Estado"] != "Abierta":
            estado, id_partida = "YaLiquidada", None
        elif partida["Monto"] != Decimal(linea["monto"]):
            estado, id_partida = "MontoDistinto", None
        else:
            estado, id_partida = "Emparejada", int(partida["IdPartidaRed"])
        resultado.append({**linea, "resultado": estado, "idPartidaRed": id_partida})
    return resultado


def _totales(lineas: list[dict[str, Any]]) -> dict[str, Decimal]:
    cobrar = pagar = Decimal(0)
    for linea in lineas:
        if linea["resultado"] != "Emparejada":
            continue
        if linea["sentido"] == "C":
            cobrar += Decimal(linea["monto"])
        else:
            pagar += Decimal(linea["monto"])
    return {"porCobrar": cobrar, "porPagar": pagar, "neto": cobrar - pagar}


# ---------------------------------------------------------------------------
# Importación
# ---------------------------------------------------------------------------


def _red_activa(conn: Connection, id_red: int) -> dict[str, Any]:
    red = (
        conn.execute(
            text(
                "SELECT IdRed, CodigoRed FROM ProductosFinancieros.Red "
                "WHERE IdRed = :id AND Estado = 'A'"
            ),
            {"id": id_red},
        )
        .mappings()
        .one_or_none()
    )
    if red is None:
        raise problema(
            404, "RED_NO_ENCONTRADA", "La red de pago no existe o está inactiva."
        )
    return dict(red)


def importar(
    conn: Connection,
    usuario: Usuario,
    ip: str,
    actor: int,
    id_red: int,
    id_cuenta_banco: int,
    nombre: str,
    contenido: bytes,
) -> dict[str, Any]:
    """Valida, guarda y empareja el archivo. Todo o nada; sin asientos."""
    lineas = leer_csv(nombre, contenido)
    with (
        auditar_atm(
            "RED_LIQUIDACION_IMPORTADA",
            "ATM.LiquidacionRed",
            usuario,
            ip,
            f"red={id_red} lineas={len(lineas)}",
        ) as registro,
        conn.begin(),
    ):
        _red_activa(conn, id_red)
        cuenta = cuenta_para_plantilla(conn, id_cuenta_banco)
        if not cuenta_imputable_ordinaria(cuenta):
            raise problema(
                422,
                "CUENTA_BANCO_INVALIDA",
                "La cuenta del banco debe ser un auxiliar activo e imputable.",
            )
        digest = huella(contenido)
        if conn.scalar(
            text(
                "SELECT 1 FROM ATM.LiquidacionRed WITH (UPDLOCK, HOLDLOCK) "
                "WHERE IdRed = :red AND HuellaArchivo = :h"
            ),
            {"red": id_red, "h": digest},
        ):
            raise problema(
                409,
                "ARCHIVO_YA_IMPORTADO",
                "Este archivo de liquidación ya se importó para la red.",
            )
        id_liquidacion = conn.execute(
            text(
                """
                    INSERT ATM.LiquidacionRed
                        (IdRed, NombreArchivo, HuellaArchivo, IdCuentaContableBanco,
                         Lineas, CantidadLineas, CargadoPor)
                    OUTPUT inserted.IdLiquidacionRed
                    VALUES (:red, :nombre, :h, :banco, :lineas, :n, :actor)
                    """
            ),
            {
                "red": id_red,
                "nombre": nombre,
                "h": digest,
                "banco": id_cuenta_banco,
                "lineas": json.dumps(lineas),
                "n": len(lineas),
                "actor": actor,
            },
        ).scalar_one()
        respuesta = detalle(conn, id_liquidacion)
        registro.id_registro = str(id_liquidacion)
        registro.confirmar(conn, cambios={"lineas": len(lineas)})
        if respuesta["diferencias"]:
            _auditar_diferencias(conn, usuario, ip, id_liquidacion, respuesta)
    return respuesta


def _auditar_diferencias(
    conn: Connection,
    usuario: Usuario,
    ip: str,
    id_liquidacion: int,
    datos: dict[str, Any],
) -> None:
    with auditar_atm(
        "RED_DIFERENCIA",
        "ATM.LiquidacionRed",
        usuario,
        ip,
        f"liquidacion={id_liquidacion} diferencias={datos['diferencias']}",
        str(id_liquidacion),
    ) as registro:
        registro.confirmar(conn, cambios={"diferencias": datos["diferencias"]})


def detalle(conn: Connection, id_liquidacion: int) -> dict[str, Any]:
    fila = (
        conn.execute(
            text(
                """
                SELECT l.IdLiquidacionRed, l.IdRed, r.CodigoRed, l.NombreArchivo,
                       l.HuellaArchivo, l.IdCuentaContableBanco, l.Lineas, l.Estado,
                       l.IdAsientoContable, l.FechaCarga, l.FechaAplicada
                FROM ATM.LiquidacionRed AS l
                JOIN ProductosFinancieros.Red AS r ON r.IdRed = l.IdRed
                WHERE l.IdLiquidacionRed = :id
                """
            ),
            {"id": id_liquidacion},
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise problema(404, "LIQUIDACION_NO_ENCONTRADA", "La liquidación no existe.")
    lineas = json.loads(fila["Lineas"])
    if fila["Estado"] == "Importada":
        lineas = emparejar(conn, fila["IdRed"], lineas, bloquear=False)
    totales = _totales(lineas)
    return {
        "idLiquidacionRed": fila["IdLiquidacionRed"],
        "idRed": fila["IdRed"],
        "codigoRed": fila["CodigoRed"],
        "nombreArchivo": fila["NombreArchivo"],
        "huellaArchivo": fila["HuellaArchivo"],
        "idCuentaContableBanco": fila["IdCuentaContableBanco"],
        "estado": fila["Estado"],
        "idAsientoContable": fila["IdAsientoContable"],
        "fechaCarga": fila["FechaCarga"],
        "fechaAplicada": fila["FechaAplicada"],
        "cantidadLineas": len(lineas),
        "emparejadas": sum(1 for x in lineas if x["resultado"] == "Emparejada"),
        "diferencias": sum(1 for x in lineas if x["resultado"] != "Emparejada"),
        "montoPorCobrar": totales["porCobrar"],
        "montoPorPagar": totales["porPagar"],
        "netoBanco": totales["neto"],
        "lineas": [{k: v for k, v in x.items() if k != "idPartidaRed"} for x in lineas],
    }


# ---------------------------------------------------------------------------
# Aplicación con aprobación (E0-08)
# ---------------------------------------------------------------------------


def _id_objetivo(objetivo: Objetivo) -> int:
    if objetivo.id.isascii() and objetivo.id.isdecimal():
        valor = int(objetivo.id)
        if 0 < valor <= 2147483647:
            return valor
    raise problema(422, "OBJETIVO_INVALIDO", "La liquidación no es válida.")


def _pendiente(conn: Connection, objetivo: Objetivo) -> dict[str, Any]:
    fila = (
        conn.execute(
            text(
                "SELECT * FROM ATM.LiquidacionRed WITH (UPDLOCK, HOLDLOCK) "
                "WHERE IdLiquidacionRed = :id"
            ),
            {"id": _id_objetivo(objetivo)},
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise problema(404, "LIQUIDACION_NO_ENCONTRADA", "La liquidación no existe.")
    if fila["Estado"] != "Importada":
        raise problema(
            409, "LIQUIDACION_YA_APLICADA", "La liquidación ya se aplicó; no se repite."
        )
    return dict(fila)


def _huella_plan(fila: dict[str, Any], lineas: list[dict[str, Any]]) -> str:
    resumen = [[x["numeroFila"], x["resultado"], x["idPartidaRed"]] for x in lineas]
    return hashlib.sha256(
        json.dumps([fila["HuellaArchivo"], resumen], sort_keys=True).encode()
    ).hexdigest()


class AplicacionLiquidacion:
    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        fila = _pendiente(conn, objetivo)
        lineas = emparejar(
            conn, fila["IdRed"], json.loads(fila["Lineas"]), bloquear=True
        )
        totales = _totales(lineas)
        emparejadas = sum(1 for x in lineas if x["resultado"] == "Emparejada")
        return Plan(
            {"idLiquidacionRed": fila["IdLiquidacionRed"]},
            {"estado": "Importada"},
            {
                "estado": "Aplicada",
                "emparejadas": emparejadas,
                "diferencias": len(lineas) - emparejadas,
                "montoPorCobrar": str(totales["porCobrar"]),
                "montoPorPagar": str(totales["porPagar"]),
                "netoBanco": str(totales["neto"]),
            },
            _huella_plan(fila, lineas),
        )

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        fila = _pendiente(conn, objetivo)
        lineas = emparejar(
            conn, fila["IdRed"], json.loads(fila["Lineas"]), bloquear=True
        )
        return _huella_plan(fila, lineas)

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        raise RuntimeError("La liquidación requiere un aprobador acreditado.")


def aplicar_liquidacion(conn: Connection, objetivo: Objetivo, aprobador: int) -> None:
    """Todo o nada en la transacción de E0-08: asiento, partidas y liquidación."""
    fila = _pendiente(conn, objetivo)
    id_liquidacion = int(fila["IdLiquidacionRed"])
    lineas = emparejar(conn, fila["IdRed"], json.loads(fila["Lineas"]), bloquear=True)
    emparejadas = [x for x in lineas if x["resultado"] == "Emparejada"]
    fecha = obtener_fecha_contable_actual(conn)
    id_asiento = None
    if emparejadas:
        totales = _totales(lineas)
        agencia = conn.scalar(
            text(
                "SELECT TOP (1) IdAgencia FROM Organizacion.Agencia "
                "WHERE TipoAgencia = 'Matriz' AND Estado = 'A' ORDER BY IdAgencia"
            )
        )
        if agencia is None:
            raise problema(
                409, "AGENCIA_MATRIZ_REQUERIDA", "No hay una agencia matriz activa."
            )
        neto = totales["neto"]
        try:
            id_asiento = generar_asiento(
                conn,
                OperacionContable(
                    PLANTILLA_LIQUIDACION,
                    f"RED_LIQUIDACION:{id_liquidacion}",
                    agencia,
                    fecha["id_fecha_contable"],
                    aprobador,
                    ahora_ecuador(),
                    {
                        "COBRAR": totales["porCobrar"],
                        "PAGAR": totales["porPagar"],
                        "BANCO_ENTRADA": max(neto, Decimal(0)),
                        "BANCO_SALIDA": max(-neto, Decimal(0)),
                    },
                    cuentas_por_rol={
                        ("CONTRAPRODUCTO", "BANCO"): fila["IdCuentaContableBanco"]
                    },
                ),
            )
        except ErrorContable as error:
            raise problema(
                409,
                "RED_LIQUIDACION_RECHAZADA",
                "El motor contable rechazó el asiento de la liquidación.",
            ) from error
        conn.execute(
            text(
                """
                UPDATE p SET Estado = 'Liquidada', IdLiquidacionRed = :id
                FROM ATM.PartidaRed AS p
                JOIN OPENJSON(:ids) WITH (i bigint '$') AS x ON x.i = p.IdPartidaRed
                WHERE p.Estado = 'Abierta'
                """
            ),
            {
                "id": id_liquidacion,
                "ids": json.dumps([x["idPartidaRed"] for x in emparejadas]),
            },
        )
    conn.execute(
        text(
            """
            UPDATE ATM.LiquidacionRed
            SET Estado = 'Aplicada', IdAsientoContable = :asiento, Lineas = :lineas,
                FechaContableAplicacion = :fecha, AplicadoPor = :actor,
                FechaAplicada = SYSUTCDATETIME()
            WHERE IdLiquidacionRed = :id
            """
        ),
        {
            "asiento": id_asiento,
            "lineas": json.dumps(
                [{k: v for k, v in x.items() if k != "idPartidaRed"} for x in lineas]
            ),
            "fecha": fecha["fecha"],
            "actor": aprobador,
            "id": id_liquidacion,
        },
    )


OPERACION_LIQUIDACION = Operacion(
    CODIGO_OPERACION,
    TIPO_OBJETIVO,
    "cooperativa",
    ROLES,
    PERMISO_APROBACION,
    AplicacionLiquidacion(),
    tabla_auditada="ATM.LiquidacionRed",
    evento_ejecucion="RED_LIQUIDACION_APLICADA",
    solicitud_directa=False,
    aplicar_con_aprobador=aplicar_liquidacion,
    solicitud_unica=True,
    cancelar_por_revocacion=False,
)


def solicitar_aplicacion(conn: Connection, id_red: int, id_liquidacion: int) -> None:
    """Falla con 404/409 antes de crear la solicitud si no hay nada que aplicar."""
    with conn.begin():
        fila = (
            conn.execute(
                text(
                    "SELECT IdRed, Estado FROM ATM.LiquidacionRed "
                    "WHERE IdLiquidacionRed = :id"
                ),
                {"id": id_liquidacion},
            )
            .mappings()
            .one_or_none()
        )
    if fila is None or fila["IdRed"] != id_red:
        raise problema(404, "LIQUIDACION_NO_ENCONTRADA", "La liquidación no existe.")
    estado = fila["Estado"]
    if estado != "Importada":
        raise problema(
            409, "LIQUIDACION_YA_APLICADA", "La liquidación ya se aplicó; no se repite."
        )


# ---------------------------------------------------------------------------
# Consulta de partidas
# ---------------------------------------------------------------------------


def listar_partidas(
    conn: Connection,
    estado: str | None,
    id_red: int | None,
    sentido: str | None,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    filtros = {"estado": estado, "red": id_red, "sentido": sentido}
    with conn.begin():
        total = conn.scalar(_CONTAR_PARTIDAS, filtros)
        filas = conn.execute(
            _LISTAR_PARTIDAS,
            {**filtros, "desde": (page - 1) * page_size, "limite": page_size},
        ).mappings()
        items = [
            {
                "idPartidaRed": f["IdPartidaRed"],
                "idRed": f["IdRed"],
                "codigoRed": f["CodigoRed"],
                "sentido": f["Sentido"],
                "referencia": f["Referencia"],
                "monto": f["Monto"],
                "fecha": f["Fecha"],
                "estado": f["Estado"],
                "idTransaccion": f["IdTransaccion"],
                "idLiquidacionRed": f["IdLiquidacionRed"],
            }
            for f in filas
        ]
        abiertas = conn.execute(
            text(
                """
                SELECT p.IdRed, r.CodigoRed,
                       SUM(CASE WHEN p.Sentido = 'C' THEN p.Monto ELSE 0 END) AS PorCobrar,
                       SUM(CASE WHEN p.Sentido = 'P' THEN p.Monto ELSE 0 END) AS PorPagar
                FROM ATM.PartidaRed AS p
                JOIN ProductosFinancieros.Red AS r ON r.IdRed = p.IdRed
                WHERE p.Estado = 'Abierta'
                GROUP BY p.IdRed, r.CodigoRed ORDER BY p.IdRed
                """
            )
        ).mappings()
        abiertas_por_red = [
            {
                "idRed": a["IdRed"],
                "codigoRed": a["CodigoRed"],
                "porCobrar": a["PorCobrar"],
                "porPagar": a["PorPagar"],
            }
            for a in abiertas
        ]
    return {
        "items": items,
        "page": page,
        "pageSize": page_size,
        "total": total or 0,
        "abiertasPorRed": abiertas_por_red,
    }


# ---------------------------------------------------------------------------
# Verificación del cierre diario
# ---------------------------------------------------------------------------

_SALDO_Y_PARTIDAS = """
SELECT c.CodigoCuenta,
       COALESCE((SELECT SUM(CASE WHEN m.TipoMovimiento = :lado THEN m.Monto ELSE -m.Monto END)
                 FROM Contabilidad.MovimientosContables AS m
                 JOIN Contabilidad.AsientoContable AS a
                   ON a.IdAsientoContable = m.IdAsientoContable
                 WHERE m.IdCuentaContable = c.IdCuentaContable
                   AND a.Estado IN ('CONTABILIZADO', 'REVERSADO')
                   AND a.FechaAsiento <= :fecha), 0) AS Saldo
FROM Contabilidad.CuentasContables AS c
WHERE c.CodigoCuenta = :cuenta
"""

_ABIERTAS_AL_DIA = """
SELECT p.IdRed, r.CodigoRed, SUM(p.Monto) AS Total
FROM ATM.PartidaRed AS p
JOIN ProductosFinancieros.Red AS r ON r.IdRed = p.IdRed
LEFT JOIN ATM.LiquidacionRed AS l ON l.IdLiquidacionRed = p.IdLiquidacionRed
WHERE p.Sentido = :sentido AND p.Fecha <= :fecha
  AND (p.Estado = 'Abierta' OR l.FechaContableAplicacion > :fecha)
GROUP BY p.IdRed, r.CodigoRed ORDER BY p.IdRed
"""


def verificar_cuentas(conn: Connection, fecha: date) -> list[dict[str, Any]]:
    """Por cuenta de control: saldo al cierre del día, suma de partidas abiertas y
    desglose por red. `diferencia` distinta de cero detiene el cierre."""
    informe = []
    for cuenta, sentido, lado in (
        (CUENTA_POR_COBRAR, "C", "DEBITO"),
        (CUENTA_POR_PAGAR, "P", "CREDITO"),
    ):
        saldo = Decimal(
            conn.scalar(
                text(_SALDO_Y_PARTIDAS),
                {"cuenta": cuenta, "lado": lado, "fecha": fecha},
            )
            or 0
        )
        por_red = [
            {"idRed": f["IdRed"], "codigoRed": f["CodigoRed"], "monto": f["Total"]}
            for f in conn.execute(
                text(_ABIERTAS_AL_DIA), {"sentido": sentido, "fecha": fecha}
            ).mappings()
        ]
        partidas = sum((Decimal(x["monto"]) for x in por_red), Decimal(0))
        informe.append(
            {
                "cuenta": cuenta,
                "saldo": saldo,
                "partidasAbiertas": partidas,
                "diferencia": saldo - partidas,
                "porRed": por_red,
            }
        )
    return informe


def _verificar_cierre(conn: Connection, dia: cierre_diario.Dia) -> Resultado:
    if conn.scalar(text("SELECT OBJECT_ID(N'ATM.PartidaRed', N'U')")) is None:
        return Resultado(
            "NO_DISPONIBLE", None, "Las partidas de redes no están en esta base."
        )
    informe = verificar_cuentas(conn, dia.fecha)
    fallidas = [x for x in informe if x["diferencia"] != 0]
    if not fallidas:
        return Resultado(
            "OK", 0, "Los saldos de redes coinciden con sus partidas abiertas."
        )
    detalle_ = "; ".join(
        f"{x['cuenta']}: saldo {x['saldo']} y partidas {x['partidasAbiertas']}"
        for x in fallidas
    )
    return Resultado(
        "FALLIDO", len(fallidas), f"Diferencia con partidas de redes. {detalle_}"
    )


PASO_DIA = cierre_diario.Paso(
    PASO_CIERRE, "Saldos de redes contra partidas abiertas", _verificar_cierre
)


def registrar() -> None:
    """Agrega la verificación al cierre diario, una sola vez."""
    if all(p.codigo != PASO_CIERRE for p in cierre_diario.PASOS):
        cierre_diario.registrar_paso(PASO_DIA)


registrar()
