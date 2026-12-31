"""Avisos de los hechos del negocio (NOT-I03.1).

Cada función compone el texto y lo guarda en la transacción de quien llama: si el aviso no
se puede guardar, falla la operación entera. Se envía al devolver la conexión, ya
confirmada. Los textos no llevan números completos, correos, teléfonos, claves ni IP.
"""

from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from decimal import Decimal
from functools import partial

from sqlalchemy import Connection, RowMapping, text

from app.core.api.errors import problema
from app.core.database import entidad
from app.modules.cuentas.schemas import CupoEfectivo
from app.modules.notificaciones.modelos import Aviso, Categoria, en_una_linea

# `service` se importa dentro de las funciones: llega a clientes, que usa este módulo

_CAMPOS = {
    "nombres": "nombres",
    "apellidos": "apellidos",
    "razon_social": "razón social",
    "nombre_comercial": "nombre comercial",
    "id_actividad_economica": "actividad económica",
    "estado_civil": "estado civil",
    "telefono_convencional": "teléfono fijo",
    "telefono_celular": "teléfono celular",
    "email": "correo electrónico",
    "fecha_nacimiento": "fecha de nacimiento",
    "tipo_documento": "tipo de documento",
    "identificacion": "número de identificación",
    "direccion": "dirección",
    "correo_secundario": "correo electrónico secundario",
}
# Campo del historial y sufijo de la clave del aviso al contacto reemplazado
_CONTACTOS = (
    ("email", "Email", ":ANTERIOR"),
    ("telefono_celular", "TelefonoCelular", ":ANTERIOR_CELULAR"),
)
_LIMITES = {
    "monto_max_transaccion": "el límite por operación",
    "cupo_diario": "el límite diario",
    "cupo_mensual": "el límite mensual",
    "max_transacciones_dia": "el número de operaciones al día",
}


def movimiento(conn: Connection, id_movimiento: int) -> None:
    fila = (
        conn.execute(
            text("""
            SELECT c.IdCliente, c.NumeroCuenta, p.NombreProducto, t.TipoTransaccion,
                   tt.Nombre, t.TipoOperacion, t.NumeroComprobante, t.RegistroUnico,
                   m.TipoMovimiento, m.Monto, m.FechaHoraSistema
            FROM Cuentas.MovimientoTransaccion m
            JOIN Transacciones.Transaccion t ON t.IdTransaccion = m.IdTransaccion
            JOIN Cuentas.Cuenta c ON c.IdCuenta = m.IdCuenta
            LEFT JOIN Transacciones.TipoTransaccion tt
              ON tt.CodigoTipo = t.TipoTransaccion
            LEFT JOIN ProductosFinancieros.Producto p ON p.IdProducto = c.IdProducto
            WHERE m.IdMovimiento = :id
        """),
            {"id": id_movimiento},
        )
        .mappings()
        .one()
    )
    credito = str(fila["TipoMovimiento"]).strip() == "C"
    reverso = str(fila["TipoOperacion"]).strip() == "Reverso"
    if reverso:
        evento, asunto = "MOVIMIENTO_REVERSO", "Reverso en su cuenta"
    elif credito:
        evento, asunto = "MOVIMIENTO_CREDITO", "Dinero recibido en su cuenta"
    else:
        evento, asunto = "MOVIMIENTO_DEBITO", "Dinero debitado de su cuenta"
    tipo = _tipo(fila["Nombre"], fila["TipoTransaccion"])
    producto = en_una_linea(fila["NombreProducto"] or "")
    cuenta = _cuenta(fila["NumeroCuenta"]) + (f" ({producto})" if producto else "")
    referencia = str(fila["NumeroComprobante"] or fila["RegistroUnico"]).strip()
    fecha = f"{fila['FechaHoraSistema']:%d/%m/%Y a las %H:%M}"
    _guardar(
        conn,
        clave=f"MOV:{id_movimiento}",
        evento=evento,
        categoria="OPERACION",
        asunto=asunto,
        hecho=(
            f"Transacción exitosa. {'Reverso de ' if reverso else ''}{tipo}: se "
            f"{'acreditó' if credito else 'debitó'} {_dinero(fila['Monto'])} en su "
            f"cuenta {cuenta} el {fecha}. Referencia: {referencia}."
        ),
        monto=fila["Monto"],
        datos={"cuenta": cuenta, "fecha": fecha, "referencia": referencia},
        id_cliente=fila["IdCliente"],
    )


