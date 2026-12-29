"""Revisión y publicación del catálogo geográfico común."""

import csv
import io
import re
from collections import Counter
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import TypeAdapter
from sqlalchemy import Connection, text

from app.core.api.errors import ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa
from app.core.security.auth import Usuario
from app.core.security.operador import auditar, exigir_id_interno
from app.core.security.plataforma import require_administrador_plataforma
from app.modules.catalogos.service import hoy

_COLUMNAS = ("Codigo", "Nombre", "Edicion", "Desde", "Hasta")
_MAX_BYTES = 512 * 1024
_MAX_FILAS = 3000
_TABLA = "Catalogo.ImportacionGeografia"
AdministradorPlataforma = Annotated[Usuario, Depends(require_administrador_plataforma)]
Db = Annotated[Connection, Depends(cooperativa)]
IdCarga = Annotated[int, Path(ge=1, le=2147483647)]
router = APIRouter(prefix="/geografia/importaciones", route_class=ProblemDetailsRoute)


class FilaGeografia(CamelModel):
    fila: int
    codigo: str
    nombre: str
    edicion: str
    desde: str
    hasta: str
    error: str | None = None


class RevisionGeografia(CamelModel):
    id_importacion: int
    filas: list[FilaGeografia]


class PublicacionGeografia(CamelModel):
    filas_aplicadas: int


_FILAS = TypeAdapter(list[FilaGeografia])
_ULTIMAS = text("""
    SELECT Codigo, Edicion, VigenciaDesde FROM Catalogo.Canton WITH (UPDLOCK,HOLDLOCK)
""")
_CREAR_CARGA = text("""
    INSERT Catalogo.ImportacionGeografia (CargadoPor,Revision)
    OUTPUT inserted.IdImportacion VALUES (:actor,:revision)
""")
_CARGA = text("""
    SELECT Revision,AplicadaUtc FROM Catalogo.ImportacionGeografia WITH (UPDLOCK,HOLDLOCK)
    WHERE IdEntidad=CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))
      AND IdImportacion=:id AND CargadoPor=:actor
""")
_APLICADA = text("""
    UPDATE Catalogo.ImportacionGeografia SET AplicadaUtc=SYSUTCDATETIME()
    WHERE IdEntidad=CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))
      AND IdImportacion=:id AND CargadoPor=:actor AND AplicadaUtc IS NULL
""")
_CERRAR = text("""
    UPDATE Catalogo.Canton SET VigenciaHasta=DATEADD(day,-1,:desde)
    WHERE Codigo=:codigo AND VigenciaDesde<:desde
      AND (VigenciaHasta IS NULL OR VigenciaHasta>=:desde)
""")
_CANTON = text("""
    INSERT Catalogo.Canton (Codigo,Nombre,Edicion,VigenciaDesde,VigenciaHasta)
    VALUES (:codigo,:nombre,:edicion,:desde,:hasta)
""")
_PARROQUIA = text("""
    INSERT Catalogo.Parroquia
        (Codigo,Nombre,CodigoCanton,VigenciaDesdeCanton,VigenciaDesde,VigenciaHasta)
    VALUES (:codigo,:nombre,:canton,:desde,:desde,:hasta)
""")


def _archivo_invalido() -> Exception:
    return problema(
        422,
        "ARCHIVO_GEOGRAFIA_INVALIDO",
        "Use un CSV UTF-8 con las columnas Codigo, Nombre, Edicion, Desde y Hasta.",
    )


def leer_csv(nombre: str, contenido: bytes) -> list[FilaGeografia]:
    if (
        not nombre.lower().endswith(".csv")
        or len(nombre) > 200
        or "/" in nombre
        or "\\" in nombre
    ):
        raise _archivo_invalido()
    if len(contenido) > _MAX_BYTES:
        raise _archivo_invalido()
    try:
        codigo = contenido.decode("utf-8-sig", errors="strict")
        lector = csv.reader(io.StringIO(codigo, newline=""), strict=True)
        if tuple(next(lector, ())) != _COLUMNAS:
            raise _archivo_invalido()
        filas = []
        for valores in lector:
            if len(filas) >= _MAX_FILAS or len(valores) != len(_COLUMNAS):
                raise _archivo_invalido()
            dpa, etiqueta, edicion, desde, hasta = (v.strip() for v in valores)
            filas.append(
                FilaGeografia(
                    fila=lector.line_num,
                    codigo=dpa,
                    nombre=etiqueta,
                    edicion=edicion,
                    desde=desde,
                    hasta=hasta,
                )
            )
    except (UnicodeError, csv.Error):
        raise _archivo_invalido() from None
    if not filas:
        raise _archivo_invalido()
    return filas


def _error(fila: FilaGeografia) -> str | None:
    if not re.fullmatch(r"[0-9]{4}(?:[0-9]{2})?", fila.codigo) or "00" in (
        fila.codigo[:2],
        fila.codigo[2:4],
        fila.codigo[4:],
    ):
        return "CODIGO_GEOGRAFIA_INVALIDO"
    if (
        not fila.nombre
        or len(fila.nombre.encode("utf-16-le")) // 2 > 160
        or fila.nombre.startswith(("=", "+", "-", "@"))
        or any(ord(c) < 32 or 127 <= ord(c) < 160 for c in fila.nombre)
    ):
        return "NOMBRE_GEOGRAFIA_INVALIDO"
    if not re.fullmatch(r"(?:19|20)[0-9]{2}", fila.edicion):
        return "EDICION_GEOGRAFIA_INVALIDA"
    try:
        inicio = date.fromisoformat(fila.desde)
        fin = date.fromisoformat(fila.hasta) if fila.hasta else None
    except ValueError:
        return "VIGENCIA_GEOGRAFIA_INVALIDA"
    if (
        fila.desde != inicio.isoformat()
        or fin
        and (fila.hasta != fin.isoformat() or fin < inicio)
    ):
        return "VIGENCIA_GEOGRAFIA_INVALIDA"
    return None


