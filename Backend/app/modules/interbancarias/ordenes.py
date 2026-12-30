"""Intenciones y órdenes salientes. Los efectos se confirman con su trabajo durable."""

import json
from dataclasses import asdict
from datetime import date
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.validaciones import ALMACENADO
from app.modules.aprobaciones.congelacion import congelar, verificar
from app.modules.aprobaciones.identidad import Actor
from app.modules.interbancarias import auxiliar, finanzas, trabajos
from app.modules.interbancarias.configuracion import Configuracion
from app.modules.interbancarias.contratos import (
    AltaAceptada,
    AltaOrden,
    Evento,
    OrdenDetalle,
    OrdenResumen,
)
from app.modules.interbancarias.correlacion import Decision
from app.modules.interbancarias.modelos import Intencion
from app.modules.interbancarias.trabajos import Trabajo

MONETARIA = "TIB-MONETARIA"
ORDEN = "TIB-ORDEN"
CREAR = "tib-orden-crear"
APROBAR_MONETARIA = "tib-monetaria:aprobar"
APROBAR_ORDEN = "tib-orden:aprobar"
TIPO_INTENCION = "IntencionInterbancaria"
TIPO_ORDEN = "OrdenInterbancaria"
ROLES = frozenset({"ASESOR", "CAJERO"})
LECTURA = frozenset({CREAR, APROBAR_MONETARIA, APROBAR_ORDEN, "tib-lote-operar"})


def exigir(actor: Actor, agencia: str, permisos: frozenset[str]) -> None:
    if agencia not in actor.agencias or not actor.permisos.intersection(permisos):
        raise problema(
            403, "SIN_PERMISO", "Falta permiso efectivo o alcance para interbancarias."
        )


def _creador(actor: Actor, agencia: str) -> None:
    exigir(actor, agencia, frozenset({CREAR}))
    if not ROLES.intersection(actor.roles):
        raise problema(
            403, "SIN_PERMISO", "El rol no puede iniciar órdenes interbancarias."
        )


