"""PDF de ventanilla construido solo con los campos autorizados del comprobante."""

import logging
from collections.abc import Mapping
from decimal import Decimal
from secrets import token_hex
from typing import Any

from sqlalchemy import Connection, bindparam, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import problema
from app.core.database.db import get_engine
from app.core.pdf.institucion import institucion_actual
from app.core.security.auth import Usuario
from app.core.security.cuentas import enmascarar_cuenta
from app.core.security.operador import (
    auditar,
    exigir_agencia,
    exigir_agencia_autorizada,
    exigir_id_interno,
)
from app.modules.parametros import diseno_comprobante
from app.modules.parametros.personalizacion_api import rotulo_cliente_para_comprobante
from app.modules.transacciones import comprobante_verificacion
from app.modules.transacciones.recibo_pdf import generar_recibo
from app.modules.transacciones.repository import comision_de
from app.modules.transacciones.service import transaccion_no_encontrada

logger = logging.getLogger(__name__)

_EVENTO_IMPRESION = {
    False: "TRX_COMPROBANTE_IMPRESO",
    True: "TRX_COMPROBANTE_REIMPRESO",
}
_OPERACIONES = {
    "Deposito": "Depósito",
    "Retiro": "Retiro",
    "Transferencia_Enviada": "Transferencia interna",
    "Aporte_Certificado": "Aporte a certificados",
    "Redencion_Certificado": "Pago de redención de certificados",
}
_INGRESOS = {"Deposito", "Aporte_Certificado"}


def _nombre_cajero(creado_por: object, usuario: Usuario, actor: int) -> str:
    """Nombre del cajero que registró la operación.

    Organizacion.Usuarios vive en SeguridadDB, no en CooperativaDB: unirla en la consulta
    del comprobante fallaba con «Invalid object name» (500, QA Azure traceId deec20fc).
    Se lee aparte, como Créditos (expediente.documento_operador) y Contabilidad
    (trazabilidad._nombres). Si SeguridadDB no responde, el comprobante igual sale: con
    el nombre de la sesión si quien imprime es quien registró, si no «No disponible».
    """
    if not isinstance(creado_por, int):
        return "No disponible"
    id_cajero = creado_por
    try:
        with get_engine("seguridad").connect() as seguridad:
            nombre = seguridad.execute(
                text("""
                    SELECT NULLIF(LTRIM(RTRIM(CONCAT(Nombres, ' ', Apellidos))), '')
                    FROM Organizacion.Usuarios WHERE UsuarioID = :id
                """),
                {"id": id_cajero},
            ).scalar_one_or_none()
    except SQLAlchemyError as exc:
        logger.warning("comprobante: sin nombre del cajero tipo=%s", type(exc).__name__)
        nombre = None
    if nombre:
        return str(nombre)
    return usuario.nombre if id_cajero == actor and usuario.nombre else "No disponible"


def _enmascarar(terminacion: object, ocultos: int | None = 4) -> str:
    digitos = str(terminacion or "")
    valida = len(digitos) == 4 and digitos.isascii() and digitos.isdecimal()
    return (
        enmascarar_cuenta("*" * ocultos + digitos)
        if valida and ocultos is not None
        else "****"
    )


def _es_reverso(fila: Mapping[str, Any]) -> bool:
    return fila.get("TipoOperacion") == "Reverso"


def _muestra_saldo(fila: Mapping[str, Any], reimpresion: bool) -> bool:
    """Solo si el titular o un autorizado estuvo en ventanilla con su documento revisado.

    Una reimpresión lo omite: quien la recibe puede ser otra persona.
    """
    return (
        not reimpresion
        and fila["RolPersona"] in ("Titular", "Autorizado")
        and bool(fila["DocumentoVerificado"])
    )


def _saldo_posterior(conn: Connection, id_transaccion: int) -> Any:
    """Saldo que dejó la operación con sus comisiones; no es el saldo actual."""
    return conn.execute(
        text("""
            SELECT TOP (1) m.SaldoPosterior
            FROM Transacciones.Transaccion AS t
            JOIN Cuentas.MovimientoTransaccion AS m ON m.IdCuenta = t.IdCuenta
            WHERE t.IdTransaccion = :id
              AND (m.IdTransaccion = t.IdTransaccion OR m.IdTransaccion IN (
                  SELECT c.IdTransaccionCobro FROM Transacciones.TransaccionComision AS c
                  WHERE c.IdTransaccion = t.IdTransaccion))
            ORDER BY m.IdMovimiento DESC
        """),
        {"id": id_transaccion},
    ).scalar_one_or_none()


def _comision(conn: Connection, tipo: str, id_transaccion: int) -> Any:
    if tipo != "Transferencia_Enviada":
        return comision_de(conn, id_transaccion)
    # La comisión de la recepción la paga el destinatario
    return conn.execute(
        text("""
            SELECT COALESCE(SUM(c.MontoAplicado), 0)
            FROM Transacciones.TransaccionComision AS c
            JOIN Transacciones.Transaccion AS t ON t.IdTransaccion = c.IdTransaccion
            JOIN Transacciones.Transaccion AS cobro
              ON cobro.IdTransaccion = c.IdTransaccionCobro
            WHERE c.IdTransaccion = :id AND cobro.IdCuenta = t.IdCuenta
        """),
        {"id": id_transaccion},
    ).scalar_one()


