"""Publicación versionada de catálogos comunes y revisión privada de sus cargas."""

import csv
import io
import re
from collections import Counter
from datetime import date
from hashlib import sha256
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import Connection, text

from app.core.api.errors import ProblemDetailsRoute, problema, solo_parametros
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa
from app.core.database.entidad import actual
from app.core.security.auth import Usuario, require_roles
from app.core.security.operador import auditar, exigir_id_interno
from app.core.security.plataforma import require_administrador_plataforma
from app.modules.catalogos.service import hoy

router = APIRouter(prefix="/oficiales", route_class=ProblemDetailsRoute)
Db = Annotated[Connection, Depends(cooperativa)]
Administrador = Annotated[Usuario, Depends(require_administrador_plataforma)]
ROLES_LECTURA = ("ADMIN", "ASESOR", "SUPERVISOR")
Lector = Annotated[Usuario, Depends(require_roles(*ROLES_LECTURA))]
Catalogo = Annotated[
    str,
    Path(max_length=64, pattern=r"^(ciiu|profesiones|seps-[a-z0-9]+(?:-[a-z0-9]+)*)$"),
]
IdCarga = Annotated[int, Path(ge=1, le=2147483647)]
_MAX_BYTES = 1024 * 1024
_MAX_FILAS = 5000
_TABLA = "Catalogo.ImportacionOficial"
_FUENTES = {
    "ciiu": {"aplicaciones2.ecuadorencifras.gob.ec", "www.ecuadorencifras.gob.ec"},
    "profesiones": {"gaceta.ces.gob.ec", "www.ces.gob.ec", "siau.senescyt.gob.ec"},
    "seps": {"www.seps.gob.ec", "seps.gob.ec", "estadisticas.seps.gob.ec"},
}


class Fila(CamelModel):
    fila: int
    codigo: str
    nombre: str
    padre: str | None = None
    error: str | None = None


class Edicion(CamelModel):
    catalogo: str
    version: str
    fuente: str
    vigencia_desde: date
    vigencia_hasta: date | None = None


class Lote(CamelModel):
    edicion: Edicion
    filas: list[Fila]


class Revision(Lote):
    id_importacion: int


class Valor(CamelModel):
    codigo: str
    nombre: str
    padre: str | None


class Pagina(CamelModel):
    valores: list[Valor]
    siguiente: str | None


class Publicacion(CamelModel):
    filas_aplicadas: int


_LISTA = text("SELECT DISTINCT Catalogo FROM Catalogo.EdicionOficial ORDER BY Catalogo")
_EDICIONES = text("""
    SELECT Catalogo AS catalogo,Version AS version,Fuente AS fuente,
           VigenciaDesde AS vigencia_desde,VigenciaHasta AS vigencia_hasta
    FROM Catalogo.EdicionOficial WHERE Catalogo=:catalogo ORDER BY VigenciaDesde DESC
""")
_VALORES = text("""
    SELECT TOP (101) v.Codigo AS codigo,v.Nombre AS nombre,v.Padre AS padre
    FROM Catalogo.ValorOficial v
    JOIN Catalogo.EdicionOficial e
      ON e.Catalogo=v.Catalogo AND e.VigenciaDesde=v.VigenciaDesde
    WHERE v.Catalogo=:catalogo AND v.Codigo>:despues
      AND (
          (:version IS NOT NULL AND e.Version=:version) OR
          (:version IS NULL AND e.VigenciaDesde<=:hoy
           AND (e.VigenciaHasta IS NULL OR e.VigenciaHasta>=:hoy))
      )
      AND (:buscar='' OR CHARINDEX(:buscar,v.Codigo)>0 OR CHARINDEX(:buscar,v.Nombre)>0)
    ORDER BY v.Codigo
""")
_CREAR = text("""
    INSERT Catalogo.ImportacionOficial (IdEntidad,CargadoPor,Revision)
    OUTPUT inserted.IdImportacion VALUES (:entidad,:actor,:revision)
""")
_CARGA = text("""
    SELECT Revision,AplicadaUtc FROM Catalogo.ImportacionOficial WITH (UPDLOCK,HOLDLOCK)
    WHERE IdEntidad=CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))
      AND IdImportacion=:id AND CargadoPor=:actor
""")
_APLICADA = text("""
    UPDATE Catalogo.ImportacionOficial SET AplicadaUtc=SYSUTCDATETIME()
    WHERE IdEntidad=CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))
      AND IdImportacion=:id AND CargadoPor=:actor AND AplicadaUtc IS NULL
""")
_ULTIMA = text("""
    SELECT TOP (1) VigenciaDesde FROM Catalogo.EdicionOficial WITH (UPDLOCK,HOLDLOCK)
    WHERE Catalogo=:catalogo ORDER BY VigenciaDesde DESC
""")
_MISMA_VERSION = text("""
    SELECT Huella FROM Catalogo.EdicionOficial
    WHERE Catalogo=:catalogo AND Version=:version
""")
_CERRAR = text("""
    UPDATE Catalogo.EdicionOficial SET VigenciaHasta=DATEADD(day,-1,:vigencia_desde)
    WHERE Catalogo=:catalogo AND VigenciaDesde=:anterior
      AND (VigenciaHasta IS NULL OR VigenciaHasta>=:vigencia_desde)
""")
_EDICION = text("""
    INSERT Catalogo.EdicionOficial
        (Catalogo,VigenciaDesde,VigenciaHasta,Version,Fuente,Huella,Total)
    VALUES (:catalogo,:vigencia_desde,:vigencia_hasta,:version,:fuente,:huella,:total)
""")
_VALOR = text("""
    INSERT Catalogo.ValorOficial (Catalogo,VigenciaDesde,Codigo,Nombre,Padre)
    VALUES (:catalogo,:vigencia_desde,:codigo,:nombre,:padre)
""")


