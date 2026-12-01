"""PDF de ventanilla construido solo con los campos autorizados del comprobante."""

from sqlalchemy import Connection, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import problema
from app.core.pdf.documento import DocumentoPdf
from app.core.pdf.institucion import institucion_actual
from app.core.security.auth import Usuario
from app.core.security.operador import (
    auditar,
    exigir_agencia,
    exigir_agencia_autorizada,
    exigir_id_interno,
)
from app.modules.transacciones.repository import comision_de
from app.modules.transacciones.service import transaccion_no_encontrada


def imprimir(conn: Connection, usuario: Usuario, id_transaccion: int, ip: str) -> bytes:
    actor = exigir_id_interno(usuario.interno())
    agencia = exigir_agencia(usuario)
    exigir_agencia_autorizada(usuario, agencia)
    with conn.begin():
        fila = (
            conn.execute(
                text("""
                SELECT t.NumeroComprobante, t.TipoTransaccion, t.Monto,
                       t.FechaHoraSistema, f.Fecha AS FechaContable,
                       RIGHT(RTRIM(c.NumeroCuenta), 4) AS Terminacion,
                       CONCAT(u.Nombres, ' ', u.Apellidos) AS Cajero,
                       CASE WHEN EXISTS (
                           SELECT 1 FROM Transacciones.ComprobanteImpresion AS p
                           WHERE p.IdTransaccion = t.IdTransaccion
                       ) THEN 1 ELSE 0 END AS Reimpresion,
                       CONVERT(datetime2, SYSDATETIMEOFFSET()
                           AT TIME ZONE 'SA Pacific Standard Time') AS ImpresoEn
                FROM Transacciones.Transaccion AS t WITH (UPDLOCK, HOLDLOCK)
                JOIN Caja.JornadasCaja AS j ON j.IdJornadaCaja = t.IdJornadaCaja
                JOIN Cuentas.Cuenta AS c ON c.IdCuenta = t.IdCuenta
                JOIN Contabilidad.FechaContable AS f ON f.IdFechaContable = t.IdFechaContable
                LEFT JOIN Organizacion.Usuarios AS u ON u.UsuarioID = t.CreadoPor
                WHERE t.IdTransaccion = :id AND t.IdAgencia = :agencia
                  AND j.IdAgencia = :agencia AND j.IdUsuario = :actor
                  AND t.Estado = 'Completada' AND t.TipoOperacion = 'Normal'
                  AND t.IdTarjeta IS NULL
                  AND t.TipoTransaccion IN ('Deposito', 'Retiro')
            """),
                {"id": id_transaccion, "agencia": agencia, "actor": actor},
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
        reimpresion = bool(fila["Reimpresion"])
        evento = (
            "TRX_COMPROBANTE_REIMPRESO" if reimpresion else "TRX_COMPROBANTE_IMPRESO"
        )
        tipo = "Reimpresion" if reimpresion else "Original"
        with auditar(
            evento, "Transacciones.Transaccion", usuario, ip, tipo
        ) as registro:
            doc = DocumentoPdf(
                "Comprobante de ventanilla", institucion=institucion_actual(conn)
            )
            if reimpresion:
                doc.subtitulo("REIMPRESIÓN")
            terminacion = str(fila["Terminacion"] or "")
            cuenta = (
                f"****{terminacion}"
                if len(terminacion) == 4
                and terminacion.isascii()
                and terminacion.isdecimal()
                else "****"
            )
            comision = comision_de(conn, id_transaccion)
            for etiqueta, valor in (
                ("Comprobante", numero),
                ("Agencia", agencia),
                ("Cajero", str(fila["Cajero"]).strip()),
                ("Operación", fila["TipoTransaccion"]),
                ("Cuenta", cuenta),
                ("Monto", f"{fila['Monto']:.2f}"),
                ("Comisión", f"{comision:.2f}"),
                ("Fecha contable", fila["FechaContable"]),
                ("Fecha de operación", fila["FechaHoraSistema"]),
                ("Generado por", usuario.nombre),
                ("Generado el", fila["ImpresoEn"]),
            ):
                doc.parrafo(f"{etiqueta}: {valor}")
            contenido = doc.contenido()
            conn.execute(
                text("""
                    INSERT Transacciones.ComprobanteImpresion (IdTransaccion, Tipo, ImpresoPor)
                    VALUES (:id, :tipo, :actor)
                """),
                {"id": id_transaccion, "tipo": tipo, "actor": actor},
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
