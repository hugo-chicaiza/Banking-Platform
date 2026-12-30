"""PAR-I08.3 · Generación programada de archivos con destino simulado.

El archivo se arma completo antes de enviarlo. Su nombre depende de la última corrida
correcta: un reintento usa el mismo y no se envía dos veces. Si falla, queda el lote
FALLIDO y el responsable recibe un solo aviso por archivo."""

import hashlib
import io
import json
import logging
import zipfile
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from xml.sax.saxutils import escape  # nosec B406 - solo escapa texto de salida

from sqlalchemy import Connection, text

from app.core.config.logs import trace_id_actual
from app.core.database.db import get_engine
from app.core.tareas.cadencia import Cadencia, cada, diaria, vencida
from app.core.tareas.ejecutor import Conteo
from app.modules.notificaciones.modelos import Aviso
from app.modules.notificaciones.service import encolar

logger = logging.getLogger(__name__)

MAX_FILAS_EXPORTADAS = 100_000
# proceso -> campos que se pueden exportar
EXPORTABLES: dict[str, tuple[str, ...]] = {
    "CUENTAS": (
        "numeroCuenta",
        "idCliente",
        "idSubProducto",
        "idAgencia",
        "estado",
        "saldo",
        "fechaApertura",
    ),
}
_EXTENSION = {"JSON": "json", "XML": "xml", "EXCEL": "xlsx"}


def _filas_cuentas(conn: Connection) -> list[dict[str, Any]]:
    consulta = text(
        "SELECT TOP (:max) NumeroCuenta AS numeroCuenta, IdCliente AS idCliente, "
        "IdSubProducto AS idSubProducto, IdAgencia AS idAgencia, Estado AS estado, "
        "Saldo AS saldo, FechaApertura AS fechaApertura "
        "FROM Cuentas.Cuenta ORDER BY IdCuenta"
    )
    filas = conn.execute(consulta, {"max": MAX_FILAS_EXPORTADAS + 1}).mappings().all()
    if len(filas) > MAX_FILAS_EXPORTADAS:
        raise ValueError("demasiadas filas")
    return [dict(f) for f in filas]


_ORIGEN = {"CUENTAS": _filas_cuentas}
_HOJA = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_RELACIONES = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PAQUETE = "http://schemas.openxmlformats.org/package/2006"
_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml"


def _columna(n: int) -> str:
    letras = ""
    while n:
        n, resto = divmod(n - 1, 26)
        letras = chr(65 + resto) + letras
    return letras


def _excel(columnas: list[str], filas: list[list[str]]) -> bytes:
    hoja = "".join(
        f'<row r="{n}">'
        + "".join(
            f'<c r="{_columna(c)}{n}" t="inlineStr"><is><t>{escape(v)}</t></is></c>'
            for c, v in enumerate(fila, start=1)
        )
        + "</row>"
        for n, fila in enumerate([columnas, *filas], start=1)
    )
    partes = {
        "[Content_Types].xml": (
            f'<Types xmlns="{_PAQUETE}/content-types">'
            '<Default Extension="rels" ContentType='
            '"application/vnd.openxmlformats-package.relationships+xml"/>'
            f'<Override PartName="/xl/workbook.xml" ContentType="{_MIME}.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" '
            f'ContentType="{_MIME}.worksheet+xml"/></Types>'
        ),
        "_rels/.rels": (
            f'<Relationships xmlns="{_PAQUETE}/relationships"><Relationship Id="r1" '
            f'Type="{_RELACIONES}/officeDocument" Target="xl/workbook.xml"/></Relationships>'
        ),
        "xl/workbook.xml": (
            f'<workbook xmlns="{_HOJA}" xmlns:r="{_RELACIONES}"><sheets>'
            '<sheet name="Datos" sheetId="1" r:id="r1"/></sheets></workbook>'
        ),
        "xl/_rels/workbook.xml.rels": (
            f'<Relationships xmlns="{_PAQUETE}/relationships"><Relationship Id="r1" '
            f'Type="{_RELACIONES}/worksheet" Target="worksheets/sheet1.xml"/>'
            "</Relationships>"
        ),
        "xl/worksheets/sheet1.xml": (
            f'<worksheet xmlns="{_HOJA}"><sheetData>{hoja}</sheetData></worksheet>'
        ),
    }
    salida = io.BytesIO()
    with zipfile.ZipFile(salida, "w", zipfile.ZIP_DEFLATED) as libro:
        for nombre, contenido in partes.items():
            libro.writestr(nombre, contenido)
    return salida.getvalue()


def escribir(formato: str, columnas: list[str], filas: list[dict[str, Any]]) -> bytes:
    """El mismo contenido que sabe leer `formatos.leer`."""
    textos = [["" if f.get(c) is None else str(f[c]) for c in columnas] for f in filas]
    if formato == "EXCEL":
        return _excel(columnas, textos)
    if formato == "JSON":
        datos = [dict(zip(columnas, fila)) for fila in textos]
        return json.dumps(datos, ensure_ascii=False).encode()
    cuerpo = "".join(
        "<fila>"
        + "".join(f"<{c}>{escape(v)}</{c}>" for c, v in zip(columnas, fila))
        + "</fila>"
        for fila in textos
    )
    return f'<?xml version="1.0" encoding="utf-8"?><lote>{cuerpo}</lote>'.encode()


def totales(filas: list[dict[str, Any]], columnas: list[str]) -> str:
    sumas = {
        c: str(sum((Decimal(str(f.get(c) or 0)) for f in filas), Decimal(0)))
        for c in columnas
    }
    return json.dumps({"filas": len(filas), **sumas})