def _archivo_invalido() -> Exception:
    return problema(
        422,
        "CSV_OFICIAL_INVALIDO",
        "Use un CSV UTF-8 con las columnas Codigo, Nombre y Padre.",
    )


def _padre_ciiu(codigo: str) -> str | None:
    if len(codigo) == 1:
        return None
    if len(codigo) == 3:
        return codigo[0]
    if len(codigo) == 7:
        return codigo[:5]
    return codigo[:-1]


def _fila_valida(fila: Fila, familia: str, codigos: Counter[str]) -> str | None:
    if codigos[fila.codigo] != 1:
        return "CODIGO_DUPLICADO"
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,63}", fila.codigo):
        return "CODIGO_INVALIDO"
    if (
        not fila.nombre
        or len(fila.nombre.encode("utf-16-le")) // 2 > 2048
        or fila.nombre.startswith(("=", "+", "-", "@"))
        or any(ord(c) < 32 or 127 <= ord(c) < 160 for c in fila.nombre)
    ):
        return "NOMBRE_INVALIDO"
    if familia == "ciiu":
        if not re.fullmatch(r"[A-U](?:[0-9]{2,4}|[0-9]{4}\.[0-9]{1,2})?", fila.codigo):
            return "CODIGO_CIIU_INVALIDO"
        if fila.padre != _padre_ciiu(fila.codigo) or (
            fila.padre and codigos[fila.padre] != 1
        ):
            return "PADRE_CIIU_INVALIDO"
    elif fila.padre is not None:
        return "CATALOGO_SIN_JERARQUIA"
    return None


def leer_csv(nombre: str, contenido: bytes, familia: str) -> list[Fila]:
    if (
        len(contenido) > _MAX_BYTES
        or not nombre.lower().endswith(".csv")
        or len(nombre) > 200
        or "/" in nombre
        or "\\" in nombre
    ):
        raise _archivo_invalido()
    try:
        lector = csv.reader(
            io.StringIO(contenido.decode("utf-8-sig"), newline=""), strict=True
        )
        if next(lector, []) != ["Codigo", "Nombre", "Padre"]:
            raise _archivo_invalido()
        filas = []
        for valores in lector:
            if len(filas) >= _MAX_FILAS or len(valores) != 3:
                raise _archivo_invalido()
            valores = [v.strip(" ") for v in valores]
            filas.append(
                Fila(
                    fila=lector.line_num,
                    codigo=valores[0],
                    nombre=valores[1],
                    padre=valores[2] or None,
                )
            )
    except (UnicodeError, csv.Error):
        raise _archivo_invalido() from None
    if not filas:
        raise _archivo_invalido()
    codigos = Counter(f.codigo for f in filas)
    return [
        f.model_copy(update={"error": _fila_valida(f, familia, codigos)}) for f in filas
    ]


def validar_edicion(catalogo: str, version: str, fuente: str, desde: date) -> Edicion:
    familia = "seps" if catalogo.startswith("seps-") else catalogo
    try:
        url = urlsplit(fuente)
        fuente_valida = (
            len(fuente) <= 400
            and all(33 <= ord(c) <= 126 for c in fuente)
            and url.scheme == "https"
            and url.hostname in _FUENTES[familia]
            and url.netloc == url.hostname
            and bool(url.path)
        )
    except ValueError:
        fuente_valida = False
    if not fuente_valida or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9._-]{0,31}", version
    ):
        raise problema(
            422,
            "EDICION_OFICIAL_INVALIDA",
            "Indique la edición y su fuente oficial HTTPS.",
        )
    return Edicion(
        catalogo=catalogo, version=version, fuente=fuente, vigencia_desde=desde
    )


def guardar_revision(conn: Connection, actor: int, lote: Lote) -> Revision:
    entidad = actual()
    if entidad is None:
        raise problema(
            403, "ENTIDAD_NO_RESUELTA", "La sesión no tiene una entidad válida."
        )
    with conn.begin():
        id_ = conn.execute(
            _CREAR,
            {"entidad": entidad.id, "actor": actor, "revision": lote.model_dump_json()},
        ).scalar_one()
    return Revision(id_importacion=id_, edicion=lote.edicion, filas=lote.filas)


