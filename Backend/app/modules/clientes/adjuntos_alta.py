"""Adjuntos limpios y confirmación recuperable en la transacción de alta."""

import hashlib
from collections.abc import Callable, Mapping
from typing import cast
from uuid import UUID, uuid4

from sqlalchemy import Connection, bindparam, text

from app.core.api.errors import problema
from app.modules.catalogos import clases_documento_cliente

_ADJUNTOS_CONFIRMABLES = text("""
    SELECT a.IdAdjunto,a.ClaseDocumento,a.ClaveAlmacenamiento,a.NombreOriginal,
           a.TipoContenido,a.TamanoBytes,a.HashSha256
    FROM Clientes.AdjuntoAlta a WITH (UPDLOCK,HOLDLOCK)
    JOIN Catalogo.ClaseDocumentoCliente c WITH (HOLDLOCK)
      ON c.Codigo=a.ClaseDocumento AND c.Estado='A'
    WHERE a.IdTramite=:tramite AND a.IdAdjunto IN :ids
""").bindparams(bindparam("ids", expanding=True))
_ADJUNTOS_VIGENTES = text("""
    SELECT a.IdAdjunto,a.ClaseDocumento,a.ClaveAlmacenamiento,a.NombreOriginal,
           a.TipoContenido,a.TamanoBytes,a.HashSha256
    FROM Clientes.AdjuntoAlta a WITH (UPDLOCK,HOLDLOCK)
    JOIN Catalogo.ClaseDocumentoCliente c WITH (HOLDLOCK)
      ON c.Codigo=a.ClaseDocumento AND c.Estado='A'
    WHERE a.IdTramite=:tramite AND a.IdAdjunto IN :ids
      AND (c.VigenciaDesde IS NULL OR c.VigenciaDesde<=:fecha_clase)
      AND (c.VigenciaHasta IS NULL OR c.VigenciaHasta>=:fecha_clase)
""").bindparams(bindparam("ids", expanding=True))


def _exigir_instalado(conn: Connection) -> None:
    if (
        conn.exec_driver_sql("SELECT OBJECT_ID(N'Clientes.AdjuntoAlta', N'U')").scalar()
        is None
    ):
        raise problema(
            503, "ADJUNTOS_NO_DISPONIBLES", "El alta con adjuntos no está disponible."
        )


def exigir_vigente(conn: Connection, tramite: UUID, asesor: int, agencia: str) -> None:
    _exigir_instalado(conn)
    existe = conn.execute(
        text("""
            SELECT 1 FROM Clientes.TramiteAlta WITH (UPDLOCK,HOLDLOCK)
            WHERE IdTramite=:tramite AND IdAsesor=:asesor AND IdAgencia=:agencia
              AND IdCliente IS NULL AND ExpiraEn>SYSUTCDATETIME()
        """),
        {"tramite": str(tramite), "asesor": asesor, "agencia": agencia},
    ).scalar_one_or_none()
    if existe is None:
        raise problema(404, "TRAMITE_NO_ENCONTRADO", "El trámite no está disponible.")


def iniciar(conn: Connection, asesor: int, agencia: str) -> UUID:
    _exigir_instalado(conn)
    tramite = uuid4()
    conn.execute(
        text("""
            INSERT Clientes.TramiteAlta (IdTramite,IdAsesor,IdAgencia,ExpiraEn)
            VALUES (:tramite,:asesor,:agencia,DATEADD(hour,24,SYSUTCDATETIME()))
        """),
        {"tramite": str(tramite), "asesor": asesor, "agencia": agencia},
    )
    return tramite


def confirmar(
    conn: Connection,
    tramite: UUID,
    asesor: int,
    agencia: str,
    solicitud: bytes,
    adjuntos: Mapping[UUID, str | None],
    crear: Callable[[Callable[[int], dict[UUID, int]]], int],
) -> tuple[int, bool]:
    """Devuelve cliente y si ya existía. El llamador controla commit y rollback."""
    _exigir_instalado(conn)
    parametros = {"tramite": str(tramite), "asesor": asesor, "agencia": agencia}
    fila = conn.execute(
        text("""
            SELECT IdCliente,HuellaConfirmacion,
                CASE WHEN ExpiraEn > SYSUTCDATETIME() THEN 1 ELSE 0 END AS Vigente
            FROM Clientes.TramiteAlta WITH (UPDLOCK,HOLDLOCK)
            WHERE IdTramite=:tramite AND IdAsesor=:asesor AND IdAgencia=:agencia
        """),
        parametros,
    ).first()
    if fila is None:
        raise problema(404, "TRAMITE_NO_ENCONTRADO", "El trámite no existe.")
    huella = hashlib.sha256(solicitud).digest()
    if fila.IdCliente is not None:
        if bytes(fila.HuellaConfirmacion) != huella:
            raise problema(409, "TRAMITE_CONFIRMADO", "El trámite ya fue confirmado.")
        return int(fila.IdCliente), True
    if not fila.Vigente:
        raise problema(409, "TRAMITE_VENCIDO", "El trámite ha vencido.")

    def asociar(cliente: int) -> dict[UUID, int]:
        if not adjuntos:
            return {}
        ids = sorted({str(adjunto) for adjunto in adjuntos})
        fechas = clases_documento_cliente.parametros_vigencia(conn)
        consulta = _ADJUNTOS_VIGENTES if fechas else _ADJUNTOS_CONFIRMABLES
        existentes = conn.execute(
            consulta,
            {"tramite": str(tramite), "ids": ids, **fechas},
        ).all()
        if len(existentes) != len(ids):
            raise problema(422, "ADJUNTO_INVALIDO", "Algún adjunto no está disponible.")
        asociados: dict[UUID, int] = {}
        for adjunto, clase, clave, nombre, tipo, tamano, sha256 in existentes:
            identificador = UUID(str(adjunto))
            clase_esperada = adjuntos[identificador]
            if clase_esperada is not None and clase_esperada != clase:
                raise problema(
                    422, "ADJUNTO_INVALIDO", "La clase del adjunto no coincide."
                )
            id_archivo = conn.execute(
                text("""
                    INSERT Clientes.ClienteArchivo
                        (IdCliente,ClaseDocumento,ClaveAlmacenamiento,NombreOriginal,
                         TipoContenido,TamanoBytes,HashSha256,EstadoAnalisis,SubidoPor)
                    OUTPUT INSERTED.IdArchivo
                    VALUES (:cliente,:clase,:clave,:nombre,:tipo,:tamano,:sha256,'Limpio',:asesor)
                """),
                {
                    "cliente": cliente,
                    "clase": clase,
                    "clave": clave,
                    "nombre": nombre,
                    "tipo": tipo,
                    "tamano": tamano,
                    "sha256": sha256,
                    "asesor": asesor,
                },
            ).scalar_one()
            asociados[identificador] = cast(int, id_archivo)
        return asociados

    cliente = crear(asociar)
    conn.execute(
        text("""
            UPDATE Clientes.TramiteAlta SET IdCliente=:cliente, HuellaConfirmacion=:huella
            WHERE IdTramite=:tramite
        """),
        {"tramite": str(tramite), "cliente": cliente, "huella": huella},
    )
    return cliente, False
