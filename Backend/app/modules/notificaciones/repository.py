"""Consultas de los avisos. Nada hace commit: la transacción es de quien llama."""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BINARY,
    Connection,
    Select,
    String,
    Unicode,
    and_,
    case,
    cast,
    column,
    func,
    insert,
    literal_column,
    null,
    or_,
    select,
    table,
    update,
)
from sqlalchemy.dialects.mssql import DATETIME2

from app.core.database.entidad import ENTIDAD_SQL
from app.modules.notificaciones.modelos import Aviso, Canal, Intento

# La política de la base ya filtra por entidad; el filtro explícito además usa los índices.
_EN_CURSO = literal_column(ENTIDAD_SQL)

_ENVIO = table(
    "Envio",
    column("IdEntidad"),
    column("IdEnvio"),
    column("ClaveIdempotencia", String),
    column("Huella", BINARY(32)),
    column("Evento", String),
    column("Categoria", String),
    column("IdCliente"),
    column("IdUsuario"),
    column("RelacionDeuda", String),
    column("Remitente", Unicode),
    column("Asunto", Unicode),
    column("Texto", Unicode),
    column("VersionPlantilla", String),
    column("ViasMinimas"),
    column("Estado", String),
    column("MotivoNoEnvio", String),
    column("Rondas"),
    column("CreadoUtc"),
    column("ProximoUtc"),
    column("Token"),
    column("VenceUtc"),
    column("FinUtc"),
    schema="Notificaciones",
)
_INTENTO = table(
    "Intento",
    column("IdEntidad"),
    column("IdIntento"),
    column("IdEnvio"),
    column("Canal", String),
    column("Proveedor", String),
    column("Numero"),
    column("DestinoEnmascarado", Unicode),
    column("Resultado", String),
    column("Detalle", String),
    column("InicioUtc"),
    column("FinUtc"),
    schema="Notificaciones",
)
_APLAZAMIENTO = table(
    "Aplazamiento",
    column("IdEntidad"),
    column("IdAplazamiento"),
    column("IdEnvio"),
    column("Motivo", String),
    column("RegistradoUtc"),
    column("HastaUtc"),
    schema="Notificaciones",
)
_ORDEN = table(
    "OrdenCanal",
    column("IdEntidad"),
    column("IdCliente"),
    column("Evento", String),
    column("Canal", String),
    column("Prioridad"),
    schema="Notificaciones",
)
_CLIENTE = table(
    "Cliente",
    column("IdEntidad"),
    column("IdCliente"),
    column("Nombres"),
    column("Apellidos"),
    column("RazonSocial"),
    column("TelefonoCelular"),
    column("Email"),
    column("EmailVerificadoPor"),
    schema="Clientes",
)
_CONTACTO_ANTERIOR = table(
    "EnvioContactoAnterior",
    column("IdEntidad"),
    column("IdEnvio"),
    column("IdHistorial"),
    schema="Notificaciones",
)
_HISTORIAL = table(
    "ClientesHis",
    column("IdEntidad"),
    column("IdHistorial"),
    column("IdCliente"),
    column("CampoModificado", String),
    column("ValorAnterior", String),
    schema="Clientes",
)
_USUARIOS = table(
    "Usuarios",
    column("UsuarioID"),
    column("Email"),
    column("Estado", String),
    schema="Organizacion",
)
# Con la precisión de las columnas: al guardar se redondea, y sin esto un aviso recién
# creado podía quedar unos instantes en el futuro
_AHORA = cast(func.sysutcdatetime(), DATETIME2(3))


def _dentro_de(segundos: int) -> Any:
    return func.dateadd(literal_column("second"), segundos, _AHORA)


def _envio(id_envio: int) -> Any:
    return and_(_ENVIO.c.IdEntidad == _EN_CURSO, _ENVIO.c.IdEnvio == id_envio)


def _intentos_de(id_envio: int) -> Any:
    return and_(_INTENTO.c.IdEntidad == _EN_CURSO, _INTENTO.c.IdEnvio == id_envio)


