"""Almacenamiento de documentos en MongoDB, común a todos los módulos (servicio.py)."""

from app.core.documentos.http import (
    problema_documento,
    respuesta_documento,
    respuestas_documento,
)
from app.core.documentos.servicio import (
    AlmacenamientoNoDisponible,
    AlmacenamientoOmitido,
    ArchivoMuyGrande,
    ArchivoRechazado,
    Documento,
    DocumentoNoDisponible,
    DocumentoNoEncontrado,
    EntidadNoResuelta,
    ErrorDocumento,
    Referencia,
    ServicioDocumentos,
    TipoNoPermitido,
    derivar_clave_entidad,
    obtener_servicio,
)

__all__ = [
    "AlmacenamientoNoDisponible",
    "AlmacenamientoOmitido",
    "ArchivoMuyGrande",
    "ArchivoRechazado",
    "Documento",
    "DocumentoNoDisponible",
    "DocumentoNoEncontrado",
    "EntidadNoResuelta",
    "ErrorDocumento",
    "Referencia",
    "ServicioDocumentos",
    "TipoNoPermitido",
    "derivar_clave_entidad",
    "obtener_servicio",
    "problema_documento",
    "respuesta_documento",
    "respuestas_documento",
]
