"""SEG-011. Un consumidor global, con escritura de negocio bajo RLS de cada entidad."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any

from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import Connection, text
from workos.exceptions import BadRequestException

from app.core.config.settings import get_settings
from app.core.database import entidad
from app.core.database.db import get_engine
from app.core.tareas.ejecutor import Conteo
from app.integrations.workos_client import get_workos
from app.modules.auth import acceso_personal as acceso
from app.modules.auth import repository

FACTORES = {
    "authentication_factor.created",
    "authentication_factor.deleted",
    "authentication_factor.verified",
}
TIPOS = acceso.FALLOS | FACTORES | {"user.updated", "session.revoked"}


class Evento(BaseModel):
    id: str = Field(pattern=r"^event_[A-Za-z0-9_-]+$", max_length=100)
    event: str
    created_at: AwareDatetime
    data: dict[str, Any]

    @property
    def usuario(self) -> str | None:
        valor = self.data.get("id" if self.event == "user.updated" else "user_id")
        return (
            valor
            if isinstance(valor, str)
            and valor.startswith("user_")
            and len(valor) <= 100
            else None
        )


def _pagina(despues: str | None, desde: datetime) -> list[Evento]:
    # El discriminador Event de workos 5.46 no admite authentication_factor.*.
    # Usar el transporte autenticado del mismo SDK antes de su deserialización.
    filtros: dict[str, Any] = {"events": sorted(TIPOS), "limit": 100}
    if despues:
        filtros["after"] = despues
    else:
        filtros["range_start"] = (
            desde.replace(tzinfo=UTC).isoformat().replace("+00:00", "Z")
        )
        ahora = datetime.now(UTC).replace(tzinfo=None)
        if ahora - desde > timedelta(days=90):
            raise RuntimeError(
                "Se excedió la retención de eventos. Requiere conciliación."
            )
        limite = desde + timedelta(days=29)
        if limite < ahora:
            filtros["range_end"] = limite.isoformat() + "Z"
    respuesta = get_workos()._http_client.request("events", params=filtros)
    if not isinstance(respuesta, dict) or not isinstance(respuesta.get("data"), list):
        raise TypeError("Página de WorkOS inválida")
    if not respuesta["data"] and "range_end" in filtros:
        return _pagina(None, desde + timedelta(days=29) - timedelta(seconds=1))
    try:
        return [Evento.model_validate(dato) for dato in respuesta["data"]]
    except ValueError:
        raise ValueError("Formato de evento WorkOS inválido") from None


def _destino(ev: Evento) -> tuple[entidad.Entidad | None, str]:
    if ev.event not in TIPOS or not ev.usuario:
        return None, "SinIdentidad"
    org = ev.data.get("organization_id")
    candidatos = []
    for actual in entidad.entidades_activas():
        if org is not None:
            esperada = actual.organizacion or (
                get_settings().workos_organization_id if actual.id == 1 else None
            )
            if not org or org != esperada:
                continue
        with entidad.en_entidad(actual), get_engine("seguridad").connect() as conn:
            if conn.scalar(
                text(
                    "SELECT 1 FROM Organizacion.Usuarios WHERE IdEntidad=:e AND KeyUsuario=:u"
                ),
                {"e": actual.id, "u": ev.usuario},
            ):
                candidatos.append(actual)
    if len(candidatos) != 1:
        return None, "Ambigua" if candidatos else "SinVinculo"
    return candidatos[0], "Aplicado"


def _aplicar(conn: Connection, ev: Evento) -> str:
    usuario = ev.usuario
    if not usuario:
        return "SinIdentidad"
    if ev.event == "session.revoked":
        sid = ev.data.get("id")
        if not isinstance(sid, str) or not sid.startswith("session_"):
            return "SesionInvalida"
        huella = sha256(sid.encode()).digest()
        if not conn.scalar(
            text("""
            SELECT 1 FROM Seguridad.SesionPersonal s
            JOIN Organizacion.Usuarios u ON u.IdEntidad=s.IdEntidad AND u.UsuarioID=s.UsuarioID
            WHERE s.IdEntidad=:e AND s.Huella=:h AND u.KeyUsuario=:k
        """),
            {"e": entidad.id_actual(), "h": huella, "k": usuario},
        ):
            return "SesionNoLocal"
        repository.invalidar_sesion(conn, huella, "Administrador")
        return "Aplicado"
    ok = acceso.procesar(
        conn,
        ev.id,
        usuario,
        ev.event in acceso.FALLOS,
        ev.event in FACTORES,
        ev.created_at.astimezone(UTC).replace(tzinfo=None),
    )
    return "Aplicado" if ok else "SinCambio"


def _guardar(cliente: bytes, previo: str | None, ev: Evento) -> str:
    destino, estado = _destino(ev)
    # Las incidencias técnicas solo contienen el identificador del evento y su causa.
    with (
        entidad.en_entidad(destino or entidad.Entidad(1)),
        get_engine("seguridad").begin() as conn,
    ):
        datos = {
            "cliente": cliente,
            "evento": ev.id,
            "origen": ev.created_at.astimezone(UTC).replace(tzinfo=None),
        }
        actual = conn.scalar(
            text("""
            SELECT UltimoEvento FROM Seguridad.CursorWorkOS WITH(UPDLOCK,HOLDLOCK)
            WHERE Cliente=:cliente
        """),
            datos,
        )
        if actual != previo:
            raise RuntimeError("El cursor cambió durante la consulta")
        if conn.scalar(
            text(
                "SELECT 1 FROM Seguridad.RecepcionWorkOS WHERE Cliente=:cliente AND Evento=:evento"
            ),
            datos,
        ):
            estado = "Duplicado"
        else:
            if destino:
                estado = _aplicar(conn, ev)
            conn.execute(
                text("""
                INSERT Seguridad.RecepcionWorkOS(Cliente,Evento,OrigenUTC,Resultado)
                VALUES(:cliente,:evento,:origen,:estado)
            """),
                {**datos, "estado": estado},
            )
        conn.execute(
            text("""
            UPDATE Seguridad.CursorWorkOS SET UltimoEvento=:evento,UltimoOrigenUTC=:origen,
            ConsultaUTC=SYSUTCDATETIME() WHERE Cliente=:cliente
        """),
            datos,
        )
        return estado


def consumir() -> Conteo:
    """El ejecutor toma sp_getapplock en la principal. Cada evento confirma su propio cursor."""
    if entidad.id_actual() != 1:
        raise RuntimeError("Tarea global fuera de la principal")
    clave = get_settings().workos_client_id
    if not clave:
        raise RuntimeError("Falta el cliente WorkOS")
    cliente = sha256(clave.encode()).digest()
    with get_engine("seguridad").begin() as conn:
        conn.execute(
            text("""
            IF NOT EXISTS(SELECT 1 FROM Seguridad.CursorWorkOS WITH(UPDLOCK,HOLDLOCK) WHERE Cliente=:c)
                INSERT Seguridad.CursorWorkOS(Cliente) VALUES(:c);
        """),
            {"c": cliente},
        )
        previo, desde, origen = conn.execute(
            text("""
            SELECT UltimoEvento,DesdeUTC,UltimoOrigenUTC FROM Seguridad.CursorWorkOS WHERE Cliente=:c
        """),
            {"c": cliente},
        ).one()
    cuenta = Conteo()
    for _ in range(10):
        try:
            pagina = _pagina(previo, desde)
        except BadRequestException:
            # El cursor ya no es utilizable. No avanzar si la consulta de recuperación falla.
            if not previo or not origen or cuenta.procesados:
                raise
            pagina = _pagina(None, max(desde, origen - timedelta(minutes=1)))
            if not pagina:
                raise

        if pagina and pagina[-1].id == previo and len(pagina) == 100:
            raise RuntimeError("Paginación sin progreso")
        for ev in pagina:
            estado = _guardar(cliente, previo, ev)
            previo = ev.id
            cuenta.procesados += 1
            cuenta.modificados += int(estado == "Aplicado")
            cuenta.errores += int(
                estado not in {"Aplicado", "Duplicado", "SinCambio", "SesionNoLocal"}
            )
        if len(pagina) < 100:
            break
    with get_engine("seguridad").begin() as conn:
        conn.execute(
            text("""
            UPDATE Seguridad.CursorWorkOS SET ConsultaUTC=SYSUTCDATETIME(),
            DesdeUTC=CASE WHEN UltimoEvento IS NULL AND DesdeUTC<DATEADD(hour,-1,SYSUTCDATETIME())
                THEN DATEADD(hour,-1,SYSUTCDATETIME()) ELSE DesdeUTC END WHERE Cliente=:c
        """),
            {"c": cliente},
        )
    return cuenta
