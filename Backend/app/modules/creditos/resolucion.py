import logging
from collections.abc import Iterable
from dataclasses import replace
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import ConfigDict, Field, StringConstraints
from sqlalchemy import Connection, text
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel, ValidarDecimal
from app.core.security.auth import Usuario
from app.core.security.operador import exigir_id_interno
from app.modules.aprobaciones import reemplazo
from app.modules.aprobaciones.servicio import Delegacion
from app.modules.creditos import (
    consentimiento_seguro,
    expediente,
    niveles,
    plan_versionado,
    service,
)
from app.modules.creditos.configuracion_schemas import Organo
from app.modules.creditos.schemas import Simulacion, SimulacionRequest

PERMISO = "cre-solicitar:aprobar"
logger = logging.getLogger(__name__)


class Decision(CamelModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["APROBAR", "RECHAZAR"]
    observacion: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
    ]
    monto: Annotated[
        Annotated[Decimal, ValidarDecimal] | None,
        Field(gt=0, max_digits=18, decimal_places=2),
    ] = None
    plazo_meses: int | None = Field(default=None, gt=0, le=600, strict=True)


class Confirmacion(CamelModel):
    model_config = ConfigDict(extra="forbid")
    referencia_aceptacion: UUID
    consentimiento_seguro: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")] | None = (
        None
    )


class Resultado(CamelModel):
    id_solicitud: int
    estado: str
    votos: int
    requeridos: int
    # Suma de las ponderaciones válidas y la que se necesita
    ponderacion: int = 0
    ponderacion_requerida: int = 1
    confirmacion_pendiente: bool
    monto: Decimal | None = None
    plazo_meses: int | None = None
    inicio_vigencia: date | None = None
    # Solo para quien decide; el asesor que confirma recibe las listas vacías
    organos_requeridos: list[Organo] = Field(default_factory=list)
    motivos: list[niveles.Motivo] = Field(default_factory=list)
    id_historial: int | None = Field(default=None, exclude=True)


_SOLICITUD = text("""
    SELECT s.IdSolicitud,s.IdCliente,s.IdGarante,s.CreadoPor,s.Estado,s.Monto,s.PlazoMeses,
           s.IdTipoCredito,s.IdProducto,s.IdSubProducto,s.SistemaAmortizacion,s.DeclaraLicitudFondos,
           s.CapacidadPago,s.TasaNominalAnual,s.CuotaReferencial,s.TotalIntereses,s.TotalSeguros,s.TotalImpuestos,
           c.Identificacion
    FROM Credito.CreditoSolicitud s WITH (UPDLOCK,HOLDLOCK)
    JOIN Clientes.Cliente c WITH (HOLDLOCK) ON c.IdCliente=s.IdCliente
    WHERE s.IdSolicitud=:id AND s.IdAgencia=:agencia
""")
# Las mismas lecturas sin retener filas: solo anuncian, no deciden
_SOLICITUD_LECTURA = text("""
    SELECT s.IdSolicitud,s.IdCliente,s.IdGarante,s.CreadoPor,s.Estado,s.Monto,c.Identificacion
    FROM Credito.CreditoSolicitud s
    JOIN Clientes.Cliente c ON c.IdCliente=s.IdCliente
    WHERE s.IdSolicitud=:id AND s.IdAgencia=:agencia
""")
_GARANTES = text("""
    SELECT g.Identificacion, c.Identificacion AS IdentificacionTitular
    FROM Credito.Garante g WITH (HOLDLOCK)
    LEFT JOIN Clientes.Cliente c WITH (HOLDLOCK) ON c.IdCliente=g.IdCliente
    WHERE g.IdGarante=:legado OR EXISTS (
        SELECT 1 FROM Credito.CreditoGarante v WITH (HOLDLOCK)
        WHERE v.IdSolicitud=:id AND v.IdGarante=g.IdGarante AND v.Estado='Activo'
    )
""")
_GARANTES_LECTURA = text("""
    SELECT g.Identificacion, c.Identificacion AS IdentificacionTitular
    FROM Credito.Garante g
    LEFT JOIN Clientes.Cliente c ON c.IdCliente=g.IdCliente
    WHERE g.IdGarante=:legado OR EXISTS (
        SELECT 1 FROM Credito.CreditoGarante v
        WHERE v.IdSolicitud=:id AND v.IdGarante=g.IdGarante AND v.Estado='Activo'
    )
""")
_CONDICIONES = text("""
    SELECT Monto, Plazo, NivelRequerido, VotosRequeridos, Simulacion,
           RequiereConfirmacion, ConfirmadoUTC, ReferenciaAceptacion,
           (SELECT MAX(CONVERT(int,JSON_VALUE(a.Motivos,'$.ponderacion')))
            FROM Credito.CreditoAprobacion a
            WHERE a.IdSolicitud=c.IdSolicitud) AS PonderacionRequerida
    FROM Credito.CreditoCondicionesAprobacion c WHERE c.IdSolicitud=:id
""")
_VOTOS = text("""
    SELECT UsuarioID, Decision, IdDelegante, NivelJerarquia, Organo,
           COALESCE(Ponderacion,1) AS Ponderacion
    FROM Credito.CreditoAprobacion WHERE IdSolicitud=:id ORDER BY IdAprobacion
""")