def revisar(conn: Connection, filas: list[FilaGeografia]) -> list[FilaGeografia]:
    lotes = {(fila.edicion, fila.desde, fila.hasta) for fila in filas}
    if len(lotes) != 1:
        raise problema(
            422,
            "EDICION_GEOGRAFIA_MULTIPLE",
            "Usa una edición y un periodo por archivo.",
        )
    actuales = {}
    for registro in conn.execute(_ULTIMAS).mappings():
        anterior = actuales.get(registro["Codigo"])
        if anterior is None or registro["VigenciaDesde"] > anterior["VigenciaDesde"]:
            actuales[registro["Codigo"]] = registro
    codigos = Counter(f.codigo for f in filas)
    resultado = []
    for fila in filas:
        error = _error(fila)
        if error is None:
            previo = actuales.get(fila.codigo)
            if codigos[fila.codigo] != 1:
                error = "CODIGO_GEOGRAFIA_DUPLICADO"
            elif len(fila.codigo) == 6 and codigos[fila.codigo[:4]] != 1:
                error = "CANTON_GEOGRAFIA_FALTANTE"
            elif len(fila.codigo) == 4 and codigos[fila.codigo + "50"] != 1:
                error = "CABECERA_GEOGRAFIA_FALTANTE"
            elif previo is not None and (
                int(fila.edicion) <= previo["Edicion"]
                or date.fromisoformat(fila.desde) <= previo["VigenciaDesde"]
                or date.fromisoformat(fila.desde) < hoy()
            ):
                error = "EDICION_GEOGRAFIA_NO_POSTERIOR"
        resultado.append(fila.model_copy(update={"error": error}))
    return resultado


def _guardar_revision(
    conn: Connection, actor: int, filas: list[FilaGeografia]
) -> RevisionGeografia:
    with conn.begin():
        revision = revisar(conn, filas)
        id_ = conn.execute(
            _CREAR_CARGA,
            {"actor": actor, "revision": _FILAS.dump_json(revision).decode("utf-8")},
        ).scalar_one()
    return RevisionGeografia(id_importacion=id_, filas=revision)


@router.post("", status_code=201)
async def preparar(
    request: Request,
    usuario: AdministradorPlataforma,
    conn: Db,
    nombre: Annotated[str, Header(alias="X-Nombre-Archivo")] = "",
) -> RevisionGeografia:
    if (
        request.headers.get("content-type", "").split(";")[0].strip().lower()
        != "text/csv"
    ):
        raise _archivo_invalido()
    archivo = bytearray()
    async for parte in request.stream():
        if len(archivo) + len(parte) > _MAX_BYTES:
            raise _archivo_invalido()
        archivo.extend(parte)
    filas = leer_csv(nombre, bytes(archivo))
    return await run_in_threadpool(
        _guardar_revision, conn, exigir_id_interno(usuario.interno()), filas
    )


def _publicar(conn: Connection, filas: list[FilaGeografia]) -> None:
    lote = [
        {
            "codigo": f.codigo,
            "nombre": f.nombre,
            "edicion": int(f.edicion),
            "desde": date.fromisoformat(f.desde),
            "hasta": date.fromisoformat(f.hasta) if f.hasta else None,
            "canton": f.codigo[:4],
        }
        for f in filas
    ]
    cantones = [f for f in lote if f["codigo"] == f["canton"]]
    parroquias = [f for f in lote if f["codigo"] != f["canton"]]
    conn.execute(_CERRAR, cantones)
    conn.execute(_CANTON, cantones)
    conn.execute(_PARROQUIA, parroquias)


@router.post("/{id_carga}/aplicar")
def aplicar(
    id_carga: IdCarga,
    request: Request,
    usuario: AdministradorPlataforma,
    conn: Db,
) -> PublicacionGeografia:
    with (
        auditar(
            "ACTUALIZAR",
            _TABLA,
            usuario,
            ip_cliente(request.scope),
            "Publicación de edición geográfica",
            str(id_carga),
            solo_fallos=True,
        ) as evento,
        conn.begin(),
    ):
        params = {"id": id_carga, "actor": exigir_id_interno(usuario.interno())}
        carga = conn.execute(_CARGA, params).mappings().one_or_none()
        if carga is None:
            raise problema(404, "CARGA_GEOGRAFIA_NO_ENCONTRADA", "La carga no existe.")
        filas = _FILAS.validate_json(carga["Revision"])
        if carga["AplicadaUtc"] is None:
            if any(fila.error for fila in filas):
                raise problema(
                    422,
                    "CARGA_GEOGRAFIA_CON_ERRORES",
                    "Corrige y vuelve a revisar el CSV.",
                )
            if revisar(conn, filas) != filas:
                raise problema(
                    409,
                    "CATALOGO_GEOGRAFIA_CAMBIO",
                    "Revisa una nueva carga antes de publicar.",
                )
            _publicar(conn, filas)
            conn.execute(_APLICADA, params)
            evento.confirmar(
                conn, cambios={"filas": len(filas), "edicion": filas[0].edicion}
            )
    return PublicacionGeografia(filas_aplicadas=len(filas))
