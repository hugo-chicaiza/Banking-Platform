"""Resolución individual de obligaciones reconocidas mediante I05."""

from dataclasses import asdict
from typing import Any, Literal
from uuid import uuid4

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.modules.aprobaciones.congelacion import congelar
from app.modules.aprobaciones.identidad import Actor
from app.modules.contabilidad import repository as contabilidad
from app.modules.contabilidad.asientos import (
    ErrorContable,
    OperacionContable,
    generar_asiento,
)
from app.modules.contabilidad.cuentas_producto import cuenta_contable
from app.modules.cuentas.service import cuenta_operable
from app.modules.interbancarias import (
    auxiliar,
    configuracion,
    finanzas,
    recepcion,
    trabajos,
)
from app.modules.interbancarias.correlacion import Decision
from app.modules.interbancarias.modelos import Intencion
from app.modules.transacciones import nucleo
from app.modules.transacciones import repository as transacciones
from app.modules.transacciones.contabilidad_ventanilla import configuracion_canal

OPERACION = "TIB-RESOLUCION"
OBJETIVO = "ResolucionInterbancaria"
CUENTA_INVALIDA = "CUENTA_DESTINO_NO_ELEGIBLE"


def buscar_recibida(conn: Connection, org: str, agencia: str, id_: int):
    fila = (
        conn.execute(
            text("""
        SELECT r.IdRecibida,r.IdOrganizacion,r.IdAgencia,r.VersionNegocio,r.Estado,r.Monto,r.Referencia,
               e.IdAsiento AS AsientoIngreso,f.Fecha AS FechaIngreso
        FROM Transacciones.TransferenciaRecibida r WITH(UPDLOCK,HOLDLOCK)
        LEFT JOIN Transacciones.InterbancariaEfecto e ON e.IdRecibida=r.IdRecibida AND e.Hito='I05'
        LEFT JOIN Contabilidad.FechaContable f ON f.IdFechaContable=e.IdFechaContable
        WHERE r.IdRecibida=:id AND r.IdOrganizacion=:org AND r.IdAgencia=:agencia
        """),
            {"org": org, "agencia": agencia, "id": id_},
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise problema(
            404, "RECIBIDA_NO_ENCONTRADA", "No se encontró la transferencia recibida."
        )
    return fila


def cuenta_destino(conn: Connection, agencia: str, id_: int) -> int:
    cuenta = transacciones.obtener_cuenta(conn, id_)
    if (
        cuenta is None
        or cuenta["IdAgencia"] != agencia
        or not cuenta_operable(conn, id_, "C", "SIS")[0]
    ):
        raise problema(
            409,
            CUENTA_INVALIDA,
            "La cuenta destino no admite esta asignación en la agencia.",
        )
    return conn.execute(
        text("SELECT IdSubProducto FROM Cuentas.Cuenta WHERE IdCuenta=:id"), {"id": id_}
    ).scalar_one()


def auxiliar_vigente(conn: Connection, org: str, agencia: str, fecha):
    return (
        conn.execute(
            text("""
        SELECT a.IdCuentaContable,a.LadoIngreso
        FROM Transacciones.InterbancariaTransitoAuxiliar a WITH(HOLDLOCK)
        JOIN Contabilidad.CuentasContables c WITH(HOLDLOCK) ON c.IdCuentaContable=a.IdCuentaContable
        WHERE a.IdOrganizacion=:org AND a.IdAgencia=:agencia AND a.VigenciaDesde<=:fecha
          AND c.EsImputable=1 AND c.Estado=1 AND c.EsCuentaValuacion=0
          AND NOT EXISTS (SELECT 1 FROM Contabilidad.CuentasContables h WHERE h.IdCuentaSuperior=c.IdCuentaContable)
        """),
            {"org": org, "agencia": agencia, "fecha": fecha},
        )
        .mappings()
        .one_or_none()
    )


def neto_asiento(conn: Connection, id_asiento: int, id_aux: int, agencia: str):
    return conn.scalar(
        text("""
        SELECT COALESCE(SUM(CASE m.TipoMovimiento WHEN 'CREDITO' THEN m.Monto ELSE -m.Monto END),0)
        FROM Contabilidad.MovimientosContables m
        JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
        WHERE m.IdAsientoContable=:asiento AND m.IdCuentaContable=:aux AND m.IdAgencia=:agencia
          AND a.Estado='CONTABILIZADO'
        """),
        {"asiento": id_asiento, "aux": id_aux, "agencia": agencia},
    )


def _configurar(conn: Connection, recibida, fecha, hito: str):
    org, agencia = recibida["IdOrganizacion"], recibida["IdAgencia"]
    aux = auxiliar_vigente(conn, org, agencia, recibida["FechaIngreso"])
    if aux is None:
        raise configuracion.incompleta()
    id_aux = aux["IdCuentaContable"]
    monto = recibida["Monto"] if aux["LadoIngreso"] == "CREDITO" else -recibida["Monto"]
    if neto_asiento(conn, recibida["AsientoIngreso"], id_aux, agencia) != monto:
        raise configuracion.incompleta()
    cfg = configuracion.cargar(conn, org, agencia, fecha, (hito,))[hito]
    if cfg.canal != "SIS":
        raise configuracion.incompleta()
    configuracion_canal(conn, cfg.tipo, cfg.id_canal, "SIS", sin_jornada=True)
    if hito == "I06A":
        tipo = nucleo.tipo_configurado(conn, cfg.tipo)
        if tipo["Naturaleza"] != "C" or not tipo["AfectaSaldo"]:
            raise configuracion.incompleta()
    return cfg, id_aux, monto


def _evento(
    conn: Connection,
    datos,
    evento: str,
    anterior: str,
    nuevo: str,
    *,
    fecha=None,
    codigo=None,
):
    conn.execute(
        text("""
        INSERT Transacciones.InterbancariaEvento
          (IdOrganizacion,IdAgencia,TipoObjetivo,IdObjetivo,Evento,EstadoAnterior,EstadoNuevo,
           Actor,IdFechaContable,Correlacion,CodigoMotivo)
        VALUES (:org,:agencia,'RECIBIDA',:recibida,:evento,:anterior,:nuevo,:actor,:fecha,:corr,:codigo)
        """),
        datos
        | {
            "evento": evento,
            "anterior": anterior,
            "nuevo": nuevo,
            "fecha": fecha,
            "codigo": codigo,
        },
    )


def preparar(
    conn: Connection,
    actor: Actor,
    agencia: str,
    id_: int,
    clave: str,
    peticion: dict[str, Any],
) -> int:
    recepcion.exigir_preparacion(actor, agencia)
    org = actor.organizacion
    recibida = buscar_recibida(conn, org, agencia, id_)
    id_cuenta = peticion["cuenta"]
    forma = peticion | {"tipo": "Asignacion" if id_cuenta is not None else "Devolucion"}
    firma = congelar(forma).huella
    datos = {
        "org": org,
        "agencia": agencia,
        "recibida": id_,
        "actor": actor.sujeto,
        "clave": clave,
    }
    anterior = (
        conn.execute(
            text("""
        SELECT IdResolucion,Clave,Actor,Huella FROM Transacciones.InterbancariaResolucion
        WHERE IdRecibida=:recibida AND (Clave=:clave OR Activa=1)
        ORDER BY CASE WHEN Clave=:clave THEN 0 ELSE 1 END
        """),
            datos,
        )
        .mappings()
        .first()
    )
    if anterior is not None:
        if (
            anterior["Clave"] == clave
            and anterior["Actor"] == actor.sujeto
            and bytes(anterior["Huella"]) == firma
        ):
            return int(anterior["IdResolucion"])
        raise problema(
            409,
            "RESOLUCION_EXISTENTE",
            "La transferencia ya tiene una resolución en curso o aplicada.",
        )
    if recibida["Estado"] != "EnTransito" or recibida["AsientoIngreso"] is None:
        raise problema(
            409,
            "RECIBIDA_NO_EN_TRANSITO",
            "La obligación no está pendiente en tránsito.",
        )
    momento = nucleo.reloj(conn)
    hito = "I06A" if forma["tipo"] == "Asignacion" else "I06D"
    dia = nucleo.fecha_contable(conn, momento)
    calendario = contabilidad.obtener_por_id(conn, dia)
    if calendario is None:
        raise configuracion.incompleta()
    fecha = calendario["fecha"]
    cfg, id_aux, signo = _configurar(conn, recibida, fecha, hito)
    capital = None
    if id_cuenta is not None:
        subproducto = cuenta_destino(conn, agencia, id_cuenta)
        capital = cuenta_contable(conn, subproducto, "CAPITAL", fecha)
    lineas = finanzas._lineas(conn, cfg, fecha, recibida["Monto"], capital)
    if auxiliar.neto(lineas, id_aux) != -signo or (
        capital is not None
        and (capital == id_aux or auxiliar.neto(lineas, capital) != recibida["Monto"])
    ):
        raise configuracion.incompleta()
    corr = uuid4()
    datos |= {"corr": str(corr), "huella": firma} | forma
    id_res = conn.execute(
        text("""
        INSERT Transacciones.InterbancariaResolucion
          (IdRecibida,IdOrganizacion,IdAgencia,Clave,Correlacion,Actor,Tipo,Huella,IdCuentaDestino,Motivo,Referencia)
        OUTPUT inserted.IdResolucion
        VALUES (:recibida,:org,:agencia,:clave,:corr,:actor,:tipo,:huella,:cuenta,:motivo,:referencia)
        """),
        datos,
    ).scalar_one()
    contenido = {
        "org": org,
        "recibida": id_,
        "tipo": forma["tipo"],
        "cuenta": forma["cuenta"],
        "id_actor": actor.id_interno,
        "asiento": recibida["AsientoIngreso"],
        "version": recibida["VersionNegocio"],
        "monto": f"{recibida['Monto']:.2f}",
        "huella": firma.hex(),
        "configuracion": asdict(cfg),
        "auxiliar": id_aux,
        "ingreso": f"{signo:.2f}",
    }
    trabajos.encolar(
        conn,
        Intencion(
            org,
            agencia,
            corr,
            OPERACION,
            OBJETIVO,
            str(id_res),
            actor.sujeto,
            momento.date(),
            contenido,
            False,
        ),
        "Publicar",
    )
    _evento(
        conn, datos, "TIB_RESOLUCION_PREPARADA", "EnTransito", "EnTransito", fecha=dia
    )
    return id_res


def buscar_resolucion(conn: Connection, org: str, agencia: str, id_: int):
    fila = (
        conn.execute(
            text("""
        SELECT * FROM Transacciones.InterbancariaResolucion
        WHERE IdResolucion=:id AND IdOrganizacion=:org AND IdAgencia=:agencia
        """),
            {"org": org, "agencia": agencia, "id": id_},
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise problema(404, "RESOLUCION_NO_ENCONTRADA", "No se encontró la resolución.")
    return fila


def verificar(conn: Connection, org: str, agencia: str, id_: int, contenido):
    recibida = buscar_recibida(conn, org, agencia, contenido["recibida"])
    res = buscar_resolucion(conn, org, agencia, id_)
    if (
        res["IdRecibida"] != recibida["IdRecibida"]
        or res["Estado"] != "Pendiente"
        or recibida["Estado"] != "EnTransito"
        or recibida["VersionNegocio"] != contenido["version"]
        or recibida["AsientoIngreso"] != contenido["asiento"]
        or f"{recibida['Monto']:.2f}" != contenido["monto"]
        or res["Tipo"] != contenido["tipo"]
        or res["IdCuentaDestino"] != contenido["cuenta"]
        or bytes(res["Huella"]).hex() != contenido["huella"]
    ):
        raise problema(
            409,
            "SOLICITUD_DESACTUALIZADA",
            "La resolución no coincide con la obligación presentada.",
        )
    return recibida, res


def aplicar(conn: Connection, recibida, res, contenido, id_solicitud: int) -> None:
    fecha = finanzas.fecha_operacion(conn)
    cfg = configuracion.Configuracion(**contenido["configuracion"])
    org, agencia = recibida["IdOrganizacion"], recibida["IdAgencia"]
    aux = auxiliar_vigente(conn, org, agencia, recibida["FechaIngreso"])
    id_aux, monto = contenido["auxiliar"], recibida["Monto"]
    neto = neto_asiento(conn, recibida["AsientoIngreso"], id_aux, agencia)
    if (
        aux is None
        or aux["IdCuentaContable"] != id_aux
        or (neto > 0) != (aux["LadoIngreso"] == "CREDITO")
        or f"{neto:.2f}" != contenido["ingreso"]
    ):
        raise configuracion.incompleta()
    id_actor = contenido["id_actor"]
    corr = str(res["Correlacion"])
    cuenta = res["IdCuentaDestino"]
    if cuenta is not None:
        hito, estado = "I06A", "Asignada"
        capital = cuenta_contable(
            conn, cuenta_destino(conn, agencia, cuenta), "CAPITAL", fecha.fecha
        )
        lineas = finanzas._lineas(conn, cfg, fecha.fecha, monto, capital)
        if capital == id_aux or auxiliar.neto(lineas, capital) != monto:
            raise configuracion.incompleta()
        tx, asiento = finanzas.registrar(
            conn,
            cfg=cfg,
            fecha=fecha,
            agencia=agencia,
            cuenta=cuenta,
            monto=monto,
            id_actor=id_actor,
            capital=capital,
            evento=f"TIB:{corr}:{hito}",
            naturaleza="C",
        )
        if neto_asiento(conn, asiento, capital, agencia) != monto:
            raise configuracion.incompleta()
    else:
        hito, estado, tx = "I06D", "Devuelta", None
        try:
            asiento = generar_asiento(
                conn,
                OperacionContable(
                    cfg.plantilla,
                    f"TIB:{corr}:{hito}",
                    agencia,
                    fecha.id_dia,
                    id_actor,
                    fecha.ahora,
                    {"PRINCIPAL": monto},
                ),
            )
        except ErrorContable:
            raise configuracion.incompleta() from None
    if neto_asiento(conn, asiento, id_aux, agencia) != -neto:
        raise configuracion.incompleta()
    datos = {
        "org": org,
        "agencia": agencia,
        "recibida": recibida["IdRecibida"],
        "hito": hito,
        "fecha": fecha.id_dia,
        "tx": tx,
        "asiento": asiento,
        "corr": corr,
        "cuenta": cuenta,
        "estado": estado,
        "id": res["IdResolucion"],
        "solicitud": id_solicitud,
        "actor": res["Actor"],
    }
    conn.execute(
        text("""
        INSERT Transacciones.InterbancariaEfecto
          (IdOrganizacion,IdAgencia,IdRecibida,Etapa,Hito,IdFechaContable,IdTransaccion,IdAsiento,Correlacion)
        VALUES (:org,:agencia,:recibida,'Resolucion',:hito,:fecha,:tx,:asiento,:corr)
        """),
        datos,
    )
    recibida_actualizada = conn.execute(
        text("""
        UPDATE Transacciones.TransferenciaRecibida SET Estado=:estado,IdCuenta=:cuenta,VersionNegocio=VersionNegocio+1
        WHERE IdRecibida=:recibida AND Estado='EnTransito'
        """),
        datos,
    ).rowcount
    resolucion_actualizada = conn.execute(
        text("""
        UPDATE Transacciones.InterbancariaResolucion SET Estado='Aplicada',IdSolicitud=:solicitud
        WHERE IdResolucion=:id AND Estado='Pendiente'
        """),
        datos,
    ).rowcount
    if recibida_actualizada != 1 or resolucion_actualizada != 1:
        raise problema(
            409,
            "SOLICITUD_DESACTUALIZADA",
            "La resolución cambió durante la aplicación.",
        )
    _evento(
        conn,
        datos,
        "TIB_RECIBIDA_ASIGNADA" if cuenta else "TIB_RECIBIDA_DEVUELTA",
        "EnTransito",
        estado,
        fecha=fecha.id_dia,
    )


def observar(
    conn: Connection, intencion: Intencion, decision: Decision
) -> Literal["Hecho", "Revision"]:
    seguro = (
        decision.estado in {"Rechazada", "Cancelada"}
        and decision.codigo is None
        or decision.estado == "Fallida"
        and decision.codigo == CUENTA_INVALIDA
    )
    estado = decision.estado if seguro else "Revision"
    datos = {
        "id": int(intencion.id_objetivo),
        "org": intencion.organizacion,
        "agencia": intencion.agencia,
        "estado": estado,
        "activa": not seguro,
        "solicitud": decision.id_solicitud,
        "codigo": decision.codigo,
        "actor": "sistema",
        "recibida": intencion.contenido["recibida"],
        "corr": str(intencion.correlacion),
    }
    cambio = conn.execute(
        text("""
        UPDATE Transacciones.InterbancariaResolucion
        SET Estado=:estado,Activa=:activa,IdSolicitud=:solicitud,CodigoError=:codigo
        WHERE IdResolucion=:id AND IdOrganizacion=:org AND IdAgencia=:agencia AND Estado='Pendiente'
        """),
        datos,
    ).rowcount
    if cambio == 1:
        _evento(
            conn,
            datos,
            "TIB_RESOLUCION_CERRADA",
            "EnTransito",
            "EnTransito",
            codigo=decision.codigo,
        )
    return "Hecho" if seguro else "Revision"
