"""Recoge únicamente objetos de Clientes sin metadatos después del plazo de gracia."""

from datetime import UTC, datetime, timedelta
from json import dumps

from sqlalchemy import text

from app.core.config.settings import get_settings
from app.core.database.db import get_engine
from app.core.database.mongo import coleccion
from app.core.documentos.almacen import COLECCION
from app.core.tareas.ejecutor import Conteo, TareaRechazada
from app.modules.clientes.archivos import ORIGEN

_GRACIA = timedelta(hours=24)
_LOTE = 200


def ejecutar() -> Conteo:
    if get_settings().creditos_omitir_mongo_plan_pdf:
        return Conteo()  # MongoDB omitido: no hay objetos que recoger
    destino = coleccion(COLECCION)
    if destino is None:
        raise TareaRechazada("Almacenamiento de archivos sin configurar")
    filtro = {"origen": ORIGEN, "creadoEn": {"$lt": datetime.now(UTC) - _GRACIA}}
    conteo = Conteo()
    with (
        get_engine("cooperativa").connect() as conn,
        destino.find(filtro, {"_id": 1}).batch_size(_LOTE) as cursor,
    ):
        admite_temporales = (
            conn.exec_driver_sql(
                "SELECT OBJECT_ID(N'Clientes.AdjuntoAlta', N'U')"
            ).scalar_one_or_none()
            is not None
        )
        while lote := [doc["_id"] for doc in cursor.to_list(_LOTE)]:
            # El parámetro es una lista JSON acotada. Las versiones históricas
            # también cuentan como referencias y quedan fuera de la limpieza.
            if admite_temporales:
                # Conserva primero los trámites aún abiertos. Si una confirmación
                # comenzó antes de vencer, el bloqueo espera su commit antes de
                # consultar ClienteArchivo y protege el objeto recién promovido.
                temporales = set(
                    conn.execute(
                        text("""
                        SELECT a.ClaveAlmacenamiento
                        FROM OPENJSON(:lote) WITH (clave varchar(200) '$') AS m
                        JOIN Clientes.AdjuntoAlta a ON a.ClaveAlmacenamiento=m.clave
                        JOIN Clientes.TramiteAlta t WITH (HOLDLOCK) ON t.IdTramite=a.IdTramite
                        WHERE t.IdCliente IS NULL AND t.ExpiraEn>SYSUTCDATETIME()
                        """),
                        {"lote": dumps(lote)},
                    ).scalars()
                )
            else:
                temporales = set()
            referidos = set(
                conn.execute(
                    text("""
                SELECT a.ClaveAlmacenamiento
                FROM OPENJSON(:lote) WITH (clave varchar(200) '$') AS m
                JOIN Clientes.ClienteArchivo a ON a.ClaveAlmacenamiento=m.clave
            """),
                    {"lote": dumps(lote)},
                ).scalars()
            )
            conn.rollback()
            conteo.procesados += len(lote)
            huerfanos = [clave for clave in lote if clave not in referidos | temporales]
            if huerfanos:
                eliminados = destino.delete_many({**filtro, "_id": {"$in": huerfanos}})
                conteo.modificados += eliminados.deleted_count
    return conteo