def rechazo(conn: Connection, id_transaccion: int) -> None:
    fila = (
        conn.execute(
            text("""
            SELECT c.IdCliente, c.NumeroCuenta, t.TipoTransaccion, tt.Nombre,
                   t.NumeroComprobante, t.RegistroUnico, t.Monto, t.FechaHoraSistema
            FROM Transacciones.Transaccion t
            JOIN Cuentas.Cuenta c ON c.IdCuenta = t.IdCuenta
            LEFT JOIN Transacciones.TipoTransaccion tt
              ON tt.CodigoTipo = t.TipoTransaccion
            WHERE t.IdTransaccion = :id
        """),
            {"id": id_transaccion},
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:  # sin cuenta no hay a quién avisar
        return
    referencia = str(fila["NumeroComprobante"] or fila["RegistroUnico"]).strip()
    cuenta = _cuenta(fila["NumeroCuenta"])
    fecha = f"{fila['FechaHoraSistema']:%d/%m/%Y a las %H:%M}"
    _guardar(
        conn,
        clave=f"RECHAZO:{id_transaccion}",
        evento="OPERACION_RECHAZADA",
        categoria="OPERACION",
        asunto="Operación rechazada en su cuenta",
        hecho=(
            f"Se rechazó la operación {_tipo(fila['Nombre'], fila['TipoTransaccion'])} "
            f"por {_dinero(fila['Monto'])} en su cuenta {cuenta} "
            f"el {fecha}. Referencia: {referencia}."
        ),
        monto=fila["Monto"],
        datos={"cuenta": cuenta, "fecha": fecha, "referencia": referencia},
        id_cliente=fila["IdCliente"],
    )


def operacion_por_confirmar(conn: Connection, id_operacion: int) -> None:
    """Pide al cliente que confirme una operación retenida, con los datos para reconocerla."""
    telefono = _telefono(conn)
    if telefono is None:
        # Sin un número al que llamar el cliente no puede comprobar el aviso.
        raise problema(
            503, "CONFIGURACION_INCOMPLETA", "Falta el teléfono de la institución."
        )
    fila = _operacion_inusual(conn, id_operacion)
    comision = fila["ComisionReservada"]
    _guardar(
        conn,
        clave=f"INUSUAL:{id_operacion}",
        evento="OPERACION_POR_CONFIRMAR",
        categoria="OPERACION",
        asunto="Confirme una operación en su cuenta",
        hecho=(
            f"El {fila['Creada']:%d/%m/%Y a las %H:%M} recibimos por el canal "
            f"{_canal_inusual(fila)} una orden de "
            f"{_tipo(fila['Nombre'], fila['TipoTransaccion'])} por {_dinero(fila['Monto'])}"
            + (f" más {_dinero(comision)} de comisión" if comision else "")
            + f" desde su cuenta {_cuenta_inusual(fila)}. Todavía no se ejecuta: el dinero "
            "está reservado hasta que usted la confirme o la rechace, a más tardar el "
            f"{fila['Vence']:%d/%m/%Y a las %H:%M}. Referencia: {_referencia(id_operacion)}."
        ),
        id_cliente=fila["IdCliente"],
        telefono=telefono,
    )


def operacion_no_completada(conn: Connection, id_operacion: int) -> None:
    """La operación se rechazó, venció o falló; el dinero no salió de la cuenta."""
    fila = _operacion_inusual(conn, id_operacion)
    motivo = {
        "Rechazada": "porque usted la rechazó",
        "Expirada": "porque venció el plazo para confirmarla",
    }.get(fila["Estado"], "porque no cumplió una validación al ejecutarla")
    _guardar(
        conn,
        clave=f"INUSUAL:{id_operacion}:FIN",
        evento="OPERACION_NO_COMPLETADA",
        categoria="OPERACION",
        asunto="No se ejecutó una operación en su cuenta",
        hecho=(
            f"El {fila['Resuelta']:%d/%m/%Y a las %H:%M} se cerró sin ejecutar la orden de "
            f"{_tipo(fila['Nombre'], fila['TipoTransaccion'])} por {_dinero(fila['Monto'])} "
            f"recibida por el canal {_canal_inusual(fila)} desde su cuenta "
            f"{_cuenta_inusual(fila)}, {motivo}. El dinero reservado volvió a estar "
            f"disponible. Referencia: {_referencia(id_operacion)}."
        ),
        id_cliente=fila["IdCliente"],
        # Un dato faltante no debe impedir que se devuelva el dinero.
        telefono=_telefono(conn),
    )


def documento_vencido(
    conn: Connection, id_cliente: int, id_documento: int, fecha: date
) -> None:
    _guardar(
        conn,
        clave=f"DOC:{id_documento}:{fecha:%Y%m%d}",
        evento="DOCUMENTO_VENCIDO",
        categoria="INFORMATIVO",
        asunto="Su documento de identificación venció",
        hecho=(
            f"Su documento de identificación venció el {fecha:%d/%m/%Y}. "
            "Acérquese a actualizarlo."
        ),
        id_cliente=id_cliente,
        que="este aviso",
        omitir_si_existe=True,
    )


def tarjeta_vencida(conn: Connection, id_tarjeta: int) -> None:
    id_cliente, tarjeta = _tarjeta(conn, id_tarjeta)
    _guardar(
        conn,
        clave=f"TARVENCE:{id_tarjeta}",
        evento="TARJETA_VENCIDA",
        categoria="INFORMATIVO",
        asunto="Su tarjeta de débito venció",
        hecho=f"Su tarjeta de débito {tarjeta} venció. Acérquese a renovarla.",
        id_cliente=id_cliente,
        que="este aviso",
        omitir_si_existe=True,
    )


def pin_cambiado(conn: Connection, id_tarjeta: int, clave: str | None = None) -> None:
    """Sin `clave`, la del cambio recién escrito en el historial de la tarjeta."""
    if clave is None:
        id_historial = conn.execute(
            text("""
            SELECT MAX(IdHistorial) FROM Tarjeta.TarjetaHis
            WHERE IdTarjeta = :id AND TipoEvento = 'CambioPin'
        """),
            {"id": id_tarjeta},
        ).scalar_one()
        clave = f"PIN_HIS:{id_historial}"
    id_cliente, tarjeta = _tarjeta(conn, id_tarjeta)
    _guardar(
        conn,
        clave=clave,
        evento="PIN_CAMBIADO",
        categoria="SEGURIDAD",
        asunto="Se cambió la clave de su tarjeta",
        hecho=f"{_ahora(conn)} se cambió la clave de su tarjeta {tarjeta}.",
        id_cliente=id_cliente,
        que="este cambio",
    )


def autorizado(conn: Connection, id_titular: int, id_aut: int, alta: bool) -> None:
    numero = conn.execute(
        text("""
        SELECT c.NumeroCuenta FROM Cuentas.CuentaAutorizado a
        JOIN Cuentas.Cuenta c ON c.IdCuenta = a.IdCuenta
        WHERE a.IdCuentaAutorizado = :id
    """),
        {"id": id_aut},
    ).scalar_one()
    accion = "agregó" if alta else "retiró"
    _guardar(
        conn,
        clave=f"AUT:{id_aut}:{'ALTA' if alta else 'FIN'}",
        evento="AUTORIZADO_AGREGADO" if alta else "AUTORIZADO_RETIRADO",
        categoria="SEGURIDAD",
        asunto="Cambio en las personas autorizadas de su cuenta",
        hecho=(
            f"{_ahora(conn)} se {accion} una persona autorizada en su cuenta "
            f"{_cuenta(numero)}."
        ),
        id_cliente=id_titular,
        que="este cambio",
    )


def cupo_cambiado(
    conn: Connection,
    id_cuenta: int,
    id_canal: int,
    antes: CupoEfectivo,
    despues: CupoEfectivo,
) -> None:
    """Compara lo que regía con lo que rige; si nada cambió para el cliente, no avisa.
    Se llama después de escribir el historial: su identificador más alto es la clave."""
    cambios = [
        f"{nombre} de {_limite(previo)} a {_limite(nuevo)}"
        for campo, nombre in _LIMITES.items()
        if (previo := getattr(antes, campo)) != (nuevo := getattr(despues, campo))
    ]
    if not cambios and antes.fecha_vigencia == despues.fecha_vigencia:
        return
    if not cambios:
        cambio = "se cambió la vigencia de los límites"
    elif len(cambios) == 1:
        cambio = f"se cambió {cambios[0]}"
    else:
        cambio = f"se cambiaron {', '.join(cambios[:-1])} y {cambios[-1]}"
    hasta = despues.fecha_vigencia
    vigencia = f" Vigente hasta el {hasta:%d/%m/%Y}." if hasta else ""
    fila = conn.execute(
        text("""
        SELECT c.IdCliente, c.NumeroCuenta, ca.NombreCanal,
               (SELECT MAX(h.IdCupoModHis) FROM Canal.CuposModHis h
                WHERE h.IdCanalCupoCliente = cc.IdCanalCupo) AS IdHistorial
        FROM Canal.CanalCupoClienteCustom cc
        JOIN Cuentas.Cuenta c ON c.IdCuenta = cc.IdCuenta
        JOIN Canal.Canal ca ON ca.IdCanal = cc.IdCanal
        WHERE cc.IdCuenta = :cuenta AND cc.IdCanal = :canal
    """),
        {"cuenta": id_cuenta, "canal": id_canal},
    ).one()
    _guardar(
        conn,
        clave=f"CUPO:{fila.IdHistorial}",
        evento="CUPO_CAMBIADO",
        categoria="SEGURIDAD",
        asunto="Cambio en los límites de su cuenta",
        hecho=(
            f"{_ahora(conn)} {cambio} para {en_una_linea(fila.NombreCanal)} en su cuenta "
            f"{_cuenta(fila.NumeroCuenta)}.{vigencia}"
        ),
        id_cliente=fila.IdCliente,
        que="este cambio",
    )


def datos_cambiados(conn: Connection, id_cliente: int, campos: Iterable[str]) -> None:
    """Se llama después de escribir el historial: su identificador más alto es la clave.
    Si cambió el correo o el celular, avisa además al que había antes."""
    from app.modules.notificaciones import service

    cambiados = set(campos)
    ultimo = conn.execute(
        text("SELECT MAX(IdHistorial) FROM Clientes.ClientesHis WHERE IdCliente = :id"),
        {"id": id_cliente},
    ).scalar_one()
    nombres = ", ".join(sorted(_CAMPOS[c] for c in cambiados))
    aviso = partial(
        _guardar,
        conn,
        evento="DATOS_CAMBIADOS",
        categoria="SEGURIDAD",
        asunto="Se cambiaron sus datos",
        hecho=f"{_ahora(conn)} se actualizaron estos datos de su registro: {nombres}.",
        id_cliente=id_cliente,
        que="este cambio",
    )
    clave = f"DATOS:{ultimo}"
    aviso(clave=clave)
    for campo, columna, sufijo in _CONTACTOS:
        if campo not in cambiados:
            continue
        anterior = conn.execute(
            text("""
            SELECT TOP (1) IdHistorial, ValorAnterior FROM Clientes.ClientesHis
            WHERE IdCliente = :id AND CampoModificado = :campo
            ORDER BY IdHistorial DESC
        """),
            {"id": id_cliente, "campo": columna},
        ).one()
        if not service.contactos_anteriores(columna, anterior.ValorAnterior):
            continue
        id_envio = aviso(clave=clave + sufijo)
        if id_envio is not None:
            service.vincular_contacto_anterior(conn, id_envio, anterior.IdHistorial)


def alerta(conn: Connection, id_alerta: int, regla: str, id_usuario: int) -> None:
    _guardar(
        conn,
        clave=f"ALERTA:{id_alerta}:{id_usuario}",
        evento="ALERTA_SEGURIDAD",
        categoria="SEGURIDAD",
        asunto="Alerta de seguridad por revisar",
        hecho=(
            f"Se generó la alerta de seguridad número {id_alerta}: "
            f"{en_una_linea(regla)}. Revísela en el sistema."
        ),
        id_usuario=id_usuario,
        que="esta actividad",
        omitir_si_existe=True,
    )


def acceso_personal(conn: Connection, clave: str, hecho: str, id_usuario: int) -> None:
    """Cambio o intento sobre la cuenta de un usuario interno, avisado a esa persona."""
    _guardar(
        conn,
        clave=clave,
        evento="SEG_PERSONAL",
        categoria="SEGURIDAD",
        asunto="Seguridad de su cuenta",
        hecho=hecho,
        id_usuario=id_usuario,
        que="esta actividad",
        omitir_si_existe=True,
    )


def alertas_negocio_creadas(
    conn: Connection, usuarios: Iterable[int], regla: str, ids: Sequence[int]
) -> None:
    """Un aviso por persona, aunque la corrida haya creado muchas alertas."""
    if len(ids) == 1:
        hecho = f"Se generó la alerta número {ids[0]}: {regla}. Revísela"
    else:
        hecho = f"Se generaron {len(ids)} alertas: {regla}. Revíselas"
    _avisar_responsables(
        conn,
        usuarios,
        # La primera alerta identifica la regla y la corrida
        clave=f"ALERTA_NEGOCIO:{ids[0]}",
        evento="ALERTA_NEGOCIO_CREADA",
        asunto="Alertas de gestión por revisar",
        hecho=hecho,
    )


def alerta_negocio_reasignada(
    conn: Connection,
    usuarios: Iterable[int],
    regla: str,
    id_alerta: int,
    id_historial: int,
) -> None:
    _avisar_responsables(
        conn,
        usuarios,
        # Con el historial y no la alerta: si vuelve a la misma persona, avisa otra vez
        clave=f"ALERTA_NEGOCIO_HIS:{id_historial}",
        evento="ALERTA_NEGOCIO_REASIGNADA",
        asunto="Se le asignó una alerta de gestión",
        hecho=f"Se le asignó la alerta número {id_alerta}: {regla}. Revísela",
    )


def _avisar_responsables(
    conn: Connection,
    usuarios: Iterable[int],
    *,
    clave: str,
    evento: str,
    asunto: str,
    hecho: str,
) -> None:
    """Aviso de trabajo a personal interno, sin el texto de seguridad de `_guardar`.
    INFORMATIVO: basta una vía y sale a cualquier hora. OPERACION exige dos."""
    from app.modules.notificaciones import service

    usuarios = sorted(usuarios)
    if not usuarios:
        return
    firma = service.remitente(conn)
    for id_usuario in usuarios:
        aviso = Aviso(
            clave=f"{clave}:{id_usuario}",
            evento=evento,
            categoria="INFORMATIVO",
            asunto=asunto,
            texto=f"{en_una_linea(hecho)} en Alertas de gestión.",
            id_usuario=id_usuario,
        )
        service.encolar_nuevo(conn, aviso, firma)
    actual = entidad.actual() or entidad.Entidad(entidad.id_actual())
    service.programar_despacho(conn, actual)


# --- Comunes -----------------------------------------------------------------------


def _guardar(
    conn: Connection,
    *,
    clave: str,
    evento: str,
    categoria: Categoria,
    asunto: str,
    hecho: str,
    id_cliente: int | None = None,
    id_usuario: int | None = None,
    monto: Decimal | None = None,
    datos: Mapping[str, str] | None = None,
    que: str = "esta operación",
    omitir_si_existe: bool = False,
    telefono: str | None = None,
) -> int | None:
    from app.modules.notificaciones import repository, service

    if omitir_si_existe and repository.existe(conn, clave):
        return None
    institucion = service.remitente(conn)
    aviso = Aviso(
        clave=clave,
        evento=evento,
        categoria=categoria,
        asunto=asunto,
        texto=(
            f"{hecho} Si no reconoce {que}, comuníquese de inmediato con "
            f"{institucion.rstrip('.')}"
            f"{f', teléfono {telefono}' if telefono else ''}."
        ),
        id_cliente=id_cliente,
        id_usuario=id_usuario,
        monto=monto,
        datos=datos or {},
    )
    id_envio = service.encolar_nuevo(conn, aviso, institucion)
    actual = entidad.actual() or entidad.Entidad(entidad.id_actual())
    service.programar_despacho(conn, actual)
    return id_envio


def _operacion_inusual(conn: Connection, id_operacion: int) -> RowMapping:
    return (
        conn.execute(
            text("""
            SELECT o.IdCliente, o.TipoTransaccion, o.Monto, o.ComisionReservada, o.Estado,
                   o.Creada, o.Vence, o.Resuelta, c.NumeroCuenta, ca.NombreCanal, tt.Nombre,
                   COALESCE(tp.Nombre, p.NombreProducto) AS TipoProducto
            FROM Transacciones.OperacionInusual o
            JOIN Cuentas.Cuenta c ON c.IdCuenta = o.IdCuenta
            JOIN Canal.Canal ca ON ca.IdCanal = o.IdCanal
            LEFT JOIN Transacciones.TipoTransaccion tt
              ON tt.CodigoTipo = o.TipoTransaccion
            LEFT JOIN ProductosFinancieros.Producto p ON p.IdProducto = c.IdProducto
            LEFT JOIN ProductosFinancieros.TipoProducto tp
              ON tp.IdTipoProducto = p.IdTipoProducto
            WHERE o.IdOperacion = :id
        """),
            {"id": id_operacion},
        )
        .mappings()
        .one()
    )


def _canal_inusual(fila: RowMapping) -> str:
    return en_una_linea(fila["NombreCanal"])


def _cuenta_inusual(fila: RowMapping) -> str:
    producto = en_una_linea(fila["TipoProducto"] or "")
    return _cuenta(fila["NumeroCuenta"]) + (f" ({producto})" if producto else "")


def _referencia(id_operacion: int) -> str:
    return f"OPI-{id_operacion:08d}"


def _telefono(conn: Connection) -> str | None:
    """Teléfono de la institución, leído como su nombre: en esta conexión y sin ocultar
    errores SQL. None si falta o si no es un número."""
    from app.modules.organizacion import repository as organizacion

    perfil = organizacion.obtener_entidad(conn)
    telefono = en_una_linea((perfil or {}).get("telefono") or "")
    return telefono if sum(c.isdigit() for c in telefono) >= 7 else None


def _tarjeta(conn: Connection, id_tarjeta: int) -> tuple[int, str]:
    fila = conn.execute(
        text(
            "SELECT IdCliente, NumeroEnmascarado FROM Tarjeta.Tarjeta "
            "WHERE IdTarjeta = :id"
        ),
        {"id": id_tarjeta},
    ).one()
    return fila.IdCliente, f"terminada en {_final(fila.NumeroEnmascarado)}"


def _ahora(conn: Connection) -> str:
    """«El 30/12/2026 a las 10:15», hora de Ecuador según SQL Server. Es la lectura de
    `transacciones.nucleo.reloj`, que no se importa porque ese módulo usa este."""
    ahora = conn.execute(
        text(
            "SELECT CONVERT(datetime2, SYSDATETIMEOFFSET() "
            "AT TIME ZONE 'SA Pacific Standard Time')"
        )
    ).scalar_one()
    return f"El {ahora:%d/%m/%Y a las %H:%M}"


def _final(numero: object) -> str:
    return str(numero or "").strip()[-4:]


def _cuenta(numero: object) -> str:
    return f"terminada en {_final(numero)}"


def _tipo(nombre: str | None, codigo: str) -> str:
    return en_una_linea(nombre or str(codigo).replace("_", " "))


def _dinero(monto: Decimal) -> str:
    return f"${monto:,.2f}"


def _limite(valor: Decimal | int) -> str:
    return _dinero(valor) if isinstance(valor, Decimal) else str(valor)
