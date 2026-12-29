"""Revisión y publicación de divisiones CIIU en el catálogo compartido."""

import csv
import io
import json
import re
from collections import Counter
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Path, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import Connection, text

from app.core.api.errors import ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.database.db import cooperativa
from app.core.security.auth import Usuario
from app.core.security.operador import auditar, exigir_id_interno
from app.core.security.plataforma import require_administrador_plataforma

COLUMNAS = ("Codigo", "Descripcion", "Seccion", "Version", "Desde", "Hasta")
MAX_BYTES = 256 * 1024
MAX_FILAS = 500
TABLA = "Catalogo.ImportacionCiiu"
AdministradorPlataforma = Annotated[Usuario, Depends(require_administrador_plataforma)]
Db = Annotated[Connection, Depends(cooperativa)]
IdCarga = Annotated[int, Path(ge=1, le=2147483647)]
router = APIRouter(prefix="/ciiu/importaciones", route_class=ProblemDetailsRoute)


def _archivo_invalido() -> Exception:
    return problema(
        422,
        "ARCHIVO_CIIU_INVALIDO",
        "Use un CSV UTF-8 con las columnas Codigo, Descripcion, Seccion, Version, Desde y Hasta.",
    )


def _fecha(valor: str) -> date:
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", valor):
        raise ValueError("formato de fecha")
    return date.fromisoformat(valor)


def _error(fila: dict[str, Any]) -> str | None:
    nombre = fila["Descripcion"]
    if not re.fullmatch(r"[0-9]{2}", fila["Codigo"]) or fila["Codigo"] == "00":
        return "CODIGO_INVALIDO"
    if (
        not nombre
        or len(nombre) > 200
        or nombre.startswith(("=", "+", "-", "@"))
        or any(ord(caracter) < 32 for caracter in nombre)
    ):
        return "DESCRIPCION_INVALIDA"
    if not re.fullmatch(r"[A-U]", fila["Seccion"]):
        return "SECCION_INVALIDA"
    if not re.fullmatch(r"[0-9]{1,2}\.[0-9]{1,2}", fila["Version"]):
        return "VERSION_INVALIDA"
    try:
        desde = _fecha(fila["Desde"])
        if fila["Hasta"] and _fecha(fila["Hasta"]) < desde:
            return "VIGENCIA_INVALIDA"
    except ValueError:
        return "VIGENCIA_INVALIDA"
    return None


def leer_csv(nombre: str, contenido: bytes) -> list[dict[str, Any]]:
    if (
        len(nombre) > 200
        or not nombre.lower().endswith(".csv")
        or "/" in nombre
        or "\\" in nombre
        or len(contenido) > MAX_BYTES
    ):
        raise _archivo_invalido()
    try:
        contenido_texto = contenido.decode("utf-8-sig", errors="strict")
        if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", contenido_texto):
            raise _archivo_invalido()
        lector = csv.reader(io.StringIO(contenido_texto, newline=""), strict=True)
        if tuple(next(lector, ())) != COLUMNAS:
            raise _archivo_invalido()
        filas: list[dict[str, Any]] = []
        while True:
            numero = lector.line_num + 1
            valores = next(lector, None)
            if valores is None:
                break
            if len(valores) != len(COLUMNAS) or len(filas) >= MAX_FILAS:
                raise _archivo_invalido()
            filas.append(
                {"fila": numero, **dict(zip(COLUMNAS, map(str.strip, valores)))}
            )
    except (UnicodeError, csv.Error):
        raise _archivo_invalido() from None
    if not filas:
        raise _archivo_invalido()
    return filas


_CATALOGO = text("""
    SELECT IdActividadEconomica AS Id,CodigoCIIU AS Codigo,VersionCIIU AS Version,
           Descripcion,Nivel,IdActividadPadre AS Padre,Estado,
           VigenciaDesde AS Desde,VigenciaHasta AS Hasta
    FROM Catalogo.ActividadEconomica WITH (UPDLOCK,HOLDLOCK)
    WHERE VersionCIIU=:version
""")


