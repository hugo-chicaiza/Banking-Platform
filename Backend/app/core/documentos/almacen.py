"""Dónde vive el contenido de los documentos (decisión P4-10: MongoDB).

`AlmacenDocumentos` es la interfaz; cambiar de proveedor cuesta un adaptador. El
contenido llega ya cifrado: el almacén no conoce la clave ni el nombre original.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

Analisis = Literal["Pendiente", "Limpio", "Rechazado"]
COLECCION = "documentos"


class ErrorAlmacen(Exception):
    """El almacén no responde. Los mensajes no llevan datos del documento."""


class DocumentoInexistente(Exception):
    """No hay documento con esa clave."""


@dataclass(frozen=True)
class Guardado:
    """Lo que el almacén devuelve al leer: el contenido cifrado y su estado."""

    contenido: bytes
    tipo_contenido: str
    analisis: Analisis
    id_entidad: int | None = None


def _filtro_entidad(clave: str, id_entidad: int) -> dict[str, Any]:
    """Documentos de la entidad; los legados (sin idEntidad) solo en entidad 1."""
    if id_entidad == 1:
        return {"_id": clave, "$or": [{"idEntidad": 1}, {"idEntidad": None}]}
    return {"_id": clave, "idEntidad": id_entidad}


def _entidad_visible(doc_entidad: int | None, id_entidad: int) -> bool:
    if id_entidad == 1:
        return doc_entidad in (None, 1)
    return doc_entidad == id_entidad


class AlmacenDocumentos(Protocol):
    def guardar(
        self,
        clave: str,
        contenido: bytes,
        *,
        tipo_contenido: str,
        tamano: int,
        sha256: str,
        origen: str,
        analisis: Analisis,
        id_entidad: int,
    ) -> None:
        """Inserta un documento nuevo; nunca sobrescribe (una clave ya usada falla)."""
        ...

    def leer(self, clave: str, id_entidad: int) -> Guardado:
        """DocumentoInexistente si no está o pertenece a otra entidad."""
        ...

    def eliminar(self, clave: str, id_entidad: int) -> None:
        """Borra el documento si existe en la entidad (compensación o huérfanos)."""
        ...

    def marcar_analisis(self, clave: str, analisis: Analisis, id_entidad: int) -> None:
        """Resultado del análisis de malware."""
        ...


class AlmacenMongo:
    """Colección `documentos`, un documento por archivo (`_id` = clave generada).

    Archivos de hasta 5 MB: caben en un documento (límite de 16 MB), sin GridFS.
    """

    def __init__(self, coleccion: Any) -> None:
        self._coleccion = coleccion

    def guardar(
        self,
        clave: str,
        contenido: bytes,
        *,
        tipo_contenido: str,
        tamano: int,
        sha256: str,
        origen: str,
        analisis: Analisis,
        id_entidad: int,
    ) -> None:
        from pymongo.errors import PyMongoError

        try:
            self._coleccion.insert_one(
                {
                    "_id": clave,
                    "contenido": contenido,
                    "tipoContenido": tipo_contenido,
                    "tamano": tamano,
                    "sha256": sha256,
                    "origen": origen,
                    "analisis": analisis,
                    "idEntidad": id_entidad,
                    "creadoEn": datetime.now(UTC),
                }
            )
        except PyMongoError as exc:
            raise ErrorAlmacen(type(exc).__name__) from None

    def leer(self, clave: str, id_entidad: int) -> Guardado:
        from pymongo.errors import PyMongoError

        try:
            doc = self._coleccion.find_one(
                _filtro_entidad(clave, id_entidad),
                {"contenido": 1, "tipoContenido": 1, "analisis": 1, "idEntidad": 1},
            )
        except PyMongoError as exc:
            raise ErrorAlmacen(type(exc).__name__) from None
        if doc is None:
            raise DocumentoInexistente()
        return Guardado(
            bytes(doc["contenido"]),
            doc["tipoContenido"],
            doc["analisis"],
            doc.get("idEntidad"),
        )

    def eliminar(self, clave: str, id_entidad: int) -> None:
        from pymongo.errors import PyMongoError

        try:
            self._coleccion.delete_one(_filtro_entidad(clave, id_entidad))
        except PyMongoError as exc:
            raise ErrorAlmacen(type(exc).__name__) from None

    def marcar_analisis(self, clave: str, analisis: Analisis, id_entidad: int) -> None:
        from pymongo.errors import PyMongoError

        try:
            resultado = self._coleccion.update_one(
                _filtro_entidad(clave, id_entidad),
                {"$set": {"analisis": analisis, "analizadoEn": datetime.now(UTC)}},
            )
        except PyMongoError as exc:
            raise ErrorAlmacen(type(exc).__name__) from None
        if resultado.matched_count == 0:
            raise DocumentoInexistente()


@dataclass
class AlmacenMemoria:
    """Adaptador falso para pruebas (y para correr sin MongoDB en una prueba local)."""

    documentos: dict[str, dict[str, Any]] = field(default_factory=dict)

    def guardar(
        self,
        clave: str,
        contenido: bytes,
        *,
        tipo_contenido: str,
        tamano: int,
        sha256: str,
        origen: str,
        analisis: Analisis,
        id_entidad: int,
    ) -> None:
        if clave in self.documentos:
            raise ErrorAlmacen("DuplicateKeyError")
        self.documentos[clave] = {
            "contenido": contenido,
            "tipoContenido": tipo_contenido,
            "tamano": tamano,
            "sha256": sha256,
            "origen": origen,
            "analisis": analisis,
            "idEntidad": id_entidad,
        }

    def leer(self, clave: str, id_entidad: int) -> Guardado:
        doc = self.documentos.get(clave)
        if doc is None or not _entidad_visible(doc.get("idEntidad"), id_entidad):
            raise DocumentoInexistente()
        return Guardado(
            doc["contenido"],
            doc["tipoContenido"],
            doc["analisis"],
            doc.get("idEntidad"),
        )

    def eliminar(self, clave: str, id_entidad: int) -> None:
        doc = self.documentos.get(clave)
        if doc is not None and _entidad_visible(doc.get("idEntidad"), id_entidad):
            self.documentos.pop(clave, None)

    def marcar_analisis(self, clave: str, analisis: Analisis, id_entidad: int) -> None:
        doc = self.documentos.get(clave)
        if doc is None or not _entidad_visible(doc.get("idEntidad"), id_entidad):
            raise DocumentoInexistente()
        doc["analisis"] = analisis