def solicitud_en_revision(
    conn: Connection, id_: int, agencia: str, bloquear: bool = True
) -> RowMapping:
    consulta = _SOLICITUD if bloquear else _SOLICITUD_LECTURA
    fila = (
        conn.execute(consulta, {"id": id_, "agencia": agencia}).mappings().one_or_none()
    )
    if fila is None:
        raise problema(404, "SOLICITUD_NO_ENCONTRADA", "La solicitud no existe.")
    if fila["Estado"] != "REVISION_MANUAL":
        raise problema(
            409, "SOLICITUD_NO_EN_REVISION", "La solicitud no esta en revision."
        )
    return fila


def exigencia_vigente(
    conn: Connection,
    fila: RowMapping,
    condiciones: RowMapping | None,
    fecha: date,
    agencia: str,
) -> niveles.Exigencia:
    """La de hoy, sin bajar nunca de la que se fijó con el primer voto."""
    exigencia = niveles.exigir(conn, fila["IdSolicitud"], fila["Monto"], fecha, agencia)
    if condiciones is None:
        return exigencia
    return replace(
        exigencia,
        nivel=max(exigencia.nivel, condiciones["NivelRequerido"]),
        votos=max(exigencia.votos, condiciones["VotosRequeridos"]),
        ponderacion_minima=max(
            exigencia.ponderacion_minima, condiciones["PonderacionRequerida"] or 1
        ),
    )


def favorables(
    votos: Iterable[RowMapping], exigencia: niveles.Exigencia
) -> list[RowMapping]:
    """Las aprobaciones que aún valen: si la exigencia subió, las menores no cuentan."""
    return [
        voto
        for voto in votos
        if voto["Decision"] == "APROBAR"
        and exigencia.cumple(voto["NivelJerarquia"], voto["Organo"])
    ]


def ponderaciones(
    votos: Iterable[RowMapping], exigencia: niveles.Exigencia
) -> list[int]:
    return [int(voto["Ponderacion"]) for voto in favorables(votos, exigencia)]


def votacion_completa(conn: Connection, id_: int, agencia: str, fecha: date) -> bool:
    fila = solicitud_en_revision(conn, id_, agencia, False)
    condiciones = conn.execute(_CONDICIONES, {"id": id_}).mappings().one_or_none()
    exigencia = exigencia_vigente(conn, fila, condiciones, fecha, agencia)
    votos = conn.execute(_VOTOS, {"id": id_}).mappings().all()
    return exigencia.completa(ponderaciones(votos, exigencia))