def insertar(conn: Connection, aviso: Aviso, remitente: str, texto: str) -> int:
    """`texto` es lo que sale sin plantilla; la huella sigue siendo la del aviso pedido."""
    return int(
        conn.execute(
            insert(_ENVIO)
            .values(
                ClaveIdempotencia=aviso.clave,
                Huella=aviso.huella,
                Evento=aviso.evento,
                Categoria=aviso.categoria,
                IdCliente=aviso.id_cliente,
                IdUsuario=aviso.id_usuario,
                RelacionDeuda=aviso.relacion,
                Remitente=remitente,
                Asunto=aviso.asunto,
                Texto=texto,
                VersionPlantilla=aviso.version_plantilla,
                ViasMinimas=aviso.vias,
            )
            .returning(_ENVIO.c.IdEnvio)
        ).scalar_one()
    )


def existe(conn: Connection, clave: str) -> bool:
    """Sin bloqueos de rango: para tareas que ya corren de una en una."""
    return (
        conn.execute(
            select(_ENVIO.c.IdEnvio).where(
                _ENVIO.c.IdEntidad == _EN_CURSO, _ENVIO.c.ClaveIdempotencia == clave
            )
        ).first()
        is not None
    )


def vincular_contacto_anterior(
    conn: Connection, id_envio: int, id_historial: int
) -> None:
    conn.execute(
        insert(_CONTACTO_ANTERIOR).values(IdEnvio=id_envio, IdHistorial=id_historial)
    )


def contacto_anterior(
    conn: Connection, id_envio: int
) -> tuple[int | None, str, str | None] | None:
    """(cliente, campo, valor reemplazado) si el envío va al contacto anterior. Sin el
    historial al que apunta, el cliente sale nulo."""
    a, h = _CONTACTO_ANTERIOR.c, _HISTORIAL.c
    fila = conn.execute(
        select(h.IdCliente, h.CampoModificado, h.ValorAnterior)
        .select_from(
            _CONTACTO_ANTERIOR.outerjoin(
                _HISTORIAL,
                and_(h.IdEntidad == a.IdEntidad, h.IdHistorial == a.IdHistorial),
            )
        )
        .where(a.IdEntidad == _EN_CURSO, a.IdEnvio == id_envio)
    ).one_or_none()
    if fila is None:
        return None
    return fila.IdCliente, fila.CampoModificado or "", fila.ValorAnterior


def previo(conn: Connection, clave: str) -> tuple[int, bytes] | None:
    fila = conn.execute(
        select(_ENVIO.c.IdEnvio, _ENVIO.c.Huella)
        .with_hint(_ENVIO, "WITH (UPDLOCK, HOLDLOCK)")
        .where(_ENVIO.c.IdEntidad == _EN_CURSO, _ENVIO.c.ClaveIdempotencia == clave)
    ).one_or_none()
    return None if fila is None else (int(fila.IdEnvio), bytes(fila.Huella))


def tomar(
    conn: Connection, token: str, segundos: int, id_envio: int | None = None
) -> dict[str, Any] | None:
    """El envío que toca, con su reserva. Otro proceso no lo toma hasta que venza."""
    e = _ENVIO.c
    consulta = (
        select(
            e.IdEnvio,
            e.Evento,
            e.Categoria,
            e.IdCliente,
            e.IdUsuario,
            e.Remitente,
            e.Asunto,
            e.Texto,
            e.ViasMinimas,
            e.Rondas,
            _AHORA.label("Ahora"),
        )
        # El bloqueo dura hasta el commit: nadie más ve esta fila antes de reservarla
        .with_hint(_ENVIO, "WITH (UPDLOCK, READPAST, ROWLOCK)")
        .where(
            e.IdEntidad == _EN_CURSO,
            or_(
                and_(e.Estado == "Pendiente", e.ProximoUtc <= _AHORA),
                and_(e.Estado == "EnCurso", e.VenceUtc <= _AHORA),
            ),
        )
        .order_by(e.ProximoUtc, e.IdEnvio)
        .limit(1)
    )
    if id_envio is not None:
        consulta = consulta.where(e.IdEnvio == id_envio)
    fila = conn.execute(consulta).mappings().one_or_none()
    if fila is None:
        return None
    conn.execute(
        update(_ENVIO)
        .where(_envio(fila["IdEnvio"]))
        .values(Estado="EnCurso", Token=token, VenceUtc=_dentro_de(segundos))
    )
    return {str(k): v for k, v in fila.items()}


