"""Preparación y aplicación transaccional de catálogos del regulador.

Seguridad del archivo (E5-08): antes de parsear, `analizar(contenido, "text/csv")`
(OWASP ASVS 5.0 5.2.2 y 5.4.3: UTF-8 estricto, sin NUL/controles ni firmas binarias);
si lo rechaza, el 422 ARCHIVO_INVALIDO del módulo sin procesar nada. El CSV se lee con
`csv` estricto y cada valor viaja como parámetro SQL o dentro de JSON con OPENJSON, nunca concatenado
(ASVS 1.2.x). Una celda `=CMD|...` queda como texto: el código no pasa la regla numérica
y un nombre así se guarda literal; al exportar, core/csv la neutraliza (ASVS 1.2.10).
"""

import csv
import io
import json
import re
from collections import Counter
from pathlib import PurePath
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Request
from fastapi.concurrency import contextmanager_in_threadpool
from sqlalchemy import Connection, text
from starlette.concurrency import run_in_threadpool

from app.core.api.errors import ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.database.db import cooperativa
from app.core.documentos.analisis import analizar
from app.core.security.auth import UsuarioActual, require_permiso
from app.core.security.operador import (
    IdInterno,
    RegistroAuditado,
    auditar,
    exigir_id_interno,
)
from app.modules.contabilidad.schemas import INT32_MAX
from app.modules.contabilidad.service import ahora_ecuador
from app.modules.parametros import general

COLUMNAS = ("CodigoCuenta", "NombreCuenta", "CodigoCuentaSuperior", "Naturaleza")
PADRE = {1: 0, 2: 1, 4: 2, 6: 4}
MAX_BYTES = 2 * 1024 * 1024
MAX_FILAS = 5000

router = APIRouter(
    prefix="/cuentas/importaciones",
    route_class=ProblemDetailsRoute,
    dependencies=[Depends(require_permiso("con-cuenta-editar"))],
)
Db = Annotated[Connection, Depends(cooperativa)]
IdImportacion = Annotated[int, Path(ge=1, le=INT32_MAX)]


def archivo_invalido() -> Exception:
    return problema(
        422, "ARCHIVO_INVALIDO", "Use un CSV UTF-8 con las columnas del contrato."
    )


def leer_csv(nombre: str, contenido: bytes) -> list[dict[str, Any]]:
    if (
        len(nombre) > 200
        or PurePath(nombre).suffix.lower() != ".csv"
        or len(contenido) > MAX_BYTES
    ):
        raise archivo_invalido()
    if analizar(contenido, "text/csv").veredicto == "Rechazado":
        raise archivo_invalido()
    filas: list[dict[str, Any]] = []
    try:
        flujo = io.StringIO(contenido.decode("utf-8-sig"), newline="")
        lector = csv.reader(flujo, strict=True)
        if tuple(next(lector, ())) != COLUMNAS or "\x00" in flujo.getvalue():
            raise archivo_invalido()
        while True:
            numero = lector.line_num + 1
            valores = next(lector, None)
            if valores is None:
                break
            if len(valores) != len(COLUMNAS) or len(filas) == MAX_FILAS:
                raise archivo_invalido()
            filas.append(
                {"numeroFila": numero, **dict(zip(COLUMNAS, map(str.strip, valores)))}
            )
    except (UnicodeError, csv.Error):
        raise archivo_invalido() from None
    if not filas:
        raise archivo_invalido()
    return filas


def revisar(
    filas: list[dict[str, Any]],
    plan: dict[str, Any],
    nombres_invalidos: frozenset[int] = frozenset(),
) -> list[dict[str, Any]]:
    codigos = Counter(fila["CodigoCuenta"] for fila in filas)
    validas = set(plan)
    resultados = {}
    for fila in sorted(filas, key=lambda f: len(f["CodigoCuenta"])):
        codigo, nombre, padre, naturaleza = (fila[c] for c in COLUMNAS)
        anterior = plan.get(codigo)
        error = None
        longitud = PADRE.get(len(codigo))
        if longitud is None or not re.fullmatch(r"[0-9]+", codigo):
            error = "CODIGO_INVALIDO"
        elif codigos[codigo] > 1:
            error = "CODIGO_DUPLICADO"
        elif padre != codigo[:longitud] or (padre and padre not in validas):
            error = "CODIGO_NO_CORRESPONDE_AL_PADRE"
        elif (
            not nombre
            or len(nombre) > 150
            or fila["numeroFila"] in nombres_invalidos
            or naturaleza not in ("DEUDORA", "ACREEDORA")
        ):
            error = "DATOS_INVALIDOS"
        elif (
            anterior
            and anterior["naturaleza"] != naturaleza
            and (anterior["movimientos"] or anterior["saldo"] or anterior["hijos"])
        ):
            error = "NATURALEZA_EN_USO"
        elif (
            anterior
            and anterior["imputable"]
            and (anterior["movimientos"] or anterior["saldo"])
        ):
            error = "RECLASIFICACION_REQUERIDA"

        resultado = "Error" if error else "Nueva"
        if not error:
            validas.add(codigo)
            if anterior:
                igual = (
                    anterior["nombre"] == nombre
                    and anterior["naturaleza"] == naturaleza
                    and (anterior["padre"] or "") == padre
                    and anterior["regulador"]
                    and not anterior["imputable"]
                )
                resultado = "Igual" if igual else "Cambiada"
        campos = ("nombre", "naturaleza", "padre", "regulador", "imputable")
        resultados[fila["numeroFila"]] = {
            **fila,
            "resultado": resultado,
            "codigoError": error,
            "anterior": {campo: anterior.get(campo) for campo in campos}
            if anterior
            else None,
        }
    return [resultados[fila["numeroFila"]] for fila in filas]