def _excluir_participantes(
    conn: Connection,
    solicitud: RowMapping,
    actor: int,
    usuario: Usuario | None = None,
    bloquear: bool = True,
) -> None:
    if usuario is not None:
        # PAR-I06: por encargo, tampoco lo del delegante (creador, deudor o garante)
        reemplazo.exigir_ajeno(usuario, [solicitud["CreadoPor"]])
        for delegacion in reemplazo.usadas(usuario):
            _excluir_participantes(
                conn, solicitud, delegacion.delegante.id_interno, bloquear=bloquear
            )
    if actor == solicitud["CreadoPor"]:
        raise problema(403, "APROBADOR_IGUAL_CREADOR", "El creador no puede decidir.")
    documento = expediente.documento_operador(actor)
    deudor = solicitud["Identificacion"]
    if not deudor or str(deudor).strip() == documento:
        raise problema(403, "APROBADOR_ES_DEUDOR", "El deudor no puede decidir.")
    garantes = conn.execute(
        _GARANTES if bloquear else _GARANTES_LECTURA,
        {"legado": solicitud["IdGarante"], "id": solicitud["IdSolicitud"]},
    ).all()
    if any(
        documento in {str(dato).strip() for dato in fila if dato} for fila in garantes
    ):
        raise problema(403, "APROBADOR_ES_GARANTE", "El garante no puede decidir.")


def admite_voto(
    conn: Connection,
    solicitud: RowMapping,
    usuario: Usuario,
    delegaciones: list[Delegacion],
    nivel: int,
    exigencia: niveles.Exigencia,
    monto: Decimal,
    fecha: date,
    ocupados: set[int],
) -> None:
    """Los rechazos de una decisión por quien decide, sin registrar nada."""
    # Copia sin lo ya leído: comprobar una fila no marca las siguientes
    quien = replace(usuario)
    reemplazo.usar(quien, delegaciones)
    actor = exigir_id_interno(usuario.interno())
    _excluir_participantes(conn, solicitud, actor, quien, bloquear=False)
    delegante = reemplazo.puesto_libre(quien, actor, ocupados)
    niveles.comprobar(
        exigencia,
        niveles.por_quien_decide(conn, actor, delegante, nivel, fecha),
        monto,
    )


def puede_decidir(
    conn: Connection,
    id_: int,
    agencia: str,
    usuario: Usuario,
    delegaciones: list[Delegacion] | None,
    nivel: int,
    fecha: date,
) -> bool:
    """PAR-I06: lo que respondería `decidir` a este usuario; la pantalla no ofrece
    una decisión que se va a rechazar."""
    if delegaciones is None:
        return False
    try:
        fila = solicitud_en_revision(conn, id_, agencia, False)
        votos = conn.execute(_VOTOS, {"id": id_}).mappings().all()
        condiciones = conn.execute(_CONDICIONES, {"id": id_}).mappings().one_or_none()
        exigencia = exigencia_vigente(conn, fila, condiciones, fecha, agencia)
        if exigencia.completa(ponderaciones(votos, exigencia)):
            return False
        ocupados = {v["UsuarioID"] for v in votos} | {
            v["IdDelegante"] for v in votos if v["IdDelegante"] is not None
        }
        admite_voto(
            conn,
            fila,
            usuario,
            delegaciones,
            nivel,
            exigencia,
            fila["Monto"],
            fecha,
            ocupados,
        )
    except HTTPException:
        return False
    except SQLAlchemyError:
        # Es un aviso para la pantalla: no tumba la consulta que lo pide
        logger.warning("credito: no se pudo comprobar puedeDecidir", exc_info=True)
        return False
    return True


def _plan(
    conn: Connection,
    fila: RowMapping,
    monto: Decimal,
    plazo: int,
    fecha: date,
    agencia: str,
) -> Simulacion:
    datos = SimulacionRequest.model_validate(
        {
            "idTipoCredito": fila["IdTipoCredito"],
            "idProducto": None if fila["IdSubProducto"] else fila["IdProducto"],
            "idSubProducto": fila["IdSubProducto"],
            "sistemaAmortizacion": str(fila["SistemaAmortizacion"]).upper(),
            "monto": monto,
            "plazoMeses": plazo,
        }
    )
    return service.simular(conn, datos, fecha, agencia=agencia)


def _limite_cuota(conn: Connection, fecha: date) -> Decimal:
    valor = conn.execute(
        text("""SELECT Valor FROM Credito.fn_PoliticaVigente(:fecha)
                WHERE Clave='CUOTA_INGRESO_MAX'"""),
        {"fecha": fecha},
    ).scalar_one_or_none()
    try:
        limite = Decimal(str(valor))
    except InvalidOperation:
        limite = Decimal(0)
    if not limite.is_finite() or not 0 < limite <= 100:
        raise problema(
            503,
            "POLITICA_CAPACIDAD_NO_CONFIGURADA",
            "Falta el limite de capacidad de pago.",
        )
    return limite