def milisegundos_para_el_proximo(
    conn: Connection, id_envio: int | None = None
) -> int | None:
    consulta = select(
        func.datediff_big(
            literal_column("millisecond"), _AHORA, func.min(_ENVIO.c.ProximoUtc)
        )
    )
    # No espera a los avisos que otra transacción larga aún no confirma
    consulta = consulta.with_hint(_ENVIO, "WITH (READPAST, READCOMMITTEDLOCK)")
    consulta = consulta.where(
        _ENVIO.c.IdEntidad == _EN_CURSO, _ENVIO.c.Estado == "Pendiente"
    )
    if id_envio is not None:
        consulta = consulta.where(_ENVIO.c.IdEnvio == id_envio)
    valor = conn.execute(consulta).scalar()
    return None if valor is None else max(int(valor), 0)


def ahora(conn: Connection) -> datetime:
    """El reloj de la base, el mismo con que se guardan los intentos."""
    return conn.execute(select(_AHORA)).scalar_one()


def _conserva_reserva(conn: Connection, id_envio: int, token: str) -> bool:
    """Con bloqueo hasta el commit. No se usa `rowcount`: el NOCOUNT que dejan otros
    lotes en la conexión da -1."""
    return (
        conn.execute(
            select(_ENVIO.c.IdEnvio)
            .with_hint(_ENVIO, "WITH (UPDLOCK, ROWLOCK)")
            .where(
                _envio(id_envio),
                _ENVIO.c.Estado == "EnCurso",
                _ENVIO.c.Token == token,
            )
        ).scalar_one_or_none()
        is not None
    )


def renovar(conn: Connection, id_envio: int, token: str, segundos: int) -> bool:
    if not _conserva_reserva(conn, id_envio, token):
        return False
    conn.execute(
        update(_ENVIO).where(_envio(id_envio)).values(VenceUtc=_dentro_de(segundos))
    )
    return True


def soltar(
    conn: Connection,
    id_envio: int,
    token: str,
    *,
    estado: str,
    motivo: str | None = None,
    proximo: datetime | None = None,
    nueva_ronda: bool = False,
) -> bool:
    if not _conserva_reserva(conn, id_envio, token):
        return False
    valores: dict[str, Any] = {
        "Estado": estado,
        "MotivoNoEnvio": motivo,
        "Token": null(),
        "VenceUtc": null(),
        "FinUtc": null() if estado == "Pendiente" else _AHORA,
    }
    if nueva_ronda:
        valores["Rondas"] = _ENVIO.c.Rondas + literal_column("1")
    if proximo is not None:
        valores["ProximoUtc"] = proximo
    conn.execute(update(_ENVIO).where(_envio(id_envio)).values(valores))
    if estado == "Pendiente" and motivo is not None and proximo is not None:
        # El motivo del envío cambia al entregarlo; este registro queda como evidencia
        conn.execute(
            insert(_APLAZAMIENTO).values(
                IdEnvio=id_envio, Motivo=motivo, HastaUtc=proximo
            )
        )
    return True


def intentos(conn: Connection, id_envio: int) -> list[Intento]:
    i = _INTENTO.c
    filas = conn.execute(
        select(i.Canal, i.Resultado, i.FinUtc)
        .where(_intentos_de(id_envio))
        .order_by(i.IdIntento)
    )
    return [Intento(f.Canal, f.Resultado, f.FinUtc) for f in filas]


def cerrar_huerfanos(conn: Connection, id_envio: int) -> None:
    conn.execute(
        update(_INTENTO)
        .where(_intentos_de(id_envio), _INTENTO.c.Resultado == "EnCurso")
        .values(Resultado="Fallido", Detalle="INTERRUMPIDO", FinUtc=_AHORA)
    )


def abrir_intento(
    conn: Connection, id_envio: int, canal: Canal, proveedor: str, destino: str
) -> int:
    # La reserva del envío impide que otro proceso numere a la vez; si no, lo hace la clave única
    previos = conn.execute(
        select(func.count())
        .select_from(_INTENTO)
        .where(_intentos_de(id_envio), _INTENTO.c.Canal == canal)
    ).scalar_one()
    return int(
        conn.execute(
            insert(_INTENTO)
            .values(
                IdEnvio=id_envio,
                Canal=canal,
                Proveedor=proveedor,
                Numero=int(previos) + 1,
                DestinoEnmascarado=destino,
            )
            .returning(_INTENTO.c.IdIntento)
        ).scalar_one()
    )