@router.post("/{catalogo}/importaciones", status_code=201)
async def preparar(
    catalogo: Catalogo,
    request: Request,
    usuario: Administrador,
    conn: Db,
    nombre: Annotated[str, Header(alias="X-Nombre-Archivo")],
    version: Annotated[str, Header(alias="X-Version")],
    fuente: Annotated[str, Header(alias="X-Fuente")],
    desde: Annotated[date, Header(alias="X-Vigencia-Desde")],
) -> Revision:
    edicion = validar_edicion(catalogo, version, fuente, desde)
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
    filas = leer_csv(nombre, bytes(archivo), catalogo)
    lote = Lote(edicion=edicion, filas=filas)
    return await run_in_threadpool(
        guardar_revision, conn, exigir_id_interno(usuario.interno()), lote
    )


def _aplicar_edicion(conn: Connection, lote: Lote) -> bool:
    valores = sorted(lote.filas, key=lambda fila: (len(fila.codigo), fila.codigo))
    datos = lote.edicion.model_dump()
    contenido = "\n".join(f.model_dump_json(exclude={"fila", "error"}) for f in valores)
    huella = sha256(
        (lote.edicion.model_dump_json() + "\n" + contenido).encode()
    ).digest()
    anterior = conn.execute(_ULTIMA, datos).scalar()
    publicada = conn.execute(_MISMA_VERSION, datos).scalar()
    if publicada is not None:
        if publicada == huella:
            return False
        raise problema(
            409, "VERSION_OFICIAL_EXISTENTE", "La versión ya tiene otro contenido."
        )
    if anterior is not None:
        if (
            lote.edicion.vigencia_desde <= anterior
            or lote.edicion.vigencia_desde < hoy()
        ):
            raise problema(
                409,
                "VIGENCIA_OFICIAL_NO_POSTERIOR",
                "Use una fecha posterior a la última edición.",
            )
        conn.execute(_CERRAR, {**datos, "anterior": anterior})
    conn.execute(_EDICION, {**datos, "huella": huella, "total": len(valores)})
    conn.execute(
        _VALOR,
        [{**datos, **fila.model_dump(exclude={"fila", "error"})} for fila in valores],
    )
    return True


@router.post("/importaciones/{id_carga}/aplicar")
def aplicar(
    id_carga: IdCarga, request: Request, usuario: Administrador, conn: Db
) -> Publicacion:
    with (
        auditar(
            "ACTUALIZAR",
            _TABLA,
            usuario,
            ip_cliente(request.scope),
            "Publicación de catálogo oficial",
            str(id_carga),
            solo_fallos=True,
        ) as evento,
        conn.begin(),
    ):
        params = {"id": id_carga, "actor": exigir_id_interno(usuario.interno())}
        fila = conn.execute(_CARGA, params).mappings().one_or_none()
        if fila is None:
            raise problema(404, "CARGA_OFICIAL_NO_ENCONTRADA", "La carga no existe.")
        lote = Lote.model_validate_json(fila["Revision"])
        if fila["AplicadaUtc"] is None:
            if any(f.error for f in lote.filas):
                raise problema(
                    422, "CARGA_OFICIAL_CON_ERRORES", "Corrija los errores del archivo."
                )
            creada = _aplicar_edicion(conn, lote)
            conn.execute(_APLICADA, params)
            if creada:
                evento.confirmar(
                    conn,
                    cambios={
                        "catalogo": lote.edicion.catalogo,
                        "version": lote.edicion.version,
                        "filas": len(lote.filas),
                    },
                )
    return Publicacion(filas_aplicadas=len(lote.filas))


@router.get("", openapi_extra={"x-roles": list(ROLES_LECTURA)})
def listar(_: Lector, conn: Db, response: Response) -> list[str]:
    response.headers["Cache-Control"] = "no-store"
    return list(conn.execute(_LISTA).scalars())


@router.get("/{catalogo}/ediciones", openapi_extra={"x-roles": list(ROLES_LECTURA)})
def ediciones(
    catalogo: Catalogo, _: Lector, conn: Db, response: Response
) -> list[Edicion]:
    response.headers["Cache-Control"] = "no-store"
    return [
        Edicion.model_validate(f)
        for f in conn.execute(_EDICIONES, {"catalogo": catalogo}).mappings()
    ]


@router.get(
    "/{catalogo}/valores",
    dependencies=[Depends(solo_parametros("version", "despues", "buscar"))],
    openapi_extra={"x-roles": list(ROLES_LECTURA)},
)
def valores(
    catalogo: Catalogo,
    _: Lector,
    conn: Db,
    response: Response,
    version: Annotated[str | None, Query(max_length=32)] = None,
    despues: Annotated[str, Query(max_length=64)] = "",
    buscar: Annotated[str, Query(max_length=120)] = "",
) -> Pagina:
    response.headers["Cache-Control"] = "no-store"
    filas = list(
        conn.execute(
            _VALORES,
            {
                "catalogo": catalogo,
                "hoy": hoy(),
                "version": version,
                "despues": despues,
                "buscar": buscar,
            },
        ).mappings()
    )
    return Pagina(
        valores=[Valor.model_validate(f) for f in filas[:100]],
        siguiente=filas[99]["codigo"] if len(filas) > 100 else None,
    )
