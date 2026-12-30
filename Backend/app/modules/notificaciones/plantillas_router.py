"""Plantillas de avisos: borradores, vista previa, adjuntos y envío a aprobar (NOT-I02)."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from sqlalchemy import Connection

from app.core.api.errors import (
    RESPUESTAS_ERROR,
    ProblemDetailsRoute,
    solo_parametros,
)
from app.core.api.middleware import ip_cliente
from app.core.api.trazas import trazar
from app.core.database.db import cooperativa
from app.core.documentos import (
    obtener_servicio,
    respuesta_documento,
    respuestas_documento,
)
from app.core.security.auth import Usuario, require_auth, require_roles
from app.core.security.operador import IdInterno, auditar, exigir_id_interno
from app.modules.aprobaciones import router as aprobaciones
from app.modules.aprobaciones.contratos import SolicitudAceptada
from app.modules.aprobaciones.registro import Objetivo
from app.modules.auth.agencias import exigir_matriz
from app.modules.notificaciones import plantillas_service as service
from app.modules.notificaciones import ritmo
from app.modules.notificaciones.adjuntos import CUERPO_OPENAPI, Archivo, recibir
from app.modules.notificaciones.plantillas_schemas import (
    CatalogoPlantillas,
    PlantillaDetalle,
    PlantillaItem,
    VersionEdicion,
    VersionNueva,
    VistaPrevia,
    VistaPreviaEntrada,
)
from app.modules.parametros.service import hoy

_TABLA = "Notificaciones.PlantillaVersion"
_LECTURA = ("ADMIN", "SUPERVISOR", "AUDITOR")
_EDICION = service.ROLES


def _sin_cache(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/notificaciones/plantillas",
    tags=["notificaciones"],
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[
        Depends(require_auth),
        trazar("NOT", _TABLA),
        # Valen para los clientes de todas las agencias
        Depends(exigir_matriz),
        Depends(_sin_cache),
    ],
)

Coop = Annotated[Connection, Depends(cooperativa)]
Actual = Annotated[Usuario, Depends(require_auth)]
IdPlantilla = Annotated[int, Path(alias="idPlantilla", ge=1, le=2_147_483_647)]
IdVersion = Annotated[int, Path(alias="idVersion", ge=1, le=2_147_483_647)]
IdAdjunto = Annotated[int, Path(alias="idAdjunto", ge=1, le=2_147_483_647)]
_LEER: dict[str, Any] = {
    "dependencies": [Depends(require_roles(*_LECTURA))],
    "openapi_extra": {"x-roles": list(_LECTURA)},
}
_LISTAR: dict[str, Any] = _LEER | {
    "dependencies": [*_LEER["dependencies"], Depends(solo_parametros())]
}
_EDITAR: dict[str, Any] = {
    "dependencies": [Depends(require_roles(*_EDICION)), Depends(ritmo.acciones)],
    "openapi_extra": {"x-roles": list(_EDICION)},
}


def _columnas(datos: VersionNueva | VersionEdicion) -> dict[str, Any]:
    return {
        "Asunto": datos.asunto,
        "Cuerpo": datos.cuerpo,
        "VigenciaDesde": datos.vigencia_desde,
        "VigenciaHasta": datos.vigencia_hasta,
    }


@router.get(
    "/catalogo",
    operation_id="NOTPlantillasCatalogo",
    response_model=CatalogoPlantillas,
    **_LISTAR,
)
def obtener_catalogo() -> dict[str, Any]:
    """Los eventos con sus variables, los canales y los tipos de cliente disponibles."""
    return service.catalogo()


@router.get(
    "",
    operation_id="NOTPlantillasListar",
    response_model=list[PlantillaItem],
    **_LISTAR,
)
def listar_plantillas(conn: Coop) -> list[dict[str, Any]]:
    return service.listar(conn)


@router.get(
    "/{idPlantilla}",
    operation_id="NOTPlantillaObtener",
    response_model=PlantillaDetalle,
    dependencies=[*_LEER["dependencies"], Depends(solo_parametros("antesDe"))],
    openapi_extra=_LEER["openapi_extra"],
)
def obtener_plantilla(
    id_plantilla: IdPlantilla,
    conn: Coop,
    id_interno: IdInterno,
    antes_de: Annotated[
        int | None, Query(alias="antesDe", ge=1, le=2_147_483_647)
    ] = None,
) -> dict[str, Any]:
    """La plantilla con sus versiones más recientes y la vigente. Con `antesDe`, las
    anteriores a ese número."""
    return service.obtener(conn, id_plantilla, exigir_id_interno(id_interno), antes_de)


@router.post(
    "/vista-previa",
    operation_id="NOTPlantillaVistaPrevia",
    response_model=VistaPrevia,
    **_EDITAR,
)
def previsualizar(datos: VistaPreviaEntrada) -> dict[str, Any]:
    """Reemplaza las variables con datos de ejemplo. No guarda nada."""
    return service.vista_previa(datos.evento, datos.canal, datos.asunto, datos.cuerpo)


@router.post(
    "/versiones",
    operation_id="NOTPlantillaVersionCrear",
    response_model=PlantillaDetalle,
    status_code=201,
    **_EDITAR,
)
def crear_version(
    datos: VersionNueva,
    request: Request,
    usuario: Actual,
    conn: Coop,
    id_interno: IdInterno,
) -> dict[str, Any]:
    """Un borrador nuevo. No se usa en ningún aviso hasta que otra persona lo apruebe."""
    autor = exigir_id_interno(id_interno)
    detalle = (
        f"evento={datos.evento} canal={datos.canal} tipo_cliente={datos.tipo_cliente}"
    )
    with (
        auditar(
            "NOT_PLANTILLA_CREADA", _TABLA, usuario, ip_cliente(request.scope), detalle
        ) as registro,
        conn.begin(),
    ):
        id_plantilla, id_version = service.crear(
            conn,
            evento=datos.evento,
            canal=datos.canal,
            segmento=datos.tipo_cliente,
            contenido=_columnas(datos),
            por=autor,
            hoy=hoy(),
        )
        registro.id_registro = str(id_version)
        registro.confirmar(conn)
    return service.obtener(conn, id_plantilla, autor)


@router.put(
    "/versiones/{idVersion}",
    operation_id="NOTPlantillaVersionEditar",
    response_model=PlantillaDetalle,
    **_EDITAR,
)
def editar_version(
    id_version: IdVersion,
    datos: VersionEdicion,
    request: Request,
    usuario: Actual,
    conn: Coop,
    id_interno: IdInterno,
) -> dict[str, Any]:
    autor = exigir_id_interno(id_interno)
    with (
        auditar(
            "NOT_PLANTILLA_EDITADA",
            _TABLA,
            usuario,
            ip_cliente(request.scope),
            "edición del borrador",
            str(id_version),
        ) as registro,
        conn.begin(),
    ):
        fila = service.editar(conn, id_version, _columnas(datos), autor, hoy())
        registro.confirmar(conn)
    return service.obtener(conn, fila["IdPlantilla"], autor)


@router.post(
    "/versiones/{idVersion}/descarte",
    operation_id="NOTPlantillaVersionDescartar",
    response_model=PlantillaDetalle,
    **_EDITAR,
)
def descartar_version(
    id_version: IdVersion,
    request: Request,
    usuario: Actual,
    conn: Coop,
    id_interno: IdInterno,
) -> dict[str, Any]:
    """Cierra un borrador, propio o ajeno, para poder empezar otro."""
    autor = exigir_id_interno(id_interno)
    with (
        auditar(
            "NOT_PLANTILLA_DESCARTADA",
            _TABLA,
            usuario,
            ip_cliente(request.scope),
            "descarte del borrador",
            str(id_version),
        ) as registro,
        conn.begin(),
    ):
        fila = service.descartar(conn, id_version)
        registro.confirmar(conn, cambios={"estadoAnterior": fila["Estado"]})
    return service.obtener(conn, fila["IdPlantilla"], autor)


@router.post(
    "/versiones/{idVersion}/solicitud",
    operation_id="NOTPlantillaVersionSolicitar",
    response_model=SolicitudAceptada,
    status_code=202,
    **_EDITAR,
)
def solicitar_aprobacion(
    id_version: IdVersion,
    request: Request,
    usuario: Actual,
    conn: Coop,
    id_interno: IdInterno,
) -> SolicitudAceptada:
    """Envía el borrador a la cola de aprobaciones. Quien lo escribió no lo aprueba."""
    actor = aprobaciones.actual(usuario)
    with conn.begin():
        service.exigir_enviable(conn, id_version, exigir_id_interno(id_interno))
    id_solicitud = aprobaciones.servicio().solicitar(
        actor,
        service.CODIGO,
        Objetivo(service.TIPO, str(id_version), None),
        {},
        hoy(),
        aprobaciones.contexto(request, usuario),
    )
    return SolicitudAceptada(id_solicitud=id_solicitud)


# --- Adjuntos ----------------------------------------------------------------------


@router.post(
    "/versiones/{idVersion}/adjuntos",
    operation_id="NOTPlantillaAdjuntoSubir",
    response_model=PlantillaDetalle,
    status_code=201,
    # Antes de leer el archivo
    dependencies=[Depends(require_roles(*_EDICION)), Depends(ritmo.adjuntos)],
    openapi_extra={**_EDITAR["openapi_extra"], **CUERPO_OPENAPI},
)
def subir_adjunto(
    id_version: IdVersion,
    archivo: Annotated[Archivo, Depends(recibir)],
    request: Request,
    usuario: Actual,
    conn: Coop,
    id_interno: IdInterno,
) -> dict[str, Any]:
    """Un PDF para el correo. Se analiza y se guarda cifrado."""
    autor = exigir_id_interno(id_interno)
    with auditar(
        "NOT_PLANTILLA_EDITADA",
        _TABLA,
        usuario,
        ip_cliente(request.scope),
        "archivo adjunto agregado",
        str(id_version),
    ) as registro:
        with conn.begin():
            service.exigir_adjuntable(conn, id_version, autor)
        referencia = service.almacenar(archivo)
        with conn.begin():
            # Solo si se revierte: tras un commit dudoso el archivo pudo quedar en uso
            try:
                service.adjuntar(conn, id_version, archivo.nombre, referencia, autor)
                registro.confirmar(conn)
            except Exception:
                obtener_servicio().eliminar(referencia.clave)
                raise
        fila = service.version_de(conn, id_version)
    return service.obtener(conn, fila["IdPlantilla"], autor)


@router.delete(
    "/versiones/{idVersion}/adjuntos/{idAdjunto}",
    operation_id="NOTPlantillaAdjuntoQuitar",
    response_model=PlantillaDetalle,
    **_EDITAR,
)
def quitar_adjunto(
    id_version: IdVersion,
    id_adjunto: IdAdjunto,
    request: Request,
    usuario: Actual,
    conn: Coop,
    id_interno: IdInterno,
) -> dict[str, Any]:
    autor = exigir_id_interno(id_interno)
    with (
        auditar(
            "NOT_PLANTILLA_EDITADA",
            _TABLA,
            usuario,
            ip_cliente(request.scope),
            "archivo adjunto quitado",
            str(id_version),
        ) as registro,
        conn.begin(),
    ):
        clave = service.quitar_adjunto(conn, id_version, id_adjunto, autor)
        registro.confirmar(conn)
    obtener_servicio().eliminar(clave)
    fila = service.version_de(conn, id_version)
    return service.obtener(conn, fila["IdPlantilla"], autor)


@router.get(
    "/versiones/{idVersion}/adjuntos/{idAdjunto}/contenido",
    operation_id="NOTPlantillaAdjuntoDescargar",
    response_class=Response,
    responses=respuestas_documento("El archivo adjunto"),
    **_LEER,
)
def descargar_adjunto(
    id_version: IdVersion, id_adjunto: IdAdjunto, conn: Coop
) -> Response:
    documento, nombre = service.leer_adjunto(conn, id_version, id_adjunto)
    return respuesta_documento(documento, nombre)
