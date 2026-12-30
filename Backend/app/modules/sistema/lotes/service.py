"""PAR-I08.2 · Carga y proceso de lotes.

Cada fila válida se aplica y se marca APLICADA en la misma transacción del proceso que la
ejecuta; la huella única de las aplicadas impide repetirla (en este lote o en otro). Una
fila que falla queda RECHAZADA con su motivo y no detiene a las demás."""

import hashlib
import json
import logging
from collections.abc import Callable
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.config.logs import trace_id_actual
from app.core.security.operador import auditar
from app.modules.cuentas.schemas import CuentaPendienteCreate
from app.modules.cuentas.service import abrir_cuenta_pendiente
from app.modules.sistema.lotes import exportacion, formatos
from app.modules.sistema.lotes.schemas import (
    Columna,
    Correccion,
    Definicion,
    DefinicionEntrada,
    Fila,
    Lote,
    LoteDetalle,
    Programacion,
    ProgramacionEntrada,
)

logger = logging.getLogger(__name__)

Marcar = Callable[[object], None]


class Contexto:
    """Quién procesa: la agencia y el autor salen de la sesión, nunca del archivo."""

    def __init__(self, usuario: Any, actor: int, ip: str) -> None:
        self.usuario = usuario
        self.actor = actor
        self.ip = ip

    def es_admin(self) -> bool:
        return "ADMIN" in self.usuario.roles


def _abrir_cuenta(
    conn: Connection, datos: dict[str, Any], ctx: Contexto, marcar: Marcar
) -> None:
    agencia = ctx.usuario.agencia()
    if agencia is None:
        raise problema(403, "AGENCIA_REQUERIDA", "Seleccione una agencia activa.")
    pedido = CuentaPendienteCreate.model_validate(
        {"idCliente": datos["idCliente"], "idSubProducto": datos["idSubProducto"]}
    )
    with auditar(
        "CTA_APERTURA", "Cuentas.Cuenta", ctx.usuario, ctx.ip, "Apertura por lote"
    ) as registro:
        abrir_cuenta_pendiente(
            conn,
            pedido,
            agencia,
            ctx.actor,
            registro=registro,
            al_confirmar=marcar,
        )


# proceso -> (columnas que exige, cómo aplica una fila)
PROCESOS: dict[str, tuple[frozenset[str], Callable[..., None]]] = {
    "CUENTAS": (frozenset({"idCliente", "idSubProducto"}), _abrir_cuenta),
}


def _convertir(columna: Columna, valor: Any) -> Any:
    texto = "" if valor is None else str(valor).strip()
    if not texto:
        if columna.obligatoria:
            raise ValueError(f"Falta {columna.nombre}.")
        return None
    try:
        if len(texto) > 500:
            raise ValueError
        if columna.tipo == "ENTERO":
            numero = Decimal(texto)
            if numero != numero.to_integral_value() or abs(numero) > 2**63 - 1:
                raise ValueError
            return int(numero)
        if columna.tipo == "DECIMAL":
            numero = Decimal(texto)
            if not numero.is_finite() or abs(numero) >= Decimal("1e15"):
                raise ValueError
            return str(numero)
        if columna.tipo == "FECHA":
            return date.fromisoformat(texto).isoformat()
        if columna.tipo == "BOOLEANO":
            return {"true": True, "1": True, "false": False, "0": False}[texto.lower()]
    except (ValueError, KeyError, InvalidOperation):
        raise ValueError(f"{columna.nombre} no es un valor {columna.tipo}.") from None
    return texto


def validar_fila(
    columnas: list[Columna], crudo: dict[str, Any]
) -> tuple[dict[str, Any], str | None]:
    """(datos a guardar, motivo de rechazo). Con error se guarda lo recibido."""
    nombres = {c.nombre for c in columnas}
    if sobran := sorted(set(crudo) - nombres):
        return crudo, f"Columnas no definidas: {', '.join(sobran)[:200]}."
    try:
        return {c.nombre: _convertir(c, crudo.get(c.nombre)) for c in columnas}, None
    except ValueError as exc:
        return crudo, str(exc)