def _validar_capacidad(
    conn: Connection, cuota: Decimal, capacidad: Decimal, fecha: date
) -> None:
    limite = _limite_cuota(conn, fecha)
    if capacidad <= 0 or cuota * 100 > capacidad * limite:
        raise problema(
            422,
            "CUOTA_INGRESO_MAX",
            "La cuota recalculada excede la capacidad de pago.",
        )


def _historial(conn: Connection, id_: int, actor: int, estado: str, codigo: str) -> int:
    return conn.execute(
        text("""
            DECLARE @nocount bit = CASE WHEN (512 & @@OPTIONS)=512 THEN 1 ELSE 0 END;
            SET NOCOUNT ON;
            DECLARE @historial TABLE (Id bigint);
            INSERT Credito.CreditoSolicitudHistorialEstado
                (IdSolicitud, Observacion, ModificadoPor, EstadoAnterior,
                 EstadoNuevo, CodigoMotivo, Valores)
            OUTPUT inserted.IdSolicitudHis INTO @historial
            VALUES (:id, :codigo, :actor, 'REVISION_MANUAL', :estado, :codigo, NULL);
            IF @nocount=0 SET NOCOUNT OFF;
            SELECT Id FROM @historial;
        """),
        {"id": id_, "actor": actor, "estado": estado, "codigo": codigo},
    ).scalar_one()


def _aprobar(
    conn: Connection,
    id_: int,
    actor: int,
    condiciones: RowMapping,
    fecha: date,
    firmas: list[int],
    exigencia: niveles.Exigencia,
    *,
    referencia_seguro: str | None = None,
    actor_seguro: int | None = None,
) -> Resultado:
    plan = Simulacion.model_validate_json(condiciones["Simulacion"])
    version = plan_versionado.guardar_plan(conn, id_, plan, fecha)
    if plan.condiciones_seguro is not None:
        consentimiento_seguro.vincular(
            conn,
            id_,
            version,
            plan.condiciones_seguro,
            referencia=referencia_seguro,
            actor=actor_seguro,
        )
    conn.execute(
        text("""
        UPDATE Credito.CreditoSolicitud SET Estado='APROBADA', TipoRevision='Manual',
            InicioVigenciaAprobacion=:fecha, FechaResolucion=SYSUTCDATETIME(),
            AprobadoPor=:actor, Monto=:monto, PlazoMeses=:plazo, TasaNominalAnual=:tasa,
            CuotaReferencial=:cuota, TotalIntereses=:interes, TotalSeguros=:seguro, TotalImpuestos=:impuesto
        WHERE IdSolicitud=:id
    """),
        {
            "id": id_,
            "actor": actor,
            "fecha": fecha,
            "monto": condiciones["Monto"],
            "plazo": condiciones["Plazo"],
            "tasa": plan.tasa_nominal_anual,
            "cuota": plan.cuota_referencial,
            "interes": plan.total_intereses,
            "seguro": plan.total_seguros,
            "impuesto": plan.total_impuestos,
        },
    )
    id_historial = _historial(conn, id_, actor, "APROBADA", "CRE_DECISION")
    return Resultado(
        id_solicitud=id_,
        estado="APROBADA",
        id_historial=id_historial,
        votos=len(firmas),
        requeridos=exigencia.votos,
        ponderacion=sum(firmas),
        ponderacion_requerida=exigencia.ponderacion,
        confirmacion_pendiente=False,
        monto=condiciones["Monto"],
        plazo_meses=condiciones["Plazo"],
        inicio_vigencia=fecha,
    )