def enviar(nombre: str, contenido: bytes) -> None:
    """Destino simulado (PAR-I08): no sale nada del sistema."""
    logger.info("lote: envío simulado archivo=%s bytes=%d", nombre, len(contenido))


_PROGRAMACIONES = text(
    "SELECT p.IdProgramacion, p.CadaMinutos, p.HoraDiaria, p.IdUsuarioResponsable, "
    "p.UltimaEjecucionUtc, d.IdDefinicion, d.Codigo, d.Proceso, d.Formato, d.Columnas, "
    "d.TotalesControl FROM Sistema.ArchivoProgramacion AS p "
    "JOIN Sistema.ArchivoDefinicion AS d ON d.IdDefinicion = p.IdDefinicion "
    "WHERE p.Activa = 1 AND d.Activa = 1 AND d.Sentido = 'EXPORTAR' "
    "ORDER BY p.IdProgramacion"
)


def _cadencia(p: Any) -> Cadencia:
    if p.CadaMinutos is not None:
        return cada(p.CadaMinutos * 60)
    return diaria(p.HoraDiaria.strftime("%H:%M"))


def nombre_archivo(p: Any) -> str:
    desde = p.UltimaEjecucionUtc
    marca = "inicial" if desde is None else desde.strftime("%Y%m%d%H%M%S")
    return f"{p.Codigo}-{p.IdProgramacion}-{marca}.{_EXTENSION[p.Formato]}"


def _guardar(
    conn: Connection,
    p: Any,
    nombre: str,
    estado: str,
    huella: bytes,
    filas: int,
    calculados: str | None,
    causa: str | None,
) -> bool:
    """Una sola fila por archivo; True si es la primera vez que se registra."""
    valores = {
        "def": p.IdDefinicion,
        "nombre": nombre,
        "huella": huella,
        "estado": estado,
        "filas": filas,
        "calculados": calculados,
        "causa": causa,
        "actor": p.IdUsuarioResponsable,
    }
    cambiadas = conn.execute(
        text(
            "UPDATE Sistema.Lote SET Estado = :estado, Huella = :huella, "
            "TotalFilas = :filas, Aplicadas = :filas, TotalesCalculados = :calculados, "
            "Causa = :causa, ProcesadoEnUtc = SYSUTCDATETIME() "
            "WHERE IdDefinicion = :def AND NombreArchivo = :nombre"
        ),
        valores,
    ).rowcount
    if cambiadas:
        return False
    conn.execute(
        text(
            "INSERT Sistema.Lote (IdDefinicion, NombreArchivo, Huella, Estado, "
            "TotalFilas, Aplicadas, TotalesCalculados, Causa, CreadoPor, ProcesadoEnUtc) "
            "VALUES (:def, :nombre, :huella, :estado, :filas, :filas, :calculados, "
            ":causa, :actor, SYSUTCDATETIME())"
        ),
        valores,
    )
    return True


def _generar(conn: Connection, p: Any, ahora: datetime) -> None:
    nombre = nombre_archivo(p)
    columnas = [c["nombre"] for c in json.loads(p.Columnas)]
    filas = _ORIGEN[p.Proceso](conn)
    contenido = escribir(p.Formato, columnas, filas)
    calculados = totales(filas, json.loads(p.TotalesControl or "[]"))
    enviar(nombre, contenido)
    _guardar(
        conn,
        p,
        nombre,
        "PROCESADO",
        hashlib.sha256(contenido).digest(),
        len(filas),
        calculados,
        None,
    )
    conn.execute(
        text(
            "UPDATE Sistema.ArchivoProgramacion SET UltimaEjecucionUtc = :ahora "
            "WHERE IdProgramacion = :id"
        ),
        {"ahora": ahora, "id": p.IdProgramacion},
    )
    conn.commit()


def _fallar(conn: Connection, p: Any, exc: Exception) -> None:
    soporte = trace_id_actual.get()
    logger.error(
        "lote: archivo programado fallido trace_id=%s error=%s",
        soporte,
        type(exc).__name__,
    )
    nombre = nombre_archivo(p)
    causa = (
        f"No se generó o envió ({type(exc).__name__}). Código de soporte: {soporte}."
    )
    if _guardar(conn, p, nombre, "FALLIDO", bytes(32), 0, None, causa):
        encolar(
            conn,
            Aviso(
                clave=f"ARCHIVO:{p.IdProgramacion}:{nombre}"[:100],
                evento="ARCHIVO_PROGRAMADO_FALLIDO",
                categoria="OPERACION",
                asunto="Archivo programado fallido",
                texto=f"El archivo {nombre} no se envió. {causa}",
                id_usuario=p.IdUsuarioResponsable,
            ),
        )
    conn.commit()


def ejecutar(ahora: datetime | None = None) -> Conteo:
    """Las programaciones que tocan, de la entidad en curso. Una fallida no frena a otra."""
    ahora = ahora or datetime.now(UTC).replace(tzinfo=None)
    enviados = errores = 0
    with get_engine("cooperativa").connect() as conn:
        pendientes = [
            p
            for p in conn.execute(_PROGRAMACIONES).all()
            if vencida(_cadencia(p), ahora, p.UltimaEjecucionUtc)
        ]
        conn.commit()
        for p in pendientes:
            try:
                _generar(conn, p, ahora)
                enviados += 1
            except Exception as exc:  # noqa: BLE001 - se avisa y sigue la siguiente
                conn.rollback()
                errores += 1
                _fallar(conn, p, exc)
    return Conteo(len(pendientes), enviados, errores)
