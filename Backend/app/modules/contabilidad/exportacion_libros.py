"""#455 (E4-02/E4-05) · Exportación del libro diario y del mayor en CSV y PDF.

- Exige `org-exportar` además del rol contable, como los demás listados.
- Topes de filas: los parámetros REP_FILAS_MAX_CSV y REP_FILAS_MAX_PDF (E8-03). Se lee
  una fila más que el tope para saber si se pasa, sin contar todo el libro.
- CSV: UTF-8 con BOM (Excel reconoce las tildes) y separador `;`. Las celdas de texto que
  una hoja de cálculo ejecutaría como fórmula salen con `'` delante (ASVS 1.2.10).
- La auditoría se confirma antes de entregar el archivo (ASVS 16.2.5): si no se puede
  registrar, no se entrega.
"""

import csv
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from io import StringIO
from typing import Any, Literal

from fastapi import Response
from sqlalchemy import Connection

from app.core import pdf as pdf_tool
from app.core.api.errors import problema
from app.core.csv import autorizar, celda_csv
from app.core.database.db import get_engine
from app.core.pdf.documento import Alineacion
from app.core.security import exportaciones
from app.core.security.audit import EventoAuditoria, registrar_en_transaccion
from app.core.security.auth import Usuario
from app.core.security.operador import exigir_id_interno
from app.modules.contabilidad import libros, repository, service
from app.modules.parametros import general

Formato = Literal["csv", "pdf"]
# Código ya catalogado en Auditoria.TipoEvento (E8-03)
EVENTO = "REP_EXPORTACION"
PARAMETRO_TOPE: dict[Formato, str] = {
    "csv": "REP_FILAS_MAX_CSV",
    "pdf": "REP_FILAS_MAX_PDF",
}
_ECUADOR = timezone(timedelta(hours=-5))
_CERO = Decimal("0.00")


@dataclass(frozen=True)
class Columna:
    """`ancho` es el del PDF; None = solo sale en el CSV."""

    clave: str
    titulo: str
    ancho: float | None = None
    alineacion: Alineacion = "L"


@dataclass(frozen=True)
class Libro:
    nombre: str
    titulo: str
    tabla: str
    id_registro: str | None
    desde: date
    hasta: date
    filtros: dict[str, Any]
    encabezado: list[tuple[str, Any]]
    columnas: Sequence[Columna]
    filas: list[dict[str, Any]]
    totales: list[tuple[str, Any]]


# Anchos en mm sobre los 190 útiles de la hoja A4: la fecha, el código de cuenta de 10
# dígitos y los importes caben sin partirse en dos renglones
_COLUMNAS_DIARIO = (
    Columna("fecha_asiento", "Fecha", 21),
    Columna("numero_asiento", "Asiento", 24),
    Columna("origen", "Origen"),
    Columna("estado", "Estado"),
    Columna("concepto", "Concepto", 33),
    Columna("codigo_cuenta", "Cuenta", 22),
    Columna("nombre_cuenta", "Nombre de la cuenta", 26),
    Columna("id_agencia", "Agencia", 17),
    Columna("debito", "Débito", 23.5, "R"),
    Columna("credito", "Crédito", 23.5, "R"),
)
_COLUMNAS_MAYOR = (
    Columna("fecha_asiento", "Fecha", 21),
    Columna("numero_asiento", "Asiento", 24),
    Columna("concepto", "Concepto", 34),
    Columna("codigo_cuenta", "Cuenta", 22),
    Columna("id_agencia", "Agencia", 17),
    Columna("debito", "Débito", 23.5, "R"),
    Columna("credito", "Crédito", 23.5, "R"),
    Columna("saldo_acumulado", "Saldo", 25, "R"),
)


def _tope(conn: Connection, formato: Formato) -> int:
    hoy = datetime.now(_ECUADOR).date()
    return int(str(general.valor(conn, PARAMETRO_TOPE[formato], hoy)))


def _exigir_tope(cantidad: int, tope: int, formato: Formato) -> None:
    """422 con el código del parámetro que fija el tope (criterio 1)."""
    if cantidad > tope:
        raise problema(
            422,
            PARAMETRO_TOPE[formato],
            f"La exportación supera {tope} filas en {formato.upper()}; use filtros "
            "para acotarla.",
        )