def _revisar(conn: Connection, filas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    versiones = {fila["Version"] for fila in filas}
    if len(versiones) != 1:
        raise problema(422, "VERSION_CIIU_MULTIPLE", "Cargue una sola versión por CSV.")
    registros = conn.execute(_CATALOGO, {"version": next(iter(versiones))}).mappings()
    por_codigo = {fila["Codigo"]: fila for fila in registros}
    nombres_existentes = {
        (fila["Padre"], fila["Descripcion"].casefold()) for fila in por_codigo.values()
    }
    codigos = Counter(fila["Codigo"] for fila in filas)
    nombres = Counter(
        (fila["Seccion"], fila["Descripcion"].casefold()) for fila in filas
    )
    resultado = []
    for fila in filas:
        padre = por_codigo.get(fila["Seccion"])
        error = _error(fila)
        if error is None:
            if (
                codigos[fila["Codigo"]] > 1
                or nombres[(fila["Seccion"], fila["Descripcion"].casefold())] > 1
            ):
                error = "FILA_DUPLICADA"
            elif padre is None or padre["Nivel"] != 1 or padre["Estado"] != "A":
                error = "SECCION_NO_DISPONIBLE"
            elif fila["Codigo"] in por_codigo:
                error = "CODIGO_YA_EXISTE"
            elif (padre["Id"], fila["Descripcion"].casefold()) in nombres_existentes:
                error = "DESCRIPCION_YA_EXISTE"
            elif _fecha(fila["Desde"]) < padre["Desde"] or (
                padre["Hasta"]
                and (not fila["Hasta"] or _fecha(fila["Hasta"]) > padre["Hasta"])
            ):
                error = "VIGENCIA_FUERA_DE_SECCION"
        resultado.append({**fila, "error": error})
    return resultado


def _crear(
    conn: Connection, id_actor: int, filas: list[dict[str, Any]]
) -> dict[str, Any]:
    with conn.begin():
        revision = _revisar(conn, filas)
        id_carga = conn.execute(
            text("""
                INSERT Catalogo.ImportacionCiiu(CargadoPor,Revision)
                OUTPUT inserted.IdImportacion VALUES(:actor,:revision)
            """),
            {"actor": id_actor, "revision": json.dumps(revision, ensure_ascii=False)},
        ).scalar_one()
    return {"idImportacion": id_carga, "filas": revision}


@router.post("", status_code=201)
async def preparar(
    request: Request,
    usuario: AdministradorPlataforma,
    conn: Db,
    nombre: Annotated[str, Header(alias="X-Nombre-Archivo")] = "",
) -> dict[str, Any]:
    if (
        request.headers.get("content-type", "").split(";")[0].strip().lower()
        != "text/csv"
    ):
        raise _archivo_invalido()
    archivo = bytearray()
    async for parte in request.stream():
        if len(archivo) + len(parte) > MAX_BYTES:
            raise _archivo_invalido()
        archivo.extend(parte)
    filas = leer_csv(nombre, bytes(archivo))
    return await run_in_threadpool(
        _crear, conn, exigir_id_interno(usuario.interno()), filas
    )


_CARGA = text("""
    SELECT Revision,AplicadaUtc FROM Catalogo.ImportacionCiiu WITH (UPDLOCK,HOLDLOCK)
    WHERE IdEntidad=CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))
      AND IdImportacion=:id AND CargadoPor=:actor
""")

_INSERT = text("""
    INSERT Catalogo.ActividadEconomica
        (Descripcion,AreaActividad,Estado,FechaRegistro,CodigoCIIU,Nivel,IdActividadPadre,
         VersionCIIU,VigenciaDesde,VigenciaHasta)
    SELECT :Descripcion,AreaActividad,'A',SYSDATETIME(),:Codigo,2,IdActividadEconomica,
           :Version,:Desde,:Hasta
    FROM Catalogo.ActividadEconomica
    WHERE CodigoCIIU=:Seccion AND VersionCIIU=:Version AND Nivel=1
""")


@router.post("/{id_carga}/aplicar")
def aplicar(
    id_carga: IdCarga, request: Request, usuario: AdministradorPlataforma, conn: Db
) -> dict[str, int]:
    with (
        auditar(
            "ACTUALIZAR",
            TABLA,
            usuario,
            ip_cliente(request.scope),
            "Publicación de divisiones CIIU",
            str(id_carga),
            solo_fallos=True,
        ) as evento,
        conn.begin(),
    ):
        params = {"id": id_carga, "actor": exigir_id_interno(usuario.interno())}
        carga = conn.execute(_CARGA, params).mappings().one_or_none()
        if carga is None:
            raise problema(404, "CARGA_CIIU_NO_ENCONTRADA", "La carga no existe.")
        filas = json.loads(carga["Revision"])
        if carga["AplicadaUtc"] is not None:
            return {"filasAplicadas": len(filas)}
        if any(fila["error"] for fila in filas):
            raise problema(
                422, "CARGA_CIIU_CON_ERRORES", "Corrija el CSV y vuelva a cargarlo."
            )
        if _revisar(conn, filas) != filas:
            raise problema(
                409, "CATALOGO_CIIU_CAMBIO", "Revise una nueva carga antes de publicar."
            )
        for fila in filas:
            conn.execute(
                _INSERT,
                {
                    **fila,
                    "Desde": _fecha(fila["Desde"]),
                    "Hasta": _fecha(fila["Hasta"]) if fila["Hasta"] else None,
                },
            )
        conn.execute(
            text("""
                UPDATE Catalogo.ImportacionCiiu SET AplicadaUtc=SYSUTCDATETIME()
                WHERE IdEntidad=CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))
                  AND IdImportacion=:id AND CargadoPor=:actor AND AplicadaUtc IS NULL
            """),
            params,
        )
        evento.confirmar(
            conn, cambios={"filas": len(filas), "version": filas[0]["Version"]}
        )
    return {"filasAplicadas": len(filas)}