def cerrar_intento(
    conn: Connection, id_intento: int, entregado: bool, detalle: str | None
) -> None:
    conn.execute(
        update(_INTENTO)
        .where(
            _INTENTO.c.IdEntidad == _EN_CURSO,
            _INTENTO.c.IdIntento == id_intento,
            _INTENTO.c.Resultado == "EnCurso",
        )
        .values(
            Resultado="Entregado" if entregado else "Fallido",
            Detalle=detalle,
            FinUtc=_AHORA,
        )
    )


def orden(conn: Connection, id_cliente: int | None, evento: str) -> list[Canal]:
    """El orden más específico guardado: persona y evento, persona, evento o entidad."""
    o = _ORDEN.c
    persona_o_todas = o.IdCliente.is_(None)
    if id_cliente is not None:
        persona_o_todas = or_(o.IdCliente == id_cliente, persona_o_todas)
    filas = conn.execute(
        select(o.IdCliente, o.Evento, o.Canal)
        .where(
            o.IdEntidad == _EN_CURSO,
            persona_o_todas,
            or_(o.Evento == evento, o.Evento.is_(None)),
        )
        .order_by(o.Prioridad)
    ).all()
    for persona, por_evento in (
        (True, True),
        (True, False),
        (False, True),
        (False, False),
    ):
        canales = [
            f.Canal
            for f in filas
            if (f.IdCliente is not None) == persona
            and (f.Evento is not None) == por_evento
        ]
        if canales:
            return canales
    return []


def cobranza_del_dia(
    conn: Connection, id_envio: int, id_cliente: int, desde: datetime, hasta: datetime
) -> set[Canal]:
    """Canales por los que ya se le cobró hoy al cliente con otro aviso."""
    e, i = _ENVIO.c, _INTENTO.c
    return set(
        conn.execute(
            select(i.Canal)
            .distinct()
            .select_from(
                _INTENTO.join(
                    _ENVIO, and_(e.IdEntidad == i.IdEntidad, e.IdEnvio == i.IdEnvio)
                )
            )
            .where(
                i.IdEntidad == _EN_CURSO,
                e.Categoria == "COBRANZA",
                e.IdCliente == id_cliente,
                e.IdEnvio != id_envio,
                i.InicioUtc >= desde,
                i.InicioUtc < hasta,
                # Un intento interrumpido pudo llegar: cuenta como contacto del día
                or_(
                    i.Resultado.in_(("Entregado", "EnCurso")),
                    i.Detalle == "INTERRUMPIDO",
                ),
            )
        ).scalars()
    )


def bloquear_cobranza(conn: Connection, id_cliente: int) -> bool:
    """Bloquea la fila del cliente hasta el commit: dos cobros al mismo cliente se turnan."""
    return (
        conn.execute(
            select(_CLIENTE.c.IdCliente)
            .with_hint(_CLIENTE, "WITH (UPDLOCK, ROWLOCK)")
            .where(
                _CLIENTE.c.IdEntidad == _EN_CURSO, _CLIENTE.c.IdCliente == id_cliente
            )
        ).scalar_one_or_none()
        is not None
    )