def _linea(fila: dict[str, Any]) -> dict[str, Any]:
    """El importe en su columna (la otra, vacía) y el concepto como en la consulta."""
    es_debito = fila["tipo_movimiento"] == "DEBITO"
    monto = Decimal(fila["monto"]).quantize(_CERO)
    return {
        **fila,
        "concepto": service.concepto_publico(fila["concepto"]),
        "debito": monto if es_debito else None,
        "credito": None if es_debito else monto,
    }


def _suma(filas: list[dict[str, Any]], clave: str) -> Decimal:
    return sum((f[clave] for f in filas if f[clave] is not None), _CERO)


def _csv(libro: Libro) -> bytes:
    salida = StringIO(newline="")
    salida.write("\ufeff")
    escritor = csv.writer(salida, delimiter=";")
    escritor.writerow(c.titulo for c in libro.columnas)
    for fila in libro.filas:
        escritor.writerow(celda_csv(fila[c.clave]) for c in libro.columnas)
    return salida.getvalue().encode("utf-8")


def _texto(valor: Any) -> str:
    if valor is None:
        return ""
    return f"{valor:,.2f}" if isinstance(valor, Decimal) else str(valor)


def _pdf(conn: Connection, usuario: Usuario, libro: Libro, marca: str = "") -> bytes:
    """Encabezado con la entidad, el rango, el usuario y los filtros; el pie repite en
    cada página el usuario y la fecha de emisión."""
    emision = datetime.now(_ECUADOR).strftime("%Y-%m-%d %H:%M")
    doc = pdf_tool.DocumentoPdf(
        libro.titulo,
        institucion=pdf_tool.institucion_actual(conn),
        generado_por=usuario.nombre,
        margenes=(10, 20, 10),
    )
    doc.titulo(libro.titulo)
    if marca:
        doc.subtitulo("SEG-" + marca)
    doc.campos(
        [
            ("Rango", f"{libro.desde} a {libro.hasta}"),
            ("Usuario", usuario.nombre),
            ("Fecha de emisión", f"{emision} (hora de Ecuador)"),
            *((etiqueta, _texto(valor)) for etiqueta, valor in libro.encabezado),
        ]
    )
    columnas = [c for c in libro.columnas if c.ancho is not None]
    doc.tabla(
        [c.titulo for c in columnas],
        [[_texto(fila[c.clave]) for c in columnas] for fila in libro.filas],
        anchos=[c.ancho for c in columnas if c.ancho is not None],
        alineaciones=[c.alineacion for c in columnas],
    )
    doc.campos([(etiqueta, _texto(valor)) for etiqueta, valor in libro.totales])
    return doc.contenido()


def _auditar(usuario: Usuario, ip: str, formato: Formato, libro: Libro) -> None:
    """Quién exportó, con qué filtros y cuántas filas (criterio 3)."""
    evento = EventoAuditoria(
        accion=EVENTO,
        tabla=libro.tabla,
        id_registro=libro.id_registro,
        resultado="Exitoso",
        usuario=exigir_id_interno(usuario.interno()),
        ip=ip,
        descripcion=f"listado={libro.nombre} formato={formato} filas={len(libro.filas)}",
        roles=usuario.roles_texto(),
        sesion=usuario.id_sesion,
        cambios={"filtros": libro.filtros},
    )
    with get_engine("seguridad").begin() as conn:
        registrar_en_transaccion(conn, evento)