def decidir(
    conn: Connection,
    id_: int,
    agencia: str,
    actor: int,
    nivel: int,
    datos: Decision,
    fecha: date,
    usuario: Usuario | None = None,
) -> Resultado:
    fila = solicitud_en_revision(conn, id_, agencia)
    _excluir_participantes(conn, fila, actor, usuario)
    existentes = conn.execute(_VOTOS, {"id": id_}).mappings().all()
    condiciones = conn.execute(_CONDICIONES, {"id": id_}).mappings().one_or_none()
    exigencia = exigencia_vigente(conn, fila, condiciones, fecha, agencia)
    cantidad = exigencia.votos
    ocupados = {v["UsuarioID"] for v in existentes} | {
        v["IdDelegante"] for v in existentes if v["IdDelegante"] is not None
    }
    delegante = None
    if usuario is not None:
        delegante = reemplazo.puesto_libre(usuario, actor, ocupados)
    elif actor in ocupados:
        raise problema(
            409, "DECISION_DUPLICADA", "El aprobador ya emitio una decision."
        )
    quien = niveles.por_quien_decide(conn, actor, delegante, nivel, fecha)
    niveles.comprobar(exigencia, quien, fila["Monto"])
    firmas = ponderaciones(existentes, exigencia)
    modificada = datos.monto is not None or datos.plazo_meses is not None
    if datos.decision == "RECHAZAR" and modificada:
        raise problema(
            422, "CONDICIONES_NO_APLICAN", "Un rechazo no modifica las condiciones."
        )
    if exigencia.completa(firmas):
        raise problema(409, "VOTACION_COMPLETA", "La solicitud espera confirmacion.")
    if datos.decision == "APROBAR":
        if not fila["DeclaraLicitudFondos"]:
            raise problema(409, "LICITUD_REQUERIDA", "Falta la declaracion de licitud.")
        if condiciones is not None and modificada:
            raise problema(
                409, "CONDICIONES_YA_FIJADAS", "El comite vota la misma propuesta."
            )
        if condiciones is None:
            monto = datos.monto if datos.monto is not None else fila["Monto"]
            plazo = (
                datos.plazo_meses
                if datos.plazo_meses is not None
                else fila["PlazoMeses"]
            )
            if monto > fila["Monto"] or plazo > fila["PlazoMeses"]:
                raise problema(
                    422,
                    "CONDICIONES_SUPERIORES",
                    "Solo se puede reducir el monto o plazo.",
                )
            plan = _plan(conn, fila, monto, plazo, fecha, agencia)
            _validar_capacidad(
                conn, plan.cuota_referencial, fila["CapacidadPago"], fecha
            )
            cambio = (
                monto != fila["Monto"]
                or plazo != fila["PlazoMeses"]
                or (
                    plan.condiciones_seguro is not None
                    and not consentimiento_seguro.coincide_con_solicitud(
                        conn, id_, plan.condiciones_seguro
                    )
                )
                or any(
                    calculado != fila[columna]
                    for calculado, columna in (
                        (plan.tasa_nominal_anual, "TasaNominalAnual"),
                        (plan.cuota_referencial, "CuotaReferencial"),
                        (plan.total_intereses, "TotalIntereses"),
                        (plan.total_seguros, "TotalSeguros"),
                        (plan.total_impuestos, "TotalImpuestos"),
                    )
                )
            )
            conn.execute(
                text("""
                INSERT Credito.CreditoCondicionesAprobacion
                (IdSolicitud,Monto,Plazo,NivelRequerido,VotosRequeridos,Simulacion,RequiereConfirmacion)
                VALUES(:id,:monto,:plazo,:nivel,:votos,:plan,:cambio)
            """),
                {
                    "id": id_,
                    "monto": monto,
                    "plazo": plazo,
                    "nivel": exigencia.nivel,
                    "votos": cantidad,
                    "plan": plan.model_dump_json(),
                    "cambio": int(cambio),
                },
            )
            condiciones = conn.execute(_CONDICIONES, {"id": id_}).mappings().one()
    conn.execute(
        text("""
        INSERT Credito.CreditoAprobacion
            (IdSolicitud,UsuarioID,NivelJerarquia,Decision,Observacion,IdDelegante,Organo,
             Ponderacion,Motivos)
        VALUES(:id,:actor,:nivel,:decision,:observacion,:delegante,:organo,
               :ponderacion,:motivos)
    """),
        {
            "id": id_,
            "actor": actor,
            "nivel": quien.nivel,
            "decision": datos.decision,
            "observacion": datos.observacion,
            "delegante": delegante,
            "organo": quien.organo,
            "ponderacion": quien.ponderacion,
            "motivos": exigencia.constancia(),
        },
    )
    if datos.decision == "RECHAZAR":
        # El esquema histórico exige responsable para toda resolución manual.
        # La decisión efectiva queda en CreditoAprobacion y en Estado.
        conn.execute(
            text("""
            UPDATE Credito.CreditoSolicitud SET Estado='RECHAZADA', TipoRevision='Manual',
                FechaResolucion=SYSUTCDATETIME(), AprobadoPor=:actor WHERE IdSolicitud=:id
        """),
            {"id": id_, "actor": actor},
        )
        id_historial = _historial(conn, id_, actor, "RECHAZADA", "CRE_DECISION")
        return Resultado(
            id_solicitud=id_,
            estado="RECHAZADA",
            id_historial=id_historial,
            votos=len(firmas),
            requeridos=cantidad,
            ponderacion=sum(firmas),
            ponderacion_requerida=exigencia.ponderacion,
            confirmacion_pendiente=False,
            organos_requeridos=list(exigencia.organos),
            motivos=list(exigencia.motivos),
        )
    if condiciones is None:
        raise RuntimeError("Faltan las condiciones de una aprobacion registrada.")
    firmas.append(quien.ponderacion)
    if exigencia.completa(firmas) and not condiciones["RequiereConfirmacion"]:
        aprobada = _aprobar(conn, id_, actor, condiciones, fecha, firmas, exigencia)
        return aprobada.model_copy(
            update={
                "organos_requeridos": list(exigencia.organos),
                "motivos": list(exigencia.motivos),
            }
        )
    _historial(conn, id_, actor, "REVISION_MANUAL", "CRE_DECISION")
    return Resultado(
        id_solicitud=id_,
        estado="REVISION_MANUAL",
        votos=len(firmas),
        requeridos=cantidad,
        ponderacion=sum(firmas),
        ponderacion_requerida=exigencia.ponderacion,
        confirmacion_pendiente=bool(condiciones["RequiereConfirmacion"]),
        monto=condiciones["Monto"],
        plazo_meses=condiciones["Plazo"],
        organos_requeridos=list(exigencia.organos),
        motivos=list(exigencia.motivos),
    )