def buscar_intencion(conn: Connection, org: str, agencia: str, id_: str):
    fila = (
        conn.execute(
            text("""
        SELECT * FROM Transacciones.IntencionInterbancaria WITH (UPDLOCK,HOLDLOCK)
        WHERE IdIntencion=TRY_CONVERT(uniqueidentifier,:id) AND IdOrganizacion=:org AND IdAgencia=:agencia
    """),
            {"id": id_, "org": org, "agencia": agencia},
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise problema(404, "INTENCION_NO_ENCONTRADA", "No se encontró la intención.")
    return fila


def alta(
    conn: Connection, actor: Actor, agencia: str, clave: str, datos: AltaOrden
) -> AltaAceptada:
    _creador(actor, agencia)
    cuerpo = datos.model_dump(mode="json")
    cuerpo["monto"] = f"{datos.monto:.2f}"
    congelado = congelar(cuerpo)
    params = {"org": actor.organizacion, "agencia": agencia, "clave": clave}
    fila = (
        conn.execute(
            text("""
        SELECT * FROM Transacciones.IntencionInterbancaria WITH (UPDLOCK,HOLDLOCK)
        WHERE IdOrganizacion=:org AND IdAgencia=:agencia AND Clave=:clave
    """),
            params,
        )
        .mappings()
        .one_or_none()
    )
    if fila is not None:
        if fila["Actor"] != actor.sujeto or fila["IdActor"] != actor.id_interno:
            raise problema(
                404, "INTENCION_NO_ENCONTRADA", "No se encontró la intención."
            )
        if bytes(fila["Huella"]) != congelado.huella:
            raise problema(
                409,
                "CLAVE_IDEMPOTENCIA_REUTILIZADA",
                "La clave corresponde a otra intención.",
            )
        return _aceptada(conn, fila)

    preparado = finanzas.preparar_debito(conn, actor, agencia, datos)
    id_ = str(uuid4())
    conn.execute(
        text("""
        INSERT Transacciones.IntencionInterbancaria
          (IdIntencion,IdOrganizacion,IdAgencia,Clave,Actor,IdActor,Contenido,Huella,RequiereMonetaria,FechaNegocio)
        VALUES (:id,:org,:agencia,:clave,:actor,:interno,:contenido,:huella,:requiere,:fecha)
    """),
        params
        | {
            "id": id_,
            "actor": actor.sujeto,
            "interno": actor.id_interno,
            "contenido": congelado.texto,
            "huella": congelado.huella,
            "requiere": preparado.requiere_aprobacion,
            "fecha": preparado.fecha.fecha,
        },
    )
    fila = buscar_intencion(conn, actor.organizacion, agencia, id_)
    if preparado.requiere_aprobacion:
        trabajos.encolar(
            conn,
            Intencion(
                actor.organizacion,
                agencia,
                UUID(id_),
                MONETARIA,
                TIPO_INTENCION,
                id_,
                actor.sujeto,
                preparado.fecha.fecha,
                {"org": actor.organizacion, "huella": congelado.huella.hex()},
                False,
            ),
            "Publicar",
        )
        return _aceptada(conn, fila)
    id_orden = _crear_orden(conn, actor, fila, datos, preparado)
    return AltaAceptada(
        id_intencion=UUID(id_),
        id_orden=id_orden,
        estado="OrdenCreada",
        estado_trabajo="Pendiente",
    )


def _aceptada(conn: Connection, fila) -> AltaAceptada:
    orden = fila["IdOrden"] is not None
    corr = fila["CorrelacionOrden"] if orden else fila["IdIntencion"]
    cola = {
        t["Tipo"]: t
        for t in conn.execute(
            text("""
        SELECT Tipo,IdSolicitud,Estado,Resultado FROM Transacciones.InterbancariaTrabajo
        WHERE IdOrganizacion=:org AND Correlacion=:corr AND Tipo IN ('Publicar','Observar')
    """),
            {"org": fila["IdOrganizacion"], "corr": str(corr)},
        ).mappings()
    }
    trabajo, observacion = cola.get("Publicar", {}), cola.get("Observar", {})
    return AltaAceptada(
        id_intencion=UUID(str(fila["IdIntencion"])),
        id_orden=fila["IdOrden"],
        id_solicitud=observacion.get("IdSolicitud") or trabajo.get("IdSolicitud"),
        estado="OrdenCreada" if orden else "AutorizacionMonetaria",
        estado_trabajo=observacion.get("Estado") or trabajo.get("Estado"),
        estado_decision=observacion.get("Resultado") or trabajo.get("Resultado"),
    )


def consultar_intencion(
    conn: Connection, actor: Actor, agencia: str, id_: UUID
) -> AltaAceptada:
    _creador(actor, agencia)
    fila = buscar_intencion(conn, actor.organizacion, agencia, str(id_))
    if fila["Actor"] != actor.sujeto or fila["IdActor"] != actor.id_interno:
        raise problema(404, "INTENCION_NO_ENCONTRADA", "No se encontró la intención.")
    return _aceptada(conn, fila)


def aplicar_monetaria(
    conn: Connection, actor: Actor, agencia: str, id_: str, huella: str, solicitud: int
) -> None:
    _creador(actor, agencia)
    fila = buscar_intencion(conn, actor.organizacion, agencia, id_)
    if (
        fila["Actor"] != actor.sujeto
        or fila["IdActor"] != actor.id_interno
        or bytes(fila["Huella"]).hex() != huella
        or not fila["RequiereMonetaria"]
    ):
        raise problema(
            409,
            "SOLICITUD_DESACTUALIZADA",
            "La intención y la aprobación no coinciden.",
        )
    if fila["IdOrden"] is not None:
        if fila["IdSolicitudMonetaria"] != solicitud:
            raise problema(
                409,
                "SOLICITUD_DESACTUALIZADA",
                "La intención ya tiene otra aprobación.",
            )
        return
    datos = AltaOrden.model_validate(
        verificar(fila["Contenido"], bytes(fila["Huella"])),
        context=ALMACENADO,
    )
    preparado = finanzas.preparar_debito(conn, actor, agencia, datos)
    _crear_orden(conn, actor, fila, datos, preparado, solicitud)


def _crear_orden(
    conn: Connection,
    actor: Actor,
    fila,
    datos: AltaOrden,
    plan: finanzas.Debito,
    solicitud: int | None = None,
) -> int:
    if plan.requiere_aprobacion and solicitud is None:
        raise problema(
            409, "OPERACION_REQUIERE_APROBACION", "Falta autorización monetaria."
        )
    agencia, org = fila["IdAgencia"], actor.organizacion
    tx, asiento = finanzas.registrar(
        conn,
        cfg=plan.alta,
        fecha=plan.fecha,
        agencia=agencia,
        cuenta=datos.id_cuenta_origen,
        monto=datos.monto,
        id_actor=actor.id_interno,
        capital=plan.capital,
        evento=f"TIB:{fila['IdIntencion']}:I01",
        naturaleza="D",
        solicitud=solicitud,
    )
    finanzas.verificar_asiento(
        conn,
        asiento,
        tx,
        agencia,
        plan.fecha.id_dia,
        plan.lineas_reintegro,
        invertir=True,
    )
    id_orden = conn.execute(
        text("""
        INSERT Transacciones.OrdenInterbancaria
            (IdOrganizacion,IdAgencia,IdCuentaOrigen,IdInstitucion,CuentaDestino,TipoCuentaDestino,
             TipoDocumentoBeneficiario,DocumentoBeneficiario,NombreBeneficiario,Concepto,Principal,
             IdFechaContable,IdTransaccionInicial,Estado,Clave,Huella,CreadoPor)
        OUTPUT inserted.IdOrden
        VALUES (:org,:agencia,:cuenta,:institucion,:destino,:tipo_cuenta,:tipo_doc,:doc,:nombre,:concepto,
                :monto,:fecha,:transaccion,'Creada',:clave,:huella,:actor)
    """),
        {
            "org": org,
            "agencia": agencia,
            "cuenta": datos.id_cuenta_origen,
            "institucion": datos.id_institucion,
            "destino": datos.cuenta_destino,
            "tipo_cuenta": datos.tipo_cuenta_destino,
            "tipo_doc": datos.documento_beneficiario.tipo_documento,
            "doc": datos.documento_beneficiario.numero,
            "nombre": datos.nombre_beneficiario,
            "concepto": datos.concepto,
            "monto": datos.monto,
            "fecha": plan.fecha.id_dia,
            "transaccion": tx,
            "clave": fila["Clave"],
            "huella": fila["Huella"],
            "actor": actor.sujeto,
        },
    ).scalar_one()
    correlacion = uuid4()
    conn.execute(
        text("""
        UPDATE Transacciones.IntencionInterbancaria SET IdOrden=:orden, IdSolicitudMonetaria=:solicitud,
            CorrelacionOrden=:corr, Reintegro=:reintegro WHERE IdIntencion=:id AND IdOrden IS NULL
    """),
        {
            "orden": id_orden,
            "solicitud": solicitud,
            "corr": str(correlacion),
            "id": fila["IdIntencion"],
            "reintegro": json.dumps(
                {
                    "cfg": asdict(plan.reintegro),
                    "capital": plan.capital,
                    "lineas": plan.lineas_reintegro,
                }
            ),
        },
    )
    _efecto(
        conn,
        org,
        agencia,
        id_orden,
        "Alta",
        "I01",
        plan.fecha.id_dia,
        tx,
        asiento,
        correlacion,
    )
    _evento(
        conn,
        org,
        agencia,
        id_orden,
        "TIB_ORDEN_CREADA",
        None,
        "Creada",
        actor.sujeto,
        correlacion,
    )
    trabajos.encolar(
        conn,
        _corr_orden(
            org, agencia, id_orden, actor.sujeto, correlacion, plan.fecha.fecha
        ),
        "Publicar",
    )
    return int(id_orden)


def _corr_orden(
    org: str, agencia: str, id_: int, actor: str, corr: UUID, fecha: date
) -> Intencion:
    return Intencion(
        org,
        agencia,
        corr,
        ORDEN,
        TIPO_ORDEN,
        str(id_),
        actor,
        fecha,
        {"org": org},
        True,
    )


def _efecto(conn, org, agencia, id_, etapa, hito, fecha, tx, asiento, corr):
    conn.execute(
        text("""
        INSERT Transacciones.InterbancariaEfecto
          (IdOrganizacion,IdAgencia,IdOrden,Etapa,Hito,IdFechaContable,IdTransaccion,IdAsiento,Correlacion)
        VALUES (:org,:agencia,:id,:etapa,:hito,:fecha,:tx,:asiento,:corr)
    """),
        {
            "org": org,
            "agencia": agencia,
            "id": id_,
            "etapa": etapa,
            "hito": hito,
            "fecha": fecha,
            "tx": tx,
            "asiento": asiento,
            "corr": str(corr),
        },
    )


def _evento(
    conn,
    org,
    agencia,
    id_,
    evento,
    anterior,
    nuevo,
    actor,
    corr,
    codigo=None,
    fecha=None,
):
    conn.execute(
        text("""
        INSERT Transacciones.InterbancariaEvento
          (IdOrganizacion,IdAgencia,TipoObjetivo,IdObjetivo,Evento,EstadoAnterior,EstadoNuevo,Actor,Correlacion,CodigoMotivo,IdFechaContable)
        VALUES (:org,:agencia,'ORDEN',:id,:evento,:anterior,:nuevo,:actor,:corr,:motivo,:fecha)
    """),
        {
            "org": org,
            "agencia": agencia,
            "id": id_,
            "evento": evento,
            "anterior": anterior,
            "nuevo": nuevo,
            "actor": actor,
            "corr": str(corr),
            "motivo": codigo,
            "fecha": fecha,
        },
    )


def buscar_orden(conn: Connection, org: str, agencia: str, id_: int):
    fila = (
        conn.execute(
            text("""
        SELECT o.*,i.CorrelacionOrden,i.Reintegro,i.IdActor,i.FechaNegocio,f.Fecha AS FechaAlta
        FROM Transacciones.OrdenInterbancaria o WITH(UPDLOCK,HOLDLOCK)
        JOIN Transacciones.IntencionInterbancaria i ON i.IdOrden=o.IdOrden
        JOIN Contabilidad.FechaContable f ON f.IdFechaContable=o.IdFechaContable
        WHERE o.IdOrden=:id AND o.IdOrganizacion=:org AND o.IdAgencia=:agencia
    """),
            {"org": org, "agencia": agencia, "id": id_},
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise problema(404, "ORDEN_NO_ENCONTRADA", "No se encontró la orden.")
    return fila


def _transicion(
    conn,
    fila,
    nuevo,
    actor,
    evento,
    codigo=None,
    *,
    previo="Creada",
    fecha=None,
    corr=None,
):
    cambio = conn.execute(
        text("""
        UPDATE Transacciones.OrdenInterbancaria SET Estado=:nuevo,VersionNegocio=VersionNegocio+1
        WHERE IdOrden=:id AND Estado=:previo AND VersionNegocio=:version
    """),
        {
            "nuevo": nuevo,
            "previo": previo,
            "id": fila["IdOrden"],
            "version": fila["VersionNegocio"],
        },
    ).rowcount
    if cambio != 1:
        raise problema(409, "ORDEN_NO_CREADA", "La orden ya fue resuelta.")
    _evento(
        conn,
        fila["IdOrganizacion"],
        fila["IdAgencia"],
        fila["IdOrden"],
        evento,
        previo,
        nuevo,
        actor,
        corr or fila["CorrelacionOrden"],
        codigo,
        fecha,
    )


def aprobar(
    conn: Connection, org: str, agencia: str, id_: int, solicitante: str
) -> None:
    fila = buscar_orden(conn, org, agencia, id_)
    if fila["CreadoPor"] != solicitante:
        raise problema(
            409, "SOLICITUD_DESACTUALIZADA", "El solicitante no coincide con la orden."
        )
    _transicion(conn, fila, "Aprobada", "sistema", "TIB_ORDEN_ESTADO")


def cancelar(conn: Connection, actor: Actor, agencia: str, id_: int) -> int:
    _creador(actor, agencia)
    fila = buscar_orden(conn, actor.organizacion, agencia, id_)
    if fila["CreadoPor"] != actor.sujeto or fila["IdActor"] != actor.id_interno:
        raise problema(404, "ORDEN_NO_ENCONTRADA", "No se encontró la orden.")
    if fila["Estado"] != "Creada":
        previo = conn.scalar(
            text("""
            SELECT IdTrabajo FROM Transacciones.InterbancariaTrabajo
            WHERE IdOrganizacion=:org AND Correlacion=:corr AND Tipo='Cancelar'
        """),
            {"org": actor.organizacion, "corr": str(fila["CorrelacionOrden"])},
        )
        if previo is not None:
            return int(previo)
        raise problema(409, "ORDEN_NO_CREADA", "Solo se cancela una orden creada.")
    return trabajos.encolar(
        conn,
        _corr_orden(
            actor.organizacion,
            agencia,
            id_,
            actor.sujeto,
            UUID(str(fila["CorrelacionOrden"])),
            fila["FechaAlta"],
        ),
        "Cancelar",
    )


def reintegrar(conn: Connection, trabajo: Trabajo, decision: Decision) -> None:
    i = trabajo.intencion
    if (
        i.operacion != ORDEN
        or i.tipo_objetivo != TIPO_ORDEN
        or decision.estado not in {"Cancelada", "Rechazada"}
    ):
        raise problema(
            409,
            "REINTEGRO_SIN_DECISION",
            "No existe una decisión válida para reintegrar.",
        )
    fila = buscar_orden(conn, i.organizacion, i.agencia, int(i.id_objetivo))
    if UUID(str(fila["CorrelacionOrden"])) != i.correlacion:
        raise problema(
            409, "REINTEGRO_SIN_DECISION", "La decisión corresponde a otra orden."
        )
    if (
        fila["Estado"] == decision.estado
        and conn.scalar(
            text("""
        SELECT IdEfecto FROM Transacciones.InterbancariaEfecto WHERE IdOrden=:id AND Etapa='Cierre' AND Hito='I03'
    """),
            {"id": fila["IdOrden"]},
        )
        is not None
    ):
        return
    if fila["Estado"] != "Creada":
        raise problema(
            409, "ORDEN_NO_CREADA", "La orden requiere revisión antes de reintegrar."
        )
    compensar(
        conn,
        fila,
        decision.estado,
        decision.actor or i.actor,
        decision.id_actor or fila["IdActor"],
        i.correlacion,
        "Creada",
        "REINTEGRO_CONTABILIZADO",
    )


def compensar(conn, fila, resultado, actor, id_actor, correlacion, previo, codigo):
    fecha = finanzas.fecha_operacion(conn)
    snap = json.loads(fila["Reintegro"])
    cfg = Configuracion(**snap["cfg"])
    capital, monto, cuenta = snap["capital"], fila["Principal"], fila["IdCuentaOrigen"]
    finanzas.verificar_compensacion(
        conn, cfg, fecha, cuenta, monto, capital, snap["lineas"], fila["IdAgencia"]
    )
    tx, asiento = finanzas.registrar(
        conn,
        cfg=cfg,
        fecha=fecha,
        agencia=fila["IdAgencia"],
        cuenta=cuenta,
        monto=monto,
        id_actor=id_actor,
        capital=capital,
        evento=f"TIB:{correlacion}:I03",
        naturaleza="C",
        original=fila["IdTransaccionInicial"],
    )
    finanzas.verificar_asiento(
        conn, asiento, tx, fila["IdAgencia"], fecha.id_dia, snap["lineas"]
    )
    _efecto(
        conn,
        fila["IdOrganizacion"],
        fila["IdAgencia"],
        fila["IdOrden"],
        "Cierre",
        "I03",
        fecha.id_dia,
        tx,
        asiento,
        correlacion,
    )
    _transicion(
        conn,
        fila,
        resultado,
        actor,
        "TIB_ORDEN_ESTADO",
        codigo,
        previo=previo,
        fecha=fecha.id_dia,
        corr=correlacion,
    )


def _resumen(fila) -> dict[str, Any]:
    return {
        "id_orden": fila["IdOrden"],
        "estado": fila["Estado"],
        "id_agencia": fila["IdAgencia"],
        "id_institucion": fila["IdInstitucion"],
        "principal": fila["Principal"],
        "fecha_utc": fila["FechaCreacion"],
        "id_transaccion": fila["IdTransaccionInicial"],
    }


def listar(
    conn: Connection, actor: Actor, agencia: str, desde: int
) -> list[OrdenResumen]:
    exigir(actor, agencia, LECTURA)
    filas = conn.execute(
        text("""
        SELECT TOP(50) IdOrden,Estado,IdAgencia,IdInstitucion,Principal,FechaCreacion,IdTransaccionInicial
        FROM Transacciones.OrdenInterbancaria
        WHERE IdOrganizacion=:org AND IdAgencia=:agencia AND IdOrden>:desde
          AND (:todas=1 OR CreadoPor=:actor)
        ORDER BY IdOrden
    """),
        {
            "org": actor.organizacion,
            "agencia": agencia,
            "desde": desde,
            "actor": actor.sujeto,
            "todas": bool(actor.permisos.intersection(LECTURA - {CREAR})),
        },
    ).mappings()
    return [OrdenResumen.model_validate(_resumen(fila)) for fila in filas]


def detalle(conn: Connection, actor: Actor, agencia: str, id_: int) -> OrdenDetalle:
    exigir(actor, agencia, LECTURA)
    fila = buscar_orden(conn, actor.organizacion, agencia, id_)
    if fila["CreadoPor"] != actor.sujeto and not actor.permisos.intersection(
        LECTURA - {CREAR}
    ):
        raise problema(404, "ORDEN_NO_ENCONTRADA", "No se encontró la orden.")
    eventos = (
        conn.execute(
            text("""
        SELECT Evento AS evento,EstadoAnterior AS estado_anterior,EstadoNuevo AS estado_nuevo,
               FechaUtc AS fecha_utc,CodigoMotivo AS codigo_motivo
        FROM Transacciones.InterbancariaEvento
        WHERE IdOrganizacion=:org AND IdAgencia=:agencia AND TipoObjetivo='ORDEN' AND IdObjetivo=:id
        ORDER BY IdEvento
    """),
            {"org": actor.organizacion, "agencia": agencia, "id": id_},
        )
        .mappings()
        .all()
    )
    cola = {
        t["Tipo"]: t
        for t in conn.execute(
            text("""
        SELECT Tipo,Estado,IdSolicitud FROM Transacciones.InterbancariaTrabajo
        WHERE IdOrganizacion=:org AND IdAgencia=:agencia AND Correlacion=:corr
    """),
            {
                "org": actor.organizacion,
                "agencia": agencia,
                "corr": str(fila["CorrelacionOrden"]),
            },
        ).mappings()
    }
    pub = cola.get("Publicar", {})
    obs = cola.get("Observar", {})
    estado_resultado = None
    if auxiliar.instalada(conn):
        estado_resultado = conn.scalar(
            text(
                "SELECT Estado FROM Transacciones.InterbancariaResultado WHERE IdOrden=:id"
            ),
            {"id": id_},
        )
    return OrdenDetalle.model_validate(
        _resumen(fila)
        | {
            "id_solicitud": obs.get("IdSolicitud") or pub.get("IdSolicitud"),
            "estado_recuperacion": obs.get("Estado") or pub.get("Estado"),
            "estado_cancelacion": cola.get("Cancelar", {}).get("Estado"),
            "estado_reintegro": cola.get("Reintegrar", {}).get("Estado"),
            "id_lote": fila["IdLote"],
            "estado_resultado": estado_resultado,
            "historial": [Evento.model_validate(dict(e)) for e in eventos],
        }
    )