def _impuesto(conn: Connection, id_transaccion: int) -> Any:
    """Parte de la comisión que es impuesto (E7-05), de la cuenta del comprobante."""
    if (
        conn.execute(
            text(
                "SELECT COL_LENGTH(N'Transacciones.TransaccionComision', N'MontoImpuesto')"
            )
        ).scalar()
        is None
    ):
        return 0  # base sin la migración de E7-05
    return conn.execute(
        text("""
            SELECT COALESCE(SUM(c.MontoImpuesto), 0)
            FROM Transacciones.TransaccionComision AS c
            JOIN Transacciones.Transaccion AS t ON t.IdTransaccion = c.IdTransaccion
            JOIN Transacciones.Transaccion AS cobro
              ON cobro.IdTransaccion = c.IdTransaccionCobro
            WHERE c.IdTransaccion = :id AND cobro.IdCuenta = t.IdCuenta
        """),
        {"id": id_transaccion},
    ).scalar_one()


def _lineas(
    conn: Connection,
    fila: Mapping[str, Any],
    id_transaccion: int,
    numero: str,
    agencia: str,
    usuario: Usuario,
    reimpresion: bool,
) -> list[tuple[str, object]]:
    tipo = fila["TipoTransaccion"]
    # E7-08: el reverso devuelve en el mismo commit las comisiones de la original.
    reverso = _es_reverso(fila)
    propio = fila.get("NombreTipoPropio")
    lineas: list[tuple[str, object]] = [
        ("Comprobante", numero),
        ("Agencia", agencia),
        ("Cajero", str(fila["Cajero"]).strip()),
        (
            "Operación",
            f"Reverso de {propio or _OPERACIONES[tipo].lower()}"
            if reverso
            else propio or _OPERACIONES[tipo],
        ),
    ]
    if reverso:
        lineas.append(
            ("Comprobante reversado", str(fila["ComprobanteOriginal"] or "").strip())
        )
    lineas.append(("Cuenta", _enmascarar(fila["Terminacion"], fila.get("Ocultos", 4))))
    if tipo == "Transferencia_Enviada":
        lineas.append(
            (
                "Cuenta destino",
                _enmascarar(fila["TerminacionDestino"], fila.get("OcultosDestino", 4)),
            )
        )
    origen = int(fila["IdTransaccionRelacionada"]) if reverso else id_transaccion
    monto = Decimal(str(fila["Monto"]))
    comision = Decimal(str(_comision(conn, tipo, origen)))
    impuesto = Decimal(str(_impuesto(conn, origen))) if comision else Decimal(0)
    lineas += [
        ("Monto", monto),
        ("Comisión devuelta" if reverso else "Comisión", comision - impuesto),
    ]
    if impuesto:
        lineas.append(
            (
                "Impuesto devuelto" if reverso else "Impuesto de la comisión",
                impuesto,
            )
        )
    if fila["Persona"] and not reverso:
        lineas.append(("En ventanilla", fila["Persona"]))
    # La comisión debita la cuenta aunque el movimiento de efectivo sea un ingreso.
    ingreso = tipo in _INGRESOS
    total = monto - comision if ingreso else monto + comision
    etiqueta = "Total acreditado" if ingreso else "Total debitado"
    lineas.append(("Total reversado" if reverso else etiqueta, total))
    if not reverso and _muestra_saldo(fila, reimpresion):
        saldo = _saldo_posterior(conn, id_transaccion)
        if saldo is not None:
            lineas.append(("Saldo posterior", Decimal(str(saldo))))
    return [
        *lineas,
        ("Fecha contable", fila["FechaContable"]),
        ("Fecha de operación", fila["FechaHoraSistema"]),
        ("Generado por", usuario.nombre),
        ("Generado el", fila["ImpresoEn"]),
    ]


