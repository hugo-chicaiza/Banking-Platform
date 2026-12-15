"""E10-02: historial de estados de un terminal, leído de la bitácora de auditoría.

Solo cambios de estado: el evento `ATM_TERMINAL_EDITADO` lleva `anterior`/`nuevo`/`motivo`
únicamente cuando cambia el estado. El alcance por agencia se comprueba antes, contra el
terminal (no contra la agencia de quien hizo el cambio).
"""

from sqlalchemy import Connection, text

from app.modules.atm.terminales_schemas import HistorialEstado

LIMITE = 100
_SQL = text(
    f"""
    SELECT TOP ({LIMITE}) a.FechaHoraUTC AS fecha_hora_utc, a.UsuarioID AS usuario_id,
           u.Nombres + ' ' + u.Apellidos AS nombre_usuario,
           JSON_VALUE(a.Cambios, '$.anterior') AS anterior,
           JSON_VALUE(a.Cambios, '$.nuevo') AS nuevo,
           JSON_VALUE(a.Cambios, '$.motivo') AS motivo
    FROM Auditoria.vw_Bitacora AS a
    LEFT JOIN Organizacion.Usuarios AS u ON u.UsuarioID = a.UsuarioID
    WHERE COALESCE(a.CodigoEvento, a.NombreAccion) = 'ATM_TERMINAL_EDITADO'
      AND COALESCE(a.TipoObjetivo, a.TablaAfectada) = 'ATM.ATM'
      AND COALESCE(a.IdObjetivo, a.IDRegistro) = :id
      AND a.Resultado = 'Exitoso'
      AND JSON_VALUE(a.Cambios, '$.nuevo') IS NOT NULL
    ORDER BY COALESCE(a.FechaHoraUTC, DATEADD(hour, 5, a.FechaHora)) DESC, a.AuditoriaID DESC
    """  # nosec B608
)


def listar(seguridad: Connection, id_atm: int) -> list[HistorialEstado]:
    filas = seguridad.execute(_SQL, {"id": str(id_atm)}).mappings().all()
    return [HistorialEstado.model_validate(dict(f)) for f in filas]
