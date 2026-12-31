"""Ruta pública de verificación de documentos. Sin sesión a propósito."""

from fastapi import APIRouter, Depends, Response

from app.core.api.errors import (
    RESPUESTAS_ERROR,
    ProblemDetailsRoute,
    solo_parametros,
)
from app.modules.verificacion import service
from app.modules.verificacion.contratos import DocumentoVerificado, VerificarDocumento

router = APIRouter(
    prefix="/verificacion", tags=["Verificación"], route_class=ProblemDetailsRoute
)


@router.post(
    "/documentos",
    operation_id="VERDocumentoPublico",
    dependencies=[Depends(solo_parametros())],
    responses={404: RESPUESTAS_ERROR[404], 503: RESPUESTAS_ERROR[503]},
)
def verificar_documento(
    datos: VerificarDocumento, response: Response
) -> DocumentoVerificado:
    """El código va en el cuerpo para que no quede en direcciones ni registros."""
    response.headers["Cache-Control"] = "no-store"
    return service.verificar(datos.codigo)