def leer_plan(conn: Connection) -> dict[str, Any]:
    filas = conn.execute(
        text("""
        SELECT c.CodigoCuenta AS codigo, c.NombreCuenta AS nombre, c.Naturaleza AS naturaleza,
               p.CodigoCuenta AS padre, c.EsCatalogoRegulador AS regulador,
               c.EsImputable AS imputable, c.Saldo AS saldo,
               CASE WHEN EXISTS (SELECT 1 FROM Contabilidad.MovimientosContables m WITH (HOLDLOCK)
                                 WHERE m.IdCuentaContable=c.IdCuentaContable) THEN 1 ELSE 0 END AS movimientos,
               CASE WHEN EXISTS (SELECT 1 FROM Contabilidad.CuentasContables h
                                 WHERE h.IdCuentaSuperior=c.IdCuentaContable) THEN 1 ELSE 0 END AS hijos
        FROM Contabilidad.CuentasContables c WITH (UPDLOCK,HOLDLOCK)
        LEFT JOIN Contabilidad.CuentasContables p ON p.IdCuentaContable=c.IdCuentaSuperior
    """)
    ).mappings()
    return {f["codigo"]: f for f in filas}


def revisar_catalogo(
    conn: Connection, filas: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    # ISNULL convierte al tipo y capacidad de NombreCuenta. La comparación binaria
    # detecta sustituciones y truncamientos que una comparación de texto ignoraría.
    nombres_invalidos = (
        conn.execute(
            text("""
            SELECT f.numeroFila
            FROM OPENJSON(:filas) WITH (
                numeroFila int, NombreCuenta nvarchar(max)
            ) f
            OUTER APPLY (SELECT TOP (0) NombreCuenta FROM Contabilidad.CuentasContables) c
            WHERE CONVERT(varbinary(max), f.NombreCuenta) <>
                CONVERT(varbinary(max), CONVERT(nvarchar(max), ISNULL(c.NombreCuenta, f.NombreCuenta)))
        """),
            {
                "filas": json.dumps(
                    [
                        {
                            "numeroFila": f["numeroFila"],
                            "NombreCuenta": f["NombreCuenta"],
                        }
                        for f in filas
                    ]
                )
            },
        )
        .scalars()
        .all()
    )
    return revisar(filas, leer_plan(conn), frozenset(nombres_invalidos))


def obtener(conn: Connection, id_importacion: int, actor: int) -> dict[str, Any]:
    fila = (
        conn.execute(
            text("""
        SELECT IdImportacion, NombreArchivo, Revision, Filas, FilasError, CargadoPor,
               FechaCarga, AplicadoPor, FechaAplicada
        FROM Contabilidad.ImportacionCatalogo WITH (UPDLOCK,HOLDLOCK)
        WHERE IdImportacion=:id AND CargadoPor=:actor
    """),
            {"id": id_importacion, "actor": actor},
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise problema(404, "IMPORTACION_NO_ENCONTRADA", "No existe la importación.")
    datos = dict(fila)
    datos["revision"] = json.loads(datos.pop("Revision"))
    cantidades = Counter(fila["resultado"] for fila in datos["revision"])
    datos.update(
        FilasNuevas=cantidades["Nueva"],
        FilasCambiadas=cantidades["Cambiada"],
        FilasIguales=cantidades["Igual"],
    )
    datos["estado"] = "Aplicada" if datos["AplicadoPor"] is not None else "Revision"
    return datos


@router.post("", status_code=201)
async def subir(
    conn: Db,
    id_interno: IdInterno,
    request: Request,
    usuario: UsuarioActual,
    nombre: Annotated[str, Header(alias="X-Nombre-Archivo")] = "",
) -> dict[str, Any]:
    actor = exigir_id_interno(id_interno)
    async with contextmanager_in_threadpool(
        auditar(
            "CON_CATALOGO_CARGADO",
            "Contabilidad.ImportacionCatalogo",
            usuario,
            ip_cliente(request.scope),
            "",
        )
    ) as registro:
        if (
            request.headers.get("content-type", "").split(";")[0].strip().lower()
            != "text/csv"
        ):
            raise archivo_invalido()
        contenido = bytearray()
        async for fragmento in request.stream():
            if len(contenido) + len(fragmento) > MAX_BYTES:
                raise archivo_invalido()
            contenido.extend(fragmento)
        # En un hilo: el análisis puede consultar la reputación por red (timeout corto)
        filas = await run_in_threadpool(leer_csv, nombre, bytes(contenido))
        return await run_in_threadpool(
            guardar_revision, conn, actor, nombre, filas, registro
        )


def _limite_filas(conn: Connection) -> int:
    # Las instalaciones anteriores al catalogo de parametros conservan el limite.
    if (
        conn.execute(text("SELECT OBJECT_ID(N'Parametros.Parametro', N'U')")).scalar()
        is None
    ):
        return MAX_FILAS
    try:
        limite = general.valor(
            conn, "CON_IMPORTACION_MAX_FILAS", ahora_ecuador().date()
        )
    except HTTPException as error:
        if error.status_code != 404:
            raise
        return MAX_FILAS
    if type(limite) is not int or limite <= 0:
        raise problema(
            503,
            "LIMITE_IMPORTACION_INVALIDO",
            "Revise el parametro de filas de importacion.",
        )
    return min(limite, MAX_FILAS)


def guardar_revision(
    conn: Connection,
    actor: int,
    nombre: str,
    filas: list[dict[str, Any]],
    registro: RegistroAuditado | None = None,
) -> dict[str, Any]:
    with conn.begin():
        if len(filas) > _limite_filas(conn):
            raise archivo_invalido()
        revision = revisar_catalogo(conn, filas)
        id_importacion = conn.execute(
            text("""
            INSERT Contabilidad.ImportacionCatalogo (NombreArchivo,Revision,Filas,FilasError,CargadoPor)
            OUTPUT inserted.IdImportacion VALUES (:nombre,:revision,:filas,:errores,:actor)
        """),
            {
                "nombre": nombre,
                "revision": json.dumps(revision),
                "filas": len(filas),
                "errores": sum(f["resultado"] == "Error" for f in revision),
                "actor": actor,
            },
        ).scalar_one()
        respuesta = obtener(conn, id_importacion, actor)
        if registro is not None:
            registro.id_registro = str(id_importacion)
            registro.confirmar(conn, cambios={"filas": len(filas)})
        return respuesta


@router.get("/{id_importacion}")
def detalle(
    conn: Db, id_importacion: IdImportacion, id_interno: IdInterno
) -> dict[str, Any]:
    return obtener(conn, id_importacion, exigir_id_interno(id_interno))


@router.post("/{id_importacion}/aplicar")
def aplicar_ruta(
    conn: Db,
    id_importacion: IdImportacion,
    id_interno: IdInterno,
    usuario: UsuarioActual,
    request: Request,
) -> dict[str, Any]:
    actor = exigir_id_interno(id_interno)
    with auditar(
        "CON_CATALOGO_IMPORTADO",
        "Contabilidad.ImportacionCatalogo",
        usuario,
        ip_cliente(request.scope),
        "",
        str(id_importacion),
    ) as registro:
        return aplicar(conn, id_importacion, actor, registro)


def aplicar(
    conn: Connection,
    id_importacion: int,
    actor: int,
    registro: RegistroAuditado | None = None,
) -> dict[str, Any]:
    with conn.begin():
        datos = obtener(conn, id_importacion, actor)
        if datos["AplicadoPor"] is not None:
            if registro is not None:
                registro.detalle = "sin_cambio"
            return datos
        if datos["FilasError"]:
            raise problema(
                422,
                "IMPORTACION_CON_ERRORES",
                "Corrija el archivo y vuelva a cargarlo.",
            )
        revision = datos["revision"]
        if revisar_catalogo(conn, revision) != revision:
            raise problema(
                409,
                "CATALOGO_CAMBIO",
                "Cargue el archivo de nuevo para revisar el catálogo actual.",
            )
        for fila in sorted(revision, key=lambda f: len(f["CodigoCuenta"])):
            if fila["resultado"] == "Igual":
                continue
            conn.execute(
                text("""
                DECLARE @padre int = (SELECT IdCuentaContable FROM Contabilidad.CuentasContables
                                      WHERE CodigoCuenta=:CodigoCuentaSuperior);
                IF :resultado='Nueva'
                    INSERT Contabilidad.CuentasContables
                        (CodigoCuenta,NombreCuenta,IdCuentaSuperior,Naturaleza,EsImputable,
                         Estado,EsCatalogoRegulador,CreadoPor)
                    VALUES (:CodigoCuenta,:NombreCuenta,@padre,:Naturaleza,0,1,1,:actor);
                ELSE
                    UPDATE Contabilidad.CuentasContables SET NombreCuenta=:NombreCuenta,
                        IdCuentaSuperior=@padre,Naturaleza=:Naturaleza,EsImputable=0,
                        EsCatalogoRegulador=1,ModificadoPor=:actor,FechaModificacion=SYSDATETIME()
                    WHERE CodigoCuenta=:CodigoCuenta;
            """),
                {**fila, "actor": actor},
            )
        conn.execute(
            text("""
            UPDATE Contabilidad.ImportacionCatalogo SET AplicadoPor=:actor,FechaAplicada=SYSUTCDATETIME()
            WHERE IdImportacion=:id
        """),
            {"actor": actor, "id": id_importacion},
        )
        respuesta = obtener(conn, id_importacion, actor)
        if registro is not None:
            registro.confirmar(conn)
        return respuesta