def imprimir(conn: Connection, usuario: Usuario, id_transaccion: int, ip: str) -> bytes:
    actor = exigir_id_interno(usuario.interno())
    agencia = exigir_agencia(usuario)
    exigir_agencia_autorizada(usuario, agencia)
    with conn.begin():
        fila = (
            conn.execute(
                text("""
                SELECT t.NumeroComprobante, t.TipoTransaccion, t.Monto, t.Estado,
                       t.TipoOperacion, t.IdTransaccionRelacionada,
                       o.NumeroComprobante AS ComprobanteOriginal,
                       t.FechaHoraSistema, f.Fecha AS FechaContable,
                       RIGHT(RTRIM(c.NumeroCuenta), 4) AS Terminacion, LEN(c.NumeroCuenta)-4 AS Ocultos,
                       RIGHT(RTRIM(d.NumeroCuenta), 4) AS TerminacionDestino, LEN(d.NumeroCuenta)-4 AS OcultosDestino,
                       t.CreadoPor, tp.Nombre AS NombreTipoPropio,
                       p.Rol AS RolPersona, p.DocumentoVerificado,
                       COALESCE(p.Nombre, NULLIF(TRIM(cl.RazonSocial), ''),
                           NULLIF(TRIM(CONCAT_WS(' ', cl.Nombres, cl.Apellidos)), ''))
                           AS Persona,
                       CASE WHEN EXISTS (
                           SELECT 1 FROM Transacciones.ComprobanteImpresion AS i
                           WHERE i.IdTransaccion = t.IdTransaccion
                       ) THEN 1 ELSE 0 END AS Reimpresion,
                       CONVERT(datetime2, SYSDATETIMEOFFSET()
                           AT TIME ZONE 'SA Pacific Standard Time') AS ImpresoEn
                FROM Transacciones.Transaccion AS t WITH (UPDLOCK, HOLDLOCK)
                JOIN Caja.JornadasCaja AS j ON j.IdJornadaCaja = t.IdJornadaCaja
                JOIN Cuentas.Cuenta AS c ON c.IdCuenta = t.IdCuenta
                JOIN Contabilidad.FechaContable AS f ON f.IdFechaContable = t.IdFechaContable
                LEFT JOIN Cuentas.Cuenta AS d ON d.IdCuenta = t.IdCuentaDestino
                LEFT JOIN Transacciones.TransaccionPersona AS p
                  ON p.IdTransaccion = t.IdTransaccion
                LEFT JOIN Clientes.Cliente AS cl ON cl.IdCliente = p.IdCliente
                LEFT JOIN Transacciones.Transaccion AS o
                  ON o.IdTransaccion = t.IdTransaccionRelacionada
                 AND t.TipoOperacion = 'Reverso'
                -- El reverso muestra el tipo propio de la operación que reversa.
                LEFT JOIN Transacciones.TransaccionTipoEntidad AS tp
                  ON tp.IdEntidad = t.IdEntidad
                 AND tp.IdTransaccion = COALESCE(o.IdTransaccion, t.IdTransaccion)
                WHERE t.IdTransaccion = :id AND t.IdAgencia = :agencia
                  AND j.IdAgencia = :agencia AND j.IdUsuario = :actor
                  AND t.Estado = 'Completada'
                  AND (t.TipoOperacion = 'Normal'
                       OR (t.TipoOperacion = 'Reverso' AND o.Estado = 'Reversada'))
                  AND t.IdTarjeta IS NULL
                  AND t.TipoTransaccion IN :tipos
            """).bindparams(bindparam("tipos", expanding=True)),
                {
                    "id": id_transaccion,
                    "agencia": agencia,
                    "actor": actor,
                    "tipos": sorted(_OPERACIONES),
                },
            )
            .mappings()
            .one_or_none()
        )
        if fila is None:
            raise transaccion_no_encontrada()
        numero = str(fila["NumeroComprobante"] or "").strip()
        if not numero:
            raise problema(
                409, "COMPROBANTE_NO_DISPONIBLE", "La operación no tiene comprobante."
            )
        fila = {**fila, "Cajero": _nombre_cajero(fila["CreadoPor"], usuario, actor)}
        reimpresion = bool(fila["Reimpresion"])
        tipo = "Reimpresion" if reimpresion else "Original"
        with auditar(
            _EVENTO_IMPRESION[reimpresion],
            "Transacciones.Transaccion",
            usuario,
            ip,
            tipo,
        ) as registro:
            institucion = institucion_actual(conn)
            lineas = _lineas(
                conn, fila, id_transaccion, numero, agencia, usuario, reimpresion
            )
            rotulo = (
                rotulo_cliente_para_comprobante(conn)
                if fila["RolPersona"] == "Titular" and not _es_reverso(fila)
                else None
            )
            codigo = None
            if comprobante_verificacion.disponible(conn):
                codigo = token_hex(16).upper()
                lineas.append(("Código de verificación", codigo))
            contenido = generar_recibo(
                institucion,
                lineas,
                fila["Estado"],
                reimpresion,
                rotulo_persona=rotulo or "En ventanilla",
                diseno=diseno_comprobante.leer(conn),
            )
            parametros = {"id": id_transaccion, "tipo": tipo, "actor": actor}
            if codigo is not None:
                comprobante_verificacion.registrar_impresion(
                    conn, parametros, codigo, contenido
                )
            else:
                conn.execute(
                    text("""
                        INSERT Transacciones.ComprobanteImpresion (IdTransaccion, Tipo, ImpresoPor)
                        VALUES (:id, :tipo, :actor)
                    """),
                    parametros,
                )
            registro.id_registro = str(id_transaccion)
            try:
                registro.confirmar(conn)
            except SQLAlchemyError as error:
                raise problema(
                    500,
                    "AUDITORIA_COMPROBANTE_NO_DISPONIBLE",
                    "No se pudo registrar la impresión.",
                ) from error
        return contenido