def _entregar(
    conn: Connection, usuario: Usuario, ip: str, formato: Formato, libro: Libro
) -> Response:
    marca = exportaciones.controlar(
        usuario,
        ip,
        libro.nombre,
        formato,
        len(libro.filas),
        [libro.filtros, libro.encabezado, libro.filas],
    )
    if isinstance(marca, Response):
        return marca
    contenido = _csv(libro) if formato == "csv" else _pdf(conn, usuario, libro, marca)
    if marca and formato == "csv":
        contenido += f"SEG-{marca}\r\n".encode()
    _auditar(usuario, ip, formato, libro)
    nombre = f"{libro.nombre}_{libro.desde}_{libro.hasta}"
    if formato == "pdf":
        return pdf_tool.respuesta_pdf(contenido, nombre)
    return Response(
        contenido,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{nombre}.csv"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


_ETIQUETAS_DIARIO = {
    "origen": "Origen",
    "id_agencia": "Agencia",
    "estado": "Estado",
    "id_cuenta_contable": "Id de la cuenta",
    "numero_asiento": "Número de asiento",
    "id_transaccion": "Id de la transacción",
    "monto_min": "Monto mínimo",
    "monto_max": "Monto máximo",
    "id_usuario": "Id de quien registró",
}


def diario(
    conn: Connection,
    usuario: Usuario,
    ip: str,
    formato: Formato,
    filtros: dict[str, Any],
) -> Response:
    """Libro diario: una fila por línea de asiento, en orden cronológico. `filtros`
    viene de service.filtros_de_asientos.

    Raises:
        HTTPException 403 SIN_PERMISO, 422 REP_FILAS_MAX_CSV o REP_FILAS_MAX_PDF
    """
    autorizar(usuario)
    tope = _tope(conn, formato)
    filas = [_linea(f) for f in repository.lineas_libro_diario(conn, filtros, tope + 1)]
    _exigir_tope(len(filas), tope, formato)
    usados = {k: v for k, v in filtros.items() if v is not None}
    return _entregar(
        conn,
        usuario,
        ip,
        formato,
        Libro(
            nombre="libro-diario",
            titulo="Libro diario",
            tabla="Contabilidad.AsientoContable",
            id_registro=None,
            desde=filtros["fecha_desde"],
            hasta=filtros["fecha_hasta"],
            filtros=usados,
            encabezado=[
                (etiqueta, usados[clave])
                for clave, etiqueta in _ETIQUETAS_DIARIO.items()
                if clave in usados
            ],
            columnas=_COLUMNAS_DIARIO,
            filas=filas,
            totales=[
                ("Total débitos", _suma(filas, "debito")),
                ("Total créditos", _suma(filas, "credito")),
            ],
        ),
    )


def mayor(
    conn: Connection,
    usuario: Usuario,
    ip: str,
    formato: Formato,
    id_cuenta: int,
    desde: date,
    hasta: date,
    agencia: str | None,
) -> Response:
    """Libro mayor de una cuenta: los mismos movimientos y saldos de CON08Mayor.

    Raises:
        HTTPException 403 SIN_PERMISO, 404 CUENTA_NO_ENCONTRADA, 422 REP_FILAS_MAX_CSV
        o REP_FILAS_MAX_PDF
    """
    autorizar(usuario)
    tope = _tope(conn, formato)
    datos = libros.mayor(conn, id_cuenta, desde, hasta, agencia, 1, tope + 1)
    _exigir_tope(len(datos["movimientos"]), tope, formato)
    codigo = datos["codigo_cuenta"]
    return _entregar(
        conn,
        usuario,
        ip,
        formato,
        Libro(
            nombre=f"libro-mayor-{codigo}",
            titulo="Libro mayor",
            tabla="Contabilidad.CuentasContables",
            id_registro=str(id_cuenta),
            desde=desde,
            hasta=hasta,
            filtros={
                "id_cuenta_contable": id_cuenta,
                "fecha_desde": desde,
                "fecha_hasta": hasta,
                **({"id_agencia": agencia} if agencia else {}),
            },
            encabezado=[
                ("Cuenta", f"{codigo} {datos['nombre_cuenta']}"),
                *([("Agencia", agencia)] if agencia else []),
                ("Saldo inicial", datos["saldo_inicial"]),
            ],
            columnas=_COLUMNAS_MAYOR,
            filas=[_linea(m) for m in datos["movimientos"]],
            totales=[
                ("Total débitos", datos["total_debito"]),
                ("Total créditos", datos["total_credito"]),
                ("Saldo final", datos["saldo_final"]),
            ],
        ),
    )