def contacto_cliente(conn: Connection, id_cliente: int) -> Mapping[str, Any] | None:
    c = _CLIENTE.c
    fila = (
        conn.execute(
            select(
                c.TelefonoCelular,
                c.Email,
                c.EmailVerificadoPor,
            ).where(c.IdEntidad == _EN_CURSO, c.IdCliente == id_cliente)
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        return None
    return {
        "TelefonoCelular": fila["TelefonoCelular"],
        "Email": fila["Email"],
        "EmailVerificado": fila["EmailVerificadoPor"] is not None,
    }


def correo_usuario(conn: Connection, id_usuario: int) -> str | None:
    return conn.execute(
        select(_USUARIOS.c.Email).where(
            _USUARIOS.c.UsuarioID == id_usuario, _USUARIOS.c.Estado == "Activo"
        )
    ).scalar_one_or_none()


# --- Historial ---------------------------------------------------------------------


def _del_historial(*mas: Any) -> Select[Any]:
    e, c = _ENVIO.c, _CLIENTE.c
    nombre = func.trim(func.concat_ws(literal_column("' '"), c.Nombres, c.Apellidos))
    return select(
        e.IdEnvio,
        e.Evento,
        e.Categoria,
        e.Estado,
        e.MotivoNoEnvio,
        e.IdCliente,
        e.IdUsuario,
        e.CreadoUtc,
        e.FinUtc,
        func.coalesce(
            func.nullif(func.trim(c.RazonSocial), literal_column("''")), nombre
        ).label("Cliente"),
        *mas,
    ).select_from(
        _ENVIO.outerjoin(
            _CLIENTE, and_(c.IdEntidad == e.IdEntidad, c.IdCliente == e.IdCliente)
        )
    )


def _condiciones(filtros: Mapping[str, Any]) -> list[Any]:
    e, i = _ENVIO.c, _INTENTO.c
    condiciones: list[Any] = [
        e.IdEntidad == _EN_CURSO,
        e.CreadoUtc >= filtros["desde"],
        e.CreadoUtc < filtros["hasta"],
    ]
    for clave, columna in (
        ("cliente", e.IdCliente),
        ("evento", e.Evento),
        ("estado", e.Estado),
    ):
        if filtros[clave] is not None:
            condiciones.append(columna == filtros[clave])
    if filtros["canal"] is not None:
        condiciones.append(
            select(i.IdIntento)
            .where(
                i.IdEntidad == e.IdEntidad,
                i.IdEnvio == e.IdEnvio,
                i.Canal == filtros["canal"],
            )
            .correlate(_ENVIO)
            .exists()
        )
    return condiciones


def listar(
    conn: Connection, filtros: Mapping[str, Any], salto: int, cantidad: int
) -> tuple[Sequence[Mapping[str, Any]], int]:
    condiciones = _condiciones(filtros)
    total = conn.execute(
        select(func.count()).select_from(_ENVIO).where(*condiciones)
    ).scalar_one()
    filas = conn.execute(
        _del_historial()
        .where(*condiciones)
        .order_by(_ENVIO.c.CreadoUtc.desc(), _ENVIO.c.IdEnvio.desc())
        .offset(salto)
        .limit(cantidad)
    ).mappings()
    return [{str(k): v for k, v in f.items()} for f in filas], int(total)


def detalle(
    conn: Connection, id_envio: int
) -> (
    tuple[Mapping[str, Any], Sequence[Mapping[str, Any]], Sequence[Mapping[str, Any]]]
    | None
):
    """El envío, sus intentos y sus aplazamientos."""
    e, i, a = _ENVIO.c, _INTENTO.c, _APLAZAMIENTO.c
    fila = (
        conn.execute(
            _del_historial(
                e.Remitente,
                e.Asunto,
                e.Texto,
                e.VersionPlantilla,
                e.ViasMinimas,
                case((e.Estado == "Pendiente", e.ProximoUtc)).label("ProximoUtc"),
            ).where(_envio(id_envio))
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        return None
    # Se leen completas: la conexión no admite dos resultados abiertos
    lista = (
        conn.execute(
            select(
                i.Canal,
                i.Proveedor,
                i.Numero,
                i.DestinoEnmascarado,
                i.Resultado,
                i.Detalle,
                i.InicioUtc,
                i.FinUtc,
            )
            .where(_intentos_de(id_envio))
            .order_by(i.IdIntento)
        )
        .mappings()
        .all()
    )
    esperas = (
        conn.execute(
            select(a.Motivo, a.RegistradoUtc, a.HastaUtc)
            .where(a.IdEntidad == _EN_CURSO, a.IdEnvio == id_envio)
            .order_by(a.IdAplazamiento)
        )
        .mappings()
        .all()
    )
    return (
        {str(k): v for k, v in fila.items()},
        [{str(k): v for k, v in f.items()} for f in lista],
        [{str(k): v for k, v in f.items()} for f in esperas],
    )
