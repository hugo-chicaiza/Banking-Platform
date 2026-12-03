"""Precondiciones del desembolso dentro de la transacción del núcleo monetario."""

from datetime import date

from sqlalchemy import Connection, text
from sqlalchemy.engine import RowMapping

from app.core.api.errors import problema
from app.modules.creditos.firmas import evaluar_requisitos

_SOLICITUD = text("""
    SELECT s.Estado, s.CreadoPor, s.AprobadoPor, s.IdCuentaDestino, s.IdCliente,
           cl.Estado AS EstadoCliente,
           COALESCE(s.InicioVigenciaAprobacion, CAST(s.FechaResolucion AS date)) AS InicioVigencia,
           (SELECT MAX(d.VersionPlan) FROM Credito.CreditoPlanDocumento d WITH (HOLDLOCK)
             WHERE d.IdSolicitud=s.IdSolicitud) AS VersionPlan
    FROM Credito.CreditoSolicitud s WITH (UPDLOCK,HOLDLOCK)
    JOIN Clientes.Cliente cl WITH (HOLDLOCK) ON cl.IdCliente=s.IdCliente
    WHERE s.IdSolicitud=:id AND s.IdAgencia=:agencia
""")
_APROBADOR = text("""
    SELECT 1 FROM Credito.CreditoAprobacion WITH (HOLDLOCK)
    WHERE IdSolicitud=:id AND UsuarioID=:actor AND Decision='APROBAR'
""")
_CUENTA = text("""
    SELECT 1
    FROM Cuentas.Cuenta c WITH (UPDLOCK,HOLDLOCK)
    JOIN ProductosFinancieros.Producto p WITH (HOLDLOCK) ON p.IdProducto=c.IdProducto
    WHERE c.IdCuenta=:cuenta AND c.IdCliente=:cliente AND c.Estado='Activa'
      AND p.TipoProducto='Cuenta' AND p.TipoCuenta='Ahorro'
""")


def validar_desembolso(
    conn: Connection, id_solicitud: int, agencia: str, actor: int, fecha: date
) -> RowMapping:
    """Bloquea datos de decisión hasta que el llamador confirme o revierta la operación."""
    solicitud = (
        conn.execute(_SOLICITUD, {"id": id_solicitud, "agencia": agencia})
        .mappings()
        .one_or_none()
    )
    if solicitud is None:
        raise problema(404, "SOLICITUD_NO_ENCONTRADA", "La solicitud no existe.")
    if (
        actor in (solicitud["CreadoPor"], solicitud["AprobadoPor"])
        or conn.execute(_APROBADOR, {"id": id_solicitud, "actor": actor}).scalar()
    ):
        raise problema(403, "SEGREGACION_DESEMBOLSO", "Otra persona debe desembolsar.")

    cuenta_activa = conn.execute(
        _CUENTA,
        {"cuenta": solicitud["IdCuentaDestino"], "cliente": solicitud["IdCliente"]},
    ).scalar()
    requisitos = evaluar_requisitos(
        conn,
        id_solicitud,
        solicitud,
        fecha,
        cuenta_activa=bool(cuenta_activa),
    )
    faltantes = [r.codigo for r in requisitos if r.estado != "CUMPLIDO"]
    if solicitud["EstadoCliente"] != "Activo":
        faltantes.append("CLIENTE_HABILITADO")
    if faltantes:
        raise problema(
            409,
            "REQUISITOS_INCOMPLETOS",
            "Hay requisitos de desembolso pendientes.",
            bloqueos=faltantes,
        )
    return solicitud