def huella(datos: dict[str, Any]) -> bytes:
    canonico = json.dumps(datos, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(canonico.encode()).digest()


def comprobar_totales(
    definicion: DefinicionEntrada,
    filas: list[dict[str, Any]],
    total_filas: int,
    controles: list[str],
) -> tuple[str, str]:
    """(declarados, calculados) en JSON; si no cuadran no se aplica ninguna fila."""
    declarados: dict[str, Decimal] = {}
    calculados: dict[str, Decimal] = {}
    try:
        declarados = {
            nombre: Decimal(valor)
            for nombre, valor in (c.split(":", 1) for c in controles)
        }
        calculados = {
            nombre: sum(
                (Decimal(str(f.get(nombre) or 0).strip() or 0) for f in filas),
                Decimal(0),
            )
            for nombre in definicion.totales_control
        }
        cuadran = total_filas == len(filas) and declarados == calculados
    except (ValueError, InvalidOperation):
        cuadran = False
    if not cuadran:
        raise problema(
            422,
            "TOTALES_CONTROL_NO_CUADRAN",
            "El número de filas o las sumas de control no coinciden con el archivo.",
        )
    return (
        json.dumps({"filas": total_filas, **declarados}, default=str),
        json.dumps({"filas": len(filas), **calculados}, default=str),
    )


def _definicion(fila: Any) -> Definicion:
    return Definicion(
        id_definicion=fila.IdDefinicion,
        codigo=fila.Codigo,
        nombre=fila.Nombre,
        proceso=fila.Proceso,
        sentido=fila.Sentido,
        formato=fila.Formato,
        columnas=json.loads(fila.Columnas),
        totales_control=json.loads(fila.TotalesControl or "[]"),
    )


def listar_definiciones(conn: Connection) -> list[Definicion]:
    consulta = text(
        "SELECT IdDefinicion, Codigo, Nombre, Proceso, Sentido, Formato, Columnas, "
        "TotalesControl "
        "FROM Sistema.ArchivoDefinicion "
        "WHERE Activa = 1 ORDER BY Codigo"
    )
    return [_definicion(f) for f in conn.execute(consulta).all()]


def obtener_definicion(conn: Connection, id_definicion: int) -> Definicion:
    consulta = text(
        "SELECT IdDefinicion, Codigo, Nombre, Proceso, Sentido, Formato, Columnas, "
        "TotalesControl "
        "FROM Sistema.ArchivoDefinicion WHERE IdDefinicion = :id AND Activa = 1"
    )
    fila = conn.execute(consulta, {"id": id_definicion}).first()
    if fila is None:
        raise problema(
            404, "DEFINICION_NO_ENCONTRADA", "La definición de archivo no existe."
        )
    return _definicion(fila)


def crear_definicion(
    conn: Connection, entrada: DefinicionEntrada, actor: int
) -> Definicion:
    nombres = {c.nombre for c in entrada.columnas}
    if entrada.sentido == "EXPORTAR":
        permitidas = exportacion.EXPORTABLES[entrada.proceso]
        if not nombres <= set(permitidas):
            raise problema(
                422,
                "COLUMNAS_DEL_PROCESO",
                "Columnas exportables: " + ", ".join(permitidas) + ".",
            )
    else:
        exigidas = PROCESOS[entrada.proceso][0]
        obligatorias = {c.nombre for c in entrada.columnas if c.obligatoria}
        if not exigidas <= obligatorias:
            raise problema(
                422,
                "COLUMNAS_DEL_PROCESO",
                "Faltan columnas obligatorias: " + ", ".join(sorted(exigidas)) + ".",
            )
    repetida = conn.execute(
        text("SELECT 1 FROM Sistema.ArchivoDefinicion WHERE Codigo = :c"),
        {"c": entrada.codigo},
    ).first()
    if repetida:
        raise problema(409, "DEFINICION_REPETIDA", "Ya existe ese código.")
    nuevo = conn.execute(
        text(
            "INSERT Sistema.ArchivoDefinicion "
            "(Codigo, Nombre, Proceso, Sentido, Formato, Columnas, TotalesControl, CreadoPor) "
            "OUTPUT inserted.IdDefinicion "
            "VALUES (:codigo, :nombre, :proceso, :sentido, :formato, :columnas, :totales, :actor)"
        ),
        {
            "codigo": entrada.codigo,
            "nombre": entrada.nombre,
            "proceso": entrada.proceso,
            "sentido": entrada.sentido,
            "formato": entrada.formato,
            "columnas": json.dumps([c.model_dump() for c in entrada.columnas]),
            "totales": json.dumps(entrada.totales_control),
            "actor": actor,
        },
    ).scalar_one()
    conn.commit()
    return Definicion(id_definicion=nuevo, **entrada.model_dump())


def cargar(
    conn: Connection,
    id_definicion: int,
    nombre: str,
    contenido: bytes,
    total_filas: int,
    controles: list[str],
    ctx: Contexto,
) -> LoteDetalle:
    definicion = obtener_definicion(conn, id_definicion)
    if definicion.sentido != "IMPORTAR":
        raise problema(
            409, "DEFINICION_DE_EXPORTACION", "Esa definición no admite cargas."
        )
    try:
        filas = formatos.leer(definicion.formato, contenido)
    except formatos.ArchivoIlegible as exc:
        raise problema(422, "ARCHIVO_INVALIDO", str(exc)) from exc
    declarados, calculados = comprobar_totales(
        definicion, filas, total_filas, controles
    )
    id_lote = conn.execute(
        text(
            "INSERT Sistema.Lote (IdDefinicion, NombreArchivo, Huella, TotalFilas, "
            "TotalesDeclarados, TotalesCalculados, CreadoPor) OUTPUT inserted.IdLote "
            "VALUES (:def, :nombre, :huella, :total, :declarados, :calculados, :actor)"
        ),
        {
            "def": id_definicion,
            "nombre": nombre,
            "huella": hashlib.sha256(contenido).digest(),
            "total": len(filas),
            "declarados": declarados,
            "calculados": calculados,
            "actor": ctx.actor,
        },
    ).scalar_one()
    guardar = []
    for numero, crudo in enumerate(filas, start=1):
        datos, motivo = validar_fila(definicion.columnas, crudo)
        guardar.append(
            {
                "lote": id_lote,
                "def": id_definicion,
                "numero": numero,
                "huella": huella(datos),
                "datos": json.dumps(datos, ensure_ascii=False, default=str),
                "estado": "RECHAZADA" if motivo else "PENDIENTE",
                "motivo": motivo,
            }
        )
    conn.execute(
        text(
            "INSERT Sistema.LoteFila (IdLote, IdDefinicion, NumeroFila, Huella, Datos, "
            "Estado, Motivo) VALUES (:lote, :def, :numero, :huella, :datos, :estado, :motivo)"
        ),
        guardar,
    )
    conn.commit()
    return procesar(conn, id_lote, definicion, ctx)


def _motivo(exc: Exception) -> str:
    if isinstance(exc, HTTPException) and isinstance(exc.detail, dict):
        return f"{exc.detail.get('code')}: {exc.detail.get('message')}"
    if isinstance(exc, ValidationError):
        return "VALIDACION: los datos de la fila no son válidos para el proceso."
    soporte = trace_id_actual.get()
    logger.error(
        "lote: fila no aplicada trace_id=%s error=%s", soporte, type(exc).__name__
    )
    return f"No se pudo aplicar la fila. Código de soporte: {soporte}."


def _aplicar_fila(
    conn: Connection,
    definicion: Definicion,
    id_lote: int,
    fila: Any,
    ctx: Contexto,
) -> None:
    clave = {"lote": id_lote, "numero": fila.NumeroFila}

    def marcar(referencia: object) -> None:
        # Dentro de la transacción del proceso: se aplican juntos o ninguno
        conn.execute(
            text(
                "UPDATE Sistema.LoteFila SET Estado = 'APLICADA', Motivo = NULL, "
                "Referencia = :ref, Intentos = Intentos + 1 "
                "WHERE IdLote = :lote AND NumeroFila = :numero"
            ),
            {**clave, "ref": str(referencia)},
        )

    try:
        ya = conn.execute(
            text(
                "SELECT TOP (1) IdLote FROM Sistema.LoteFila WHERE IdDefinicion = :def "
                "AND Huella = :huella AND Estado = 'APLICADA'"
            ),
            {"def": definicion.id_definicion, "huella": fila.Huella},
        ).scalar()
        conn.commit()
        if ya is not None:
            raise problema(
                409, "FILA_YA_APLICADA", f"Esta fila ya se aplicó en el lote {ya}."
            )
        PROCESOS[definicion.proceso][1](conn, json.loads(fila.Datos), ctx, marcar)
    except Exception as exc:  # noqa: BLE001 - la fila se rechaza y siguen las demás
        conn.rollback()
        conn.execute(
            text(
                "UPDATE Sistema.LoteFila SET Estado = 'RECHAZADA', Motivo = :motivo, "
                "Intentos = Intentos + 1 WHERE IdLote = :lote AND NumeroFila = :numero"
            ),
            {**clave, "motivo": _motivo(exc)[:500]},
        )
        conn.commit()


def _tomar(conn: Connection, id_lote: int) -> None:
    """Un solo proceso por lote; una toma sin cerrar caduca a los 15 minutos."""
    tomado = conn.execute(
        text(
            "UPDATE Sistema.Lote SET Estado = 'PROCESANDO', ProcesadoEnUtc = SYSUTCDATETIME() "
            "WHERE IdLote = :id AND (Estado <> 'PROCESANDO' "
            "OR ProcesadoEnUtc < DATEADD(MINUTE, -15, SYSUTCDATETIME()))"
        ),
        {"id": id_lote},
    ).rowcount
    conn.commit()
    if tomado != 1:
        raise problema(409, "LOTE_EN_PROCESO", "El lote se está procesando.")


def procesar(
    conn: Connection, id_lote: int, definicion: Definicion, ctx: Contexto
) -> LoteDetalle:
    _tomar(conn, id_lote)
    pendientes = conn.execute(
        text(
            "SELECT NumeroFila, Huella, Datos FROM Sistema.LoteFila "
            "WHERE IdLote = :id AND Estado = 'PENDIENTE' ORDER BY NumeroFila"
        ),
        {"id": id_lote},
    ).all()
    conn.commit()
    for fila in pendientes:
        _aplicar_fila(conn, definicion, id_lote, fila, ctx)
    conn.execute(
        text(
            "UPDATE l SET Aplicadas = f.aplicadas, Rechazadas = f.rechazadas, "
            "ProcesadoEnUtc = SYSUTCDATETIME(), Estado = CASE WHEN f.rechazadas > 0 "
            "THEN 'CON_RECHAZOS' ELSE 'PROCESADO' END "
            "FROM Sistema.Lote AS l CROSS APPLY (SELECT "
            "SUM(CASE WHEN Estado = 'APLICADA' THEN 1 ELSE 0 END) AS aplicadas, "
            "SUM(CASE WHEN Estado = 'RECHAZADA' THEN 1 ELSE 0 END) AS rechazadas "
            "FROM Sistema.LoteFila WHERE IdLote = l.IdLote) AS f WHERE l.IdLote = :id"
        ),
        {"id": id_lote},
    )
    conn.commit()
    return detalle(conn, id_lote, ctx)


def _lote(fila: Any) -> Lote:
    return Lote(
        id_lote=fila.IdLote,
        id_definicion=fila.IdDefinicion,
        nombre_archivo=fila.NombreArchivo,
        estado=fila.Estado,
        total_filas=fila.TotalFilas,
        aplicadas=fila.Aplicadas,
        rechazadas=fila.Rechazadas,
        creado_en_utc=fila.CreadoEnUtc,
    )


def _alcance(ctx: Contexto) -> dict[str, int]:
    return {"todos": int(ctx.es_admin()), "actor": ctx.actor}


def listar(conn: Connection, ctx: Contexto) -> list[Lote]:
    consulta = text(
        "SELECT TOP (100) IdLote, IdDefinicion, NombreArchivo, Estado, TotalFilas, "
        "Aplicadas, Rechazadas, CreadoEnUtc FROM Sistema.Lote "
        "WHERE (:todos = 1 OR CreadoPor = :actor) ORDER BY IdLote DESC"
    )
    return [_lote(f) for f in conn.execute(consulta, _alcance(ctx)).all()]


def detalle(conn: Connection, id_lote: int, ctx: Contexto) -> LoteDetalle:
    consulta = text(
        "SELECT IdLote, IdDefinicion, NombreArchivo, Estado, TotalFilas, Aplicadas, "
        "Rechazadas, CreadoEnUtc FROM Sistema.Lote "
        "WHERE (:todos = 1 OR CreadoPor = :actor) AND IdLote = :id"
    )
    fila = conn.execute(consulta, {**_alcance(ctx), "id": id_lote}).first()
    if fila is None:
        raise problema(404, "LOTE_NO_ENCONTRADO", "El lote no existe.")
    filas = conn.execute(
        text(
            "SELECT NumeroFila, Estado, Motivo, Referencia, Datos FROM Sistema.LoteFila "
            "WHERE IdLote = :id ORDER BY NumeroFila"
        ),
        {"id": id_lote},
    ).all()
    return LoteDetalle(
        **_lote(fila).model_dump(),
        filas=[
            Fila(
                numero_fila=f.NumeroFila,
                estado=f.Estado,
                motivo=f.Motivo,
                referencia=f.Referencia,
                datos=json.loads(f.Datos),
            )
            for f in filas
        ],
    )


def reprocesar(
    conn: Connection, id_lote: int, correcciones: list[Correccion], ctx: Contexto
) -> LoteDetalle:
    """Solo las filas rechazadas: las aplicadas no se tocan."""
    actual = detalle(conn, id_lote, ctx)
    definicion = obtener_definicion(conn, actual.id_definicion)
    rechazadas = {
        f.numero_fila: f.datos for f in actual.filas if f.estado == "RECHAZADA"
    }
    nuevas = {c.numero_fila: c.datos for c in correcciones}
    if set(nuevas) - set(rechazadas):
        raise problema(
            409, "FILA_NO_RECHAZADA", "Solo se corrigen las filas rechazadas."
        )
    _tomar(conn, id_lote)
    for numero, crudo in (nuevas or rechazadas).items():
        datos, motivo = validar_fila(definicion.columnas, crudo)
        conn.execute(
            text(
                "UPDATE Sistema.LoteFila SET Datos = :datos, Huella = :huella, "
                "Estado = :estado, Motivo = :motivo "
                "WHERE IdLote = :lote AND NumeroFila = :numero AND Estado = 'RECHAZADA'"
            ),
            {
                "lote": id_lote,
                "numero": numero,
                "datos": json.dumps(datos, ensure_ascii=False, default=str),
                "huella": huella(datos),
                "estado": "RECHAZADA" if motivo else "PENDIENTE",
                "motivo": motivo,
            },
        )
    conn.execute(
        text("UPDATE Sistema.Lote SET Estado = 'RECIBIDO' WHERE IdLote = :id"),
        {"id": id_lote},
    )
    conn.commit()
    return procesar(conn, id_lote, definicion, ctx)


def listar_programaciones(conn: Connection) -> list[Programacion]:
    consulta = text(
        "SELECT IdProgramacion, IdDefinicion, CadaMinutos, HoraDiaria, Activa, "
        "UltimaEjecucionUtc FROM Sistema.ArchivoProgramacion ORDER BY IdProgramacion"
    )
    return [
        Programacion(
            id_programacion=f.IdProgramacion,
            id_definicion=f.IdDefinicion,
            cada_minutos=f.CadaMinutos,
            hora_diaria=f.HoraDiaria,
            activa=f.Activa,
            ultima_ejecucion_utc=f.UltimaEjecucionUtc,
        )
        for f in conn.execute(consulta).all()
    ]


def crear_programacion(
    conn: Connection, entrada: ProgramacionEntrada, actor: int
) -> Programacion:
    """Quien la crea es su responsable: recibe el aviso si falla."""
    if obtener_definicion(conn, entrada.id_definicion).sentido != "EXPORTAR":
        raise problema(
            409, "DEFINICION_DE_IMPORTACION", "Solo se programan exportaciones."
        )
    nuevo = conn.execute(
        text(
            "INSERT Sistema.ArchivoProgramacion "
            "(IdDefinicion, CadaMinutos, HoraDiaria, IdUsuarioResponsable) "
            "OUTPUT inserted.IdProgramacion VALUES (:def, :minutos, :hora, :actor)"
        ),
        {
            "def": entrada.id_definicion,
            "minutos": entrada.cada_minutos,
            "hora": entrada.hora_diaria,
            "actor": actor,
        },
    ).scalar_one()
    conn.commit()
    return Programacion(
        id_programacion=nuevo,
        activa=True,
        ultima_ejecucion_utc=None,
        **entrada.model_dump(),
    )