def confirmar(
    conn: Connection,
    id_: int,
    agencia: str,
    actor: int,
    datos: Confirmacion,
    fecha: date,
) -> Resultado:
    fila = solicitud_en_revision(conn, id_, agencia)
    if fila["CreadoPor"] != actor:
        raise problema(
            403,
            "CONFIRMACION_NO_AUTORIZADA",
            "Solo el asesor creador registra la aceptacion.",
        )
    condiciones = conn.execute(_CONDICIONES, {"id": id_}).mappings().one_or_none()
    votos = conn.execute(_VOTOS, {"id": id_}).mappings().all()
    exigencia = exigencia_vigente(conn, fila, condiciones, fecha, agencia)
    validos = favorables(votos, exigencia)
    if (
        condiciones is None
        or not condiciones["RequiereConfirmacion"]
        or condiciones["ConfirmadoUTC"] is not None
        or not exigencia.completa([int(v["Ponderacion"]) for v in validos])
    ):
        raise problema(
            409,
            "CONFIRMACION_NO_DISPONIBLE",
            "La propuesta no esta lista para confirmar.",
        )
    seguro = Simulacion.model_validate_json(
        condiciones["Simulacion"]
    ).condiciones_seguro
    if seguro is not None and datos.consentimiento_seguro != seguro.huella:
        raise problema(
            409,
            "CONSENTIMIENTO_SEGURO_REQUERIDO",
            "Confirme la aceptación de este seguro.",
        )
    conn.execute(
        text("""
        UPDATE Credito.CreditoCondicionesAprobacion
        SET ConfirmadoPor=:actor,ConfirmadoUTC=SYSUTCDATETIME(),ReferenciaAceptacion=:referencia
        WHERE IdSolicitud=:id
    """),
        {"actor": actor, "id": id_, "referencia": str(datos.referencia_aceptacion)},
    )
    return _aprobar(
        conn,
        id_,
        int(validos[-1]["UsuarioID"]),
        condiciones,
        fecha,
        [int(v["Ponderacion"]) for v in validos],
        exigencia,
        referencia_seguro=str(datos.referencia_aceptacion) if seguro else None,
        actor_seguro=actor if seguro else None,
    )
